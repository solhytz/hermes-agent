from contextlib import contextmanager
from types import SimpleNamespace

from hermes_cli import active_sessions
from hermes_constants import get_hermes_home_override
from tui_gateway import server


def test_tui_exclusive_registry_failure_blocks_turn(monkeypatch):
    monkeypatch.setattr(
        server,
        "_load_active_session_config",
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


def test_profile_scoped_registry_claim_and_release(monkeypatch, tmp_path):
    expected_home = str(tmp_path)
    original_home = get_hermes_home_override()
    seen = {}

    class Lease:
        exclusive_durable_sessions = True
        released = False
        session_id = "profile-session"

        def release(self):
            seen["release_home"] = str(get_hermes_home_override() or "")
            self.released = True

    def _load_active_session_config():
        seen["claim_home"] = str(get_hermes_home_override() or "")
        return {"exclusive_durable_sessions": True}

    def _claim(**kwargs):
        seen["config"] = kwargs["config"]
        return Lease(), None

    monkeypatch.setattr(
        server, "_load_active_session_config", _load_active_session_config
    )
    monkeypatch.setattr(active_sessions, "try_acquire_active_session", _claim)
    session = {
        "session_key": "profile-session",
        "profile_home": expected_home,
        "source": "tui",
    }

    assert server._ensure_active_session_slot("ui-profile", session) is None
    assert seen["claim_home"] == expected_home
    assert seen["config"]["exclusive_durable_sessions"] is True
    assert get_hermes_home_override() == original_home

    server._release_active_session_slot(session)

    assert seen["release_home"] == expected_home
    assert get_hermes_home_override() == original_home


def test_profile_scoped_registry_transfer(monkeypatch, tmp_path):
    expected_home = str(tmp_path)
    original_home = get_hermes_home_override()
    seen = {}
    lease = SimpleNamespace(
        exclusive_durable_sessions=True,
        released=False,
        session_id="old-session",
    )

    def _transfer(current_lease, *, session_id, metadata):
        seen["home"] = str(get_hermes_home_override() or "")
        seen["lease"] = current_lease
        seen["session_id"] = session_id
        return True

    monkeypatch.setattr(active_sessions, "transfer_active_session", _transfer)
    session = {
        "active_session_lease": lease,
        "profile_home": expected_home,
        "session_key": "old-session",
        "source": "tui",
    }

    assert server._transfer_active_session_slot(
        "ui-profile", session, new_session_id="new-session"
    )
    assert seen == {
        "home": expected_home,
        "lease": lease,
        "session_id": "new-session",
    }
    assert get_hermes_home_override() == original_home


def test_popped_session_lease_remains_live_until_teardown_finishes(monkeypatch):
    lease_id = "lease-in-finalization"
    lease = SimpleNamespace(lease_id=lease_id)
    session = {
        "active_session_lease": lease,
        "session_key": "closing-session",
    }
    seen = {"calls": []}

    def _release_orphans(live_lease_ids, *, strict=False):
        seen["calls"].append((set(live_lease_ids), strict))
        return 0

    monkeypatch.setattr(active_sessions, "release_orphaned_leases", _release_orphans)
    monkeypatch.setattr(
        server,
        "_load_active_session_config",
        lambda: {"exclusive_durable_sessions": True},
    )
    with server._sessions_lock:
        server._sessions["closing-ui"] = session
    try:
        popped = server._pop_session_by_id("closing-ui")
        assert popped is session
        assert lease_id in server._finalizing_active_session_lease_ids

        server._reclaim_orphaned_leases()

        assert any(
            lease_id in live and strict is True for live, strict in seen["calls"]
        )
        monkeypatch.setattr(server, "_teardown_session", lambda *_a, **_k: None)
        assert server._teardown_popped_session(popped, end_reason="tui_shutdown")
        assert lease_id not in server._finalizing_active_session_lease_ids
        assert "_teardown_lease_id" not in session
    finally:
        with server._sessions_lock:
            server._sessions.pop("closing-ui", None)
            server._finalizing_active_session_lease_ids.discard(lease_id)
            server._finalizing_active_session_lease_scopes.pop(lease_id, None)


def test_finalize_policy_resolution_failure_is_fail_closed(monkeypatch):
    def _raise():
        raise RuntimeError("config unavailable")

    monkeypatch.setattr(server, "_load_active_session_config", _raise)

    assert server._exclusive_durable_sessions_enabled({}) is True


def test_malformed_profile_config_blocks_claim_and_finalization(tmp_path):
    (tmp_path / "config.yaml").write_text("gateway: [\n", encoding="utf-8")
    session = {
        "session_key": "malformed-config-session",
        "profile_home": str(tmp_path),
        "source": "tui",
    }

    lease, message = server._claim_active_session_slot(
        session["session_key"],
        live_session_id="ui-malformed",
        session=session,
    )

    assert lease is None
    assert message == active_sessions.exclusive_session_unavailable_message()
    assert server._exclusive_durable_sessions_enabled(session) is True


def test_cold_resume_reopens_only_after_matching_lease_claim(monkeypatch):
    events = []

    class Lease:
        lease_id = "resume-lease"
        session_id = "cold-session"
        exclusive_durable_sessions = True
        released = False

        def release(self):
            self.released = True
            events.append(("release",))

    class DB:
        def reopen_session(self, session_id):
            events.append(("reopen", session_id))

    @contextmanager
    def _session_db(_session):
        yield DB()

    def _claim(*_args, **_kwargs):
        events.append(("claim",))
        return Lease(), None

    monkeypatch.setattr(server, "_claim_active_session_slot", _claim)
    monkeypatch.setattr(server, "_session_db", _session_db)
    session = {
        "session_key": "cold-session",
        "source": "tui",
        "_resume_reopen_pending": True,
        "active_session_lease": None,
    }

    assert events == []
    assert server._ensure_active_session_slot("ui-cold", session) is None
    assert events == [("claim",), ("reopen", "cold-session")]
    assert "_resume_reopen_pending" not in session
    assert server._ensure_active_session_slot("ui-cold", session) is None
    assert events == [("claim",), ("reopen", "cold-session")]


def test_orphan_reclaimer_visits_each_profile_registry(monkeypatch, tmp_path):
    home_a = str(tmp_path / "profile-a")
    home_b = str(tmp_path / "profile-b")
    lease_a = SimpleNamespace(lease_id="lease-a")
    calls = {}
    original_scopes = set(server._active_session_registry_scopes)

    def _release_orphans(live_lease_ids, *, strict=False):
        scope = str(get_hermes_home_override() or "")
        calls[scope] = (set(live_lease_ids), strict)
        return 0

    monkeypatch.setattr(active_sessions, "release_orphaned_leases", _release_orphans)
    monkeypatch.setattr(
        server,
        "_load_active_session_config",
        lambda: {"exclusive_durable_sessions": True},
    )
    with server._sessions_lock:
        server._sessions["profile-a-ui"] = {
            "profile_home": home_a,
            "active_session_lease": lease_a,
        }
        # A failed release has already popped the lease, but the live record's
        # profile scope must still be reconciled with an empty live-id set.
        server._sessions["profile-b-ui"] = {
            "profile_home": home_b,
            "active_session_lease": None,
        }
    try:
        server._reclaim_orphaned_leases()
        assert calls[home_a] == ({"lease-a"}, True)
        assert calls[home_b] == (set(), True)
    finally:
        with server._sessions_lock:
            server._sessions.pop("profile-a-ui", None)
            server._sessions.pop("profile-b-ui", None)
            server._active_session_registry_scopes.clear()
            server._active_session_registry_scopes.update(original_scopes)


def test_exclusive_lease_must_match_the_durable_session(monkeypatch):
    monkeypatch.setattr(server, "_exclusive_durable_sessions_enabled", lambda _s: True)
    session = {
        "session_key": "target-session",
        "agent": None,
        "active_session_lease": SimpleNamespace(
            exclusive_durable_sessions=True,
            released=False,
            session_id="different-session",
        ),
    }

    assert server._session_has_durable_write_authority(session) is False


def _quiet_finalize_side_effects(monkeypatch):
    monkeypatch.setattr(server, "_notify_session_boundary", lambda *a, **k: None)
    monkeypatch.setattr("hermes_cli.lifecycle.invoke_hook", lambda *a, **k: None)
    monkeypatch.setattr("tools.async_delegation.interrupt_for_session", lambda **k: None)
    monkeypatch.setattr("tools.approval.unregister_gateway_notify", lambda *_a, **_k: None)


def test_unleased_exclusive_teardown_cannot_mutate_durable_row(monkeypatch):
    """A duplicate resumed window stays read-only through AIAgent.close()."""
    events = []

    class DB:
        def get_session(self, _session_id):
            return {"source": "tui"}

        def end_session(self, session_id, reason):
            events.append(("end", session_id, reason))

    @contextmanager
    def session_db(_session):
        yield DB()

    class Agent:
        session_id = "shared-session"
        model = "test"
        platform = "tui"
        _session_messages = [{"role": "user", "content": "already durable"}]
        _end_session_on_close = True

        def _persist_session(self, _snapshot):
            events.append(("persist",))

        def commit_memory_session(self, _history):
            events.append(("memory",))

        def close(self):
            events.append(("close",))
            if self._end_session_on_close:
                events.append(("end", self.session_id, "agent_close"))

    agent = Agent()
    session = {
        "active_session_lease": None,
        "agent": agent,
        "history": [],
        "history_lock": None,
        "session_key": "shared-session",
        "source": "tui",
    }
    monkeypatch.setattr(server, "_exclusive_durable_sessions_enabled", lambda _s: True)
    monkeypatch.setattr(server, "_session_db", session_db)
    _quiet_finalize_side_effects(monkeypatch)

    server._teardown_session(session, end_reason="tui_shutdown")

    assert events == [("close",)]
    assert agent._end_session_on_close is False
    assert session["_finalized"] is True


def test_exclusive_finalize_holds_lease_until_after_durable_writes(monkeypatch):
    """No second writer may acquire the row while final persistence is running."""
    events = []

    class Lease:
        exclusive_durable_sessions = True
        released = False
        session_id = "shared-session"

        def release(self):
            events.append(("release",))
            self.released = True

    class DB:
        def get_session(self, _session_id):
            return {"source": "tui"}

        def end_session(self, session_id, reason):
            events.append(("end", session_id, reason))

    @contextmanager
    def session_db(_session):
        yield DB()

    class Agent:
        session_id = "shared-session"
        model = "test"
        platform = "tui"
        _session_messages = [{"role": "user", "content": "new durable tail"}]
        _end_session_on_close = True

        def _persist_session(self, _snapshot):
            events.append(("persist",))

        def commit_memory_session(self, _history):
            return None

        def close(self):
            events.append(("close",))
            if self._end_session_on_close:
                events.append(("end", self.session_id, "agent_close"))

    agent = Agent()
    session = {
        "active_session_lease": Lease(),
        "agent": agent,
        "history": [],
        "history_lock": None,
        "session_key": "shared-session",
        "source": "tui",
    }
    monkeypatch.setattr(server, "_session_db", session_db)
    _quiet_finalize_side_effects(monkeypatch)

    server._teardown_session(session, end_reason="tui_shutdown")

    assert events == [
        ("persist",),
        ("end", "shared-session", "tui_shutdown"),
        ("release",),
        ("close",),
    ]
    assert agent._end_session_on_close is False
    assert "active_session_lease" not in session
