"""Backend sidebar admission-control regressions."""

import asyncio
import threading
import time

import pytest
from fastapi.testclient import TestClient

from hermes_cli import web_server


@pytest.fixture()
def client(_isolate_hermes_home):
    from hermes_cli.web_server import _SESSION_HEADER_NAME, _SESSION_TOKEN, app

    web_server._sidebar_reset_for_tests()
    test_client = TestClient(app)
    test_client.headers[_SESSION_HEADER_NAME] = _SESSION_TOKEN
    yield test_client
    web_server._sidebar_reset_for_tests()


def _payload(total=0):
    return {
        "recents": {"sessions": [], "total": total, "profile_totals": {}},
        "cron": {"sessions": []},
        "messaging": {"sessions": [], "total": 0},
        "errors": [],
    }


def _get(client, **params):
    return client.get("/api/profiles/sessions/sidebar", params=params)


def test_two_identical_concurrent_requests_run_one_computation(client, monkeypatch):
    calls = {"n": 0}

    def slow_compute(params, cancel_event, deadline):
        calls["n"] += 1
        time.sleep(0.4)
        return _payload()

    monkeypatch.setattr(web_server, "_compute_profiles_sessions_sidebar", slow_compute)
    results = []

    def hit():
        results.append(_get(client).status_code)

    first = threading.Thread(target=hit)
    second = threading.Thread(target=hit)
    first.start()
    time.sleep(0.05)
    second.start()
    first.join(timeout=5)
    second.join(timeout=5)

    assert sorted(results) == [200, 200]
    assert calls["n"] == 1
    metrics = web_server._sidebar_metrics_snapshot()
    assert metrics["single_flight_hits"] >= 1
    assert metrics["computations"] == 1


def test_fresh_snapshot_served_from_cache_within_ttl(client, monkeypatch):
    calls = {"n": 0}

    def compute(params, cancel_event, deadline):
        calls["n"] += 1
        return _payload()

    monkeypatch.setattr(web_server, "_compute_profiles_sessions_sidebar", compute)

    assert _get(client).status_code == 200
    assert _get(client).status_code == 200
    assert calls["n"] == 1
    assert web_server._sidebar_metrics_snapshot()["snapshot_hits"] >= 1


def test_distinct_parameter_sets_do_not_share_results(client, monkeypatch):
    seen = []

    def compute(params, cancel_event, deadline):
        seen.append(params["recents_profile"])
        return _payload(total=len(seen))

    monkeypatch.setattr(web_server, "_compute_profiles_sessions_sidebar", compute)

    alpha = _get(client, recents_profile="alpha").json()
    beta = _get(client, recents_profile="beta").json()
    assert seen == ["alpha", "beta"]
    assert alpha["recents"]["total"] == 1
    assert beta["recents"]["total"] == 2


def test_over_ceiling_request_is_rejected_with_retry_after(client, monkeypatch):
    release = threading.Event()

    def blocking_compute(params, cancel_event, deadline):
        release.wait(timeout=5)
        return _payload()

    monkeypatch.setattr(web_server, "_compute_profiles_sessions_sidebar", blocking_compute)
    codes = {}

    def hit(name, profile):
        codes[name] = _get(client, recents_profile=profile).status_code

    threads = [
        threading.Thread(target=hit, args=("a", "p1")),
        threading.Thread(target=hit, args=("b", "p2")),
    ]
    for thread in threads:
        thread.start()
        time.sleep(0.05)

    overload = _get(client, recents_profile="p3")
    assert overload.status_code == 429
    assert overload.headers.get("Retry-After")
    assert web_server._sidebar_metrics_snapshot()["rejected_overload"] >= 1

    release.set()
    for thread in threads:
        thread.join(timeout=5)
    assert codes == {"a": 200, "b": 200}


def test_real_compute_uses_lightweight_enumeration_and_bounded_ops(
    tmp_path, monkeypatch, _isolate_hermes_home
):
    from hermes_state import SessionDB

    profiles = []
    for name in ("default", "alpha", "beta"):
        home = tmp_path / name
        home.mkdir()
        db = SessionDB(db_path=home / "state.db")
        db.create_session(f"{name}-s1", source="desktop")
        db.append_message(f"{name}-s1", "user", content="hi")
        db.close()
        profiles.append((name, home))

    heavy = {"list_profiles": 0}

    def forbidden_list_profiles():
        heavy["list_profiles"] += 1
        return []

    monkeypatch.setattr(
        web_server.profiles_module, "profiles_to_serve", lambda multiplex: profiles
    )
    monkeypatch.setattr(
        web_server.profiles_module, "list_profiles", forbidden_list_profiles
    )

    web_server._sidebar_reset_for_tests()
    payload = web_server._compute_profiles_sessions_sidebar(
        {
            "recents_profile": "all",
            "recents_limit": 20,
            "recents_exclude": "",
            "cron_limit": 50,
            "messaging_limit": 100,
            "messaging_exclude": "",
            "recents_total_mode": "exact",
        },
        threading.Event(),
        time.monotonic() + 30,
    )

    assert heavy["list_profiles"] == 0
    assert {session["profile"] for session in payload["recents"]["sessions"]} == {
        "default",
        "alpha",
        "beta",
    }
    assert payload["recents"]["total"] == 3
    assert payload["recents"]["has_more"] is False
    assert 0 < web_server._sidebar_metrics_snapshot()["last_db_ops"] <= 12


def test_total_mode_none_skips_counts_and_reports_has_more(
    tmp_path, monkeypatch, _isolate_hermes_home
):
    from hermes_state import SessionDB

    home = tmp_path / "default"
    home.mkdir()
    db = SessionDB(db_path=home / "state.db")
    for index in range(4):
        session_id = f"s{index}"
        db.create_session(session_id, source="desktop")
        db.append_message(session_id, "user", content=f"m{index}")
    db.close()

    count_calls = {"n": 0}
    real_count = SessionDB.session_count

    def counting_session_count(self, *args, **kwargs):
        count_calls["n"] += 1
        return real_count(self, *args, **kwargs)

    monkeypatch.setattr(SessionDB, "session_count", counting_session_count)
    monkeypatch.setattr(
        web_server.profiles_module,
        "profiles_to_serve",
        lambda multiplex: [("default", home)],
    )

    web_server._sidebar_reset_for_tests()
    payload = web_server._compute_profiles_sessions_sidebar(
        {
            "recents_profile": "all",
            "recents_limit": 2,
            "recents_exclude": "",
            "cron_limit": 50,
            "messaging_limit": 100,
            "messaging_exclude": "",
            "recents_total_mode": "none",
        },
        threading.Event(),
        time.monotonic() + 30,
    )

    assert count_calls["n"] == 0
    assert payload["recents"]["has_more"] is True
    assert len(payload["recents"]["sessions"]) == 2
    assert "total" not in payload["recents"]


def test_last_waiter_disconnect_sets_cancel_event(monkeypatch, _isolate_hermes_home):
    web_server._sidebar_reset_for_tests()
    started = threading.Event()
    observed = {}

    def compute(params, cancel_event, deadline):
        started.set()
        cancel_event.wait(timeout=5)
        observed["cancelled"] = cancel_event.is_set()
        raise web_server._SidebarComputationCancelled()

    monkeypatch.setattr(web_server, "_compute_profiles_sessions_sidebar", compute)

    class _FakeRequest:
        def __init__(self):
            self.disconnected = False

        async def is_disconnected(self):
            return self.disconnected

    async def scenario():
        request = _FakeRequest()
        endpoint = asyncio.create_task(
            web_server.get_profiles_sessions_sidebar(request)
        )
        await asyncio.to_thread(started.wait, 3)
        request.disconnected = True
        response = await asyncio.wait_for(endpoint, timeout=5)
        assert response.status_code == 204
        for _ in range(200):
            if web_server._sidebar_metrics_snapshot()["cancelled"] >= 1:
                break
            await asyncio.sleep(0.02)

    asyncio.run(scenario())

    assert observed.get("cancelled") is True
    assert web_server._sidebar_metrics_snapshot()["cancelled"] >= 1
    assert web_server._sidebar_metrics_snapshot()["active"] == 0


def test_metrics_snapshot_contains_only_numeric_operational_fields():
    snapshot = web_server._sidebar_metrics_snapshot()
    assert isinstance(snapshot["numeric_fds"], int)
    assert snapshot["numeric_fds"] != 0
    for key in (
        "computations",
        "single_flight_hits",
        "snapshot_hits",
        "rejected_overload",
        "cancelled",
        "active",
        "last_duration_ms",
        "last_db_ops",
    ):
        assert key in snapshot
    assert all(isinstance(value, int) for value in snapshot.values())
