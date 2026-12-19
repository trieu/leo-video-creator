"""Full workflow with real FFmpeg; fake AI services."""
import json
import subprocess

import httpx
import pytest
from conftest import responses, wav_bytes

from leo_video_pipeline.ai.openrouter import OpenRouterLLM, OpenRouterTTS
from leo_video_pipeline.models import VisionResult
from leo_video_pipeline.service import VideoService

pytestmark = pytest.mark.integration


def probe(path, stream, entry):
    return subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", stream, "-count_frames",
                                    "-show_entries", f"stream={entry}", "-of", "csv=p=0", str(path)],
                                   text=True).strip()


@pytest.mark.parametrize("music", [None, ("music.wav", wav_bytes(0.7))])
def test_end_to_end(env, tmp_path, music):
    record, _ = env.submit(music=music)
    result = env.service().execute(record.job_id)
    video = env.store.get_file(result["video"], tmp_path / "out.mp4")
    assert abs(result["av_delta_seconds"]) < 0.1
    assert int(probe(video, "v:0", "nb_read_frames")) == round(result["duration"] * env.settings.fps)
    assert probe(video, "a:0", "sample_rate") == "48000"
    assert env.store.exists(result["voiceover"]) and result["segments"] == 5
    assert result["editorial_segments"] == 3
    assert result["editorial_content_segments"] == 2
    assert result["summary_segments"] == 2
    assert result["opening_scenes"] == result["closing_scenes"] == 1
    assert result["rendered_scenes"] == 6
    assert len(env.store.get_json(f"jobs/{record.job_id}/usage.json")) == 8
    assert result["total_tokens"] == 8
    assert result["actual_text_model"] == "llm"
    assert result["actual_tts_model"] == "tts"
    assert result["total_cost"] is None


def test_openrouter_over_mocked_http(env):
    canned = {schema.__name__: answer.model_dump_json() for schema, answer in responses().items()}
    vision_index = 0

    def handler(request):
        nonlocal vision_index
        if request.url.path.endswith("audio/speech"):
            return httpx.Response(200, content=bytes(24000), headers={"content-type": "audio/pcm"})
        body = json.loads(request.content)
        name = body["response_format"]["json_schema"]["name"]
        content = canned[name]
        if name == "VisionResult":
            answer = responses()[VisionResult].model_copy(deep=True)
            answer.image_facts = [
                answer.image_facts[0].model_copy(update={"i": vision_index})
            ]
            vision_index += 1
            content = answer.model_dump_json()
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    client = httpx.Client(base_url="https://openrouter.ai/api/v1/", transport=httpx.MockTransport(handler))
    service = VideoService(env.settings, env.jobs, env.store, env.saver,
                           lambda _: (OpenRouterLLM(client, "m"), OpenRouterTTS(client, "t")))
    record, _ = env.submit()
    result = service.execute(record.job_id)
    assert result["segments"] == 5
    assert result["summary_segments"] == 2


@pytest.mark.parametrize("env", ["memory"], indirect=True)
def test_summary_can_be_disabled_without_changing_closing_contract(env):
    record, _ = env.submit(summary_enabled=False)

    result = env.service().execute(record.job_id)

    assert result["segments"] == result["editorial_segments"] == 3
    assert result["summary_segments"] == 0
    assert result["rendered_scenes"] == 4
    assert len(env.store.get_json(f"jobs/{record.job_id}/usage.json")) == 6
