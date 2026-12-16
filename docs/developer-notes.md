# Developer Notes

[Back to README](../README.md)

This guide covers local setup, provider configuration, storage, testing, packaging, and
troubleshooting. For system design and data flow, see [Architecture](architecture.md).

## Requirements

- Python 3.11 or newer
- FFmpeg and `ffprobe`, with FFmpeg's `libass` subtitles filter
- Credentials for at least one configured AI provider
- Docker Compose only for the optional PostgreSQL backend

Input images can be JPG, JPEG, PNG, WebP, BMP, TIFF, TIF, or AVIF. The default maximum is 40 images per
job. Set `MAX_IMAGES` in `.env.example` or the environment to change it.

## Setup

```bash
./setup-dev.sh
```

The setup script:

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

For Vertex AI, leave `GEMINI_API_KEY` empty and configure Google Application Default Credentials:

```bash
gcloud auth application-default login --project your-gcp-project-id
```

To mix providers, set `AI_PROVIDER` and `TTS_PROVIDER` independently. Google Cloud TTS still requires
Google project configuration and credentials.

## CLI usage

```bash
./create-video.sh \
  --source-metadata sample/input/source-metadata.json
```

The included real sample is stored under `sample/input/`. `source-metadata.json` contains the
topic, source notes, content and distribution settings, closing card, and output path. The PNG and
AVIF files are the source images.

Command-line options take precedence over metadata values. Relative metadata paths resolve from
the metadata file's directory.

Common CLI options include:

| Option | Description |
|---|---|
| `--source-metadata FILE` | Load attribution and request defaults. |
| `--input-dir DIR` | Source image directory. |
| `--topic TEXT` | Required video topic. |
| `--keywords WORD...` | Optional keywords for content selection. |
| `--source-notes TEXT` | Optional source context. |
| `--output FILE` | MP4 output path. |
| `--content-type TYPE` | Editorial strategy. |
| `--distribution-type TYPE` | `long_form` or `short_form`. |
| `--language CODE` | Narration language. |
| `--voice NAME` | TTS voice override. |
| `--provider NAME` | `google` or `openrouter`. |
| `--tts-provider NAME` | Speech provider. |
| `--storage-backend NAME` | `memory`, `sqlite`, or `postgres`. |
| `--revision TEXT` | Change the deterministic job identity. |
| `--overwrite` | Generate a fresh revision and replace the requested output. |
| `--job-id ID` | Execute or resume an existing job. |

## Python and FastAPI usage

Install the package:

```bash
pip install leo-video-creator
```

Use `open_creator` for a configured context:

```python
from leo_video_creator import VideoJobRequest, open_creator

request = VideoJobRequest(
    topic="What is a customer data platform?",
    content_type="learning",
    distribution_type="short_form",
    language="en",
)

with open_creator(
    storage_backend="sqlite",
    sqlite_path=".video_store/developer.sqlite3",
    artifact_dir=".video_store",
) as creator:
    result = creator.run(request)
```

FastAPI can convert uploads into `VideoInput` objects and call `creator.run(request)`. Run FastAPI
with the same environment, credentials, FFmpeg, storage, and artifact configuration as the CLI.

Use Python 3.11 or newer for development and package builds.

## Provider configuration

| Language/vision provider | Speech provider | Configuration |
|---|---|---|
| Gemini Developer API | Google Cloud TTS | `AI_PROVIDER=google`, `GEMINI_API_KEY=...`, `TTS_PROVIDER=google` |
| Vertex AI | Google Cloud TTS | `AI_PROVIDER=google`, Gemini key empty, ADC configured, `TTS_PROVIDER=google` |
| OpenRouter | OpenRouter | `AI_PROVIDER=openrouter`, `OPENROUTER_API_KEY=...`, `TTS_PROVIDER=openrouter` |
| OpenRouter | Google Cloud TTS | OpenRouter credentials plus Google project configuration |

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
| `qwen/qwen-audio-3.1-tts-next` | No named voice is sent. Each utterance requests a consistent female adult speaker. | Prepends the exact job language and locale and forbids translation. |
| `qwen/qwen-audio-3.1-tts-flash` | Uses a compatible Qwen named voice; the default mapping selects a Vietnamese voice for `vi-VN` and a multilingual Qwen voice otherwise. | Uses the already validated narration text; Qwen Flash detects the language from that text. |
| Other OpenRouter TTS models | Uses `TTS_VOICE` as a catalog voice when supported. | Adds the exact job language, locale, and no-translation rule to `instructions`. |

Narration language is validated before synthesis. Keep an explicit `language` value on the job so
voice selection, narration, subtitles, and TTS direction remain aligned.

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
and `revision` affect the identity. Update `PIPELINE_VERSION` in `video_pipeline/jobs.py` when code
changes should make existing inputs produce different outputs.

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

Tests use fake AI providers and cover memory, SQLite, and PostgreSQL storage. PostgreSQL variants
require `TEST_DATABASE_URL`. FFmpeg integration tests require FFmpeg with libass:

```bash
pytest -m "not integration"
```

Use a disposable test database. Never point tests at a production database.

## Package build

The distribution name is `leo-video-creator`; the import package remains `leo_video_creator`.

```bash
./build.sh
```

Build artifacts are written to `dist/`. The wheel and source distribution use the package metadata,
dependencies, console entry points, and package resources in `pyproject.toml`.

## Troubleshooting

- **`ffmpeg` or `ffprobe` not found:** install both executables and add them to `PATH`.
- **Missing subtitles filter:** install an FFmpeg build compiled with `libass`.
- **Google reports a missing project:** set `GOOGLE_CLOUD_PROJECT` and configure ADC.
- **Google reports an expired refresh token:** set `GEMINI_API_KEY` or refresh ADC.
- **Google service-account ADC fails:** verify `GOOGLE_APPLICATION_CREDENTIALS` and provider IAM.
- **OpenRouter reports a missing API key:** set `OPENROUTER_API_KEY` in `.env` or the environment.
