"""Application boundaries for publishing integrations."""

from __future__ import annotations

from typing import Protocol

from .credentials import PublishingCredentials


class CredentialStore(Protocol):
    """Resolve an opaque, named credential reference."""

    def resolve(self, reference: str) -> PublishingCredentials:
        """Return credentials without exposing or logging their secret values."""


__all__ = ["CredentialStore"]
