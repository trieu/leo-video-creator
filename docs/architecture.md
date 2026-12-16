# Architecture

[Back to README](../README.md)

LEO Video Creator is an audio-first pipeline. It develops narration before scene visuals, then
generates speech, renders scenes, creates subtitles, and assembles the final MP4.

## Application boundary

The CLI, JSON metadata, and Python/FastAPI adapters all resolve into a validated
`VideoJobRequest`, which is submitted through `VideoCreator` and executed by `VideoService`.

```mermaid
flowchart TD
    A["Request<br/>CLI, JSON, Python, or FastAPI"] --> B["VideoJobRequest"]
    B --> C["VideoCreator"]
    C --> D["VideoService"]
    D --> E["JobSpec"]
    E --> F["VideoPipeline"]
    F --> G["MP4 + narration MP3"]
```

| Layer | Responsibility |
|---|---|
| Request adapters | Resolve CLI/JSON input or Python/FastAPI uploads. |
| `VideoCreator` | Public submit, execute, run, and deliver operations. |
| `VideoService` | Job identity, input persistence, locking, lifecycle, and result validation. |
| `VideoPipeline` | Ordered LangGraph stages and artifact integrity receipts. |
| Stores and adapters | State/checkpoint databases, local artifacts, AI providers, and FFmpeg. |

The shell entry points converge on `video_pipeline.cli:main`. Python applications use
`VideoCreator` from `leo_video_creator` or `video_pipeline.core_api`.
`video_pipeline.runtime.open_service` composes the CLI runtime, while `open_creator` composes the
Python runtime with explicit storage and artifact options.

## Job identity

`VideoService.submit` hashes the complete `JobSpec` into a deterministic job ID. The identity
includes input file hashes, topic, language, content and distribution types, voice, source
metadata, generation settings, revision, and pipeline version.

Identical requests reuse existing jobs. A failed job can be requeued, while a revision or pipeline
version change produces a distinct identity and fresh outputs.

## Pipeline stages

```mermaid
flowchart LR
    Vision["1. analyze_images<br/>vision.json"]
    Content["2. enrich_content<br/>content.json"]
    Narration["3. write_narration<br/>narration_plan.json"]
    Visuals["4. plan_visuals<br/>visual_plan.json"]
    Audio["5. create_audio<br/>WAV, MP3, timing"]
    Render["6. render_scenes<br/>scene clips"]
    Assemble["7. assemble<br/>final MP4 + ASS"]

    Vision --> Content --> Narration --> Visuals --> Audio --> Render --> Assemble
```

| Stage | Main call path | Responsibility |
|---|---|---|
| `analyze_images` | `VisionPrompt` -> `PromptRunner` -> `LLMProvider` | Extract observable facts, text, and visual context into `vision.json`. |
| `enrich_content` | `ContentPrompt` -> `PromptRunner` -> `LLMProvider` | Build a fact-grounded content brief in `content.json`. |
| `write_narration` | `NarrationPrompt` -> `PromptRunner` -> `LLMProvider` | Create ordered spoken segments and emphasis phrases. |
| `plan_visuals` | `VisualPlanPrompt` -> `PromptRunner` -> `LLMProvider` | Assign an image or text-card treatment to each segment. |
| `create_audio` | `NarrationBuilder` -> `CachingTTS` -> `TTSProvider` | Generate sentence audio, exact timing, WAV, and MP3. |
| `render_scenes` | `ImageLibrary` -> `FrameComposer` -> `SceneRenderer` -> `FFmpeg` | Render independent scenes and the closing card. |
| `assemble` | `AssSubtitleWriter` -> `VideoAssembler` -> `FFmpeg`/`ffprobe` | Burn subtitles, mix audio, encode, and verify final media. |

Each stage receives a generation spec, direct dependency fingerprints, and output fingerprints.
A pipeline-version change invalidates old prompt artifacts. `PromptRunner` validates Pydantic
responses and retries one rejected answer with corrective feedback. Provider adapters retry transient
failures, and TTS caching prevents duplicate sentence synthesis.

## Media flow

TTS runs sentence-by-sentence with bounded concurrency. `NarrationBuilder` inserts pauses and scene
tail, records exact segment timing, and adds silence for the closing card. `CachingTTS` keys cached
audio by provider, model, text, locale, voice, and style.

Scene rendering is CPU-bounded. `FFmpeg.map_concurrent` divides the configured CPU budget across
independent scene jobs. `VideoAssembler` concatenates scenes, burns ASS subtitles,
loudness-normalizes voice audio, optionally mixes and ducks background music, and encodes H264/AAC.
`ffprobe` verifies that the final MP4 contains valid audio and video streams within the narration
timeline tolerance.

Text-card typography is fitted as a complete group. Titles wrap and shrink progressively while
separate safe areas protect source credit and subtitles. If the title, highlight, and caption cannot
fit, rendering fails explicitly instead of clipping content.

## Persistence and recovery

```mermaid
flowchart TD
    Execute["Execute job"] --> Lock{"Acquire lock?"}
    Lock -- no --> Busy["Return JobBusy"]
    Lock -- yes --> State["Load job state"]
    State --> Valid{"Artifacts and checkpoint valid?"}
    Valid -- yes --> Done["Mark succeeded"]
    Valid -- no --> Run["Resume or rebuild"]
    Run --> Receipt{"Receipt and SHA-256 match?"}
    Receipt -- yes --> Skip["Reuse stage"]
    Receipt -- no --> Rebuild["Invalidate and rebuild stage"]
    Rebuild --> Save["Write artifact and receipt"]
    Skip --> More{"More stages?"}
    Save --> More
    More -- yes --> Receipt
    More -- no --> Done
```

Two persistence layers have separate responsibilities:

1. **Artifacts:** `LocalArtifactStore` writes inputs, stage JSON, usage data, scenes, audio,
   subtitles, caches, and final media below `ARTIFACT_DIR`.
2. **Job state:** `JobStore` tracks queued, running, succeeded, and failed jobs. LangGraph checkpoints
   store graph progress.

The job backend is selected by `STORAGE_BACKEND`: memory, SQLite, or PostgreSQL. Memory state is
process-local; SQLite and PostgreSQL are durable. The final and intermediate artifacts remain in
`LocalArtifactStore` regardless of backend.

On resume, LangGraph continues only where the recorded phase passes integrity checks. Missing,
changed, or corrupt stage artifacts invalidate that stage and downstream work; unaffected stages
can be reused. Failed media is never accepted from a cached successful job.

Job locks prevent concurrent execution of the same job. SQLite and PostgreSQL lock implementations
release automatically when the process exits or database connection closes.

## Code boundaries

| Area | Primary modules |
|---|---|
| Shell and CLI adapter | `video_pipeline/cli.py`, `main.py` |
| Python/FastAPI request facade | `video_pipeline/core_api.py`, `leo_video_creator/__init__.py` |
| Request and job identity models | `video_pipeline/jobs.py` |
| Runtime composition | `video_pipeline/runtime.py` |
| Job lifecycle and locking | `video_pipeline/service.py`, `storage/` |
| Workflow orchestration | `video_pipeline/pipeline.py` |
| Structured generation | `video_pipeline/prompts.py`, `video_pipeline/models.py` |
| AI providers and retries | `video_pipeline/ai/` |
| Narration and timing | `video_pipeline/audio.py` |
| Images and scene rendering | `video_pipeline/visuals.py` |
| Subtitles and final assembly | `video_pipeline/subtitles.py`, `video_pipeline/assembler.py` |
| FFmpeg execution | `video_pipeline/media.py` |
