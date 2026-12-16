# LEO Video Creator

Turn a topic and a folder of images into a narrated, captioned video. The pipeline analyzes the
images, develops a fact-grounded story, writes narration, plans visuals, generates speech, renders
scenes, and assembles the final video with synchronized subtitles and optional background music.

LangGraph runs the generation workflow. The CLI and Python API both submit through the same
`VideoCreator`/`VideoService` application boundary, execute one job synchronously, persist completed
stages for recovery, and store generated artifacts locally.

## Workflow architecture

The project uses an audio-first pipeline: narration is authored before scene visuals, then speech,
scenes, subtitles, and the final MP4 are produced. A job moves through one application boundary and
one linear LangGraph workflow. Local artifacts contain generated media; the selected job backend
contains execution state and checkpoints.

### At a glance

```mermaid
flowchart TD
    A["Request<br/>CLI, JSON, Python, or FastAPI"]
    B["VideoJobRequest<br/>validated public input"]
    C["VideoCreator<br/>public facade"]
    D["VideoService<br/>submit, lock, execute"]
    E["JobSpec<br/>immutable job identity"]
    F["VideoPipeline<br/>linear LangGraph workflow"]
    G["MP4 + narration MP3<br/>artifact outputs"]

    A --> B --> C --> D --> E --> F --> G
```

| Layer | Responsibility |
|---|---|
| Request adapters | Resolve CLI/JSON input or Python/FastAPI uploads into `VideoJobRequest`. |
| `VideoCreator` | Public API for submit, execute, run, and deliver operations. |
| `VideoService` | Job identity, input persistence, locking, lifecycle, and cached-result validation. |
| `VideoPipeline` | Seven ordered LangGraph stages and artifact integrity receipts. |
| Stores and adapters | State/checkpoint databases, local artifacts, AI providers, and FFmpeg. |

### Entry routes

The request adapters differ, but they converge on the same validated model and application
service.

```mermaid
flowchart LR
    Shell["create-video.sh<br/>explicit arguments"] --> Cli["CliApplication"]
    Json["source-metadata.json"] -. defaults .-> Cli
    Python["Python / FastAPI uploads"] --> Request["VideoJobRequest"]
    Cli --> Request
    Runtime["open_service / open_creator"] --> Service["configured VideoService"]
    Service --> Creator["VideoCreator(service)"]
    Request --> Creator
    Creator -->|"submit / execute"| Service
```

The shell launchers converge on `video_pipeline.cli:main`, which invokes `CliApplication`:

- `python main.py`
- `python -m leo_video_creator`
- `leo-video-creator`
- `leo-create-video`

Python applications use `VideoCreator` from `video_pipeline.core_api`, exposed by the
`leo_video_creator` package. `VideoCreator` is the transport-independent facade; `VideoService`
remains the lower-level application service used for dependency injection and internal tests.

The CLI merges explicit arguments with `source-metadata.json`, validates the request and delivery
paths, loads source images and optional music, and creates a `VideoJobRequest`. Python applications
construct the same request directly or convert uploads into `VideoInput` objects. Both adapters call
`VideoCreator.submit` and `VideoCreator.execute`; the CLI additionally performs protected-path
checks and atomic delivery to the requested MP4/MP3 paths.

`video_pipeline.runtime.open_service` is the composition root for CLI use. `open_creator` wraps the
same runtime for Python and supports explicit storage, database, and artifact options.

### Submission and job identity

`VideoService.submit` hashes the complete `JobSpec` into a deterministic job ID. The spec includes
input file hashes, topic, language, `content_type`, `distribution_type`, voice, source metadata,
generation settings, revision, and pipeline version. Inputs are persisted before the
queued job record is created. Identical requests reuse the existing job; a failed job is requeued
when submitted again.

### Pipeline execution

`VideoService.execute` acquires a non-blocking per-job lock, validates FFmpeg and the language font,
and marks the job as running. It then builds a provider-configured `VideoPipeline`, which compiles a
linear LangGraph state machine and invokes it synchronously.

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

Each graph node reads its prerequisites from the artifact store, writes its completion marker, and
only then receives an integrity receipt. The receipt records SHA-256 fingerprints for the node's
generation spec, direct dependencies, and owned outputs. The spec signature includes the pipeline
version and therefore invalidates old prompt artifacts after a prompt architecture change:

| Node | Main call path | Output and responsibility |
|---|---|---|
| `analyze_images` | `VisionPrompt` → `PromptRunner` → `LLMProvider` | `vision.json`: observable facts, image text, and visual context. |
| `enrich_content` | `ContentPrompt` → `PromptRunner` → `LLMProvider` | `content.json`: a fact-grounded content brief. |
| `write_narration` | `NarrationPrompt` → `PromptRunner` → `LLMProvider` | `narration_plan.json`: ordered spoken segments and emphasis phrases. |
| `plan_visuals` | `VisualPlanPrompt` → `PromptRunner` → `LLMProvider` | `visual_plan.json`: one image or text-card treatment per narration segment. |
| `create_audio` | `NarrationBuilder` → `CachingTTS` → `TTSProvider` | Sentence clips, sample-accurate segment timing, `narration_full.wav`, and MP3. |
| `render_scenes` | `ImageLibrary` → `FrameComposer` → `SceneRenderer` → `FFmpeg` | Independent scene clips plus the branded closing scene and `render/complete.json`. |
| `assemble` | `AssSubtitleWriter` → `VideoAssembler` → `FFmpeg`/`ffprobe` | Burned-in subtitles, mixed audio/music, final MP4, usage summary, and `result.json`. |

Prompt behavior is composed from two independent dimensions. `content_type` selects one of seven
dedicated editorial strategies (`learning`, `creative_ad`, `business_report`, `book_summary`,
`promotional`, `documentary`, or `news_analysis`). `distribution_type` independently selects
`long_form` or `short_form`, controlling segment count, pacing, duration, and visual density.
`short_form` can therefore be combined with any content strategy.

| `content_type` | Primary objective | Prompt emphasis |
|---|---|---|
| `learning` | Knowledge transfer | Progressive explanation, examples, misconceptions, and retention. |
| `creative_ad` | Creative persuasion | Audience tension, emotional story, supported benefits, and distinctive visuals. |
| `business_report` | Decision support | KPI accuracy, trends, uncertainty, risks, and implications. |
| `book_summary` | Faithful synthesis | Central thesis, key ideas, argument structure, and source fidelity. |
| `promotional` | Awareness and conversion | Value proposition, brand positioning, evidence, and CTA. |
| `documentary` | Factual exploration | Historical/contextual evidence, chronology, perspectives, and significance. |
| `news_analysis` | Timely interpretation | Source verification, current context, causes, perspectives, and implications. |

| `distribution_type` | Typical narration shape | Intended use |
|---|---|---|
| `long_form` | 6-10 planned segments, normally 8-22 seconds each | Complete explanation with examples, context, contrast, and recap. |
| `short_form` | 3-6 planned segments, normally 3-8 seconds each | Immediate hook, one central message, rapid pacing, and concise visuals. |

`PromptRunner` validates structured Pydantic responses and retries a rejected answer once with
corrective feedback. Provider adapters add transient request retries. Duplicate sentences within
one narration build are submitted only once. A process-wide per-cache-key lock prevents concurrent
use in the same Python process from paying for the same TTS cache entry twice. Separate processes
may still reach the same provider cache; the provider cache value itself is persisted atomically.
LLM usage is recorded even when a prompt node fails after a billed call.

### Media flow

TTS is generated at sentence granularity and runs with bounded concurrency. `NarrationBuilder`
inserts sentence pauses and scene tail, records exact segment and subtitle timing, and adds silence
for the closing card. `CachingTTS` persists each sentence by a hash of provider, model, text,
locale, voice, and style so retries do not pay for the same speech twice.

Scene rendering is CPU-bounded: `FFmpeg.map_concurrent` limits concurrent scene jobs and divides
the configured CPU budget among them, including filter and complex-filter threads.
`VideoAssembler` concatenates the intermediate clips, burns ASS subtitles, loudness-normalizes the
voice, optionally ducks and mixes background music, and performs the final H.264/AAC delivery
encode. Before completion, `ffprobe` verifies the encoded narration and final video streams and
durations. The final deliverable must contain both audio and video and stay within the narration
timeline tolerance. A mismatch fails the job instead of publishing a successful result.
Text-card typography is fitted as a complete group: long titles are wrapped and progressively
shrunk without ellipsis while preserving separate safe areas for source credit and subtitles. If
the title, highlight, and caption still cannot fit, rendering fails explicitly instead of producing
a clipped scene.

### Persistence, recovery, and delivery

```mermaid
flowchart TD
    Execute["Execute job"]
    Lock{"Acquire job lock?"}
    State["JobStore<br/>status + result"]
    Valid{"Stages and result<br/>still valid?"}
    Run["Run or resume LangGraph"]
    Stage{"Receipt and output<br/>fingerprints match?"}
    Skip["Skip stage"]
    Rebuild["Invalidate outputs<br/>and rebuild stage"]
    Save["Write artifacts + receipt"]
    More{"More stages?"}
    Done["Mark job succeeded"]
    Artifacts["LocalArtifactStore<br/>media, JSON, receipts, TTS cache"]
    Busy["Return JobBusy"]

    Execute --> Lock
    Lock -- no --> Busy
    Lock -- yes --> State --> Valid
    Valid -- yes --> Done
    Valid -- no --> Run --> Stage
    Stage -- yes --> Skip --> More
    Stage -- no --> Rebuild --> Save --> Artifacts --> More
    More -- yes --> Stage
    More -- no --> Done
```

There are two persistence layers with distinct responsibilities:

1. **Artifacts:** `LocalArtifactStore` uses atomic filesystem writes below
   `.video_store/`. Job-specific inputs, stage JSON, usage, rendered scenes, audio, subtitles, and
   final video live under `jobs/<job_id>/`; reusable sentence audio lives in the shared `cache/tts/`
   subtree. Large file transfers stream in chunks and local replacements flush both file contents
   and the containing directory.
2. **Durable state:** the job store tracks `queued`, `running`, `succeeded`, or `failed`, while a
   matching LangGraph checkpointer stores graph progress. The implementation is selected by
   `STORAGE_BACKEND`: in memory, SQLite, or PostgreSQL.

`memory` storage is intentionally process-local and is not durable across process restarts.
`sqlite` stores job records, execution lock databases, and LangGraph checkpoints together beside
`SQLITE_PATH`. `postgres` stores job records and LangGraph checkpoints in the configured database;
session advisory locks prevent concurrent execution and are released when the worker connection
closes. Regardless of job backend, final and intermediate artifacts remain in `LocalArtifactStore`.

On invocation, LangGraph resumes from its `job_id` checkpoint only when the phases already recorded
there still pass integrity checks. Without a usable checkpoint, the graph starts from the
beginning, but each node still reuses its valid artifacts. A changed or corrupt stage is rebuilt;
later stages see the new dependency fingerprint and are rebuilt as execution advances.

Failed media or stage artifacts are never accepted from a cached `succeeded` job. Job locks prevent
two workers from executing the same job concurrently; SQLite and PostgreSQL lock implementations
release their locks when the worker exits or closes its connection.

After success, the service records the result in the job store. The CLI atomically copies the
artifact MP4 and `narration_full.mp3` to their requested delivery paths and prints a JSON summary.

### Main code boundaries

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
| FFmpeg process execution | `video_pipeline/media.py` |

## Requirements

- Python 3.11 or newer
- FFmpeg and `ffprobe`, with FFmpeg's `libass` subtitles filter
- Credentials for at least one configured AI provider:
  - Google Vertex AI and Google Cloud Text-to-Speech, or
  - OpenRouter
- Docker Compose, only if selecting the optional PostgreSQL backend

Input images can be `.jpg`, `.jpeg`, `.png`, `.webp`, `.bmp`, `.tif`, or `.tiff`. The default
maximum is 40 images per job; see `MAX_IMAGES` in `.env.example`.

## Quick start

Create the development environment and local configuration:

```bash
./setup-dev.sh
```

`setup-dev.sh` creates `.env` from `.env.example`, creates `.venv`, installs
the package in editable mode with development dependencies, validates FFmpeg/ffprobe and libass,
and configures optional PostgreSQL only when selected. Edit `.env` and configure the provider
credentials you plan to use. For example, for OpenRouter:

```dotenv
AI_PROVIDER=openrouter
OPENROUTER_API_KEY=your-openrouter-api-key
```

Keep credentials in `.env`; do not commit that file.

For Google, leave `AI_PROVIDER=google` and set `GEMINI_API_KEY` to use the Gemini Developer API.
Alternatively, leave `GEMINI_API_KEY` empty, set `GOOGLE_CLOUD_PROJECT`, and configure Google
Application Default Credentials for Vertex AI and Google Cloud Text-to-Speech.

Put images in a folder such as `photos/`, then run:

```bash
./create-video.sh \
  --input-dir photos \
  --topic "What is a customer data platform?" \
  --language en \
  --output output/cdp.mp4
```

<center>
<img src="cdp-demo-screenshot.png" alt="cdp.mp4" height="450" />
</center>

`create-video.sh` validates the setup, forwards its arguments to `main.py`, and reports start,
success, or failure status. To invoke the CLI directly after setup:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py --input-dir photos --topic "What is a customer data platform?" --language en
```

## Three supported ways to submit a job

### 1. Shell command with explicit options

`create-video.sh` forwards explicit request arguments through the CLI adapter:

```bash
./create-video.sh \
  --input-dir photos \
  --topic "What is a customer data platform?" \
  --language en \
  --output output/cdp.mp4
```

### 2. Shell command driven by `source-metadata.json`

Put the request fields, including `input_dir` and `topic`, in JSON:

```bash
./create-video.sh --source-metadata source-metadata.json
```

Command-line options still take precedence over JSON values. The CLI and JSON paths both create
the same validated `VideoJobRequest` before reaching the pipeline service.

### 3. Python and FastAPI applications

Install the package:

```bash
pip install leo-video-creator
```

For a local developer script, pass `VideoInput` objects directly:

```python
from pathlib import Path

from leo_video_creator import VideoInput, VideoJobRequest, open_creator

request = VideoJobRequest(
    topic="What is a customer data platform?",
    content_type="learning",
    distribution_type="short_form",
    language="en",
    images=tuple(
        VideoInput(name=path.name, content=path.read_bytes())
        for path in Path("photos").iterdir()
        if path.is_file()
    ),
)

with open_creator() as creator:
    result = creator.run(request)
    print(result.model_dump())
```

#### `VideoJobRequest` fields

| Field | Type | Default | Description |
|---|---|---|---|
| `topic` | `str` | Required | The subject the narration explains. Leading and trailing whitespace is removed; an empty topic is rejected. |
| `images` | `tuple[VideoInput, ...]` | `()` | Source images. Names must be unique and use a supported image extension: JPG, JPEG, PNG, WebP, BMP, TIFF, or TIF. |
| `keywords` | `tuple[str, ...]` | `()` | Optional terms that guide content and fact selection. |
| `content_type` | `learning \| creative_ad \| business_report \| book_summary \| promotional \| documentary \| news_analysis` | `learning` | Selects the narrative objective, evidence rules, speaking style, and visual strategy. |
| `distribution_type` | `long_form \| short_form` | `long_form` | Controls pacing, target segment count, segment duration, and visual density. |
| `language` | `str` | `vi` | Narration language code: `vi`, `en`, `ja`, `ko`, `zh`, `fr`, `de`, `es`, `th`, or `id`. `vn` is accepted and normalized to `vi`. |
| `source_notes` | `str` | `""` | Optional source context or constraints. These notes have high priority in prompt generation. |
| `voice` | `str \| null` | `null` | Optional voice override. Provider-specific voice resolution is applied later. |
| `source_metadata` | `SourceMetadata` | Project defaults | Attribution and closing-scene metadata persisted with the job. |
| `music` | `VideoInput \| null` | `null` | Optional in-memory background-music upload. If omitted, `source_metadata.background_music` may provide a project-local default. |
| `revision` | `str` | `""` | Optional tag that changes the deterministic job identity for otherwise identical inputs. |
| `provider` | `google \| openrouter \| null` | `null` | Overrides the language and vision provider. |
| `tts_provider` | `google \| openrouter \| null` | `null` | Overrides the speech provider; it may differ from `provider`. |

Each `VideoInput` contains:

| Field | Type | Description |
|---|---|---|
| `name` | `str` | Plain file name without directory separators. |
| `content` | `bytes` | Raw upload bytes. Uploaded images are hashed and persisted below the job's artifact directory. |

`SourceMetadata` contains `author`, `email`, `website`, `final_title`, `call_to_action`, and
`background_music`. Email and HTTP(S) website formats are validated, while author and closing
title fields must be non-empty.

Example combinations:

```python
# Educational social clip
VideoJobRequest(
    topic="How vector search works",
    content_type="learning",
    distribution_type="short_form",
    images=images,
)

# Long-form factual current-event analysis
VideoJobRequest(
    topic="What the latest AI regulation changes",
    content_type="news_analysis",
    distribution_type="long_form",
    images=images,
)
```

Use `content_type` and `distribution_type` consistently in Python, JSON, CLI, stored job specifications,
and generated JSON schemas.

#### `VideoCreator` API

| Method | Behavior |
|---|---|
| `submit(request)` | Validates the request and registers or reuses the deterministic job; returns `VideoJobSubmission`. |
| `execute(job_id)` | Executes or resumes a job under its per-job lock; returns `VideoJobResult`. |
| `run(request)` | Convenience method that submits and then executes the request. |
| `deliver(job_id, output)` | Executes a job and atomically delivers MP4 and MP3 files beside `output`. |

`VideoJobSubmission` exposes `job_id`, `created`, and `status`.
`VideoJobResult` exposes `job_id`, artifact-store `video` and `voiceover` keys, `segments`,
`duration`, and `av_delta_seconds`.

The Python context also accepts explicit runtime options, avoiding process-global environment
changes:

```python
with open_creator(
    storage_backend="sqlite",
    sqlite_path=".video_store/developer.sqlite3",
    artifact_dir=".video_store",
) as creator:
    result = creator.run(request)
```

`open_creator` runtime options:

| Parameter | Default | Description |
|---|---|---|
| `settings` | Environment-derived `Settings` | Supplies all provider, rendering, and media defaults explicitly. |
| `setting_overrides` | `None` | Extra values applied to the resolved settings dataclass. |
| `storage_backend` | `STORAGE_BACKEND` environment or automatic SQLite fallback | `memory`, `sqlite`, or `postgres`. |
| `sqlite_path` | `SQLITE_PATH` environment or `.video_store/state.sqlite3` | SQLite job/checkpoint database path. |
| `database_url` | `DATABASE_URL` environment | Required for PostgreSQL storage. |
| `artifact_dir` | `ARTIFACT_DIR` environment or `.video_store` | Root for images, audio, scenes, caches, and final video artifacts. |

`creator.submit(request)` and `creator.execute(job_id)` are also available when an application
needs separate queue and execution operations. FastAPI can convert uploaded files to the same
public request model:

```python
from fastapi import FastAPI, UploadFile
from fastapi.concurrency import run_in_threadpool
from leo_video_creator import VideoInput, VideoJobRequest, open_creator

app = FastAPI()


@app.post("/videos")
async def create_video(topic: str, images: list[UploadFile]):
    request = VideoJobRequest(
        topic=topic,
        images=tuple(
            VideoInput(name=image.filename or "image", content=await image.read())
            for image in images
        ),
    )

    def run_job():
        with open_creator() as creator:
            return creator.run(request)

    result = await run_in_threadpool(run_job)
    return result.model_dump()
```

Run FastAPI in an environment with the same `.env`, AI credentials, FFmpeg, storage configuration,
and artifact directory required by the CLI.

Use Python 3.11 or newer for setup, development, and package builds. `setup-dev.sh` and
`build.sh` validate the selected interpreter and stop with an actionable error when the runtime
is too old.

The CLI writes the video to `output/video.mp4` by default and writes the full narration beside it
as `narration_full.mp3`. It creates parent output directories as needed.
Delivery paths are validated before rendering: an output cannot overwrite an input image,
`source-metadata.json`, `.env`, project configuration, or executable script, and it cannot be
placed inside `--input-dir`. Use a distinct name for the MP4 output; if `--output` ends in
`narration_full.mp3`, the command rejects the collision instead of overwriting the video.
Generated files are staged beside the destination and replaced atomically. Local artifact writes
are streamed, flushed, and synchronized before replacement so media creation stays memory-bounded
and durable.
The opening scene displays the source credit from `source-metadata.json`: author, email, and
website. Update that file before production renders to change the attribution for new jobs. The
same JSON file can contain request defaults, so a complete run can be invoked with one option.
The final scene centers `final_title` as the brand, displays `call_to_action`, and adds a small
generation date/time. Set `FINAL_SCENE_SECONDS` to control its duration.

Independent scenes render concurrently. `RENDER_WORKERS` limits parallel FFmpeg jobs per video,
and `RENDER_CPU_THREADS` limits the per-video CPU budget. A value of `0` auto-detects available
CPUs; FFmpeg codec, filter, and complex-filter threads are divided across workers automatically.
For example:

```dotenv
RENDER_WORKERS=2
RENDER_CPU_THREADS=8
```

With these values, each of two concurrent renderers receives at most four FFmpeg CPU threads.

## CLI options

| Option | Description |
|---|---|
| `--source-metadata FILE` | Load attribution and request defaults from a JSON file. |
| `--input-dir DIR` | Directory containing source images. Required unless supplied by metadata or `--job-id`. |
| `--topic TEXT` | Video topic. Required unless supplied by metadata or `--job-id`. |
| `--keywords WORD...` | Optional keywords to guide the content. |
| `--source-notes TEXT` | Optional source context for the content. |
| `--output FILE` | Video output path; defaults to `output/video.mp4`. |
| `--content-type TYPE` | Content strategy: `learning` (default), `creative_ad`, `business_report`, `book_summary`, `promotional`, `documentary`, or `news_analysis`. |
| `--distribution-type TYPE` | Distribution strategy: `long_form` (default) or `short_form`. |
| `--language CODE` | Narration language: `vi` (default), `en`, `ja`, `ko`, `zh`, `fr`, `de`, `es`, `th`, or `id`. `vn` is accepted as an alias for Vietnamese and normalized to `vi`. |
| `--voice NAME` | Override `TTS_VOICE` for this job. Provider-specific voice resolution is applied later. |
| `--music FILE`, `--background-music FILE` | Override `background_music` from the JSON configuration. |
| `--author TEXT` | Override source attribution author. |
| `--email TEXT` | Override source attribution email. |
| `--website URL` | Override source attribution website. |
| `--final-title TEXT` | Override the closing scene title. |
| `--call-to-action TEXT` | Override the closing call to action. |
| `--provider NAME` | Override `AI_PROVIDER` for this invocation: `google` or `openrouter`. |
| `--tts-provider NAME` | Override `TTS_PROVIDER` for this invocation: `google` or `openrouter`. |
| `--storage-backend NAME` | Override job state backend: `memory`, `sqlite`, or `postgres`. |
| `--sqlite-path FILE` | Override the SQLite database path. |
| `--database-url URL` | PostgreSQL connection URL when `--storage-backend postgres` is used. |
| `--revision TEXT` | Change the job identity to generate a new video from otherwise identical inputs. |
| `-f`, `--force`, `--overwrite` | Generate a fresh job revision and replace the requested output, even if an identical successful job already exists. |
| `--job-id ID` | Execute or resume a previously submitted job by ID. |

Example with optional inputs:

```bash
./create-video.sh \
  --author Trieu \
  --email trieu@leocdp.com \
  --website http://leocdp.com \
  --final-title "LEO Context Data Platform" \
  --call-to-action "Learn more about LEO Context Data Platform at http://leocdp.com" \
  --input-dir photos \
  --topic "The history of flight" \
  --keywords aviation engineering \
  --source-notes "Focus on the key engineering milestones." \
  --content-type learning \
  --distribution-type long_form \
  --language en \
  --music music/theme.mp3 \
  --output output/flight.mp4
```

To keep the request reproducible, put the same fields in `source-metadata.json`:

```json
{
  "author": "Trieu",
  "email": "trieu@leocdp.com",
  "website": "http://leocdp.com",
  "final_title": "LEO Context Data Platform",
  "call_to_action": "Learn more about LEO Context Data Platform at http://leocdp.com",
  "background_music": "sounds/pufino-thoughtful.mp3",
  "input_dir": "photos",
  "topic": "The history of flight",
  "keywords": ["aviation", "engineering"],
  "source_notes": "Focus on the key engineering milestones.",
  "content_type": "learning",
  "distribution_type": "long_form",
  "language": "en",
  "output": "output/flight.mp4",
  "storage_backend": "sqlite",
  "sqlite_path": ".video_store/state.sqlite3",
  "database_url": null
}
```

Then run:

```bash
./create-video.sh --source-metadata source-metadata.json
```

Relative paths in the JSON are resolved from that file's directory. Explicit CLI flags override
values from the JSON file and may repair invalid metadata before the merged request is validated.
The JSON parser rejects duplicate keys and unknown or incorrectly typed configuration values.

To rerender and replace an older result:

```bash
./create-video.sh \
  --input-dir photos \
  --topic "What is a customer data platform?" \
  --language en \
  --overwrite \
  --output output/cdp.mp4
```

## AI provider configuration

`AI_PROVIDER` selects the language/vision model provider. `TTS_PROVIDER` selects the speech
provider; if it is empty, the pipeline uses the same provider as `AI_PROVIDER`. Both providers
must have their own credentials configured if they differ.

| Language/vision provider | Speech provider | Configuration |
|---|---|---|
| Gemini Developer API | Google Cloud TTS | `AI_PROVIDER=google`, `GEMINI_API_KEY=...`, `TTS_PROVIDER=google` |
| Vertex AI | Google Cloud TTS | `AI_PROVIDER=google`, `GEMINI_API_KEY=`, `GOOGLE_CLOUD_PROJECT=...`, `TTS_PROVIDER=google` |
| OpenRouter | OpenRouter | `AI_PROVIDER=openrouter`, `OPENROUTER_API_KEY=...`, `TTS_PROVIDER=openrouter` |
| OpenRouter | Google Cloud TTS | `AI_PROVIDER=openrouter`, `OPENROUTER_API_KEY=...`, `TTS_PROVIDER=google` |

### Gemini Developer API

Use a Gemini API key for direct Gemini API authentication:

```dotenv
AI_PROVIDER=google
GEMINI_API_KEY=your-gemini-api-key
GEMINI_TEXT_MODEL_ID=gemini-3.5-flash-lite
TTS_PROVIDER=google
GOOGLE_CLOUD_PROJECT=your-gcp-project-id
```

`GEMINI_API_KEY` takes precedence over Application Default Credentials for text and vision.
Google Cloud Text-to-Speech still requires Google project configuration and credentials.

### Vertex AI

To use Vertex AI instead, leave the Gemini Developer API key empty:

```dotenv
AI_PROVIDER=google
GEMINI_API_KEY=
GOOGLE_CLOUD_PROJECT=your-gcp-project-id
GEMINI_LOCATION=global
TTS_PROVIDER=google
```

Configure Google Application Default Credentials before running the pipeline:

```bash
gcloud auth application-default login --project your-gcp-project-id
```

### Google Cloud TTS model

`TTS_MODEL` defaults to `gemini-3.1-flash-tts-preview`. Supported Cloud TTS choices include:

- `gemini-3.1-flash-tts-preview`
- `gemini-2.5-flash-tts`
- `gemini-2.5-pro-tts`
- `gemini-2.5-flash-lite-preview-tts`

Gemini 3.8 TTS models are Agent Platform models and are not available through Cloud Text-to-Speech.
See [Google Cloud Gemini-TTS documentation](https://docs.cloud.google.com/text-to-speech/docs/gemini-tts)
for regional availability, voices, languages, and API limits.

### OpenRouter

Use OpenRouter for language, vision, and optionally speech:

```dotenv
AI_PROVIDER=openrouter
OPENROUTER_API_KEY=your-openrouter-api-key
OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
OPENROUTER_MODEL=google/gemini-3.8-flash
TTS_PROVIDER=openrouter
OPENROUTER_TTS_MODEL=google/gemini-2.5-flash-tts
OPENROUTER_PCM_RATE=24000
OPENROUTER_REASONING=true
```

Set `OPENROUTER_REASONING=false` for models that do not support reasoning options.
OpenRouter speech uses raw PCM audio, so `OPENROUTER_PCM_RATE` should match the returned sample
rate. TTS providers resolve voices independently: when a Qwen TTS model receives a Gemini voice
such as `Kore`, the pipeline selects a compatible Qwen voice for the requested language and omits
unsupported instruction fields. Explicit Qwen voices are preserved. Google TTS keeps the requested
Google voice.

To use one provider for generation and another for speech, set `AI_PROVIDER` and `TTS_PROVIDER`
separately. For example, using OpenRouter for generation and Google for speech also requires
Google project configuration and credentials.

## Storage and job behavior

The CLI always stores generated artifacts under `ARTIFACT_DIR`, which defaults to `.video_store/`:

- Input files, intermediate stage artifacts, and generated outputs are local files.
- Job state and LangGraph checkpoints use `STORAGE_BACKEND`.

Select a backend in `.env`:

| `STORAGE_BACKEND` | Job and checkpoint state | Use case |
|---|---|---|
| `memory` | Process memory only | Lightweight ephemeral runs |
| `sqlite` | `SQLITE_PATH` and related SQLite files | Durable local runs without Docker |
| `postgres` | `DATABASE_URL` | Shared durable database state |

SQLite is the default for every local run. `setup-dev.sh` writes `STORAGE_BACKEND=sqlite` in
`.env.example`. At runtime, if `STORAGE_BACKEND` is omitted, `DATABASE_URL` selects `postgres`;
otherwise the fallback is `sqlite`. Use `STORAGE_BACKEND=memory` only for an explicitly ephemeral
single-process run.

Job IDs are deterministic for the same job specification, including input image contents and
generation settings. A different `--revision` forces a distinct job. Each completed pipeline
stage stores dependency and output SHA-256 fingerprints alongside its completion marker. On resume,
the pipeline verifies both the referenced inputs and outputs: missing, changed, or corrupt artifacts
invalidate the affected stage and its downstream work, while unaffected stages remain reusable.
Stored input files are also checked against the hashes captured in the immutable job specification.
To make a code change produce
different outputs for existing inputs, update `PIPELINE_VERSION` in `video_pipeline/jobs.py`.

## Durable state

SQLite is the zero-service durable option included in the generated `.env`:

```dotenv
STORAGE_BACKEND=sqlite
SQLITE_PATH=.video_store/state.sqlite3
```

Jobs, execution locks, and checkpoints use separate SQLite databases next to `SQLITE_PATH`.
Execution locks are released by SQLite when the worker process exits. Keep these files together
when backing up or moving the artifact directory.

### Optional PostgreSQL state

The included Compose setup can start `pgsql18_vector` for PostgreSQL/PostGIS. `setup-dev.sh`
checks `pgsql18_vector`: it starts an existing stopped container or creates and starts it from
Compose, then ensures `agent_video` exists. It is for local development; replace the sample
credentials before using shared or production infrastructure.

In `.env`, configure:

```dotenv
STORAGE_BACKEND=postgres
DATABASE_URL=postgresql://postgres:password@localhost:5433/agent_video
```

Start PostgreSQL with:

```bash
docker compose up -d
```

PostgreSQL preserves job metadata and graph checkpoints, allowing a later CLI invocation to resume
with `--job-id`. Files in `ARTIFACT_DIR` are still required for recovery.

## Where outputs are stored

The artifact store organizes each job under `jobs/<job_id>/`. It contains the original inputs,
intermediate analysis and plans, audio, rendered scenes, subtitles, usage data, and final video.
The CLI also downloads the final MP4 and narration MP3 to the paths specified by `--output`.

## Development and tests

Install the development dependencies and run the test suite:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
pytest
ruff check .
```

The tests use fake AI providers and cover memory, SQLite, and PostgreSQL storage. PostgreSQL
variants are skipped unless `TEST_DATABASE_URL` is set. FFmpeg integration tests require FFmpeg
with `libass`; to omit tests marked as integration, run:

```bash
pytest -m "not integration"
```

Use a disposable test database. Do not point tests at a database used by another deployment.

## Install and build as a pip package

`leo-video-creator` is the Python distribution name and installed command name. The project and
module package retain the importable name `leo_video_creator`.

Install the package from a built wheel:

```bash
pip install leo-video-creator
```

Run the installed command:

```bash
leo-video-creator --input-dir photos --topic "What is a customer data platform?" --language en
```

The module entry point and a short alias are also available:

```bash
python -m leo_video_creator --help
leo-create-video --help
```

Build the wheel and source distribution locally:

```bash
./build.sh
```

Artifacts are written to `dist/`. The build uses the project metadata, dependencies, console entry
points, and package resources declared in `pyproject.toml`.

## Troubleshooting

- **`ffmpeg` or `ffprobe` not found:** install FFmpeg and ensure both executables are on `PATH`.
- **FFmpeg has no `subtitles` filter:** install an FFmpeg build compiled with `libass`.
- **Google reports a missing project:** set `GOOGLE_CLOUD_PROJECT` and configure valid Google
  Application Default Credentials.
- **Google reports an expired or revoked refresh token:** set `GEMINI_API_KEY` to use the
  Gemini Developer API, or refresh user ADC with
  `gcloud auth application-default login --project leocdp`.
- **Google service-account ADC fails:** set `GOOGLE_APPLICATION_CREDENTIALS` to a valid service-account
  JSON key file and verify that the account can use Gemini and Text-to-Speech.
- **OpenRouter reports a missing API key:** set `OPENROUTER_API_KEY` in `.env` or the process
  environment.
