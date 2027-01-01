# Developer Notes

[Back to README](../README.md)

This guide covers local setup, the public Python lifecycle, web and orchestrator integrations,
provider configuration, storage, testing, packaging, and troubleshooting. For system design and
data flow, see [Architecture](architecture.md).

## Requirements

- Python 3.11 through 3.14
- FFmpeg and `ffprobe`, with FFmpeg's `libass` subtitles filter
- Credentials for at least one configured AI provider
- Docker Compose only for the optional PostgreSQL backend
- The same FFmpeg, fonts, provider credentials, and artifact mount on every execution worker

Input images can be JPG, JPEG, PNG, WebP, BMP, TIFF, TIF, or AVIF. The default maximum is 40 images per
job. Set `MAX_IMAGES` in `.env.example` or the environment to change it.

## Setup

```bash
./shell/setup-dev.sh
```

The setup script:

- uses a supported Python 3.11 through 3.14 interpreter, or installs 3.12.16 as `python3.12`
  using `make altinstall` if none is available, without replacing the operating system's default
  `python3`;
- creates `.env` from `.env.example` when needed;
- creates `.venv`;
- installs the package in editable mode with development dependencies;
- validates FFmpeg, `ffprobe`, and libass;
- configures the optional PostgreSQL backend.

Keep credentials in `.env`; never commit that file.

For OpenRouter:

```dotenv
AI_PROVIDER=openrouter
OPENROUTER_API_KEY=your-openrouter-api-key
TTS_PROVIDER=openrouter
```

For Google Gemini Developer API:

```dotenv
AI_PROVIDER=google
GEMINI_API_KEY=your-gemini-api-key
TTS_PROVIDER=google
GOOGLE_CLOUD_PROJECT=your-gcp-project-id
```

For direct OpenAI generation and speech:

```dotenv
AI_PROVIDER=openai
OPENAI_API_KEY=your-openai-api-key
TTS_PROVIDER=openai
```

For Anthropic generation, configure one of the available speech providers explicitly:

```dotenv
AI_PROVIDER=anthropic
ANTHROPIC_API_KEY=your-anthropic-api-key
TTS_PROVIDER=openai
OPENAI_API_KEY=your-openai-api-key
```

For Vertex AI, leave `GEMINI_API_KEY` empty and configure Google Application Default Credentials:

```bash
gcloud auth application-default login --project your-gcp-project-id
```

To mix providers, set `AI_PROVIDER` and `TTS_PROVIDER` independently. Google Cloud TTS still requires
Google project configuration and credentials.

When a process imports the package directly, call `load_dotenv()` in the host application if it
expects `.env` to be loaded. The CLI does this automatically; `Settings.from_env()` only reads the
process environment.

## CLI usage

```bash
./shell/create-video.sh \
  --source-metadata sample/input1/source-metadata.json
```

The included real sample is stored under `sample/input1/`. `source-metadata.json` contains the
topic, source notes, content and distribution settings, closing card, and output path. The PNG and
AVIF files are the source images.

Command-line options take precedence over metadata values. A null or omitted `provider` or
`tts_provider` keeps the environment-derived `AI_PROVIDER` and `TTS_PROVIDER`; an explicit request
override wins and is frozen in the job's generation settings. Relative metadata paths resolve from
the metadata file's directory.

Common CLI options include:

| Option | Description |
|---|---|
| `--source-metadata FILE` | Load attribution and request defaults. |
| `--script FILE` | Use authored narration and visual scenes from a Markdown script. |
| `--input-dir DIR` | Source image directory. |
| `--topic TEXT` | Required video topic. |
| `--keywords WORD...` | Optional keywords for content selection. |
| `--source-notes TEXT` | Optional source context. |
| `--output FILE` | MP4 output path. |
| `--content-type TYPE` | Editorial strategy. |
| `--distribution-type TYPE` | `long_form` or `short_form`. |
| `--language CODE` | Narration, summary, subtitle, and closing-card language. |
| `--voice NAME` | TTS voice override. |
| `--provider NAME` | `google`, `openai`, `anthropic`, or `openrouter`. |
| `--tts-provider NAME` | Speech provider. |
| `--storage-backend NAME` | `memory`, `sqlite`, or `postgres`. |
| `--revision TEXT` | Change the deterministic job identity. |
| `--overwrite` | Generate a fresh revision and replace the requested output. |
| `--job-id ID` | Execute or resume an existing job. |

## Public Python API

Install the package:

```bash
pip install leo-video-creator
```

Import the stable API from `leo_video_creator`. `leo_video_pipeline` is the implementation package and
is not the recommended application integration boundary.

```python
from dotenv import load_dotenv

from leo_video_creator import VideoJobRequest, open_creator

load_dotenv()

request = VideoJobRequest.from_directory(
    "sample/input1",
    topic="What is a customer data platform?",
    content_type="learning",
    distribution_type="short_form",
    language="en",
    source_notes="Explain a customer data platform using only the supplied evidence.",
)

with open_creator() as creator:
    submission = creator.submit(request)
    result = creator.execute(submission.job_id)
    print(submission.model_dump())
    print(result.model_dump())
```

`open_creator` owns and closes the job store and LangGraph checkpointer. Keep it open for the
complete operation instead of retaining the returned `creator` after the `with` block.

### Lifecycle methods

| Method | Behavior | Common use |
|---|---|---|
| `submit(request)` | Validates and persists a deterministic job, returning its ID and status. | API/orchestrator producer. |
| `execute(job_id)` | Executes, resumes, or returns a validated cached result. | Worker/orchestrator task. |
| `run(request)` | Calls `submit` and then `execute`. | In-process scripts and a single execution step. |
| `deliver(job_id, output)` | Calls `execute`, then atomically copies final files to requested paths. | Publish final outputs outside the artifact store. |

Markdown scripts can enter the same lifecycle without regenerating narration or visuals:

```python
from leo_video_creator import VideoJobRequest, open_creator

request = VideoJobRequest.from_script("sample/input9/video-script.md")

with open_creator() as creator:
    result = creator.run(request)
```

The equivalent CLI command is:

```bash
leo-video-creator --script ./sample/input9/video-script.md
```

`Input dir` and relative music paths are resolved from the script's directory. Script mode persists
the authored narration and visual plans, disables generated summary scenes, and bypasses the LLM
planning stages. TTS and media rendering are still required.

`submit` accepts either a `VideoJobRequest` or a mapping. A mapping is validated as a
`VideoJobRequest` before it reaches the application service. `Settings` and `VideoJobRequest` are
immutable. To override a setting without mutating the original object, pass a `settings` value or
`setting_overrides` to `open_creator`.

`execute` returns a `VideoJobResult`. Its `video` and `voiceover` fields are artifact-store keys
until `deliver` is used. `deliver` returns the resolved output path for the MP4 and writes the
voiceover beside it as `narration_full.mp3`.

```python
with open_creator(
    storage_backend="sqlite",
    sqlite_path=".video_store/developer.sqlite3",
    artifact_dir=".video_store",
) as creator:
    submission = creator.submit(request)
    delivered = creator.deliver(
        submission.job_id,
        "output/customer-data-platform.mp4",
    )
```

The distribution includes PEP 561 typing markers for editor and static type-checker support.

Detail scenes use classified fitting policies. Infographics, charts, screenshots, illustrations,
and documents are contained without cropping; photography may use a controlled cover crop.
`DETAIL_TITLE_ZONE`, `DETAIL_IMAGE_BOTTOM`, and `DETAIL_IMAGE_PADDING` configure the title,
source-image, and subtitle-safe regions. Content-rich detail images are always rendered with a
static camera to avoid zooming across their edges.

Narration language is enforced from `JobSpec.language`, independently of OCR or image text.
Provider prompts treat English or other source-language image text as evidence, not speech, and
require numbers and units to be written in the target language. Before TTS, Vietnamese integer
tokens are additionally converted to Vietnamese number words as a defensive safeguard.

`VideoJobRequest` defaults to the package's sample `SourceMetadata` when `source_metadata` is
omitted. Production applications should pass explicit attribution, closing-card text, and music
policy instead of relying on that sample. `email` and `website` are optional: null, blank, or
omitted values are stored as absent and their opening-credit rows are not rendered. When a custom
source-metadata file omits either field, the packaged/default contact value is not inherited.

The closing `final_title` and `call_to_action` are presentation text rather than generated source
evidence. Narration generation localizes both values into `JobSpec.language` and persists them as
`closing_title` and `closing_call_to_action` in `narration_plan.json`. `render_scenes` uses those
localized values for the closing card, so the generated narration, summary, and final CTA remain in
one language even when the original source-metadata text uses another language. Preserve names,
product terms, URLs, facts, and the intended CTA meaning in the source values; translation is a
render prerequisite, not an evidence-generation step.

## FastAPI

Install FastAPI's multipart support in addition to the package:

```bash
pip install fastapi uvicorn python-multipart
```

This example accepts uploads, persists a job immediately, and starts generation with FastAPI
background tasks:

```python
from typing import Annotated

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from leo_video_creator import VideoInput, VideoJobRequest, VideoJobSubmission, open_creator

load_dotenv()
app = FastAPI(title="LEO Video API")


def execute_job(job_id: str) -> None:
    with open_creator() as creator:
        creator.execute(job_id)


def submit_job(request: VideoJobRequest) -> VideoJobSubmission:
    with open_creator() as creator:
        return creator.submit(request)


def load_job(job_id: str) -> dict[str, object]:
    with open_creator() as creator:
        record = creator.service.jobs.get(job_id)
        return {
            "job_id": record.job_id,
            "status": record.status,
            "attempts": record.attempts,
            "error": record.error,
            "result": record.result,
        }


@app.post("/videos", status_code=202, response_model=VideoJobSubmission)
async def create_video(
    background_tasks: BackgroundTasks,
    topic: Annotated[str, Form()],
    images: Annotated[list[UploadFile], File()],
    content_type: Annotated[str, Form()] = "learning",
    distribution_type: Annotated[str, Form()] = "long_form",
    language: Annotated[str, Form()] = "vi",
    source_notes: Annotated[str, Form()] = "",
) -> VideoJobSubmission:
    try:
        request = VideoJobRequest(
            topic=topic,
            images=tuple(
                VideoInput(
                    name=upload.filename or "upload",
                    content=await upload.read(),
                )
                for upload in images
            ),
            content_type=content_type,
            distribution_type=distribution_type,
            language=language,
            source_notes=source_notes,
        )
    except ValidationError as error:
        raise HTTPException(
            status_code=422,
            detail=error.errors(include_url=False),
        ) from error

    try:
        submission = await run_in_threadpool(submit_job, request)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    background_tasks.add_task(execute_job, submission.job_id)
    return submission


@app.get("/videos/{job_id}")
async def get_video(job_id: str) -> dict[str, object]:
    try:
        return await run_in_threadpool(load_job, job_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="Unknown video job") from error
```

Run it with:

```bash
uvicorn app:app
```

Submit a job:

```bash
curl -X POST http://127.0.0.1:8000/videos \
  -F 'topic=How vector search works' \
  -F 'content_type=learning' \
  -F 'distribution_type=short_form' \
  -F 'language=en' \
  -F 'images=@photos/cover.png'
```

Keep the synchronous pipeline work off FastAPI's event loop. The `run_in_threadpool` calls above do
that for submission and status checks, and Starlette runs synchronous background tasks in its
thread pool. For production, enforce authentication, request and upload limits, and a total job
timeout at the application or reverse-proxy boundary.

FastAPI `BackgroundTasks` are tied to the current process and are not durable. A process restart
loses queued callbacks. Use the `POST /videos` pattern only as a single-process convenience; for a
production queue, make the endpoint call `submit` and let a broker, Dagster, Airflow, or another
worker call `execute(job_id)`.

## Dagster

Install Dagster separately:

```bash
pip install dagster dagster-webserver
```

A Dagster asset can keep the request, deterministic identity, resumable execution, and result
metadata in one materialization:

```python
import os

from dagster import AssetExecutionContext, Definitions, MetadataValue, asset

from leo_video_creator import VideoJobRequest, open_creator


@asset(description="Generate a video from a stable input directory")
def narrated_video(context: AssetExecutionContext) -> dict[str, object]:
    request = VideoJobRequest.from_directory(
        os.environ["VIDEO_INPUT_DIR"],
        topic=os.environ["VIDEO_TOPIC"],
        content_type="business_report",
        distribution_type="short_form",
        language="en",
        source_notes=os.environ.get("VIDEO_SOURCE_NOTES", ""),
    )

    with open_creator(
        storage_backend="postgres",
        database_url=os.environ["DATABASE_URL"],
        artifact_dir=os.environ["ARTIFACT_DIR"],
    ) as creator:
        result = creator.run(request)

    context.add_output_metadata({
        "job_id": MetadataValue.text(result.job_id),
        "segments": MetadataValue.int(result.segments),
        "duration_seconds": MetadataValue.float(result.duration),
        "video_artifact": MetadataValue.text(result.video),
        "voiceover_artifact": MetadataValue.text(result.voiceover),
    })
    return result.model_dump()


defs = Definitions(assets=[narrated_video])
```

Dagster may rerun the same asset safely: the same inputs produce the same job ID, and `execute`
returns an existing valid result or resumes incomplete work. For a partitioned or date-specific
video, set `revision=context.partition_key` only when the asset is actually partitioned. Dagster
outputs should contain the result dictionary or job ID, not image bytes or large media.

## Airflow

For Airflow, separate durable registration from execution so retries and monitoring map naturally
to TaskFlow tasks. The example uses the Airflow 3 public SDK imports. On Airflow 2, import `dag`
and `task` from `airflow.decorators` and `get_current_context` from `airflow.operators.python`.

```python
import os
from datetime import timedelta

import pendulum
from airflow.sdk import dag, get_current_context, task

from leo_video_creator import VideoJobRequest, open_creator


def submit_video_job() -> str:
    request = VideoJobRequest.from_directory(
        os.environ["VIDEO_INPUT_DIR"],
        topic=os.environ["VIDEO_TOPIC"],
        content_type="news_analysis",
        distribution_type="long_form",
        language="en",
        source_notes=os.environ.get("VIDEO_SOURCE_NOTES", ""),
        revision=get_current_context()["run_id"],
    )
    with open_creator(
        storage_backend="postgres",
        database_url=os.environ["DATABASE_URL"],
        artifact_dir=os.environ["ARTIFACT_DIR"],
    ) as creator:
        return creator.submit(request).job_id


@dag(
    schedule="@daily",
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,
    default_args={
        "retries": 2,
        "retry_delay": timedelta(minutes=5),
    },
    tags=["leo-video"],
)
def leo_video_dag():
    @task
    def register_video() -> str:
        return submit_video_job()

    @task
    def render_video(job_id: str) -> dict[str, object]:
        with open_creator(
            storage_backend="postgres",
            database_url=os.environ["DATABASE_URL"],
            artifact_dir=os.environ["ARTIFACT_DIR"],
        ) as creator:
            return creator.execute(job_id).model_dump()

    render_video(register_video())


leo_video = leo_video_dag()
```

The `run_id` revision intentionally creates a fresh job for each DAG run. Remove `revision` if
identical daily inputs should reuse the same deterministic job. The registration task is retried
safely with the same `run_id`; the render task passes only the job ID and reuses durable state.

Configure Airflow `execution_timeout` to a limit appropriate for the selected models and video
length. Pass provider credentials through the deployment's secret backend, not Python literals or
XCom values. The Airflow DAG file should only declare tasks; do not perform FFmpeg or provider work
at module import time.

## Worker deployment requirements

Dagster, Airflow, FastAPI workers, and CLI processes all use the same durable contract:

- Use `postgres` with `DATABASE_URL` for multiple independent worker processes. SQLite is suitable
  for local or single-host coordination but is not a distributed queue.
- Use one `ARTIFACT_DIR` path on shared storage that every worker can read and write. PostgreSQL
  stores job metadata and checkpoints; it does not store image, audio, or MP4 bytes.
- Do not use `memory` storage across processes. Each process has a separate job store and lock set.
- Mount provider credentials, fonts, FFmpeg, and `ffprobe` into each worker image.
- Pass only job IDs and small result dictionaries between web requests, Dagster, or Airflow. Do
  not serialize uploaded images or generated media through their metadata stores.
- Keep job-level retry semantics at the orchestrator and provider retry semantics in the pipeline.
  Resubmitting a failed identical request requeues it, and per-job locks reject duplicate execution
  with `JobBusy`.

## Provider configuration

| Language/vision provider | Speech provider | Configuration |
|---|---|---|
| Gemini Developer API | Google Cloud TTS | `AI_PROVIDER=google`, `GEMINI_API_KEY=...`, `TTS_PROVIDER=google` |
| Vertex AI | Google Cloud TTS | `AI_PROVIDER=google`, Gemini key empty, ADC configured, `TTS_PROVIDER=google` |
| OpenAI | OpenAI | `AI_PROVIDER=openai`, `OPENAI_API_KEY=...`, `TTS_PROVIDER=openai` |
| Anthropic | OpenAI, Google, or OpenRouter | `AI_PROVIDER=anthropic`, `ANTHROPIC_API_KEY=...`, explicit `TTS_PROVIDER` |
| OpenRouter | OpenRouter | `AI_PROVIDER=openrouter`, `OPENROUTER_API_KEY=...`, `TTS_PROVIDER=openrouter` |
| OpenRouter | Google Cloud TTS | OpenRouter credentials plus Google project configuration |

Direct SDK environment variables:

```dotenv
OPENAI_BASE_URL=
OPENAI_MODEL=gpt-5-mini
OPENAI_REASONING=true
OPENAI_TTS_MODEL=gpt-4o-mini-tts
OPENAI_TTS_VOICE=coral
ANTHROPIC_BASE_URL=
ANTHROPIC_MODEL=claude-sonnet-4-5
ANTHROPIC_MAX_TOKENS=16384
ANTHROPIC_THINKING=true
```

Disable `OPENAI_REASONING` or `ANTHROPIC_THINKING` when the selected model does not support
reasoning. The shared pipeline retry layer still applies to provider timeouts and transient HTTP
responses.

OpenRouter environment variables include:

```dotenv
OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
OPENROUTER_MODEL=google/gemini-3.8-flash
TTS_PROVIDER=openrouter
OPENROUTER_TTS_MODEL=google/gemini-2.5-flash-tts
OPENROUTER_PCM_RATE=24000
OPENROUTER_REASONING=true
```

OpenRouter speech uses raw PCM audio, so `OPENROUTER_PCM_RATE` should match the returned sample
rate. TTS providers resolve voices independently:

| Model family | Voice handling | Language handling |
|---|---|---|
| Google Cloud Gemini TTS | Uses the configured named voice; default `TTS_VOICE=Kore` is female. | Sends the job locale to Google and adds a no-translation language directive to the voice prompt. |
| OpenAI speech | Uses `OPENAI_TTS_VOICE` when the request does not name an OpenAI voice. | Adds the exact job language and locale to speech instructions. |
| `qwen/qwen-audio-3.1-tts-next` | No named voice is sent. Each utterance requests a consistent female adult speaker. | Prepends the exact job language and locale and forbids translation. |
| `qwen/qwen-audio-3.1-tts-flash` | Uses a compatible Qwen named voice; the default mapping selects a Vietnamese voice for `vi-VN` and a multilingual Qwen voice otherwise. | Sends only the validated narration sentence as `input`; control prose is intentionally excluded so the model does not speak its own English instructions. |
| Other OpenRouter TTS models | Uses `TTS_VOICE` as a catalog voice when supported. | Adds the exact job language, locale, and no-translation rule to `instructions`. |

Narration and localized closing-card text are validated before synthesis and rendering. Keep an
explicit `language` value on the job so voice selection, narration, subtitles, scene text, closing
title, CTA, and TTS direction remain aligned.

## Storage and jobs

The CLI stores generated artifacts under `ARTIFACT_DIR`, which defaults to `.video_store/`.

| `STORAGE_BACKEND` | Job and checkpoint state | Use case |
|---|---|---|
| `memory` | Process memory only | Ephemeral single-process runs |
| `sqlite` | `SQLITE_PATH` and related SQLite files | Durable local runs |
| `postgres` | `DATABASE_URL` | Shared durable database state |

SQLite is the default local backend:

```dotenv
STORAGE_BACKEND=sqlite
SQLITE_PATH=.video_store/state.sqlite3
```

If `STORAGE_BACKEND` is omitted, `DATABASE_URL` selects PostgreSQL; otherwise the runtime falls
back to SQLite.

Job IDs are deterministic for the same immutable job specification. Input hashes, provider settings,
source metadata, and `revision` affect the identity. `closing_title` and `closing_call_to_action`
are produced during generation, so changes to the localization prompt or closing-render behavior
also require cache invalidation. Set `PIPELINE_VERSION` in `.env` (or `.env.example` for the template
default) when code or prompt changes should make existing inputs produce different outputs.

Job status values are:

| Status | Meaning |
|---|---|
| `queued` | Registered and ready for `execute`. |
| `running` | A worker currently holds the per-job lock. |
| `succeeded` | The result and all required artifacts passed integrity validation. |
| `failed` | The last execution raised an error; the stored error is available through the job record. |

Submitting the same request is idempotent. A missing job is created with `created=True`; an existing
job is returned with `created=False`; and resubmitting a failed job requeues it. A worker may execute
an already-succeeded job to obtain its validated cached result.

For optional PostgreSQL:

```dotenv
STORAGE_BACKEND=postgres
DATABASE_URL=postgresql://postgres:password@localhost:5433/agent_video
```

Start it with:

```bash
docker compose up -d
```

## Tests

Install development dependencies and run tests:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
pytest
ruff check .
```

Tests use fake AI providers and cover memory and SQLite storage by default. PostgreSQL variants are
collected only when `TEST_DATABASE_URL` points to a disposable test database:

```bash
export TEST_DATABASE_URL=postgresql://postgres:password@localhost:5433/agent_video
pytest
```

Unset `TEST_DATABASE_URL` to keep the normal local suite fast and exclude PostgreSQL cases. The test
database may be modified or reset by the test suite; never point `TEST_DATABASE_URL` at a production
database. FFmpeg integration tests require FFmpeg with libass:

```bash
pytest -m "not integration"
```

## Package build

The distribution name is `leo-video-creator`; the import package remains `leo_video_creator`.

```bash
./shell/build.sh
```

Build artifacts are written to `dist/`. The wheel and source distribution use the package metadata,
dependencies, console entry points, and package resources in `pyproject.toml`.

## Troubleshooting

- **`ffmpeg` or `ffprobe` not found:** install both executables and add them to `PATH`.
- **Missing subtitles filter:** install an FFmpeg build compiled with `libass`.
- **Google reports a missing project:** set `GOOGLE_CLOUD_PROJECT` and configure ADC.
- **Google reports an expired refresh token:** set `GEMINI_API_KEY` or refresh ADC.
- **Google service-account ADC fails:** verify `GOOGLE_APPLICATION_CREDENTIALS` and provider IAM.
- **OpenAI or Anthropic reports a missing API key:** set `OPENAI_API_KEY` or `ANTHROPIC_API_KEY`.
- **Anthropic reports no TTS provider:** set `TTS_PROVIDER` to `openai`, `google`, or `openrouter`.
- **OpenRouter reports a missing API key:** set `OPENROUTER_API_KEY` in `.env` or the environment.
- **A job reports `JobBusy`:** another process is already executing that job; check its current
  status or allow the existing worker to finish rather than deleting the lock.
- **A job succeeds in one worker but artifacts are missing in another:** mount the same
  `ARTIFACT_DIR` on both workers; PostgreSQL does not contain the media files.
- **A new API or orchestrator process gets different job IDs:** compare input bytes, request fields,
  generation settings, `revision`, and `PIPELINE_VERSION` across processes.
