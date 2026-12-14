# Agent Video Pipeline

Turn a topic and a folder of images into a narrated, captioned video. The pipeline analyzes the
images, develops a fact-grounded story, writes narration, plans visuals, generates speech, renders
scenes, and assembles the final video with synchronized subtitles and optional background music.

LangGraph runs the generation workflow. The command-line interface supports local development;
Dagster, PostgreSQL, and S3-compatible storage are available for durable, queued jobs.

## Requirements

- Python 3.11 or newer
- FFmpeg and `ffprobe`, with FFmpeg's `libass` subtitles filter
- Credentials for at least one configured AI provider:
  - Google Vertex AI and Google Cloud Text-to-Speech, or
  - OpenRouter
- Docker Compose, only if using the local PostgreSQL and MinIO services

Input images can be `.jpg`, `.jpeg`, `.png`, `.webp`, `.bmp`, `.tif`, or `.tiff`. The default
maximum is 40 images per job; see `MAX_IMAGES` in `.env.example`.

## Quick start

Create the development environment and local configuration:

```bash
./setup-dev.sh
```

`setup-dev.sh` creates `.env` from `.env.example`, creates `.venv`, installs
`requirements-dev.txt`, and starts/configures PostgreSQL with `pgsql18_vector`. Edit `.env` and
configure the provider credentials you plan to use. For example, for OpenRouter:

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
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py --input-dir photos --topic "What is a customer data platform?" --language en
```

The CLI writes the video to `output/video.mp4` by default and writes the full narration beside it
as `narration_full.mp3`. It creates parent output directories as needed.
The opening scene displays the source credit from `source-metadata.json`: author, email, and
website. Update that file before production renders to change the attribution for new jobs.
The final scene centers `final_title` as the brand, displays `call_to_action`, and adds a small
generation date/time. Set `FINAL_SCENE_SECONDS` to control its duration.

Independent scenes render concurrently. `RENDER_WORKERS` limits parallel FFmpeg jobs per video,
and `RENDER_CPU_THREADS` limits the total CPU budget for that video. A value of `0` auto-detects
available CPUs; FFmpeg threads are divided across workers automatically. For example:

```dotenv
RENDER_WORKERS=2
RENDER_CPU_THREADS=8
```

With these values, each of two concurrent renderers receives at most four FFmpeg CPU threads.

## CLI options

| Option | Description |
|---|---|
| `--input-dir DIR` | Directory containing source images. Required unless `--job-id` is used. |
| `--topic TEXT` | Video topic. Required unless `--job-id` is used. |
| `--keywords WORD...` | Optional keywords to guide the content. |
| `--source-notes TEXT` | Optional source context for the content. |
| `--output FILE` | Video output path; defaults to `output/video.mp4`. |
| `--type TYPE` | Narrative profile: `learning` (default), `creative_ad`, `business_report`, or `book_summary`. |
| `--language CODE` | Narration language: `vi` (default), `en`, `ja`, `ko`, `zh`, `fr`, `de`, `es`, `th`, or `id`. `vn` is accepted as an alias for Vietnamese and normalized to `vi`. |
| `--voice NAME` | Override the configured text-to-speech voice. |
| `--music FILE` | Optional local background music file. |
| `--provider NAME` | Override `AI_PROVIDER` for this invocation: `google` or `openrouter`. |
| `--tts-provider NAME` | Override `TTS_PROVIDER` for this invocation: `google` or `openrouter`. |
| `--revision TEXT` | Change the job identity to generate a new video from otherwise identical inputs. |
| `-f`, `--force`, `--overwrite` | Generate a fresh job revision and replace the requested output, even if an identical successful job already exists. |
| `--submit-only` | Queue the job for Dagster; requires PostgreSQL and S3-compatible storage. |
| `--job-id ID` | Execute or resume a previously submitted job by ID. |

Example with optional inputs:

```bash
./create-video.sh \
  --input-dir photos \
  --topic "The history of flight" \
  --keywords aviation engineering \
  --source-notes "Focus on the key engineering milestones." \
  --type learning \
  --language en \
  --music music/theme.mp3 \
  --output output/flight.mp4
```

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
OpenRouter speech uses raw PCM audio, so `OPENROUTER_PCM_RATE` should match the returned sample rate.

To use one provider for generation and another for speech, set `AI_PROVIDER` and `TTS_PROVIDER`
separately. For example, using OpenRouter for generation and Google for speech also requires
Google project configuration and credentials.

## Local storage and job behavior

Without `DATABASE_URL` and `S3_BUCKET`, the CLI uses:

- `.video_store/` for input files, intermediate artifacts, and generated outputs
- In-memory job records and LangGraph checkpoints

This mode is intended for local, single-process runs. Artifacts remain on disk between runs, but
job records and checkpoints do not. Use PostgreSQL and S3-compatible storage for durable queued
jobs or multiple workers.

Job IDs are deterministic for the same job specification, including input image contents and
generation settings. A different `--revision` forces a distinct job. Completed pipeline stages
are recognized from their saved artifacts, allowing work to resume without repeating completed
stages. To make a code change produce different outputs for existing inputs, update
`PIPELINE_VERSION` in `video_pipeline/jobs.py`.

## Durable runs with Dagster, PostgreSQL, and Silo/MinIO

The included Compose setup can start `pgsql18_vector` for PostgreSQL/PostGIS and Silo/MinIO for
object storage. `setup-dev.sh` checks `pgsql18_vector`: it starts an existing stopped container or
creates and starts it from Compose, then ensures `agent_video` and `dagster` exist. It is for local
development; replace the sample credentials before using shared or production infrastructure.

1. In `.env`, configure the storage settings for the Compose services:

   ```dotenv
   PG_DSN=postgresql://postgres:password@localhost:5433/agent_video
   DATABASE_URL=postgresql://postgres:password@localhost:5433/agent_video
   DAGSTER_PG_URL=postgresql://postgres:password@localhost:5433/dagster
   S3_BUCKET=videos
   S3_ENDPOINT_URL=http://localhost:9000
   S3_CREATE_BUCKET=true
   ```

   Keep `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` aligned with `MINIO_ROOT_USER` and
   `MINIO_ROOT_PASSWORD`. `.env.example` includes the values for the local Silo/MinIO-compatible
   service. Silo is an S3-compatible replacement for the containerized MinIO service; set
   `SILO_VERSION` to pin a specific release. For AWS S3, omit `S3_ENDPOINT_URL` and provision the
   bucket with your infrastructure tooling.

2. Start the services:

   ```bash
   docker compose up -d
   ```

3. Activate the Python environment, export `.env` settings for Dagster, and start its UI:

   ```bash
   source .venv/bin/activate
   set -a
   source .env
   set +a
   export DAGSTER_HOME="$PWD"
   dagster dev -m orchestration.dagster.definitions
   ```

   Dagster uses the repository's `dagster.yaml` for its PostgreSQL run history and concurrency
   settings. The UI is available at <http://localhost:3000>.

4. In another terminal, with the same environment variables exported, submit a job:

   ```bash
   source .venv/bin/activate
   set -a
   source .env
   set +a
   python main.py --input-dir photos --topic "What is a CDP?" --submit-only
   ```

Dagster's queued-job sensor launches submitted jobs. The workflow includes retry and recovery
handling for failed or interrupted runs. `VIDEO_MAX_ATTEMPTS` controls the requeue limit, and
`VIDEO_RETRY_DELAY` sets the initial Dagster retry delay.

## S3 inbox requests

When using S3 or MinIO with Dagster, the inbox sensor can create jobs from JSON manifests. Upload
the input images, then upload a manifest under `inbox/`, for example:

```json
{
  "topic": "What is a customer data platform?",
  "images": ["inbox/cdp/01.png", "inbox/cdp/02.png"],
  "keywords": ["data", "customers"],
  "video_type": "learning",
  "language": "en",
  "voice": "Kore",
  "source_notes": "Explain the concept for a general audience.",
  "music": "music/background.mp3",
  "revision": ""
}
```

Only `topic` and `images` are needed. Optional fields are `keywords`, `video_type`, `language`,
`voice`, `source_notes`, `music` (an S3 key), and `revision`. Object keys are relative to
`S3_PREFIX`.

## Where outputs are stored

The artifact store organizes each job under `jobs/<job_id>/`. It contains the original inputs,
intermediate analysis and plans, audio, rendered scenes, subtitles, usage data, and final video.
The CLI also downloads the final MP4 and narration MP3 to the paths specified by `--output`.

## Development and tests

Install the development dependencies and run the test suite:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
pytest
ruff check .
```

The tests use fake AI providers. Tests that require PostgreSQL and S3-compatible storage are
skipped unless `TEST_DATABASE_URL` and `TEST_S3_ENDPOINT_URL` are set. FFmpeg integration tests
require FFmpeg with `libass`; to omit tests marked as integration, run:

```bash
pytest -m "not integration"
```

Use disposable test databases and buckets. Do not point tests at a database or bucket used by a
running Dagster deployment.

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
- **`--submit-only` rejects the storage configuration:** set both `DATABASE_URL` and `S3_BUCKET`;
  queued jobs require durable storage.
