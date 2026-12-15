# LEO Video Creator

Turn a topic and a folder of images into a narrated, captioned video. The pipeline analyzes the
images, develops a fact-grounded story, writes narration, plans visuals, generates speech, renders
scenes, and assembles the final video with synchronized subtitles and optional background music.

LangGraph runs the generation workflow. The CLI executes one job synchronously, persists completed
stages for recovery, and stores generated artifacts in a local directory.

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

Use Python 3.11 or newer for setup, development, and package builds. `setup-dev.sh` and
`build.sh` validate the selected interpreter and stop with an actionable error when the runtime
is too old.

The CLI writes the video to `output/video.mp4` by default and writes the full narration beside it
as `narration_full.mp3`. It creates parent output directories as needed.
Delivery paths are validated before rendering: an output cannot overwrite an input image,
`source-metadata.json`, `.env`, project configuration, or executable script, and it cannot be
placed inside `--input-dir`. Use a distinct name for the MP4 output; if `--output` ends in
`narration_full.mp3`, the command rejects the collision instead of overwriting the video.
Generated files are staged beside the destination and replaced atomically.
The opening scene displays the source credit from `source-metadata.json`: author, email, and
website. Update that file before production renders to change the attribution for new jobs. The
same JSON file can contain request defaults, so a complete run can be invoked with one option.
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
| `--source-metadata FILE` | Load attribution and request defaults from a JSON file. |
| `--input-dir DIR` | Directory containing source images. Required unless supplied by metadata or `--job-id`. |
| `--topic TEXT` | Video topic. Required unless supplied by metadata or `--job-id`. |
| `--keywords WORD...` | Optional keywords to guide the content. |
| `--source-notes TEXT` | Optional source context for the content. |
| `--output FILE` | Video output path; defaults to `output/video.mp4`. |
| `--type TYPE` | Narrative profile: `learning` (default), `creative_ad`, `business_report`, or `book_summary`. |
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
  --type learning \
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
  "type": "learning",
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
generation settings. A different `--revision` forces a distinct job. Completed pipeline stages are
recognized from their marker and referenced artifacts. Missing deliverables cause only the
affected stage to be regenerated. To make a code change produce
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
