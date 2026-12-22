import hashlib
from pathlib import Path
from unittest.mock import Mock

import pytest
from conftest import FakeLLM, FakeTTS, responses

from leo_video_pipeline import pipeline as pipeline_module
from leo_video_pipeline.audio import Narration
from leo_video_pipeline.jobs import InputFile
from leo_video_pipeline.models import (
    ContentResult,
    KeyTakeawayResult,
    SegmentAudio,
    SentenceClip,
    SummaryPlan,
    VisionResult,
    VisualPlan,
)
from leo_video_pipeline.pipeline import VideoPipeline
from storage import LocalArtifactStore


@pytest.fixture
def pipeline_factory(tmp_path, request_factory, small_settings):
    def make(**spec_overrides):
        spec = request_factory(**spec_overrides)
        store = LocalArtifactStore(tmp_path / spec.job_id)
        ffmpeg = Mock()
        return VideoPipeline(spec, small_settings, FakeLLM(), FakeTTS(), store, ffmpeg), ffmpeg

    return make


def narration_with_durations(path: Path, durations: list[float]) -> Narration:
    cursor = 0.0
    segments = []
    for segment_id, duration in enumerate(durations, 1):
        segments.append(
            SegmentAudio(
                segment_id,
                path,
                cursor,
                duration,
                (SentenceClip(f"sentence {segment_id}", cursor, duration),),
                (f"word {segment_id}",),
            )
        )
        cursor += duration
    return Narration(tuple(segments), path, cursor)


def put_stage(pipeline: VideoPipeline, node: str, value) -> None:
    pipeline.store.put_json(
        pipeline.key(pipeline.ARTIFACTS[node]),
        value.model_dump(mode="json"),
    )


def test_ledger_recovers_render_outputs_when_marker_is_corrupt(pipeline_factory):
    pipeline, _ = pipeline_factory()
    marker = pipeline.key(pipeline.ARTIFACTS["render_scenes"])
    visual = pipeline.key("render/visual_001.mp4")
    pipeline.store.put_bytes(marker, b"not-json")
    pipeline.store.put_bytes(visual, b"video")

    assert pipeline.output_keys("render_scenes") == [marker, visual]


def test_ledger_rejects_non_mapping_receipts_and_invalid_scene_lists(
    pipeline_factory,
):
    pipeline, _ = pipeline_factory()
    receipt_key = pipeline.receipt_key("enrich_content")
    pipeline.store.put_json(receipt_key, [])
    assert not pipeline.receipts_match("enrich_content")
    pipeline.store.put_json(receipt_key, {"outputs": []})
    assert not pipeline.receipts_match("enrich_content")

    marker = pipeline.key(pipeline.ARTIFACTS["render_scenes"])
    visual = pipeline.key("render/visual_001.mp4")
    pipeline.store.put_json(marker, {"scenes": "not-a-list"})
    pipeline.store.put_bytes(visual, b"video")
    assert pipeline.output_keys("render_scenes") == [marker, visual]
    pipeline.store.put_json(marker, {"scenes": ["jobs/another-job/video.mp4"]})
    assert pipeline.output_keys("render_scenes") == [marker, visual]


def test_ledger_proxies_and_malformed_receipts_are_safe(pipeline_factory):
    pipeline, _ = pipeline_factory()
    artifact_key = pipeline.key("probe")
    pipeline.store.put_bytes(artifact_key, b"probe")

    assert pipeline.dependency_keys("analyze_images") == []
    assert pipeline.fingerprints([artifact_key]) == {
        artifact_key: hashlib.sha256(b"probe").hexdigest()
    }
    assert pipeline.output_keys("enrich_content") == [
        pipeline.key("content.json")
    ]
    assert not pipeline.receipts_match("enrich_content")

    pipeline.ledger.receipts_match = Mock(side_effect=ValueError("invalid receipt"))
    assert not pipeline.done("enrich_content")


def test_images_reject_a_tampered_stored_input(
    pipeline_factory, tmp_path, small_settings
):
    original = b"original-image"
    spec_image = InputFile(
        name="source.png",
        sha256=hashlib.sha256(original).hexdigest(),
    )
    pipeline, _ = pipeline_factory(images=(spec_image,))
    pipeline.store.put_bytes(
        pipeline.key("inputs/images/source.png"),
        b"tampered-image",
    )

    with pytest.raises(RuntimeError, match="Stored input does not match"):
        pipeline.images(tmp_path)


def test_analyze_images_without_assets_records_one_empty_request(
    pipeline_factory, monkeypatch
):
    pipeline, _ = pipeline_factory(images=())
    asked = []
    monkeypatch.setattr(pipeline, "images", lambda work: [])
    monkeypatch.setattr(
        pipeline,
        "ask",
        lambda node, task: asked.append((node, task, len(task.images))),
    )

    pipeline.analyze_images()

    assert len(asked) == 1
    assert asked[0][0] == "analyze_images"
    assert asked[0][2] == 0


def test_generate_summary_preserves_complete_long_takeaways(
    pipeline_factory,
):
    pipeline, _ = pipeline_factory()
    editorial = responses()
    stale = editorial[KeyTakeawayResult].model_copy(deep=True)
    stale.ideas[0].highlight = " ".join(["meaningful"] * 21)
    for node, value in (
        ("analyze_images", editorial[VisionResult]),
        ("verify_content", editorial[ContentResult]),
        ("write_narration", pipeline_module.NarrationPlan.model_validate(
            editorial[pipeline_module.NarrationPlan].model_dump()
        )),
        ("extract_takeaways", stale),
    ):
        put_stage(pipeline, node, value)

    pipeline.generate_summary()

    preserved = pipeline.load("extract_takeaways", KeyTakeawayResult)
    assert preserved.ideas[0].highlight == stale.ideas[0].highlight
    assert pipeline.load("generate_summary", SummaryPlan).enabled


def test_create_audio_preserves_long_summary_narration_without_repair(
    pipeline_factory, monkeypatch
):
    pipeline, ffmpeg = pipeline_factory(distribution_type="short_form")
    editorial = responses()
    put_stage(pipeline, "write_narration", editorial[pipeline_module.NarrationPlan])
    put_stage(pipeline, "generate_summary", editorial[SummaryPlan])

    def build(self, plan, spec, work):
        path = work / "narration_full.wav"
        path.write_bytes(b"wav")
        return narration_with_durations(path, [1.0, 1.0, 1.0, 21.2, 5.0])

    def encode(args, label):
        Path(args[-1]).write_bytes(b"mp3")

    repair = Mock()
    fallback = Mock()
    monkeypatch.setattr(pipeline_module.NarrationBuilder, "build", build)
    monkeypatch.setattr(pipeline, "_repair_summary_runtime", repair)
    monkeypatch.setattr(pipeline, "_deterministic_summary_fallback", fallback)
    ffmpeg.run.side_effect = encode

    pipeline.create_audio()

    repair.assert_not_called()
    fallback.assert_not_called()
    assert pipeline.store.exists(pipeline.key("audio/narration_full.wav"))
    assert pipeline.store.exists(pipeline.key("audio/narration_full.mp3"))
    marker = pipeline.store.get_json(pipeline.key("audio/narration.json"))
    assert [item["duration"] for item in marker["segments"]] == [1.0, 1.0, 1.0, 21.2, 5.0]


def test_deterministic_summary_fallback_handles_evidence_gap(
    pipeline_factory,
):
    pipeline, _ = pipeline_factory(distribution_type="short_form")
    table = responses()
    put_stage(pipeline, "write_narration", table[pipeline_module.NarrationPlan])
    put_stage(pipeline, "verify_content", table[ContentResult])
    put_stage(pipeline, "extract_takeaways", KeyTakeawayResult(
        ideas=[],
        evidence_gaps=["The supplied material supports no distinct takeaway."],
    ))
    summary = table[SummaryPlan].model_copy(deep=True)

    with pytest.raises(RuntimeError, match="exactly three supported takeaways"):
        pipeline._deterministic_summary_fallback(summary, [(1, 9.5, 8.0)])


def test_deterministic_summary_fallback_bounds_scene_one_word_count(
    pipeline_factory,
):
    pipeline, _ = pipeline_factory(distribution_type="short_form")
    table = responses()
    put_stage(pipeline, "write_narration", table[pipeline_module.NarrationPlan])
    put_stage(pipeline, "verify_content", table[ContentResult])
    put_stage(pipeline, "extract_takeaways", table[KeyTakeawayResult])
    summary = table[SummaryPlan].model_copy(deep=True)

    repaired = pipeline._deterministic_summary_fallback(
        summary,
        [(1, 12.3, 8.0)],
    )

    narration = repaired.scenes[0].narration
    assert narration.startswith("In summary, there are three important ideas to remember.")
    assert "Unified customer context" in narration
    assert "Shared context" in narration
    assert "trusted profile" in narration
    assert len(narration.split(".")) == 5


def test_deterministic_summary_fallback_preserves_recap_meaning(
    pipeline_factory,
):
    pipeline, _ = pipeline_factory(distribution_type="short_form")
    table = responses()
    put_stage(pipeline, "write_narration", table[pipeline_module.NarrationPlan])
    put_stage(pipeline, "verify_content", table[ContentResult])
    put_stage(pipeline, "extract_takeaways", table[KeyTakeawayResult])

    repaired = pipeline._deterministic_summary_fallback(
        table[SummaryPlan],
        [(2, 21.2, 8.0)],
    )

    assert repaired.scenes[1].narration == (
        "How do unified context and a trusted profile improve customer decisions? "
        "Unified context and a trusted profile connect customer data to more "
        "consistent decisions."
    )


@pytest.mark.parametrize(
    "usage,expected_tokens,expected_cost",
    [
        (
            [
                {
                    "prompt_tokens": 10,
                    "output_tokens": 4,
                    "thought_tokens": 2,
                    "total_tokens": 16,
                    "cost": 0.001,
                },
                {
                    "prompt_tokens": 7,
                    "output_tokens": 3,
                    "thought_tokens": 1,
                    "total_tokens": None,
                    "cost": 0.002,
                },
            ],
            26,
            0.003,
        ),
        (
            [
                {"total_tokens": 12, "cost": 0.001},
                {"total_tokens": 8, "cost": None},
            ],
            20,
            None,
        ),
    ],
)
def test_usage_totals_are_accurate_and_honest(
    usage,
    expected_tokens,
    expected_cost,
):
    assert pipeline_module.VideoPipeline._usage_totals(usage) == (
        expected_tokens,
        expected_cost,
    )


def test_usage_totals_do_not_claim_cost_without_usage():
    assert pipeline_module.VideoPipeline._usage_totals([]) == (0, None)


def test_runtime_repair_persists_summary_and_refreshes_receipt(
    pipeline_factory, monkeypatch
):
    pipeline, _ = pipeline_factory()
    table = responses()
    repaired = table[SummaryPlan]
    put_stage(pipeline, "extract_takeaways", table[KeyTakeawayResult])
    put_stage(pipeline, "verify_content", table[ContentResult])
    monkeypatch.setattr(
        pipeline.prompts,
        "run",
        Mock(return_value=repaired),
    )
    record_complete = Mock()
    monkeypatch.setattr(pipeline, "record_complete", record_complete)

    result = pipeline._repair_summary_runtime(
        table[SummaryPlan],
        table[pipeline_module.NarrationPlan],
        [(1, 9.0, 8.0)],
    )

    assert result == repaired
    assert pipeline.store.get_json(
        pipeline.key(pipeline.ARTIFACTS["generate_summary"])
    ) == repaired.model_dump(mode="json")
    record_complete.assert_called_once_with("generate_summary")


def test_render_scenes_reuses_existing_closing_metadata_and_video(
    pipeline_factory, monkeypatch
):
    pipeline, ffmpeg = pipeline_factory()
    table = responses()
    narration = table[pipeline_module.NarrationPlan]
    visuals = table[VisualPlan]
    wav = Path("narration.wav")
    rendered_audio = narration_with_durations(wav, [1.0, 1.0, 1.0])
    monkeypatch.setattr(
        pipeline,
        "presentation_plans",
        Mock(return_value=(narration, visuals)),
    )
    monkeypatch.setattr(pipeline, "narration", Mock(return_value=rendered_audio))
    monkeypatch.setattr(pipeline, "images", Mock(return_value=[]))
    put_stage(pipeline, "analyze_images", table[VisionResult])
    for index in range(1, 5):
        pipeline.store.put_bytes(
            pipeline.key(f"render/visual_{index:03d}.mp4"),
            f"scene-{index}".encode(),
        )
    generated_at = "2026-01-02T03:04:05+00:00"
    pipeline.store.put_json(
        pipeline.key("render/closing.json"),
        {"generated_at": generated_at},
    )
    monkeypatch.setattr(pipeline_module, "FontProvider", Mock())
    monkeypatch.setattr(pipeline_module, "FrameComposer", Mock())
    monkeypatch.setattr(pipeline_module, "SceneRenderer", Mock())
    ffmpeg.map_concurrent.side_effect = lambda jobs, label: [job() for job in jobs]

    pipeline.render_scenes()

    scenes = pipeline.store.get_json(
        pipeline.key(pipeline.ARTIFACTS["render_scenes"])
    )["scenes"]
    assert scenes == [
        pipeline.key(f"render/visual_{index:03d}.mp4")
        for index in range(1, 5)
    ]
    pipeline_module.SceneRenderer.assert_called_once()
    closing_metadata = pipeline_module.SceneRenderer.call_args.args[3]
    assert closing_metadata.final_title == narration.closing_title
    assert closing_metadata.call_to_action == narration.closing_call_to_action
    pipeline_module.SceneRenderer.return_value.render.assert_not_called()
    pipeline_module.SceneRenderer.return_value.render_closing.assert_not_called()


def test_render_scenes_regenerates_corrupt_closing_metadata(
    pipeline_factory, monkeypatch, tmp_path
):
    pipeline, ffmpeg = pipeline_factory()
    table = responses()
    visuals = table[VisualPlan]
    narration = narration_with_durations(Path("narration.wav"), [1.0])
    monkeypatch.setattr(
        pipeline,
        "presentation_plans",
        Mock(return_value=(table[pipeline_module.NarrationPlan], visuals)),
    )
    monkeypatch.setattr(pipeline, "narration", Mock(return_value=narration))
    monkeypatch.setattr(pipeline, "images", Mock(return_value=[]))
    put_stage(pipeline, "analyze_images", table[VisionResult])
    pipeline.store.put_json(pipeline.key("render/closing.json"), {"invalid": True})
    for index in range(1, 3):
        pipeline.store.put_bytes(
            pipeline.key(f"render/visual_{index:03d}.mp4"),
            f"scene-{index}".encode(),
        )
    monkeypatch.setattr(pipeline_module, "FontProvider", Mock())
    monkeypatch.setattr(pipeline_module, "FrameComposer", Mock())
    renderer = Mock()
    closing_path = tmp_path / "closing.mp4"

    def render_closing(*args):
        closing_path.write_bytes(b"closing")
        return closing_path

    renderer.return_value.render_closing.side_effect = render_closing
    monkeypatch.setattr(pipeline_module, "SceneRenderer", renderer)
    ffmpeg.map_concurrent.side_effect = lambda jobs, label: [job() for job in jobs]

    pipeline.render_scenes()

    queued = ffmpeg.map_concurrent.call_args.args[0]
    assert len(queued) == 1
    closing = pipeline.store.get_json(pipeline.key("render/closing.json"))
    assert "generated_at" in closing
    pipeline_module.SceneRenderer.return_value.render_closing.assert_called_once()


def test_assemble_rejects_tampered_stored_music(pipeline_factory):
    original = b"music"
    pipeline, _ = pipeline_factory(
        music=InputFile(
            name="theme.wav",
            sha256=hashlib.sha256(original).hexdigest(),
        )
    )
    pipeline.store.put_bytes(pipeline.key("audio/narration_full.wav"), b"wav")
    pipeline.store.put_json(
        pipeline.key(pipeline.ARTIFACTS["render_scenes"]),
        {"scenes": []},
    )
    pipeline.store.put_bytes(
        pipeline.key("inputs/music/theme.wav"),
        b"tampered-music",
    )
    pipeline.narration = Mock(
        return_value=narration_with_durations(Path("narration.wav"), [])
    )

    with pytest.raises(RuntimeError, match="Stored music does not match"):
        pipeline.assemble()


def test_assemble_without_music_produces_result_metadata(
    pipeline_factory, monkeypatch
):
    pipeline, ffmpeg = pipeline_factory(music=None)
    table = responses()
    wav = Path("narration.wav")
    narration = narration_with_durations(wav, [1.0, 1.0, 1.0])
    put_stage(pipeline, "write_narration", table[pipeline_module.NarrationPlan])
    put_stage(pipeline, "generate_summary", table[SummaryPlan])
    pipeline.store.put_bytes(pipeline.key("audio/narration_full.wav"), b"wav")
    scene_key = pipeline.key("render/visual_001.mp4")
    pipeline.store.put_bytes(scene_key, b"scene")
    pipeline.store.put_json(
        pipeline.key(pipeline.ARTIFACTS["render_scenes"]),
        {"scenes": [scene_key]},
    )
    monkeypatch.setattr(pipeline, "narration", Mock(return_value=narration))

    subtitle_writer = Mock()

    def write_subtitles(segments, path):
        path.write_bytes(b"subtitles")
        return path

    subtitle_writer.write.side_effect = write_subtitles
    monkeypatch.setattr(
        pipeline_module,
        "AssSubtitleWriter",
        Mock(return_value=subtitle_writer),
    )
    assembler = Mock()

    def assemble_video(scenes, subtitles, wav, duration, output, music):
        output.write_bytes(b"video")
        return output

    assembler.assemble.side_effect = assemble_video
    monkeypatch.setattr(
        pipeline_module,
        "VideoAssembler",
        Mock(return_value=assembler),
    )
    ffmpeg.validate_video.return_value = 3.01

    pipeline.assemble()

    result = pipeline.store.get_json(
        pipeline.key(pipeline.ARTIFACTS["assemble"])
    )
    assert result["video"] == pipeline.key("video.mp4")
    assert result["segments"] == 3
    assert result["summary_segments"] == 2
    assert result["rendered_scenes"] == 6
    assert result["av_delta_seconds"] == pytest.approx(0.01)
    _, _, _, _, _, music = assembler.assemble.call_args.args
    assert music is None


def test_resume_rules_require_known_next_node_and_completed_prefix(
    pipeline_factory, monkeypatch
):
    pipeline, _ = pipeline_factory()
    monkeypatch.setattr(pipeline, "done", lambda node: node != "verify_content")

    assert not pipeline._can_resume((), [])
    assert not pipeline._can_resume(("verify_content",), ["analyze_images"])
    assert not pipeline._can_resume(("unknown",), ["analyze_images"])
    assert not pipeline._can_resume(("verify_content",), ["unknown"])
    assert not pipeline._can_resume(("verify_content",), [])
    assert pipeline._can_resume(
        ("verify_content",),
        ["analyze_images", "enrich_content"],
    )
