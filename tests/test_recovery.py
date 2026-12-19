"""Deduplication, locking, checkpoint resume and idempotency, on both backends."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import png_bytes

from leo_video_pipeline.jobs import JobSpec
from leo_video_pipeline.media import FFmpeg
from leo_video_pipeline.models import VisualPlan
from leo_video_pipeline.service import JobBusy
from leo_video_pipeline.visuals import FontProvider, SceneRenderer

pytestmark = pytest.mark.integration


def test_identical_requests_share_one_job(env):
    first, created = env.submit()
    second, created_again = env.submit()
    assert created and not created_again and first.job_id == second.job_id
    for change in ({"images": [("1.png", png_bytes("red"))]}, {"voice": "Puck"}, {"revision": "2"}):
        assert env.submit(**change)[0].job_id != first.job_id


def test_job_id_ignores_operational_settings_and_secrets(env):
    first = env.submit()[0]
    env.settings = type(env.settings)(**{
        **env.settings.__dict__,
        "openrouter_api_key": "sk-x",
        "max_retries": 9,
        "render_workers": 2,
        "render_cpu_threads": 8,
    })
    assert env.submit()[0].job_id == first.job_id
    assert "sk-x" not in str(env.jobs.get(first.job_id).spec)


def test_failed_job_resumes_without_repeating_ai_calls(env):
    good, original = env.llm.table[VisualPlan], env.llm._complete
    failures = [RuntimeError("provider down")]

    def complete(request):
        if request.schema is VisualPlan and failures:
            env.llm.prompts.append(request.prompt)
            raise failures.pop()
        return original(request)

    env.llm.table[VisualPlan], env.llm._complete = good, complete
    record, _ = env.submit()
    with pytest.raises(RuntimeError, match="provider down"):
        env.service().execute(record.job_id)
    assert env.jobs.get(record.job_id).status == "failed"
    assert len(env.llm.prompts) == 8 and not env.tts.calls

    snapshot = env.service().pipeline(JobSpec.model_validate(record.spec)).build_graph(env.saver).get_state(
        {"configurable": {"thread_id": record.job_id}})
    assert snapshot.next == ("plan_visuals",)          # LangGraph checkpoint points at the failed node

    env.service().execute(record.job_id)
    assert len(env.llm.prompts) == 9                   # only plan_visuals ran again
    done = env.jobs.get(record.job_id)
    assert done.status == "succeeded" and done.attempts == 2 and done.error is None


def test_render_resumes_scene_by_scene_and_tts_is_not_repeated(env, monkeypatch):
    original, rendered = SceneRenderer.render, []

    def crash_on_third(self, scene, images, frames, index, directory):
        if index == 3 and 3 not in rendered:
            rendered.append(3)
            raise OSError("disk full")
        rendered.append(index)
        return original(self, scene, images, frames, index, directory)

    monkeypatch.setattr(SceneRenderer, "render", crash_on_third)
    record, _ = env.submit()
    with pytest.raises(OSError):
        env.service().execute(record.job_id)
    llm_calls, tts_calls = len(env.llm.prompts), len(env.tts.calls)
    env.service().execute(record.job_id)
    assert rendered == [1, 2, 3, 4, 5, 3]
    assert (len(env.llm.prompts), len(env.tts.calls)) == (llm_calls, tts_calls)


def test_finished_job_does_no_work_and_lost_checkpoint_is_harmless(env):
    record, _ = env.submit()
    first = env.service().execute(record.job_id)
    calls = len(env.llm.prompts), len(env.tts.calls)
    assert env.service().execute(record.job_id) == first
    env.saver.delete_thread(record.job_id)
    env.jobs.update(record.job_id, status="queued")
    assert env.service().execute(record.job_id) == first
    assert (len(env.llm.prompts), len(env.tts.calls)) == calls


def test_changed_stage_invalidates_only_downstream_work(env):
    record, _ = env.submit()
    env.service().execute(record.job_id)
    calls = len(env.llm.prompts), len(env.tts.calls)

    pipeline = env.service().pipeline(JobSpec.model_validate(record.spec))
    key = pipeline.key("narration_plan.json")
    narration = env.store.get_json(key)
    narration["title"] = "A changed narration plan"
    env.store.put_json(key, narration)
    pipeline.record_complete("write_narration")
    env.jobs.update(record.job_id, status="queued", result=None)

    env.service().execute(record.job_id)
    assert (len(env.llm.prompts), len(env.tts.calls)) == (calls[0] + 3, calls[1])


def test_corrupt_final_video_is_regenerated_without_repeating_ai(env):
    record, _ = env.submit()
    result = env.service().execute(record.job_id)
    calls = len(env.llm.prompts), len(env.tts.calls)
    env.store.put_bytes(result["video"], b"corrupt")

    assert env.service().execute(record.job_id) == result
    assert (len(env.llm.prompts), len(env.tts.calls)) == calls


def test_pipeline_spec_change_invalidates_existing_stage_receipts(env):
    record, _ = env.submit()
    env.service().execute(record.job_id)
    old_pipeline = env.service().pipeline(JobSpec.model_validate(record.spec))
    receipt = env.store.get_json(old_pipeline.receipt_key("analyze_images"))

    new_spec = JobSpec.model_validate({
        **record.spec,
        "pipeline_version": "future",
    })
    new_pipeline = env.service().pipeline(new_spec)

    assert receipt["spec"] != new_pipeline.spec_fingerprint()
    assert not new_pipeline.done("analyze_images")


def test_finished_job_regenerates_when_voiceover_is_missing(env, monkeypatch):
    record, _ = env.submit()
    result = {
        "video": f"jobs/{record.job_id}/video.mp4",
        "voiceover": f"jobs/{record.job_id}/audio/narration_full.mp3",
    }
    for key in result.values():
        env.store.put_bytes(key, b"data")
    env.jobs.update(record.job_id, status="succeeded", result=result)
    (Path(env.store.root) / result["voiceover"]).unlink()
    calls = []
    service = env.service()
    monkeypatch.setattr(FFmpeg, "require", lambda self: None)
    monkeypatch.setattr(FontProvider, "get", lambda self, size: Path("font.ttf"))
    monkeypatch.setattr(
        service,
        "pipeline",
        lambda spec: SimpleNamespace(run=lambda checkpointer: calls.append(spec.job_id) or result),
    )

    recovered = service.execute(record.job_id)
    assert recovered == {
        **result,
        "total_tokens": 0,
        "actual_text_model": "",
        "actual_tts_model": "gemini-3.1-flash-tts-preview",
        "total_cost": None,
    }
    assert calls == [record.job_id]


def test_two_workers_cannot_run_the_same_job(env):
    record, _ = env.submit()
    with env.jobs.lock(record.job_id) as held:
        assert held
        with pytest.raises(JobBusy):
            env.service().execute(record.job_id)
    assert not env.llm.prompts
