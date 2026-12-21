# LEO Video Creator — Multi-Platform Publishing JSON Schema

**Schema version:** 2.0  
**Purpose:** Define the versioned plan for rendering once and publishing the resulting video to
YouTube Shorts and TikTok through a testable Python core, CLI, and web application.

**Current package version:** `0.2.11`

**Publishing release train:** `0.3.x` (YouTube), `0.4.x` (TikTok), then `0.5.x` (FastAPI web app,
UI/UX, and application security)

## 1. Architecture

Separate the workflow into three independent layers:

1. **Video production** — content, narration, scenes, visual direction, and rendering.
2. **Platform publishing** — platform-specific metadata, privacy, scheduling, approval, and upload.
3. **Execution and persistence** — job tracking, retries, credentials, and publishing status.

Rendering and publishing should be independent operations. Render once, then distribute the resulting asset to one or more platforms.

## 2. Code Details

Publishing is not implemented yet. This document currently defines the target
JSON contract, while the repository only generates, stores, and delivers the
rendered video.

### Audit of the current code

| Area | Existing behavior | Publishing integration |
|---|---|---|
| Request entry points | `leo_video_pipeline/core_api.py` exposes `VideoJobRequest` and `VideoCreator`; `leo_video_pipeline/cli.py` exposes the command-line workflow. | Add publishing request/result models and manager methods without adding network behavior to `VideoJobRequest` or the rendering pipeline. |
| Rendered job identity | `leo_video_pipeline/jobs.py` creates `JobSpec` and a deterministic `job_id`. | Use the existing `job_id` as the foreign key for every platform publishing record. |
| Completed media | `VideoService.execute()` returns an artifact-store key for the MP4, and `VideoCreator.deliver()` can copy it to disk. | `PublishingManager` must resolve the committed MP4 from the artifact store and only start after the video result is valid. |
| Job state | `storage/base.py`, `storage/sqlite.py`, and `storage/postgres.py` store generation state in `video_jobs`. | Add independent publishing records; do not mark a generation job failed because a platform upload fails. |
| Artifacts | `LocalArtifactStore` provides atomic binary/JSON persistence. | Store publishing receipts and API response metadata as JSON artifacts, but keep OAuth tokens in the credential store. |
| Provider HTTP style | Existing provider adapters isolate SDK/HTTP calls and inject clients for tests; retries are implemented in the provider layer. | Follow the same adapter and dependency-injection pattern for YouTube and TikTok. |
| Web integration | FastAPI is listed in `requirements-app.txt`, but there is no application implementation under `apps/`; the docs only show FastAPI embedding examples. | In `0.5.x`, add an independently deployable `apps/web` service that calls the public core rather than implementing publishing logic in route handlers. |
| Packaging | `pyproject.toml` currently packages `leo_video_pipeline` and `storage`, but has no publishing package or platform client. | Add publishing packages and optional platform/web dependencies while keeping the base video-generation install lightweight. |

Known contract differences to resolve before implementation:

- `content_type` must use the runtime values in `leo_video_pipeline/config.py`,
  including `news_analysis`; `short_form` is a `distribution_type`, not a
  content type.
- `distribution_type` currently supports `long_form` and `short_form`. Canvas
  shape belongs to render settings rather than the production distribution
  strategy.
- `storage_backend` currently supports `memory`, `sqlite`, and `postgres`.
  PostgreSQL is named `postgres` in the runtime; Redis is not implemented.
- Render dimensions and codecs are currently generation settings, not fields
  on `VideoJobRequest`. The publishing schema must either add them as validated
  request fields or keep them as a separate render contract.
- Publishing must accept the existing artifact-store key or a delivered MP4
  path. A publication must never re-render or mutate the generation result.
- `requirements-app.txt` contains FastAPI but not `uvicorn` or
  `python-multipart`. The `0.5.x` web dependency set must be explicit for the
  chosen deployment and upload workflow.

### Release-scope decisions

- Publishing policy is stored separately from `JobSpec`. A changed caption,
  privacy value, account, or approval must not change the rendered video's
  deterministic generation identity.
- `0.3.x` builds the reusable publishing domain and persistence boundary. It is
  not a one-off YouTube implementation.
- Platform-specific credentials, request formats, and status fields stay behind
  adapters. The manager must never branch on private SDK response objects.
- Application-level idempotency is mandatory. Some platform APIs do not provide
  a general-purpose idempotency header, so the manager must persist transition
  state before and after every remote action and reconcile unknown outcomes.
- YouTube, TikTok, Google OAuth, and TikTok Login Kit policies can change. Each
  release must verify the applicable official limits and scopes during
  implementation and again before release; this document is the architecture,
  not a substitute for those live contracts.
- `publish_after_render` is opt-in and sequential. A failed publication does not
  fail or rewrite a successful generation job.
- The `0.5.x` FastAPI app is an integration layer. Browser code never holds
  provider secrets, long-lived OAuth tokens, or direct platform upload
  credentials.

### Proposed implementation layout

Implement the publishing boundary under `leo_video_pipeline/publishing/`:

```text
leo_video_pipeline/publishing/
    __init__.py             # Public publishing API
    models.py               # Pydantic request, result, status, and error models
    manager.py              # Approval, orchestration, retry, and polling
    ports.py                # Publisher and credential-store protocols
    validation.py           # Cross-platform preflight rules
    registry.py             # Platform publisher registration/factory
    credentials.py          # credentials_ref resolution; no token persistence
    youtube.py              # YouTube Data API adapter
    tiktok.py               # TikTok Content Posting API adapter
    errors.py               # Typed platform/retryable/approval errors
```

Keep persistence behind independent contracts:

```text
storage/
    publishing.py           # PublishStore and PublishRecord contracts
    publishing_memory.py    # In-memory test/development implementation
    publishing_sqlite.py    # SQLite publishing tables and row locking
    publishing_postgres.py  # PostgreSQL publishing tables and row locking
```

For `0.5.x`, add the web application as a separate deployable integration:

```text
apps/web/
    __init__.py
    main.py                 # FastAPI application composition
    dependencies.py         # Request-scoped services and identity
    routes/
        jobs.py
        publishing.py
        oauth.py
        health.py
    schemas.py              # HTTP-only request/response projections
    security.py             # Authentication and authorization helpers
    static/                 # Browser assets
    templates/              # Server-rendered UI, if selected
```

One logical publish record is required for each
`(job_id, platform, publishing_revision)` tuple. The publishing configuration
fingerprint is part of the record and must match on retry. A new explicit
publishing revision may represent a deliberate new post, but an ordinary
retry must never create a new record or platform post.

### Responsibilities

`PublishingManager` should:

1. load and validate a successfully rendered `VideoJobResult`;
2. validate the requested platform metadata and local media preconditions;
3. create or load one publishing record per enabled platform;
4. enforce approval when public publication is requested;
5. resolve credentials by `credentials_ref` without including tokens in logs,
   request models, job specs, or persisted records;
6. call the selected publisher through an adapter using a persisted
   application operation key;
7. persist upload and publish state after every meaningful transition;
8. distinguish retryable transport/rate-limit failures from permanent contract
   and permission failures;
9. resume retries and asynchronous status polling without repeating a
   successful upload;
10. return normalized per-platform results containing platform post ID,
    operation state, URL, and the sanitized last error.

Rendering and publishing must have separate locks. Generation may be retried
independently, but publishing records must prevent duplicate uploads and
parallel workers must not operate on the same
`(job_id, platform, publishing_revision)` record.

### Public surface

Expose publishing through Python and CLI entry points in `0.3.x`/`0.4.x`, then
through FastAPI in `0.5.x`:

- `PublishingConfig`, `PlatformPublishConfig`, `PublishingResult`, and
  `PlatformPublishResult`;
- `PublishingManager.submit`, `approve`, `publish`, `retry`, and `status`;
- matching convenience methods on `VideoCreator` for composed usage;
- CLI actions to plan, approve, publish, retry, cancel where the platform
  permits it, and inspect status by job and platform;
- an environment-based credential-reference configuration plus an injectable
  credential-store interface;
- registry/factory support so tests and future platforms do not require
  changes to manager control flow.

Publishing adapters must be usable with mock SDK/HTTP clients. Unit and
contract tests should not need live credentials, real uploads, or network
access. A small opt-in integration suite may use sandbox credentials, but it
must never run by default.


## 3. JSON Schema

Save as `video-job.schema.json`.

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://leocdp.com/schemas/video-job.schema.json",
  "title": "LEO Video Creator Job",
  "description": "Video generation, rendering and multi-platform publishing configuration.",
  "type": "object",
  "additionalProperties": false,
  "required": [
    "author",
    "final_title",
    "topic",
    "input_dir",
    "output",
    "content_type",
    "distribution_type",
    "language",
    "publishing"
  ],
  "properties": {
    "schema_version": {
      "type": "string",
      "const": "2.0"
    },
    "author": {
      "type": "string",
      "minLength": 1
    },
    "final_title": {
      "type": "string",
      "minLength": 1,
      "maxLength": 100
    },
    "call_to_action": {
      "type": "string"
    },
    "background_music": {
      "type": ["string", "null"]
    },
    "input_dir": {
      "type": "string"
    },
    "topic": {
      "type": "string",
      "minLength": 1
    },
    "keywords": {
      "type": "array",
      "items": {
        "type": "string"
      },
      "uniqueItems": true
    },
    "source_notes": {
      "type": "string"
    },
    "output": {
      "type": "string"
    },
    "content_type": {
      "type": "string",
      "enum": [
        "learning",
        "creative_ad",
        "business_report",
        "book_summary",
        "promotional",
        "documentary",
        "news_analysis"
      ]
    },
    "distribution_type": {
      "type": "string",
      "enum": [
        "short_form",
        "long_form"
      ]
    },
    "summary_enabled": {
      "type": "boolean",
      "default": true
    },
    "language": {
      "type": "string",
      "description": "BCP-47 language code."
    },
    "voice": {
      "type": ["string", "null"]
    },
    "provider": {
      "type": ["string", "null"]
    },
    "tts_provider": {
      "type": ["string", "null"]
    },
    "revision": {
      "type": "string"
    },
    "overwrite": {
      "type": "boolean",
      "default": false
    },
    "job_id": {
      "type": ["string", "null"]
    },
    "render": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "enabled": {
          "type": "boolean",
          "default": true
        },
        "format": {
          "type": "string",
          "enum": ["mp4", "mov", "webm"],
          "default": "mp4"
        },
        "video_codec": {
          "type": "string",
          "enum": ["h264", "h265"],
          "default": "h264"
        },
        "audio_codec": {
          "type": "string",
          "default": "aac"
        },
        "width": {
          "type": "integer",
          "minimum": 360,
          "maximum": 4096,
          "default": 1080
        },
        "height": {
          "type": "integer",
          "minimum": 360,
          "maximum": 4096,
          "default": 1920
        },
        "fps": {
          "type": "integer",
          "minimum": 23,
          "maximum": 60,
          "default": 30
        },
        "aspect_ratio": {
          "type": "string",
          "enum": ["9:16", "16:9", "1:1", "4:5"],
          "default": "9:16"
        },
        "quality": {
          "type": "string",
          "enum": ["standard", "high", "ultra"],
          "default": "high"
        }
      }
    },
    "publishing": {
      "type": "object",
      "additionalProperties": false,
      "required": ["enabled", "platforms"],
      "properties": {
        "enabled": {
          "type": "boolean",
          "default": false
        },
        "publish_after_render": {
          "type": "boolean",
          "default": false
        },
        "require_approval": {
          "type": "boolean",
          "default": true
        },
        "default_caption": {
          "type": "string"
        },
        "platforms": {
          "type": "array",
          "items": {
            "$ref": "#/$defs/platform"
          }
        }
      },
      "allOf": [
        {
          "if": {
            "properties": {
              "enabled": {
                "const": true
              }
            },
            "required": ["enabled"]
          },
          "then": {
            "properties": {
              "platforms": {
                "minItems": 1
              }
            }
          }
        }
      ]
    },
    "storage_backend": {
      "type": "string",
      "enum": ["memory", "sqlite", "postgres"]
    },
    "sqlite_path": {
      "type": ["string", "null"]
    },
    "database_url": {
      "type": ["string", "null"]
    }
  },
  "$defs": {
    "platform": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "platform",
        "enabled",
        "publish_mode"
      ],
      "properties": {
        "platform": {
          "type": "string",
          "enum": ["youtube", "tiktok"]
        },
        "enabled": {
          "type": "boolean",
          "default": false
        },
        "publish_mode": {
          "type": "string",
          "enum": [
            "upload",
            "draft",
            "direct_publish"
          ]
        },
        "account_id": {
          "type": ["string", "null"]
        },
        "credentials_ref": {
          "type": ["string", "null"],
          "description": "Reference to OAuth credentials stored securely. Never store tokens in this configuration."
        },
        "caption": {
          "type": "string"
        },
        "hashtags": {
          "type": "array",
          "items": {
            "type": "string"
          }
        },
        "scheduled_at": {
          "type": ["string", "null"],
          "format": "date-time"
        },
        "privacy": {
          "type": "string",
          "enum": [
            "public",
            "unlisted",
            "private",
            "PUBLIC_TO_EVERYONE",
            "MUTUAL_FOLLOW_FRIENDS",
            "FOLLOWER_OF_CREATOR",
            "SELF_ONLY"
          ]
        },
        "thumbnail": {
          "type": ["string", "null"]
        },
        "ai_generated": {
          "type": "boolean",
          "default": false
        },
        "commercial_content": {
          "type": "boolean",
          "default": false
        },
        "allow_comments": {
          "type": "boolean",
          "default": true
        },
        "allow_duet": {
          "type": "boolean",
          "default": true
        },
        "allow_stitch": {
          "type": "boolean",
          "default": true
        },
        "platform_settings": {
          "type": "object",
          "description": "Platform-specific metadata."
        }
      },
      "allOf": [
        {
          "if": {
            "properties": {
              "platform": {
                "const": "youtube"
              }
            },
            "required": ["platform"]
          },
          "then": {
            "properties": {
              "publish_mode": {
                "enum": ["upload", "direct_publish"]
              },
              "platform_settings": {
                "$ref": "#/$defs/youtube_settings"
              }
            }
          }
        },
        {
          "if": {
            "properties": {
              "platform": {
                "const": "tiktok"
              }
            },
            "required": ["platform"]
          },
          "then": {
            "properties": {
              "publish_mode": {
                "enum": ["draft", "direct_publish"]
              },
              "platform_settings": {
                "$ref": "#/$defs/tiktok_settings"
              }
            }
          }
        }
      ]
    },
    "youtube_settings": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "category_id": {
          "type": "string",
          "default": "27"
        },
        "title": {
          "type": "string",
          "maxLength": 100
        },
        "description": {
          "type": "string"
        },
        "tags": {
          "type": "array",
          "items": {
            "type": "string"
          }
        },
        "made_for_kids": {
          "type": "boolean",
          "default": false
        },
        "contains_synthetic_media": {
          "type": "boolean",
          "default": false
        },
        "license": {
          "type": "string",
          "enum": ["youtube", "creativeCommon"],
          "default": "youtube"
        },
        "notify_subscribers": {
          "type": "boolean",
          "default": true
        }
      }
    },
    "tiktok_settings": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "title": {
          "type": "string",
          "maxLength": 2200
        },
        "privacy_level": {
          "type": "string",
          "enum": [
            "PUBLIC_TO_EVERYONE",
            "MUTUAL_FOLLOW_FRIENDS",
            "FOLLOWER_OF_CREATOR",
            "SELF_ONLY"
          ]
        },
        "disable_comment": {
          "type": "boolean",
          "default": false
        },
        "disable_duet": {
          "type": "boolean",
          "default": false
        },
        "disable_stitch": {
          "type": "boolean",
          "default": false
        },
        "brand_organic_toggle": {
          "type": "boolean",
          "default": false
        },
        "is_aigc": {
          "type": "boolean",
          "default": false
        },
        "video_cover_timestamp_ms": {
          "type": "integer",
          "minimum": 0
        },
        "transfer_method": {
          "type": "string",
          "enum": ["FILE_UPLOAD", "PULL_FROM_URL"],
          "default": "FILE_UPLOAD"
        },
        "verified_video_url": {
          "type": ["string", "null"],
          "format": "uri"
        }
      },
      "allOf": [
        {
          "if": {
            "properties": {
              "transfer_method": {
                "const": "PULL_FROM_URL"
              }
            },
            "required": ["transfer_method"]
          },
          "then": {
            "required": ["verified_video_url"]
          }
        }
      ]
    }
  }
}
```

## 4. Example job configuration

Save as `predictive_reality.json`.

```json
{
  "schema_version": "2.0",
  "author": "Trieu",
  "final_title": "Predictive Reality: Bộ não kiến tạo hiện thực?",
  "call_to_action": "Bạn đang thấy thế giới, hay chỉ thấy mô hình của não bộ?",
  "background_music": "../../sounds/bensound-sunray.mp3",
  "input_dir": ".",
  "topic": "Predictive Reality: Con người không trải nghiệm thế giới một cách hoàn toàn trực tiếp. Bộ não liên tục xử lý dữ liệu giác quan, ký ức, niềm tin và kinh nghiệm để dự đoán, diễn giải và kiến tạo trải nghiệm về hiện thực.",
  "keywords": [
    "Predictive Reality",
    "Predictive Processing",
    "Neuroscience",
    "Consciousness",
    "Dataism",
    "Subjective Reality",
    "Objective Reality",
    "Perception",
    "The Matrix"
  ],
  "source_notes": "MỤC TIÊU\nTạo video giáo dục ngắn bằng tiếng Việt, giải thích mối quan hệ giữa Data, Consciousness và Reality.\n\nLUẬN ĐIỂM TRUNG TÂM\nMỗi cá nhân trải nghiệm một mô hình thực tại được bộ não liên tục kiến tạo.\n\nCẤU TRÚC\nHook → Data → Consciousness → Reality → Matrix Analogy → Key Takeaways → Call to Action.\n\nĐỘ CHÍNH XÁC\nSử dụng Predictive Processing và Predictive Coding làm nền tảng. Phân biệt Objective Reality, Subjective Experience và Predictive Model. Không khẳng định thế giới vật lý là một chương trình mô phỏng.",
  "output": "../output4/predictive_reality.mp4",
  "content_type": "learning",
  "distribution_type": "short_form",
  "summary_enabled": true,
  "language": "vi",
  "voice": null,
  "provider": null,
  "tts_provider": null,
  "render": {
    "enabled": true,
    "format": "mp4",
    "video_codec": "h264",
    "audio_codec": "aac",
    "width": 1080,
    "height": 1920,
    "fps": 30,
    "aspect_ratio": "9:16",
    "quality": "high"
  },
  "publishing": {
    "enabled": true,
    "publish_after_render": false,
    "require_approval": true,
    "default_caption": "Predictive Reality: Bộ não đang kiến tạo hiện thực? #Neuroscience #Consciousness #Dataism",
    "platforms": [
      {
        "platform": "youtube",
        "enabled": true,
        "publish_mode": "upload",
        "account_id": null,
        "credentials_ref": "YOUTUBE_OAUTH",
        "caption": "Predictive Reality: Bộ não kiến tạo hiện thực? #Shorts #Neuroscience #Dataism",
        "hashtags": [
          "Shorts",
          "Neuroscience",
          "Consciousness",
          "Dataism"
        ],
        "scheduled_at": null,
        "privacy": "unlisted",
        "thumbnail": null,
        "ai_generated": false,
        "commercial_content": false,
        "platform_settings": {
          "category_id": "27",
          "title": "Predictive Reality: Bộ não kiến tạo hiện thực?",
          "description": "Bộ não có thực sự nhìn thấy thế giới như nó vốn có?\n\nKhám phá Predictive Processing và mối liên hệ giữa Data, Consciousness và Reality.\n\n#Shorts #Neuroscience #Dataism",
          "tags": [
            "Predictive Reality",
            "Predictive Processing",
            "Neuroscience",
            "Consciousness",
            "Dataism"
          ],
          "made_for_kids": false,
          "contains_synthetic_media": false,
          "license": "youtube",
          "notify_subscribers": true
        }
      },
      {
        "platform": "tiktok",
        "enabled": true,
        "publish_mode": "draft",
        "account_id": null,
        "credentials_ref": "TIKTOK_OAUTH",
        "caption": "Bạn đang thấy thế giới, hay chỉ thấy mô hình của não bộ? #Neuroscience #Dataism #Consciousness",
        "hashtags": [
          "Neuroscience",
          "Dataism",
          "Consciousness"
        ],
        "scheduled_at": null,
        "privacy": "SELF_ONLY",
        "thumbnail": null,
        "ai_generated": false,
        "commercial_content": false,
        "platform_settings": {
          "title": "Predictive Reality: Bộ não kiến tạo hiện thực?",
          "disable_comment": false,
          "disable_duet": false,
          "disable_stitch": false,
          "brand_organic_toggle": false,
          "is_aigc": false,
          "video_cover_timestamp_ms": 1000,
          "transfer_method": "FILE_UPLOAD",
          "verified_video_url": null
        }
      }
    ]
  },
  "revision": "predictive-reality-v5",
  "overwrite": false,
  "job_id": null,
  "storage_backend": "sqlite",
  "sqlite_path": "../../.video_store/state.sqlite3",
  "database_url": null
}
```

## 5. Platform integration

| Capability | YouTube Shorts | TikTok |
|---|---|---|
| API | YouTube Data API v3 | Content Posting API |
| Upload endpoint | `videos.insert` | `video.upload` |
| Direct publishing | `videos.insert` with final visibility/schedule | `video.publish` |
| OAuth | Google OAuth 2.0 | TikTok Login Kit |
| Format | MP4 / H.264 recommended | MP4 / H.264 recommended |
| Aspect ratio | 9:16 recommended | 9:16 recommended |

### YouTube

- Upload using `videos.insert`.
- YouTube automatically classifies eligible square or vertical videos up to three minutes as Shorts.
- There is no separate Shorts upload endpoint.
- Use the video's title, description, tags, category, and privacy metadata.

### TikTok

- `video.upload` sends a video to the creator's inbox for completion in TikTok.
- `video.publish` initiates direct posting, subject to API permissions and creator settings.
- Fetch creator information before publishing.
- Use the privacy options returned by the creator-info endpoint. Do not assume a privacy value is available for every account.
- For `PULL_FROM_URL`, the media URL must meet TikTok's URL ownership and verification requirements.

## 6. Implementation requirements

1. **Independent publishing state:** Rendering success must not imply publishing success.
2. **OAuth security:** Store access and refresh tokens in a secure credential store. JSON should contain references only.
3. **Approval workflow:** Keep `require_approval` enabled by default. Require explicit approval before public publishing.
4. **Idempotency:** Track each platform's upload and publish operation to prevent duplicate posts on retry.
5. **Platform validation:** Validate duration, dimensions, codecs, file size, privacy options, and metadata against current platform requirements before upload.
6. **AI disclosure:** Determine disclosure flags from the actual generated content and applicable platform policies. Do not assume every AI-assisted video requires the same label.
7. **Status polling:** Persist platform processing and publishing statuses and handle asynchronous completion.
8. **Error handling:** Record platform error codes, retryable status, attempt count, and last attempt time.

## 7. Recommended publishing architecture

```text
LEO Video Creator
    |
    v
Video Renderer
(FFmpeg / MP4 / H.264)
    |
    v
Publishing Manager
    |
    +-----------------------+
    |                       |
    v                       v
YouTubePublisher       TikTokPublisher
    |                       |
    v                       v
YouTube Data API       TikTok Content API
    |                       |
    +-----------+-----------+
                |
                v
       Publishing State DB
       - job_id
       - publishing_revision
       - platform
       - config_fingerprint
       - operation_key
       - approval_status
       - platform_post_id
       - upload_status
       - publish_status
       - published_url
       - error_message
       - attempt_count
       - last_attempt_at
```

### Suggested database record

Use one publishing record per video job, platform, and publishing revision.

| Field | Purpose |
|---|---|
| `job_id` | References the video-generation job |
| `publishing_revision` | Deliberate revision for a distinct publishing attempt |
| `platform` | `youtube` or `tiktok` |
| `config_fingerprint` | Immutable fingerprint of the approved publishing configuration |
| `operation_key` | Application-level key used to reconcile retries and ambiguous outcomes |
| `approval_status` | Pending, approved, or rejected, with approver and timestamp maintained in audit data |
| `platform_post_id` | ID returned by the platform |
| `upload_status` | Pending, uploading, uploaded, failed |
| `publish_status` | Pending, processing, published, failed |
| `published_url` | Final public URL, when available |
| `error_message` | Last platform error |
| `attempt_count` | Number of upload/publish attempts |
| `last_attempt_at` | Timestamp of the last attempt |

**Recommended design:** Implement a dedicated `PublishingManager` with separate `YouTubePublisher` and `TikTokPublisher` adapters. Keep publishing state independent from video-generation state so one rendered asset can be distributed, retried, and monitored independently on each platform.

## 8. Versioned TODO and release gates

The version groups below are completion milestones, not an instruction to bump
`pyproject.toml` to each development patch immediately. Publish only after the
release gate for that group passes.

### `0.3.x` — YouTube publishing foundation

**Outcome:** A rendered video can be planned, explicitly approved, uploaded to
YouTube, polled, and retried from Python or the CLI without changing generation
identity. The core abstractions must be platform-neutral enough to add TikTok
in `0.4.x`.

#### 0.3.1 — contracts and schema

- [ ] Create a committed `video-job.schema.json` and a parity test against
      `PipelineRequest`, `VideoJobRequest`, `JobSpec`, `Settings`, and
      `VideoJobResult`.
- [ ] Keep the schema's `content_type`, `distribution_type`, and
      `storage_backend` enums synchronized with the runtime through the parity
      test.
- [ ] Decide and document the versioned render contract: settings snapshot or
      new request fields; remove duplicate sources of truth.
- [ ] Add strict Pydantic publishing models, separate from `JobSpec`:
      `PublishingConfig`, `PlatformPublishConfig`, `PublishingResult`,
      `PlatformPublishResult`, lifecycle status, and sanitized error.
- [ ] Define the publishing revision and immutable configuration fingerprint.
- [ ] Validate approval, publish mode, privacy, scheduling, and
      platform-specific fields at the model boundary.
- [ ] Verify and record the applicable official YouTube scopes, quota rules,
      Shorts eligibility, media limits, and upload behavior for this release.

#### 0.3.2 — persistence, credentials, and manager

- [ ] Create `leo_video_pipeline/publishing/` with publisher, credential-store,
      media-validation, and manager contracts.
- [ ] Add `PublishRecord` and `PublishStore`; use
      `(job_id, platform, publishing_revision)` as the uniqueness boundary.
- [ ] Persist upload/publish state, platform IDs, canonical URL, operation key,
      attempt count, retryability, sanitized errors, and timestamps.
- [ ] Implement memory and SQLite publishing stores with migrations and
      non-blocking per-record locks.
- [ ] Implement the same contract for PostgreSQL without weakening portability
      or lock semantics.
- [ ] Add atomic transition helpers and crash-recovery tests around the
      before/after boundaries of every remote operation.
- [ ] Resolve `credentials_ref` through an injectable `CredentialStore`;
      implement a local environment-backed adapter for development.
- [ ] Prevent tokens, authorization headers, refresh responses, signed URLs,
      and full provider responses from entering logs, `JobSpec`, records,
      CLI output, or receipts.
- [ ] Implement preflight using FFmpeg/FFprobe for file readability, duration,
      dimensions, codec/container, file size, and aspect ratio.
- [ ] Implement plan, explicit approval, publish, retry, and status operations
      in `PublishingManager`.
- [ ] Classify retryable versus permanent failures and preserve successful
      transitions during retries and process restart.

#### 0.3.3 — YouTube adapter and surfaces

- [ ] Implement Google OAuth/credential injection and an injectable YouTube
      client boundary.
- [ ] Validate title, description, tags, category, privacy, schedule,
      made-for-kids, synthetic-media, notification, and optional thumbnail
      fields.
- [ ] Implement resumable `videos.insert` upload with persisted upload-session
      state and reconciliation when the remote outcome is unknown.
- [ ] Implement processing polling and normalized YouTube status/error output.
- [ ] Upload thumbnails only after the primary upload is known to be successful.
- [ ] Report Shorts eligibility; do not depend on a separate Shorts upload
      endpoint.
- [ ] Add manager-level `VideoCreator` methods and public exports without
      changing existing generation behavior.
- [ ] Add CLI `publish` actions for plan, approve, execute, retry, and status,
      including `--job-id` and platform filtering.
- [ ] Support opt-in `publish_after_render` while retaining independent
      generation and publishing status.
- [ ] Add base-package/package-discovery/dependency updates, `.env.example`
      entries, and Google OAuth setup documentation.

#### 0.3.x release gate — YouTube

- [ ] All unit and existing regression tests pass without live credentials.
- [ ] Contract tests cover YouTube request/response shapes with injected fake
      clients, including quota, auth, resumable upload, and unknown outcomes.
- [ ] SQLite and PostgreSQL tests prove uniqueness, locking, restart recovery,
      and idempotent retry behavior.
- [ ] Security tests prove sensitive OAuth/upload data is absent from all
      persisted and displayed outputs.
- [ ] An opt-in sandbox smoke test uploads, polls, and retrieves a private or
      unlisted test video.
- [ ] Rendering a job and publishing a job remain independently observable and
      retryable; one cannot overwrite the other's state.
- [ ] Architecture and operator docs describe YouTube setup, approval, retry,
      revocation, quota, and duplicate-post investigation.

### `0.4.x` — TikTok publishing and multi-platform proof

**Outcome:** The same publishing core supports TikTok inbox upload and direct
posting, and a single rendered video can be independently managed across
YouTube and TikTok.

#### 0.4.1 — TikTok contracts and account capabilities

- [ ] Add strict TikTok publishing models and versioned field validation without
      weakening the shared publishing contracts.
- [ ] Verify and record the applicable official Content Posting API scopes,
      account/creator permissions, privacy availability, upload limits, and
      draft/direct-post behavior.
- [ ] Fetch creator information and allowed privacy options before final
      validation; never assume an account supports a requested privacy value.
- [ ] Validate comments, Duet, Stitch, commercial-content, AI-generated
      disclosure, caption, cover timestamp, and transfer method.
- [ ] Treat AI disclosure as explicit policy-driven metadata and document who
      is responsible for confirming it.
- [ ] Reuse or refine shared contracts only where behavior is genuinely
      cross-platform; avoid abstracting TikTok-specific response details into
      the manager.

#### 0.4.2 — TikTok adapter and operations

- [ ] Implement TikTok Login Kit credential injection and an injectable API
      client boundary.
- [ ] Implement `video.upload` inbox/draft publishing.
- [ ] Implement `video.publish` direct posting behind explicit approval and
      capability checks.
- [ ] Implement `FILE_UPLOAD` and resumable/chunk upload if supported by the
      selected API version.
- [ ] Implement `PULL_FROM_URL` only with verified URL ownership and expiry
      handling; prevent arbitrary SSRF-style or untrusted URL delegation.
- [ ] Persist upload session and publish operation state for unknown-outcome
      reconciliation.
- [ ] Poll posting state and normalize platform, media, quota, privacy, and
      permission errors.
- [ ] Return the post ID and URL when the API exposes them, and retain a
      documented incomplete state when it does not.
- [ ] Extend the CLI and `VideoCreator` to target YouTube, TikTok, or all
      enabled platforms without changing the `0.3.x` contracts.

#### 0.4.x release gate — multi-platform

- [ ] All `0.3.x` regressions pass unchanged.
- [ ] Fake-client contract tests cover creator-info changes, upload sessions,
      private/draft behavior, direct posting, privacy rejection, and polling.
- [ ] Mixed-platform tests prove one platform's failure does not stop the
      other's status or retry.
- [ ] One render can have independent YouTube and TikTok records, approvals,
      attempts, URLs, and errors.
- [ ] Crash-recovery tests prove retries do not duplicate either a YouTube
      upload or a TikTok post after ambiguous network failure.
- [ ] An opt-in TikTok sandbox/approved test account smoke test passes.
- [ ] OAuth/account setup, review requirements, privacy limitations, and
      platform revocation runbooks are complete.

### `0.5.x` — FastAPI web application, UI/UX, and application security

**Outcome:** Operators can securely render, review, approve, publish, and
monitor supported platforms from a deployable FastAPI web application. The
application reuses the tested Python/CLI workflows and provides no alternate
publishing engine.

#### 0.5.1 — API service foundation

- [ ] Implement `apps/web` as a composition root around `VideoCreator`,
      `PublishingManager`, and the existing stores.
- [ ] Choose and document the synchronous worker model: in-process threadpool
      only for development; durable background worker/queue for production.
- [ ] Add versioned JSON API routes for generation jobs, rendered artifacts,
      publishing plans, approval, execution, retry, and status.
- [ ] Add request/response Pydantic schemas that are separate from internal
      persistence models.
- [ ] Provide health/readiness endpoints that verify service, storage, and
      credential-provider readiness without exposing secrets.
- [ ] Define idempotency keys for HTTP mutation endpoints and map duplicate
      requests to the existing records rather than duplicating work.
- [ ] Add pagination and filtering for jobs and publishing records.
- [ ] Define stable HTTP problem responses and correlation IDs for support and
      incident tracing.
- [ ] Add `uvicorn`, multipart upload support, and only the web packages
      actually required to `requirements-app.txt`.

#### 0.5.2 — OAuth and application security

- [ ] Add authenticated operator accounts and authorization policy; anonymous
      access must not permit approval or publishing.
- [ ] Store sessions securely and use CSRF protection for browser mutations and
      OAuth callbacks.
- [ ] Implement YouTube and TikTok OAuth callback flows with `state`, `nonce`
      where applicable, exact redirect-URI allowlisting, and PKCE where
      supported.
- [ ] Encrypt or reference platform tokens through the production
      `CredentialStore`; never return them to the browser.
- [ ] Apply per-account/platform scope checks and least-privilege permissions.
- [ ] Separate roles for viewing, creating, approving, publishing, and
      administering credentials.
- [ ] Add upload size/type limits, malware/content validation boundary,
      timeouts, SSRF protection, and safe artifact download names.
- [ ] Add rate limits to authentication, OAuth, approval, publish, retry, and
      status endpoints.
- [ ] Redact request bodies, OAuth data, signed URLs, tokens, and platform
      payloads from structured logs and traces.
- [ ] Add audit events for upload, approval, publish, retry, credential connect,
      credential revoke, and administrative changes.
- [ ] Document secure cookie, TLS, proxy-header, CORS, secret rotation, backup,
      and production deployment settings.

#### 0.5.3 — UI/UX workflows

- [ ] Build responsive job submission and progress views using the generation
      API and durable status, not simulated client-side state.
- [ ] Build a rendered-video review page with metadata, media preview, platform
      validation results, and explicit approval controls.
- [ ] Add platform account connection/status and supported-privacy display.
- [ ] Add editable YouTube and TikTok metadata forms that reuse server-side
      Pydantic validation.
- [ ] Show clear distinctions between queued, rendered, approved, uploading,
      processing, published, and failed states.
- [ ] Add per-platform retry, disabled-action explanations, sanitized error
      details, support correlation ID, and links to the final platform URL.
- [ ] Require a confirmation step for public/direct publication and display the
      exact selected account, visibility, schedule, and disclosure settings.
- [ ] Make keyboard navigation, focus order, validation messages, loading
      feedback, and mobile layouts accessible.
- [ ] Provide empty, permission-denied, expired-OAuth, quota-limited, and
      partial-platform-success states.
- [ ] Never present a background or polling result as complete until the API
      confirms the persisted server state.

#### 0.5.4 — deployment and observability

- [ ] Add an application-container/deployment entry point and production
      environment template.
- [ ] Add metrics for request latency/errors, queue depth, publishing
      transitions, retries, quota failures, and OAuth refresh failures.
- [ ] Add structured logs with job ID, publishing revision, platform,
      operation ID, and correlation ID but no secrets.
- [ ] Add alerting/runbook guidance for stuck uploads, elevated retries, OAuth
      expiry, credential-store failures, and duplicate-post suspicion.
- [ ] Add database backup/restore and artifact-retention procedures.
- [ ] Document reverse-proxy, TLS, health checks, worker scaling, and graceful
      shutdown behavior.

#### 0.5.x release gate — web application

- [ ] All `0.3.x` and `0.4.x` regression and contract suites pass.
- [ ] FastAPI route tests cover authentication, authorization, validation,
      idempotency, pagination, errors, OAuth callback safety, and every
      publishing mutation.
- [ ] Browser/UI tests cover review, approval, upload, retry, partial success,
      and permission-denied flows on desktop and mobile.
- [ ] Security tests cover CSRF, session handling, OAuth state, path/artifact
      access, upload limits, rate limits, secret redaction, and audit events.
- [ ] Production cannot start with insecure cookies, missing secret key, an
      open CORS policy, or unconfigured credential storage.
- [ ] A stopped/restarted API and worker resume polling and retries without
      duplicate platform posts.
- [ ] Deployment, operations, UI accessibility, and incident-response
      documentation are complete.
