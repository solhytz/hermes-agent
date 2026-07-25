from __future__ import annotations

import json

from hermes_cli.dashboard_auth.principal import AuthenticatedPrincipal
from hermes_constants import reset_hermes_home_override, set_hermes_home_override
from tools.memory_tool import MemoryStore, memory_tool
from tui_gateway.authenticated_principal_context import (
    authenticated_user_profile_path,
    authenticated_user_system_context,
    bind_authenticated_principal,
    reset_authenticated_principal,
)


def _principal(name: str) -> AuthenticatedPrincipal:
    key = name.lower()
    return AuthenticatedPrincipal(
        author_id=key,
        display_name=name,
        profile_key=key,
        provider="nous",
        subject=f"opaque-{key}-subject",
    )


def test_authenticated_context_loads_only_current_speakers_profile(tmp_path) -> None:
    sol_path = tmp_path / "users" / "sol" / "USER.md"
    sam_path = tmp_path / "users" / "sam" / "USER.md"
    sol_path.parent.mkdir(parents=True)
    sam_path.parent.mkdir(parents=True)
    sol_path.write_text("Sol prefers terse technical answers.", encoding="utf-8")
    sam_path.write_text("Sam prefers warmer product context.", encoding="utf-8")

    home_token = set_hermes_home_override(tmp_path)
    try:
        context = authenticated_user_system_context(_principal("Sam"))
    finally:
        reset_hermes_home_override(home_token)

    assert "current human speaker is Sam" in context
    assert "Sam prefers warmer product context." in context
    assert "Sol prefers terse technical answers." not in context
    assert "opaque-sam-subject" not in context
    assert (
        authenticated_user_profile_path(_principal("Sam"), hermes_home=tmp_path)
        == sam_path
    )


def test_missing_profile_degrades_to_authenticated_identity(tmp_path) -> None:
    home_token = set_hermes_home_override(tmp_path)
    try:
        context = authenticated_user_system_context(_principal("Sam"))
    finally:
        reset_hermes_home_override(home_token)

    assert "current human speaker is Sam" in context
    assert "Authenticated profile for Sam" not in context


def test_user_memory_writes_to_authenticated_speakers_document(tmp_path) -> None:
    home_token = set_hermes_home_override(tmp_path)
    store = MemoryStore()
    sam_token = bind_authenticated_principal(_principal("Sam"))
    try:
        sam_result = json.loads(
            memory_tool(
                action="add",
                target="user",
                content="Sam prefers concise business framing.",
                store=store,
            )
        )
    finally:
        reset_authenticated_principal(sam_token)

    sol_token = bind_authenticated_principal(_principal("Sol"))
    try:
        sol_result = json.loads(
            memory_tool(
                action="add",
                target="user",
                content="Sol prefers terse technical framing.",
                store=store,
            )
        )
    finally:
        reset_authenticated_principal(sol_token)
        reset_hermes_home_override(home_token)

    assert sam_result["success"] is True
    assert sol_result["success"] is True
    assert (tmp_path / "users" / "sam" / "USER.md").read_text(
        encoding="utf-8"
    ).strip() == "Sam prefers concise business framing."
    assert (tmp_path / "users" / "sol" / "USER.md").read_text(
        encoding="utf-8"
    ).strip() == "Sol prefers terse technical framing."
    assert not (tmp_path / "memories" / "USER.md").exists()


def test_unattributed_memory_write_keeps_legacy_user_store(tmp_path) -> None:
    home_token = set_hermes_home_override(tmp_path)
    try:
        result = json.loads(
            memory_tool(
                action="add",
                target="user",
                content="Legacy CLI preference.",
                store=MemoryStore(),
            )
        )
    finally:
        reset_hermes_home_override(home_token)

    assert result["success"] is True
    assert (tmp_path / "memories" / "USER.md").read_text(
        encoding="utf-8"
    ).strip() == "Legacy CLI preference."
