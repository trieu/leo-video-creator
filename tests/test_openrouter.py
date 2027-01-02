import base64
import json

import httpx
import pytest
from conftest import responses
from PIL import Image

from leo_video_pipeline.ai.base import LLMRequest, is_transient, speech_direction, with_retry
from leo_video_pipeline.ai.openrouter import OpenRouterError, OpenRouterLLM, OpenRouterTTS
from leo_video_pipeline.audio import Pcm
from leo_video_pipeline.models import VisionResult
from leo_video_pipeline.schema.metadata_schema import GeneratedMetadata


def client(handler):
    return httpx.Client(base_url="https://openrouter.ai/api/v1/", transport=httpx.MockTransport(handler))


def test_llm_sends_schema_image_and_reasoning(tmp_path):
    Image.new("RGB", (8, 8)).save(tmp_path / "a.jpg")
    seen = {}

    def handler(request):
        seen.update(path=request.url.path, body=json.loads(request.content))
        return httpx.Response(200, json={
            "choices": [{"message": {"content": responses()[VisionResult].model_dump_json()}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "cost": 0.001}})

    result, usage = OpenRouterLLM(client(handler), "google/x").generate(
        "p", VisionResult, images=[tmp_path / "a.jpg"], media="HIGH", thinking="MEDIUM")
    body = seen["body"]
    assert seen["path"] == "/api/v1/chat/completions"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["reasoning"] == {"effort": "medium"} and body["provider"]["require_parameters"]
    url = body["messages"][0]["content"][1]["image_url"]["url"]
    assert base64.b64decode(url.split(",")[1]) == (tmp_path / "a.jpg").read_bytes()
    assert result.image_facts[0].i == 0 and usage["cost"] == 0.001


def test_openrouter_payload_removes_path_format():
    llm = OpenRouterLLM(client(lambda _: httpx.Response(200)), "m")
    body = llm.payload(LLMRequest("p", GeneratedMetadata))
    schema = body["response_format"]["json_schema"]["schema"]

    def formats(node):
        if isinstance(node, dict):
            if "format" in node:
                yield node["format"]
            for value in node.values():
                yield from formats(value)
        elif isinstance(node, list):
            for value in node:
                yield from formats(value)

    assert "path" not in set(formats(schema))
    assert GeneratedMetadata.model_json_schema()["properties"]["output"]["format"] == "path"


def _objects(node):
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield node
        for value in node.values():
            yield from _objects(value)
    elif isinstance(node, list):
        for value in node:
            yield from _objects(value)


@pytest.mark.parametrize("schema", list(responses()))
def test_every_schema_meets_strict_mode_rules(schema):
    for node in _objects(schema.model_json_schema()):
        assert node["additionalProperties"] is False
        assert set(node["required"]) == set(node["properties"])


@pytest.mark.parametrize("schema", [*responses()])
def test_provider_schemas_avoid_google_unsupported_exclusive_bounds(schema):
    payload = schema.model_json_schema()

    def keys(node):
        if isinstance(node, dict):
            yield from node
            for value in node.values():
                yield from keys(value)
        elif isinstance(node, list):
            for value in node:
                yield from keys(value)

    assert "exclusiveMinimum" not in keys(payload)
    assert "exclusiveMaximum" not in keys(payload)


@pytest.mark.parametrize("schema", [*responses()])
def test_provider_schemas_transform_for_google_sdk(schema):
    from google.genai import Client, _transformers

    client = Client(api_key="schema-test")
    assert _transformers.t_schema(client._api_client, schema) is not None


@pytest.mark.parametrize("status,body,transient", [
    (429, {"error": {"message": "slow down"}}, True),
    (402, {"error": {"message": "Retry after in-flight requests settle, or add credits."}}, True),
    (402, {"error": {"message": "Insufficient credits. Add credits to continue."}}, False),
    (401, {"error": {"message": "bad key"}}, False),
    (200, {"error": {"code": 502, "message": "upstream"}}, True),
])
def test_errors_are_classified(status, body, transient):
    llm = OpenRouterLLM(client(lambda _: httpx.Response(status, json=body)), "m", max_retries=1)
    with pytest.raises(OpenRouterError) as caught:
        llm.generate("p", VisionResult)
    assert is_transient(caught.value) is transient


def test_string_upstream_error_is_preserved():
    llm = OpenRouterLLM(
        client(lambda _: httpx.Response(502, json={"error": "upstream unavailable"})),
        "m",
        max_retries=1,
    )

    with pytest.raises(OpenRouterError, match="upstream unavailable"):
        llm.generate("p", VisionResult)


def test_in_flight_credit_error_is_retried_until_request_succeeds():
    error = OpenRouterError(
        402,
        "This request would exceed your available credits given your current in-flight requests.",
        retryable=True,
    )
    attempts = 0
    sleeps = []

    def request():
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise error
        return "ok"

    assert with_retry(request, 3, sleep=sleeps.append) == "ok"
    assert sleeps == [5, 10]


@pytest.mark.parametrize(
    "body,message",
    [
        ([], "Response JSON must be an object"),
        ({"choices": [{}]}, "Response choice has no message"),
        ({"choices": "invalid"}, "Response has no choices"),
    ],
)
def test_llm_rejects_malformed_success_responses(body, message):
    llm = OpenRouterLLM(
        client(lambda _: httpx.Response(200, json=body)),
        "m",
        max_retries=1,
    )

    with pytest.raises(OpenRouterError, match=message):
        llm.generate("p", VisionResult)


def test_llm_rejects_non_json_success_response():
    llm = OpenRouterLLM(
        client(lambda _: httpx.Response(200, content=b"not-json")),
        "m",
        max_retries=1,
    )

    with pytest.raises(OpenRouterError, match="not valid JSON"):
        llm.generate("p", VisionResult)


def test_llm_ignores_malformed_optional_token_details():
    body = {
        "choices": [{"message": {"content": responses()[VisionResult].model_dump_json()}}],
        "usage": {
            "prompt_tokens": 1,
            "completion_tokens": 2,
            "completion_tokens_details": "invalid",
        },
    }
    llm = OpenRouterLLM(client(lambda _: httpx.Response(200, json=body)), "m")

    result, usage = llm.generate("p", VisionResult)

    assert result == responses()[VisionResult]
    assert usage["thought_tokens"] is None


@pytest.mark.parametrize(
    "content_type,rate,channels,byte_count",
    [
        ("audio/pcm", 24000, 1, 24000),
        ("audio/pcm;rate=16000", 16000, 1, 16000),
        ("audio/pcm;rate=24000;channels=2", 24000, 2, 48000),
    ],
)
def test_tts_wraps_pcm_as_wav(content_type, rate, channels, byte_count):
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, content=bytes(byte_count), headers={"content-type": content_type})

    audio = OpenRouterTTS(client(handler), "tts").synthesize("hi", "vi-VN", "Kore", "calm")
    pcm = Pcm.from_wav(audio)
    assert pcm.rate == rate and pcm.channels == channels
    assert pcm.duration == pytest.approx(0.5)
    assert seen["model"] == "tts"
    assert seen["input"] == "hi"
    assert seen["voice"] == "Kore"
    assert seen["response_format"] == "pcm"
    assert "Speak only in Vietnamese (vi-VN)" in seen["instructions"]
    assert "do not translate" in seen["instructions"]
    assert seen["instructions"].endswith("calm")


def test_qwen_resolves_voice_and_places_language_direction_in_input():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, content=bytes(24000), headers={"content-type": "audio/pcm"})

    tts = OpenRouterTTS(client(handler), "qwen/qwen-audio-3.1-tts-flash")
    tts.synthesize("xin chao", "vi-VN", "Kore", "Gemini director prompt")

    assert seen["voice"] == "qwen-audio-3.1-tts-flash-may_vi"
    assert seen["input"] == "xin chao"
    assert "Speak only in Vietnamese" not in seen["input"]
    assert "Gemini director prompt" not in seen["input"]
    assert "instructions" not in seen


@pytest.mark.parametrize(
    "locale,expected",
    [
        ("vi-VN", "qwen-audio-3.1-tts-flash-may_vi"),
        ("en-US", "longanhuan_v3.1"),
        ("ja-JP", "longanhuan_v3.1"),
    ],
)
def test_qwen_flash_selects_locale_compatible_default_voice(locale, expected):
    tts = OpenRouterTTS(client(lambda _: httpx.Response(500)), "qwen/qwen-audio-3.1-tts-flash")

    assert tts.resolve_voice(locale, "Kore") == expected


def test_qwen_keeps_supported_multilingual_voice():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, content=bytes(24000), headers={"content-type": "audio/pcm"})

    tts = OpenRouterTTS(client(handler), "qwen/qwen-audio-3.1-tts-flash")
    tts.synthesize("hello", "en-US", "longanhuan_v3.1", "unused")

    assert seen["voice"] == "longanhuan_v3.1"
    assert seen["input"] == "hello"
    assert "instructions" not in seen


def test_qwen_next_uses_speaker_prompt_without_voice_field():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, content=bytes(24000), headers={"content-type": "audio/pcm"})

    tts = OpenRouterTTS(client(handler), "qwen/qwen-audio-3.1-tts-next")
    tts.synthesize("Kỹ năng nào sẽ định hình công việc?", "vi-VN", "Kore", "Warm educator")

    assert seen == {
        "model": "qwen/qwen-audio-3.1-tts-next",
        "input": (
            "Use a female adult voice. Warm educator\n"
            f"{speech_direction('', 'vi-VN')}\n\n"
            "Read this text naturally: "
            "Kỹ năng nào sẽ định hình công việc?"
        ),
        "response_format": "pcm",
    }
    assert "voice" not in seen
    assert "instructions" not in seen


def test_qwen_next_prompt_matches_requested_language():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, content=bytes(24000), headers={"content-type": "audio/pcm"})

    OpenRouterTTS(client(handler), "qwen/qwen-audio-3.1-tts-next").synthesize(
        "How does vector search work?", "en-US", "Kore", "Measured educator"
    )

    assert "Speak only in English (en-US)" in seen["input"]
    assert "Use a female adult voice" in seen["input"]
    assert "voice" not in seen


def test_qwen_next_resolve_voice_does_not_pollute_cache_identity():
    tts = OpenRouterTTS(client(lambda _: httpx.Response(500)), "qwen/qwen-audio-3.1-tts-next")

    assert tts.resolve_voice("vi-VN", "Kore") == ""
    assert tts.resolve_voice("en-US", "Puck") == ""


def test_qwen_cache_identity_changes_for_text_only_flash_payload():
    tts = OpenRouterTTS(client(lambda _: httpx.Response(500)), "qwen/qwen-audio-3.1-tts-flash")

    assert tts.cache_id.endswith(":qwen-input-v2")


def test_non_qwen_openrouter_keeps_voice_and_instructions():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, content=bytes(24000), headers={"content-type": "audio/pcm"})

    tts = OpenRouterTTS(client(handler), "google/gemini-tts")
    tts.synthesize("hello", "en-US", "Kore", "Warm educator")

    assert seen["voice"] == "Kore"
    assert "Speak only in English (en-US)" in seen["instructions"]
    assert seen["instructions"].endswith("Warm educator")


def test_tts_rejects_incomplete_stereo_pcm_frames():
    def handler(request):
        return httpx.Response(
            200,
            content=bytes(3),
            headers={"content-type": "audio/pcm;rate=24000;channels=2"},
        )

    with pytest.raises(OpenRouterError, match="complete 16-bit PCM"):
        OpenRouterTTS(client(handler), "tts", max_retries=1).synthesize("hi", "vi-VN", "Kore", "calm")
