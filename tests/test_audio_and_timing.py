import threading
from pathlib import Path

import pytest
from conftest import FakeTTS, responses, wav_bytes

from leo_video_pipeline.audio import NarrationBuilder, Pcm
from leo_video_pipeline.config import Settings
from leo_video_pipeline.models import NarrationPlan, SegmentAudio


def test_timeline_is_contiguous_and_sample_accurate(tmp_path, request_factory):
    settings = Settings(sentence_pause=0.1, scene_tail=0.2, min_scene=2.0)
    narration = NarrationBuilder(FakeTTS(0.5), settings).build(
        responses()[NarrationPlan], request_factory(content_type="creative_ad"), tmp_path / "a")
    first, second = narration.segments[:2]
    assert first.duration == pytest.approx(5.0)          # opening-scene floor
    assert second.duration == pytest.approx(2.0)         # padded to MIN_SCENE_SECONDS
    assert first.sentences[1].start == pytest.approx(0.6)
    assert second.start == pytest.approx(first.end)
    assert Pcm.from_wav(narration.path.read_bytes()).duration == pytest.approx(narration.duration)


def test_narration_model_rejects_non_positive_duration():
    segment = responses()[NarrationPlan].segments[0].model_dump()
    segment["duration"] = 0

    with pytest.raises(ValueError, match="greater than zero"):
        type(responses()[NarrationPlan].segments[0]).model_validate(segment)


@pytest.mark.parametrize("content_type", [
    "learning", "creative_ad", "business_report", "book_summary",
    "promotional", "documentary", "news_analysis",
])
def test_opening_scene_lasts_at_least_five_seconds(tmp_path, request_factory, content_type):
    narration = NarrationBuilder(FakeTTS(0.05), Settings()).build(
        responses()[NarrationPlan], request_factory(content_type=content_type), tmp_path / "audio"
    )

    assert narration.segments[0].duration >= 5.0


def test_duplicate_sentences_are_synthesized_once(tmp_path, request_factory):
    tts = FakeTTS(0.05)
    NarrationBuilder(tts, Settings()).build(
        responses()[NarrationPlan], request_factory(), tmp_path / "audio"
    )
    unique = {
        sentence
        for segment in responses()[NarrationPlan].segments
        for sentence in (
            "Customer three sixty unifies data.",
            f"This is part {('one', 'two', 'three')[segment.segment_id - 1]}.",
        )
    }
    assert set(tts.calls) == unique and len(tts.calls) == len(unique)


def test_openrouter_tts_synthesizes_sentences_sequentially(
    tmp_path, request_factory, monkeypatch
):
    tts = FakeTTS(0.01)
    tts.name = "openrouter"
    active = 0
    maximum_active = 0
    lock = threading.Lock()
    original = tts.synthesize

    def synthesize(*args, **kwargs):
        nonlocal active, maximum_active
        with lock:
            active += 1
            maximum_active = max(maximum_active, active)
        try:
            return original(*args, **kwargs)
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(tts, "synthesize", synthesize)

    NarrationBuilder(tts, Settings(tts_concurrency=8)).build(
        responses()[NarrationPlan],
        request_factory(),
        tmp_path / "audio",
    )

    assert maximum_active == 1


def test_frame_rounding_does_not_accumulate():
    segments = [SegmentAudio(i, Path("x"), i * 3.0166, 3.0166, ()) for i in range(100)]
    frames = sum(s.frame_count(30) for s in segments)
    assert abs(frames / 30 - 301.66) <= 1 / 30


def test_silence_padding_does_not_add_a_frame_at_exact_second_boundary():
    track = Pcm(bytes(round(7.8 * 24000) * 2), 24000)

    padded = track + track.silence(8.0 - track.duration)

    assert padded.duration == 8.0


def test_subframe_closing_scene_has_one_frame(tmp_path, request_factory):
    settings = Settings(final_scene_seconds=0.001, fps=30)
    narration = NarrationBuilder(FakeTTS(0.01), settings).build(
        responses()[NarrationPlan], request_factory(), tmp_path
    )

    assert narration.duration * settings.fps >= (
        round(sum(s.duration for s in narration.segments) * settings.fps) + 1
    )


def test_mismatched_audio_formats_are_rejected():
    with pytest.raises(ValueError, match="format mismatch"):
        Pcm.from_wav(wav_bytes(0.1, 24000)) + Pcm.from_wav(wav_bytes(0.1, 16000))


def test_invalid_wav_has_clear_domain_error():
    with pytest.raises(ValueError, match="Invalid WAV audio"):
        Pcm.from_wav(b"not-a-wave-file")


def test_pcm_rejects_incomplete_frames():
    with pytest.raises(ValueError, match="complete frames"):
        Pcm(data=b"\x00", rate=24000)


def test_narration_language_must_match_job_language(tmp_path, request_factory):
    plan = responses()[NarrationPlan].model_copy(update={"language": "vi"})
    with pytest.raises(ValueError, match="does not match job language"):
        NarrationBuilder(FakeTTS(0.5), Settings()).build(plan, request_factory(language="en"), tmp_path / "a")


def test_vietnamese_audio_localizes_numbers_before_tts(tmp_path, request_factory):
    tts = FakeTTS(0.01)
    plan = responses()[NarrationPlan].model_copy(deep=True, update={"language": "vi"})
    for segment in plan.segments:
        segment.narration = "Nội dung được viết hoàn toàn bằng tiếng Việt."
    plan.segments[0].narration = "Con số 100 thể hiện mức tăng 25%."

    NarrationBuilder(tts, Settings()).build(
        plan, request_factory(language="vi"), tmp_path / "audio"
    )

    assert tts.calls[0] == "Con số một trăm thể hiện mức tăng hai mươi lăm phần trăm."
    assert all("100" not in text and "25%" not in text for text in tts.calls)


def test_vietnamese_audio_rejects_untranslated_english(tmp_path, request_factory):
    plan = responses()[NarrationPlan].model_copy(deep=True, update={"language": "vi"})
    for segment in plan.segments:
        segment.narration = "Nội dung này được viết bằng tiếng Việt."
    plan.segments[0].narration = "The image shows a customer data platform."

    with pytest.raises(ValueError, match="source-language sentence"):
        NarrationBuilder(FakeTTS(0.01), Settings()).build(
            plan, request_factory(language="vi"), tmp_path / "audio"
        )


def test_audio_rejects_provider_returning_prompt_as_speech(tmp_path, request_factory):
    plan = responses()[NarrationPlan].model_copy(deep=True)
    plan.segments = plan.segments[:1]
    plan.segments[0].narration = "This is a short sentence."

    with pytest.raises(ValueError, match="implausibly long"):
        NarrationBuilder(FakeTTS(45), Settings()).build(
            plan, request_factory(), tmp_path / "audio"
        )
