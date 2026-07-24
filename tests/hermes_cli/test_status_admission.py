"""Admission control for the public dashboard status probe."""

import asyncio

import pytest

from hermes_cli import web_server


@pytest.fixture(autouse=True)
def _reset_status_state():
    web_server._status_reset_for_tests()
    yield
    web_server._status_reset_for_tests()


def test_identical_concurrent_status_polls_share_one_computation(monkeypatch):
    calls = {"n": 0}

    async def compute(profile=None):
        calls["n"] += 1
        await asyncio.sleep(0.05)
        return {"profile": profile or "default", "call": calls["n"]}

    monkeypatch.setattr(web_server, "_compute_status", compute)

    async def scenario():
        return await asyncio.gather(
            web_server.get_status(),
            web_server.get_status(),
            web_server.get_status(),
        )

    results = asyncio.run(scenario())
    assert calls["n"] == 1
    assert results == [results[0], results[0], results[0]]


def test_successful_status_is_reused_within_ttl(monkeypatch):
    calls = {"n": 0}

    async def compute(profile=None):
        calls["n"] += 1
        return {"profile": profile or "default", "call": calls["n"]}

    monkeypatch.setattr(web_server, "_compute_status", compute)

    async def scenario():
        first = await web_server.get_status()
        second = await web_server.get_status()
        return first, second

    first, second = asyncio.run(scenario())
    assert calls["n"] == 1
    assert second == first


def test_distinct_profile_status_scopes_do_not_share(monkeypatch):
    calls = []

    async def compute(profile=None):
        calls.append(profile)
        await asyncio.sleep(0)
        return {"profile": profile}

    monkeypatch.setattr(web_server, "_compute_status", compute)

    async def scenario():
        return await asyncio.gather(
            web_server.get_status("alpha"),
            web_server.get_status("beta"),
        )

    alpha, beta = asyncio.run(scenario())
    assert sorted(calls) == ["alpha", "beta"]
    assert alpha["profile"] == "alpha"
    assert beta["profile"] == "beta"
