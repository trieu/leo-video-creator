# Architecture

[Back to README](../README.md)

LEO Video Creator is an audio-first, durable video-generation pipeline. A request becomes an
immutable job specification, narration is produced and validated before visuals, and each stage
persists integrity-checked artifacts before the workflow advances.

## Core ideas

Think of the system as a controlled video production line. Each request becomes an immutable job.
Each stage consumes an artifact from the previous stage, validates its data contract, and writes a
new artifact to storage. If a stage fails, it can be retried without redoing work that already
completed successfully.

### 1. Audio is the source of truth

The pipeline does not start by “making attractive slides.” It analyzes the evidence, builds the
content brief, and plans the narration first. Visuals are then created to support exactly what is
being said:

```text
evidence -> content brief -> narration -> visual plan -> TTS -> video scenes
```

This keeps the title, background, highlight, subtitles, and audio aligned around the same message
instead of generating them independently and assembling mismatched pieces.

### 2. Every segment has an explicit data contract

A narration segment contains an ID, purpose, key idea, narration, and source-image reference. A
visual scene maps one-to-one to that segment. When source images exist, exactly one scene explains
each image so images are neither reused nor assigned the wrong evidence.

This is a critical boundary: AI proposes the content, but Pydantic schemas and validators decide
whether that result is allowed to continue through the pipeline.

### 3. Artifacts are the pipeline's technical checkpoints

Each stage writes a concrete JSON or media artifact, such as `content.json`,
`narration_plan.json`, `takeaways.json`, audio, or scene clips. LangGraph only tracks the job and the
completed stages; large data remains in the artifact store.

Each job also records SHA-256 fingerprints for inputs, dependencies, and outputs. On resume, the
system checks whether those artifacts are still valid:

- Matching dependency: skip the stage.
- Missing or changed dependency: rerun the stage.
- Corrupt output: rebuild only the affected stage and its downstream work.

### 4. A job ID acts like a build identity

Two identical requests receive the same job ID. Identity is based on input hashes, requested
content, provider overrides, and generation settings. It excludes API keys and other sensitive or
operational configuration.

From a software engineering perspective, `JobSpec` is the build manifest and `PIPELINE_VERSION` is
the cache version. When code or prompts change enough to produce different output, incrementing the
version prevents stale jobs from reusing old artifacts.

### 5. The summary is a separate content branch

After the main narration is complete, the pipeline analyzes all evidence again and extracts up to
three important ideas. It then generates exactly four summary scenes: one overview and one scene for
each idea. A separate summary model keeps this work from interfering with editorial segment limits
or the “one source image, one scene” contract.

The timelines are merged only when audio and video are created:

```text
opening + editorial details + 4 summary scenes + renderer-owned closing card
```

If the evidence supports fewer than three ideas, the system records an evidence gap instead of
inventing another takeaway.

### 6. AI providers and renderers are replaceable adapters

Prompt schemas, Pydantic models, and the pipeline do not depend directly on one AI vendor. Google,
OpenAI, Anthropic, and OpenRouter are adapters behind the same interface. When a request omits the
provider, the system uses `.env`; when the CLI or API specifies one, that override is frozen into the
job.

Likewise, Pillow controls frame composition, FFmpeg builds the media, and `ffprobe` verifies the
final result. Providers can change, but job contracts and output validation remain stable.

## System boundary

The CLI, JSON metadata, Python applications, FastAPI services, and external orchestrators do not
invoke provider or FFmpeg code directly. They submit a `VideoJobRequest` through the public
`leo_video_creator` API.

```mermaid
flowchart LR
    CLI["CLI / JSON metadata"]
    Python["Python / FastAPI / Dagster / Airflow"]
    Request["VideoJobRequest"]
    Creator["VideoCreator<br/>submit / execute / run / deliver"]
    Service["VideoService<br/>identity / state / locks / recovery"]
    Pipeline["VideoPipeline<br/>LangGraph stages"]
    Providers["LLM and TTS providers"]
    Media["Pillow / fonts / FFmpeg / ffprobe"]

    CLI --> Request
    Python --> Request
    Request --> Creator --> Service --> Pipeline
    Pipeline --> Providers
    Pipeline --> Media
```

| Layer | Responsibility |
|---|---|
| Request adapters | Convert CLI metadata, local directories, application data, or web uploads into a validated `VideoJobRequest`. |
| `VideoCreator` | Stable transport-independent `submit`, `execute`, `run`, and `deliver` lifecycle. |
| `VideoService` | Freeze job identity, persist inputs, coordinate locks, update job state, and validate completed results. |
| `VideoPipeline` | Execute the ordered LangGraph workflow and validate per-stage artifacts. |
| Providers and media adapters | Call AI/TTS services, normalize images, render text and scenes, and assemble and verify media. |

The shell entry points converge on `video_pipeline.cli:main`. Python applications should import
from `leo_video_creator`; `video_pipeline` remains the implementation package. `open_service`
composes the runtime from explicit or environment configuration, while `open_creator` wraps that
service in a scoped public facade.

## Request and job lifecycle

`VideoJobRequest` is immutable and can contain in-memory `VideoInput` values for uploaded images
and music. `VideoJobRequest.from_directory` is the local-file counterpart. Both paths share the
same validation rules and are translated to an internal `JobSpec` during submission.

```mermaid
sequenceDiagram
    participant Client
    participant Creator as VideoCreator
    participant Service as VideoService
    participant Store as ArtifactStore
    participant Jobs as JobStore
    participant Pipeline as VideoPipeline

    Client->>Creator: submit(request)
    Creator->>Service: validated submission fields
    Service->>Store: persist and hash inputs
    Service->>Jobs: create or find deterministic job
    Jobs-->>Client: job ID, created flag, queued/returned status
    Client->>Creator: execute(job_id)
    Creator->>Service: execute(job_id)
    Service->>Jobs: acquire per-job lock
    Service->>Pipeline: resume or run stages
    Pipeline-->>Jobs: succeeded result or failed error
```

Lifecycle behavior:

- `submit` validates the request, persists the exact uploaded bytes, and registers the job. Reusing
  the same immutable specification returns the existing job.
- `execute` acquires a non-blocking per-job lock, executes or resumes the pipeline, and returns a
  cached result only after all required artifacts still pass validation.
- `run` is the in-process composition of `submit` and `execute`.
- `deliver` calls `execute`, then copies the final MP4 and MP3 from the artifact store to requested
  filesystem paths. Each destination replacement is atomic.
- Resubmitting a failed identical request requeues it. A second active worker receives `JobBusy`
  rather than running the same job concurrently.

## Job identity

`JobSpec.job_id` is the first 24 hexadecimal characters of a SHA-256 digest over the canonical JSON
job specification. Inputs are represented by file names and SHA-256 digests rather than embedding
their bytes in the job record.

The identity includes:

- input file names and hashes;
- topic, keywords, source notes, language, voice, and source metadata;
- content and distribution strategies;
- generation-affecting settings captured at submission time;
- optional music;
- `revision`; and
- `PIPELINE_VERSION`.

Operational settings and secrets such as API keys, provider base URLs, retry counts, timeouts, and
render concurrency do not participate in job identity. The resulting job remains associated with
the generation settings frozen at submission, so a later environment change does not silently
change an existing job.

Change `revision` for a new output from otherwise identical inputs. Increment `PIPELINE_VERSION`
when a code or prompt change should invalidate existing job identities.

## Pipeline stages

```mermaid
flowchart LR
    Vision["1. analyze_images<br/>vision.json"]
    Content["2. enrich_content<br/>content.json"]
    Narration["3. write_narration<br/>narration_plan.json"]
    Takeaways["4. extract_takeaways<br/>takeaways.json"]
    Summary["5. generate_summary<br/>summary_plan.json"]
    Visuals["6. plan_visuals<br/>visual_plan.json"]
    Audio["7. create_audio<br/>WAV + MP3 + timing"]
    Render["8. render_scenes<br/>scene clips + manifest"]
    Assemble["9. assemble<br/>MP4 + ASS + result.json"]

    Vision --> Content --> Narration --> Takeaways --> Summary --> Visuals --> Audio --> Render --> Assemble
```

| Stage | Main call path | Persisted result and responsibility |
|---|---|---|
| `analyze_images` | One `VisionPrompt`/`PromptRunner` call per source image -> `LLMProvider` | `vision.json`: independently validated image facts merged by original manifest index, plus visual context. |
| `enrich_content` | `ContentPrompt` -> `PromptRunner` -> `LLMProvider` | `content.json`: fact-grounded brief, verified claims, interpretations, and evidence gaps. |
| `write_narration` | `NarrationPrompt` -> `PromptRunner` -> `LLMProvider` | `narration_plan.json`: ordered spoken segments and emphasis terms. |
| `extract_takeaways` | `KeyTakeawayExtractor` -> `PromptRunner` -> `LLMProvider` | `takeaways.json`: up to three ranked, evidence-linked ideas and explicit gaps. |
| `generate_summary` | `SummarySceneGenerator` -> `PromptRunner` -> `LLMProvider` | `summary_plan.json`: exactly four mobile-first scenes, localized narration, and requested duration. |
| `plan_visuals` | `VisualPlanPrompt` -> `PromptRunner` -> `LLMProvider` | `visual_plan.json`: image or text-card treatment for each segment. |
| `create_audio` | `NarrationBuilder` -> `CachingTTS` -> `TTSProvider` | `audio/narration_full.wav`, MP3, and exact segment/sentence timing. |
| `render_scenes` | `ImageLibrary` -> `FrameComposer` -> `SceneRenderer` -> `FFmpeg` | Numbered scene clips, closing card, and `render/complete.json`. |
| `assemble` | `AssSubtitleWriter` -> `VideoAssembler` -> `FFmpeg`/`ffprobe` | Final MP4, ASS subtitles, usage summary, and `result.json`. |

The graph state contains only the job ID and completed node names. Stage data and generated media
remain in the artifact store rather than growing LangGraph state.

`PromptRunner` validates each Pydantic response and makes at most one corrective second prompt
attempt. Provider adapters separately retry only errors classified as transient. LLM usage is
written after every billed call, including a rejected structured response, and TTS requests use a
content-addressed cache so a failed later stage does not resynthesize completed sentences.

### Summary architecture and root cause

The original pipeline represented opening and editorial details as one narration plan and one
visual plan, then appended the final card only during rendering. Adding summary scenes directly to
that flat editorial plan would have coupled the accepted editorial segment limits to presentation
scenes and would have made every summary text card compete with the source-image one-to-one
validation.

The summary therefore has an independent `KeyTakeawayResult` and `SummaryPlan`. The extractor sees
the complete content brief, all image evidence, source notes, and editorial narration. The generator
creates four text-card records with content-type-specific ranking, distribution limits, mobile
visual direction, localized narration, and requested timing. At audio and render time only, the
pipeline merges those four records after the final editorial segment. The existing closing renderer
still owns the final title, CTA, timestamp, and contact separation.

This keeps four counters explicit:

- `editorial_segments`: opening plus detail narration;
- `editorial_content_segments`: detail narration only;
- `summary_segments`: zero or four;
- `rendered_scenes`: editorial plus summary plus the closing card.

The `summary_enabled` request field defaults to true and can be disabled for backward-compatible
pipelines that need the prior editorial-plus-closing sequence.

## Media flow

```mermaid
flowchart LR
    Plan["Narration plan"] --> Validate["Language and spoken-number validation"]
    Validate --> TTS["Sentence-level TTS<br/>bounded concurrency"]
    TTS --> Timeline["Sample-accurate WAV timeline"]
    Timeline --> MP3["Narration MP3"]
    Timeline --> Scenes["Scene render scheduling"]
    VisualPlan["Visual plan + normalized images"] --> Scenes
    Scenes --> Assembly["Concatenate + ASS + audio mix"]
    MP3 -.-> Delivery["Voiceover delivery"]
    Music["Optional music"] --> Assembly
    Assembly --> Probe["ffprobe media validation"]
    Probe --> Final["Final MP4"]
```

`NarrationBuilder` deduplicates identical sentences, synthesizes unique text with bounded
concurrency, validates the resulting WAV data, inserts sentence pauses and scene tail, and enforces
the minimum first-scene duration. It appends silent closing-card time so segment clips and the
final video share a sample-accurate frame timeline.

Scene rendering uses `FFmpeg.map_concurrent` with a CPU budget divided across bounded workers and
per-worker FFmpeg threads. Existing scene files can be reused when a stage retries. The final
assembly:

1. concatenates rendered scenes;
2. burns timed ASS subtitles;
3. loudness-normalizes the voice track;
4. optionally fades, trims, loops, and side-chain-ducks music;
5. encodes H.264/AAC with `faststart`; and
6. verifies the final audio and video streams and duration with `ffprobe`.

Image and typography rules preserve a safe area for subtitles and source credit. Text-card content
is fitted as one group; if it cannot fit, rendering fails explicitly instead of clipping.

## Persistence, recovery, and integrity

The system uses two persistence roles with different guarantees:

| Persistence role | Stored data | Implementations |
|---|---|---|
| Artifact storage | Input bytes, stage JSON, TTS cache, usage records, scenes, audio, subtitles, and final media | `LocalArtifactStore` below `ARTIFACT_DIR` |
| Job and checkpoint state | Job record, status, attempts, result, LangGraph progress, and execution lock | In-memory, SQLite, or PostgreSQL |

`STORAGE_BACKEND` selects the job state implementation, but it does not change artifact storage.
Artifacts always use the filesystem-backed `LocalArtifactStore` in the current implementation.
Therefore, multiple workers sharing PostgreSQL must also mount the same writable `ARTIFACT_DIR`.

```mermaid
flowchart TD
    Execute["execute(job_id)"] --> Lock{"Acquire job lock?"}
    Lock -- No --> Busy["Raise JobBusy"]
    Lock -- Yes --> Cached{"Succeeded result and all artifacts valid?"}
    Cached -- Yes --> Return["Return cached result"]
    Cached -- No --> Run["Run or resume VideoPipeline"]
    Run --> Node["Enter next stage"]
    Node --> Receipt{"Spec, dependencies, and outputs match receipt?"}
    Receipt -- Yes --> Skip["Skip completed stage"]
    Receipt -- No --> Rebuild["Delete invalid stage outputs and run stage"]
    Rebuild --> Write["Persist outputs, then write receipt"]
    Skip --> More{"More stages?"}
    Write --> More
    More -- Yes --> Node
    More -- No --> Success["Persist result and mark succeeded"]
```

Each completed stage receipt records:

- the canonical `JobSpec` fingerprint;
- SHA-256 fingerprints of the stage's direct dependencies; and
- SHA-256 fingerprints of every required output.

Receipt validation rejects missing, changed, corrupt, or unexpectedly listed outputs. A stage is
rebuilt when its receipt or direct dependencies are invalid; downstream artifacts are then
naturally invalidated by their dependency fingerprints. Stages and artifacts that remain valid are
reused.

LangGraph checkpoints and artifact receipts solve different recovery problems:

- The checkpoint records the next node after a successful graph transition, allowing a durable
  failed run to continue from that point.
- Receipts independently prove that a completed stage is still valid. They allow work to be skipped
  even if a checkpoint is stale or absent.
- Partial work inside a stage is not represented by LangGraph state. Individual TTS cache entries
  and scene files still allow that stage to avoid repeating completed sub-work.

The pipeline uses synchronous checkpoint durability: the checkpoint is written before the next
node begins. The service marks the job `running` before execution, stores a bounded exception
description on failure, and stores the validated result on success.

### Backend behavior

| Backend | Job records and checkpoints | Per-job lock | Intended use |
|---|---|---|---|
| `memory` | Process memory | In-process thread-safe lock | Tests and ephemeral single-process runs |
| `sqlite` | Main SQLite file plus a separate checkpoint database | Per-job SQLite `BEGIN IMMEDIATE` lock database | Durable local or single-host use |
| `postgres` | `video_jobs` plus LangGraph PostgreSQL checkpoints | PostgreSQL advisory lock | Shared durable worker deployments |

PostgreSQL locks are session-scoped and are released when the database connection closes. SQLite
locks and checkpoint databases are also connection-scoped. Locks are non-blocking so an orchestrator
can report or retry contention instead of starting duplicate paid work.

## Deployment model

FastAPI, Dagster, and Airflow should treat `submit` and `execute` as separate operational steps
where durable queuing matters. The producer persists a job and transports only its ID. The worker
opens a creator with the same state database and artifact mount, then calls `execute(job_id)`.

Every execution worker needs the same:

- Python package and configuration;
- provider credentials and models;
- `DATABASE_URL` or other state backend configuration;
- writable `ARTIFACT_DIR`;
- FFmpeg, `ffprobe`, libass, and required language fonts.

Do not use the memory backend across processes, and do not send image bytes or generated media
through orchestrator metadata or message payloads. PostgreSQL persists coordination and checkpoints;
the shared artifact mount persists the files used to resume work.

## Code boundaries

| Area | Primary modules |
|---|---|
| Public package facade | `leo_video_creator/__init__.py`, `video_pipeline/__init__.py` |
| CLI and JSON adapter | `video_pipeline/cli.py`, `main.py`, `create-video.sh` |
| Request facade and lifecycle | `video_pipeline/core_api.py` |
| Request models and job identity | `video_pipeline/jobs.py` |
| Runtime composition | `video_pipeline/runtime.py` |
| Job lifecycle, locking, and result validation | `video_pipeline/service.py`, `storage/` |
| Workflow and integrity receipts | `video_pipeline/pipeline.py` |
| Structured generation and prompt strategies | `video_pipeline/prompts.py`, `video_pipeline/models.py` |
| AI providers, retries, and TTS cache | `video_pipeline/ai/` |
| Spoken-language validation, audio, and timing | `video_pipeline/text.py`, `video_pipeline/audio.py` |
| Image normalization, typography, and scene rendering | `video_pipeline/visuals.py` |
| ASS subtitles and final assembly | `video_pipeline/subtitles.py`, `video_pipeline/assembler.py` |
| FFmpeg execution and validation | `video_pipeline/media.py` |
| Atomic final-file delivery | `video_pipeline/delivery.py` |

For adapter examples and deployment commands, see [Developer Notes](developer-notes.md). For content
strategy behavior and request fields, see [Content Types](content-types.md).
