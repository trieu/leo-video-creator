import pytest
from conftest import FakeLLM, FakeTTS, responses

from leo_video_pipeline.audio import NarrationBuilder
from leo_video_pipeline.config import CONTENT_TYPES, DISTRIBUTION_TYPES, Settings
from leo_video_pipeline.jobs import InputFile
from leo_video_pipeline.models import (
    ContentResult,
    KeyTakeaway,
    KeyTakeawayResult,
    NarrationPlan,
    SummaryPlan,
    VisionResult,
    summary_narration_plan,
)
from leo_video_pipeline.prompts import (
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


def test_summary_model_requires_exactly_two_scenes():
    plan = responses()[SummaryPlan].model_dump(mode="json")
    plan["scenes"].append(plan["scenes"][-1].copy() | {"scene_number": 3})

    with pytest.raises(ValueError):
        SummaryPlan.model_validate(plan)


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
def test_summary_generator_accepts_exactly_two_scenes_with_limits(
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


def test_summary_normalizes_equivalent_language_identifier(request_factory):
    plan = responses()[SummaryPlan].model_copy(deep=True, update={"language": "English/en-US"})
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        responses()[KeyTakeawayResult],
        responses()[ContentResult],
        responses()[NarrationPlan],
    )

    task.validate(plan)

    assert plan.language == "en"


def test_summary_overview_requires_three_ordered_bullets(request_factory):
    request = request_factory()
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    task = SummarySceneGenerator(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(plan)
    assert plan.scenes[0].title == "Key Takeaways"
    assert plan.scenes[0].caption.splitlines() == [
        "• Unified customer context improves decisions",
        "• Shared context supports consistent customer decisions",
        "• A trusted profile provides a practical starting point",
    ]
    assert plan.scenes[1].title == "One-line recap"
    assert plan.scenes[1].highlight == "Unified customer context improves decisions"

    plan.scenes[1].highlight = "Wrong idea"
    task.validate(plan)
    assert plan.scenes[1].highlight == "Unified customer context improves decisions"


def test_summary_recap_rejects_multiple_sentences(request_factory):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[1].caption += " Another independent claim follows."
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match="exactly one"):
        task.validate(plan)


def test_vietnamese_summary_normalizes_localized_header_and_complete_bullets(
    request_factory,
):
    table = responses()
    takeaways = table[KeyTakeawayResult].model_copy(deep=True)
    takeaways.ideas[0].highlight = "Hiểu biết về AI giúp sử dụng công nghệ hiệu quả"
    takeaways.ideas[0].title = "Hiểu biết về AI"
    takeaways.ideas[0].explanation = "Hiểu biết về AI giúp sử dụng công nghệ đúng mục tiêu."
    takeaways.ideas[1].highlight = "Kỹ năng con người vẫn giữ vai trò trung tâm"
    takeaways.ideas[1].title = "Giá trị của kỹ năng con người"
    takeaways.ideas[1].explanation = "Kỹ năng con người vẫn đóng vai trò trung tâm trong công việc."
    takeaways.ideas[2].highlight = "Tư duy phản biện giúp phối hợp công nghệ tốt hơn"
    takeaways.ideas[2].title = "Tư duy phản biện"
    takeaways.ideas[2].explanation = "Tư duy phản biện giúp phối hợp công nghệ theo cách hiệu quả."
    plan = table[SummaryPlan].model_copy(deep=True, update={"language": "vi"})
    plan.scenes[0].title = "Key Takeaways"
    plan.scenes[0].caption = "\n".join(
        f"• {idea.highlight}" for idea in takeaways.ideas
    )
    for scene in plan.scenes:
        scene.narration = "Nội dung này được trình bày hoàn toàn bằng tiếng Việt."
        scene.visual_prompt = "Bố cục điện thoại rõ ràng với khoảng trắng hợp lý."
    plan.scenes[0].narration = " ".join(idea.highlight for idea in takeaways.ideas)
    plan.scenes[1].title = "Tóm tắt một câu"
    plan.scenes[1].caption = takeaways.ideas[0].highlight
    plan.scenes[1].highlight = takeaways.ideas[0].highlight
    plan.scenes[1].narration = takeaways.ideas[0].explanation
    task = SummarySceneGenerator(
        request_factory(language="vi"),
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(plan)

    assert plan.scenes[0].title == "Điểm chính"
    assert plan.scenes[0].caption.splitlines() == [f"• {takeaways.ideas[index].highlight}" for index in range(3)]
    assert plan.scenes[1].title == "Tóm tắt một câu"
    assert plan.scenes[1].highlight == takeaways.ideas[0].highlight


def test_vietnamese_takeaways_reject_untranslated_english_labels(
    request_factory,
):
    table = responses()
    takeaways = table[KeyTakeawayResult].model_copy(deep=True)
    for rank, idea in enumerate(takeaways.ideas, 1):
        idea.title = f"Ý chính thứ {rank} có ý nghĩa"
        idea.explanation = "Nội dung giải thích bằng tiếng Việt rõ ràng và đầy đủ."
        idea.highlight = "Điểm chính được diễn đạt trọn vẹn bằng tiếng Việt."
    takeaways.ideas[0].highlight = "AI literacy standing"
    task = KeyTakeawayExtractor(
        request_factory(language="vi"),
        Settings(),
        table[ContentResult],
        table[VisionResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match="written in Vietnamese"):
        task.validate(takeaways)


def test_vietnamese_takeaways_allow_english_terms_in_localized_sentences(
    request_factory,
):
    table = responses()
    invalid = table[KeyTakeawayResult].model_copy(deep=True)
    content = table[ContentResult].model_copy(deep=True)
    content.verified_facts = ["Dữ liệu khách hàng được kết nối trong một hồ sơ chung."]
    narration = table[NarrationPlan].model_copy(deep=True, update={"language": "vi"})
    for segment in narration.segments:
        segment.key_idea = "Dữ liệu khách hàng được kết nối trong một hồ sơ chung."
        segment.narration = "Dữ liệu khách hàng được kết nối trong một hồ sơ chung."
    for rank, idea in enumerate(invalid.ideas, 1):
        idea.title = f"Ý chính thứ {rank} có ý nghĩa"
        idea.explanation = "Nội dung giải thích bằng tiếng Việt rõ ràng và đầy đủ."
        idea.highlight = "Điểm chính được diễn đạt trọn vẹn bằng tiếng Việt."
        idea.evidence = list(content.verified_facts)
    invalid.ideas[0].explanation = "AI literacy giúp sử dụng dữ liệu khách hàng trong một hồ sơ chung."
    invalid.ideas[0].title = "AI literacy giúp kết nối dữ liệu khách hàng"
    invalid.ideas[0].highlight = "AI literacy giúp khách hàng được hiểu trong một hồ sơ chung"
    task = KeyTakeawayExtractor(
        request_factory(language="vi"),
        Settings(),
        content,
        table[VisionResult],
        narration,
    )

    task.validate(invalid)

    assert invalid.ideas[0].title == "AI literacy giúp kết nối dữ liệu khách hàng"
    assert invalid.ideas[0].highlight == "AI literacy giúp khách hàng được hiểu trong một hồ sơ chung"


def test_prompt_runner_preserves_english_terms_inside_vietnamese_takeaways(
    request_factory,
):
    table = responses()
    content = table[ContentResult].model_copy(deep=True)
    content.verified_facts = ["Năng lực trí tuệ nhân tạo giúp người lao động đưa ra quyết định tốt hơn."]
    content.key_messages = list(content.verified_facts)
    content.interpretations = []
    content.narrative_arc = list(content.verified_facts)
    content.closing_takeaway = content.verified_facts[0]
    narration = table[NarrationPlan].model_copy(deep=True, update={"language": "vi"})
    narration.thesis = content.verified_facts[0]
    narration.final_recap = content.verified_facts[0]
    for segment in narration.segments:
        segment.key_idea = "Năng lực trí tuệ nhân tạo giúp quyết định tốt hơn."
        segment.narration = "Năng lực trí tuệ nhân tạo giúp người lao động đưa ra quyết định tốt hơn."
    takeaways = table[KeyTakeawayResult].model_copy(deep=True)
    for rank, idea in enumerate(takeaways.ideas, 1):
        idea.title = f"Ý chính thứ {rank} về năng lực trí tuệ nhân tạo"
        idea.highlight = "Năng lực trí tuệ nhân tạo giúp quyết định tốt hơn"
        idea.explanation = "Năng lực trí tuệ nhân tạo hỗ trợ người lao động đưa ra quyết định."
        idea.evidence = list(content.verified_facts)
    takeaways.ideas[0].title = "AI literacy giúp người lao động quyết định tốt hơn"
    takeaways.ideas[0].highlight = "AI literacy hỗ trợ quyết định hiệu quả"
    table[KeyTakeawayResult] = [takeaways.model_copy(deep=True), takeaways.model_copy(deep=True)]
    llm, usage = FakeLLM(table), []
    task = KeyTakeawayExtractor(
        request_factory(language="vi"),
        Settings(),
        content,
        table[VisionResult],
        narration,
    )

    result = PromptRunner(llm, usage).run(task)

    assert len(llm.prompts) == 1
    assert "AI literacy" in result.ideas[0].title
    assert "AI literacy" in result.ideas[0].highlight
    task.validate(result)


@pytest.mark.parametrize("term", ["unknown source phrase", "Future of Jobs Report"])
def test_takeaway_repair_does_not_rewrite_unrelated_english(
    request_factory,
    term,
):
    table = responses()
    takeaways = table[KeyTakeawayResult].model_copy(deep=True)
    takeaways.ideas[0].title = term
    task = KeyTakeawayExtractor(
        request_factory(language="vi"),
        Settings(),
        table[ContentResult],
        table[VisionResult],
        table[NarrationPlan],
    )

    assert task.repair(takeaways, ValueError("language mismatch")) is None


def test_summary_repair_aligns_two_scene_headers_and_recap_highlight(
    request_factory,
):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].title = "Three key ideas"
    plan.scenes[0].caption = "• One trusted view\n• Better customer decisions\n• Practical next step"
    plan.scenes[1].title = "Recap"
    plan.scenes[1].highlight = "Unified context"
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    repaired = task.repair(plan, ValueError("summary mismatch"))

    assert repaired is plan
    assert repaired.scenes[0].title == "Key Takeaways"
    assert repaired.scenes[0].caption == (
        "• Unified customer context improves decisions\n"
        "• Shared context supports consistent customer decisions\n"
        "• A trusted profile provides a practical starting point"
    )
    assert repaired.scenes[1].title == "One-line recap"
    assert repaired.scenes[1].highlight == "Unified customer context improves decisions"
    task.validate(repaired)


def test_prompt_runner_normalizes_summary_highlight_mismatch_without_retry(
    request_factory,
):
    table = responses()
    invalid = table[SummaryPlan].model_copy(deep=True)
    invalid.scenes[1].highlight = "Repeated wording mismatch"
    table[SummaryPlan] = [invalid.model_copy(deep=True), invalid.model_copy(deep=True)]
    llm, usage = FakeLLM(table), []
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    result = PromptRunner(llm, usage).run(task)

    assert len(llm.prompts) == 1
    assert result.scenes[1].highlight == "Unified customer context improves decisions"
    task.validate(result)


@pytest.mark.parametrize(
    "distribution_type,total_scenes",
    [("short_form", 6), ("long_form", 13)],
)
def test_distribution_scene_ranges_enforce_viewer_flow(
    request_factory,
    distribution_type,
    total_scenes,
):
    from leo_video_pipeline.prompts import NarrationPrompt

    request = request_factory(distribution_type=distribution_type)
    plan = responses()[NarrationPlan].model_copy(deep=True)
    base = plan.segments[-1]
    while len(plan.segments) < total_scenes:
        plan.segments.append(
            base.model_copy(
                update={
                    "segment_id": len(plan.segments) + 1,
                    "source_image_index": None,
                }
            )
        )

    NarrationPrompt(request, Settings(), responses()[ContentResult]).validate(plan)

    plan.segments.append(
        base.model_copy(
            update={
                "segment_id": len(plan.segments) + 1,
                "source_image_index": None,
            }
        )
    )
    with pytest.raises(ValueError, match="Narration should have"):
        NarrationPrompt(request, Settings(), responses()[ContentResult]).validate(plan)


@pytest.mark.parametrize(
    "distribution_type,image_count",
    [("short_form", 6), ("long_form", 13)],
)
def test_distribution_rejects_more_images_than_explanation_scenes(
    request_factory,
    distribution_type,
    image_count,
):
    from leo_video_pipeline.prompts import NarrationPrompt

    request = request_factory(
        distribution_type=distribution_type,
        images=tuple(InputFile(name=f"{index}.png", sha256=str(index)) for index in range(image_count)),
    )

    with pytest.raises(ValueError, match="supports at most"):
        NarrationPrompt(request, Settings(), responses()[ContentResult])


def test_summary_runtime_repair_only_changes_affected_narration(request_factory):
    request = request_factory(distribution_type="short_form")
    table = responses()
    original = summary_for("short_form")
    repaired = original.model_copy(deep=True)
    repaired.scenes[1].narration = "Unified customer context supports consistent decisions."
    task = SummaryRuntimeRepair(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
        original,
        [(2, 9.7, 8.0)],
    )

    task.validate(repaired)

    repaired.scenes[0].title = "Changed metadata"
    with pytest.raises(ValueError, match="unaffected summary scene 1"):
        task.validate(repaired)


def test_summary_runtime_repair_restores_approved_metadata(request_factory):
    request = request_factory(distribution_type="short_form")
    table = responses()
    original = summary_for("short_form")
    generated = original.model_copy(deep=True)
    generated.scenes[1].title = "Provider changed title"
    generated.scenes[1].caption = "Provider changed caption"
    generated.scenes[1].narration = (
        "Shared context can support consistent customer decisions."
    )
    generated.scenes[0].narration = "Provider changed unaffected narration."
    task = SummaryRuntimeRepair(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
        original,
        [(2, 9.7, 8.0)],
    )

    repaired = task.repair(
        generated,
        ValueError("Runtime repair changed presentation metadata for scene 2"),
    )

    assert repaired is not None
    assert repaired.scenes[0] == original.scenes[0]
    assert repaired.scenes[1].title == original.scenes[1].title
    assert repaired.scenes[1].caption == original.scenes[1].caption
    assert repaired.scenes[1].narration == generated.scenes[1].narration
    assert repaired.scenes[0] == original.scenes[0]
    task.validate(repaired)


def test_prompt_runner_uses_metadata_restoring_runtime_repair(request_factory):
    request = request_factory(distribution_type="short_form")
    table = responses()
    original = summary_for("short_form")
    generated = original.model_copy(deep=True)
    generated.scenes[1].title = "Provider changed title"
    generated.scenes[1].narration = (
        "Shared context supports consistent customer decisions."
    )
    llm = FakeLLM({**table, SummaryPlan: [generated, generated.model_copy(deep=True)]})
    task = SummaryRuntimeRepair(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
        original,
        [(2, 9.7, 8.0)],
    )

    repaired = PromptRunner(llm, []).run(task)

    assert repaired.scenes[1].title == original.scenes[1].title
    assert repaired.scenes[1].narration == generated.scenes[1].narration
    assert repaired.scenes[0] == original.scenes[0]


def test_runtime_repair_does_not_revalidate_approved_presentation_limits(
    request_factory,
):
    request = request_factory(distribution_type="long_form")
    table = responses()
    original = summary_for("long_form")
    original.scenes[1].title = (
        "This approved title intentionally exceeds the generation word limit by "
        "several words now"
    )
    generated = original.model_copy(deep=True)
    generated.scenes[1].title = "Provider changed title"
    generated.scenes[1].narration = (
        "Shared context can support consistent decisions."
    )
    task = SummaryRuntimeRepair(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
        original,
        [(2, 23.0, 22.0)],
    )

    repaired = task.repair(
        generated,
        ValueError("Runtime repair changed presentation metadata for scene 2"),
    )

    assert repaired is not None
    assert repaired.scenes[1].title == original.scenes[1].title
    assert repaired.scenes[1].narration == generated.scenes[1].narration
    task.validate(repaired)


def test_prompt_runner_accepts_runtime_repair_for_approved_overlong_title(
    request_factory,
):
    request = request_factory(distribution_type="long_form")
    table = responses()
    original = summary_for("long_form")
    original.scenes[1].title = (
        "This approved title intentionally exceeds the generation word limit by "
        "several words now"
    )
    generated = original.model_copy(deep=True)
    generated.scenes[1].title = "Provider changed title"
    generated.scenes[1].narration = (
        "Shared context supports consistent customer decisions."
    )
    llm = FakeLLM({**table, SummaryPlan: [generated, generated.model_copy(deep=True)]})
    task = SummaryRuntimeRepair(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
        original,
        [(2, 23.0, 22.0)],
    )

    repaired = PromptRunner(llm, []).run(task)

    assert repaired.scenes[1].title == original.scenes[1].title
    assert repaired.scenes[1].narration == generated.scenes[1].narration


def test_summary_runtime_repair_does_not_guess_when_scene_count_changes(
    request_factory,
):
    request = request_factory(distribution_type="short_form")
    table = responses()
    original = summary_for("short_form")
    generated = original.model_copy(deep=True)
    generated.scenes.pop()
    task = SummaryRuntimeRepair(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
        original,
        [(2, 9.7, 8.0)],
    )

    assert task.repair(generated, ValueError("scene count changed")) is None


def test_short_form_summary_rejects_verbose_recap_caption(request_factory):
    request = request_factory(distribution_type="short_form")
    table = responses()
    plan = summary_for("short_form")
    plan.scenes[1].caption = " ".join(f"word{index}" for index in range(19))
    task = SummarySceneGenerator(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match="caption exceeds"):
        task.validate(plan)


def test_short_form_summary_uses_canonical_meaningful_takeaway_copy(request_factory):
    request = request_factory(distribution_type="short_form")
    table = responses()
    plan = summary_for("short_form")
    plan.scenes[1].title = "A complete title that preserves the intended meaning"
    plan.scenes[1].caption = "A shared customer profile supports clearer, more consistent decisions."
    table[SummaryPlan] = plan.model_copy(deep=True)
    llm, usage = FakeLLM(table), []
    task = SummarySceneGenerator(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    result = PromptRunner(llm, usage).run(task)

    assert result.scenes[1].title == "One-line recap"
    assert result.scenes[1].caption == plan.scenes[1].caption
    assert len(llm.prompts) == 1
    assert len(usage) == 1


def test_summary_repair_replaces_overlong_caption_with_complete_highlight(
    request_factory,
):
    table = responses()
    plan = summary_for("short_form")
    plan.scenes[1].caption = " ".join(["excessive"] * 25)
    task = SummarySceneGenerator(
        request_factory(distribution_type="short_form"),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    repaired = task.repair(plan, ValueError("caption exceeds"))

    assert repaired is plan
    assert repaired.scenes[1].caption == table[KeyTakeawayResult].ideas[0].highlight
    task.validate(repaired)


def test_prompt_runner_repairs_repeated_overlong_summary_caption(
    request_factory,
):
    table = responses()
    invalid = summary_for("short_form")
    invalid.scenes[1].caption = " ".join(["longcaption"] * 65)
    table[SummaryPlan] = [invalid.model_copy(deep=True), invalid.model_copy(deep=True)]
    llm, usage = FakeLLM(table), []
    task = SummarySceneGenerator(
        request_factory(distribution_type="short_form"),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    result = PromptRunner(llm, usage).run(task)

    assert len(llm.prompts) == 2
    assert result.scenes[1].caption == table[KeyTakeawayResult].ideas[0].highlight
    task.validate(result)


def test_summary_records_evidence_gap_without_fabricating_a_third_idea(
    request_factory,
):
    request = request_factory()
    table = responses()
    takeaways = KeyTakeawayResult(
        ideas=list(table[KeyTakeawayResult].ideas[:2]),
        evidence_gaps=["No distinct third lesson is supported."],
    )
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].caption = (
        "• Unified customer context improves decisions\n"
        "• Shared context supports consistent customer decisions"
    )
    plan.scenes[0].evidence_note = "No distinct third lesson is supported."
    plan.scenes[0].evidence_gap = True
    task = SummarySceneGenerator(
        request,
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(plan)
    assert plan.scenes[0].evidence_gap
    assert len(plan.scenes[0].caption.splitlines()) == 2


def test_summary_normalizes_recap_gap_flag_from_supported_rank(request_factory):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[1].evidence_gap = True
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(plan)

    assert plan.scenes[1].evidence_gap is False


def test_summary_normalizes_internal_fields_from_scene_position(request_factory):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].takeaway_rank = 3
    plan.scenes[0].evidence_gap = True
    plan.scenes[1].takeaway_rank = 3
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
    assert plan.scenes[1].takeaway_rank == 1


def test_summary_with_no_supported_ideas_marks_both_scenes_as_evidence_gap(
    request_factory,
):
    table = responses()
    takeaways = KeyTakeawayResult(
        ideas=[],
        evidence_gaps=["The supplied material supports no distinct takeaway."],
    )
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].caption = ""
    plan.scenes[0].evidence_note = takeaways.evidence_gaps[0]
    plan.scenes[1].caption = takeaways.evidence_gaps[0]
    plan.scenes[1].narration = takeaways.evidence_gaps[0]
    plan.scenes[1].highlight = takeaways.evidence_gaps[0]
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(plan)

    assert plan.scenes[0].evidence_gap is True
    assert plan.scenes[1].evidence_gap is True
    assert plan.scenes[1].takeaway_rank is None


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


def test_summary_extractor_rejects_evidence_not_supported_by_content_brief(
    request_factory,
):
    table = responses()
    takeaways = table[KeyTakeawayResult].model_copy(deep=True)
    takeaways.ideas[0].evidence = ["Ocean migration records establish a new geological timeline."]
    task = KeyTakeawayExtractor(
        request_factory(),
        Settings(),
        table[ContentResult],
        table[VisionResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match="verified content brief"):
        task.validate(takeaways)


def test_summary_extractor_accepts_verified_image_evidence(request_factory):
    table = responses()
    vision = table[VisionResult].model_copy(deep=True)
    vision.image_facts[0].evidence = ["Unified customer context is visible in the supplied image."]
    takeaways = table[KeyTakeawayResult].model_copy(deep=True)
    takeaways.ideas[0].evidence = [
        "Unified customer context is visible in the supplied image."
    ]
    task = KeyTakeawayExtractor(
        request_factory(),
        Settings(),
        table[ContentResult],
        vision,
        table[NarrationPlan],
    )

    task.validate(takeaways)


def test_summary_rejects_detail_narration_that_drifts_from_takeaway(
    request_factory,
):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[1].narration = "A completely unrelated subject enters this scene."
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match="narration drifts"):
        task.validate(plan)


@pytest.mark.parametrize("field", ["visual_prompt", "evidence_note"])
def test_summary_rejects_attribution_and_closing_cta_copy(
    request_factory,
    field,
):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    setattr(plan.scenes[1], field, "Email: trieu@leocdp.com on a clean card.")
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

    assert [item.segment_id for item in combined.segments] == list(range(1, 6))
    assert [item.section for item in combined.segments[-2:]] == [
        "summary_1",
        "summary_2",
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

    assert all(segment.duration >= 8.0 for segment in narration.segments[-2:])


@pytest.mark.parametrize("distribution_type,maximum", [("long_form", 13), ("short_form", 6)])
def test_editorial_image_segment_limits_are_audited(
    request_factory,
    distribution_type,
    maximum,
):
    from leo_video_pipeline.prompts import NarrationPrompt

    images = tuple(InputFile(name=f"{index}.png", sha256=str(index)) for index in range(maximum - 1))
    request = request_factory(images=images, distribution_type=distribution_type)
    plan = responses()[NarrationPlan].model_copy(deep=True)
    base = plan.segments[-1]
    while len(plan.segments) < maximum:
        index = len(plan.segments)
        plan.segments.append(
            base.model_copy(
                update={
                    "segment_id": index + 1,
                    "source_image_index": index - 1,
                }
            )
        )

    expected_range = f"These {7 if distribution_type == 'long_form' else 2}-{maximum}"
    content = responses()[ContentResult]
    assert (
        expected_range
        in NarrationPrompt(
            request,
            Settings(),
            content,
        ).render()
    )
    NarrationPrompt(request, Settings(), content).validate(plan)
