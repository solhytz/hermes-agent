from hermes_cli import active_sessions
from tui_gateway import server


def test_tui_exclusive_registry_failure_blocks_turn(monkeypatch):
    monkeypatch.setattr(
        server,
        "_load_cfg",
        lambda: {"exclusive_durable_sessions": True},
    )

    def _raise(**_kwargs):
        raise RuntimeError("registry unavailable")

    monkeypatch.setattr(active_sessions, "try_acquire_active_session", _raise)

    lease, message = server._claim_active_session_slot(
        "exclusive-session",
        live_session_id="ui-1",
    )

    assert lease is None
    assert message == active_sessions.exclusive_session_unavailable_message()