from __future__ import annotations

from types import SimpleNamespace

import pytest

from hermes_cli.dashboard_auth.principal import (
    AuthenticatedPrincipal,
    PrincipalConfigurationError,
    PrincipalUnmappedError,
    resolve_authenticated_principal,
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
