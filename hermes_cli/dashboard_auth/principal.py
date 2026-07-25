"""Canonical authenticated principals for shared dashboard collaboration.

The browser never supplies this identity. A verified dashboard session names the
auth provider and opaque provider subject; the active server-side provider names
its configured OAuth client. ``dashboard.collaboration.principals`` maps that
client to a canonical local author/profile.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping, Optional


_SAFE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class PrincipalConfigurationError(ValueError):
    """Collaboration configuration is malformed."""


class PrincipalUnmappedError(LookupError):
    """A verified session cannot be mapped to a configured local principal."""


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    """Immutable server-derived identity bound to one accepted connection."""

    author_id: str
    display_name: str
    profile_key: str
    provider: str
    subject: str

    def public_dict(self) -> dict[str, str]:
        """Return the renderer-safe subset (never expose provider subject)."""
        return {
            "author_id": self.author_id,
            "display_name": self.display_name,
        }

    def ticket_dict(self) -> dict[str, str]:
        """Return the complete provenance payload stored in a one-shot ticket."""
        return {
            "author_id": self.author_id,
            "display_name": self.display_name,
            "profile_key": self.profile_key,
            "provider": self.provider,
            "subject": self.subject,
        }

    @classmethod
    def from_ticket_dict(cls, value: Mapping[str, Any]) -> "AuthenticatedPrincipal":
        """Rehydrate a principal from trusted in-process ticket metadata."""
        if not isinstance(value, Mapping):
            raise PrincipalConfigurationError("ticket principal must be a mapping")
        return cls(
            author_id=_safe_id(value.get("author_id"), field="author_id"),
            display_name=_display_name(value.get("display_name")),
            profile_key=_safe_id(value.get("profile_key"), field="profile_key"),
            provider=_required_text(
                value.get("provider"), field="provider", max_length=64
            ),
            subject=_required_text(
                value.get("subject"), field="subject", max_length=512
            ),
        )


def _required_text(value: Any, *, field: str, max_length: int) -> str:
    if not isinstance(value, str):
        raise PrincipalConfigurationError(f"{field} must be a string")
    cleaned = value.strip()
    if not cleaned:
        raise PrincipalConfigurationError(f"{field} must not be empty")
    if len(cleaned) > max_length:
        raise PrincipalConfigurationError(f"{field} exceeds {max_length} characters")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise PrincipalConfigurationError(f"{field} contains control characters")
    return cleaned


def _safe_id(value: Any, *, field: str) -> str:
    cleaned = _required_text(value, field=field, max_length=64)
    if not _SAFE_ID_RE.fullmatch(cleaned):
        raise PrincipalConfigurationError(
            f"{field} must match {_SAFE_ID_RE.pattern!r}; path separators/traversal are forbidden"
        )
    return cleaned


def _display_name(value: Any) -> str:
    return _required_text(value, field="display_name", max_length=80)


def _load_config() -> Mapping[str, Any]:
    try:
        from hermes_cli.config import load_config

        loaded = load_config() or {}
    except Exception:
        loaded = {}
    return loaded if isinstance(loaded, Mapping) else {}


def _collaboration_section(config: Mapping[str, Any]) -> Mapping[str, Any]:
    dashboard = config.get("dashboard")
    if not isinstance(dashboard, Mapping):
        return {}
    collaboration = dashboard.get("collaboration")
    return collaboration if isinstance(collaboration, Mapping) else {}


def collaboration_enabled(config: Optional[Mapping[str, Any]] = None) -> bool:
    """Whether strict authenticated collaboration mapping is enabled."""
    section = _collaboration_section(config if config is not None else _load_config())
    enabled = section.get("enabled", False)
    if not isinstance(enabled, bool):
        raise PrincipalConfigurationError(
            "dashboard.collaboration.enabled must be boolean"
        )
    return enabled


def resolve_authenticated_principal(
    *,
    provider: Any,
    subject: str,
    config: Optional[Mapping[str, Any]] = None,
) -> Optional[AuthenticatedPrincipal]:
    """Map a verified provider session to a canonical local principal.

    Returns ``None`` when collaboration mode is disabled. When enabled, every
    missing/unknown identity fails closed.
    """
    resolved_config = config if config is not None else _load_config()
    section = _collaboration_section(resolved_config)
    enabled = section.get("enabled", False)
    if not isinstance(enabled, bool):
        raise PrincipalConfigurationError(
            "dashboard.collaboration.enabled must be boolean"
        )
    if not enabled:
        return None

    provider_name = _required_text(
        getattr(provider, "name", None), field="provider", max_length=64
    )
    client_id = getattr(provider, "client_id", None)
    if not isinstance(client_id, str) or not client_id.strip():
        raise PrincipalUnmappedError(
            f"provider {provider_name!r} does not expose a client_id for collaboration mapping"
        )
    client_id = client_id.strip()

    principals = section.get("principals")
    if not isinstance(principals, Mapping):
        raise PrincipalConfigurationError(
            "dashboard.collaboration.principals must be a mapping"
        )
    row = principals.get(client_id)
    if not isinstance(row, Mapping):
        raise PrincipalUnmappedError(
            f"unmapped dashboard OAuth client for provider {provider_name!r}"
        )

    verified_subject = _required_text(subject, field="subject", max_length=512)
    pinned_subject = row.get("subject")
    if pinned_subject is not None:
        expected_subject = _required_text(
            pinned_subject, field="subject", max_length=512
        )
        if expected_subject != verified_subject:
            raise PrincipalUnmappedError(
                "verified provider subject does not match configured subject pin"
            )

    return AuthenticatedPrincipal(
        author_id=_safe_id(row.get("author_id"), field="author_id"),
        display_name=_display_name(row.get("display_name")),
        profile_key=_safe_id(row.get("profile_key"), field="profile_key"),
        provider=provider_name,
        subject=verified_subject,
    )


__all__ = [
    "AuthenticatedPrincipal",
    "PrincipalConfigurationError",
    "PrincipalUnmappedError",
    "collaboration_enabled",
    "resolve_authenticated_principal",
]
