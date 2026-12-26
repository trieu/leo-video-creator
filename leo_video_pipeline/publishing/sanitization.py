"""Shared sanitization for values persisted by the publishing application."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

_URL = re.compile(r"(?:https?|ftp)://\S+", re.IGNORECASE)
_SECRET = re.compile(
    r"(?i)(?:bearer\s+[a-z0-9._~+/-]+|"
    r"(?:access|refresh|oauth)[_-]?token\s*[:=]\s*\S+|"
    r"(?:api[_-]?key|password|passwd|client[_-]?secret|authorization)"
    r"\s*[:=]\s*\S+)"
)
_PRIVATE_KEY = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----", re.IGNORECASE
)
_TOKEN = re.compile(
    r"(?<![A-Za-z0-9])(?:sk-[A-Za-z0-9_-]{16,}|"
    r"gh[pousr]_[A-Za-z0-9]{16,}|AIza[A-Za-z0-9_-]{20,}|"
    r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})"
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SAFE_CODE = re.compile(r"^[A-Za-z0-9_.:-]+$")


def _normalized_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a string")
    text = unicodedata.normalize("NFKC", value).strip()
    if not text:
        raise ValueError(f"{field_name} must not be blank")
    if _CONTROL.search(text):
        raise ValueError(f"{field_name} cannot contain control characters")
    return text


def contains_sensitive_persistence_text(value: Any) -> bool:
    """Return whether a value resembles a credential, token, or provider URL."""
    if not isinstance(value, str):
        return False
    return bool(
        _URL.search(value)
        or _SECRET.search(value)
        or _PRIVATE_KEY.search(value)
        or _TOKEN.search(value)
    )


def sanitize_persistence_text(
    value: Any,
    *,
    field_name: str,
    max_length: int = 1000,
) -> str:
    """Normalize persistence-safe text, rejecting credential-like input."""
    text = _normalized_text(value, field_name)
    if len(text) > max_length:
        raise ValueError(f"{field_name} must be at most {max_length} characters")
    if contains_sensitive_persistence_text(text):
        raise ValueError(f"{field_name} cannot contain credentials, tokens, or URLs")
    return text


def sanitize_persistence_reference(value: Any, *, field_name: str) -> str:
    """Validate a compact reference intended only for audit correlation."""
    text = sanitize_persistence_text(value, field_name=field_name, max_length=300)
    if any(character.isspace() for character in text):
        raise ValueError(f"{field_name} cannot contain whitespace")
    return text


def sanitize_persistence_code(value: Any, *, field_name: str) -> str:
    """Normalize a compact provider or application error code."""
    text = sanitize_persistence_text(value, field_name=field_name, max_length=200)
    if not _SAFE_CODE.fullmatch(text):
        raise ValueError(
            f"{field_name} may contain only letters, digits, '_', '.', ':', and '-'"
        )
    return text


def redact_sensitive_persistence_text(
    value: Any,
    *,
    fallback: str,
    max_length: int = 1000,
) -> str:
    """Redact sensitive fragments from provider-derived text before persistence."""
    text = str(value or "").strip()
    text = _URL.sub("[REDACTED]", text)
    text = _SECRET.sub("[REDACTED]", text)
    text = _PRIVATE_KEY.sub("[REDACTED]", text)
    text = _TOKEN.sub("[REDACTED]", text)
    text = _CONTROL.sub("", unicodedata.normalize("NFKC", text)).strip()
    return (text or fallback)[:max_length]


__all__ = [
    "contains_sensitive_persistence_text",
    "redact_sensitive_persistence_text",
    "sanitize_persistence_code",
    "sanitize_persistence_reference",
    "sanitize_persistence_text",
]
