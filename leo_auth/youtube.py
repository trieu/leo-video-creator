"""Create the environment credentials used by the YouTube publishing flow."""

from __future__ import annotations

import argparse
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from dotenv import set_key
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
DEFAULT_CLIENT_SECRET_FILE = Path("_secret/client_secret.json")
DEFAULT_CREDENTIALS_REF = "YOUTUBE_PRIMARY"
DEFAULT_CREDENTIAL_PREFIX = "PUBLISHING_"
DEFAULT_OAUTH_PORT = 9191
_NAME_SEPARATOR = re.compile(r"[^A-Z0-9]+")


def authorize_youtube(
    client_secret_file: Path,
    *,
    port: int = DEFAULT_OAUTH_PORT,
    open_browser: bool = True,
) -> Credentials:
    """Run a local OAuth flow and return refreshable Google credentials."""
    if not client_secret_file.is_file():
        raise FileNotFoundError(f"OAuth client secret file not found: {client_secret_file}")

    flow = InstalledAppFlow.from_client_secrets_file(
        str(client_secret_file),
        scopes=SCOPES,
    )
    credentials = flow.run_local_server(
        host="localhost",
        port=port,
        open_browser=open_browser,
        access_type="offline",
        prompt="consent",
    )
    if not isinstance(credentials, Credentials):
        raise TypeError("Google OAuth did not return google.oauth2.credentials.Credentials")
    return credentials


def _normalize_name(value: str, label: str) -> str:
    normalized = _NAME_SEPARATOR.sub("_", value.strip().upper()).strip("_")
    if not normalized:
        raise ValueError(f"{label} must contain letters or digits")
    return normalized


def _required_credential_value(credentials: Credentials, field: str) -> str:
    value = getattr(credentials, field, None)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Google OAuth response is missing required {field}")
    return value.strip()


def _format_expiry(expiry: datetime | None) -> str | None:
    if expiry is None:
        return None
    if not isinstance(expiry, datetime):
        raise TypeError("Google OAuth expiry must be a datetime")
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=UTC)
    return expiry.astimezone(UTC).isoformat()


def credentials_to_environment(
    credentials: Credentials,
    *,
    credentials_ref: str = DEFAULT_CREDENTIALS_REF,
    credential_prefix: str = DEFAULT_CREDENTIAL_PREFIX,
) -> dict[str, str]:
    """Map Google OAuth credentials to the publisher's environment contract."""
    reference = _normalize_name(credentials_ref, "credentials reference")
    prefix = _normalize_name(credential_prefix, "credential prefix")
    base = f"{prefix}_{reference}"
    values = {
        f"{base}_ACCESS_TOKEN": _required_credential_value(credentials, "token"),
        f"{base}_REFRESH_TOKEN": _required_credential_value(credentials, "refresh_token"),
        f"{base}_CLIENT_ID": _required_credential_value(credentials, "client_id"),
        f"{base}_CLIENT_SECRET": _required_credential_value(credentials, "client_secret"),
        f"{base}_TOKEN_URI": _required_credential_value(credentials, "token_uri"),
    }
    expiry = _format_expiry(credentials.expiry)
    if expiry is not None:
        values[f"{base}_EXPIRES_AT"] = expiry
    return values


def write_environment(path: Path, values: Mapping[str, str]) -> None:
    """Merge credential values into an environment file without printing them."""
    path = path.expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.touch(mode=0o600)
    for key, value in values.items():
        changed = set_key(str(path), key, value, quote_mode="auto")[0]
        if not changed:
            raise OSError(f"Could not update {key} in {path}")


def get_youtube_tokens(
    client_secret_file: Path = DEFAULT_CLIENT_SECRET_FILE,
    *,
    port: int = DEFAULT_OAUTH_PORT,
    open_browser: bool = True,
    credentials_ref: str = DEFAULT_CREDENTIALS_REF,
    credential_prefix: str = DEFAULT_CREDENTIAL_PREFIX,
    env_file: Path | None = None,
) -> dict[str, str]:
    """Authorize YouTube and return or persist publisher environment values."""
    credentials = authorize_youtube(
        client_secret_file.expanduser(),
        port=port,
        open_browser=open_browser,
    )
    values = credentials_to_environment(
        credentials,
        credentials_ref=credentials_ref,
        credential_prefix=credential_prefix,
    )
    if env_file is not None:
        write_environment(env_file, values)
    return values


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Authorize YouTube and configure LEO's video-to-social credentials."
    )
    parser.add_argument(
        "--client-secret",
        type=Path,
        default=DEFAULT_CLIENT_SECRET_FILE,
        help=f"OAuth client secret JSON (default: {DEFAULT_CLIENT_SECRET_FILE})",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        help="merge values into this file instead of printing them (recommended: .env)",
    )
    parser.add_argument(
        "--credentials-ref",
        default=DEFAULT_CREDENTIALS_REF,
        help="publishing credentials_ref (default: YOUTUBE_PRIMARY)",
    )
    parser.add_argument(
        "--credential-prefix",
        default=DEFAULT_CREDENTIAL_PREFIX,
        help="environment variable prefix (default: PUBLISHING_)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_OAUTH_PORT,
        help=f"OAuth callback port; 0 selects an available port (default: {DEFAULT_OAUTH_PORT})",
    )
    parser.add_argument(
        "--no-open-browser",
        action="store_true",
        help="print the authorization URL instead of opening the browser",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")

    try:
        values = get_youtube_tokens(
            args.client_secret,
            port=args.port,
            open_browser=not args.no_open_browser,
            credentials_ref=args.credentials_ref,
            credential_prefix=args.credential_prefix,
            env_file=args.env_file,
        )
    except (FileNotFoundError, OSError, TypeError, ValueError) as error:
        parser.error(str(error))

    if args.env_file is None:
        print("\n# Add these values to .env (the names match docs/video-to-social.md):")
        for key, value in values.items():
            print(f"{key}={value}")
    else:
        print(f"Saved {len(values)} YouTube publishing credential values to {args.env_file}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
