"""Full workflow with real FFmpeg; fake AI services."""
import json
import subprocess

import httpx
import pytest
from conftest import responses, wav_bytes

from video_pipeline.ai.openrouter import OpenRouterLLM, OpenRouterTTS
from video_pipeline.service import VideoService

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
    assert env.store.exists(result["voiceover"]) and result["segments"] == 3
    assert len(env.store.get_json(f"jobs/{record.job_id}/usage.json")) == 4


def test_openrouter_over_mocked_http(env):
    canned = {schema.__name__: answer.model_dump_json() for schema, answer in responses().items()}

    def handler(request):
        if request.url.path.endswith("audio/speech"):
            return httpx.Response(200, content=bytes(24000), headers={"content-type": "audio/pcm"})
        name = json.loads(request.content)["response_format"]["json_schema"]["name"]
        return httpx.Response(200, json={"choices": [{"message": {"content": canned[name]}}]})

    client = httpx.Client(base_url="https://openrouter.ai/api/v1/", transport=httpx.MockTransport(handler))
    service = VideoService(env.settings, env.jobs, env.store, env.saver,
                           lambda _: (OpenRouterLLM(client, "m"), OpenRouterTTS(client, "t")))
    record, _ = env.submit()
    assert service.execute(record.job_id)["segments"] == 3
