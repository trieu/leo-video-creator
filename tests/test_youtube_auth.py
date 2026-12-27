from datetime import UTC, datetime

from dotenv import dotenv_values
from google.oauth2.credentials import Credentials

from leo_auth import youtube


def credentials(*, expiry: datetime | None = datetime(2030, 1, 2, 3, 4, 5)):
    return Credentials(
        token="access-token",
        refresh_token="refresh-token",
        client_id="client-id",
        client_secret="client-secret",
        token_uri="https://oauth2.googleapis.com/token",
        expiry=expiry,
    )


def test_credentials_to_environment_matches_publisher_contract():
    values = youtube.credentials_to_environment(credentials())

    assert values == {
        "PUBLISHING_YOUTUBE_PRIMARY_ACCESS_TOKEN": "access-token",
        "PUBLISHING_YOUTUBE_PRIMARY_REFRESH_TOKEN": "refresh-token",
        "PUBLISHING_YOUTUBE_PRIMARY_CLIENT_ID": "client-id",
        "PUBLISHING_YOUTUBE_PRIMARY_CLIENT_SECRET": "client-secret",
        "PUBLISHING_YOUTUBE_PRIMARY_TOKEN_URI": "https://oauth2.googleapis.com/token",
        "PUBLISHING_YOUTUBE_PRIMARY_EXPIRES_AT": "2030-01-02T03:04:05+00:00",
    }


def test_youtube_authorization_requests_upload_and_read_scopes(monkeypatch, tmp_path):
    client_secret = tmp_path / "client_secret.json"
    client_secret.write_text("{}", encoding="utf-8")
    seen = {}

    class Flow:
        def run_local_server(self, **kwargs):
            seen.update(kwargs)
            return credentials()

    monkeypatch.setattr(
        youtube.InstalledAppFlow,
        "from_client_secrets_file",
        lambda path, scopes: seen.update(path=path, scopes=scopes) or Flow(),
    )

    youtube.authorize_youtube(client_secret)

    assert seen["scopes"] == [
        "https://www.googleapis.com/auth/youtube.upload",
        "https://www.googleapis.com/auth/youtube.readonly",
    ]


def test_credentials_to_environment_normalizes_custom_reference_and_prefix():
    values = youtube.credentials_to_environment(
        credentials(expiry=datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)),
        credentials_ref="creator-secondary",
        credential_prefix="local publishing",
    )

    assert set(values) == {
        "LOCAL_PUBLISHING_CREATOR_SECONDARY_ACCESS_TOKEN",
        "LOCAL_PUBLISHING_CREATOR_SECONDARY_REFRESH_TOKEN",
        "LOCAL_PUBLISHING_CREATOR_SECONDARY_CLIENT_ID",
        "LOCAL_PUBLISHING_CREATOR_SECONDARY_CLIENT_SECRET",
        "LOCAL_PUBLISHING_CREATOR_SECONDARY_TOKEN_URI",
        "LOCAL_PUBLISHING_CREATOR_SECONDARY_EXPIRES_AT",
    }


def test_main_updates_env_without_printing_secrets(monkeypatch, tmp_path, capsys):
    client_secret = tmp_path / "client_secret.json"
    client_secret.write_text("{}", encoding="utf-8")
    env_file = tmp_path / ".env"
    env_file.write_text("UNCHANGED=value\n", encoding="utf-8")
    monkeypatch.setattr(
        youtube,
        "authorize_youtube",
        lambda *args, **kwargs: credentials(),
    )

    assert (
        youtube.main(
            [
                "--client-secret",
                str(client_secret),
                "--env-file",
                str(env_file),
            ]
        )
        == 0
    )

    output = capsys.readouterr().out
    assert "6 YouTube publishing credential values" in output
    assert "access-token" not in output
    assert "client-secret" not in output
    values = dotenv_values(env_file)
    assert values["UNCHANGED"] == "value"
    assert values["PUBLISHING_YOUTUBE_PRIMARY_REFRESH_TOKEN"] == "refresh-token"
    assert values["PUBLISHING_YOUTUBE_PRIMARY_EXPIRES_AT"] == "2030-01-02T03:04:05+00:00"


def test_write_environment_creates_private_new_file(tmp_path):
    path = tmp_path / "nested" / ".env"

    youtube.write_environment(path, {"EXAMPLE": "value"})

    assert path.read_text(encoding="utf-8").strip() == "EXAMPLE=value"
    assert path.stat().st_mode & 0o777 == 0o600
