# LEO Video Creator — Two Independent Agentic Pipelines

**Plan version:** 3.1
**Audit date:** 2026-12-26
**Current package version:** `0.2.14`
**Implementation status:** Publishing is not implemented. The publishing package is only a
placeholder; this document is the development contract.
**Release train:** `0.3.x` (YouTube), `0.4.x` (TikTok), then `0.5.x` (FastAPI and operator UI)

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
5. YouTube and TikTok do not share a generic "publish" operation. YouTube creates a video with
   a selected privacy/schedule state. TikTok either sends a draft to the creator's inbox or
   requests a direct post.
6. YouTube supports scheduling, but TikTok's Content Posting API does not.
7. A TikTok inbox upload cannot carry the direct-post caption, privacy, disclosure, or interaction
   settings. The creator chooses those later in TikTok.
8. Neither reviewed API exposes a general-purpose idempotency key. The application can prevent
   accidental known-state retries, but must move an unknown committed outcome to manual
   reconciliation instead of claiming exactly-once delivery.
9. Current renderer output already meets the normal MP4/H.264/AAC requirements, but publishing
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
| Dependencies | Google upload/OAuth libraries already exist in the base dependency list and `httpx` is available. | Use an injectable HTTP/SDK boundary. TikTok does not require a new SDK in the base plan. |
| Web | FastAPI is an optional dependency, but there is no `apps/web` implementation. | Treat the web service as a composition layer in `0.5.x`, not as a publishing engine. |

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
       +----------------------+----------------------+
       v                                             v
YouTubeAdapter                              TikTokAdapter
videos.insert                               direct post init
thumbnails.set                              or inbox upload init
videos.list                                 file upload / URL pull
       |                                             |
       +----------------------+----------------------+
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
    tiktok.py               # TikTok Content Posting API adapter
    errors.py               # Typed retryable, permanent, unknown-outcome, approval errors
```

```text
storage/
    publishing.py           # PublishRecord, PublishAuditEvent, and PublishStore contracts
    publishing_memory.py    # In-memory test implementation
    publishing_sqlite.py    # SQLite records, migrations, and non-blocking locks
    publishing_postgres.py  # PostgreSQL records, migrations, and advisory locks
```

```text
apps/web/
    main.py
    dependencies.py
    security.py
    routes/
        jobs.py
        publishing.py
        oauth.py
        health.py
```

### Required public surface

- `VideoToSocialInput`
- `PublishingConfig`
- `YouTubePublishConfig`
- `TikTokDirectPublishConfig`
- `TikTokInboxPublishConfig`
- `PublishingResult`
- `PlatformPublishResult`
- `VideoToSocialPipeline.build_graph`, `run`, and `resume`
- `PublishingManager.plan`, `approve`, `execute`, `retry`, `status`, and `reconcile`
- `VideoToSocialInput.from_video_result` or an explicit handoff service
- No publishing methods on `VideoCreator` or `VideoService`; callers use a separate publishing
  facade after obtaining the generation result
- CLI commands that operate by `job_id`, publishing revision, and optional platform filter
- Public exports from both `leo_video_pipeline` and `leo_video_creator`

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
  "title": "LEO Publishing Intent",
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
      "maxItems": 2,
      "items": {
        "oneOf": [
          { "$ref": "#/$defs/youtube" },
          { "$ref": "#/$defs/tiktokDirect" },
          { "$ref": "#/$defs/tiktokInbox" }
        ]
      }
    }
  },
  "$defs": {
    "nonBlank": {
      "type": "string",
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
          "const": "youtube"
        },
        "mode": {
          "const": "upload"
        },
        "credentials_ref": {
          "$ref": "#/$defs/credentialsRef"
        },
        "title": {
          "type": "string",
          "minLength": 1,
          "maxLength": 100
        },
        "description": {
          "type": "string",
          "maxLength": 5000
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
          "type": "string",
          "description": "Trusted local path or artifact key resolved at approval time."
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
    },
    "fileUpload": {
      "type": "object",
      "additionalProperties": false,
      "required": ["transfer_method"],
      "properties": {
        "transfer_method": {
          "const": "FILE_UPLOAD"
        }
      }
    },
    "pullFromUrl": {
      "type": "object",
      "additionalProperties": false,
      "required": ["transfer_method", "verified_video_url"],
      "properties": {
        "transfer_method": {
          "const": "PULL_FROM_URL"
        },
        "verified_video_url": {
          "type": "string",
          "format": "uri",
          "pattern": "^https://"
        }
      }
    },
    "tiktokSource": {
      "oneOf": [
        { "$ref": "#/$defs/fileUpload" },
        { "$ref": "#/$defs/pullFromUrl" }
      ]
    },
    "tiktokCommon": {
      "type": "object",
      "properties": {
        "platform": {
          "const": "tiktok"
        },
        "credentials_ref": {
          "$ref": "#/$defs/credentialsRef"
        }
      }
    },
    "tiktokDirect": {
      "allOf": [
        { "$ref": "#/$defs/tiktokCommon" },
        {
          "type": "object",
          "additionalProperties": false,
          "required": [
            "platform",
            "mode",
            "credentials_ref",
            "title",
            "privacy_level",
            "allow_comments",
            "allow_duet",
            "allow_stitch",
            "brand_content",
            "brand_organic",
            "is_aigc",
            "source"
          ],
          "properties": {
            "platform": {
              "const": "tiktok"
            },
            "mode": {
              "const": "direct"
            },
            "credentials_ref": {
              "$ref": "#/$defs/credentialsRef"
            },
            "title": {
              "type": "string",
              "maxLength": 2200
            },
            "privacy_level": {
              "enum": [
                "PUBLIC_TO_EVERYONE",
                "MUTUAL_FOLLOW_FRIENDS",
                "FOLLOWER_OF_CREATOR",
                "SELF_ONLY"
              ]
            },
            "allow_comments": {
              "type": "boolean"
            },
            "allow_duet": {
              "type": "boolean"
            },
            "allow_stitch": {
              "type": "boolean"
            },
            "brand_content": {
              "type": "boolean"
            },
            "brand_organic": {
              "type": "boolean"
            },
            "is_aigc": {
              "type": "boolean"
            },
            "video_cover_timestamp_ms": {
              "type": "integer",
              "minimum": 0
            },
            "source": {
              "$ref": "#/$defs/tiktokSource"
            }
          }
        }
      ]
    },
    "tiktokInbox": {
      "allOf": [
        { "$ref": "#/$defs/tiktokCommon" },
        {
          "type": "object",
          "additionalProperties": false,
          "required": [
            "platform",
            "mode",
            "credentials_ref",
            "source"
          ],
          "properties": {
            "platform": {
              "const": "tiktok"
            },
            "mode": {
              "const": "inbox"
            },
            "credentials_ref": {
              "$ref": "#/$defs/credentialsRef"
            },
            "source": {
              "$ref": "#/$defs/tiktokSource"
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
3. TikTok's 2,200-character caption limit is in UTF-16 runes, not Python code points. Use a
   documented helper and contract tests with astral characters.
4. JSON Schema cannot express TikTok account capability. At approval/execution, check the chosen
   privacy value against the latest `privacy_level_options`, duration against
   `max_video_post_duration_sec`, and interaction flags against creator settings.
5. TikTok inbox mode intentionally has no caption, privacy, schedule, interaction, or disclosure
   fields. Those are chosen when the creator completes the draft in TikTok.
6. A scheduled YouTube video is represented as `privacy: private` plus `scheduled_at`.
7. Keep secrets, bearer tokens, OAuth code, refresh tokens, upload URLs, and resumable session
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
    },
    {
      "platform": "tiktok",
      "mode": "direct",
      "credentials_ref": "TIKTOK_PRIMARY",
      "title": "Bạn đang thấy thế giới, hay chỉ thấy mô hình của não bộ? #Neuroscience #Dataism #Consciousness",
      "privacy_level": "SELF_ONLY",
      "allow_comments": false,
      "allow_duet": false,
      "allow_stitch": false,
      "brand_content": false,
      "brand_organic": false,
      "is_aigc": false,
      "video_cover_timestamp_ms": 1000,
      "source": {
        "transfer_method": "FILE_UPLOAD"
      }
    }
  ]
}
```

The `FILE_UPLOAD` example is valid for a local/development video. For production server-side
artifacts, TikTok's current product guidance says to prefer `PULL_FROM_URL` with an HTTPS URL
on a verified domain or exact URL prefix. Keep an expiry/revocation strategy for any server URL.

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
| `platform` | `youtube` or `tiktok`. |
| `config_fingerprint` | SHA-256 of canonical, approved intent. Must not change after approval. |
| `artifact_sha256` | Digest of the exact uploaded/rendered bytes. |
| `artifact_size` | Exact upload byte size. |
| `account_snapshot` | Sanitized account/channel identity captured at approval. |
| `approval_status` | `pending`, `approved`, `rejected`, `expired`. |
| `approval_event` | Approver, timestamp, consent version, and sanitized context. |
| `operation_status` | Persisted state-machine state. |
| `operation_key` | Internal correlation key; not sent as an unsupported platform idempotency key. |
| `platform_post_id` | YouTube video ID, when known. |
| `platform_publish_id` | TikTok initialization ID, when known. |
| `platform_public_post_ids` | TikTok public post IDs; may be empty or contain multiple IDs for an inbox draft. |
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
7. Once a YouTube video ID or TikTok `publish_id` is known, retries resume/poll that operation;
   they do not initialize a duplicate.
8. TikTok upload URLs and YouTube resumable session URLs are transient, sensitive transport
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

### 6.2 TikTok Content Posting API

Exact endpoints:

| Operation | Endpoint | Scope |
|---|---|---|
| Direct video initialization | `POST https://open.tiktokapis.com/v2/post/publish/video/init/` | `video.publish` |
| Inbox/draft initialization | `POST https://open.tiktokapis.com/v2/post/publish/inbox/video/init/` | `video.upload` |
| Creator info | `POST https://open.tiktokapis.com/v2/post/publish/creator_info/query/` | `video.publish` |
| Post/upload status | `POST https://open.tiktokapis.com/v2/post/publish/status/fetch/` | `video.publish` or `video.upload` |
| File transfer | `PUT` to the returned `upload_url` | No separate OAuth header scope; URL itself is capability-sensitive |

`video.upload` and `video.publish` are scopes, not endpoint names.

#### Direct mode

Required flow:

1. Fetch creator info immediately before review/approval.
2. Show the creator nickname/account and only the privacy options returned for that creator.
3. Require an explicit user selection; do not preselect privacy.
4. Require explicit interaction settings. The UX must not enable comment, Duet, or Stitch by
   default; disable choices forbidden by creator settings.
5. Validate the actual video duration against `max_video_post_duration_sec`.
6. Collect commercial-content choices and explicit user consent to the applicable TikTok
   confirmation/policy language.
7. Preview the content and require express consent before initialization.
8. Initialize direct posting, transfer the file, then poll or receive webhook status.

Request mapping:

| Intent field | TikTok API field |
|---|---|
| `title` | `post_info.title` (caption) |
| `privacy_level` | `post_info.privacy_level` |
| `allow_comments` | inverse of `post_info.disable_comment` |
| `allow_duet` | inverse of `post_info.disable_duet` |
| `allow_stitch` | inverse of `post_info.disable_stitch` |
| `brand_content` | `post_info.brand_content_toggle` |
| `brand_organic` | `post_info.brand_organic_toggle` |
| `is_aigc` | `post_info.is_aigc` |
| `video_cover_timestamp_ms` | `post_info.video_cover_timestamp_ms` |

Rules:

- Direct-post initialization is limited to 6 requests/minute per user token.
- Creator-info requests are limited to 20/minute per user token.
- Status requests are limited to 30/minute per user token.
- The caption limit is currently 2,200 UTF-16 runes.
- Branded content cannot be private in the current product UX rules. Validate this combination
  at intent/approval time.
- `privacy_level` must match the creator-info response. Do not persist a universal default.
- Until the app passes TikTok's Content Posting API audit, direct posts are private-only.
- Unaudited use is restricted by user caps; audited clients also have creator/post caps.
- TikTok's intended-use and audit rules do not support an unreviewed private/internal uploader as a
  general product path. A CLI smoke test is acceptable only for development; public release must
  follow the audit path and user-controlled UX.
- `PUBLISH_COMPLETE` means the operation completed. A public post ID is returned only after
  public publication/moderation. Do not declare an inaccessible or private post "public."

#### Inbox/draft mode

Inbox upload accepts only transfer source information. It does not accept caption, privacy,
interactions, or commercial-content settings in the video-init request. The user completes those
choices in TikTok after receiving an inbox notification.

Rules:

- A draft can remain `SEND_TO_USER_INBOX`; that is not a published post.
- At most five pending uploads may be unposted in a 24-hour window.
- One inbox upload may eventually create more than one public post. Do not force a one-to-one
  relationship between `publish_id` and post ID.
- Poll until inbox delivery for upload completion, then keep a separate `awaiting_creator_action`
  state until TikTok reports `PUBLISH_COMPLETE`, if that lifecycle is required.

#### TikTok transfer and media rules

Current media requirements:

- Format: MP4 recommended; WebM and MOV are accepted.
- Codec: H.264 recommended; H.265, VP8, and VP9 are accepted.
- Frame rate: 23–60 fps.
- Width and height: each 360–4096 pixels.
- File size: at most 4 GB.
- Duration: at most 10 minutes, but the account's creator-info maximum applies and may be 3 or 5
  minutes.

Transfer:

- `FILE_UPLOAD`: initialization returns an `upload_url` valid for one hour. Upload sequential
  chunks with `Content-Range`, respecting current 5–64 MB chunks, a final chunk up to 128 MB, and
  1–1,000 chunks.
- A file smaller than 5 MB is sent whole. A file larger than 64 MB must be chunked.
- `total_chunk_count` must equal `floor(video_size / chunk_size)` under TikTok's documented
  trailing-byte rule. Do not implement an independent approximation.
- Persist only the needed upload progress and a protected reference to the short-lived URL.
- `PULL_FROM_URL`: require an HTTPS URL on a verified TikTok app domain or exact URL prefix, with
  no redirects and availability for up to one hour. TikTok verifies this; local `url_is_allowed`
  logic alone is insufficient.
- `PULL_FROM_URL` is preferred for existing production server-side storage under current TikTok
  guidance. A local-file mode can use `FILE_UPLOAD`.
- Never let an arbitrary user URL become `PULL_FROM_URL`. Enforce allowlisted verified URL
  prefixes, HTTPS, no credentials/query secrets where avoidable, and SSRF-safe generation.

Error handling:

- Treat TikTok HTTP 5xx and documented `internal` failures as retryable.
- Treat invalid scope/token as credential actions, not media retries.
- Treat privacy mismatch as a new creator-info/approval cycle.
- Treat user bans, spam-risk terminal codes, and permanent format/duration errors as non-retryable.
- Always check TikTok's structured `error.code`, including HTTP 200 responses with a failure in
  the body.

## 7. `video-to-social` LangGraph pipeline behavior

The second graph is the authority for publishing transitions. `PublishingManager` is only an
application facade that creates/loads inputs and invokes or resumes that graph. It does not
implement a second state machine outside LangGraph.

Recommended ordered/conditional nodes:

1. `prepare_input` — load the immutable publishing handoff and verify that `artifact_sha256`
   still matches.
2. `preflight_media` — probe the committed bytes and enforce shared and platform media limits.
3. `load_capabilities` — query account/channel capabilities when required, especially TikTok
   creator info.
4. `await_approval` — interrupt until an explicit, fingerprint-bound approval exists.
5. `initialize_operation` — call YouTube insert or the selected TikTok init endpoint once.
6. `transfer_media` — resume a YouTube session or send ordered TikTok chunks/URL pull; skip if
   initialization did not require app-side transfer.
7. `poll_status` — continue or interrupt until processing, inbox delivery, scheduling, or
   publication reaches a known terminal/intermediate state.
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
- Google and TikTok accounts can revoke grants. Refresh failure transitions to a credential
  action, not an endless API retry.

Scheduling and post-render behavior:

- `publish_after_render` is optional composition policy owned by the caller, CLI, worker, or web
  application. It is not part of `JobSpec` and is not a LangGraph edge.
- It is sequential only at the application boundary: pipeline 1 completes, the handoff adapter
  creates `VideoToSocialInput`, then pipeline 2 is submitted independently.
- A pending/failed publication must not change the generation result.
- TikTok has no Content Posting API schedule. Emulate scheduling only with an application worker
  that waits and starts a post; that is still a direct API operation at the selected time and
  requires fresh creator info/consent validity.
- Public execution should not begin without an explicit approved intent.

## 8. Development plan and release gates

### `0.3.x` — YouTube publishing foundation

#### 0.3.1 — contracts and schema

- [ ] Keep the current generation schema and `PipelineRequest` parity test unchanged for publishing.
- [ ] Add `publishing.schema.json`, package it, and validate it with Draft 2020-12.
- [ ] Add a runtime/JSON parity test for publishing Pydantic models and platform discriminators.
- [ ] Add strict models separate from `JobSpec`; reject secrets and unknown properties.
- [ ] Add immutable `VideoToSocialInput` and an explicit succeeded-generation handoff adapter.
- [ ] Define publishing revision, approved fingerprint, artifact digest, and account snapshot.
- [ ] Prove the proposed `video-to-social` LangGraph has its own state, checkpointer namespace,
      node contracts, and publishing record lock.
- [ ] Validate YouTube scheduling, disclosure, title/description/tag totals, and privacy at model
      and manager boundaries.
- [ ] Include `leo_video_pipeline.publishing` in package discovery and public exports.

#### 0.3.2 — persistence, credentials, media, manager

- [ ] Add publishing record/audit contracts and memory, SQLite, PostgreSQL stores.
- [ ] Implement per-record non-blocking locks and uniqueness migrations.
- [ ] Add safe transitions for every pre/post remote boundary and process restart.
- [ ] Implement artifact streaming/materialization so no multi-GB whole-file memory load is required.
- [ ] Add FFprobe preflight for container, duration, dimensions, frame rate, codecs, A/V streams,
      byte size, digest, and aspect ratio.
- [ ] Implement planning, approval, execution, retry, polling, and manual reconciliation.
- [ ] Implement them as LangGraph nodes; do not duplicate the lifecycle as an independent manager
      state machine.
- [ ] Implement retry budgets with provider-aware categories and `next_attempt_at`.
- [ ] Implement secret redaction and security-focused tests.

#### 0.3.3 — YouTube adapter and surfaces

- [ ] Implement OAuth and a fakeable YouTube client adapter.
- [ ] Implement resumable `videos.insert` with protected session state.
- [ ] Poll normalized upload/processing status.
- [ ] Implement scheduling only for private, never-published videos.
- [ ] Upload thumbnails after processing success.
- [ ] Derive Shorts eligibility and clearly report that YouTube owns final classification.
- [ ] Add Python and CLI planning, approval, execution, retry, status, and reconcile operations.
- [ ] Add setup, scope, quota, scheduling, revocation, and duplicate-suspicion runbooks.

#### 0.3.x release gate

- [ ] Existing generation regression suite passes unchanged.
- [ ] No publishing import appears in `leo_video_pipeline/pipeline.py`, `service.py`, `jobs.py`,
      or generation request/schema models.
- [ ] Generation graph node order, state, checkpoint thread IDs, result shape, and artifact keys
      remain unchanged.
- [ ] Publishing unit tests pass without credentials or network.
- [ ] Fake-client contract tests cover insert, resumable resume, unknown outcome, processing,
      permanent failure, quota/rate failure, scheduling, and thumbnail sequence.
- [ ] SQLite and PostgreSQL tests prove uniqueness, locking, restart recovery, and known-state
      retry idempotence.
- [ ] Security tests prove sensitive transport/OAuth data is absent from persisted and displayed
      outputs.
- [ ] An opt-in private/unlisted YouTube smoke test passes.
- [ ] Generation and publishing remain independently observable and retryable.
- [ ] Packaging tests prove the publishing package and schema are present in the wheel.

### `0.4.x` — TikTok publishing and multi-platform proof

#### 0.4.1 — contracts and capabilities

- [ ] Add strict `TikTokDirectPublishConfig` and `TikTokInboxPublishConfig`.
- [ ] Query creator info before every direct-post approval/execution window.
- [ ] Validate current privacy options, creator maximum duration, and interaction restrictions.
- [ ] Implement caption UTF-16 length validation and the account/media checks.
- [ ] Model `brand_content`, `brand_organic`, AI disclosure, and explicit user consent.
- [ ] Document audited versus unaudited app behavior and the inability to promise public output
      before audit.
- [ ] Verify and record current scope approvals, app review status, and Content Posting API audit.

#### 0.4.2 — adapter and operations

- [ ] Implement TikTok direct and inbox initialization as separate operations.
- [ ] Implement ordered chunk upload with exact TikTok byte-range rules.
- [ ] Implement `PULL_FROM_URL` only for verified allowlisted HTTPS URLs with no redirects.
- [ ] Persist `publish_id`, upload progress, `SEND_TO_USER_INBOX`, and public post ID lists.
- [ ] Implement polling/webhook-normalized states for one or multiple posts per inbox draft.
- [ ] Never reinitialize after an unknown init response; require reconciliation.
- [ ] Provide clear "creator must open TikTok" UX and `awaiting_creator_action` state for drafts.
- [ ] Extend Python/CLI targeting without weakening the `0.3.x` contracts.

#### 0.4.x release gate

- [ ] All `0.3.x` gates pass unchanged.
- [ ] Fake-client tests cover creator-info changes, privacy mismatch, unaudited private behavior,
      direct post, inbox delivery, chunk upload, URL pull, webhooks, and polling.
- [ ] Multi-platform tests prove one platform failure does not stop another record.
- [ ] One render can have independent approvals, attempts, URLs, IDs, errors, and status per
      platform.
- [ ] Unknown TikTok initialization is fail-safe and cannot be automatically duplicated.
- [ ] An opt-in approved test-account smoke test passes. Private-only is the expected result for
      an unaudited client.
- [ ] App-audit, OAuth scope, account revocation, privacy limitation, and posting-cap runbooks are
      complete.

### `0.5.x` — FastAPI, UI, and application security

- [ ] Add `apps/web` as a composition root around the tested core and stores.
- [ ] Use an actual durable worker/queue in production; in-process background tasks are development
      only.
- [ ] Add authenticated/authorized API routes, pagination, versioning, idempotency, and correlation
      IDs.
- [ ] Implement OAuth callbacks with state, exact redirect allowlisting, server-side token storage,
      secure cookies, CSRF, and revocation.
- [ ] Add a TikTok direct-post review page that meets current Content Sharing Guidelines:
      creator identity, no default privacy, explicit metadata/disclosure/interaction choices,
      media preview, declaration, and express consent.
- [ ] Add draft/inbox instructions and a state that is not presented as published.
- [ ] Add upload limits, SSRF-safe media URLs, safe download names, rate limits, secret redaction,
      audit events, and least-privilege roles.
- [ ] Add worker restart, polling/webhook, database backup, artifact retention, metrics, and
      operational alerts.

#### 0.5.x release gate

- [ ] All prior gates pass.
- [ ] Route and browser tests cover the complete review, approval, transfer, processing, retry,
      partial-success, and expired-OAuth flows.
- [ ] TikTok review UX tests enforce no privacy default, creator settings, commercial-content
      rules, required declaration, preview, and explicit consent.
- [ ] Security tests cover CSRF, session handling, OAuth state, authorization, path/artifact access,
      SSRF, upload limits, rate limits, and audit/redaction.
- [ ] Production startup fails on insecure cookies, an open CORS policy, missing secrets, or
      unconfigured credential storage.
- [ ] Stop/restart tests resume only known operations and leave unknown outcomes for reconciliation.
- [ ] Accessibility, deployment, backup, and incident-response documentation is complete.

## 9. Required test matrix

At minimum:

### Pure model/schema tests

- Valid current `PipelineRequest` generation files remain valid.
- Publishing fields are rejected by `VideoJobRequest`, `PipelineRequest`, and `JobSpec`.
- Every publishing JSON discriminator resolves to exactly one strict Pydantic model.
- No duplicate platform is accepted.
- YouTube scheduled-at requires private privacy.
- TikTok inbox rejects direct-post-only metadata.
- TikTok direct requires explicit privacy, interaction, commercial, and AIGC decisions.
- Unicode caption limits use UTF-16 units.

### State and persistence tests

- The existing `VideoPipeline` graph topology, state schema, checkpoint key, node order, and
  `VideoJobResult` remain unchanged after publishing implementation.
- The `VideoToSocialPipeline` uses a distinct graph, state, checkpointer namespace, record lock,
  and thread ID.
- The handoff adapter accepts only a succeeded generation result and produces the expected
  digest/FFprobe manifest without rerendering or mutating any generation artifact.
- Pipeline 2 can resume after process restart from its own checkpoint without touching the
  generation checkpoint.
- Duplicate plan creation returns the same record.
- New publishing revision creates a distinct record.
- The approved fingerprint and artifact digest are immutable.
- Two workers cannot transition the same record concurrently.
- Crash between pre/post remote transitions is recoverable.
- Known remote operation retries do not initialize again.
- Unknown initialization does not automatically retry or duplicate.

### Provider contract tests

- YouTube insert body, scopes, resumable protocol, polling, thumbnail sequencing, and schedule.
- TikTok exact init endpoints, creator info, direct/inbox separation, chunk ranges, URL pull,
  structured error bodies, polling states, and multiple public post IDs.
- Provider-like raw payloads are normalized and sanitized.

### Security tests

- OAuth/token, signed URL, upload URL, and resumable session values cannot appear in records,
  logs, CLI output, result models, or tracebacks.
- Arbitrary `PULL_FROM_URL` values are rejected.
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

### TikTok

- Content Posting API overview:
  <https://developers.tiktok.com/docs/en/content-posting-api-overview>
- Direct-post reference:
  <https://developers.tiktok.com/docs/en/content-posting-api-reference-direct-post>
- Inbox upload reference:
  <https://developers.tiktok.com/docs/en/content-posting-api-reference-upload-video>
- Creator-info reference:
  <https://developers.tiktok.com/docs/en/content-posting-api-reference-query-creator-info>
- Post-status reference:
  <https://developers.tiktok.com/docs/en/content-posting-api-reference-get-video-status>
- Media requirements:
  <https://developers.tiktok.com/docs/en/content-posting-api-media-requirements>
- Media transfer and chunking:
  <https://developers.tiktok.com/docs/en/content-posting-api-media-transfer-guide>
- File upload:
  <https://developers.tiktok.com/docs/en/content-posting-api-reference-send-video-file>
- Content Sharing Guidelines:
  <https://developers.tiktok.com/docs/en/content-sharing-guidelines>

Before each publishing release, record the review date and any changed limits in the release
notes. If an official reference conflicts with this plan, the adapter implementation must follow
the current official endpoint reference, while the model/UX is updated in the same change.
