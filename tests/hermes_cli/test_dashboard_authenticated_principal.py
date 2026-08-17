from __future__ import annotations

from types import SimpleNamespace

import pytest

from hermes_cli.dashboard_auth.principal import (
    AuthenticatedPrincipal,
    PrincipalConfigurationError,
    PrincipalUnmappedError,
    resolve_authenticated_principal,
    resolve_ssh_authenticated_principal,
)


class Provider(SimpleNamespace):
    name = "nous"


def _config(*, enabled: bool = True, mapping: dict | None = None) -> dict:
    return {
        "dashboard": {
            "collaboration": {
                "enabled": enabled,
                "principals": mapping
                or {
                    "agent:sol-client": {
                        "author_id": "sol",
                        "display_name": "Sol",
                        "profile_key": "sol",
                    },
                    "agent:sam-client": {
                        "author_id": "sam",
                        "display_name": "Sam",
                        "profile_key": "sam",
                    },
                },
            }
        }
    }


def _ssh_config(*, enabled: bool = True, mapping: dict | None = None) -> dict:
    return {
        "dashboard": {
            "collaboration": {
                "enabled": enabled,
                "ssh_ownership_principals": mapping
                if mapping is not None
                else {
                    "a" * 32: {
                        "author_id": "sol",
                        "display_name": "Sol",
                        "profile_key": "sol",
                    },
                    "b" * 32: {
                        "author_id": "sam",
                        "display_name": "Sam",
                        "profile_key": "sam",
                    },
                },
            }
        }
    }


def test_disabled_collaboration_returns_none() -> None:
    principal = resolve_authenticated_principal(
        provider=Provider(client_id="agent:sol-client"),
        subject="nous-sub-sol",
        config=_config(enabled=False),
    )
    assert principal is None


@pytest.mark.parametrize(
    ("client_id", "subject", "author_id", "display_name"),
    [
        ("agent:sol-client", "nous-sub-sol", "sol", "Sol"),
        ("agent:sam-client", "nous-sub-sam", "sam", "Sam"),
    ],
)
def test_maps_server_provider_client_to_canonical_principal(
    client_id: str, subject: str, author_id: str, display_name: str
) -> None:
    principal = resolve_authenticated_principal(
        provider=Provider(client_id=client_id),
        subject=subject,
        config=_config(),
    )
    assert principal == AuthenticatedPrincipal(
        author_id=author_id,
        display_name=display_name,
        profile_key=author_id,
        provider="nous",
        subject=subject,
    )
    assert principal.public_dict() == {
        "author_id": author_id,
        "display_name": display_name,
    }


def test_unmapped_client_fails_closed_when_enabled() -> None:
    with pytest.raises(PrincipalUnmappedError, match="unmapped"):
        resolve_authenticated_principal(
            provider=Provider(client_id="agent:unknown"),
            subject="nous-sub",
            config=_config(),
        )


def test_provider_without_client_id_fails_closed_when_enabled() -> None:
    with pytest.raises(PrincipalUnmappedError, match="client_id"):
        resolve_authenticated_principal(
            provider=Provider(client_id=None),
            subject="nous-sub",
            config=_config(),
        )


def test_optional_subject_pin_must_match_verified_subject() -> None:
    config = _config(
        mapping={
            "agent:sol-client": {
                "author_id": "sol",
                "display_name": "Sol",
                "profile_key": "sol",
                "subject": "expected-sub",
            }
        }
    )
    with pytest.raises(PrincipalUnmappedError, match="subject"):
        resolve_authenticated_principal(
            provider=Provider(client_id="agent:sol-client"),
            subject="wrong-sub",
            config=config,
        )


def test_profile_key_rejects_path_traversal() -> None:
    config = _config(
        mapping={
            "agent:sam-client": {
                "author_id": "sam",
                "display_name": "Sam",
                "profile_key": "../sam",
            }
        }
    )
    with pytest.raises(PrincipalConfigurationError, match="profile_key"):
        resolve_authenticated_principal(
            provider=Provider(client_id="agent:sam-client"),
            subject="nous-sub-sam",
            config=config,
        )


def test_control_characters_in_display_name_are_rejected() -> None:
    config = _config(
        mapping={
            "agent:sam-client": {
                "author_id": "sam",
                "display_name": "Sam\nForged",
                "profile_key": "sam",
            }
        }
    )
    with pytest.raises(PrincipalConfigurationError, match="display_name"):
        resolve_authenticated_principal(
            provider=Provider(client_id="agent:sam-client"),
            subject="nous-sub-sam",
            config=config,
        )


def test_ssh_ownership_maps_to_canonical_principal() -> None:
    principal = resolve_ssh_authenticated_principal(
        ownership_id="b" * 32,
        config=_ssh_config(),
    )
    assert principal == AuthenticatedPrincipal(
        author_id="sam",
        display_name="Sam",
        profile_key="sam",
        provider="desktop-ssh",
        subject="b" * 32,
    )


def test_disabled_collaboration_does_not_require_ssh_mapping() -> None:
    assert (
        resolve_ssh_authenticated_principal(
            ownership_id="f" * 32,
            config=_ssh_config(enabled=False, mapping={}),
        )
        is None
    )


def test_unmapped_ssh_ownership_fails_closed() -> None:
    with pytest.raises(PrincipalUnmappedError, match="unmapped.*SSH ownership"):
        resolve_ssh_authenticated_principal(
            ownership_id="f" * 32,
            config=_ssh_config(mapping={}),
        )


@pytest.mark.parametrize(
    "ownership_id",
    ["", "A" * 32, "a" * 31, "a" * 33, "../" + "a" * 29],
)
def test_invalid_or_spoofed_ssh_ownership_fails_closed(ownership_id: str) -> None:
    with pytest.raises(PrincipalUnmappedError, match="invalid.*SSH ownership"):
        resolve_ssh_authenticated_principal(
            ownership_id=ownership_id,
            config=_ssh_config(),
        )


def test_malformed_ssh_mapping_is_configuration_error() -> None:
    config = _ssh_config()
    config["dashboard"]["collaboration"]["ssh_ownership_principals"] = []
    with pytest.raises(PrincipalConfigurationError, match="ssh_ownership_principals"):
        resolve_ssh_authenticated_principal(
            ownership_id="a" * 32,
            config=config,
        )


def test_ssh_config_load_failure_fails_closed(monkeypatch, tmp_path) -> None:
    root = tmp_path / ".hermes"
    root.mkdir()
    (root / "config.yaml").write_text("dashboard: [\n", encoding="utf-8")
    monkeypatch.setattr("hermes_constants.get_default_hermes_root", lambda: root)

    with pytest.raises(PrincipalConfigurationError, match="could not load"):
        resolve_ssh_authenticated_principal(ownership_id="a" * 32)


def test_ssh_mapping_is_machine_root_scoped_across_profiles(monkeypatch, tmp_path) -> None:
    ownership_id = "a" * 32
    root = tmp_path / ".hermes"
    profile_home = root / "profiles" / "research"
    profile_home.mkdir(parents=True)
    root.joinpath("config.yaml").write_text(
        "dashboard:\n"
        "  collaboration:\n"
        "    enabled: true\n"
        "    ssh_ownership_principals:\n"
        f"      {ownership_id}:\n"
        "        author_id: sol\n"
        "        display_name: Sol\n"
        "        profile_key: sol\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("HERMES_HOME", str(profile_home))
    monkeypatch.setattr("hermes_constants.get_default_hermes_root", lambda: root)

    principal = resolve_ssh_authenticated_principal(ownership_id=ownership_id)

    assert principal is not None
    assert principal.author_id == "sol"
    assert principal.profile_key == "sol"
