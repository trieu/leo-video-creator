import base64
from types import SimpleNamespace

import httpx
import pytest
from anthropic import APIConnectionError as AnthropicConnectionError
from conftest import responses
from openai import APIConnectionError as OpenAIConnectionError
from PIL import Image
from pydantic import ValidationError

from leo_video_pipeline.ai import LLM_PROVIDERS, TTS_PROVIDERS, create_llm, create_tts
from leo_video_pipeline.ai.anthropic import AnthropicLLM
from leo_video_pipeline.ai.base import InvalidResponse, image_content, is_transient, with_retry
from leo_video_pipeline.ai.openai import OpenAILLM, OpenAITTS
from leo_video_pipeline.config import AI_PROVIDER_NAMES, TTS_PROVIDER_NAMES, Settings
from leo_video_pipeline.core_api import VideoJobRequest
from leo_video_pipeline.jobs import PipelineRequest
from leo_video_pipeline.models import VisionResult


class ErrorWithStatus(RuntimeError):
    def __init__(self, status_code):
        self.status_code = status_code


class Responses:
    def __init__(self, response):
        self.response, self.seen = response, {}

    def parse(self, **kwargs):
        self.seen = kwargs
        return self.response


class Messages:
    def __init__(self, response):
        self.response, self.seen = response, {}

    def parse(self, **kwargs):
        self.seen = kwargs
        return self.response


class Speech:
    def __init__(self, content):
        self.content, self.seen = content, {}

    def create(self, **kwargs):
        self.seen = kwargs
        return SimpleNamespace(read=lambda: self.content)


def test_openai_sends_schema_multimodal_input_and_normalizes_usage(tmp_path):
    Image.new("RGB", (8, 8)).save(tmp_path / "a.jpg")
    expected = responses()[VisionResult]
    calls = Responses(SimpleNamespace(
        output_parsed=expected,
        output_text="ignored",
        usage=SimpleNamespace(
            input_tokens=10,
            output_tokens=7,
            output_tokens_details=SimpleNamespace(reasoning_tokens=2),
            total_tokens=17,
        ),
    ))

    result, usage = OpenAILLM(SimpleNamespace(responses=calls), "gpt-test").generate(
        "p", VisionResult, images=[tmp_path / "a.jpg"], media="HIGH", thinking="MEDIUM"
    )

    image = calls.seen["input"][0]["content"][1]
    assert calls.seen["text_format"] is VisionResult
    assert calls.seen["reasoning"] == {"effort": "medium"}
    assert image["type"] == "input_image" and image["detail"] == "high"
    assert base64.b64decode(image["image_url"].split(",")[1]) == (tmp_path / "a.jpg").read_bytes()
    assert result == expected
    assert usage["prompt_tokens"] == 10
    assert usage["output_tokens"] == 7
    assert usage["thought_tokens"] == 2
    assert usage["total_tokens"] == 17


def test_openai_omits_reasoning_when_disabled():
    calls = Responses(SimpleNamespace(
        output_parsed=responses()[VisionResult],
        usage=None,
    ))

    OpenAILLM(
        SimpleNamespace(responses=calls),
        "gpt-compatible",
        reasoning=False,
    ).generate("p", VisionResult)

    assert "reasoning" not in calls.seen


def test_openai_falls_back_to_output_text_for_json():
    calls = Responses(SimpleNamespace(
        output_parsed=None,
        output_text=responses()[VisionResult].model_dump_json(),
        usage=None,
    ))

    result, _ = OpenAILLM(SimpleNamespace(responses=calls), "gpt-test").generate(
        "p", VisionResult
    )

    assert result == responses()[VisionResult]


def test_anthropic_sends_schema_images_and_thinking(tmp_path):
    Image.new("RGB", (8, 8)).save(tmp_path / "a.png")
    expected = responses()[VisionResult]
    calls = Messages(SimpleNamespace(
        parsed_output=expected,
        content=[],
        usage=SimpleNamespace(
            input_tokens=20,
            output_tokens=9,
            output_tokens_details=SimpleNamespace(thinking_tokens=4),
        ),
    ))

    result, usage = AnthropicLLM(
        SimpleNamespace(messages=calls), "claude-test", 16384
    ).generate("p", VisionResult, images=[tmp_path / "a.png"], thinking="HIGH")

    image = calls.seen["messages"][0]["content"][1]
    assert calls.seen["output_format"] is VisionResult
    assert calls.seen["thinking"] == {"type": "enabled", "budget_tokens": 8192}
    assert image["source"]["media_type"] == "image/png"
    assert result == expected
    assert usage["prompt_tokens"] == 20
    assert usage["output_tokens"] == 9
    assert usage["thought_tokens"] == 4
    assert usage["total_tokens"] == 29


def test_anthropic_omits_thinking_when_disabled():
    calls = Messages(SimpleNamespace(
        parsed_output=responses()[VisionResult],
        content=[],
        usage=SimpleNamespace(input_tokens=1, output_tokens=1, output_tokens_details=None),
    ))

    AnthropicLLM(
        SimpleNamespace(messages=calls),
        "claude-compatible",
        4096,
        thinking=False,
    ).generate("p", VisionResult)

    assert "thinking" not in calls.seen


def test_anthropic_uses_text_blocks_when_no_parsed_output():
    calls = Messages(SimpleNamespace(
        parsed_output=None,
        content=[SimpleNamespace(text=responses()[VisionResult].model_dump_json())],
        usage=SimpleNamespace(input_tokens=1, output_tokens=1, output_tokens_details=None),
    ))

    result, _ = AnthropicLLM(
        SimpleNamespace(messages=calls), "claude-test", 16384
    ).generate("p", VisionResult)

    assert result == responses()[VisionResult]


def test_anthropic_normalizes_uncommon_image_type(tmp_path):
    path = tmp_path / "a.avif"
    Image.new("RGB", (8, 8), color="red").save(path, format="PNG")
    calls = Messages(SimpleNamespace(
        parsed_output=responses()[VisionResult],
        content=[],
        usage=SimpleNamespace(
            input_tokens=1,
            output_tokens=1,
            output_tokens_details=None,
        ),
    ))

    AnthropicLLM(SimpleNamespace(messages=calls), "claude-test", 16384).generate(
        "p", VisionResult, images=[path]
    )

    image = calls.seen["messages"][0]["content"][1]
    assert image["source"]["media_type"] == "image/jpeg"
    assert base64.b64decode(image["source"]["data"]).startswith(b"\xff\xd8\xff")


def test_anthropic_max_tokens_must_cover_thinking_budget():
    llm = AnthropicLLM(SimpleNamespace(), "claude-test", 4096)

    with pytest.raises(ValueError, match="must exceed the MEDIUM"):
        llm.generate("p", VisionResult, thinking="MEDIUM")


def test_openai_tts_maps_google_voice_and_returns_wav():
    calls = Speech(b"wave-data")
    tts = OpenAITTS(
        SimpleNamespace(audio=SimpleNamespace(speech=calls)),
        "tts-test",
        "coral",
    )

    assert tts.synthesize("hello", "en-US", "Kore", "calm") == b"wave-data"
    assert calls.seen["voice"] == "coral"
    assert calls.seen["response_format"] == "wav"
    assert "Speak only in English (en-US)" in calls.seen["instructions"]
    assert "Do not switch language" in calls.seen["instructions"]


def test_openai_tts_preserves_provider_specific_voice_names():
    tts = OpenAITTS(SimpleNamespace(), "tts-test", "coral")

    assert tts.resolve_voice("en-US", "nova") == "nova"
    assert tts.resolve_voice("en-US", "future-voice") == "future-voice"


def test_direct_provider_factories_validate_keys_and_hide_secrets():
    openai = create_llm(Settings(
        ai_provider="openai", openai_api_key="secret", openai_reasoning=False
    ))
    assert isinstance(openai, OpenAILLM)
    assert openai.name == "openai" and openai.reasoning is False
    settings = Settings(
        ai_provider="anthropic", anthropic_api_key="secret", anthropic_thinking=False
    )
    anthropic = create_llm(settings)
    assert isinstance(anthropic, AnthropicLLM)
    assert anthropic.name == "anthropic" and anthropic.thinking is False
    assert "secret" not in repr(settings)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        create_llm(Settings(ai_provider="openai"))
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        create_llm(Settings(ai_provider="anthropic"))


def test_anthropic_requires_explicit_tts_provider():
    with pytest.raises(ValueError, match="does not provide TTS"):
        create_tts(Settings(ai_provider="anthropic"))
    assert create_tts(
        Settings(ai_provider="anthropic", tts_provider="openai", openai_api_key="secret")
    ).name == "openai"


def test_direct_reasoning_options_are_loaded_from_environment():
    settings = Settings.from_env({
        "OPENAI_REASONING": "false",
        "ANTHROPIC_THINKING": "no",
    })

    assert settings.openai_reasoning is False
    assert settings.anthropic_thinking is False


def test_public_provider_names_match_registries_and_request_models():
    assert set(LLM_PROVIDERS) == set(AI_PROVIDER_NAMES)
    assert set(TTS_PROVIDERS) == set(TTS_PROVIDER_NAMES)
    assert VideoJobRequest.model_json_schema()["properties"]["provider"]["anyOf"][0]["enum"] == list(
        AI_PROVIDER_NAMES
    )
    assert PipelineRequest.model_json_schema()["properties"]["tts_provider"]["anyOf"][0]["enum"] == list(
        TTS_PROVIDER_NAMES
    )
    with pytest.raises(ValidationError):
        VideoJobRequest.model_validate({
            "topic": "test",
            "provider": "missing",
            "images": (),
        })


def test_image_content_preserves_supported_bytes(tmp_path):
    path = tmp_path / "a.png"
    data = b"already-normalized"
    path.write_bytes(data)

    assert image_content(path, frozenset({"image/png"})) == ("image/png", data)


def test_image_content_rejects_corrupt_unusable_images(tmp_path):
    path = tmp_path / "a.avif"
    path.write_bytes(b"not-an-image")

    with pytest.raises(ValueError, match="Unsupported image"):
        image_content(path, frozenset({"image/png"}))


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504, 529])
def test_sdk_status_errors_are_retryable(status):
    assert is_transient(ErrorWithStatus(status))


def test_sdk_client_errors_are_not_retryable():
    assert not is_transient(ErrorWithStatus(401))


@pytest.mark.parametrize("provider_error", [OpenAIConnectionError, AnthropicConnectionError])
def test_sdk_connection_errors_are_retryable(provider_error):
    request = httpx.Request("POST", "https://provider.test")

    assert is_transient(provider_error(request=request))


def test_wrapped_transport_error_is_retryable():
    error = RuntimeError("provider wrapper")
    error.__cause__ = httpx.ConnectError("connection failed")

    assert is_transient(error)


def test_wrapped_error_cycle_terminates():
    first = RuntimeError("first")
    second = RuntimeError("second")
    first.__cause__ = second
    second.__cause__ = first

    assert not is_transient(first)


def test_with_retry_retries_transient_failures_without_provider_retry_overlap():
    attempts = 0
    sleeps = []

    def flaky():
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ErrorWithStatus(503)
        return "ok"

    assert with_retry(flaky, 3, sleep=sleeps.append) == "ok"
    assert attempts == 3
    assert sleeps == [2, 4]


def test_with_retry_rejects_invalid_attempt_count():
    with pytest.raises(ValueError, match="attempts"):
        with_retry(lambda: "never", 0)


def test_provider_rejects_invalid_contract_configuration():
    with pytest.raises(ValueError, match="model"):
        OpenAILLM(SimpleNamespace(), "")
    with pytest.raises(ValueError, match="max_retries"):
        OpenAILLM(SimpleNamespace(), "gpt-test", max_retries=0)


def test_invalid_structured_response_retains_usage():
    calls = Responses(SimpleNamespace(output_parsed={"not": "valid"}, usage=None))

    with pytest.raises(InvalidResponse) as caught:
        OpenAILLM(SimpleNamespace(responses=calls), "gpt-test").generate("p", VisionResult)

    assert caught.value.usage["provider"] == "openai"
