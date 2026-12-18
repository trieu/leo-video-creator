"""LangGraph workflow for one job.

State holds only the job ID and the finished node names; every output lives in the artifact store.
Nodes skip only when their dependency and output fingerprints still match.
"""
from __future__ import annotations

import hashlib
import json
import logging
import operator
import tempfile
import time
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from typing_extensions import TypedDict

from storage import ArtifactStore

from .ai import CachingTTS, LLMProvider, TTSProvider
from .assembler import VideoAssembler
from .audio import Narration, NarrationBuilder
from .config import Settings
from .jobs import JobSpec
from .media import FFmpeg
from .models import (
    ContentResult,
    ImageAsset,
    ImageContentType,
    KeyTakeawayResult,
    NarrationPlan,
    SegmentAudio,
    SentenceClip,
    SummaryPlan,
    VisionResult,
    VisualPlan,
    summary_narration_plan,
)
from .prompts import (
    ContentPrompt,
    ContentVerificationPrompt,
    KeyTakeawayExtractor,
    NarrationPrompt,
    PromptRunner,
    PromptTask,
    SummaryRuntimeRepair,
    SummarySceneGenerator,
    VisionPrompt,
    VisualPlanPrompt,
)
from .subtitles import AssSubtitleWriter
from .visuals import FontProvider, FrameComposer, ImageLibrary, SceneRenderer

log = logging.getLogger(__name__)


class State(TypedDict, total=False):
    """LangGraph state for one video job."""
    job_id: str
    done: Annotated[list[str], operator.add]


class VideoPipeline:
    """Coordinates persisted, resumable video generation stages."""
    # node name -> artifact that proves it finished (always written last by the node)
    ARTIFACTS = {
        "analyze_images": "vision.json",
        "enrich_content": "content.json",
        "verify_content": "verified_content.json",
        "write_narration": "narration_plan.json",
        "extract_takeaways": "takeaways.json",
        "generate_summary": "summary_plan.json",
        "plan_visuals": "visual_plan.json",
        "create_audio": "audio/narration.json",
        "render_scenes": "render/complete.json",
        "assemble": "result.json",
    }
    PHASE_LABELS = {
        "analyze_images": "Analyze source images",
        "enrich_content": "Enrich content",
        "verify_content": "Verify content evidence",
        "write_narration": "Write narration",
        "extract_takeaways": "Extract key takeaways",
        "generate_summary": "Generate summary scenes",
        "plan_visuals": "Plan visuals",
        "create_audio": "Create narration audio",
        "render_scenes": "Render scenes",
        "assemble": "Assemble final video",
    }

    def __init__(self, spec: JobSpec, settings: Settings, llm: LLMProvider, speech: TTSProvider,
                 store: ArtifactStore, ffmpeg: FFmpeg | None = None):
        self.spec, self.settings, self.llm, self.speech = spec, settings, llm, speech
        self.store, self.ffmpeg = store, ffmpeg or FFmpeg(
            max_workers=settings.render_workers,
            cpu_limit=settings.render_cpu_threads,
        )

    def key(self, name: str) -> str:
        return f"jobs/{self.spec.job_id}/{name}"

    def receipt_key(self, node: str) -> str:
        return self.key(f"stages/{node}.json")

    def dependency_keys(self, node: str) -> list[str]:
        names = {
            "analyze_images": [
                *(f"inputs/images/{item.name}" for item in self.spec.images),
            ],
            "enrich_content": ["vision.json"],
            "verify_content": ["content.json", "vision.json"],
            "write_narration": ["verified_content.json", "vision.json"],
            "extract_takeaways": [
                "verified_content.json",
                "vision.json",
                "narration_plan.json",
            ],
            "generate_summary": [
                "verified_content.json",
                "narration_plan.json",
                "takeaways.json",
            ],
            "plan_visuals": [
                "narration_plan.json",
                "vision.json",
                *(f"inputs/images/{item.name}" for item in self.spec.images),
            ],
            "create_audio": ["narration_plan.json", "summary_plan.json"],
            "render_scenes": [
                "visual_plan.json",
                "summary_plan.json",
                "audio/narration.json",
            ],
            "assemble": [
                "render/complete.json",
                "audio/narration.json",
                "audio/narration_full.wav",
                "audio/narration_full.mp3",
                *(["inputs/music/" + self.spec.music.name] if self.spec.music else []),
            ],
        }
        return [self.key(name) for name in names[node]]

    def fingerprints(self, keys: list[str]) -> dict[str, str]:
        return {key: self.store.sha256(key) for key in keys}

    def spec_fingerprint(self) -> str:
        payload = self.spec.model_dump(mode="json")
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()

    def output_keys(self, node: str) -> list[str]:
        marker = self.key(self.ARTIFACTS[node])
        if node == "create_audio":
            return [marker, self.key("audio/narration_full.wav"), self.key("audio/narration_full.mp3")]
        if node == "render_scenes":
            try:
                scenes = self.store.get_json(marker).get("scenes", []) if self.store.exists(marker) else []
            except (OSError, ValueError, TypeError):
                scenes = self.store.list(self.key("render/visual_"))
            return [marker, *scenes]
        if node == "assemble":
            return [marker, self.key("video.mp4"), self.key("subtitles.ass"), self.key("usage.json")]
        return [marker]

    def record_complete(self, node: str) -> None:
        self.store.put_json(self.receipt_key(node), {
            "spec": self.spec_fingerprint(),
            "dependencies": self.fingerprints(self.dependency_keys(node)),
            "outputs": self.fingerprints(self.output_keys(node)),
        })

    def receipts_match(self, node: str) -> bool:
        receipt_key = self.receipt_key(node)
        if not self.store.exists(receipt_key):
            return False
        receipt = self.store.get_json(receipt_key)
        expected_dependencies = self.dependency_keys(node)
        expected_outputs = receipt.get("outputs", {})
        return (
            receipt.get("spec") == self.spec_fingerprint()
            and receipt.get("dependencies") == self.fingerprints(expected_dependencies)
            and set(expected_outputs) == set(self.output_keys(node))
            and all(self.store.exists(key) for key in expected_outputs)
            and all(self.store.sha256(key) == digest
                    for key, digest in expected_outputs.items())
        )

    def invalidate(self, node: str) -> None:
        receipt_key = self.receipt_key(node)
        for key in self.output_keys(node):
            self.store.delete(key)
        self.store.delete(receipt_key)

    def done(self, node: str) -> bool:
        try:
            if not self.receipts_match(node):
                return False
            if node == "analyze_images":
                return all(
                    self.store.sha256(self.key(f"inputs/images/{item.name}")) == item.sha256
                    for item in self.spec.images
                )
        except (FileNotFoundError, ValueError, TypeError, KeyError):
            return False
        return True

    @contextmanager
    def workdir(self) -> Generator[Path, None, None]:
        with tempfile.TemporaryDirectory(prefix="video-") as tmp:  # scratch only
            yield Path(tmp)

    def images(self, work: Path) -> list[ImageAsset]:
        source = work / "inputs"
        source.mkdir()
        for item in self.spec.images:
            key = self.key(f"inputs/images/{item.name}")
            if self.store.sha256(key) != item.sha256:
                raise RuntimeError(f"Stored input does not match job specification: {item.name}")
            self.store.get_file(key, source / item.name)
        return ImageLibrary(self.settings).load(source, work / "preprocessed")

    def load(self, node: str, schema):
        return schema.model_validate(self.store.get_json(self.key(self.ARTIFACTS[node])))

    def ask(self, node: str, task: PromptTask) -> None:
        usage: list[dict] = []
        try:
            result = PromptRunner(self.llm, usage).run(task)
        finally:  # billed calls are recorded even when the node fails
            if usage:
                self.store.put_json(self.key(f"usage/{node}-{uuid.uuid4().hex}.json"), usage)
        self.store.put_json(self.key(self.ARTIFACTS[node]), result.model_dump(mode="json"))
        log.info("%s: %s: artifact ready", self.spec.job_id, self.PHASE_LABELS.get(node, node))

    def analyze_images(self) -> None:
        with self.workdir() as work:
            assets = self.images(work)
            if not assets:
                self.ask("analyze_images", VisionPrompt(self.spec, self.settings, assets))
                return

            usage: list[dict] = []
            results: list[VisionResult] = []
            try:
                for asset in assets:
                    task = VisionPrompt(self.spec, self.settings, [asset])
                    results.append(PromptRunner(self.llm, usage).run(task))
            finally:
                if usage:
                    self.store.put_json(
                        self.key(f"usage/analyze_images-{uuid.uuid4().hex}.json"),
                        usage,
                    )

            result = VisionResult(
                image_facts=[
                    fact
                    for vision in sorted(results, key=lambda item: item.image_facts[0].i)
                    for fact in vision.image_facts
                ],
                overall_visual_context=" ".join(
                    vision.overall_visual_context.strip()
                    for vision in results
                    if vision.overall_visual_context.strip()
                ),
            )
            self.store.put_json(
                self.key(self.ARTIFACTS["analyze_images"]),
                result.model_dump(mode="json"),
            )
            log.info(
                "%s: %s: artifact ready",
                self.spec.job_id,
                self.PHASE_LABELS["analyze_images"],
            )

    def enrich_content(self) -> None:
        vision = self.load("analyze_images", VisionResult)
        self.ask("enrich_content", ContentPrompt(self.spec, self.settings, vision))

    def verify_content(self) -> None:
        self.ask("verify_content", ContentVerificationPrompt(
            self.spec,
            self.settings,
            self.load("enrich_content", ContentResult),
            self.load("analyze_images", VisionResult),
        ))

    def write_narration(self) -> None:
        content = self.load("verify_content", ContentResult)
        vision = self.load("analyze_images", VisionResult)
        self.ask("write_narration", NarrationPrompt(self.spec, self.settings, content, vision))

    def extract_takeaways(self) -> None:
        self.ask("extract_takeaways", KeyTakeawayExtractor(
            self.spec,
            self.settings,
            self.load("verify_content", ContentResult),
            self.load("analyze_images", VisionResult),
            self.load("write_narration", NarrationPlan),
        ))

    def generate_summary(self) -> None:
        self.ask("generate_summary", SummarySceneGenerator(
            self.spec,
            self.settings,
            self.load("extract_takeaways", KeyTakeawayResult),
            self.load("verify_content", ContentResult),
            self.load("write_narration", NarrationPlan),
        ))

    def plan_visuals(self) -> None:
        with self.workdir() as work:
            self.ask("plan_visuals", VisualPlanPrompt(
                self.spec, self.settings, self.load("write_narration", NarrationPlan),
                self.load("analyze_images", VisionResult), self.images(work)))

    def presentation_plans(self) -> tuple[NarrationPlan, VisualPlan]:
        """Merge the independent summary immediately before the separate closing renderer."""
        editorial = self.load("write_narration", NarrationPlan)
        summary = self.load("generate_summary", SummaryPlan)
        combined, _, summary_visuals = summary_narration_plan(editorial, summary)
        main_visuals = self.load("plan_visuals", VisualPlan)
        return combined, VisualPlan(
            style=main_visuals.style,
            scenes=[*main_visuals.scenes, *summary_visuals],
        )

    def create_audio(self) -> None:
        editorial = self.load("write_narration", NarrationPlan)
        summary = self.load("generate_summary", SummaryPlan)
        speech = CachingTTS(self.speech, self.store)  # each sentence is persisted as soon as it returns
        first_summary_id = len(editorial.segments) + 1
        maximum = 22.0 if self.spec.distribution_type == "long_form" else 8.0
        repaired = False
        while True:
            plan, _, _ = summary_narration_plan(editorial, summary)
            with self.workdir() as work:
                narration = NarrationBuilder(speech, self.settings).build(plan, self.spec, work)
                conflicts = [
                    (
                        segment.segment_id - first_summary_id + 1,
                        segment.duration,
                        maximum,
                    )
                    for segment in narration.segments
                    if self.spec.summary_enabled
                    and segment.segment_id >= first_summary_id
                    and segment.duration > maximum
                ]
                if conflicts and not repaired:
                    summary = self._repair_summary_runtime(
                        summary,
                        editorial,
                        conflicts,
                    )
                    repaired = True
                    continue
                if conflicts:
                    scene_number, duration, limit = conflicts[0]
                    raise RuntimeError(
                        f"{self.spec.distribution_type} summary runtime conflict: scene "
                        f"{scene_number} rendered for {duration:.1f}s after runtime repair, "
                        f"exceeding the {limit:g}s readability limit"
                    )

                mp3 = work / "narration_full.mp3"
                self.ffmpeg.run(
                    ["-i", str(narration.path), "-c:a", "libmp3lame", "-b:a", "192k", str(mp3)],
                    label=f"{self.spec.job_id}: encode narration MP3",
                )
                self.ffmpeg.validate_audio(mp3, narration.duration)
                self.store.put_file(self.key("audio/narration_full.wav"), narration.path)
                self.store.put_file(self.key("audio/narration_full.mp3"), mp3)
                break
        self.store.put_json(self.key(self.ARTIFACTS["create_audio"]), {
            "duration": narration.duration,
            "segments": [{"segment_id": s.segment_id, "start": s.start, "duration": s.duration,
                          "emphasis_words": list(s.emphasis_words),
                          "sentences": [{"text": c.text, "start": c.start, "duration": c.duration}
                                        for c in s.sentences]} for s in narration.segments]})

    def _repair_summary_runtime(
        self,
        summary: SummaryPlan,
        editorial: NarrationPlan,
        conflicts: list[tuple[int, float, float]],
    ) -> SummaryPlan:
        task = SummaryRuntimeRepair(
            self.spec,
            self.settings,
            self.load("extract_takeaways", KeyTakeawayResult),
            self.load("verify_content", ContentResult),
            editorial,
            summary,
            conflicts,
        )
        usage: list[dict] = []
        try:
            repaired = PromptRunner(self.llm, usage).run(task)
        finally:
            if usage:
                self.store.put_json(
                    self.key(f"usage/summary_runtime_repair-{uuid.uuid4().hex}.json"),
                    usage,
                )
        self.store.put_json(
            self.key(self.ARTIFACTS["generate_summary"]),
            repaired.model_dump(mode="json"),
        )
        self.record_complete("generate_summary")
        log.warning(
            "%s: summary narration repaired after runtime conflicts: %s",
            self.spec.job_id,
            ", ".join(f"scene {scene}" for scene, _, _ in conflicts),
        )
        return repaired

    def narration(self, wav: Path) -> Narration:
        data = self.store.get_json(self.key(self.ARTIFACTS["create_audio"]))
        segments = tuple(SegmentAudio(
            s["segment_id"], wav, s["start"], s["duration"],
            tuple(SentenceClip(**c) for c in s["sentences"]), tuple(s["emphasis_words"]))
            for s in data["segments"])
        return Narration(segments, wav, data["duration"])

    def render_scenes(self) -> None:
        s = self.settings
        _, plan = self.presentation_plans()
        narration = self.narration(Path("unused.wav"))
        scenes = {x.segment_id: x for x in plan.scenes}
        composer = FrameComposer(s, FontProvider(self.spec.language, s.card_font_path))
        renderer = SceneRenderer(s, composer, self.ffmpeg, self.spec.source_metadata)
        keys = []
        with self.workdir() as work:
            images = self.images(work)
            vision = self.load("analyze_images", VisionResult)
            classifications: dict[int, ImageContentType] = {
                fact.i: fact.content_type
                for fact in vision.image_facts
            }
            images = [
                ImageAsset(
                    image.index,
                    image.name,
                    image.path,
                    image.api_path,
                    image.width,
                    image.height,
                    classifications.get(image.index, "infographic"),
                )
                for image in images
            ]
            render_jobs = []
            for i, segment in enumerate(narration.segments, 1):
                keys.append(self.key(f"render/visual_{i:03d}.mp4"))
                if self.store.exists(keys[-1]):
                    log.info("%s: scene %d/%d already rendered", self.spec.job_id, i, len(narration.segments))
                    continue
                log.info("%s: rendering scene %d/%d", self.spec.job_id, i, len(narration.segments))
                render_key = keys[-1]

                def render_scene(*, index=i, planned=segment, key=render_key):
                    path = renderer.render(
                        scenes[planned.segment_id],
                        images,
                        planned.frame_count(s.fps),
                        index,
                        work,
                    )
                    self.store.put_file(key, path)
                    return key

                render_jobs.append(render_scene)
            self.ffmpeg.map_concurrent(render_jobs, f"{self.spec.job_id}: scene rendering")
            closing_index = len(narration.segments) + 1
            closing_meta_key = self.key("render/closing.json")
            if self.store.exists(closing_meta_key):
                generated_at = datetime.fromisoformat(self.store.get_json(closing_meta_key)["generated_at"])
            else:
                generated_at = datetime.now(timezone.utc)  # noqa: UP017 - Python 3.10 support
                self.store.put_json(closing_meta_key, {"generated_at": generated_at.isoformat()})
            closing_key = self.key(f"render/visual_{closing_index:03d}.mp4")
            keys.append(closing_key)
            if self.store.exists(closing_key):
                log.info("%s: closing scene already rendered", self.spec.job_id)
            else:
                log.info("%s: rendering closing scene %d with CTA", self.spec.job_id, closing_index)
                spoken_frames = sum(segment.frame_count(s.fps) for segment in narration.segments)
                closing_frames = max(1, round(narration.duration * s.fps) - spoken_frames)
                closing = renderer.render_closing(
                    closing_frames,
                    generated_at,
                    closing_index,
                    work,
                )
                self.store.put_file(closing_key, closing)
        self.store.put_json(self.key(self.ARTIFACTS["render_scenes"]), {"scenes": keys})

    def assemble(self) -> None:
        s = self.settings
        with self.workdir() as work:
            (work / "render").mkdir()
            wav = self.store.get_file(self.key("audio/narration_full.wav"), work / "narration_full.wav")
            narration = self.narration(wav)
            listed = self.store.get_json(self.key(self.ARTIFACTS["render_scenes"]))["scenes"]
            scenes = [self.store.get_file(k, work / "render" / Path(k).name) for k in listed]
            music = None
            if self.spec.music:
                name = self.spec.music.name
                music_key = self.key(f"inputs/music/{name}")
                if self.store.sha256(music_key) != self.spec.music.sha256:
                    raise RuntimeError(f"Stored music does not match job specification: {name}")
                music = self.store.get_file(music_key, work / "music" / name)
            subtitles = AssSubtitleWriter(s).write(narration.segments, work / "subtitles.ass")
            video = VideoAssembler(s, self.ffmpeg).assemble(
                scenes, subtitles, wav, narration.duration, work / "video.mp4", music)
            actual = self.ffmpeg.validate_video(video, narration.duration)
            self.store.put_file(self.key("video.mp4"), video)
            self.store.put_file(self.key("subtitles.ass"), subtitles)
        usage = [u for k in self.store.list(self.key("usage/")) for u in self.store.get_json(k)]
        self.store.put_json(self.key("usage.json"), usage)
        editorial = self.load("write_narration", NarrationPlan)
        summary = self.load("generate_summary", SummaryPlan)
        editorial_segments = len(editorial.segments)
        summary_segments = len(summary.scenes)
        self.store.put_json(self.key(self.ARTIFACTS["assemble"]), {
            "video": self.key("video.mp4"), "voiceover": self.key("audio/narration_full.mp3"),
            "segments": len(narration.segments),
            "editorial_segments": editorial_segments,
            "editorial_content_segments": max(0, editorial_segments - 1),
            "summary_segments": summary_segments,
            "opening_scenes": 1,
            "closing_scenes": 1,
            "rendered_scenes": editorial_segments + summary_segments + 1,
            "duration": narration.duration,
            "av_delta_seconds": actual - narration.duration})

    def _node(self, name: str):
        def node(state: State) -> State:
            del state
            index = list(self.ARTIFACTS).index(name) + 1
            total = len(self.ARTIFACTS)
            label = self.PHASE_LABELS[name]
            if self.done(name):
                log.info("%s: [%d/%d] %s skipped (artifact exists)", self.spec.job_id, index, total, label)
            else:
                if self.receipt_is_invalid(name):
                    log.info("%s: invalidating stale or corrupt %s artifacts", self.spec.job_id, name)
                    self.invalidate(name)
                log.info("%s: [%d/%d] %s started", self.spec.job_id, index, total, label)
                started = time.monotonic()
                try:
                    getattr(self, name)()
                except Exception:
                    elapsed = time.monotonic() - started
                    log.exception("%s: [%d/%d] %s failed after %.1fs",
                                  self.spec.job_id, index, total, label, elapsed)
                    raise
                elapsed = time.monotonic() - started
                log.info("%s: [%d/%d] %s completed in %.1fs",
                         self.spec.job_id, index, total, label, elapsed)
                self.record_complete(name)
            return {"done": [name]}
        return node

    def receipt_is_invalid(self, node: str) -> bool:
        receipt = self.receipt_key(node)
        marker = self.key(self.ARTIFACTS[node])
        return self.store.exists(receipt) or self.store.exists(marker)

    def build_graph(self, checkpointer=None):
        graph = StateGraph(State)
        names = list(self.ARTIFACTS)
        for name in names:
            graph.add_node(name, self._node(name))
        for a, b in zip([START, *names], [*names, END]):
            graph.add_edge(a, b)
        return graph.compile(checkpointer=checkpointer)

    def _can_resume(self, next_nodes: tuple[str, ...], finished: list[str]) -> bool:
        if not next_nodes or not all(self.done(node) for node in finished):
            return False
        names = list(self.ARTIFACTS)
        next_node = next_nodes[0]
        if next_node not in names:
            return False
        return all(node in finished for node in names[:names.index(next_node)])

    def run(self, checkpointer) -> dict:
        """Start, or resume from the last checkpoint of this job."""
        log.info("%s: processing started (topic=%r, language=%s)",
                 self.spec.job_id, self.spec.topic, self.spec.language)
        graph = self.build_graph(checkpointer)
        config: RunnableConfig = {"configurable": {"thread_id": self.spec.job_id}}
        snapshot = graph.get_state(config)
        finished = snapshot.values.get("done", [])
        resume = self._can_resume(tuple(snapshot.next), finished)
        log.info("%s: resume=%s, recorded phases=%d",
                 self.spec.job_id, resume, len(finished))
        if snapshot.values and not resume:  # finished or stale thread: artifacts still prevent rework
            checkpointer.delete_thread(self.spec.job_id)
        # "sync": the checkpoint is on disk before the next node starts.
        started = time.monotonic()
        try:
            graph.invoke(None if resume else {"job_id": self.spec.job_id}, config, durability="sync")
            result = self.store.get_json(self.key(self.ARTIFACTS["assemble"]))
        except Exception:
            log.exception("%s: processing failed after %.1fs",
                          self.spec.job_id, time.monotonic() - started)
            raise
        log.info("%s: processing completed in %.1fs (duration=%.1fs, segments=%d)",
                 self.spec.job_id, time.monotonic() - started,
                 result.get("duration", 0), result.get("segments", 0))
        return result
