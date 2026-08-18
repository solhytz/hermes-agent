from __future__ import annotations

import io
import threading
from types import SimpleNamespace

from hermes_cli.dashboard_auth.principal import AuthenticatedPrincipal
from tui_gateway import server
from tui_gateway.compute_host import ComputeHost
from tui_gateway.authenticated_principal_context import (
    authenticated_speaker_system_note,
    bind_authenticated_principal,
    current_authenticated_principal,
    principal_from_frame,
    principal_from_transport,
    principal_to_frame,
    reset_authenticated_principal,
)
from tui_gateway.transport import bind_transport, reset_transport


def _sam() -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        author_id="sam",
        display_name="Sam",
        profile_key="sam",
        provider="nous",
        subject="opaque-sub-sam",
    )


def test_bind_and_reset_are_context_local() -> None:
    assert current_authenticated_principal() is None
    token = bind_authenticated_principal(_sam())
    try:
        assert current_authenticated_principal() == _sam()
    finally:
        reset_authenticated_principal(token)
    assert current_authenticated_principal() is None


def test_transport_principal_uses_immutable_server_property() -> None:
    principal = _sam()
    assert principal_from_transport(SimpleNamespace(principal=principal)) == principal
    assert principal_from_transport(SimpleNamespace()) is None
    assert principal_from_transport(None) is None


def test_compute_frame_round_trip_preserves_full_provenance() -> None:
    payload = principal_to_frame(_sam())
    assert payload == _sam().ticket_dict()
    assert principal_from_frame(payload) == _sam()
    assert principal_to_frame(None) is None
    assert principal_from_frame(None) is None


def test_model_speaker_note_is_public_and_server_authored() -> None:
    note = authenticated_speaker_system_note(_sam())
    assert "current human speaker is Sam" in note
    assert "author_id=sam" in note
    assert "server-generated" in note
    assert "opaque-sub-sam" not in note
    assert "provider" not in note
    assert authenticated_speaker_system_note(None) == ""


def test_compute_host_turn_frame_snapshots_principal() -> None:
    session = {
        "history_lock": threading.Lock(),
        "history": [],
        "history_version": 0,
        "attached_images": [],
        "session_key": "durable-session",
        "cols": 80,
        "cwd": "/tmp",
        "source": "desktop",
    }
    frame = server._compute_host_turn_frame(
        "rid",
        "sid",
        session,
        "hello",
        principal=_sam(),
    )
    assert frame["authenticated_principal"] == _sam().ticket_dict()


def test_prompt_acceptance_uses_transport_principal_not_rpc_params(monkeypatch) -> None:
    frames = []

    class Supervisor:
        def submit_turn(self, frame, *, on_complete=None):
            frames.append(frame)
            return frame["request_id"]

    session = {
        "agent": None,
        "agent_ready": threading.Event(),
        "history_lock": threading.Lock(),
        "history": [],
        "history_version": 0,
        "attached_images": [],
        "session_key": "durable-session",
        "cols": 80,
        "cwd": "/tmp",
        "running": False,
        "transport": None,
    }
    server._sessions["sid-principal"] = session
    monkeypatch.setattr(
        server,
        "_load_cfg",
        lambda: {"dashboard": {"turn_isolation": True}},
    )
    monkeypatch.setattr(
        server,
        "_get_compute_host_supervisor",
        lambda _cfg=None: Supervisor(),
    )
    forged = AuthenticatedPrincipal(
        author_id="sol",
        display_name="Sol",
        profile_key="sol",
        provider="nous",
        subject="forged-client-value",
    )
    transport_token = bind_transport(SimpleNamespace(principal=_sam()))
    try:
        response = server.handle_request({
            "id": "rid",
            "method": "prompt.submit",
            "params": {
                "session_id": "sid-principal",
                "text": "hello",
                "authenticated_principal": forged.ticket_dict(),
                "author_id": "sol",
            },
        })
    finally:
        reset_transport(transport_token)
        server._sessions.pop("sid-principal", None)

    assert response["result"]["status"] == "streaming"
    assert frames[0]["authenticated_principal"] == _sam().ticket_dict()


def test_compute_host_reconstructs_principal_for_turn_worker(monkeypatch) -> None:
    host = ComputeHost(stdout=io.StringIO(), max_workers=1, heartbeat_secs=0)
    captured = []
    session = {
        "agent": SimpleNamespace(),
        "history_lock": threading.Lock(),
        "history": [],
        "history_version": 0,
        "session_key": "durable-session",
        "running": False,
        "last_active": 0,
    }
    monkeypatch.setattr(host, "_ensure_server_session", lambda _server, _frame: session)
    monkeypatch.setattr(server, "_ensure_session_db_row", lambda _session: None)
    monkeypatch.setattr(server, "_persist_branch_seed", lambda _session: None)
    monkeypatch.setattr(
        server,
        "_run_prompt_submit",
        lambda rid, sid, sess, text, *, principal=None, **_kwargs: captured.append(principal),
    )
    monkeypatch.setattr(server, "_session_info", lambda *_args, **_kwargs: {})
    try:
        host._run_real_turn({
            "sid": "sid",
            "request_id": "rid",
            "session_key": "durable-session",
            "text": "hello",
            "authenticated_principal": _sam().ticket_dict(),
        })
    finally:
        host.close()

    assert captured == [_sam()]


def test_turn_worker_binds_and_resets_snapshotted_principal(
    monkeypatch, tmp_path
) -> None:
    seen = []
    seen_ephemeral = []
    profile_path = tmp_path / "users" / "sam" / "USER.md"
    profile_path.parent.mkdir(parents=True)
    profile_path.write_text("Sam prefers warmer product context.", encoding="utf-8")

    class ImmediateThread:
        def __init__(self, target=None, **_kwargs):
            self.target = target

        def start(self):
            self.target()

        def is_alive(self):
            return False

    def run_conversation(*_args, **_kwargs):
        seen.append(current_authenticated_principal())
        seen_ephemeral.append(agent.ephemeral_system_prompt)
        return {"messages": [], "final_response": ""}

    agent = SimpleNamespace(
        clear_interrupt=lambda: None,
        ephemeral_system_prompt="existing ephemeral context",
        interim_assistant_callback=None,
        run_conversation=run_conversation,
    )
    session = {
        "agent": agent,
        "history_lock": threading.Lock(),
        "history": [],
        "history_version": 0,
        "attached_images": [],
        "session_key": "durable-session",
        "cols": 80,
        "cwd": "/tmp",
        "profile_home": str(tmp_path),
        "running": True,
    }
    monkeypatch.setattr(server.threading, "Thread", ImmediateThread)
    monkeypatch.setattr(server, "_emit", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(server, "_wire_callbacks", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        server, "_sync_agent_model_with_config", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(server, "_register_session_cwd", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(server, "_session_info", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(server, "_drain_queued_prompt", lambda *_args, **_kwargs: False)

    server._run_prompt_submit(
        "rid",
        "sid",
        session,
        "hello",
        principal=_sam(),
    )

    assert seen == [_sam()]
    assert "existing ephemeral context" in seen_ephemeral[0]
    assert "current human speaker is Sam" in seen_ephemeral[0]
    assert "Sam prefers warmer product context." in seen_ephemeral[0]
    assert agent.ephemeral_system_prompt == "existing ephemeral context"
    assert current_authenticated_principal() is None
