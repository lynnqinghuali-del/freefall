"""JSONL stdio worker for the XiaoShen Companion voice control.

The worker only transcribes speech and reports text. It never starts the
computer-use Brain or executes a desktop action. The UI must explicitly decide
what to do with a transcript in a later, separately gated integration.
"""
from __future__ import annotations

import asyncio
import sys
from contextlib import aclosing
from collections.abc import AsyncIterator, Callable
from typing import TextIO

from .worker_protocol import ProtocolError, WorkerCommand, encode_event


class MicrophoneSourceError(RuntimeError):
    """The microphone source failed while opening or streaming audio."""


def _startup_error(exc: Exception) -> tuple[str, str]:
    """Return a stable, non-sensitive UI category for startup failures."""
    if str(exc) == "speech_to_text_key_missing":
        return (
            "stt_key_missing",
            "未配置语音识别密钥；请在 Freefall 配置中设置，或选择本地语音模型。",
        )
    if isinstance(exc, ModuleNotFoundError):
        return (
            "voice_dependency_missing",
            "语音服务缺少运行依赖，请安装对应的 Freefall 语音组件。",
        )
    if isinstance(exc, ValueError):
        return (
            "voice_model_config_invalid",
            "语音模型配置无效，请检查 ASR 模型名称和语言设置。",
        )
    if isinstance(exc, TimeoutError):
        return (
            "voice_model_timeout",
            "语音模型初始化超时，请检查模型服务是否可用。",
        )
    return (
        "voice_service_start_failed",
        "语音服务无法启动，请检查语音模型、依赖和配置。",
    )


async def _microphone_source() -> AsyncIterator[tuple[bytes, int]]:
    """Default source is imported lazily only after an explicit start command."""
    from .sources import mic_chunks

    async for chunk in mic_chunks():
        yield chunk


async def run_worker(
    input_stream: TextIO | None = None,
    output_stream: TextIO | None = None,
    *,
    source_factory: Callable[[], AsyncIterator[tuple[bytes, int]]] | None = None,
    stt_factory=None,
    config_loader=None,
) -> int:
    """Serve start/stop/shutdown commands over newline-delimited JSON.

    Factories are injectable so lifecycle tests never require a microphone or
    model download. The default imports audio dependencies only after start.
    """
    input_stream = input_stream or sys.stdin
    output_stream = output_stream or sys.stdout
    source_factory = source_factory or _microphone_source

    def send(line: str) -> None:
        output_stream.write(line)
        output_stream.flush()

    def event(name: str, **fields) -> None:
        send(encode_event(name, **fields))

    async def read_line() -> str:
        return await asyncio.to_thread(input_stream.readline)

    voice_task: asyncio.Task | None = None

    async def stop_voice(request_id: str | None = None) -> None:
        nonlocal voice_task
        task, voice_task = voice_task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        event("state", state="disabled")
        event("stopped", request_id=request_id)

    event("ready")
    while True:
        line = await read_line()
        if not line:
            await stop_voice()
            return 0
        try:
            command = WorkerCommand.parse(line)
        except ProtocolError as exc:
            event("error", code=str(exc), message="Invalid worker command.")
            continue

        if command.command == "shutdown":
            await stop_voice(command.request_id)
            return 0
        if command.command == "stop":
            await stop_voice(command.request_id)
            continue

        # A second start is a deterministic restart, never two microphone
        # streams. Credentials remain in Freefall's user config/environment.
        if voice_task is not None:
            await stop_voice()

        event("state", state="starting")
        try:
            if config_loader is None:
                from ..config import load_config

                cfg = load_config(overrides={"stt": command.stt, "stt_language": command.language})
            else:
                cfg = config_loader(command.stt, command.language)
            from .stt import make_stt, missing_key

            stt = (stt_factory or make_stt)(command.stt, cfg)
            if missing_key(stt):
                raise RuntimeError("speech_to_text_key_missing")
            # Use Freefall's configured language-model decider to determine
            # whether speech is addressed to the assistant and whether a
            # partial utterance is already an actionable request.
            from ..decide import get_decider
            from ..cli import _key_vendor

            decider_spec = cfg.decider
            key_vendor = _key_vendor(decider_spec)
            decider_fallback = key_vendor is not None and cfg.api_key(key_vendor) is None
            if decider_fallback:
                decider_spec = "local"
            decider = get_decider(decider_spec, cfg)

            # Expose model identities only; never send credentials or base URLs.
            from ..config import split_spec
            stt_vendor, stt_model = split_spec(command.stt)
            planner_vendor, planner_model = split_spec(cfg.provider)
            decider_vendor, decider_model = split_spec(decider_spec)
            event(
                "models",
                request_id=command.request_id,
                stt={"vendor": stt_vendor, "model": stt_model},
                decider={"vendor": decider_vendor, "model": decider_model},
                planner={"vendor": planner_vendor, "model": planner_model},
                decider_fallback=decider_fallback,
                decider_fallback_reason="missing_api_key" if decider_fallback else None,
            )

            from .voice import VoicePipeline

            def partial(text: str) -> None:
                event("transcript", request_id=command.request_id, text=text, final=False)

            def intent(text: str) -> None:
                event("intent", request_id=command.request_id, text=text, final=False)

            def final(text: str) -> None:
                event("transcript", request_id=command.request_id, text=text, final=True)

            pipeline = VoicePipeline(stt, decider, on_intent=intent, on_final=final)

            async def listen() -> None:
                try:
                    source = source_factory()

                    async def observed_source():
                        opened = False
                        try:
                            async for chunk in source:
                                if not opened:
                                    opened = True
                                    event("state", state="listening")
                                yield chunk
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            raise MicrophoneSourceError from exc

                    async with aclosing(source):
                        await pipeline.run(observed_source())
                except asyncio.CancelledError:
                    raise
                except MicrophoneSourceError:
                    event(
                        "error",
                        request_id=command.request_id,
                        code="microphone_init_failed",
                        message="麦克风初始化或采集失败，请检查设备连接和系统麦克风权限。",
                    )
                    event("state", state="error")
                except Exception:
                    # Exception strings can contain provider URLs or request
                    # details. Only a stable category is sent over the UI boundary.
                    event(
                        "error",
                        request_id=command.request_id,
                        code="voice_service_failed",
                        message="语音识别或意图分析服务运行失败，请检查模型配置和依赖。",
                    )
                    event("state", state="error")
                else:
                    event("state", state="unavailable")

            voice_task = asyncio.create_task(listen(), name="xiaoshen-voice-worker")
        except Exception as exc:
            code, message = _startup_error(exc)
            event(
                "error",
                request_id=command.request_id,
                code=code,
                message=message,
            )
            event("state", state="error")


def _configure_utf8_stdio() -> None:
    """Keep the JSONL IPC contract UTF-8 on Windows pipes and consoles."""
    for stream in (sys.stdin, sys.stdout):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    _configure_utf8_stdio()
    try:
        return asyncio.run(run_worker())
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
