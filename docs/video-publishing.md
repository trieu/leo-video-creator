# LEO Video Creator — Two Independent Agentic Pipelines

**Plan version:** 4.0
**Audit date:** 2026-12-26
**Release version:** `0.3.1`
**Implementation status:** Complete YouTube Shorts publishing release. The existing
`text-to-video` pipeline remains unchanged; the new `video-to-social` LangGraph publishes the
committed MP4 to YouTube Shorts.

## 1. Audit conclusion

The plan is suitable for implementation only with the boundaries and platform mappings below.
In particular:

1. LEO has two independent LangGraph products: the existing `text-to-video` pipeline and a new
   `video-to-social` pipeline. The second pipeline must not be added to, called from, or embedded
   in the current generation graph.
2. The output of `text-to-video` may be adapted into the input of `video-to-social`, but that
   handoff is a one-way conversion at an application boundary. The generation graph never depends
   on publishing state.
3. Video generation and publishing must use separate configuration and persistence models.
   Publishing fields must not enter `JobSpec`, because `JobSpec` is hashed to form the generation
   identity.
4. The existing `leo_video_pipeline/schema/job.schema.json` remains the source configuration
   schema for video generation. A new publishing schema validates a later operation against a
   completed `job_id`.
5. This release targets YouTube Shorts only. The schema, models, and adapter do not silently
   enable unimplemented providers.
6. YouTube does not expose a separate Shorts endpoint. The adapter uses `videos.insert`;
   classification follows the current square/vertical shape and duration eligibility rules.
7. The YouTube API reviewed here exposes no general-purpose idempotency key. The application can prevent
   accidental known-state retries, but must move an unknown committed outcome to manual
   reconciliation instead of claiming exactly-once delivery.
8. Current renderer output already meets the normal MP4/H.264/AAC requirements, but publishing
   must probe the completed bytes; it must not trust requested settings.

## 2. Current-code baseline

| Area | Current behavior | Publishing implication |
|---|---|---|
| Generation graph | `VideoPipeline` builds and executes one LangGraph `StateGraph`, with a checkpoint thread keyed by `job_id`. Its state contains only `job_id` and completed node names; artifacts live in `ArtifactStore`. | Preserve this graph and its checkpoints unchanged. Refer to it as pipeline 1: `text-to-video`. |
| Public request | `VideoJobRequest` accepts generation inputs only and forbids extra fields. | Do not add publishing fields to it or to `JobSpec`. |
| CLI configuration | `PipelineRequest` and `leo_video_pipeline/schema/job.schema.json` describe generation configuration. | Keep a publishing command separate, for example `leo-video-creator publish plan ...`. |
| Generation identity | `JobSpec.job_id` hashes an immutable generation specification, including a frozen generation-settings snapshot. | One `job_id` may have multiple publishing revisions; publishing changes must not change the video ID. |
| Completed media | `VideoJobResult.video` is an artifact-store key, or a delivered path when `deliver()` is used. | The explicit handoff converts a succeeded result into a publishing input by resolving the committed MP4 and probing its bytes. |
| Render output | The assembler writes MP4 with `libx264`, AAC, YUV420p, the configured dimensions/fps, and fast-start metadata. | Validate duration, dimensions, codecs, container, frame rate, file size, and A/V streams with FFprobe immediately before upload. |
| Job state | `JobStore` and `video_jobs` track queued/running/succeeded/failed generation state. | Add a separate publish store. A failed upload must never mark a succeeded generation job failed. |
| Artifacts | `ArtifactStore` exposes whole-file reads/writes and `LocalArtifactStore.get_file()` can atomically materialize a file. | Do not use whole-file `get_bytes()` for multi-GB uploads. Add a streaming/materialization port where needed. |
| Locks | SQLite and PostgreSQL implement independent generation-job locks. | Add publishing-record locks with equivalent semantics. Do not reuse the generation lock. |
| Persistence | `storage` supports memory, SQLite, and PostgreSQL. | Add all three publishing stores or explicitly block unsupported combinations. |
| Packaging | `pyproject.toml` discovers `leo_video_pipeline` but not the nested `leo_video_pipeline.publishing` package. | Include the publishing package in package discovery and add packaging tests. |
| Dependencies | Google upload/OAuth libraries already exist in the base dependency list. | Use an injectable Google API client and credential boundary. |
| Web | There is no publishing web app in `0.3.1`. | The Python API and CLI are the supported release surfaces. |

Known current render constraints:

- Default render shape is `1080x1920` at 30 fps.
- Generation dimensions must be even and at least 64 pixels. Platform validation is a separate
  concern and can be stricter.
- The rendered artifact key and delivered path identify the same logical output only at delivery
  time. Publishing records must also store the artifact digest and byte size used for the upload.
- The `JobSpec` settings snapshot is authoritative for reproducibility, not for platform
  acceptance. FFprobe results are authoritative for preflight.

## 3. Normative architecture

LEO exposes two independent agentic LangGraph flows:

| Flow | Input | LangGraph owner | Output | Persistence |
|---|---|---|---|---|
| **1. `text-to-video`** | `VideoJobRequest` or existing CLI/script request | Existing `VideoPipeline` — unchanged | `VideoJobResult`, final MP4, narration, and generation artifacts | Existing `JobStore`, artifact store, and generation checkpoints |
| **2. `video-to-social`** | `VideoToSocialInput` plus approved publishing intent | New `VideoToSocialPipeline`/`PublishingPipeline` | per-platform publishing records and normalized results | New `PublishStore` and publishing checkpoints |

```text
Pipeline 1 — text-to-video (existing; do not modify)

VideoJobRequest
       |
       v
VideoPipeline LangGraph
  analyze -> enrich -> verify -> narrate -> summarize
       -> plan visuals -> audio -> render scenes -> assemble
       |
       v
VideoJobResult
  - job_id
  - committed MP4 artifact
  - voiceover/artifact metadata
  - duration
       |
       | one-way application handoff
       | (never a graph edge or shared LangGraph state)
       v
VideoToSocialInputAdapter
       |
       v
Pipeline 2 — video-to-social (new)

VideoToSocialInput + PublishingIntent
       |
       v
VideoToSocialPipeline LangGraph
  prepare -> preflight -> capabilities -> approve
       -> initialize -> transfer -> poll -> reconcile -> complete
       |
       |
       v
YouTubeAdapter
  videos.insert
  thumbnails.set
  videos.list
       |
       v
PublishStore
```

### Independence invariants

1. Pipeline 1 does not import publishing models, managers, adapters, credentials, or stores.
2. Pipeline 2 does not call generation, rerender, mutate `JobSpec`, or write `video_jobs`.
3. The two graphs use different state types, checkpoint namespaces, record locks, thread IDs,
   and status models.
4. A publishing failure never changes a generation result from `succeeded` to `failed`.
5. A generation retry never retries or duplicates an existing publishing operation.
6. The only shared contract is an immutable `VideoToSocialInput`/artifact manifest created after
   generation succeeds.
7. Composition is owned by the CLI/web application service, for example:
   `text-to-video completion -> adapter -> submit video-to-social`. This is orchestration between
   applications, not a supergraph and not an edge in either pipeline.

### Existing `text-to-video` LangGraph contract

The current `VideoPipeline` remains the generation implementation:

- `State` contains `job_id` and `done` node names.
- The current ordered nodes remain `analyze_images`, `enrich_content`, `verify_content`,
  `write_narration`, `extract_takeaways`, `generate_summary`, `plan_visuals`, `create_audio`,
  `render_scenes`, and `assemble`.
- Checkpoints continue using the generation `job_id` as `thread_id`.
- Artifact validity and stage receipts remain authoritative for resumability.
- `result.json` and the final `video.mp4` are committed before generation succeeds.
- No publishing fields, publishing graph imports, or social credentials may be added to this
  pipeline.

### `text-to-video` to `video-to-social` handoff

Define a separate immutable adapter and input model:

```python
class VideoToSocialInput(BaseModel):
    generation_job_id: str
    artifact_key: str | None
    delivered_path: str | None
    sha256: str
    size_bytes: int
    duration_seconds: float
    mime_type: str
    width: int
    height: int
    fps: float
    video_codec: str
    audio_codec: str
```

Rules:

- `from_video_result` accepts a succeeded generation job and the current `VideoJobResult`;
  it must not accept a queued/running/failed job.
- It resolves the artifact only through `ArtifactStore` or an approved delivered path.
- It computes digest/size and probes actual media properties with FFprobe.
- It never recomputes or changes the generation `job_id`.
- It contains no OAuth, publishing metadata, approval, or platform choice.
- `PublishingConfig` is submitted separately and references this immutable input by generation
  job ID and artifact digest.
- Existing externally supplied video is outside this release train. If added later, it requires
  a separate import service and synthetic source record; it must not pretend to be a completed
  `text-to-video` `job_id`.

### Proposed code layout

```text
leo_video_pipeline/publishing/
    __init__.py             # Public API and exports
    handoff.py              # VideoJobResult -> VideoToSocialInput adapter
    models.py               # Strict publishing-intent and normalized result models
    pipeline.py             # New video-to-social LangGraph and state transitions
    manager.py              # Application facade around the publishing graph
    ports.py                # Publisher, PublishStore, CredentialStore, media-reader protocols
    validation.py           # Cross-platform preflight and intent validation
    registry.py             # Platform factory and injected fake-client registration
    credentials.py          # Credential references and token refresh boundary
    media.py                # FFprobe preflight and bounded file materialization/streaming
    youtube.py              # YouTube Data API adapter
    errors.py               # Typed retryable, permanent, unknown-outcome, approval errors
```

```text
storage/
    publishing.py           # PublishRecord, PublishAuditEvent, and PublishStore contracts
    publishing_memory.py    # In-memory test implementation
    publishing_sqlite.py    # SQLite records, migrations, and non-blocking locks
    publishing_postgres.py  # PostgreSQL records, migrations, and advisory locks
```

### Implemented public surface

- `VideoToSocialInput`
- `PublishingConfig`
- `YouTubePublishConfig`
- `PublishingResult`
- `PlatformPublishResult`
- `VideoToSocialPipeline.build_graph`, `run`, and `resume`
- `PublishingManager.plan`, `approve`, `execute`, `retry`, `status`, and `reconcile`
- `VideoToSocialInput.from_video_result` or an explicit handoff service
- No publishing methods on `VideoCreator` or `VideoService`; callers use a separate publishing
  facade after obtaining the generation result
- CLI commands that operate by generation `job_id` or persisted publishing record ID
- Public exports from both `leo_video_pipeline` and `leo_video_creator`

The CLI publishes work as a separate command tree:

```text
leo-video-creator publish plan --config publishing.json --job-id GENERATION_JOB_ID
leo-video-creator publish plan --config publishing.json --video video-manifest.json
leo-video-creator publish approve RECORD_ID --channel-id ID --channel-title TITLE
leo-video-creator publish execute RECORD_ID
leo-video-creator publish retry RECORD_ID
leo-video-creator publish status RECORD_ID
leo-video-creator publish reconcile RECORD_ID --remote-operation-absent
```

Every command supports publishing storage overrides (`--storage-backend`, `--sqlite-path`,
`--database-url`, `--checkpoint-path`, and `--artifact-dir`) and emits JSON. The publishing
runtime environment variables and named credential references are documented in
`.env.example`.

Adapters must accept injected clients. Unit and contract tests must not require live credentials,
real uploads, or network access.

## 4. Configuration and JSON Schema

### 4.1 Separate schema files

The following file names are normative:

| File | Purpose |
|---|---|
| `leo_video_pipeline/schema/job.schema.json` | Existing generation/source configuration. Keep its current parity test against `PipelineRequest`. |
| `leo_video_pipeline/schema/publishing.schema.json` | New publishing intent validated independently after generation. |
| Python `VideoToSocialInput` model | Internal handoff artifact manifest. It is produced by validated media inspection, not accepted as the generation schema or persisted in `JobSpec`. |

Do **not** rename the existing generation schema to `video-job.schema.json` and do **not** add
render or publishing properties to it. The current Python `PipelineRequest` intentionally rejects
unknown fields and the current `JobSpec` is the generation hash boundary.

If a future HTTP or operator-file workflow needs one envelope, it may contain separate
`generation` and `publishing` members. The underlying files and Pydantic models remain separate.
The web API must not flatten publishing into `JobSpec`.

`publishing.schema.json` is an operator declaration for one publishing revision. It is not the
`text-to-video` result schema and is not a LangGraph state schema. The publishing pipeline first
constructs `VideoToSocialInput` from a completed `VideoJobResult` (or an explicitly imported
video), then combines that handoff with the platform intent. These two inputs remain separately
typed and separately validated.

### 4.2 Publishing schema

Commit the following as `leo_video_pipeline/schema/publishing.schema.json` and package it in
`leo_video_pipeline.schema` package data.

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://leocdp.com/schemas/publishing.schema.json",
  "title": "LEO YouTube Publishing Intent",
  "type": "object",
  "additionalProperties": false,
  "required": [
    "schema_version",
    "job_id",
    "publishing_revision",
    "require_approval",
    "platforms"
  ],
  "properties": {
    "schema_version": {
      "type": "string",
      "const": "1.0"
    },
    "job_id": {
      "$ref": "#/$defs/nonBlank"
    },
    "publishing_revision": {
      "type": "integer",
      "minimum": 1
    },
    "require_approval": {
      "type": "boolean",
      "default": true
    },
    "platforms": {
      "type": "array",
      "minItems": 1,
      "maxItems": 1,
      "items": {
        "$ref": "#/$defs/youtube"
      }
    }
  },
  "$defs": {
    "nonBlank": {
      "type": "string",
      "minLength": 1,
      "pattern": "\\S"
    },
    "credentialsRef": {
      "$ref": "#/$defs/nonBlank"
    },
    "youtube": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "platform",
        "mode",
        "credentials_ref",
        "title",
        "description",
        "privacy",
        "self_declared_made_for_kids",
        "contains_synthetic_media",
        "paid_product_placement"
      ],
      "properties": {
        "platform": {
          "type": "string",
          "const": "youtube"
        },
        "mode": {
          "type": "string",
          "const": "upload"
        },
        "credentials_ref": {
          "$ref": "#/$defs/credentialsRef"
        },
        "title": {
          "type": "string",
          "minLength": 1,
          "maxLength": 100,
          "pattern": "^[^<>]*$"
        },
        "description": {
          "type": "string",
          "maxLength": 5000,
          "pattern": "^[^<>]*$"
        },
        "tags": {
          "type": "array",
          "items": {
            "type": "string",
            "maxLength": 100
          },
          "uniqueItems": true,
          "default": []
        },
        "category_id": {
          "type": "string",
          "pattern": "^[0-9]+$",
          "default": "27"
        },
        "privacy": {
          "type": "string",
          "enum": ["public", "unlisted", "private"]
        },
        "scheduled_at": {
          "type": "string",
          "format": "date-time"
        },
        "self_declared_made_for_kids": {
          "type": "boolean"
        },
        "contains_synthetic_media": {
          "type": "boolean"
        },
        "paid_product_placement": {
          "type": "boolean"
        },
        "notify_subscribers": {
          "type": "boolean",
          "default": true
        },
        "thumbnail": {
          "$ref": "#/$defs/nonBlank"
        }
      },
      "allOf": [
        {
          "if": { "required": ["scheduled_at"] },
          "then": {
            "properties": {
              "privacy": { "const": "private" }
            }
          }
        }
      ]
    }
  }
}
```

Schema-model parity rules:

1. One platform may appear at most once. JSON Schema `uniqueItems` alone is insufficient;
   implement this Pydantic validator.
2. Normalize tag totals in addition to per-tag length. YouTube permits 500 total characters and
   silently drops some invalid/duplicate tags.
3. A scheduled YouTube video is represented as `privacy: private` plus `scheduled_at`; the manager
   rechecks that the schedule is still in the future immediately before upload.
4. Keep secrets, bearer tokens, OAuth code, refresh tokens, upload URLs, and resumable session
   URLs outside this schema.

### 4.3 Example

```json
{
  "schema_version": "1.0",
  "job_id": "vid-0123456789abcdef01234567",
  "publishing_revision": 1,
  "require_approval": true,
  "platforms": [
    {
      "platform": "youtube",
      "mode": "upload",
      "credentials_ref": "YOUTUBE_PRIMARY",
      "title": "Predictive Reality: Bộ não kiến tạo hiện thực?",
      "description": "Khám phá Predictive Processing và mối liên hệ giữa Data, Consciousness và Reality.\\n\\n#Shorts #Neuroscience #Dataism",
      "tags": [
        "Predictive Reality",
        "Neuroscience",
        "Consciousness",
        "Dataism"
      ],
      "category_id": "27",
      "privacy": "unlisted",
      "self_declared_made_for_kids": false,
      "contains_synthetic_media": false,
      "paid_product_placement": false,
      "notify_subscribers": false
    }
  ]
}
```

The media itself is not embedded in this configuration. The handoff adapter resolves the exact
committed artifact for `job_id` and verifies its digest before the publishing graph runs.

### 4.4 Rendering is preflighted, not reconfigured

Do not add `render.width`, `render.height`, `render.codec`, or an `aspect_ratio` duplicate to the
publishing schema. A publisher consumes committed bytes. To request a different render shape:

1. change generation settings before submitting a new generation job;
2. render and validate a new generation job;
3. publish that new `job_id`.

Publishing must never re-render, transcode, crop, or mutate the generation artifact unless a
separate, explicitly versioned transformation product is implemented later.

## 5. `video-to-social` records and LangGraph state

Use one record per `(job_id, platform, publishing_revision)`. The primary uniqueness rule is:

```text
UNIQUE(job_id, platform, publishing_revision)
```

Required record fields:

| Field | Purpose |
|---|---|
| `job_id` | Succeeded generation job. |
| `publishing_revision` | Explicitly new publishing intent; never increment on retry. |
| `platform` | `youtube` in `0.3.1`. |
| `config_fingerprint` | SHA-256 of canonical, approved intent. Must not change after approval. |
| `artifact_sha256` | Digest of the exact uploaded/rendered bytes. |
| `artifact_size` | Exact upload byte size. |
| `account_snapshot` | Sanitized account/channel identity captured at approval. |
| `approval_status` | `pending`, `approved`, `rejected`, `expired`. |
| `approval_event` | Approver, timestamp, consent version, and sanitized context. |
| `operation_status` | Persisted state-machine state. |
| `operation_key` | Internal correlation key; not sent as an unsupported platform idempotency key. |
| `platform_post_id` | YouTube video ID, when known. |
| `upload_progress` | Known bytes/chunk number, upload URI reference, or session state. |
| `processing_status` | Latest normalized provider state. |
| `published_url` | Canonical URL only when the platform exposes/derives it safely. |
| `error` | Sanitized platform code, category, retryability, and message. |
| `attempts` | Attempts and the exact transition attempted. |
| `next_attempt_at` | Retry backoff. |
| `created_at`, `updated_at`, `completed_at` | Audit timestamps. |

The publishing graph uses a state separate from the generation `State`:

```python
class VideoToSocialState(TypedDict, total=False):
    publishing_record_id: str
    job_id: str
    publishing_revision: int
    platform: str
    done: Annotated[list[str], operator.add]
    next_action: str
```

Graph state contains identifiers and node progress, not raw video bytes, tokens, OAuth payloads,
upload URLs, or full platform responses. Detailed operation data lives in `PublishStore`.

Use publishing checkpoint thread IDs that cannot collide with generation thread IDs:

```text
publish:<job_id>:<platform>:<publishing_revision>
```

Recommended lifecycle:

```text
planned
  -> awaiting_approval
  -> approved
  -> starting_remote_operation
  -> transferring
  -> processing
  -> delivered_to_inbox | scheduled | published
  -> completed

Any nonterminal state -> failed_permanent | waiting_retry | awaiting_manual_reconciliation
```

Approval and retries:

1. Persist the plan before approval.
2. Freeze `config_fingerprint`, artifact digest, credential reference, and account snapshot at
   approval.
3. Require a new approval if any of those change.
4. A normal retry uses the same revision and fingerprint.
5. A deliberate second post requires a new publishing revision and may create a new platform post.
6. A platform initialization whose response is lost goes to `awaiting_manual_reconciliation`.
   Do not automatically initialize it again.
7. Once a YouTube video ID is known, retries poll that operation;
   they do not initialize a duplicate.
8. YouTube resumable session URLs are transient, sensitive transport
   artifacts. Encrypt or store them in a restricted operation store, redact them from records,
   logs, CLI output, and errors, and persist only a redacted/reference form in ordinary JSON.

This is the maximum safe guarantee available without a platform idempotency primitive. Tests
should prove known-state idempotency and fail-safe unknown-outcome handling, not mathematically
impossible exactly-once behavior.

## 6. Platform mappings

### 6.1 YouTube Shorts

API:

- No separate Shorts endpoint exists.
- Upload through `videos.insert`, including the media upload URI:
  `POST https://youtube.googleapis.com/upload/youtube/v3/videos`.
- Poll the created video through `videos.list` and inspect `status` and, when needed,
  `processingDetails`.
- Upload an optional custom thumbnail through `thumbnails.set` only after processing succeeds.

OAuth:

- Use `youtube.upload` for insert and thumbnail upload.
- Request the additional read scope required for post-upload status inspection, such as
  `youtube.readonly`.
- Do not assume `youtube.upload` alone authorizes all metadata read/update behavior needed by the
  final feature.
- For a later `videos.update` action, request and document the exact accepted scope separately.
- Public web deployment requires standard Google OAuth state, redirect allowlisting, offline
  access/refresh-token handling, revocation handling, and consent-screen configuration.

Request mapping:

| Publishing field | YouTube API field/operation |
|---|---|
| `title` | `snippet.title` |
| `description` | `snippet.description` |
| `tags` | `snippet.tags` |
| `category_id` | `snippet.categoryId` |
| `privacy` | `status.privacyStatus` |
| `scheduled_at` | `status.publishAt`; requires `privacy: private` and a never-published video |
| `self_declared_made_for_kids` | `status.selfDeclaredMadeForKids` |
| `contains_synthetic_media` | `status.containsSyntheticMedia` |
| `paid_product_placement` | `paidProductPlacementDetails.hasPaidProductPlacement` |
| `notify_subscribers` | `notifySubscribers` query parameter |
| `thumbnail` | `thumbnails.set`, after processing is `succeeded` |

Rules:

- Square or vertical videos up to three minutes are automatically classified as Shorts.
- `#Shorts` is optional metadata, not the classification mechanism.
- Current upload quota is in a dedicated insert bucket, with a current default of 100 uploads per
  day and 100 per minute per project. Re-check quotas before release because allocations can
  change.
- `videos.insert` currently accepts up to 256 GiB. That is an API ceiling, not a guarantee that
  large local memory reads are safe.
- Treat title limit as 100 characters and description limit as 5,000 characters.
- Treat total tag input as 500 characters before filtering.
- `status.publishAt` can be set only while the video is private and has never been published.
- If `scheduled_at` is in the past, YouTube may publish immediately; block past schedules in
  operator preflight unless immediate publication is explicitly confirmed.
- `contains_synthetic_media` is the required API disclosure for realistic altered or synthetic
  content. It is not a blanket declaration for every use of AI.
- `madeForKids` is output-only. Write `selfDeclaredMadeForKids`.
- Do not model `allow_comments` for YouTube in this plan. The `videos.insert` resource does not
  expose it as an equivalent writable field.

Resumable upload behavior:

- Persist the resumable `Location` URL securely after initialization.
- Use sequential chunks, and persist byte progress and session status.
- Reconcile interrupted sessions with the protocol's progress-probe mechanism.
- If the session expires or the final create outcome is unknown, reconcile manually or through an
  operator-confirmed lookup. Do not blindly create a second video.
- Poll processing with bounded exponential backoff and provider-aware rate limits.

## 7. `video-to-social` LangGraph pipeline behavior

The second graph is the authority for publishing transitions. `PublishingManager` is only an
application facade that creates/loads inputs and invokes or resumes that graph. It does not
implement a second state machine outside LangGraph.

Recommended ordered/conditional nodes:

1. `prepare_input` — load the immutable publishing handoff and verify that `artifact_sha256`
   still matches.
2. `preflight_media` — probe the committed bytes and enforce shared and platform media limits.
3. `load_capabilities` — query the active YouTube channel identity and verify approval binding.
4. `await_approval` — interrupt until an explicit, fingerprint-bound approval exists.
5. `initialize_operation` — call YouTube `videos.insert` once.
6. `transfer_media` — continue the active resumable YouTube request.
7. `poll_status` — inspect processing and the scheduled/published state.
8. `apply_followup` — for example, upload a YouTube thumbnail after successful processing.
9. `complete` — persist normalized platform output and finish the publishing run.
10. `reconcile` — a conditional node for known operation IDs with ambiguous local state; unknown
    initialization results without a platform ID use a human-assisted terminal state instead of
    automatic duplicate initialization.

`PublishingManager` must:

1. load and validate a succeeded `VideoJobResult`;
2. resolve the video without mutating it;
3. probe the exact bytes using FFprobe;
4. validate platform-independent and platform-specific preconditions;
5. create or load the unique publishing record;
6. freeze the approved configuration and artifact digest;
7. resolve credentials by reference;
8. persist each meaningful state before and after a remote operation;
9. acquire a per-record lock during transitions;
10. classify transport, rate, quota, credential, permanent contract, and unknown outcomes;
11. resume known uploads and poll known publish IDs without initializing duplicates;
12. invoke the `video-to-social` graph with the publishing checkpoint namespace;
13. return normalized platform results without exposing raw provider responses.

The publishing graph and generation graph must not share `State`, `checkpointer` object semantics,
node names, artifact ledger, or `thread_id`. They may share infrastructure libraries only.

Credential requirements:

- `credentials_ref` resolves access tokens and optional refresh credentials from an injectable
  `CredentialStore`.
- Implement an environment-backed adapter only for local development. It is not a production web
  token vault.
- Persist token expiry and refreshed rotation metadata only in the credential store.
- Redact access tokens, refresh tokens, OAuth headers, authorization codes, upload URLs,
  resumable session URLs, client secrets, and signed media URLs from logs, errors, audit records,
  CLI output, test snapshots, and receipts.
- Google accounts can revoke grants. Refresh failure transitions to a credential
  action, not an endless API retry.

Scheduling and post-render behavior:

- `publish_after_render` is optional composition policy owned by the caller, CLI, worker, or web
  application. It is not part of `JobSpec` and is not a LangGraph edge.
- It is sequential only at the application boundary: pipeline 1 completes, the handoff adapter
  creates `VideoToSocialInput`, then pipeline 2 is submitted independently.
- A pending/failed publication must not change the generation result.
- Public execution should not begin without an explicit approved intent.

## 8. `0.3.1` — complete YouTube publishing release

The contracts, persistence, credentials/media, manager, adapter, and surfaces are one release
milestone.

### Contracts and generation independence

- [x] Keep the generation schema, `PipelineRequest`, `JobSpec`, `VideoCreator`, `VideoService`, and
      existing `VideoPipeline` unchanged.
- [x] Add and package `publishing.schema.json`; validate it with Draft 2020-12.
- [x] Add strict YouTube-only publishing Pydantic models and reject secrets/unknown properties.
- [x] Add immutable `VideoToSocialInput` and a succeeded-generation handoff adapter.
- [x] Bind publishing revision, intent fingerprint, artifact digest, account identity, and
      approval consent.
- [x] Prove the `video-to-social` LangGraph has its own state, checkpoint namespace, record lock,
      and thread IDs.
- [x] Export the publishing package from both public Python packages without changing generation
      methods.

### Persistence, credentials, and media

- [x] Add publishing record/audit contracts and memory, SQLite, and PostgreSQL stores.
- [x] Enforce `(job_id, platform, publishing_revision)` uniqueness and per-record locks.
- [x] Add streaming digest calculation and bounded artifact materialization.
- [x] Add FFprobe preflight for container, duration, dimensions, frame rate, codecs, A/V streams,
      size, digest, and Shorts shape/duration.
- [x] Add an injectable credential store and environment-backed local adapter.
- [x] Keep OAuth tokens, upload-session URLs, and signed transport values out of ordinary records
      and results.
- [x] Support token refresh configuration and retry-safe credential failures.
- [x] Bind thumbnail bytes to approval and revalidate them before upload.

### LangGraph, manager, and retry behavior

- [x] Implement plan, approve, execute, retry, status, normalized result, and reconcile operations.
- [x] Implement lifecycle transitions as the independent `video-to-social` LangGraph.
- [x] Classify provider, quota, rate, network, credential, permanent, and unknown outcomes.
- [x] Prevent a known operation from being initialized twice.
- [x] Enforce retry budgets and `next_attempt_at` backoff.
- [x] Route an ambiguous mutation outcome to manual reconciliation.
- [x] Persist per-node checkpoints without sharing generation checkpoints.

### YouTube adapter and user surfaces

- [x] Implement an injectable YouTube Data API adapter and resumable `videos.insert`.
- [x] Poll normalized upload/processing status.
- [x] Validate private-only scheduling and reject a schedule that is no longer future-dated.
- [x] Upload a custom thumbnail only after successful processing.
- [x] Report that Shorts classification is performed by YouTube after upload.
- [x] Add Python composition via `open_publisher`.
- [x] Add CLI actions: plan, approve, execute, retry, status, and reconcile.
- [x] Document environment references, OAuth setup inputs, scopes, quotas, and operator recovery.

### `0.3.1` release gate

- [x] Existing generation regression suite passes unchanged.
- [x] No publishing import appears in the generation pipeline, job model, service, or schema.
- [x] Generation graph topology, checkpoints, result shape, and artifact keys remain unchanged.
- [x] Publishing tests run without live credentials or network.
- [x] Fake-client contracts cover upload, status, failure, retry, unknown outcome, account
      binding, scheduling, and thumbnail order.
- [x] Publishing stores prove uniqueness, locking, state transitions, and known-operation retry.
- [x] Security tests cover redaction and reject sensitive persistence values.
- [x] The wheel contains `leo_video_pipeline.publishing` and both JSON schemas.
- [ ] Optional: run a maintainer-owned private/unlisted YouTube smoke upload before PyPI publish.

## 9. Required test matrix

At minimum:

### Pure model/schema tests

- Valid current `PipelineRequest` generation files remain valid.
- Publishing fields are rejected by `VideoJobRequest`, `PipelineRequest`, and `JobSpec`.
- Every publishing JSON discriminator resolves to exactly one strict Pydantic model.
- No duplicate platform is accepted.
- YouTube scheduled-at requires private privacy.

### State and persistence tests

- The existing `VideoPipeline` graph topology, state schema, checkpoint key, node order, and
  `VideoJobResult` remain unchanged after publishing implementation.
- The `VideoToSocialPipeline` uses a distinct graph, state, checkpointer namespace, record lock,
  and thread ID.
- The handoff adapter accepts only a succeeded generation result and produces the expected
  digest/FFprobe manifest without rerendering or mutating any generation artifact.
- Pipeline 2 resumes known provider operations from its own checkpoint without touching the
  generation checkpoint; a lost pre-ID mutation is routed to reconciliation.
- Duplicate plan creation returns the same record.
- New publishing revision creates a distinct record.
- The approved fingerprint and artifact digest are immutable.
- Two workers cannot transition the same record concurrently.
- Crash between pre/post remote transitions is recoverable.
- Known remote operation retries do not initialize again.
- Unknown initialization does not automatically retry or duplicate.

### Provider contract tests

- YouTube insert body, scopes, resumable protocol, polling, thumbnail sequencing, and schedule.
- Provider-like raw payloads are normalized and sanitized.

### Security tests

- OAuth/token, signed URL, upload URL, and resumable session values cannot appear in records,
  logs, CLI output, result models, or tracebacks.
- Expired credentials and revoked grants terminate with explicit operator actions.

### Pipeline independence tests

- Generation modules have no imports or runtime dependency on publishing modules, adapters,
  OAuth stores, or `PublishStore`.
- Publishing does not invoke `VideoService.execute`, `VideoCreator.run`, or generation graph
  nodes.
- A failed or pending publishing run cannot alter a succeeded `video_jobs` record.
- A retry/resume of generation cannot create or resume a publishing graph invocation.
- The composition layer can invoke pipeline 2 after pipeline 1, while each graph remains fully
  runnable and testable on its own.

## 10. Official references to re-check at implementation and release

Platform contracts can change. The URLs below are the normative review starting points; do not
copy volatile limits into code without a versioned test or configuration.

### YouTube

- `videos.insert`: <https://developers.google.com/youtube/data/reference/rest/v3/videos/insert>
- Upload guide and resumable Python example:
  <https://developers.google.com/youtube/data/guides/uploading_a_video>
- Resumable upload protocol:
  <https://developers.google.com/youtube/data/guides/using_resumable_upload_protocol>
- Video resource fields:
  <https://developers.google.com/youtube/data/reference/rest/v3/videos>
- Shorts eligibility:
  <https://support.google.com/youtube/answer/15424877>
- Quota:
  <https://developers.google.com/youtube/data/determine_quota_cost>
- Custom thumbnails:
  <https://developers.google.com/youtube/data/reference/rest/v3/thumbnails/set>

Before each publishing release, record the review date and any changed limits in the release
notes. If an official reference conflicts with this plan, the adapter implementation must follow
the current official endpoint reference, while the model/UX is updated in the same change.
