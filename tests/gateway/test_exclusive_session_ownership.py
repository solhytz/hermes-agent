from types import SimpleNamespace
from typing import Any, cast

from gateway.config import GatewayConfig
from gateway.run import GatewayRunner
from hermes_cli import active_sessions


def test_gateway_exclusive_registry_failure_blocks_turn(monkeypatch):
    runner = object.__new__(GatewayRunner)
    monkeypatch.setattr(
        runner,
        "config",
        GatewayConfig(exclusive_durable_sessions=True),
        raising=False,
    )
    monkeypatch.setattr(runner, "_is_session_running", lambda session_key: False)
    monkeypatch.setattr(
        runner,
        "_active_session_limit_message",
        lambda session_key: None,
    )
    source = cast(
        Any,
        SimpleNamespace(
            platform=SimpleNamespace(value="discord"),
            chat_id="channel-1",
            user_id="user-1",
        ),
    )

    def _raise(**_kwargs):
        raise RuntimeError("registry unavailable")

    monkeypatch.setattr(active_sessions, "try_acquire_active_session", _raise)

    lease, message = runner._claim_active_session_slot(
        "exclusive-session",
        source,
    )

    assert lease is None
    assert message == active_sessions.exclusive_session_unavailable_message()
