import pytest
from conftest import FakeLLM, FakeTTS, responses

from leo_video_pipeline.audio import NarrationBuilder
from leo_video_pipeline.config import CONTENT_TYPES, DISTRIBUTION_TYPES, LANGUAGES, Settings
from leo_video_pipeline.jobs import InputFile
from leo_video_pipeline.models import (
    ContentResult,
    KeyTakeaway,
    KeyTakeawayResult,
    NarrationPlan,
    SummaryPlan,
    SummaryScene,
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


def set_recap(plan, question=None, answer=None):
    scene = plan.scenes[1]
    question = question or scene.intro
    answer = answer or scene.caption
    scene.intro = question
    scene.caption = answer
    scene.highlight = answer.rstrip(".。")
    scene.narration = f"{question} {answer}"
    return plan


def test_summary_model_rejects_non_positive_duration():
    scene = responses()[SummaryPlan].scenes[0].model_dump()
    scene["duration"] = 0

    with pytest.raises(ValueError, match="greater than or equal to 0.01"):
        type(responses()[SummaryPlan].scenes[0]).model_validate(scene)


def test_summary_duration_schema_requires_a_positive_number():
    schema = SummaryPlan.model_json_schema()
    duration = schema["$defs"]["SummaryScene"]["properties"]["duration"]

    assert duration["type"] == "number"
    assert duration["minimum"] == 0.01


@pytest.mark.parametrize(
    "scene_number,takeaway_rank",
    [(1, 1), (2, 2), (2, 3)],
)
def test_summary_scene_rejects_invalid_two_scene_rank_contract(
    scene_number,
    takeaway_rank,
):
    scene = responses()[SummaryPlan].scenes[0].model_dump()
    scene["scene_number"] = scene_number
    scene["takeaway_rank"] = takeaway_rank

    with pytest.raises(ValueError):
        SummaryScene.model_validate(scene)


def test_summary_model_requires_exactly_two_scenes():
    plan = responses()[SummaryPlan].model_dump(mode="json")
    plan["scenes"].append(plan["scenes"][-1].copy() | {"scene_number": 3})

    with pytest.raises(ValueError):
        SummaryPlan.model_validate(plan)

    disabled = responses()[SummaryPlan].model_dump(mode="json")
    disabled["enabled"] = False
    with pytest.raises(ValueError):
        SummaryPlan.model_validate(disabled)

    enabled_wrong_count = responses()[SummaryPlan].model_dump(mode="json")
    enabled_wrong_count["scenes"].pop()
    with pytest.raises(ValueError, match="exactly two"):
        SummaryPlan.model_validate(enabled_wrong_count)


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


def test_summary_generator_rejects_language_and_enabled_mismatches(request_factory):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.language = "fr"
    task = SummarySceneGenerator(
        request_factory(language="en"),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )
    with pytest.raises(ValueError, match="Summary language"):
        task.validate(plan)

    plan.language = "en"
    plan.enabled = False
    with pytest.raises(ValueError, match="enabled state"):
        task.validate(plan)

    disabled = SummarySceneGenerator(
        request_factory(summary_enabled=False),
        Settings(),
        KeyTakeawayResult(ideas=[], evidence_gaps=["Summary disabled"]),
        table[ContentResult],
        table[NarrationPlan],
    )
    disabled_plan = SummaryPlan(enabled=False, language="en", scenes=[],)
    disabled.validate(disabled_plan)


def test_summary_generator_rejects_wrong_scene_count_and_bullet_contract(
    request_factory,
):
    table = responses()
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )
    wrong_count = table[SummaryPlan].model_copy(deep=True)
    wrong_count.scenes = [wrong_count.scenes[0]]
    with pytest.raises(ValueError, match="exactly two"):
        task.validate(wrong_count)

    too_many_bullets = table[SummaryPlan].model_copy(deep=True)
    too_many_bullets.scenes[0].caption = "\n".join(
        f"• Bullet {index} is complete and distinct"
        for index in range(1, 5)
    )
    with pytest.raises(ValueError, match="exactly three"):
        task.validate(too_many_bullets)

    missing_bullet = table[SummaryPlan].model_copy(deep=True)
    missing_bullet.scenes[0].caption = "• One distinct supported idea"
    with pytest.raises(ValueError, match="exactly three"):
        task.validate(missing_bullet)


def test_summary_generator_rejects_gap_and_recap_contracts(request_factory):
    table = responses()
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )
    missing_gap = table[SummaryPlan].model_copy(deep=True)
    missing_gap.scenes = missing_gap.scenes[:1] + [
        missing_gap.scenes[1].model_copy(deep=True)
    ]
    missing_gap.scenes = [
        missing_gap.scenes[0].model_copy(
            update={"caption": "• Unified customer context improves decisions"}
        ),
        missing_gap.scenes[1],
    ]
    missing_gap.scenes[0].evidence_note = ""
    takeaways = table[KeyTakeawayResult].model_copy(deep=True)
    task.takeaways = takeaways.model_copy(
        update={"ideas": takeaways.ideas[:1], "evidence_gaps": ["Only one idea is supported."]}
    )
    with pytest.raises(ValueError, match="exactly three localized ideas"):
        task.validate(missing_gap)

    claim_gap = table[SummaryPlan].model_copy(deep=True)
    claim_gap.scenes[0].evidence_note = "Missing evidence claim"
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )
    with pytest.raises(ValueError, match="must not contain an evidence note"):
        task.validate(claim_gap)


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


@pytest.mark.parametrize("language", LANGUAGES)
def test_summary_generates_intro_and_synchronized_narration_in_every_language(
    request_factory,
    language,
):
    intros = {
        "de": "Zusammenfassend gibt es drei wichtige Ideen, die man sich merken sollte.",
        "en": "In summary, there are three important ideas to remember.",
        "es": "En resumen, hay tres ideas importantes que recordar.",
        "fr": "En résumé, il y a trois idées importantes à retenir.",
        "id": "Sebagai rangkuman, ada tiga gagasan penting yang perlu diingat.",
        "ja": "まとめると、覚えておくべき重要な考え方が三つあります。",
        "ko": "요약하면 기억해야 할 중요한 생각 세 가지가 있습니다.",
        "th": "โดยสรุป มีสามแนวคิดสำคัญที่ควรจดจำ",
        "vi": "Tóm lại, có ba ý tưởng quan trọng cần ghi nhớ.",
        "zh": "总结起来，有三个重要观点需要记住。",
    }
    questions = {
        "de": "Welche Idee ist am wichtigsten?",
        "en": "Which idea matters most?",
        "es": "¿Qué idea es la más importante?",
        "fr": "Quelle idée est la plus importante ?",
        "id": "Gagasan mana yang paling penting?",
        "ja": "最も重要な考えは何ですか？",
        "ko": "가장 중요한 생각은 무엇인가요?",
        "th": "แนวคิดใดสำคัญที่สุด?",
        "vi": "Ý tưởng quan trọng nhất là gì?",
        "zh": "哪一个观点最重要？",
    }
    table = responses()
    intro = intros[language]
    bullets = [f"{intro.rstrip('.。')} {marker}" for marker in ("A", "B", "C")]
    takeaways = table[KeyTakeawayResult].model_copy(deep=True)
    for idea, bullet in zip(takeaways.ideas, bullets, strict=True):
        idea.title = bullet
        idea.highlight = bullet
        idea.explanation = bullet
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.language = language
    plan.scenes[0].intro = intro
    plan.scenes[0].caption = "\n".join(f"• {bullet}" for bullet in bullets)
    plan.scenes[0].narration = " ".join(
        f"{text.rstrip('.。')}。" if language in {"ja", "zh"} else f"{text.rstrip('.')}."
        for text in [intro, *bullets]
    )
    plan.scenes[0].visual_prompt = intro
    synthesis = f"{intro.rstrip('.。')} A B C"
    plan.scenes[1].caption = synthesis
    plan.scenes[1].highlight = synthesis
    plan.scenes[1].intro = questions[language]
    plan.scenes[1].narration = f"{questions[language]} {synthesis}"
    plan.scenes[1].visual_prompt = intro
    task = SummarySceneGenerator(
        request_factory(language=language),
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
    )

    prompt = task.render()
    task.validate(plan)

    assert LANGUAGES[language][0] in prompt
    assert "In summary, there are three important ideas to remember." in prompt
    assert task._localized_takeaway_highlights() == {
        rank: bullet for rank, bullet in enumerate(bullets, 1)
    }
    assert len(plan.scenes[0].caption.splitlines()) == 3
    assert task.request.source_metadata.final_title in prompt
    assert task.request.source_metadata.call_to_action in prompt


def test_takeaway_extractor_requires_exactly_three_ideas(request_factory):
    table = responses()
    takeaways = table[KeyTakeawayResult].model_copy(
        update={"ideas": table[KeyTakeawayResult].ideas[:2]}
    )
    task = KeyTakeawayExtractor(
        request_factory(summary_enabled=True),
        Settings(),
        table[ContentResult],
        table[VisionResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match="exactly three distinct ideas"):
        task.validate(takeaways)


def test_takeaway_extractor_accepts_complete_long_highlight(request_factory):
    table = responses()
    takeaways = table[KeyTakeawayResult].model_copy(deep=True)
    takeaways.ideas[0].highlight = " ".join(["meaningful"] * 21)
    task = KeyTakeawayExtractor(
        request_factory(summary_enabled=True),
        Settings(),
        table[ContentResult],
        table[VisionResult],
        table[NarrationPlan],
    )

    task.validate(takeaways)
    assert takeaways.ideas[0].highlight == " ".join(["meaningful"] * 21)


def test_summary_localized_takeaways_skip_invalid_language_fields(request_factory):
    table = responses()
    takeaways = table[KeyTakeawayResult].model_copy(deep=True)
    takeaways.ideas[0].title = "This is an unintended English title"
    task = SummarySceneGenerator(
        request_factory(language="vi"),
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
    )

    localized = task._localized_takeaways()

    assert 1 not in localized
    assert set(localized).issubset({2, 3})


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
    assert plan.scenes[1].caption == table[SummaryPlan].scenes[1].caption

    plan.scenes[1].highlight = "Wrong idea"
    task.validate(plan)
    assert plan.scenes[1].highlight == table[SummaryPlan].scenes[1].caption.rstrip(".")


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


def test_summary_recap_requires_multiple_takeaways_and_preserves_synthesis(
    request_factory,
):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(plan)

    assert task._supported_takeaway_ranks(plan.scenes[1].caption) == {1, 2, 3}
    assert "trusted profile" in plan.scenes[1].caption
    assert "consistent decisions" in plan.scenes[1].caption
    assert plan.scenes[1].takeaway_rank is None

    single_takeaway = table[SummaryPlan].model_copy(deep=True)
    answer = table[KeyTakeawayResult].ideas[0].highlight
    set_recap(single_takeaway, answer=answer)

    with pytest.raises(ValueError, match="synthesize multiple takeaways"):
        task.validate(single_takeaway)


def test_summary_recap_rejects_shortened_answer_narration(
    request_factory,
):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    caption = (
        "Unified context and a trusted profile make customer decisions "
        "consistent and practical."
    )
    plan.scenes[1].caption = caption
    plan.scenes[1].highlight = "Unified context makes decisions consistent and practical"
    plan.scenes[1].narration = (
        f"{plan.scenes[1].intro} "
        "Unified context and a trusted profile support consistent customer decisions."
    )
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match="attention question and answer"):
        task.validate(plan)


def test_summary_recap_rejects_drift_and_fragment(request_factory):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[1].caption = "An unrelated claim."
    plan.scenes[1].narration = f"{plan.scenes[1].intro} {plan.scenes[1].caption}"
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )
    with pytest.raises(ValueError, match="at least two ranked takeaways"):
        task.validate(plan)

    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].evidence_note = ""
    plan.scenes[1].narration = "Completely unrelated recap."
    with pytest.raises(ValueError, match="attention question and answer"):
        task.validate(plan)


def test_summary_validation_rejects_canonical_caption_mismatch(request_factory):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].caption = (
        "• Unified customer context improves decisions\n"
        "• Shared context supports consistent customer decisions\n"
        "• Practical value of one trusted profile"
    )
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match="match ranked takeaways"):
        task.validate(plan)


def test_summary_validation_normalizes_bullet_marker_format(request_factory):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].caption = "\n".join(
        f"- {idea.highlight}"
        for idea in table[KeyTakeawayResult].ideas
    )
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(plan)

    assert plan.scenes[0].caption.startswith("• ")


def test_summary_validation_rejects_missing_overview_narration_and_fragment(
    request_factory,
):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].narration = "Only one of the three ideas is mentioned."
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )
    with pytest.raises(ValueError, match="intro and all three bullets"):
        task.validate(plan)

    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].caption = (
        "• One\n"
        "• Two complete thought\n"
        "• Three complete thought"
    )
    with pytest.raises(ValueError, match="match ranked takeaways"):
        task.validate(plan)


def test_summary_validation_rejects_empty_recap_evidence_contract(request_factory):
    table = responses()
    takeaways = KeyTakeawayResult(
        ideas=[],
        evidence_gaps=["The supplied material supports no distinct takeaway."],
    )
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].caption = ""
    plan.scenes[0].evidence_note = ""
    plan.scenes[1].caption = ""
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match="exactly three localized ideas"):
        task.validate(plan)


def test_summary_validation_rejects_missing_recap_with_evidence_note(request_factory):
    table = responses()
    takeaways = KeyTakeawayResult(
        ideas=[],
        evidence_gaps=["The supplied material supports no distinct takeaway."],
    )
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].caption = ""
    plan.scenes[0].evidence_note = takeaways.evidence_gaps[0]
    plan.scenes[1].caption = ""
    plan.scenes[1].narration = ""
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match="exactly three localized ideas"):
        task.validate(plan)


def test_summary_validation_rejects_empty_narration(request_factory):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[1].narration = ""
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match="empty narration"):
        task.validate(plan)


def test_summary_validation_rejects_empty_overview_narration(request_factory):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].narration = ""
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match="empty narration"):
        task.validate(plan)


def test_summary_validation_rejects_source_language_in_visible_field(request_factory):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True, update={"language": "vi"})
    takeaways = table[KeyTakeawayResult].model_copy(deep=True)
    for idea in takeaways.ideas:
        idea.title = "Ý chính có ý nghĩa"
        idea.highlight = "Ý chính hỗ trợ quyết định khách hàng"
        idea.explanation = "Ý chính này giải thích nội dung đã được cung cấp."
    plan.scenes[0].title = "Điểm chính"
    plan.scenes[0].intro = "Tóm lại, có ba ý tưởng quan trọng cần ghi nhớ."
    plan.scenes[0].caption = "\n".join(
        f"• {idea.highlight}" for idea in takeaways.ideas
    )
    plan.scenes[0].narration = " ".join(
        f"{text.rstrip('.')}."
        for text in [plan.scenes[0].intro, *(idea.highlight for idea in takeaways.ideas)]
    )
    plan.scenes[1].title = "Tóm tắt một câu"
    synthesis = "Bối cảnh thống nhất và hồ sơ tin cậy giúp quyết định khách hàng nhất quán hơn."
    plan.scenes[1].caption = synthesis
    plan.scenes[1].narration = takeaways.ideas[0].explanation
    plan.scenes[1].highlight = synthesis.rstrip(".")
    plan.scenes[1].intro = "Ý tưởng quan trọng nhất là gì?"
    plan.scenes[1].narration = (
        f"{plan.scenes[1].intro} {plan.scenes[1].caption}"
    )
    plan.scenes[1].evidence_note = "This remains an unintended English sentence."
    task = SummarySceneGenerator(
        request_factory(language="vi"),
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match="must be written"):
        task.validate(plan)


def test_summary_validation_warns_for_localized_vietnamese_english_label(
    request_factory,
):
    table = responses()
    takeaways = table[KeyTakeawayResult].model_copy(deep=True)
    for idea in takeaways.ideas:
        idea.title = "Ý chính có ý nghĩa"
        idea.highlight = "Ý chính hỗ trợ quyết định khách hàng"
        idea.explanation = "Ý chính này giải thích nội dung đã được cung cấp."
    plan = table[SummaryPlan].model_copy(deep=True, update={"language": "vi"})
    plan.scenes[0].intro = "Tóm lại, có ba ý tưởng quan trọng cần ghi nhớ."
    plan.scenes[0].caption = "\n".join(
        f"• {idea.highlight}" for idea in takeaways.ideas
    )
    plan.scenes[0].narration = " ".join(
        f"{text.rstrip('.')}." for text in [plan.scenes[0].intro, *(idea.highlight for idea in takeaways.ideas)]
    )
    plan.scenes[1].title = "Tóm tắt một câu"
    synthesis = "Bối cảnh thống nhất và hồ sơ tin cậy giúp quyết định khách hàng nhất quán hơn."
    plan.scenes[1].caption = synthesis
    plan.scenes[1].highlight = synthesis.rstrip(".")
    plan.scenes[1].narration = takeaways.ideas[0].explanation
    plan.scenes[1].intro = "Ý tưởng quan trọng nhất là gì?"
    plan.scenes[1].narration = (
        f"{plan.scenes[1].intro} {plan.scenes[1].caption}"
    )
    plan.scenes[0].visual_prompt = "Điểm chính được trình bày rõ ràng."
    plan.scenes[1].visual_prompt = "Key Takeaways được trình bày rõ ràng."
    task = SummarySceneGenerator(
        request_factory(language="vi"),
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(plan)


def test_summary_allows_english_internal_visual_direction_but_localizes_visible_copy(
    request_factory,
):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True, update={"language": "vi"})
    takeaways = table[KeyTakeawayResult].model_copy(deep=True)
    intro = "Tóm lại, có ba ý tưởng quan trọng cần ghi nhớ."
    highlights = [
        "Dữ liệu khách hàng giúp doanh nghiệp hiểu nhu cầu.",
        "Bối cảnh thống nhất giúp đưa ra quyết định nhất quán.",
        "Hồ sơ đáng tin cậy tạo điểm khởi đầu thiết thực.",
    ]
    for idea, highlight in zip(takeaways.ideas, highlights, strict=True):
        idea.title = highlight
        idea.highlight = highlight
        idea.explanation = highlight
    plan.scenes[0].intro = intro
    plan.scenes[0].caption = "\n".join(f"• {highlight}" for highlight in highlights)
    plan.scenes[0].narration = " ".join(
        f"{text.rstrip('.')}." for text in [intro, *highlights]
    )
    plan.scenes[0].visual_prompt = (
        "Use a 9:16 mobile layout with high contrast and reserved subtitle safe area."
    )
    synthesis = (
        "Dữ liệu thống nhất và hồ sơ đáng tin cậy giúp đưa ra quyết định khách hàng nhất quán."
    )
    plan.scenes[1].caption = synthesis
    plan.scenes[1].highlight = synthesis.rstrip(".")
    plan.scenes[1].intro = "Ý tưởng quan trọng nhất là gì?"
    plan.scenes[1].narration = (
        f"{plan.scenes[1].intro} {plan.scenes[1].caption}"
    )
    plan.scenes[1].visual_prompt = "Center one dominant statement above the subtitle safe area."
    task = SummarySceneGenerator(
        request_factory(language="vi"),
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(plan)

    plan.scenes[0].caption = (
        "• Untranslated English visible bullet.\n"
        "• " + highlights[1] + "\n"
        "• " + highlights[2]
    )
    with pytest.raises(ValueError, match="match ranked takeaways"):
        task.validate(plan)


def test_summary_validation_rejects_fragment_bullet(request_factory):
    table = responses()
    takeaways = table[KeyTakeawayResult].model_copy(deep=True)
    takeaways.ideas[0].title = "Key idea"
    takeaways.ideas[0].highlight = "Key"
    takeaways.ideas[0].explanation = "Key idea supports the verified viewpoint."
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].caption = "• Key\n" + "\n".join(
        f"• {idea.highlight}" for idea in takeaways.ideas[1:]
    )
    plan.scenes[0].narration = " ".join(
        f"{text.rstrip('.')}." for text in [plan.scenes[0].intro, *(idea.highlight for idea in takeaways.ideas)]
    )
    plan.scenes[1].caption = "Unified customer context and a trusted profile improve decisions."
    plan.scenes[1].intro = "What is the key idea?"
    plan.scenes[1].narration = (
        "What is the key idea? "
        "Unified customer context and a trusted profile improve decisions."
    )
    plan.scenes[1].highlight = (
        "Unified customer context and a trusted profile improve decisions"
    )
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match="fragment"):
        task.validate(plan)


@pytest.mark.parametrize(
    "scene_index,field,value,error",
    [
        (1, "duration", 0.01, "below"),
        (1, "visual_prompt", "", "no visual direction"),
    ],
)
def test_summary_rejects_invalid_presentation_fields(
    request_factory,
    scene_index,
    field,
    value,
    error,
):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    setattr(plan.scenes[scene_index], field, value)
    if field == "caption":
        plan.scenes[scene_index].narration = (
            f"{plan.scenes[scene_index].intro} {value}"
        )
    task = SummarySceneGenerator(
        request_factory(distribution_type="short_form"),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    with pytest.raises(ValueError, match=error):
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
    plan.scenes[0].intro = "Tóm lại, có ba ý tưởng quan trọng cần ghi nhớ."
    plan.scenes[0].caption = "\n".join(
        f"• {idea.highlight}" for idea in takeaways.ideas
    )
    for scene in plan.scenes:
        scene.narration = "Nội dung này được trình bày hoàn toàn bằng tiếng Việt."
        scene.visual_prompt = "Bố cục điện thoại rõ ràng với khoảng trắng hợp lý."
    plan.scenes[0].narration = " ".join(
        f"{text.rstrip('.')}." for text in [plan.scenes[0].intro, *(idea.highlight for idea in takeaways.ideas)]
    )
    plan.scenes[1].title = "Tóm tắt một câu"
    synthesis = "AI literacy và tư duy phản biện giúp phối hợp kỹ năng con người hiệu quả."
    plan.scenes[1].caption = synthesis
    plan.scenes[1].highlight = synthesis.rstrip(".")
    plan.scenes[1].intro = "Ý tưởng quan trọng nhất là gì?"
    plan.scenes[1].narration = (
        f"{plan.scenes[1].intro} {plan.scenes[1].caption}"
    )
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
    assert plan.scenes[1].highlight == synthesis.rstrip(".")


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
    assert repaired.scenes[1].caption == table[SummaryPlan].scenes[1].caption
    assert repaired.scenes[1].highlight == "Unified context"
    assert repaired.scenes[1].takeaway_rank is None
    task.validate(repaired)


def test_summary_repair_normalizes_overview_highlight_and_evidence_note(
    request_factory,
):
    table = responses()
    takeaways = KeyTakeawayResult(
        ideas=list(table[KeyTakeawayResult].ideas[:1]),
        evidence_gaps=["No distinct third lesson is supported."],
    )
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].highlight = "Wrong overview highlight"
    plan.scenes[0].evidence_note = "Wrong evidence note"
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
    )

    repaired = task.repair(plan, ValueError("summary mismatch"))

    assert repaired is not None
    assert repaired.scenes[0].highlight == "Key Takeaways"
    assert repaired.scenes[0].evidence_note == ""
    assert repaired.scenes[0].evidence_gap is False


def test_summary_repair_handles_recap_caption_and_narration_drift(request_factory):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[1].highlight = "Wrong highlight"
    plan.scenes[1].title = "Wrong recap title"
    plan.scenes[1].caption = " ".join(["overlong"] * 30)
    plan.scenes[1].narration = "Completely unrelated narration."
    task = SummarySceneGenerator(
        request_factory(distribution_type="short_form"),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    repaired = task.repair(plan, ValueError("summary mismatch"))

    assert repaired is not None
    assert repaired.scenes[1].title == "One-line recap"
    assert repaired.scenes[1].caption == (
        "Unified customer context improves decisions; "
        "Shared context supports consistent customer decisions; "
        "A trusted profile provides a practical starting point."
    )
    assert repaired.scenes[1].highlight == repaired.scenes[1].caption.rstrip(".")
    assert repaired.scenes[1].narration == (
        f"{repaired.scenes[1].intro} {repaired.scenes[1].caption}"
    )
    task.validate(repaired)


@pytest.mark.parametrize("caption", ["Completely unrelated claim.", "A single takeaway."])
def test_summary_repair_fixes_each_unsupported_recap_field(
    request_factory,
    caption,
):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[1].caption = caption
    plan.scenes[1].narration = "Completely unrelated narration."
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    repaired = task.repair(plan, ValueError("summary mismatch"))

    assert repaired is not None
    assert repaired.scenes[1].caption == (
        "Unified customer context improves decisions; "
        "Shared context supports consistent customer decisions; "
        "A trusted profile provides a practical starting point."
    )
    assert repaired.scenes[1].narration == (
        f"{repaired.scenes[1].intro} {repaired.scenes[1].caption}"
    )


def test_summary_repair_handles_no_strongest_takeaway(request_factory):
    table = responses()
    takeaways = KeyTakeawayResult(
        ideas=[],
        evidence_gaps=["No distinct supported takeaway is available."],
    )
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].evidence_note = ""
    plan.scenes[1].title = "Wrong recap"
    plan.scenes[1].caption = "Wrong recap"
    plan.scenes[1].narration = "Wrong recap"
    plan.scenes[1].highlight = "Wrong recap"
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
    )

    repaired = task.repair(plan, ValueError("summary mismatch"))

    assert repaired is not None
    assert repaired.scenes[0].evidence_note == ""
    assert repaired.scenes[1].caption == "Wrong recap"
    assert repaired.scenes[1].narration == (
        f"{repaired.scenes[1].intro} Wrong recap."
    )
    assert repaired.scenes[1].highlight == "Wrong recap"
    with pytest.raises(ValueError, match="exactly three localized ideas"):
        task.validate(repaired)


def test_summary_repair_handles_missing_result_scenes(request_factory):
    table = responses()
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )
    result = table[SummaryPlan].model_copy(deep=True)
    result.scenes = []

    assert task.repair(result, ValueError("missing scenes")) is None

    result.scenes = [table[SummaryPlan].scenes[0].model_copy(deep=True)]
    assert task.repair(result, ValueError("missing recap")) is None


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
    assert result.scenes[1].highlight == result.scenes[1].caption.rstrip(".")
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


def test_summary_runtime_repair_prompt_preserves_complete_content(request_factory):
    request = request_factory(distribution_type="short_form")
    table = responses()
    task = SummaryRuntimeRepair(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
        summary_for("short_form"),
        [(1, 9.5, 8.0)],
    )

    prompt = task.render()

    assert "measured 9.5s" in prompt
    assert "estimated maximum 8s" in prompt
    assert "preserve the complete approved narration and presentation unchanged" in prompt
    assert "Do not omit, shorten, paraphrase, or replace" in prompt
    assert "A longer video is acceptable" in prompt


def test_summary_runtime_repair_restores_approved_metadata(request_factory):
    request = request_factory(distribution_type="short_form")
    table = responses()
    original = summary_for("short_form")
    generated = original.model_copy(deep=True)
    generated.scenes[1].title = "Provider changed title"
    generated.scenes[1].caption = "Provider changed caption"
    generated.scenes[1].narration = (
        "How do unified context and a trusted profile improve customer decisions? "
        "A shortened answer."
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
    assert repaired.scenes[1].narration == original.scenes[1].narration
    assert repaired.scenes[0] == original.scenes[0]
    task.validate(repaired)


def test_prompt_runner_uses_metadata_restoring_runtime_repair(request_factory):
    request = request_factory(distribution_type="short_form")
    table = responses()
    original = summary_for("short_form")
    generated = original.model_copy(deep=True)
    generated.scenes[1].title = "Provider changed title"
    generated.scenes[1].narration = (
        "How do unified context and a trusted profile improve customer decisions? "
        "A shortened answer."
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
    assert repaired.scenes[1].narration == original.scenes[1].narration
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
        "How do unified context and a trusted profile improve customer decisions? "
        "A shortened answer."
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
    assert repaired.scenes[1].narration == original.scenes[1].narration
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
        "How do unified context and a trusted profile improve customer decisions? "
        "A shortened answer."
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
    assert repaired.scenes[1].narration == original.scenes[1].narration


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


def test_summary_runtime_repair_rejects_unknown_scene_conflicts(request_factory):
    table = responses()

    with pytest.raises(ValueError, match="unknown summary scenes: \\[3\\]"):
        SummaryRuntimeRepair(
            request_factory(distribution_type="short_form"),
            Settings(),
            table[KeyTakeawayResult],
            table[ContentResult],
            table[NarrationPlan],
            summary_for("short_form"),
            [(3, 9.7, 8.0)],
        )


def test_summary_runtime_repair_fallback_handles_no_supported_takeaways(
    request_factory,
):
    request = request_factory(distribution_type="short_form")
    table = responses()
    original = summary_for("short_form")
    takeaways = KeyTakeawayResult(
        ideas=[],
        evidence_gaps=["No distinct supported takeaway is available."],
    )
    task = SummaryRuntimeRepair(
        request,
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
        original,
        [(2, 9.7, 8.0)],
    )
    generated = original.model_copy(deep=True)
    generated.scenes[1].title = "Wrong recap title"
    generated.scenes[1].caption = "Wrong recap answer."
    generated.scenes[1].narration = "Wrong recap"
    generated.scenes[1].highlight = "Wrong recap"
    generated.scenes[1].evidence_gap = False
    original.scenes[0].caption = ""
    original.scenes[0].evidence_note = takeaways.evidence_gaps[0]
    original.scenes[0].evidence_gap = True
    original.scenes[1].caption = takeaways.evidence_gaps[0]
    original.scenes[1].narration = takeaways.evidence_gaps[0]
    original.scenes[1].highlight = takeaways.evidence_gaps[0]
    original.scenes[1].takeaway_rank = None
    original.scenes[1].evidence_gap = True

    repaired = task.repair(generated, ValueError("provider changed metadata"))

    assert repaired is not None
    assert repaired.scenes[1].caption == takeaways.evidence_gaps[0]
    assert repaired.scenes[1].narration == original.scenes[1].narration
    assert repaired.scenes[1].takeaway_rank is None
    assert repaired.scenes[1].evidence_gap is True


def test_summary_runtime_repair_rejects_scene_contract_and_contract_changes(
    request_factory,
):
    request = request_factory(distribution_type="short_form")
    table = responses()
    original = summary_for("short_form")
    task = SummaryRuntimeRepair(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
        original,
        [(2, 9.7, 8.0)],
    )

    wrong_count = original.model_copy(deep=True)
    wrong_count.scenes.pop()
    with pytest.raises(ValueError, match="scene count"):
        task.validate(wrong_count)

    wrong_language = original.model_copy(deep=True)
    wrong_language.language = "fr"
    with pytest.raises(ValueError, match="approved summary contract"):
        task.validate(wrong_language)

    wrong_enabled = original.model_copy(deep=True)
    wrong_enabled.enabled = False
    with pytest.raises(ValueError, match="approved summary contract"):
        task.validate(wrong_enabled)


def test_summary_runtime_repair_rejects_unaffected_and_metadata_changes(
    request_factory,
):
    request = request_factory(distribution_type="short_form")
    table = responses()
    original = summary_for("short_form")
    task = SummaryRuntimeRepair(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
        original,
        [(2, 9.7, 8.0)],
    )

    unaffected_change = original.model_copy(deep=True)
    unaffected_change.scenes[0].title = "Changed overview"
    with pytest.raises(ValueError, match="unaffected summary scene 1"):
        task.validate(unaffected_change)

    metadata_change = original.model_copy(deep=True)
    metadata_change.scenes[1].title = "Changed recap"
    with pytest.raises(ValueError, match="presentation metadata"):
        task.validate(metadata_change)


@pytest.mark.parametrize(
    "scene_number,error",
    [
        (1, "intro and all three bullets"),
        (2, "attention question and answer"),
    ],
)
def test_summary_runtime_repair_rejects_empty_and_drifted_narration(
    request_factory,
    scene_number,
    error,
):
    request = request_factory(distribution_type="short_form")
    table = responses()
    original = summary_for("short_form")
    task = SummaryRuntimeRepair(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
        original,
        [(scene_number, 9.7, 8.0)],
    )

    empty = original.model_copy(deep=True)
    empty.scenes[scene_number - 1].narration = ""
    with pytest.raises(ValueError, match="empty narration"):
        task.validate(empty)

    drifted = original.model_copy(deep=True)
    drifted.scenes[scene_number - 1].narration = "An unrelated recap not supported by ranked evidence."
    with pytest.raises(ValueError, match=error):
        task.validate(drifted)


def test_summary_runtime_repair_rejects_scene1_missing_supported_narration(
    request_factory,
):
    request = request_factory(distribution_type="short_form")
    table = responses()
    original = summary_for("short_form")
    task = SummaryRuntimeRepair(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
        original,
        [(1, 9.7, 8.0)],
    )

    missing = original.model_copy(deep=True)
    missing.scenes[0].narration = "Only an unrelated overview statement."
    with pytest.raises(ValueError, match="intro and all three bullets"):
        task.validate(missing)


def test_summary_runtime_repair_accepts_scene1_supported_narration(
    request_factory,
):
    request = request_factory(distribution_type="short_form")
    table = responses()
    original = summary_for("short_form")
    task = SummaryRuntimeRepair(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
        original,
        [(1, 9.7, 8.0)],
    )
    repaired = original.model_copy(deep=True)
    repaired.scenes[0].narration = (
        "In summary, there are three important ideas to remember. "
        "Unified customer context improves decisions. "
        "Shared context supports consistent customer decisions. "
        "A trusted profile provides a practical starting point."
    )

    task.validate(repaired)


def test_short_form_summary_accepts_complete_long_recap_caption(request_factory):
    request = request_factory(distribution_type="short_form")
    table = responses()
    plan = summary_for("short_form")
    plan.scenes[1].caption = (
        "Unified customer context combines shared data, helps teams make consistent "
        "customer decisions, and gives them a trusted profile as a practical starting point."
    )
    plan.scenes[1].highlight = plan.scenes[1].caption.rstrip(".")
    plan.scenes[1].narration = f"{plan.scenes[1].intro} {plan.scenes[1].caption}"
    task = SummarySceneGenerator(
        request,
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(plan)
    assert len(plan.scenes[1].caption.split()) > 20


def test_short_form_summary_accepts_complete_long_overview_bullet(request_factory):
    request = request_factory(distribution_type="short_form")
    table = responses()
    takeaways = table[KeyTakeawayResult].model_copy(deep=True)
    takeaways.ideas[0].highlight = (
        "Unified customer context improves decisions while preserving "
        "attribution and every supported detail across the complete source "
        "with clear metrics, dates, units, denominators, uncertainty, and context"
    )
    plan = table[SummaryPlan].model_copy(deep=True)
    plan.scenes[0].caption = "\n".join(
        f"• {idea.highlight}" for idea in takeaways.ideas
    )
    plan.scenes[0].narration = " ".join(
        f"{text.rstrip('.')}." for text in [plan.scenes[0].intro, *(idea.highlight for idea in takeaways.ideas)]
    )
    task = SummarySceneGenerator(
        request,
        Settings(),
        takeaways,
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(plan)
    assert len(takeaways.ideas[0].highlight.split()) > 20


def test_summary_accepts_more_than_twenty_words(request_factory):
    table = responses()
    plan = table[SummaryPlan].model_copy(deep=True)
    twenty_words = " ".join(["meaningful"] * 20)
    plan.scenes[0].intro = twenty_words
    plan.scenes[0].narration = " ".join(
        [f"{twenty_words}.", *(f"{idea.highlight}." for idea in table[KeyTakeawayResult].ideas)]
    )
    task = SummarySceneGenerator(
        request_factory(distribution_type="short_form"),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    task.validate(plan)

    plan.scenes[0].intro = f"{twenty_words} extra"
    plan.scenes[0].narration = " ".join(
        [f"{plan.scenes[0].intro}.", *(f"{idea.highlight}." for idea in table[KeyTakeawayResult].ideas)]
    )
    task.validate(plan)


def test_short_form_summary_uses_canonical_meaningful_takeaway_copy(request_factory):
    request = request_factory(distribution_type="short_form")
    table = responses()
    plan = summary_for("short_form")
    plan.scenes[1].title = "A complete title that preserves the intended meaning"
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


def test_summary_repair_replaces_unsupported_caption_with_complete_synthesis(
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
    assert task._supported_takeaway_ranks(repaired.scenes[1].caption) == {1, 2, 3}
    assert all(
        idea.highlight.rstrip(".") in repaired.scenes[1].caption
        for idea in table[KeyTakeawayResult].ideas
    )
    task.validate(repaired)


def test_summary_repair_preserves_long_recap_question(
    request_factory,
):
    table = responses()
    plan = summary_for("short_form")
    plan.scenes[1].intro = " ".join(["nghiên cứu"] * 22) + "?"
    task = SummarySceneGenerator(
        request_factory(),
        Settings(),
        table[KeyTakeawayResult],
        table[ContentResult],
        table[NarrationPlan],
    )

    original_question = plan.scenes[1].intro
    repaired = task.repair(plan, ValueError("provider changed another field"))

    assert repaired is plan
    assert repaired.scenes[1].intro == original_question
    assert len(repaired.scenes[1].intro.split()) > 20
    assert repaired.scenes[1].narration.startswith(repaired.scenes[1].intro)
    task.validate(repaired)


def test_prompt_runner_repairs_repeated_unsupported_summary_caption(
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
    assert task._supported_takeaway_ranks(result.scenes[1].caption) == {1, 2, 3}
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

    with pytest.raises(ValueError, match="exactly three localized ideas"):
        task.validate(plan)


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
    plan.scenes[1].intro = "Which supported idea matters most?"
    plan.scenes[1].narration = (
        f"{plan.scenes[1].intro} {plan.scenes[1].caption}"
    )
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
    assert plan.scenes[1].intro == "Which supported idea matters most?"
    assert plan.scenes[1].takeaway_rank is None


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

    with pytest.raises(ValueError, match="exactly three localized ideas"):
        task.validate(plan)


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

    with pytest.raises(ValueError, match="attention question and answer"):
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
    assert summary_segments[0].emphasis_words == [
        "Unified customer context improves decisions",
        "Shared context supports consistent customer decisions",
        "A trusted profile provides a practical starting point",
    ]
    assert summary_visuals[0].caption.startswith(
        "In summary, there are three important ideas to remember.\n"
    )
    assert summary_visuals[1].highlight == (
        "How do unified context and a trusted profile improve customer decisions?"
    )
    assert summary_visuals[1].caption == (
        "Unified context and a trusted profile connect customer data to more "
        "consistent decisions."
    )
    assert summary_segments[1].narration == (
        "How do unified context and a trusted profile improve customer decisions? "
        "Unified context and a trusted profile connect customer data to more "
        "consistent decisions."
    )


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
