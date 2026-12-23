from pathlib import Path

import pytest

from leo_video_pipeline.core_api import VideoJobRequest
from leo_video_pipeline.jobs import JobSpec
from leo_video_pipeline.schema.jsonmd import validate
from leo_video_pipeline.schema.video_script_planning import (
    Scene,
    ScriptError,
    ScriptMarkdownParser,
    VideoScriptPlanning,
)

PATH = Path(__file__).parents[1] / "sample/input9/video-script.md"
TEMPLATE = PATH.read_text(encoding="utf-8")


def test_template_parses_into_valid_job_and_plans():
    planning = VideoScriptPlanning.from_markdown(TEMPLATE)
    validate(planning.job)
    narration = planning.narration_plan()
    assert [s.segment_id for s in narration.segments] == [1, 2, 3]
    assert [s.segment_id for s in planning.visual_plan().scenes] == [1, 2, 3]
    assert narration.segments[0].purpose == "hook"
    assert narration.segments[0].duration == 6
    assert narration.segments[1].emphasis_words == ["Query", "Key", "Value"]
    assert planning.job["summary_enabled"] is False


def test_image_scene_uses_loader_index():
    text = TEMPLATE.replace("| Purpose | explain |", "| Purpose | explain |\n| Image | b.png |")
    planning = VideoScriptPlanning.from_markdown(text, ["a.png", "b.png"])
    assert planning.narration_plan().segments[1].source_image_index == 1
    assert planning.visual_plan().scenes[1].visual_type == "image"
    with pytest.raises(ScriptError, match="not found"):
        VideoScriptPlanning.from_markdown(text, ["a.png"]).visual_plan()


def test_windows_newlines():
    parser = ScriptMarkdownParser()
    assert parser.parse(TEMPLATE.replace("\n", "\r\n")) == parser.parse(TEMPLATE)


def test_export_writes_all_documents(tmp_path):
    paths = VideoScriptPlanning.from_file(PATH).export(tmp_path)
    assert sorted(p.name for p in paths) == [
        "narration-plan.json",
        "source-metadata.json",
        "video-script.json",
        "visual-plan.json",
    ]


def test_public_usage_from_sample_file(tmp_path):
    planning = VideoScriptPlanning.from_file(PATH)

    assert len(planning.narration_plan().segments) == 3
    assert len(planning.visual_plan().scenes) == 3
    assert planning.export(tmp_path)


def test_authored_plans_bypass_llm_stages(env):
    request = VideoJobRequest.from_script(PATH)
    record, _ = env.service().submit(**request.submission_fields())
    pipeline = env.service().pipeline(JobSpec.model_validate(record.spec))

    for node in (
        "analyze_images",
        "enrich_content",
        "verify_content",
        "write_narration",
        "extract_takeaways",
        "generate_summary",
        "plan_visuals",
    ):
        getattr(pipeline, node)()

    assert env.llm.prompts == []
    assert pipeline.load("write_narration", type(request.authored_narration)) == request.authored_narration
    assert pipeline.load("plan_visuals", type(request.authored_visuals)) == request.authored_visuals


def test_a_subclass_can_add_a_field():
    class VoiceScene(Scene):
        voice: str | None = None

    class VoiceParser(ScriptMarkdownParser):
        scene_class = VoiceScene

    text = TEMPLATE.replace("| Duration | 6 |", "| Duration | 6 |\n| Voice | Kore |")
    assert VoiceParser().parse(text).scenes[0].voice == "Kore"


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("## Scenes", "## Shots", "exactly one"),
        ("### Scene 2:", "### Scene 5:", "numbered"),
        ("| Duration | 6 |", "| Durtion | 6 |", "unknown"),
        ("| Duration | 6 |", "| Duration | -1 |", "duration"),
        ("#### Narration\n\nKiến", "#### Narrtion\n\nKiến", "subsection"),
    ],
)
def test_authoring_errors(old, new, message):
    with pytest.raises(ScriptError, match=message):
        VideoScriptPlanning.from_markdown(TEMPLATE.replace(old, new, 1))