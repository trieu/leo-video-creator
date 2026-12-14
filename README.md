# Audio-first video pipeline

LangGraph builds one video; Dagster decides when and how often; Postgres remembers; S3/MinIO holds
every input and output.

```text
video_pipeline/     ai/ (providers), prompts, pipeline (LangGraph), service, audio, visuals, assembler
orchestration/dagster/   definitions, jobs, schedules, sensors, resources
storage/            base (interfaces, local), s3, postgres
```

Requires Python 3.11+, FFmpeg with libass, and an OpenRouter key or Google Cloud credentials.

## Quick start (local, no infrastructure)

```bash
./dev_start.sh --input-dir photos --topic "What is a CDP" --language vi
```

On its first run, the script copies `.env.example` to `.env`, creates `.venv`, installs
`requirements-dev.txt`, and starts `main.py`. Set your AI credentials in `.env` and leave the
storage lines commented out for local mode.

Artifacts go to `.video_store/`. Running the same command again returns the same video without new
AI calls. Use `--revision 2` to force a new one.

## Orchestrated (Postgres + MinIO/S3 + Dagster)

```bash
# uncomment the storage lines in .env, then:
docker compose up -d
export DAGSTER_HOME=$PWD
set -a; source .env; set +a
dagster dev -m orchestration.dagster.definitions      # UI at http://localhost:3000
python main.py --input-dir photos --topic "What is a CDP" --submit-only
```

| Ways to request a video | |
|---|---|
| CLI | `--submit-only` queues; `--job-id vid-...` runs or resumes one job here |
| S3 inbox | upload images, then `inbox/name.json`: `{"topic": "...", "images": ["inbox/x/1.png"]}` |

Inbox manifests also take `keywords`, `video_type`, `language`, `voice`, `source_notes`, `music`
(an S3 key) and `revision`. Keys are relative to `S3_PREFIX`.

## How duplicates and rework are prevented

| Layer | Mechanism |
|---|---|
| Job ID | SHA-256 of topic, options, input file contents and output settings |
| Submission | `INSERT ... ON CONFLICT DO NOTHING` |
| Execution | Postgres advisory lock per job, released automatically if the worker dies |
| Workflow | LangGraph `PostgresSaver`, `thread_id = job_id`, written before the next node starts |
| Nodes | Skip when their artifact exists; rendering resumes per scene, TTS per sentence |

A call that returns just before a crash, but before its artifact is saved, is paid for again.
Settings are frozen into the job at submit time, so all workers render it the same way. Bump
`PIPELINE_VERSION` when a code change should produce new videos.

## Recovery

- **Step error:** Dagster retries the op 3 times, resuming at the failed node.
- **Still failing:** a schedule requeues it every 30 minutes, up to `VIDEO_MAX_ATTEMPTS`.
- **Killed worker:** `orphaned_jobs_sensor` sees `running` with a free lock, closes the dead run and
  requeues the job.

LangGraph tables and `video_jobs` live in the `video` database; Dagster run history in `dagster`.
Nothing deletes old artifacts, so add an S3 lifecycle rule. `cache/tts/` is shared between jobs.

## Artifacts per job (`jobs/<job_id>/`)

`inputs/`, `vision.json`, `content.json`, `narration_plan.json`, `visual_plan.json`, `audio/`,
`render/`, `video.mp4`, `subtitles.ass`, `usage.json`, `result.json`

## AI providers

`AI_PROVIDER=google|openrouter`; `TTS_PROVIDER` may differ. OpenRouter speech is raw PCM, assumed
`OPENROUTER_PCM_RATE` (24000). To add a vendor, subclass `ai.LLMProvider` / `ai.TTSProvider` and
register it in `video_pipeline/ai/__init__.py`. A new LLM task subclasses `prompts.PromptTask`.

## Tests

```bash
pip install -r requirements-dev.txt
pytest                       # in-memory backends; AI is faked
TEST_DATABASE_URL=postgresql://video:video@localhost:5432/video \
TEST_S3_ENDPOINT_URL=http://localhost:9000 \
AWS_ACCESS_KEY_ID=minio AWS_SECRET_ACCESS_KEY=change-me-please pytest   # also real Postgres + S3
ruff check .
```

Use a disposable database for tests: queued test jobs would be picked up by a running Dagster daemon.
