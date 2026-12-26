"""Publishing credential values and local environment resolution."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictStr,
    ValidationError,
    field_validator,
    model_validator,
)

from .errors import PermanentPublishingError


class PublishingCredentialError(PermanentPublishingError):
    """A named publishing credential reference cannot be resolved."""


class PublishingCredentials(BaseModel):
    """Secret-bearing OAuth material kept out of publishing intent models."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        hide_input_in_errors=True,
    )

    access_token: StrictStr = Field(min_length=1)
    refresh_token: StrictStr | None = None
    client_id: StrictStr | None = None
    client_secret: StrictStr | None = None
    token_uri: StrictStr | None = None
    expires_at: AwareDatetime | None = None

    @field_validator("refresh_token", "client_id", "client_secret", "token_uri")
    @classmethod
    def reject_blank_optional_values(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("credential values must not be blank")
        return value

    @model_validator(mode="after")
    def validate_refresh_configuration(self) -> PublishingCredentials:
        if self.refresh_token and not (
            self.client_id and self.client_secret and self.token_uri
        ):
            raise ValueError(
                "refresh_token requires client_id, client_secret, and token_uri"
            )
        return self

    @field_validator("token_uri")
    @classmethod
    def valid_token_uri(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("token_uri must be a credential-free HTTPS URL")
        return value

    def __repr_args__(self) -> list[tuple[str | None, Any]]:
        return [
            ("access_token", "***"),
            ("refresh_token", "***" if self.refresh_token is not None else None),
            ("client_id", self.client_id),
            ("client_secret", "***" if self.client_secret is not None else None),
            ("token_uri", self.token_uri),
            ("expires_at", self.expires_at),
        ]

    def __str__(self) -> str:
        return repr(self)


class EnvironmentCredentialStore:
    """Resolve credentials from one environment-variable prefix per named reference.

    ``YOUTUBE_PRIMARY`` resolves, for example, ``YOUTUBE_PRIMARY_ACCESS_TOKEN``,
    ``YOUTUBE_PRIMARY_REFRESH_TOKEN``, ``YOUTUBE_PRIMARY_CLIENT_ID``,
    ``YOUTUBE_PRIMARY_CLIENT_SECRET``, ``YOUTUBE_PRIMARY_TOKEN_URI``, and
    ``YOUTUBE_PRIMARY_EXPIRES_AT``.
    The reference is normalized to uppercase and non-alphanumeric characters become
    underscores. A default optional prefix can be supplied for application namespaces.
    """

    _REFERENCE_PATTERN = re.compile(r"[^A-Z0-9]+")

    def __init__(
        self,
        environ: Mapping[str, str] | None = None,
        *,
        prefix: str = "",
    ) -> None:
        self._environ = os.environ if environ is None else environ
        normalized_prefix = prefix.upper().strip("_")
        self._prefix = f"{normalized_prefix}_" if normalized_prefix else ""

    def resolve(self, reference: str) -> PublishingCredentials:
        if not isinstance(reference, str) or not reference.strip():
            raise PublishingCredentialError("Credential reference must not be blank")
        normalized = self._REFERENCE_PATTERN.sub("_", reference.strip().upper()).strip("_")
        if not normalized:
            raise PublishingCredentialError("Credential reference must contain letters or digits")
        base = f"{self._prefix}{normalized}"

        access_token = self._read(base, "ACCESS_TOKEN", required=True)
        assert access_token is not None
        expires_at = self._parse_expiry(self._read(base, "EXPIRES_AT"), reference)
        try:
            return PublishingCredentials(
                access_token=access_token,
                refresh_token=self._read(base, "REFRESH_TOKEN"),
                client_id=self._read(base, "CLIENT_ID"),
                client_secret=self._read(base, "CLIENT_SECRET"),
                token_uri=self._read(base, "TOKEN_URI"),
                expires_at=expires_at,
            )
        except ValidationError as error:
            raise PublishingCredentialError(
                f"Credential reference {reference!r} has an invalid configuration"
            ) from error

    def get(self, reference: str) -> PublishingCredentials:
        """Compatibility alias for stores exposing a ``get`` lookup."""
        return self.resolve(reference)

    def _read(self, base: str, suffix: str, *, required: bool = False) -> str | None:
        key = f"{base}_{suffix}"
        value = self._environ.get(key)
        if value is None or not value.strip():
            if required:
                raise PublishingCredentialError(f"Missing required environment credential variable {key}")
            return None
        return value.strip()

    @staticmethod
    def _parse_expiry(value: str | None, reference: str) -> AwareDatetime | None:
        if value is None:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as error:
            raise PublishingCredentialError(
                f"Credential reference {reference!r} has an invalid EXPIRES_AT value"
            ) from error
        if parsed.tzinfo is None:
            raise PublishingCredentialError(f"Credential reference {reference!r} requires timezone-aware EXPIRES_AT")
        return parsed.astimezone(UTC)


__all__ = [
    "EnvironmentCredentialStore",
    "PublishingCredentialError",
    "PublishingCredentials",
]
