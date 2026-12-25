import logging
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import FakeLLM, FakeTTS, responses, scene

from leo_video_pipeline.ai import CachingTTS
from leo_video_pipeline.ai.base import with_retry
from leo_video_pipeline.config import Settings
from leo_video_pipeline.core_api import VideoCreator, VideoInput, VideoJobRequest
from leo_video_pipeline.jobs import InputFile, JobSpec, SourceMetadata, generation_settings
from leo_video_pipeline.models import ContentResult, NarrationPlan, VisionResult, VisualPlan
from leo_video_pipeline.prompts import (
    ContentPrompt,
    ContentVerificationPrompt,
    LocalizedPresentation,
    NarrationPrompt,
    PromptRunner,
    PromptStrategy,
    PromptTask,
    VisionPrompt,
    VisualPlanPrompt,
)
from storage import LocalArtifactStore


class ApiError(Exception):
    """Synthetic provider error carrying an HTTP-style status code."""

    def __init__(self, code):
        self.code = code


def test_retry_only_transient_errors():
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise ApiError(429)
        return "ok"

    assert with_retry(flaky, 3, sleep=lambda _: None) == "ok"

    def denied():
        calls.append(1)
        raise ApiError(403)

    calls.clear()
    with pytest.raises(ApiError):
        with_retry(denied, 3, sleep=lambda _: None)
    assert len(calls) == 1


def test_tts_cache_is_keyed_by_voice(tmp_path):
    inner = FakeTTS(0.05)
    tts = CachingTTS(inner, LocalArtifactStore(tmp_path))
    for voice in ("Kore", "Kore", "Puck"):
        tts.synthesize("hi", "en-US", voice, "calm")
    assert len(inner.calls) == 2


def test_tts_cache_uses_provider_resolved_voice(tmp_path):
    inner = FakeTTS(0.05)
    inner.resolve_voice = lambda locale, requested: f"{locale}:{requested}".lower()
    tts = CachingTTS(inner, LocalArtifactStore(tmp_path))

    tts.synthesize("hi", "vi-VN", "Kore", "calm")
    tts.synthesize("hi", "vi-VN", "different-gemini-voice", "calm")

    assert len(inner.calls) == 2


def test_service_applies_environment_voice_when_cli_omits_it(env):
    env.settings = replace(env.settings, tts_voice="Puck")

    record, _ = env.submit()

    assert JobSpec.model_validate(record.spec).voice == "Puck"


def test_public_creator_submits_validated_python_request(env):
    creator = VideoCreator(env.service())
    submission = creator.submit(
        VideoJobRequest(
            topic="API request",
            language="en",
            images=(VideoInput(name="api.png", content=b"png"),),
        )
    )

    assert submission.job_id.startswith("vid-")
    assert submission.created and submission.status == "queued"
    assert env.jobs.get(submission.job_id).spec["topic"] == "API request"


def test_public_request_schema_and_validation():
    schema = VideoJobRequest.model_json_schema()
    assert "topic" in schema["properties"]
    assert "content_type" in schema["properties"]
    assert "type" not in schema["properties"]
    assert "SourceMetadata" in str(schema)
    assert "localized closing card" in schema["properties"]["language"]["description"]
    assert "exactly two" in schema["properties"]["summary_enabled"]["description"]

    with pytest.raises(Exception, match="topic must not be empty"):
        VideoJobRequest(topic="  ", images=())
    with pytest.raises(Exception, match="Unsupported language"):
        VideoJobRequest(topic="API", language="xx", images=())
    with pytest.raises(Exception, match="Unsupported image extensions"):
        VideoJobRequest(topic="API", images=[("cover.txt", b"text")])


def test_public_creator_maps_provider_overrides(env):
    creator = VideoCreator(env.service())
    submission = creator.submit(
        VideoJobRequest(
            topic="Provider request",
            provider="openrouter",
            tts_provider="google",
            images=(VideoInput(name="api.png", content=b"png"),),
        )
    )
    spec = JobSpec.model_validate(env.jobs.get(submission.job_id).spec)

    assert spec.generation["ai_provider"] == "openrouter"
    assert spec.generation["tts_provider"] == "google"


def test_public_creator_null_providers_keep_environment_defaults(env):
    env.settings = replace(env.settings, ai_provider="google", tts_provider="openrouter")
    creator = VideoCreator(env.service())

    submission = creator.submit(
        VideoJobRequest(
            topic="Default providers",
            provider=None,
            tts_provider=None,
            images=(VideoInput(name="api.png", content=b"png"),),
        )
    )
    spec = JobSpec.model_validate(env.jobs.get(submission.job_id).spec)

    assert spec.generation["ai_provider"] == "google"
    assert spec.generation["tts_provider"] == "openrouter"


def test_service_null_provider_arguments_keep_environment_defaults(env):
    env.settings = replace(env.settings, ai_provider="google", tts_provider="openrouter")

    record, _ = env.submit(ai_provider=None, tts_provider=None)
    spec = JobSpec.model_validate(env.jobs.get(record.job_id).spec)

    assert spec.generation["ai_provider"] == "google"
    assert spec.generation["tts_provider"] == "openrouter"


def test_succeeded_job_without_integrity_receipts_is_rebuilt(env):
    record, _ = env.submit()
    result = {"video": f"jobs/{record.job_id}/video.mp4", "voiceover": f"jobs/{record.job_id}/audio/narration_full.mp3"}
    for path in result.values():
        env.store.put_bytes(path, b"data")
    env.jobs.update(record.job_id, status="succeeded", result=result)

    rebuilt = env.service().execute(record.job_id)
    assert rebuilt["video"] == result["video"]
    assert rebuilt["voiceover"] == result["voiceover"]
    assert rebuilt["segments"] == 5
    assert rebuilt["editorial_segments"] == 3
    assert rebuilt["summary_segments"] == 2
    assert rebuilt["rendered_scenes"] == 6
    assert env.llm.prompts and env.tts.calls


def test_planner_retries_with_feedback_then_succeeds(request_factory):
    table = responses()
    bad = VisualPlan(
        style="s",
        scenes=[scene(1, "image", 9), scene(2, "image", 0), scene(3, "image", 1)],
    )
    table[VisualPlan] = [bad, table[VisualPlan]]
    llm, usage = FakeLLM(table), []
    task = VisualPlanPrompt(
        request_factory(),
        Settings(),
        table[NarrationPlan],
        table[VisionResult],
        [_Asset(), _Asset()],
    )
    result = PromptRunner(llm, usage).run(task)
    assert result.scenes[0].visual_type == "text_card"
    assert result.scenes[0].image_index is None
    assert "Every video must begin with a text-only hook scene" in llm.prompts[1]
    assert len(usage) == 2


def test_visual_planner_repairs_source_language_display_text(request_factory):
    table = responses()
    request = request_factory(language="vi")
    narration = table[NarrationPlan].model_copy(deep=True)
    narration.title = "Góc nhìn thống nhất"
    bad = table[VisualPlan].model_copy(deep=True)
    for item in bad.scenes:
        item.title = "Tiêu đề cụ thể"
        item.caption = "Mô tả dữ liệu hỗ trợ"
        item.highlight = "Điểm chính cần nhớ"
    bad.scenes[0].title = narration.title
    bad.scenes[1].caption = "Retrieval Augmented Generation"
    repaired = bad.model_copy(deep=True)
    repaired.scenes[1].caption = "Khái niệm truy hồi dữ liệu tăng cường sinh văn bản"
    table[VisualPlan] = [bad, repaired]

    task = VisualPlanPrompt(
        request,
        Settings(),
        narration,
        table[VisionResult],
        [_Asset(), _Asset()],
    )
    llm, usage = FakeLLM(table), []

    result = PromptRunner(llm, usage).run(task)

    assert result.scenes[1].caption == "Khái niệm truy hồi dữ liệu tăng cường sinh văn bản"
    assert "Localize the rejected visual plan into Vietnamese" in llm.prompts[1]
    assert "Scene 2 caption" in llm.prompts[1]
    assert len(usage) == 2


def test_visual_prompt_reserves_source_metadata_for_renderer(request_factory):
    table = responses()
    task = VisualPlanPrompt(request_factory(), Settings(), table[NarrationPlan], table[VisionResult], [_Asset()])
    prompt = task.render()
    assert "source attribution, contact details" in prompt
    assert "rendered automatically in a dedicated lower-third card" in prompt
    assert "trieu@leocdp.com" not in prompt
    assert "https://leocdp.com/" not in prompt


def test_narration_prompt_localizes_closing_metadata(request_factory):
    table = responses()
    prompt = NarrationPrompt(
        request_factory(),
        Settings(),
        table[ContentResult],
        table[VisionResult],
    ).render()

    assert "`closing_title` and `closing_call_to_action`" in prompt
    assert "into English" in prompt


def test_narration_rejects_untranslated_closing_metadata(request_factory):
    table = responses()
    plan = table[NarrationPlan].model_copy(
        update={
            "closing_title": "Predictive Reality: Bộ não kiến tạo hiện thực?",
            "closing_call_to_action": "Bạn đang thấy thế giới, hay chỉ thấy mô hình của não bộ?",
        }
    )
    task = NarrationPrompt(
        request_factory(),
        Settings(),
        table[ContentResult],
        table[VisionResult],
    )

    with pytest.raises(ValueError, match="must be translated into English"):
        task.validate(plan)


def test_narration_repairs_untranslated_closing_metadata(request_factory):
    table = responses()
    plan = table[NarrationPlan].model_copy(
        deep=True,
        update={
            "title": "Tại sao thành phố cần tác nhân AI?",
            "language": "vi",
            "closing_title": "LEO Video Creator",
            "closing_call_to_action": "Learn more about the topic.",
        },
    )
    for segment in plan.segments:
        segment.narration = "Nội dung này giải thích cách tác nhân AI hỗ trợ thành phố."
    localized = LocalizedPresentation(
        closing_title="LEO Video Creator dành cho thành phố",
        closing_call_to_action="Tìm hiểu thêm về chủ đề này.",
    )
    table[NarrationPlan] = [plan, plan]
    table[LocalizedPresentation] = localized
    llm, usage = FakeLLM(table), []
    task = NarrationPrompt(
        request_factory(language="vi"),
        Settings(),
        table[ContentResult],
        table[VisionResult],
    )

    repaired = PromptRunner(llm, usage).run(task)

    assert repaired.closing_title == localized.closing_title
    assert repaired.closing_call_to_action == localized.closing_call_to_action
    assert llm.requests[-1].schema is LocalizedPresentation
    assert llm.requests[-1].label == "localized_presentation_repair"
    assert llm.requests[-1].thinking == "LOW"
    assert "Translate the two closing-card values" in llm.prompts[-1]
    assert len(llm.prompts) == 2
    assert len(usage) == 2


def test_narration_does_not_repair_unrelated_validation_errors(request_factory):
    task = NarrationPrompt(
        request_factory(),
        Settings(),
        responses()[ContentResult],
        responses()[VisionResult],
    )

    assert task.repair_with_provider(
        responses()[NarrationPlan],
        ValueError("Narration segment 1: source-language sentence"),
        FakeLLM(),
    ) is None


@pytest.mark.parametrize(
    "duplicated",
    [
        "Author: Trieu",
        "Email: trieu@leocdp.com",
        "Website: https://leocdp.com",
    ],
)
def test_visual_prompt_rejects_duplicate_attribution(request_factory, duplicated):
    table = responses()
    bad = table[VisualPlan].model_copy(deep=True)
    bad.scenes[0].caption = duplicated
    task = VisualPlanPrompt(request_factory(), Settings(), table[NarrationPlan], table[VisionResult], [_Asset()])

    with pytest.raises(ValueError, match="duplicates author attribution"):
        task.validate(bad)


@pytest.mark.parametrize(
    "content_type",
    [
        "learning",
        "creative_ad",
        "business_report",
        "book_summary",
        "promotional",
        "documentary",
        "news_analysis",
    ],
)
def test_content_strategies_produce_dedicated_prompt_guidance(request_factory, content_type):
    request = request_factory(content_type=content_type)
    prompt = ContentPrompt(request, Settings(), responses()[VisionResult]).render()

    assert PromptStrategy.for_request(request, Settings()).content.name == content_type
    assert "evidence-based" in prompt
    assert request.profile.label in prompt


def test_short_form_composes_with_content_strategy(request_factory):
    request = request_factory(content_type="documentary", distribution_type="short_form")
    narration = NarrationPrompt(request, Settings(), responses()[ContentResult]).render()

    assert "2-6" in narration and "Documentary" in narration
    assert request.content_type == "documentary"
    assert request.distribution_type == "short_form"


def test_three_images_require_one_opening_and_three_explanation_segments(request_factory):
    request = request_factory(
        images=(
            InputFile(name="one.png", sha256="1"),
            InputFile(name="two.png", sha256="2"),
            InputFile(name="three.png", sha256="3"),
        )
    )
    prompt = NarrationPrompt(request, Settings(), responses()[ContentResult]).render()
    plan = responses()[NarrationPlan].model_copy(deep=True)
    plan.segments.append(
        plan.segments[-1].model_copy(
            update={
                "segment_id": 4,
                "source_image_index": 2,
            }
        )
    )

    NarrationPrompt(request, Settings(), responses()[ContentResult]).validate(plan)

    assert "Create 2-6 coherent segments" in prompt
    assert "Use every supplied image exactly once" in prompt


def test_three_images_reject_missing_explanation_segment(request_factory):
    request = request_factory(images=tuple(InputFile(name=f"{index}.png", sha256=str(index)) for index in range(3)))

    with pytest.raises(ValueError, match="assign every input image exactly once"):
        NarrationPrompt(request, Settings(), responses()[ContentResult]).validate(responses()[NarrationPlan])


@pytest.mark.parametrize(
    "content_type",
    [
        "learning",
        "creative_ad",
        "business_report",
        "book_summary",
        "promotional",
        "documentary",
        "news_analysis",
    ],
)
def test_every_content_type_requires_text_only_attention_opening(request_factory, content_type):
    request = request_factory(content_type=content_type)
    table = responses()
    narration_prompt = NarrationPrompt(request, Settings(), table[ContentResult]).render()
    task = VisualPlanPrompt(request, Settings(), table[NarrationPlan], table[VisionResult], [_Asset()])

    assert "Segment 1 must last at least five seconds" in narration_prompt
    assert 'purpose "hook"' in narration_prompt
    assert "Scene 1 must be a clear text-only card lasting at least five seconds" in task.render()
    bad = table[VisualPlan].model_copy(deep=True)
    bad.scenes[0] = scene(1, "image", 0)
    with pytest.raises(ValueError, match="text-only hook scene"):
        task.validate(bad)


def test_visual_plan_rejects_all_text_cards_when_images_exist(request_factory):
    table = responses()
    task = VisualPlanPrompt(
        request_factory(),
        Settings(),
        table[NarrationPlan],
        table[VisionResult],
        [_Asset(), _Asset()],
    )
    plan = table[VisualPlan].model_copy(deep=True)
    plan.scenes[0].title = "Customer data in one view"
    plan.scenes[0].caption = "See why unified context changes the outcome."
    for item in plan.scenes[1:]:
        item.visual_type = "text_card"
        item.image_index = None

    with pytest.raises(ValueError, match="assign every supplied image exactly once"):
        task.validate(plan)


def test_visual_plan_repairs_all_text_cards_from_narration_bindings(request_factory):
    table = responses()
    bad = table[VisualPlan].model_copy(deep=True)
    bad.scenes[0].title = "Customer data in one view"
    bad.scenes[0].caption = "See why unified context changes the outcome."
    for item in bad.scenes[1:]:
        item.visual_type = "text_card"
        item.image_index = None
    table[VisualPlan] = [bad, bad.model_copy(deep=True)]
    llm, usage = FakeLLM(table), []
    task = VisualPlanPrompt(
        request_factory(),
        Settings(),
        table[NarrationPlan],
        table[VisionResult],
        [_Asset(), _Asset()],
    )

    result = PromptRunner(llm, usage).run(task)

    assert [scene.visual_type for scene in result.scenes] == [
        "text_card",
        "image",
        "image",
    ]
    assert [scene.image_index for scene in result.scenes[1:]] == [0, 1]
    assert len(usage) == 2


def test_visual_plan_accepts_relevant_source_image_after_opening(request_factory):
    table = responses()
    task = VisualPlanPrompt(
        request_factory(),
        Settings(),
        table[NarrationPlan],
        table[VisionResult],
        [_Asset(), _Asset()],
    )
    plan = table[VisualPlan].model_copy(deep=True)
    plan.scenes[0].title = "Customer data in one view"
    plan.scenes[0].caption = "See why unified context changes the outcome."
    for item in plan.scenes[1:]:
        item.visual_type = "image"
    plan.scenes[1].image_index = 0
    plan.scenes[2].image_index = 1

    assert task.validate(plan) is None


def test_visual_plan_accepts_text_card_explanations_without_source_images(request_factory):
    table = responses()
    narration = table[NarrationPlan].model_copy(deep=True)
    narration.segments.append(narration.segments[-1].model_copy(update={"segment_id": 4, "source_image_index": None}))
    plan = table[VisualPlan].model_copy(deep=True)
    plan.scenes[0].title = "Customer data in one view"
    plan.scenes[0].caption = "See why unified context changes the outcome."
    plan.scenes.append(
        scene(
            4,
            "text_card",
            None,
        )
    )
    task = VisualPlanPrompt(
        request_factory(),
        Settings(),
        narration,
        table[VisionResult],
        [_Asset(), _Asset()],
    )

    assert task.validate(plan) is None


def test_visual_plan_rejects_reused_input_image(request_factory):
    table = responses()
    task = VisualPlanPrompt(
        request_factory(),
        Settings(),
        table[NarrationPlan],
        table[VisionResult],
        [_Asset(), _Asset()],
    )
    plan = table[VisualPlan].model_copy(deep=True)
    plan.scenes[0].title = "Customer data in one view"
    plan.scenes[0].caption = "See why unified context changes the outcome."
    for item in plan.scenes[1:]:
        item.visual_type = "image"
        item.image_index = 0

    with pytest.raises(ValueError, match="expected \\[0, 1\\], got \\[0, 0\\]"):
        task.validate(plan)


def test_visual_plan_rejects_wrong_image_for_numeric_evidence(request_factory):
    table = responses()
    vision = table[VisionResult].model_copy(deep=True)
    vision.image_facts = [
        vision.image_facts[0].model_copy(update={"i": 0, "readable_text": ["2030 jobs chart"]}),
        vision.image_facts[0].model_copy(update={"i": 1, "readable_text": ["skills matrix"]}),
        vision.image_facts[0].model_copy(
            update={"i": 2, "readable_text": ["82% employers", "77 net percentage points"]}
        ),
    ]
    task = VisualPlanPrompt(
        request_factory(),
        Settings(),
        table[NarrationPlan],
        vision,
        [_Asset(), _Asset(), _Asset()],
    )
    plan = table[VisualPlan].model_copy(deep=True)
    plan.scenes[0].title = "Customer data in one view"
    plan.scenes[0].caption = "See why unified context changes the outcome."
    plan.scenes[1].title = "82% and 77 points"
    plan.scenes[1].caption = "AI literacy demand."
    plan.scenes[1].visual_type = "image"
    plan.scenes[1].image_index = 0
    plan.scenes[2].visual_type = "image"
    plan.scenes[2].image_index = 1
    plan.scenes.append(
        plan.scenes[2].model_copy(
            update={
                "segment_id": 4,
                "image_index": 2,
            }
        )
    )

    narration = table[NarrationPlan].model_copy(deep=True)
    narration.segments.append(narration.segments[-1].model_copy(update={"segment_id": 4}))
    narration.segments[1].source_image_index = 0
    narration.segments[2].source_image_index = 1
    narration.segments[3].source_image_index = 2
    task.narration = narration

    with pytest.raises(ValueError, match="matching image\\(s\\): \\[2\\]"):
        task.validate(plan)


def test_visual_plan_accepts_semantically_matched_numeric_evidence(request_factory):
    table = responses()
    vision = table[VisionResult].model_copy(deep=True)
    vision.image_facts = [
        vision.image_facts[0].model_copy(update={"i": 0, "readable_text": ["2030 jobs chart"]}),
        vision.image_facts[0].model_copy(update={"i": 1, "readable_text": ["skills matrix"]}),
        vision.image_facts[0].model_copy(
            update={"i": 2, "readable_text": ["82% employers", "77 net percentage points"]}
        ),
    ]
    task = VisualPlanPrompt(
        request_factory(),
        Settings(),
        table[NarrationPlan],
        vision,
        [_Asset(), _Asset(), _Asset()],
    )
    plan = table[VisualPlan].model_copy(deep=True)
    plan.scenes[0].title = "Customer data in one view"
    plan.scenes[0].caption = "See why unified context changes the outcome."
    plan.scenes[1].title = "82% and 77 points"
    plan.scenes[1].caption = "AI literacy demand."
    plan.scenes[1].visual_type = "image"
    plan.scenes[1].image_index = 2
    plan.scenes[2].visual_type = "image"
    plan.scenes[2].image_index = 1
    plan.scenes.append(
        plan.scenes[2].model_copy(
            update={
                "segment_id": 4,
                "image_index": 0,
            }
        )
    )

    narration = table[NarrationPlan].model_copy(deep=True)
    narration.segments.append(narration.segments[-1].model_copy(update={"segment_id": 4}))
    narration.segments[1].source_image_index = 2
    narration.segments[2].source_image_index = 1
    narration.segments[3].source_image_index = 0
    task.narration = narration

    assert task.validate(plan) is None


def test_visual_plan_rejects_image_assignment_different_from_narration(request_factory):
    table = responses()
    task = VisualPlanPrompt(
        request_factory(),
        Settings(),
        table[NarrationPlan],
        table[VisionResult],
        [_Asset(), _Asset()],
    )
    plan = table[VisualPlan].model_copy(deep=True)
    plan.scenes[0].title = "Customer data in one view"
    plan.scenes[0].caption = "See why unified context changes the outcome."
    plan.scenes[1].image_index = 1
    plan.scenes[2].image_index = 0

    with pytest.raises(ValueError, match="must match narration source_image_index"):
        task.validate(plan)


def test_visual_plan_rejects_generic_opening_hook(request_factory):
    table = responses()
    task = VisualPlanPrompt(request_factory(), Settings(), table[NarrationPlan], table[VisionResult], [])
    plan = table[VisualPlan].model_copy(deep=True)
    plan.scenes[0].title = "Introduction"
    plan.scenes[0].caption = "This is the introduction."

    with pytest.raises(ValueError, match="generic"):
        task.validate(plan)


def test_narration_rejects_non_hook_opening(request_factory):
    request = request_factory(content_type="business_report")
    plan = responses()[NarrationPlan].model_copy(deep=True)
    plan.segments[0].purpose = "explain"

    with pytest.raises(ValueError, match="purpose=hook"):
        NarrationPrompt(request, Settings(), responses()[ContentResult]).validate(plan)


def test_narration_rejects_mismatched_language(request_factory):
    request = request_factory(content_type="learning", language="vi")
    plan = responses()[NarrationPlan].model_copy(deep=True)
    plan.language = "English"

    with pytest.raises(ValueError, match="Narration language must be Vietnamese"):
        NarrationPrompt(request, Settings(), responses()[ContentResult]).validate(plan)


@pytest.mark.parametrize("language", ["vi", "vi-VN", "Vietnamese", "vi/vi-VN", "Vietnamese (vi/vi-VN)"])
def test_narration_normalizes_equivalent_language_identifiers(
    request_factory,
    language,
):
    request = request_factory(content_type="learning", language="vi")
    plan = responses()[NarrationPlan].model_copy(deep=True, update={"language": language})
    plan.closing_title = "LEO Video Creator dành cho thành phố"
    plan.closing_call_to_action = "Tìm hiểu thêm về chủ đề này."
    for segment in plan.segments:
        segment.narration = "Nội dung được viết hoàn toàn bằng tiếng Việt."

    NarrationPrompt(request, Settings(), responses()[ContentResult]).validate(plan)

    assert plan.language == "vi"


def test_narration_normalizes_digits_for_language_safe_speech(request_factory):
    request = request_factory(language="vi")
    plan = responses()[NarrationPlan].model_copy(deep=True)
    plan.language = "vi"
    plan.closing_title = "LEO Video Creator dành cho thành phố"
    plan.closing_call_to_action = "Tìm hiểu thêm về chủ đề này."
    for segment in plan.segments:
        segment.narration = "Nội dung được viết hoàn toàn bằng tiếng Việt."
    plan.segments[0].narration = "Số lượng tăng 100 phần trăm."

    NarrationPrompt(request, Settings(), responses()[ContentResult]).validate(plan)

    assert plan.segments[0].narration == "Số lượng tăng một trăm phần trăm."


def test_narration_rejects_untranslated_english_for_vietnamese(request_factory):
    request = request_factory(language="vi")
    plan = responses()[NarrationPlan].model_copy(deep=True, update={"language": "vi"})
    for segment in plan.segments:
        segment.narration = "Nội dung này được viết bằng tiếng Việt."
    plan.segments[1].narration = "The source image shows strong customer growth."

    with pytest.raises(ValueError, match="source-language sentence"):
        NarrationPrompt(request, Settings(), responses()[ContentResult]).validate(plan)


def test_narration_prompt_treats_english_ocr_as_evidence_only(request_factory):
    request = request_factory(language="vi")
    prompt = " ".join(NarrationPrompt(request, Settings(), responses()[ContentResult]).render().split())

    assert "English or other source-language text in images, OCR" in prompt
    assert "never copy a full source-language sentence into speech" in prompt
    assert '"một trăm", never "100", "one hundred"' in prompt


def test_narration_accepts_digit_based_output_after_normalization(request_factory):
    request = request_factory(language="vi")
    plan = responses()[NarrationPlan].model_copy(deep=True, update={"language": "vi"})
    plan.closing_title = "LEO Video Creator dành cho thành phố"
    plan.closing_call_to_action = "Tìm hiểu thêm về chủ đề này."
    for segment in plan.segments:
        segment.narration = "Nội dung được viết hoàn toàn bằng tiếng Việt."
    plan.segments[0].narration = "Mức tăng là 100 phần trăm."
    llm, usage = FakeLLM({NarrationPlan: plan}), []
    task = NarrationPrompt(request, Settings(), responses()[ContentResult])

    result = PromptRunner(llm, usage).run(task)

    assert result.segments[0].narration == "Mức tăng là một trăm phần trăm."
    assert len(llm.prompts) == 1
    assert len(usage) == 1


def test_narration_normalizes_english_technical_digits(request_factory):
    request = request_factory(language="en")
    plan = responses()[NarrationPlan].model_copy(deep=True, update={"language": "en"})
    for segment in plan.segments:
        segment.narration = "The pipeline stores verified artifacts."
    plan.segments[1].narration = (
        "The 10-stage workflow checks SHA-256 receipts and produces MP3 narration."
    )
    llm, usage = FakeLLM({NarrationPlan: plan}), []
    task = NarrationPrompt(request, Settings(), responses()[ContentResult])

    result = PromptRunner(llm, usage).run(task)

    assert result.segments[1].narration == (
        "The ten-stage workflow checks SHA-two hundred fifty-six receipts and produces MP three narration."
    )
    assert len(llm.prompts) == 1
    assert len(usage) == 1


def test_content_prompt_localizes_ocr_evidence_for_target_language(request_factory):
    prompt = ContentPrompt(
        request_factory(language="vi"),
        Settings(),
        responses()[VisionResult],
    ).render()

    assert "output brief must be written in Vietnamese" in prompt
    assert "Image OCR may preserve its exact source language as evidence" in prompt


def test_content_verification_reconciles_all_supplied_evidence(request_factory):
    request = request_factory(
        topic="Verified customer profile",
        source_notes="The supplied report identifies a 2025 launch.",
    )
    content = responses()[ContentResult]
    vision = responses()[VisionResult]

    prompt = " ".join(ContentVerificationPrompt(request, Settings(), content, vision).render().split())

    assert "topic and source notes below as authoritative supplied facts" in prompt
    assert request.topic in prompt
    assert request.source_notes in prompt
    assert content.central_topic in prompt
    assert vision.overall_visual_context in prompt
    assert "sole content brief" in prompt


def test_source_claims_keep_attribution_through_narration(request_factory):
    request = request_factory(
        content_type="news_analysis",
        source_notes="Example Institute reports 77 points: https://example.com/report",
    )
    brief = ContentPrompt(request, Settings(), responses()[VisionResult]).render()
    narration = NarrationPrompt(request, Settings(), responses()[ContentResult]).render()

    assert "not independent verification" in brief
    assert "checked a URL or consulted a source" in brief
    assert "qualify attributed claims in key_messages" in brief
    assert "retain attribution and uncertainty for source claims" in narration
    assert "https://example.com/report" in brief


def test_content_and_narration_prompts_share_closing_metadata_as_presentation_context(request_factory):
    request = request_factory()
    table = responses()
    prompts = [
        ContentPrompt(request, Settings(), table[VisionResult]).render(),
        ContentVerificationPrompt(
            request,
            Settings(),
            table[ContentResult],
            table[VisionResult],
        ).render(),
        NarrationPrompt(request, Settings(), table[ContentResult]).render(),
    ]

    for prompt in prompts:
        assert request.source_metadata.final_title in prompt
        assert request.source_metadata.call_to_action in prompt
        assert "context only, not source evidence" in prompt
        assert "closing" in prompt.casefold()

    visual = VisualPlanPrompt(
        request,
        Settings(),
        table[NarrationPlan],
        table[VisionResult],
        [_Asset()],
    ).render()
    assert request.source_metadata.final_title not in visual
    assert request.source_metadata.call_to_action not in visual
    assert "exactly equal `narration.title`" in visual
    assert table[NarrationPlan].closing_title not in visual
    assert table[NarrationPlan].closing_call_to_action not in visual


@pytest.mark.parametrize("content_type", ["creative_ad", "promotional", "news_analysis"])
def test_content_strategy_visual_guidance_respects_renderer_credits(request_factory, content_type):
    request = request_factory(content_type=content_type, distribution_type="short_form")
    table = responses()
    prompt = VisualPlanPrompt(request, Settings(), table[NarrationPlan], table[VisionResult], [_Asset()]).render()

    assert "Never include author attribution, email, website, or credit labels" in prompt
    assert "closing call to action is also rendered separately" in prompt
    assert "Make the CTA explicit" not in prompt
    assert "source labels" not in prompt


def test_short_form_prioritizes_supported_points(request_factory):
    request = request_factory(content_type="business_report", distribution_type="short_form")
    prompt = NarrationPrompt(request, Settings(), responses()[ContentResult]).render()
    brief = ContentPrompt(request, Settings(), responses()[VisionResult]).render()

    assert "2-6" in prompt
    assert "instead of forcing every content-strategy element" in prompt
    assert "period, units, denominator, and uncertainty" in brief


@pytest.mark.parametrize("distribution_type", ["long_form", "short_form"])
@pytest.mark.parametrize(
    "content_type",
    [
        "learning",
        "creative_ad",
        "business_report",
        "book_summary",
        "promotional",
        "documentary",
        "news_analysis",
    ],
)
def test_every_content_distribution_composition(request_factory, content_type, distribution_type):
    request = request_factory(content_type=content_type, distribution_type=distribution_type)
    strategy = PromptStrategy.for_request(request, Settings())

    assert strategy.content.name == content_type
    assert strategy.distribution.name == distribution_type
    assert strategy.content.vision
    assert strategy.content.content
    assert strategy.content.narration
    assert strategy.content.visuals
    assert strategy.content.summary


def test_content_distribution_contracts_are_consistent():
    from leo_video_pipeline.config import CONTENT_TYPES, DISTRIBUTION_TYPES
    from leo_video_pipeline.jobs import JobSpec
    from leo_video_pipeline.prompts import CONTENT_STRATEGIES, DISTRIBUTION_STRATEGIES

    assert tuple(CONTENT_STRATEGIES) == CONTENT_TYPES
    assert tuple(DISTRIBUTION_STRATEGIES) == DISTRIBUTION_TYPES
    assert all(cls.opening for cls in CONTENT_STRATEGIES.values())
    assert all(cls.summary for cls in CONTENT_STRATEGIES.values())
    assert set(JobSpec.model_fields["content_type"].annotation.__args__) == set(CONTENT_TYPES)
    assert set(JobSpec.model_fields["distribution_type"].annotation.__args__) == set(DISTRIBUTION_TYPES)


@pytest.mark.parametrize("visual_type,image_index", [("image", None), ("text_card", 0)])
def test_visual_scene_validates_image_index_contract(visual_type, image_index):
    with pytest.raises(ValueError, match="image_index"):
        scene(1, kind=visual_type, index=image_index)


def test_source_metadata_is_persisted_in_job_spec(request_factory):
    spec = request_factory()
    assert spec.source_metadata == SourceMetadata.load()
    assert spec.model_dump()["source_metadata"] == SourceMetadata.load().model_dump()
    assert spec.source_metadata.credit_lines() == (
        "Author: Trieu",
        "Email: trieu@leocdp.com",
        "Website: https://leocdp.com",
    )
    assert spec.source_metadata.background_music_path() == (
        Path(__file__).resolve().parents[1] / "sounds/bensound-sunray.mp3"
    )


@pytest.mark.parametrize("empty_value", [None, "", "   "])
def test_source_metadata_optional_contact_fields_are_omitted(empty_value):
    metadata = SourceMetadata(
        author="Trieu",
        email=empty_value,
        website=empty_value,
        source_url=empty_value,
        final_title="Title",
        call_to_action="Learn more",
    )

    assert metadata.email is None
    assert metadata.website is None
    assert metadata.source_url is None
    assert metadata.credit_lines() == ("Author: Trieu",)


def test_legacy_narration_plan_loads_without_image_binding():
    plan = responses()[NarrationPlan].model_dump(mode="json")
    for segment in plan["segments"]:
        segment.pop("source_image_index")

    loaded = NarrationPlan.model_validate(plan)

    assert all(segment.source_image_index is None for segment in loaded.segments)


def test_service_persists_default_background_music(env):
    record, _ = env.submit()
    spec = JobSpec.model_validate(record.spec)
    music = spec.source_metadata.background_music_path()

    assert music is not None and spec.music is not None
    assert spec.music.name == music.name
    assert env.store.get_bytes(f"jobs/{record.job_id}/inputs/music/{music.name}") == music.read_bytes()


def test_explicit_music_overrides_metadata_default(env):
    record, _ = env.submit(music=("custom.wav", b"custom"))
    spec = JobSpec.model_validate(record.spec)

    assert spec.music is not None and spec.music.name == "custom.wav"
    assert env.store.get_bytes(f"jobs/{record.job_id}/inputs/music/custom.wav") == b"custom"


def test_job_spec_normalizes_vn_language_alias(request_factory):
    spec = request_factory(language="VN")
    assert spec.language == "vi"
    assert spec.language_name == "Vietnamese"
    assert spec.locale == "vi-VN"


def test_pipeline_node_logs_status(env, caplog):
    record, _ = env.submit()
    pipeline = env.service().pipeline(JobSpec.model_validate(record.spec))
    caplog.set_level(logging.INFO)

    pipeline._node("analyze_images")({"job_id": record.job_id})

    assert "[1/10] Analyze source images started" in caplog.text
    assert "[1/10] Analyze source images completed" in caplog.text


def test_verify_content_persists_corrected_brief_for_narration(env):
    record, _ = env.submit(
        topic="Verified topic",
        source_notes="The supplied source confirms the verified topic.",
        music=("music.wav", b"music"),
    )
    pipeline = env.service().pipeline(JobSpec.model_validate(record.spec))
    pipeline.analyze_images()
    pipeline.enrich_content()

    pipeline.verify_content()

    verified = ContentResult.model_validate(env.store.get_json(f"jobs/{record.job_id}/verified_content.json"))
    env.store.put_json(
        f"jobs/{record.job_id}/verified_content.json",
        verified.model_copy(update={"central_topic": "Corrected verified topic"}).model_dump(mode="json"),
    )
    pipeline.write_narration()
    narration_request = next(request for request in reversed(env.llm.requests) if request.schema is NarrationPlan)
    assert "Corrected verified topic" in narration_request.prompt
    assert list(pipeline.ARTIFACTS).index("verify_content") + 1 == list(pipeline.ARTIFACTS).index("write_narration")


def test_checkpoint_before_new_verify_stage_is_not_resumable(env, monkeypatch):
    record, _ = env.submit(music=("music.wav", b"music"))
    pipeline = env.service().pipeline(JobSpec.model_validate(record.spec))
    monkeypatch.setattr(pipeline, "done", lambda node: True)

    finished = ["analyze_images", "enrich_content"]

    assert not pipeline._can_resume(("write_narration",), finished)
    assert pipeline._can_resume(
        ("write_narration",),
        [*finished, "verify_content"],
    )


def test_vision_analyzes_each_source_image_in_its_own_request(env):
    record, _ = env.submit()
    pipeline = env.service().pipeline(JobSpec.model_validate(record.spec))

    pipeline.analyze_images()

    vision_requests = [request for request in env.llm.requests if request.schema is VisionResult]
    result = VisionResult.model_validate(env.store.get_json(f"jobs/{record.job_id}/vision.json"))
    assert len(vision_requests) == 2
    assert all(len(request.images) == 1 for request in vision_requests)
    assert [fact.i for fact in result.image_facts] == [0, 1]


def test_single_image_vision_normalizes_provider_local_index(request_factory):
    asset = type(
        "_VisionAsset",
        (),
        {
            "index": 2,
            "manifest": lambda self: {"i": 2, "name": "source.png"},
        },
    )()
    task = VisionPrompt(request_factory(), Settings(), [asset])
    result = responses()[VisionResult].model_copy(deep=True)
    result.image_facts = [result.image_facts[0].model_copy(update={"i": 0})]

    task.validate(result)

    assert result.image_facts[0].i == 2


def test_malformed_json_is_retried_and_still_counted(request_factory):
    table = responses()
    table[VisualPlan] = ["not json", "```json\n" + table[VisualPlan].model_dump_json() + "\n```"]
    llm, usage = FakeLLM(table), []
    task = VisualPlanPrompt(
        request_factory(),
        Settings(),
        table[NarrationPlan],
        table[VisionResult],
        [_Asset(), _Asset()],
    )
    assert len(PromptRunner(llm, usage).run(task).scenes) == 3
    assert len(usage) == 2


def test_prompt_base_class_is_abstract(request_factory):
    with pytest.raises(TypeError):
        PromptTask(request_factory(), Settings())


class _Asset:
    """Minimal prompt-test image asset."""

    def manifest(self):
        return {"i": 0}


def test_settings_from_env():
    s = Settings.from_env(
        {
            "VIDEO_WIDTH": "720",
            "GOOGLE_CLOUD_PROJECT": "p",
            "GEMINI_API_KEY": "gemini-key",
            "GEMINI_TEXT_MODEL_ID": "gemini-3.5-flash-lite",
            "SCENE_TAIL_SECONDS": "0.5",
            "SCENE_TRANSITION_SECONDS": "0.6",
            "GEMINI_THINKING_LEVEL": "high",
            "TTS_CONCURRENCY": "1",
        }
    )
    assert (
        s.width,
        s.project_id,
        s.gemini_api_key,
        s.gemini_text_model_id,
        s.scene_tail,
        s.scene_transition_seconds,
        s.gemini_thinking_level,
        s.tts_concurrency,
    ) == (720, "p", "gemini-key", "gemini-3.5-flash-lite", 0.5, 0.6, "HIGH", 1)


def test_card_font_affects_generation_identity():
    settings = Settings(card_font_path="/fonts/custom.ttf")
    assert generation_settings(settings)["card_font_path"] == "/fonts/custom.ttf"


def test_gemini_cloud_tts_default():
    s = Settings()
    assert s.tts_model == "gemini-3.1-flash-tts-preview"
    assert s.tts_concurrency == 2


@pytest.mark.parametrize(
    "env",
    [
        {"VIDEO_WIDTH": "1081"},
        {"GEMINI_THINKING_LEVEL": "MAX"},
        {"SCENE_TRANSITION_SECONDS": "nan"},
    ],
)
def test_settings_reject_bad_values(env):
    with pytest.raises(ValueError):
        Settings.from_env(env)


@pytest.mark.parametrize(
    "override",
    [
        {"language": "xx"},
        {"content_type": "xx"},
        {"distribution_type": "xx"},
        {"topic": " "},
    ],
)
def test_request_validation(request_factory, override):
    with pytest.raises(ValueError):
        request_factory(**override)
