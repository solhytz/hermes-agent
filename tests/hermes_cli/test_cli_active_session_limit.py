from cli import HermesCLI
from hermes_cli import active_sessions
from hermes_cli.active_sessions import (
    active_session_registry_snapshot,
    try_acquire_active_session,
)


def test_cli_claim_active_session_respects_global_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / ".hermes"))
    cfg = {"max_concurrent_sessions": 1}
    held, message = try_acquire_active_session(
        session_id="held-session",
        surface="tui",
        config=cfg,
    )
    assert message is None
    assert held is not None

    cli = object.__new__(HermesCLI)
    cli.session_id = "new-cli-session"
    cli.config = cfg
    cli._active_session_lease = None
    printed: list[str] = []
    cli._console_print = lambda text: printed.append(text)

    try:
        assert cli._claim_active_session("cli") is False
        assert len(printed) == 1
        assert "active session limit (1/1)" in printed[0]
        # Names the holding surface ("tui"), not the blocked one.
        assert "Held by: tui" in printed[0]

        held.release()

        assert cli._claim_active_session("cli") is True
        assert [entry["session_id"] for entry in active_session_registry_snapshot()] == [
            "new-cli-session"
        ]
    finally:
        held.release()
        cli._release_active_session()


def test_cli_exclusive_registry_failure_blocks_turn(monkeypatch):
    cli = object.__new__(HermesCLI)
    cli.session_id = "exclusive-session"
    cli.config = {"exclusive_durable_sessions": True}
    cli._active_session_lease = None
    printed: list[str] = []
    cli._console_print = lambda text: printed.append(text)

    def _raise(**_kwargs):
        raise RuntimeError("registry unavailable")

    monkeypatch.setattr(active_sessions, "try_acquire_active_session", _raise)

    assert cli._claim_active_session("cli") is False
    assert len(printed) == 1
    assert "could not enforce exclusive session ownership" in printed[0]
