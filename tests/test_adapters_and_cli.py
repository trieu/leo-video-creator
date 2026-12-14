"""Build real SDK request objects against fake clients, so signature mistakes surface offline."""
from types import SimpleNamespace

import pytest
from conftest import responses, wav_bytes
from PIL import Image

from video_pipeline.ai import create_llm, create_tts
from video_pipeline.ai.google import GoogleLLM, GoogleTTS, _ensure_adc
from video_pipeline.cli import apply_overrides, build_parser, read_inputs
from video_pipeline.config import Settings
from video_pipeline.models import VisionResult


def test_gemini_adapter(tmp_path):
    Image.new("RGB", (8, 8)).save(tmp_path / "a.jpg")
    seen = {}

    def generate_content(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(parsed=None, text=responses()[VisionResult].model_dump_json(), usage_metadata=None)

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    result, usage = GoogleLLM(client, "m").generate(
        "p", VisionResult, images=[tmp_path / "a.jpg"], media="HIGH", thinking="MEDIUM", label="vision")
    assert result.image_facts[0].i == 0 and usage["node"] == "vision"
    assert len(seen["contents"]) == 2 and seen["model"] == "m"


def test_gemini_api_key_adapter(monkeypatch):
    import google.genai as genai

    seen = {}

    def client(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(models=SimpleNamespace(generate_content=lambda **_: None))

    monkeypatch.setattr(genai, "Client", client)
    adapter = GoogleLLM.from_settings(Settings(
        gemini_api_key="gemini-secret",
        gemini_text_model_id="gemini-3.5-flash-lite",
    ))
    assert seen == {"api_key": "gemini-secret"}
    assert adapter.model == "gemini-3.5-flash-lite"
    assert "gemini-secret" not in repr(adapter)


def test_expired_adc_has_actionable_error(monkeypatch):
    import google.auth
    from google.auth.exceptions import RefreshError

    class ExpiredCredentials:
        def refresh(self, request):
            raise RefreshError("refresh token revoked")

    monkeypatch.setattr(google.auth, "default", lambda: (ExpiredCredentials(), "leocdp"))
    with pytest.raises(RuntimeError, match="gcloud auth application-default login"):
        _ensure_adc("leocdp")


def test_tts_adapter_requests_lossless_audio():
    seen = {}

    def synthesize_speech(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(audio_content=wav_bytes(0.1))

    GoogleTTS(SimpleNamespace(synthesize_speech=synthesize_speech), "tts").synthesize("hi", "en-US", "Kore", "calm")
    assert seen["audio_config"].audio_encoding.name == "LINEAR16"
    assert seen["input"].prompt == "calm"


def test_cli_reads_inputs(tmp_path):
    Image.new("RGB", (8, 8)).save(tmp_path / "a.png")
    args = build_parser().parse_args(["--input-dir", str(tmp_path), "--topic", "T", "--keywords", "a", "b"])
    fields = read_inputs(args)
    assert fields["keywords"] == ("a", "b") and [n for n, _ in fields["images"]] == ["a.png"]
    assert "voice" not in fields  # the service applies TTS_VOICE


def test_cli_accepts_vn_and_normalizes_to_vi(tmp_path):
    (tmp_path / "a.png").write_bytes(b"png")
    args = build_parser().parse_args([
        "--input-dir", str(tmp_path),
        "--topic", "Vietnamese content",
        "--language", "vn",
    ])
    fields = read_inputs(args)
    assert args.language == "vi"
    assert fields["language"] == "vi"


@pytest.mark.parametrize("flag", ["--force", "--overwrite", "-f"])
def test_cli_force_flags_create_fresh_revision(tmp_path, flag):
    (tmp_path / "a.png").write_bytes(b"png")
    args = build_parser().parse_args([
        "--input-dir", str(tmp_path),
        "--topic", "Fresh render",
        flag,
    ])
    fields = read_inputs(args)
    assert args.overwrite is True
    assert fields["revision"].startswith("overwrite-")


def test_cli_provider_override(tmp_path):
    args = build_parser().parse_args(["--input-dir", str(tmp_path), "--topic", "T", "--provider", "openrouter"])
    settings = apply_overrides(Settings(), args)
    assert settings.ai_provider == "openrouter"
    with pytest.raises(RuntimeError, match="OPENROUTER_API_KEY"):
        create_llm(settings)


def test_factory_can_mix_providers_and_hides_the_key():
    settings = Settings(ai_provider="google", tts_provider="openrouter", openrouter_api_key="sk-secret")
    assert create_tts(settings).name == "openrouter"
    assert "sk-secret" not in repr(settings)
    with pytest.raises(ValueError, match="Unknown AI provider"):
        create_llm(Settings(ai_provider="nope"))
