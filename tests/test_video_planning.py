import json
import shutil
from pathlib import Path

import pytest

from leo_video_pipeline.config import Settings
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
    planning = VideoScriptPlanning.from_markdown(TEMPLATE, ["info-transformer.png"])
    validate(planning.job)
    narration = planning.narration_plan()
    visuals = planning.visual_plan()
    assert [s.segment_id for s in narration.segments] == [1, 2, 3]
    assert [s.segment_id for s in visuals.scenes] == [1, 2, 3]
    assert planning.scenes[1].image == "info-transformer.png"
    assert narration.segments[1].source_image_index == 0
    assert visuals.scenes[1].image_index == 0
    assert visuals.scenes[1].visual_type == "image"
    assert narration.segments[0].purpose == "hook"
    assert narration.segments[0].duration == 6
    assert narration.segments[1].emphasis_words == ["Query", "Key", "Value"]
    assert planning.job["summary_enabled"] is False


def test_image_scene_uses_loader_index():
    text = TEMPLATE.replace(
        "#### Visual image\n\n![transformer](info-transformer.png)\n\n",
        "",
    ).replace("| Purpose | explain |", "| Purpose | explain |\n| Image | b.png |")
    planning = VideoScriptPlanning.from_markdown(text, ["a.png", "b.png"])
    assert planning.narration_plan().segments[1].source_image_index == 1
    assert planning.visual_plan().scenes[1].visual_type == "image"
    with pytest.raises(ScriptError, match="not found"):
        VideoScriptPlanning.from_markdown(text, ["a.png"]).visual_plan()


def test_narration_rejects_untranslated_source_language():
    text = TEMPLATE.replace(
        "Kiến trúc nào đứng sau phần lớn AI tạo sinh ngày nay?",
        "The source image shows strong customer growth.",
        1,
    )

    with pytest.raises(ScriptError, match="Scene 1:.*source-language"):
        VideoScriptPlanning.from_markdown(text).narration_plan()


def test_duplicate_image_names_keep_first_loader_index():
    text = TEMPLATE.replace(
        "#### Visual image\n\n![transformer](info-transformer.png)\n\n",
        "",
    ).replace("| Purpose | explain |", "| Purpose | explain |\n| Image | a.png |")
    planning = VideoScriptPlanning.from_markdown(text, ["a.png", "b.png", "a.png"])

    assert planning.narration_plan().segments[1].source_image_index == 0
    assert planning.visual_plan().scenes[1].image_index == 0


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
    for path in paths:
        assert path.read_bytes().endswith(b"\n")
        assert isinstance(json.loads(path.read_text(encoding="utf-8")), dict)

    narration = json.loads((tmp_path / "narration-plan.json").read_text(encoding="utf-8"))
    visuals = json.loads((tmp_path / "visual-plan.json").read_text(encoding="utf-8"))
    assert [scene["segment_id"] for scene in narration["segments"]] == [1, 2, 3]
    assert [scene["segment_id"] for scene in visuals["scenes"]] == [1, 2, 3]
    assert visuals["scenes"][1]["image_index"] == 0


def test_public_usage_from_sample_file(tmp_path):
    planning = VideoScriptPlanning.from_file(PATH)

    assert len(planning.narration_plan().segments) == 3
    assert len(planning.visual_plan().scenes) == 3
    assert planning.visual_plan().scenes[1].image_index == 0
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
    assert VoiceParser().parse(text).scenes[0].model_dump()["voice"] == "Kore"


@pytest.mark.parametrize(
    "image",
    [
        "![transformer](info-transformer.png \"Transformer diagram\")",
        "![transformer](<info-transformer.png>)",
        "  ![transformer](info-transformer.png)  ",
    ],
)
def test_visual_image_accepts_common_markdown_forms(image):
    text = TEMPLATE.replace("![transformer](info-transformer.png)", image)

    planning = VideoScriptPlanning.from_markdown(text, ["info-transformer.png"])

    assert planning.visual_plan().scenes[1].image_index == 0


def test_visual_image_conflicts_with_image_field():
    text = TEMPLATE.replace(
        "| Purpose | explain |",
        "| Purpose | explain |\n| Image | other.png |",
    )

    with pytest.raises(ScriptError, match="conflicts with Image field"):
        VideoScriptPlanning.from_markdown(text)


def test_visual_direction_generates_image_alongside_loaded_images(
    tmp_path,
    monkeypatch,
):
    source = tmp_path / "video-script.md"
    source.write_text(TEMPLATE, encoding="utf-8")
    shutil.copy(PATH.parent / "info-transformer.png", tmp_path / "info-transformer.png")
    prompts = []

    def save_generated(_data, target):
        target.write_bytes(b"generated-image")

    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda prompt, _settings: prompts.append(prompt) or b"image",
    )
    monkeypatch.setattr("leo_video_pipeline.image._save_image", save_generated)

    request = VideoJobRequest.from_script(
        source,
        generation_settings=Settings(),
    )

    assert len(prompts) == 1
    assert "Mạng neural phát sáng, tiêu đề bài báo hiện dần." in prompts[0]
    assert request.authored_narration is not None
    assert request.authored_visuals is not None
    names = [image.name for image in request.images]
    assert "generated-scene-1.png" in names
    assert "info-transformer.png" in names
    assert request.authored_narration.segments[0].source_image_index == names.index(
        "generated-scene-1.png"
    )
    assert request.authored_visuals.scenes[0].image_index == names.index(
        "generated-scene-1.png"
    )
    assert request.authored_visuals.scenes[1].image_index == names.index(
        "info-transformer.png"
    )
    assert request.authored_visuals.scenes[2].visual_type == "text_card"
    VideoJobRequest.from_script(source, generation_settings=Settings())
    assert len(prompts) == 1


def test_visual_direction_and_visual_image_are_rejected_together():
    text = TEMPLATE.replace(
        "#### Visual image\n\n![transformer](info-transformer.png)",
        "#### Visual direction\n\nGenerate a new transformer illustration.\n\n"
        "#### Visual image\n\n![transformer](info-transformer.png)",
    )

    with pytest.raises(ScriptError, match="cannot both be used"):
        VideoScriptPlanning.from_markdown(text)


def test_empty_visual_direction_does_not_conflict_with_visual_image():
    text = TEMPLATE.replace(
        "#### Visual image\n\n![transformer](info-transformer.png)",
        "#### Visual direction\n\n   \n\n"
        "#### Visual image\n\n![transformer](info-transformer.png)",
    )

    planning = VideoScriptPlanning.from_markdown(text, ["info-transformer.png"])

    assert planning.visual_plan().scenes[1].image_index == 0


def test_visual_image_requires_exactly_one_markdown_image():
    text = TEMPLATE.replace(
        "![transformer](info-transformer.png)",
        "Use this image, then add ![extra](other.png)",
    )

    with pytest.raises(ScriptError, match="exactly one Markdown image"):
        VideoScriptPlanning.from_markdown(text)


def test_fenced_scene_heading_is_narration_content():
    text = TEMPLATE.replace(
        "Kiến trúc nào",
        "```text\n### Scene 99: Not a scene\n```\n\nKiến trúc nào",
        1,
    )

    scenes = VideoScriptPlanning.from_markdown(text).scenes

    assert [scene.number for scene in scenes] == [1, 2, 3]
    assert "### Scene 99: Not a scene" in scenes[0].narration


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("## Scenes", "## Shots", "exactly one"),
        ("### Scene 2:", "### Scene 5:", "numbered"),
        ("| Duration | 6 |", "| Durtion | 6 |", "unknown"),
        ("| Duration | 6 |", "| Duration | -1 |", "duration"),
        ("#### Narration\n\nKiến", "#### Narrtion\n\nKiến", "subsection"),
        ("#### Narration\n", "#### Narration\n#### Narration\n", "repeated subsection"),
    ],
)
def test_authoring_errors(old, new, message):
    with pytest.raises(ScriptError, match=message):
        VideoScriptPlanning.from_markdown(TEMPLATE.replace(old, new, 1))