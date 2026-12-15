"""LangGraph workflow for one job.

State holds only the job ID and the finished node names; every output lives in the artifact store.
A node whose output already exists does nothing, so retries never pay for the same work twice.
"""
from __future__ import annotations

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
from .models import ContentResult, ImageAsset, NarrationPlan, SegmentAudio, SentenceClip, VisionResult, VisualPlan
from .prompts import ContentPrompt, NarrationPrompt, PromptRunner, PromptTask, VisionPrompt, VisualPlanPrompt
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
        "write_narration": "narration_plan.json",
        "plan_visuals": "visual_plan.json",
        "create_audio": "audio/narration.json",
        "render_scenes": "render/complete.json",
        "assemble": "result.json",
    }
    PHASE_LABELS = {
        "analyze_images": "Analyze source images",
        "enrich_content": "Enrich content",
        "write_narration": "Write narration",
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

    def done(self, node: str) -> bool:
        if not self.store.exists(self.key(self.ARTIFACTS[node])):
            return False
        if node == "create_audio":
            return all(self.store.exists(self.key(path)) for path in (
                "audio/narration_full.wav",
                "audio/narration_full.mp3",
            ))
        if node == "render_scenes":
            marker = self.store.get_json(self.key(self.ARTIFACTS[node]))
            scenes = marker.get("scenes")
            return bool(scenes) and all(self.store.exists(key) for key in scenes)
        if node == "assemble":
            result = self.store.get_json(self.key(self.ARTIFACTS[node]))
            return all(self.store.exists(result.get(key, "")) for key in ("video", "voiceover"))
        return True

    @contextmanager
    def workdir(self) -> Generator[Path, None, None]:
        with tempfile.TemporaryDirectory(prefix="video-") as tmp:  # scratch only
            yield Path(tmp)

    def images(self, work: Path) -> list[ImageAsset]:
        source = work / "inputs"
        source.mkdir()
        for item in self.spec.images:
            self.store.get_file(self.key(f"inputs/images/{item.name}"), source / item.name)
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
            self.ask("analyze_images", VisionPrompt(self.spec, self.settings, self.images(work)))

    def enrich_content(self) -> None:
        vision = self.load("analyze_images", VisionResult)
        self.ask("enrich_content", ContentPrompt(self.spec, self.settings, vision))

    def write_narration(self) -> None:
        content = self.load("enrich_content", ContentResult)
        self.ask("write_narration", NarrationPrompt(self.spec, self.settings, content))

    def plan_visuals(self) -> None:
        with self.workdir() as work:
            self.ask("plan_visuals", VisualPlanPrompt(
                self.spec, self.settings, self.load("write_narration", NarrationPlan),
                self.load("analyze_images", VisionResult), self.images(work)))

    def create_audio(self) -> None:
        plan = self.load("write_narration", NarrationPlan)
        speech = CachingTTS(self.speech, self.store)  # each sentence is persisted as soon as it returns
        with self.workdir() as work:
            narration = NarrationBuilder(speech, self.settings).build(plan, self.spec, work)
            mp3 = work / "narration_full.mp3"
            self.ffmpeg.run(
                ["-i", str(narration.path), "-c:a", "libmp3lame", "-b:a", "192k", str(mp3)],
                label=f"{self.spec.job_id}: encode narration MP3",
            )
            self.store.put_file(self.key("audio/narration_full.wav"), narration.path)
            self.store.put_file(self.key("audio/narration_full.mp3"), mp3)
        self.store.put_json(self.key(self.ARTIFACTS["create_audio"]), {
            "duration": narration.duration,
            "segments": [{"segment_id": s.segment_id, "start": s.start, "duration": s.duration,
                          "emphasis_words": list(s.emphasis_words),
                          "sentences": [{"text": c.text, "start": c.start, "duration": c.duration}
                                        for c in s.sentences]} for s in narration.segments]})

    def narration(self, wav: Path) -> Narration:
        data = self.store.get_json(self.key(self.ARTIFACTS["create_audio"]))
        segments = tuple(SegmentAudio(
            s["segment_id"], wav, s["start"], s["duration"],
            tuple(SentenceClip(**c) for c in s["sentences"]), tuple(s["emphasis_words"]))
            for s in data["segments"])
        return Narration(segments, wav, data["duration"])

    def render_scenes(self) -> None:
        s = self.settings
        plan = self.load("plan_visuals", VisualPlan)
        narration = self.narration(Path("unused.wav"))
        scenes = {x.segment_id: x for x in plan.scenes}
        composer = FrameComposer(s, FontProvider(self.spec.language, s.card_font_path))
        renderer = SceneRenderer(s, composer, self.ffmpeg, self.spec.source_metadata)
        keys = []
        with self.workdir() as work:
            images = self.images(work)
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
                music = self.store.get_file(self.key(f"inputs/music/{name}"), work / "music" / name)
            subtitles = AssSubtitleWriter(s).write(narration.segments, work / "subtitles.ass")
            video = VideoAssembler(s, self.ffmpeg).assemble(
                scenes, subtitles, wav, narration.duration, work / "video.mp4", music)
            actual = self.ffmpeg.duration(video)
            if abs(actual - narration.duration) > 0.25:
                log.warning("A/V duration delta %.3fs", actual - narration.duration)
            self.store.put_file(self.key("video.mp4"), video)
            self.store.put_file(self.key("subtitles.ass"), subtitles)
        usage = [u for k in self.store.list(self.key("usage/")) for u in self.store.get_json(k)]
        self.store.put_json(self.key("usage.json"), usage)
        self.store.put_json(self.key(self.ARTIFACTS["assemble"]), {
            "video": self.key("video.mp4"), "voiceover": self.key("audio/narration_full.mp3"),
            "segments": len(narration.segments), "duration": narration.duration,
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
            return {"done": [name]}
        return node

    def build_graph(self, checkpointer=None):
        graph = StateGraph(State)
        names = list(self.ARTIFACTS)
        for name in names:
            graph.add_node(name, self._node(name))
        for a, b in zip([START, *names], [*names, END]):
            graph.add_edge(a, b)
        return graph.compile(checkpointer=checkpointer)

    def run(self, checkpointer) -> dict:
        """Start, or resume from the last checkpoint of this job."""
        log.info("%s: processing started (topic=%r, language=%s)",
                 self.spec.job_id, self.spec.topic, self.spec.language)
        graph = self.build_graph(checkpointer)
        config: RunnableConfig = {"configurable": {"thread_id": self.spec.job_id}}
        snapshot = graph.get_state(config)
        finished = snapshot.values.get("done", [])
        resume = bool(snapshot.next) and all(self.done(n) for n in finished)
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
