//! Owns the Freefall Python voice worker process for the Companion UI.
use serde::Serialize;
use std::{
    fs::{create_dir_all, OpenOptions},
    io::{BufRead, BufReader, Write},
    path::PathBuf,
    process::{Child, ChildStdin, Command, Stdio},
    sync::Mutex,
    thread,
};
use tauri::{AppHandle, Emitter, State};
#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[derive(Default)]
pub struct VoiceWorkerState {
    child: Mutex<Option<Child>>,
    stdin: Mutex<Option<ChildStdin>>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct VoiceWorkerStatus {
    pub running: bool,
    pub detail: String,
}

const MAX_WORKER_EVENT_BYTES: usize = 64 * 1024;

fn log_voice_worker(message: &str) {
    let root = std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    let directory = root.join("XiaoShen").join("logs");
    if create_dir_all(&directory).is_err() {
        return;
    }
    let path = directory.join("voice-worker.log");
    if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(path) {
        let timestamp = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_millis();
        let _ = writeln!(file, "{timestamp} {message}");
    }
}

fn voice_worker_stderr() -> Stdio {
    let root = std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    let directory = root.join("XiaoShen").join("logs");
    if create_dir_all(&directory).is_err() {
        return Stdio::null();
    }
    match OpenOptions::new()
        .create(true)
        .append(true)
        .open(directory.join("voice-worker.log"))
    {
        Ok(file) => Stdio::from(file),
        Err(_) => Stdio::null(),
    }
}

/// Read one JSONL event without buffering beyond the protocol size limit.
/// Oversized lines are drained and discarded so the next event can be read.
fn read_bounded_line<R: std::io::BufRead>(
    reader: &mut R,
    bytes: &mut Vec<u8>,
) -> std::io::Result<Option<bool>> {
    bytes.clear();
    let mut oversized = false;
    loop {
        let available = reader.fill_buf()?;
        if available.is_empty() {
            return if bytes.is_empty() {
                Ok(None)
            } else {
                Ok(Some(!oversized))
            };
        }
        let newline = available.iter().position(|byte| *byte == b'\n');
        let consumed = newline.map_or(available.len(), |index| index + 1);
        if !oversized {
            if bytes.len().saturating_add(consumed) <= MAX_WORKER_EVENT_BYTES {
                bytes.extend_from_slice(&available[..consumed]);
            } else {
                oversized = true;
                bytes.clear();
            }
        }
        reader.consume(consumed);
        if newline.is_some() {
            return Ok(Some(!oversized));
        }
    }
}

/// Decode one UTF-8 JSONL event without allowing a malformed line to
/// terminate the worker reader thread.
fn decode_worker_event(bytes: &[u8]) -> Option<serde_json::Value> {
    if bytes.len() > MAX_WORKER_EVENT_BYTES {
        return None;
    }
    let line = String::from_utf8_lossy(bytes);
    let value = serde_json::from_str::<serde_json::Value>(line.trim_end()).ok()?;
    if value.get("version").and_then(serde_json::Value::as_u64) != Some(1) {
        return None;
    }
    let event = value.get("event").and_then(serde_json::Value::as_str)?;
    if !matches!(
        event,
        "ready" | "state" | "models" | "transcript" | "intent" | "error" | "stopped"
    ) {
        return None;
    }
    Some(value)
}

#[cfg(test)]
mod tests {
    use super::{decode_worker_event, validate_voice_config, write_start_commands};

    #[test]
    fn invalid_voice_config_is_rejected_before_worker_spawn() {
        assert_eq!(
            validate_voice_config(Some("bad\nmodel".into()), Some("zh".into()))
                .unwrap_err(),
            "语音模型配置无效"
        );
        assert_eq!(
            validate_voice_config(Some("parakeet:v3".into()), Some("zh\nCN".into()))
                .unwrap_err(),
            "语音语言配置无效"
        );
    }

    #[test]
    fn voice_config_uses_safe_defaults() {
        let (stt, language) = validate_voice_config(None, None).unwrap();
        assert!(!stt.trim().is_empty());
        assert_eq!(language, "zh");
    }

    #[test]
    fn retrying_a_reused_worker_writes_stop_before_start() {
        let mut input = Vec::new();
        write_start_commands(
            &mut input,
            true,
            serde_json::json!({
                "version": 1,
                "request_id": "start-2",
                "command": "start",
                "stt": "parakeet:v3",
                "language": "zh"
            }),
        )
        .unwrap();

        let commands: Vec<serde_json::Value> = String::from_utf8(input)
            .unwrap()
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
        assert_eq!(commands.len(), 2);
        assert_eq!(commands[0]["command"], "stop");
        assert_eq!(commands[1]["command"], "start");
    }

    #[test]
    fn malformed_utf8_or_json_line_does_not_prevent_next_event() {
        let malformed = [b'{', 0xff, b'}', b'\n'];
        assert!(decode_worker_event(&malformed).is_none());

        let valid = br#"{"version":1,"event":"state","state":"error"}"#;
        let event = decode_worker_event(valid).expect("valid event should decode");
        assert_eq!(event["event"], "state");
        assert_eq!(event["state"], "error");
    }

    #[test]
    fn rejects_unknown_versions_events_and_non_object_payloads() {
        assert!(super::decode_worker_event(br#"{"event":"ready"}"#).is_none());
        assert!(super::decode_worker_event(br#"{"version":2,"event":"ready"}"#).is_none());
        assert!(super::decode_worker_event(br#"{"version":1,"event":"execute"}"#).is_none());
        assert!(super::decode_worker_event(br#"[]"#).is_none());
    }

    #[test]
    fn oversized_worker_events_are_rejected_by_reader_contract() {
        let line = vec![b'a'; 64 * 1024 + 1];
        assert!(decode_worker_event(&line).is_none());
    }

    #[test]
    fn bounded_reader_discards_oversized_line_and_recovers_next_event() {
        let oversized = vec![b'x'; 64 * 1024 + 1];
        let mut input = oversized;
        input.extend_from_slice(b"\n{\"version\":1,\"event\":\"ready\"}\n");
        let mut reader = std::io::BufReader::new(std::io::Cursor::new(input));
        let mut line = Vec::new();
        assert_eq!(
            super::read_bounded_line(&mut reader, &mut line).unwrap(),
            Some(false)
        );
        assert_eq!(
            super::read_bounded_line(&mut reader, &mut line).unwrap(),
            Some(true)
        );
        let event = decode_worker_event(&line).expect("following valid event should be read");
        assert_eq!(event["event"], "ready");
    }
}

fn write_command<W: Write>(stdin: &mut W, value: serde_json::Value) -> Result<(), String> {
    serde_json::to_writer(&mut *stdin, &value)
        .map_err(|e| format!("编码语音指令失败：{e}"))?;
    stdin
        .write_all(b"\n")
        .map_err(|e| format!("发送语音指令失败：{e}"))?;
    stdin.flush().map_err(|e| format!("刷新语音指令失败：{e}"))
}

fn write_start_commands<W: Write>(
    input: &mut W,
    reused_worker: bool,
    start: serde_json::Value,
) -> Result<(), String> {
    if reused_worker {
        write_command(
            input,
            serde_json::json!({
                "version": 1,
                "request_id": "companion-restart-stop",
                "command": "stop"
            }),
        )?;
    }
    write_command(input, start)?;
    Ok(())
}

fn validate_voice_config(
    stt: Option<String>,
    language: Option<String>,
) -> Result<(String, String), String> {
    let stt = stt.filter(|s| !s.trim().is_empty()).unwrap_or_else(|| {
        std::env::var("FREEFALL_STT").unwrap_or_else(|_| "parakeet:v3".into())
    });
    if stt.len() > 256 || stt.contains('\n') || stt.contains('\r') {
        return Err("语音模型配置无效".into());
    }
    let language = language.unwrap_or_else(|| "zh".into());
    if language.len() > 16 || language.contains('\n') || language.contains('\r') {
        return Err("语音语言配置无效".into());
    }
    Ok((stt, language))
}

#[tauri::command]
pub fn start_voice_worker(
    app: AppHandle,
    state: State<'_, VoiceWorkerState>,
    stt: Option<String>,
    language: Option<String>,
) -> Result<VoiceWorkerStatus, String> {
    // Validate all user/config input before spawning a child.
    let (stt, language) = validate_voice_config(stt, language)?;

    let mut child_slot = state
        .child
        .lock()
        .map_err(|_| "语音进程锁异常".to_string())?;
    let mut stdin_slot = state
        .stdin
        .lock()
        .map_err(|_| "语音输入锁异常".to_string())?;

    // Reap a worker that exited between UI polls.
    let exited = match child_slot.as_mut() {
        Some(process) => process
            .try_wait()
            .map_err(|e| format!("检查语音进程状态失败：{e}"))?
            .is_some(),
        None => false,
    };
    if exited {
        child_slot.take();
        stdin_slot.take();
    }

    // Reuse a healthy worker after a model/device error; do not mistake a
    // live stdio process for an actively listening microphone.
    let reused_worker = child_slot.is_some();
    if child_slot.is_none() {
        let python = std::env::var("FREEFALL_PYTHON").unwrap_or_else(|_| "python".into());
        let mut command = Command::new(python);
        command
            .args(["-u", "-m", "freefall.audio.voice_worker"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(voice_worker_stderr())
            // The JSONL protocol is UTF-8 regardless of the Windows ANSI code page.
            .env("PYTHONIOENCODING", "utf-8")
            .env("PYTHONUTF8", "1");
        #[cfg(windows)]
        command.creation_flags(0x08000000); // CREATE_NO_WINDOW

        let mut child = command
            .spawn()
            .map_err(|e| format!("启动 Freefall 语音进程失败：{e}"))?;
        let stdin = child
            .stdin
            .take()
            .ok_or_else(|| "无法建立语音进程输入管道".to_string())?;
        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| "无法建立语音进程输出管道".to_string())?;
        let event_app = app.clone();
        thread::spawn(move || {
            let mut reader = BufReader::new(stdout);
            let mut bytes = Vec::with_capacity(1024);
            loop {
                match read_bounded_line(&mut reader, &mut bytes) {
                    Ok(None) => break,
                    Ok(Some(false)) => continue,
                    Ok(Some(true)) => {
                        // A malformed/legacy-codepage line must not kill the
                        // reader thread and silently disconnect later events.
                        if let Some(value) = decode_worker_event(&bytes) {
                            let event = value
                                .get("event")
                                .and_then(serde_json::Value::as_str)
                                .unwrap_or("unknown");
                            let state = value
                                .get("state")
                                .and_then(serde_json::Value::as_str)
                                .unwrap_or("-");
                            let code = value
                                .get("code")
                                .and_then(serde_json::Value::as_str)
                                .unwrap_or("-");
                            log_voice_worker(&format!(
                                "event={event} state={state} code={code}"
                            ));
                            let _ = event_app.emit("xiaoshen://voice-worker", value);
                        } else {
                            log_voice_worker("discarded malformed worker event");
                        }
                    }
                    Err(_) => break,
                }
            }
            // EOF means the output stream closed, not necessarily that the
            // child process exited. The authoritative state is Child::try_wait.
            log_voice_worker("worker stdout reached EOF");
            let _ = event_app.emit("xiaoshen://voice-worker-output-closed", ());
        });
        log_voice_worker(&format!("spawned worker pid={}", child.id()));
        *stdin_slot = Some(stdin);
        *child_slot = Some(child);
    }

    let worker_pid = child_slot.as_ref().map(Child::id);
    log_voice_worker(&format!(
        "start requested reused_worker={reused_worker} pid={worker_pid:?}"
    ));
    let input = stdin_slot.as_mut().ok_or_else(|| "语音进程输入管道不可用".to_string())?;
    // A previous start may have failed while leaving the JSONL worker alive.
    // Reset its voice task explicitly before asking it to start again.
    if reused_worker {
        log_voice_worker("sending stop before retry start");
    }
    let request_id = format!(
        "companion-start-{}",
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_millis()
    );
    let command = serde_json::json!({
        "version": 1, "request_id": request_id, "command": "start",
        "stt": stt, "language": language
    });
    write_start_commands(input, reused_worker, command)?;
    log_voice_worker("start command written to worker stdin");
    Ok(VoiceWorkerStatus {
        running: true,
        detail: "语音工作进程已启动，正在初始化语音服务".into(),
    })
}

fn stop_locked(
    child: &mut Option<Child>,
    stdin: &mut Option<ChildStdin>,
) -> Result<(), String> {
    if let Some(input) = stdin.as_mut() {
        let _ = write_command(input, serde_json::json!({
            "version": 1, "request_id": "companion-stop", "command": "shutdown"
        }));
    }
    // Closing stdin also releases a worker blocked waiting for its next command.
    stdin.take();
    if let Some(mut process) = child.take() {
        // Never let a hung recognizer freeze the Companion window on shutdown.
        // Give the worker a short graceful-exit window, then terminate it.
        let mut exited = false;
        for _ in 0..30 {
            match process.try_wait() {
                Ok(Some(_)) => {
                    exited = true;
                    break;
                }
                Ok(None) => thread::sleep(std::time::Duration::from_millis(100)),
                Err(_) => break,
            }
        }
        if !exited {
            let _ = process.kill();
        }
        let _ = process.wait();
    }
    Ok(())
}

#[tauri::command]
pub fn stop_voice_worker(
    state: State<'_, VoiceWorkerState>,
) -> Result<VoiceWorkerStatus, String> {
    let mut child = state
        .child
        .lock()
        .map_err(|_| "语音进程锁异常".to_string())?;
    let mut stdin = state
        .stdin
        .lock()
        .map_err(|_| "语音输入锁异常".to_string())?;
    stop_locked(&mut child, &mut stdin)?;
    Ok(VoiceWorkerStatus { running: false, detail: "语音工作进程已停止".into() })
}

#[tauri::command]
pub fn get_voice_worker_status(state: State<'_, VoiceWorkerState>) -> VoiceWorkerStatus {
    let mut child = match state.child.lock() {
        Ok(slot) => slot,
        Err(_) => {
            return VoiceWorkerStatus {
                running: false,
                detail: "语音进程状态锁异常".into(),
            };
        }
    };
    let exited = match child.as_mut() {
        Some(process) => process.try_wait().ok().flatten().is_some(),
        None => false,
    };
    if exited {
        child.take();
        if let Ok(mut stdin) = state.stdin.lock() {
            stdin.take();
        }
    }
    let running = child.is_some();
    VoiceWorkerStatus {
        running,
        detail: if running {
            "语音工作进程已启动".into()
        } else {
            "语音工作进程未运行".into()
        },
    }
}

impl Drop for VoiceWorkerState {
    fn drop(&mut self) {
        if let Ok(stdin) = self.stdin.get_mut() {
            stdin.take();
        }
        if let Ok(child) = self.child.get_mut() {
            if let Some(mut process) = child.take() {
                let _ = process.kill();
                let _ = process.wait();
            }
        }
    }
}
