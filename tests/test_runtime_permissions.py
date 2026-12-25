import asyncio
from types import SimpleNamespace

from freefall.runtime.permissions import PermissionManager
from freefall.safety.gate import Verdict


def test_preview_mode_denies_every_mutating_command():
    async def run():
        manager = PermissionManager(mode="preview")
        result = await manager.authorize(
            SimpleNamespace(verb="click", args={}),
            Verdict("allow", "low risk"),
            None,
        )
        assert result.action == "deny"
        assert "preview-only" in result.reason

    asyncio.run(run())


def test_per_action_mode_asks_and_requires_explicit_approval():
    async def run():
        manager = PermissionManager(mode="per_action")
        asked = []

        async def confirm(command, verdict):
            asked.append(command.verb)
            return True

        result = await manager.authorize(
            SimpleNamespace(verb="click", args={}),
            Verdict("confirm", "needs approval"),
            confirm,
        )
        assert asked == ["click"]
        assert result.action == "allow"
        assert result.confirmed is True

    asyncio.run(run())


def test_continuous_mode_skips_ordinary_prompts_but_not_forced_confirmations():
    async def run():
        manager = PermissionManager(mode="continuous")
        calls = []

        async def confirm(command, verdict):
            calls.append(command.verb)
            return False

        ordinary = await manager.authorize(
            SimpleNamespace(verb="click", args={}),
            Verdict("confirm", "ordinary risk"),
            confirm,
        )
        critical = await manager.authorize(
            SimpleNamespace(verb="press", args={"keys": ["enter"]}),
            Verdict("confirm", "payment", force=True),
            confirm,
        )

        assert ordinary.action == "allow"
        assert "continuous session permission" in ordinary.reason
        assert critical.action == "deny"
        assert calls == ["press"]

    asyncio.run(run())


def test_permission_deny_is_never_overridden_by_continuous_mode():
    async def run():
        manager = PermissionManager(mode="continuous")
        result = await manager.authorize(
            SimpleNamespace(verb="type", args={"text": "dangerous"}),
            Verdict("deny", "hard deny"),
            None,
        )
        assert result.action == "deny"
        assert result.reason == "hard deny"

    asyncio.run(run())


def test_revoke_invalidates_continuous_permission_and_increments_generation():
    manager = PermissionManager(mode="continuous")
    before = manager.snapshot()
    after = manager.revoke()

    assert before.granted is True
    assert before.mode == "continuous"
    assert after.granted is False
    assert after.mode == "preview"
    assert after.generation == before.generation + 1


def test_permission_manager_rejects_unknown_mode_and_non_session_scope():
    import pytest

    with pytest.raises(ValueError):
        PermissionManager(mode="unrestricted")
    with pytest.raises(ValueError):
        PermissionManager(scope="permanent")



def test_safety_gate_continuous_mode_bypasses_ordinary_prompt_but_not_forced_prompt():
    from freefall.commands import Command
    from freefall.safety.gate import SafetyGate

    async def run():
        manager = PermissionManager(mode="continuous")
        prompts = []

        async def confirm(command, verdict):
            prompts.append(command.verb)
            return True

        gate = SafetyGate(live=True, permission_manager=manager, confirm=confirm)
        ordinary = await gate.finalize(
            Command(verb="click", args={}, raw="click"),
            Verdict("confirm", "ordinary risk"),
        )
        forced = await gate.finalize(
            Command(verb="click", args={}, raw="click"),
            Verdict("confirm", "payment", force=True),
        )

        assert ordinary.action == "allow"
        assert "continuous session permission" in ordinary.reason
        assert forced.action == "allow"
        assert forced.confirmed is True
        assert prompts == ["click"]

    asyncio.run(run())


def test_safety_gate_preview_mode_blocks_even_low_risk_allow_verdict():
    from freefall.commands import Command
    from freefall.safety.gate import SafetyGate

    async def run():
        gate = SafetyGate(live=True, permission_manager=PermissionManager(mode="preview"))
        result = await gate.finalize(
            Command(verb="click", args={}, raw="click"),
            Verdict("allow", "low risk"),
        )
        assert result.action == "deny"

    asyncio.run(run())


def test_revoke_while_waiting_for_per_action_confirmation_denies_stale_approval():
    async def run():
        manager = PermissionManager(mode="per_action")
        entered = asyncio.Event()
        release = asyncio.Event()

        async def confirm(command, verdict):
            entered.set()
            await release.wait()
            return True

        pending = asyncio.create_task(manager.authorize(
            SimpleNamespace(verb="click", args={}),
            Verdict("confirm", "ordinary risk"),
            confirm,
        ))
        await entered.wait()
        manager.revoke()
        release.set()
        result = await pending

        assert result.action == "deny"
        assert "revoked" in result.reason

    asyncio.run(run())
