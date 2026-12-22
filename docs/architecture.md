# Architecture

![LEO Video Creator architecture flow](architecture_flow.png)

[Back to README](../README.md) · [Vietnamese version](architecture-vi.md)

LEO Video Creator is an audio-first, durable video-generation system. A transport-independent
request becomes an immutable, content-addressed job specification. The pipeline validates each
structured result, persists integrity-checked artifacts, and can resume after a worker or paid
provider operation fails.

This document describes the current implementation in `leo_video_pipeline/` and `storage/`, including
the control flow, data flow, persisted entities, recovery rules, and deployment boundaries.

## Contents

- [Core architectural ideas](#core-architectural-ideas)
- [System context](#system-context)
- [End-to-end control and data flow](#end-to-end-control-and-data-flow)
- [Request and job lifecycle](#request-and-job-lifecycle)
- [Data entity model](#data-entity-model)
- [Pipeline stage DAG](#pipeline-stage-dag)
- [Media and timeline flow](#media-and-timeline-flow)
- [Artifact and state layout](#artifact-and-state-layout)
- [Persistence and recovery](#persistence-and-recovery)
- [Provider and rendering boundaries](#provider-and-rendering-boundaries)
- [Deployment model](#deployment-model)
- [Code map](#code-map)

## Core architectural ideas

### 1. Audio is the source of truth

The system analyzes evidence, writes editorial content, and validates narration before it plans
visuals. A visual scene is attached to a narrated segment instead of being generated independently:

```text
evidence -> content brief -> narration -> visual plan -> TTS -> video scenes
```

This keeps the spoken script, subtitles, title, highlights, and source image on the same semantic
contract.

### 2. Every boundary is validated

The AI proposes structured content, but Pydantic models and prompt-level validators decide whether
the result can advance. Provider responses are constrained by schemas, image references are checked,
and narration language, source-image mapping, summary counts, and runtime limits are enforced.

### 3. Files are technical checkpoints

Stage JSON, TTS clips, scene clips, and final media live in the artifact store. LangGraph state holds
only the job ID and completed node names. A stage receipt binds the job specification fingerprint,
direct dependency fingerprints, and output fingerprints.

### 4. Job identity is deterministic

Two identical submissions resolve to the same `job_id`. The identity hashes the canonical
`JobSpec`, including input names and SHA-256 values, request fields, source metadata, generation
settings, `revision`, and `PIPELINE_VERSION`. The frozen settings snapshot excludes credentials,
provider base URLs, cloud project/location/region, HTTP timeout, retry count, and TTS/render
concurrency controls.

### 5. Summary content is a separate branch

Editorial narration, source-image assignment, and the two-scene summary remain independent.
Short form uses one opening plus 1-5 explanation scenes; long form uses one opening plus 6-12
explanation scenes. Each supplied image is assigned once, while additional explanation scenes use
the existing text-card representation. Key takeaways are extracted from the complete evidence,
converted to `SummaryPlan`, and merged only when audio and scenes are built.

```text
editorial opening + editorial detail segments + 0/2 summary scenes + renderer-owned closing card
```

### 6. Replaceable adapters sit behind stable contracts

Google, OpenAI, Anthropic, and OpenRouter implement provider interfaces. Pillow handles frame
composition, FFmpeg performs media operations, and `ffprobe` validates the resulting media. Job and
artifact contracts do not depend on a specific AI vendor.

## System context

The public package is the entry point for CLI, Python, FastAPI, Dagster, Airflow, and other
integrations. Consumers submit `VideoJobRequest` objects or mappings; they do not call provider or
FFmpeg code directly.

```mermaid
flowchart LR
    CLI["CLI / shell / JSON metadata"]
    APP["Python / FastAPI / Dagster / Airflow"]
    REQ["VideoJobRequest<br/>immutable transport model"]
    API["VideoCreator<br/>submit / execute / run / deliver"]
    SVC["VideoService<br/>identity / locks / lifecycle"]
    PIPE["VideoPipeline<br/>LangGraph stage DAG"]

    subgraph External["External systems"]
        LLM["LLM / vision providers"]
        TTS["Speech providers"]
        MEDIA["Pillow / fonts / FFmpeg / ffprobe"]
    end

    subgraph Durable["Persistence"]
        JOBS["JobStore<br/>job record + execution lock"]
        CHECK["LangGraph checkpointer"]
        ART["ArtifactStore<br/>inputs + stage + cache + media"]
    end

    CLI --> REQ
    APP --> REQ
    REQ --> API --> SVC --> PIPE
    SVC <--> JOBS
    PIPE <--> CHECK
    PIPE <--> ART
    SVC <--> ART
    PIPE --> LLM
    PIPE --> TTS
    PIPE --> MEDIA
```

| Layer | Main responsibility |
|---|---|
| Request adapters | Convert CLI files, metadata JSON, uploads, or application values to `VideoJobRequest`. |
| `VideoCreator` | Stable transport-independent `submit`, `execute`, `run`, and `deliver` facade. |
| `VideoService` | Freeze settings, hash inputs, register jobs, coordinate locks, and persist lifecycle state. |
| `VideoPipeline` | Execute the ordered graph, validate stages, write receipts, and return a final result. |
| `ArtifactStore` | Store complete blobs atomically and provide hashing, listing, reading, and deletion. |
| `JobStore` and checkpointer | Persist job records, status, exclusive execution, and LangGraph progress. |
| Provider/media adapters | Isolate third-party APIs, rendering, encoding, and binary validation. |

## End-to-end control and data flow

The following flow combines API lifecycle, worker coordination, graph execution, and delivery. Solid
paths carry control or metadata; the artifact store carries the large data payloads.

```mermaid
flowchart TD
    START(["Client request"])
    ADAPT["Adapt directory, upload, CLI/JSON, or mapping"]
    VALIDATE{"VideoJobRequest valid?"}
    REJECT["Reject with validation error"]
    SUBMIT["submit(request)"]
    PREPARE["Hash image/music bytes and freeze non-operational settings"]
    SPEC["Build immutable JobSpec"]
    ID["Compute deterministic job_id"]
    PERSIST["Atomically persist the exact input bytes"]
    CREATE{"Job already exists?"}
    REUSE["Return existing JobRecord"]
    NEW["Create queued JobRecord"]
    REQUEUE{"Existing status is failed?"}
    REQ["Requeue failed job"]
    EXECUTE["execute(job_id)"]
    LOCK{"Acquire non-blocking per-job lock?"}
    BUSY["Raise JobBusy"]
    CACHE{"Succeeded result and all receipts/artifacts valid?"}
    RETURN["Return cached VideoJobResult"]
    RUNNING["Mark running and increment attempts"]
    GRAPH["Resume or start LangGraph pipeline"]
    CHECKPOINT["Read durable checkpoint by job_id"]
    NEXT["Select next pipeline node"]
    VALID{"Node receipt and direct dependencies valid?"}
    SKIP["Skip node; retain artifact"]
    REBUILD["Invalidate node outputs and execute stage"]
    STORE["Validate and persist stage outputs"]
    RECEIPT["Write stage receipt after all outputs"]
    MORE{"More nodes?"}
    FINAL["Read and validate result.json"]
    SUCCESS["Persist succeeded JobRecord"]
    FAIL["Persist failed status and bounded error"]
    DELIVER{"deliver requested?"}
    COPY["Atomically copy MP4 and MP3"]
    RESULT(["Return result"])

    START --> ADAPT --> VALIDATE
    VALIDATE -- No --> REJECT
    VALIDATE -- Yes --> SUBMIT --> PREPARE --> SPEC --> ID --> PERSIST --> CREATE
    CREATE -- No --> NEW --> EXECUTE
    CREATE -- Yes --> REUSE --> REQUEUE
    REQUEUE -- Yes --> REQ --> EXECUTE
    REQUEUE -- No --> EXECUTE
    EXECUTE --> LOCK
    LOCK -- No --> BUSY
    LOCK -- Yes --> CACHE
    CACHE -- Yes --> RETURN --> DELIVER
    CACHE -- No --> RUNNING --> GRAPH --> CHECKPOINT --> NEXT --> VALID
    VALID -- Yes --> SKIP --> MORE
    VALID -- No --> REBUILD --> STORE --> RECEIPT --> MORE
    MORE -- Yes --> NEXT
    MORE -- No --> FINAL --> SUCCESS --> DELIVER
    REBUILD -. stage error .-> FAIL
    FINAL -. validation error .-> FAIL
    DELIVER -- Yes --> COPY --> RESULT
    DELIVER -- No --> RESULT
```

`run(request)` is the synchronous composition of `submit` and `execute`. Durable producers should
submit once, transport only the job ID, and let a worker call `execute(job_id)`.

## Request and job lifecycle

### Public request model

`VideoJobRequest` is frozen Pydantic data. It can contain in-memory `VideoInput` values for web
uploads or be built from a local directory by `VideoJobRequest.from_directory`.

```mermaid
sequenceDiagram
    participant Client
    participant Creator as VideoCreator
    participant Service as VideoService
    participant Artifacts as ArtifactStore
    participant Jobs as JobStore
    participant Pipeline as VideoPipeline

    Client->>Creator: submit(request)
    Creator->>Service: validated submission fields
    Service->>Service: hash inputs + freeze generation settings
    Service->>Artifacts: persist inputs atomically
    Service->>Jobs: create(spec.job_id, spec)
    Jobs-->>Creator: JobRecord + created flag
    Creator-->>Client: VideoJobSubmission

    Client->>Creator: execute(job_id)
    Creator->>Service: execute(job_id)
    Service->>Jobs: acquire non-blocking job lock
    alt already succeeded and valid
        Service->>Artifacts: validate result + every stage receipt
        Service-->>Creator: cached result
    else work remains
        Service->>Jobs: mark running, increment attempts
        Service->>Pipeline: run(checkpointer)
        Pipeline->>Artifacts: resume stages and write receipts
        Pipeline-->>Service: result dictionary
        Service->>Jobs: mark succeeded + persist result
        Service-->>Creator: result
    end
    Creator-->>Client: VideoJobResult
```

### Lifecycle behavior

| Operation | Behavior |
|---|---|
| `submit` | Validates, persists exact upload bytes, freezes generation settings, and creates or finds a deterministic job. |
| `execute` | Acquires the lock, returns a validated cached result, or resumes/restarts the pipeline. |
| `run` | Calls `submit` then `execute` in one process. |
| `deliver` | Calls `execute`, then atomically publishes the final MP4 and MP3 to filesystem paths. |

A resubmitted failed job returns to `queued`. A concurrent worker receives `JobBusy` rather than
starting duplicate paid work. A successful result is reused only if `result.json` and every stage
receipt still match the stored files.

### Job identity

`JobSpec.job_id` is `vid-` followed by the first 24 hexadecimal characters of SHA-256 over canonical
JSON:

```text
job_id = "vid-" + hex(SHA256(canonical(JobSpec)))[0:24]
```

The hash includes input names/digests, topic and narrative fields, language and voice, source
metadata, summary selection, the non-operational `Settings` snapshot, revision, and pipeline
version. Provider credentials/base URLs, cloud project/location/region, HTTP timeout, retry count,
TTS concurrency, and render concurrency are excluded.

Change `revision` to request a new output without changing source content. Set `PIPELINE_VERSION`
from the environment or `.env` (falling back to `.env.example`) when a code or prompt change should
invalidate existing job identities.

## Data entity model

The model below is a conceptual entity map. Pydantic classes and dataclasses are runtime types;
artifact-store JSON entities and database rows are persisted representations. The persisted job
record contains JSON rather than relational foreign keys.

```mermaid
classDiagram
    direction LR

    class VideoJobRequest {
      +topic
      +keywords
      +content_type
      +distribution_type
      +summary_enabled
      +language
      +voice
      +revision
      +provider overrides
    }
    class VideoInput {
      +name
      +content bytes
    }
    class JobSpec {
      +job_id computed
      +generation
      +pipeline_version
      +all immutable request fields
    }
    class InputFile {
      +name
      +sha256
    }
    class SourceMetadata {
      +author
      +email
      +website
      +final_title
      +call_to_action
      +background_music
    }
    class JobRecord {
      +job_id
      +spec JSON
      +status
      +attempts
      +error
      +result JSON
    }
    class StageReceipt {
      +spec fingerprint
      +dependency fingerprints
      +output fingerprints
    }

    VideoJobRequest "1" *-- "0..*" VideoInput : images
    VideoJobRequest "1" *-- "0..1" VideoInput : music
    VideoJobRequest "1" *-- "1" SourceMetadata
    JobSpec "1" *-- "0..*" InputFile : image references
    JobSpec "1" *-- "0..1" InputFile : music reference
    JobSpec "1" *-- "1" SourceMetadata
    JobRecord "1" *-- "1" JobSpec : serialized spec
    JobSpec "1" --> "0..*" StageReceipt : each job stage
    VideoJobRequest ..> JobSpec : submit conversion

    class VisionResult {
      +overall_visual_context
    }
    class ImageFact {
      +i
      +content_type
      +description
      +readable_text
      +evidence
      +concepts
      +quality
    }
    class ContentResult {
      +central_topic
      +learning_objective
      +key_messages
      +verified_facts
      +interpretations
      +missing_evidence
      +narrative_arc
      +closing_takeaway
    }
    class NarrationPlan {
      +title
      +thesis
      +language
      +final_recap
    }
    class NarrationSegment {
      +segment_id
      +purpose
      +key_idea
      +narration
      +emphasis_words
      +duration
      +source_image_index
    }
    class VisualPlan {
      +style
    }
    class VisualScene {
      +segment_id
      +visual_type
      +image_index
      +title
      +caption
      +highlight
      +motion
    }
    VisionResult "1" *-- "0..*" ImageFact
    NarrationPlan "1" *-- "1..*" NarrationSegment
    VisualPlan "1" *-- "1..*" VisualScene
    VisualScene --> NarrationSegment : one segment_id
    NarrationSegment --> ImageFact : optional source image index
    ContentResult --> VisionResult : grounded in
    NarrationPlan --> ContentResult : derived from
    VisualPlan --> NarrationPlan : visual treatment for

    class KeyTakeawayResult {
      +ideas
      +evidence_gaps
    }
    class KeyTakeaway {
      +rank
      +title
      +explanation
      +highlight
      +evidence
      +claim_type
    }
    class SummaryPlan {
      +enabled
      +language
    }
    class SummaryScene {
      +scene_number
      +title
      +caption
      +highlight
      +visual_prompt
      +narration
      +duration
      +takeaway_rank
      +evidence_gap
      +evidence_note
    }
    KeyTakeawayResult "1" *-- "0..3" KeyTakeaway
    SummaryPlan "1" *-- "0..2" SummaryScene
    KeyTakeawayResult --> ContentResult : reads
    SummaryPlan --> KeyTakeawayResult : presents
    SummaryScene --> KeyTakeaway : optional ranked idea

    class Narration {
      +path
      +duration
    }
    class SegmentAudio {
      +segment_id
      +start
      +duration
      +emphasis_words
    }
    class SentenceClip {
      +text
      +start
      +duration
    }
    class VideoJobResult {
      +job_id
      +video
      +voiceover
      +segment counts
      +duration
      +av_delta_seconds
    }
    Narration "1" *-- "1..*" SegmentAudio
    SegmentAudio "1" *-- "1..*" SentenceClip
    Narration --> NarrationPlan : rendered from
    VideoJobResult --> JobRecord : public result
```

### Entity catalog

| Entity | Source / location | Persisted form and key |
|---|---|---|
| `VideoJobRequest` | `leo_video_pipeline/core_api.py` | Not persisted directly; converted to `JobSpec` during submission. |
| `VideoInput` | Public API input upload | Raw bytes under `inputs/images/` or `inputs/music/`. |
| `SourceMetadata` | Request metadata | Embedded in `JobSpec.spec.source_metadata`; rendered in credit/closing cards. |
| `InputFile` | Internal immutable file reference | Name plus SHA-256 embedded in `JobSpec`. |
| `JobSpec` | `leo_video_pipeline/jobs.py` | Serialized into the job store and addressed by the derived job ID. |
| `JobRecord` | `storage/base.py` | Row in the in-memory, SQLite, or PostgreSQL job store. |
| `VisionResult` / `ImageFact` | Image-analysis stage | `vision.json`. |
| `ContentResult` | Content enrichment and verification stages | `content.json`, `verified_content.json`. |
| `NarrationPlan` / `NarrationSegment` | Narration stage | `narration_plan.json`. |
| `KeyTakeawayResult` / `KeyTakeaway` | Takeaway stage | `takeaways.json`. |
| `SummaryPlan` / `SummaryScene` | Summary stage | `summary_plan.json`. |
| `VisualPlan` / `VisualScene` | Visual-planning stage | `visual_plan.json`. |
| `Narration`, `SegmentAudio`, `SentenceClip` | Audio runtime timeline | `audio/narration.json`, WAV, and MP3. |
| `StageReceipt` | Logical receipt schema in pipeline | `stages/<node>.json`. |
| Usage record | LLM call normalization | `usage/<node>-<uuid>.json`, rolled into `usage.json`. |
| `VideoJobResult` | Final public result | `result.json` plus final artifact keys and delivery paths. |

## Pipeline stage DAG

The graph is intentionally linear at the workflow level, but its data dependencies form branches
around the summary and image/media stages. The diagram and table show the logical data consumed by
each node; receipt dependencies are the subset declared in `VideoPipeline.dependency_keys`.

```mermaid
flowchart TD
    INPUTS["Persisted source inputs"]
    VISION["analyze_images<br/>vision.json"]
    CONTENT["enrich_content<br/>content.json"]
    VERIFIED["verify_content<br/>verified_content.json"]
    NARRATION["write_narration<br/>narration_plan.json"]
    TAKEAWAYS["extract_takeaways<br/>takeaways.json"]
    SUMMARY["generate_summary<br/>summary_plan.json"]
    VISUALS["plan_visuals<br/>visual_plan.json"]
    AUDIO["create_audio<br/>full WAV + MP3 + timing"]
    RENDER["render_scenes<br/>scene MP4s + complete.json"]
    ASSEMBLE["assemble<br/>video.mp4 + subtitles.ass + result.json"]

    INPUTS --> VISION
    VISION --> CONTENT
    CONTENT --> VERIFIED
    VISION --> VERIFIED
    VERIFIED --> NARRATION
    VISION --> NARRATION
    VERIFIED --> TAKEAWAYS
    VISION --> TAKEAWAYS
    NARRATION --> TAKEAWAYS
    VERIFIED --> SUMMARY
    NARRATION --> SUMMARY
    TAKEAWAYS --> SUMMARY
    NARRATION --> VISUALS
    VISION --> VISUALS
    INPUTS --> VISUALS
    NARRATION --> AUDIO
    SUMMARY --> AUDIO
    VISUALS --> RENDER
    SUMMARY --> RENDER
    AUDIO --> RENDER
    VISION --> RENDER
    INPUTS --> RENDER
    RENDER --> ASSEMBLE
    AUDIO --> ASSEMBLE
    NARRATION --> ASSEMBLE
    SUMMARY --> ASSEMBLE
    INPUTS --> ASSEMBLE
```

| # | LangGraph node | Direct inputs | Persisted marker / principal outputs | Core responsibility |
|---:|---|---|---|---|
| 1 | `analyze_images` | source images | `vision.json` | Analyze each image independently, merge by source index, classify image content type, and capture visible evidence. |
| 2 | `enrich_content` | `vision.json` | `content.json` | Separate verified facts, interpretations, evidence gaps, and the intended narrative arc. |
| 3 | `verify_content` | `content.json`, `vision.json`, topic, source notes | `verified_content.json` | Reconcile the draft brief with all supplied evidence, downgrade unsupported claims, and publish the content brief used downstream. |
| 4 | `write_narration` | `verified_content.json` and `vision.json` | `narration_plan.json` | Produce the ordered editorial script and bind image-specific details to segments. |
| 5 | `extract_takeaways` | verified content, vision, narration | `takeaways.json` | Rank up to three evidence-supported ideas and explicitly record gaps. |
| 6 | `generate_summary` | verified content, narration, takeaways | `summary_plan.json` | Produce zero scenes when disabled or exactly two localized summary scenes when enabled. |
| 7 | `plan_visuals` | narration, vision, source images | `visual_plan.json` | Assign image or text-card treatment to each editorial segment. |
| 8 | `create_audio` | editorial narration, summary plan | `audio/narration.json`, full WAV, full MP3 | Merge editorial and summary narration, synthesize/cache sentences, validate language, and create an exact timeline. |
| 9 | `render_scenes` | visual plan, summary plan, timing, vision classifications, source images | `render/complete.json`, scene MP4s | Render editorial and summary scenes, then a renderer-owned closing card. |
| 10 | `assemble` | rendered scenes, audio, optional music, editorial/summary plans for counts | `result.json`, MP4, ASS, usage | Burn subtitles, mix/master audio, encode, validate with `ffprobe`, and publish result metadata. |

> **Current integrity note:** `render_scenes` reads vision classifications and source images, but
> its receipt declares only the visual plan, summary plan, and narration timing. This omission is
> usually masked by upstream receipt invalidation. It remains a correctness gap if an
> upstream rerun produces byte-identical declared outputs while changing a directly consumed value.
> For example, a changed vision classification could affect image fitting even when the visual
> plan's persisted JSON stays identical. `assemble` also rereads editorial/summary plans for result
> counts, but those normally flow through the declared audio/render dependencies.

`PromptRunner` allows at most one corrective second prompt after a rejected structured response.
Provider adapters separately retry transient errors. Usage is recorded after billed calls, including a
call that returns a structurally invalid response. After visual-planning retries, a narrowly scoped
final repair may restore detail scenes from the narration's already-validated `source_image_index`
mapping; invalid text, scene counts, evidence, or other contracts still fail explicitly.

### Summary branch invariants

The summary is not inserted into the persisted editorial `NarrationPlan` or `VisualPlan`. At audio and
render time:

1. editorial segment IDs are preserved;
2. summary scene IDs continue after the final editorial ID;
3. summary visuals are generated as text cards;
4. source-image one-to-one rules apply only to editorial/source-image segments; and
5. the closing card remains owned by the renderer.

If a summary scene exceeds the distribution-specific runtime, the pipeline may perform one validated
summary-only repair, rewrite `summary_plan.json`, refresh its receipt, and retry audio generation.
Unresolved conflicts fail explicitly.

## Media and timeline flow

```mermaid
flowchart LR
    EDIT["Editorial NarrationPlan"] --> MERGE["Merge with SummaryPlan"]
    SUMMARY["SummaryPlan"] --> MERGE
    MERGE --> LANG["Spoken-language and number validation"]
    LANG --> SPLIT["Sentence splitting and deduplication"]
    SPLIT --> TTS["CachingTTS + TTSProvider<br/>bounded concurrency"]
    TTS --> CACHE["Content-addressed WAV cache"]
    TTS --> TIMELINE["Sample-accurate global timeline"]
    TIMELINE --> WAV["Full WAV"]
    WAV --> MP3["Standalone voiceover MP3"]
    TIMELINE --> SUB["ASS subtitle events"]
    TIMELINE --> SCHEDULE["Frame-by-frame scene schedule"]
    VISUAL["Editorial VisualPlan + summary text-card visuals"] --> RENDER["Concurrent scene rendering"]
    IMAGES["Normalized source images"] --> RENDER
    SCHEDULE --> RENDER
    RENDER --> CLOSE["Closing card"]
    CLOSE --> CONCAT["Concatenate scene clips"]
    SUB --> BURN["Burn subtitles"]
    WAV --> MIX["Voice / optional music mix"]
    MUSIC["Optional background music"] --> MIX
    CONCAT --> BURN --> MIX --> ENCODE["H.264 / AAC encode + faststart"]
    ENCODE --> PROBE["ffprobe duration and stream validation"]
    PROBE --> VIDEO["Final MP4"]
```

`NarrationBuilder` deduplicates identical sentences, synthesizes unique text with bounded
concurrency, inserts sentence pauses and scene tail, enforces the opening and planned minimum
durations, and appends a silent closing-card interval. Segment boundaries use cumulative audio
timestamps, while frame counts are derived from rounded cumulative end times to avoid per-scene
rounding drift.

The assembly stage:

1. concatenates rendered scenes;
2. burns sentence-timed ASS subtitles;
3. loudness-normalizes voice;
4. optionally loops, trims, fades, and side-chain-ducks music;
5. encodes H.264/AAC with `faststart`; and
6. compares final media duration and streams against the narration timeline.

## Artifact and state layout

Artifacts are namespaced by deterministic job ID:

```text
jobs/<job_id>/
  inputs/
    images/<original name>
    music/<original name>
  vision.json
  content.json
  verified_content.json
  narration_plan.json
  takeaways.json
  summary_plan.json
  visual_plan.json
  audio/
    narration.json
    narration_full.wav
    narration_full.mp3
  render/
    visual_001.mp4
    ...
    closing.json
    complete.json
  stages/
    analyze_images.json
    enrich_content.json
    verify_content.json
    write_narration.json
    ...
    assemble.json
  usage/
    <node>-<uuid>.json
  usage.json
  subtitles.ass
  video.mp4
  result.json

cache/tts/<sha256>.wav
```

### Stage receipt

Each `stages/<node>.json` receipt contains:

```json
{
  "spec": "<sha256 of JobSpec JSON>",
  "dependencies": {
    "jobs/<job_id>/<dependency-key>": "<sha256>"
  },
  "outputs": {
    "jobs/<job_id>/<output-key>": "<sha256>"
  }
}
```

A receipt matches only when:

- the spec fingerprint is unchanged;
- the exact dependency-key set and fingerprints match;
- the exact output-key set is known for the node;
- every output exists; and
- every output hash matches the receipt.

This is stronger than checking a stage marker file alone. `render/closing.json` is auxiliary
timestamp metadata for reusing the generated closing treatment; it is not one of the declared
`render_scenes` receipt outputs.

### Job-store entity

The logical `JobRecord` has:

| Field | Meaning |
|---|---|
| `job_id` | Deterministic primary key. |
| `spec` | Canonical `JobSpec` serialized as JSON/JSONB. |
| `status` | `queued`, `running`, `succeeded`, or `failed`. |
| `attempts` | Number of execution attempts that reached the running state. |
| `error` | Bounded exception class/message from the last failure. |
| `result` | Last successful public result dictionary. |
| `created_at` / `updated_at` | Durable backend timestamps; not part of the in-memory dataclass. |

LangGraph checkpoint tables are managed by its checkpointer and are separate from this application
table.

## Persistence and recovery

The system has two persistence roles:

| Role | Data | Current implementations |
|---|---|---|
| Artifact storage | Inputs, stage JSON, receipts, usage, TTS cache, scene clips, audio, subtitles, final video | `LocalArtifactStore` below `ARTIFACT_DIR` |
| Job and checkpoint state | Job record, attempts, lock, result, LangGraph progress | Memory, SQLite, or PostgreSQL |

`STORAGE_BACKEND` changes job/checkpoint persistence, not artifact persistence. Distributed workers
using PostgreSQL must therefore share the same writable `ARTIFACT_DIR`.

### Recovery algorithm

For each pipeline node, execution follows these rules:

```mermaid
flowchart TD
    NODE["Enter node"] --> RECEIPT{"Receipt matches?"}
    RECEIPT -- Yes --> ANALYZE{"analyze_images node?"}
    ANALYZE -- No --> SKIP["Skip node"]
    ANALYZE -- Yes --> INPUT{"Stored input hashes match JobSpec?"}
    INPUT -- Yes --> SKIP
    INPUT -- No --> INVALID
    RECEIPT -- No --> STALE{"Receipt or marker exists?"}
    STALE -- Yes --> INVALID["Delete node outputs and receipt"]
    STALE -- No --> RUN["Run node"]
    INVALID --> RUN
    RUN --> VALIDATE{"Output/schema/media valid?"}
    VALIDATE -- No --> FAILED["Leave node failed"]
    VALIDATE -- Yes --> WRITE["Write receipt last"]
    WRITE --> NEXT["Advance checkpoint to next node"]
    SKIP --> NEXT
```

Checkpoints and receipts solve different failures:

- a checkpoint remembers the next graph node after a successful transition;
- a receipt proves that a completed node still matches the spec, inputs, and outputs;
- per-sentence TTS cache entries avoid repeating completed synthesis inside a failed stage; and
- existing scene files avoid rerendering completed clips inside a failed render stage.

If a checkpoint is stale or finished but artifacts are invalid, the pipeline deletes the checkpoint
thread and restarts traversal. Valid artifacts are still skipped by their receipts.

Corrupt or missing persisted source bytes are not generated by the pipeline. The `analyze_images`
stage verifies them against the `JobSpec` hashes and fails if they do not match; resubmitting the
same request restores the exact bytes before job creation/reuse.

The local CLI has one pre-submission exception for an entirely image-free input directory: it
renders the packaged image-creation prompt from the request topic, content purpose, and audience
language. It writes the requested `total_generated_images` count (default one) into that directory,
using `generated-topic.png` for a single image or numbered `generated-topic-N.png` files for a
series. Provider output is normalized to an exact 3:4 ratio. Once generated, each PNG is read as a
normal input, hashed, persisted in the job artifact store, and subject to the same immutable-input
and receipt rules as every other source image. Python/API uploads do not trigger this
directory-side effect.

### Backend behavior

| Backend | Job records and checkpoints | Per-job lock | Intended use |
|---|---|---|---|
| `memory` | Process-local records and `InMemorySaver` | Thread-safe in-process lock set | Tests and ephemeral single-process runs |
| `sqlite` | Main SQLite file plus a separate LangGraph database | `BEGIN IMMEDIATE` in a per-job lock database | Durable local or single-host use |
| `postgres` | `video_jobs` plus LangGraph PostgreSQL tables | Session-scoped `pg_try_advisory_lock` | Durable multi-worker deployments |

SQLite and PostgreSQL lock checks are non-blocking. PostgreSQL session locks are released if the
worker connection closes, avoiding stale application lock rows.

## Provider and rendering boundaries

### AI contracts

`LLMProvider` provides schema-constrained generation and normalized usage. `TTSProvider` returns PCM
WAV bytes. `PromptRunner` applies application-level validation and correction before accepting an
artifact.

Topic image generation is separate from `LLMProvider`: it uses the configured Google, OpenAI, or
OpenRouter image endpoint, validates the returned bytes with Pillow, normalizes them to 3:4, and
atomically replaces the generated target file only after successful decoding.

Provider selection is frozen per job:

- language and vision: Google, OpenAI, Anthropic, or OpenRouter;
- speech: Google, OpenAI, or OpenRouter;
- request-level overrides take precedence over environment defaults for Python/API jobs;
- CLI metadata and CLI flags are adapted into the same request override fields.

`CachingTTS` keys speech clips by provider identity, model, exact synthesis text, locale, resolved
voice, and style. The cache is outside the per-job namespace because identical speech can be reused
across jobs.

### Media contracts

- `ImageLibrary` applies EXIF rotation, normalization, and manifest ordering.
- `FrameComposer` and `SceneRenderer` enforce content-aware image fitting and text/credit safe areas.
- `FFmpeg` owns bounded concurrent scene execution and binary command handling.
- `AssSubtitleWriter` uses the exact `SentenceClip` timeline and segment emphasis terms.
- `VideoAssembler` concatenates, subtitles, mixes, and encodes media.
- `ffprobe` verifies audio/video stream presence and container duration; the final duration delta is
  measured against the narration timeline.

## Deployment model

For durable queueing, keep submission and execution separate. A producer persists the request and
places only `job_id` on a queue. A worker opens the same state backend and artifact mount, then calls
`execute(job_id)`.

Every worker requires the same:

- Python package and compatible frozen generation settings;
- provider credentials and selected models;
- `DATABASE_URL` or SQLite state configuration;
- shared writable `ARTIFACT_DIR`;
- FFmpeg, `ffprobe`, libass, and fonts required by the selected languages.

The deployment topology is:

```mermaid
flowchart LR
    CLIENT["API / orchestrator producer"] --> QUEUE["External queue or orchestrator"]
    CLIENT --> API["Creator submit"]
    API --> STORE["Shared PostgreSQL<br/>job record + checkpoints"]
    API --> FS["Shared artifact mount"]
    QUEUE --> W1["Worker 1<br/>execute(job_id)"]
    QUEUE --> W2["Worker 2<br/>execute(job_id)"]
    W1 --> STORE
    W2 --> STORE
    W1 --> FS
    W2 --> FS
    W1 --> PROVIDERS["LLM / TTS providers"]
    W2 --> PROVIDERS
```

Do not use the memory backend across processes. Do not place image bytes or generated media in queue
metadata. PostgreSQL coordinates workers and checkpoints, while the shared artifact mount carries all
large data.

## Code map

| Area | Primary modules |
|---|---|
| Public package facade | `leo_video_creator/__init__.py`, `leo_video_pipeline/__init__.py` |
| CLI and JSON adapter | `leo_video_pipeline/cli.py`, `leo_video_creator/__main__.py`, `shell/create-video.sh` |
| Public request and lifecycle facade | `leo_video_pipeline/core_api.py` |
| Job entities and deterministic identity | `leo_video_pipeline/jobs.py` |
| Runtime composition | `leo_video_pipeline/runtime.py` |
| Job lifecycle, locks, and result validation | `leo_video_pipeline/service.py`, `storage/` |
| Workflow, dependencies, and receipts | `leo_video_pipeline/pipeline.py` |
| Structured generation schemas | `leo_video_pipeline/models.py` |
| Prompt tasks and validation strategies | `leo_video_pipeline/prompts.py` |
| Providers, retry policy, and TTS cache | `leo_video_pipeline/ai/` |
| Spoken-language validation, PCM audio, and timing | `leo_video_pipeline/text.py`, `leo_video_pipeline/audio.py` |
| Images, typography, and scene rendering | `leo_video_pipeline/visuals.py` |
| ASS subtitles and final assembly | `leo_video_pipeline/subtitles.py`, `leo_video_pipeline/assembler.py` |
| FFmpeg execution and media validation | `leo_video_pipeline/media.py` |
| Atomic final-file delivery | `leo_video_pipeline/delivery.py` |

For request examples and adapter integration, see [Developer Notes](developer-notes.md). For content
strategy behavior and request fields, see [Content Types](content-types.md).
