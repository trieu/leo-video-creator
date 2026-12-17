import pytest
from conftest import FakeLLM, FakeTTS, responses

from video_pipeline.audio import NarrationBuilder
from video_pipeline.config import CONTENT_TYPES, DISTRIBUTION_TYPES, Settings
from video_pipeline.jobs import InputFile
from video_pipeline.models import (
    ContentResult,
    KeyTakeaway,
    KeyTakeawayResult,
    NarrationPlan,
    SummaryPlan,
    VisionResult,
    summary_narration_plan,
)
from video_pipeline.prompts import (
    KeyTakeawayExtractor,
    PromptRunner,
    SummaryRuntimeRepair,
    SummarySceneGenerator,
)


def summary_for(distribution_type):
    plan = responses()[SummaryPlan].model_copy(deep=True)
    if distribution_type == "short_form":
        for scene in plan.scenes:
            scene.duration = 3.0
    return plan


def test_summary_model_rejects_non_positive_duration():
    scene = responses()[SummaryPlan].scenes[0].model_dump()
    scene["duration"] = 0

    with pytest.raises(ValueError, match="greater than zero"):
        type(responses()[SummaryPlan].scenes[0]).model_validate(scene)


@pytest.mark.parametrize("content_type", CONTENT_TYPES)
@pytest.mark.parametrize("distribution_type", DISTRIBUTION_TYPES)
def test_summary_prompts_are_content_and_distribution_aware(
    request_factory,
    content_type,
    distribution_type,
):
    request = request_factory(
        content_type=content_type,
        distribution_type=distribution_type,
        summary_enabled=True,
    )
    table = responses()
    extractor = KeyTakeawayExtractor(
        request,
        Settings(),
        table[ContentResult],
        table[VisionResult],
        table[NarrationPlan],
    )
    result = table[KeyTakeawayResult]
    generator = SummarySceneGenerator(
        request,
        Settings(),
        result,
        table[ContentResult],
        table[NarrationPlan],
    )

    strategy_guidance = extractor.strategy.content.summary
    assert strategy_guidance
    assert strategy_guidance in extractor.render()
    assert "COMPLETE supplied source evidence" in extractor.render()
    assert "9:16" in generator.render()
    assert strategy_guidance in generator.render()
    assert request.distribution_type in generator.render()


@pytest.mark.parametrize("distribution_type", DISTRIBUTION_TYPES)
def test_summary_generator_accepts_exactly_four_scenes_with_limits(
    request_factory,
    distribution_type,
):
    request = request_factory(distribution_type=distribution_type)
    table = responses()
    task = SummarySceneGenerator(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(summary_for(distribution_type))


def test_summary_runtime_repair_only_changes_affected_narration(request_factory):
    request = request_factory(distribution_type="short_form")
    table = responses()
    original = summary_for("short_form")
    repaired = original.model_copy(deep=True)
    repaired.scenes[2].narration = "Tình yêu tạo niềm tin và mở ra hợp tác bền vững."
    task = SummaryRuntimeRepair(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
        original,
        [(3, 9.7, 8.0)],
    )

    task.validate(repaired)

    repaired.scenes[1].title = "Changed metadata"
    with pytest.raises(ValueError, match="unaffected summary scene 2"):
        task.validate(repaired)


@pytest.mark.parametrize("field,words", [("title", 5), ("caption", 10)])
def test_short_form_summary_rejects_verbose_copy(request_factory, field, words):
    request = request_factory(distribution_type="short_form")
    table = responses()
    plan = summary_for("short_form")
    setattr(plan.scenes[1], field, " ".join(f"word{index}" for index in range(words)))
    task = SummarySceneGenerator(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match=f"{field} exceeds"):
        task.validate(plan)


def test_short_form_summary_repairs_verbose_copy_after_retry(request_factory):
    request = request_factory(distribution_type="short_form")
    table = responses()
    plan = summary_for("short_form")
    plan.scenes[1].title = "A title that is still too long"
    plan.scenes[1].caption = "A caption that contains far more than nine concise words"
    table[SummaryPlan] = [plan.model_copy(deep=True), plan.model_copy(deep=True)]
    llm, usage = FakeLLM(table), []
    task = SummarySceneGenerator(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    result = PromptRunner(llm, usage).run(task)

    assert result.scenes[1].title == "A title that is"
    assert result.scenes[1].caption == "A caption that contains far more than nine concise"
    assert len(llm.prompts) == 2
    assert len(usage) == 2


def test_summary_records_evidence_gap_instead_of_fabricating_third_idea(request_factory):
    request = request_factory()
    table = responses()
    takeaways = KeyTakeawayResult(
        ideas=list(table[KeyTakeawayResult].ideas[:2]),
        evidence_gaps=["No distinct third lesson is supported."],
    )
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[3].title = "Evidence remains limited"
    plan.scenes[3].caption = "No distinct third lesson is supported."
    plan.scenes[3].highlight = "Evidence limit"
    plan.scenes[3].narration = "The supplied evidence does not support another distinct lesson."
    plan.scenes[3].evidence_gap = True
    task = SummarySceneGenerator(
        request,
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(plan)
    assert plan.scenes[3].evidence_gap


def test_summary_normalizes_gap_flag_from_supported_rank(request_factory):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[3].evidence_gap = True
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(plan)

    assert plan.scenes[3].evidence_gap is False


def test_summary_normalizes_internal_fields_from_scene_position(request_factory):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].takeaway_rank = 3
    plan.scenes[0].evidence_gap = True
    plan.scenes[2].takeaway_rank = 3
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(plan)

    assert plan.scenes[0].takeaway_rank is None
    assert plan.scenes[0].evidence_gap is False
    assert plan.scenes[2].takeaway_rank == 2


def test_summary_normalizes_false_gap_flag_for_missing_rank(request_factory):
    table = responses()
    takeaways = KeyTakeawayResult(
        ideas=list(table[KeyTakeawayResult].ideas[:2]),
        evidence_gaps=["No distinct third lesson is supported."],
    )
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[3].evidence_gap = False
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(plan)

    assert plan.scenes[3].evidence_gap is True


def test_summary_extractor_rejects_duplicate_key_ideas(request_factory):
    table = responses()
    takeaways = table[KeyTakeawayResult].model_copy(deep=True)
    payload = takeaways.ideas[0].model_dump()
    payload["rank"] = 2
    takeaways.ideas[1] = KeyTakeaway(**payload)
    task = KeyTakeawayExtractor(
        request_factory(),
        Settings(),
        table[ContentResult],
        table[VisionResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match="distinct"):
        task.validate(takeaways)


def test_summary_rejects_attribution_and_closing_cta_copy(request_factory):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].caption = "Email: trieu@leocdp.com"
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match="duplicates attribution"):
        task.validate(plan)


def test_summary_is_merged_immediately_before_closing():
    table = responses()
    editorial = table[NarrationPlan]
    combined, summary_segments, summary_visuals = summary_narration_plan(
        editorial,
        table[SummaryPlan],
    )

    assert [item.segment_id for item in combined.segments] == list(range(1, 8))
    assert [item.section for item in combined.segments[-4:]] == [
        "summary_1",
        "summary_2",
        "summary_3",
        "summary_4",
    ]
    assert all(item.source_image_index is None for item in summary_segments)
    assert all(item.visual_type == "text_card" for item in summary_visuals)


def test_summary_disabled_uses_empty_shortcuts(request_factory):
    request = request_factory(summary_enabled=False)
    table = responses()
    extractor = KeyTakeawayExtractor(
        request,
        Settings(),
        table[ContentResult],
        table[VisionResult],
        table[NarrationPlan],
    )
    generator = SummarySceneGenerator(
        request,
        Settings(),
        extractor.shortcut(),
        table[ContentResult],
        table[NarrationPlan],
    )

    assert extractor.shortcut().ideas == []
    assert generator.shortcut() == SummaryPlan(enabled=False, language="en", scenes=[])


def test_summary_requested_duration_sets_audio_scene_floor(request_factory, tmp_path):
    table = responses()
    combined, _, _ = summary_narration_plan(table[NarrationPlan], table[SummaryPlan])
    narration = NarrationBuilder(FakeTTS(0.05), Settings(fps=15)).build(
        combined,
        request_factory(),
        tmp_path,
    )

    assert all(segment.duration >= 8.0 for segment in narration.segments[-4:])


@pytest.mark.parametrize("distribution_type,maximum", [("long_form", 16), ("short_form", 6)])
def test_editorial_image_segment_limits_are_audited(
    request_factory,
    distribution_type,
    maximum,
):
    from video_pipeline.prompts import NarrationPrompt

    images = tuple(
        InputFile(name=f"{index}.png", sha256=str(index))
        for index in range(maximum)
    )
    request = request_factory(images=images, distribution_type=distribution_type)
    plan = responses()[NarrationPlan].model_copy(deep=True)
    base = plan.segments[-1]
    while len(plan.segments) < maximum + 1:
        index = len(plan.segments)
        plan.segments.append(base.model_copy(update={"segment_id": index + 1, "source_image_index": index - 1}))

    expected_range = f"These 3-{maximum}"
    content = responses()[ContentResult]
    assert expected_range in NarrationPrompt(
        request,
        Settings(),
        content,
    ).render()
    with pytest.raises(ValueError, match="outside"):
        NarrationPrompt(request, Settings(), content).validate(plan)
