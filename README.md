# LEO Video Creator

[![PyPI version](https://img.shields.io/pypi/v/leo-video-creator.svg)](https://pypi.org/project/leo-video-creator/)
[![Python versions](https://img.shields.io/pypi/pyversions/leo-video-creator.svg)](https://pypi.org/project/leo-video-creator/)

An audio-first, fact-grounded Python library for turning a topic and optional source images into a
narrated, captioned video.

LEO analyzes source material, builds an evidence-aware narrative, writes narration in the requested
language, assigns one explanation segment to each image, generates speech, renders mobile-first
visual scenes, burns in synchronized subtitles, and assembles a complete MP4.

<center>
<img src="https://raw.githubusercontent.com/trieu/leo-video-creator/main/leo-video-creator-core-flow.png" alt="leo-video-creator-core-flow" height="500" />
</center>

## Example code in Google Colab

Run the complete package walkthrough in Google Colab. The notebook demonstrates how to configure
the environment and create a video without setting up the project locally.

<a href="https://colab.research.google.com/drive/1YrKnP6j0oL-VOQ7Lm4jc0Lq5yr6JQ4q3?usp=sharing"
   target="_blank" rel="noopener noreferrer"><strong>Open the Google Colab example</strong></a>

## Video demo

<center>
<a href="https://youtube.com/shorts/ehR8EEnre_U?si=SxhlJZF_b6ZzyJ4S" target="_blank" rel="noopener noreferrer">
<img src="https://i.ytimg.com/vi/ehR8EEnre_U/hqdefault.jpg" alt="LEO video demo preview" height="450" />
</a>
</center>

<a href="https://youtube.com/shorts/ehR8EEnre_U?si=SxhlJZF_b6ZzyJ4S" target="_blank" rel="noopener noreferrer">Watch the LEO video demo</a>

## Why LEO?

Generic image-to-video workflows often:

- crop charts and infographics;
- let English OCR override the requested narration language;
- render arbitrary text cards that do not match the spoken segment;
- read numbers with the wrong language or pronunciation;
- lose completed work when rendering fails;
- couple application code directly to one AI vendor.

LEO makes those concerns first-class pipeline contracts rather than prompt suggestions.

## Features

### ✨ Two-scene Key Takeaways

LEO analyzes the **complete content brief, source notes, image evidence, and editorial
narration**, then produces **exactly three supported ideas** in two summary scenes:

1. **Key Takeaways** — localized title, introductory subtitle, and exactly three concise,
   ranked bullets.
2. **One-line recap** — one attention question followed by a concise synthesis connecting at
   least two supported takeaways.

**Evidence-first behavior**

- Uses content-type-specific ranking guidance.
- Preserves facts, metrics, units, periods, attribution, and uncertainty.
- Rejects duplicate ideas, unsupported claims, invented citations, and fabricated statistics.
- Generates the introductory subtitle and narration in the configured video language.
- Synchronizes narration sentence-by-sentence with the intro and all three bullets.
- Uses the same question-and-answer copy for the recap visual, narration, and bottom subtitles.
- Keeps narration captions separate from the visual Key Takeaways content.
- Refuses to fabricate a third idea when the evidence cannot support exactly three.

**Mobile-first presentation**

- Designed for 9:16 viewing with safe margins and clear hierarchy.
- Does not reuse source images or duplicate author, contact, or closing-CTA content.
- Inserts both scenes immediately before the separately rendered closing scene.
- Disable with `--no-summary` or `summary_enabled=False`.

**Scene structure**

```text
Main Editorial Content
        |
        v
Key Takeaways
  Introductory subtitle
  • Takeaway 1
  • Takeaway 2
  • Takeaway 3
        |
        v
One-line recap
  Attention question
  Synthesized answer
        |
        v
Localized Closing Title + CTA
```

> When summaries are enabled, the count is always **2 scenes**, regardless of content type.

### 🔎 Evidence-grounded generation

- Analyzes `.jpg`, `.jpeg`, `.png`, `.webp`, `.bmp`, `.tif`, `.tiff`, and `.avif` inputs.
- Analyzes every source image independently, then merges records by original manifest index so a
  multimodal provider cannot silently omit images from a multi-image response.
- Applies EXIF rotation, natural image ordering, and configurable source-image limits.
- Rejects corrupt or unusable provider image payloads before generation.
- Preserves OCR text as evidence without treating it as independently verified.
- Separates verified facts, attributed claims, interpretations, and missing evidence.
- Keeps source notes as high-priority context.
- Rejects unsupported claims, invented chronology, fabricated statistics, and mismatched image
  assignments.

### 🎙️ Audio-first storytelling

- Narration is generated and validated before visual planning.
- Supports long-form explanations and short-form social content.
- Editorial segment limits remain separate from summary and closing presentation scenes.
- Summary text prioritizes complete, natural thoughts; there is no fixed 20-word ceiling that
  forces supported facts or qualifications to be truncated.
- Seven built-in content strategies:
  - `learning`
  - `creative_ad`
  - `business_report`
  - `book_summary`
  - `promotional`
  - `documentary`
  - `news_analysis`
- Opens with a meaningful text hook, assigns exactly one narration explanation to each input
  image when images are supplied, adds two evidence-grounded summary scenes by default, and renders
  a separate closing CTA card.
- Binds image-backed narration to a `source_image_index`, so audio, subtitles, and visuals explain
  the same evidence. Additional image-free explanation scenes render as text cards.
- Practical image counts depend on the distribution: short form supports up to 5 source images;
  long form supports up to 12, even though the general file-ingestion limit is configurable.
- Extracts exactly three highest-value ideas from the complete content brief and evidence inventory,
  and rejects the summary rather than inventing unsupported takeaways.
- Returns explicit `editorial_segments`, `editorial_content_segments`, `summary_segments`,
  opening/closing counts, `rendered_scenes`, total duration, recorded token total, actual text/TTS
  model IDs, and total recorded model cost. Cost is `null` when provider cost data is incomplete.

### 🌍 Language-safe narration

- Supported codes: `vi` (Vietnamese), `en` (English), `ja` (Japanese), `ko` (Korean),
  `zh` (Chinese), `fr` (French), `de` (German), `es` (Spanish), `th` (Thai), and `id`
  (Indonesian).
- `vn` is normalized to `vi`.
- OCR and image text in another language remain evidence; they are not copied into the spoken
  script.
- Detects and rejects source-language narration mixed into the requested language.
- Normalizes integers, decimals, percentages, date ranges, and technical tokens before TTS in
  every supported language. English and Vietnamese use full cardinal-number rules; the other
  registered languages use their own localized cardinal and digit pronunciations.
- Example: `82%` becomes `tám mươi hai phần trăm`; `2027–2032` is rendered as a natural
  Vietnamese spoken range.

### 🔌 Provider-neutral AI

Mix a text/vision provider with a compatible speech provider for flexible deployment.

Language and vision generation:

| Provider | Structured text | Vision | Notes |
|---|:---:|:---:|---|
| Google Gemini / Vertex AI | Yes | Yes | Gemini Developer API or Application Default Credentials |
| OpenAI | Yes | Yes | Responses API with Pydantic structured output |
| Anthropic | Yes | Yes | Structured Messages API |
| OpenRouter | Yes | Yes | OpenAI-compatible structured chat and multimodal routing |

Speech generation:

| Provider | Notes |
|---|---|
| Google Cloud TTS | Named voices and PCM/WAV output |
| OpenAI TTS | Configurable model and voice |
| OpenRouter TTS | Raw PCM normalization, Qwen and catalog voice support |

> Anthropic is generation-only, so configure `TTS_PROVIDER` explicitly when selecting it.

Provider precedence is explicit:

- CLI: `--provider` / `--tts-provider` → explicit source-metadata values → environment defaults.
- Python/API: request `provider` / `tts_provider` → environment defaults.

When a CLI option or API field is `null`/omitted, the environment-derived `AI_PROVIDER` and
`TTS_PROVIDER` are retained. The included sample metadata files use `null`, so omitting CLI
overrides follows `.env`; `--provider` and `--tts-provider` still override it per job.

- Direct provider adapters send strict structured schemas, multimodal evidence, reasoning controls,
  and normalized usage metadata.
- Provider secrets are excluded from deterministic job identity and persisted job records.
- Transient transport/provider failures are retried, while invalid response and contract errors fail
  explicitly.

### Automatic topic image

`total_generated_images` in `source-metadata.json`, or `--total-generated-images COUNT` on the
CLI, is the desired number of AI-generated topic images. It defaults to one. LEO counts images
named with the managed `generated-topic-*` prefix separately from user-supplied images and only
creates the missing managed files. For example, `--total-generated-images 3` with `cover.png`
uses all four images. One managed image is saved as `generated-topic.png`; multi-image requests
use `generated-topic-1.png`, `generated-topic-2.png`, and so on. Existing user images are never
replaced. Generated images are cropped to 3:4 and follow the normal pipeline path.

Python directory-based requests support the same contract:

```python
request = VideoJobRequest.from_directory(
    "photos",
    topic="Agentic cities",
    total_generated_images=3,
)
```

This keeps every existing source image and ensures three managed `generated-topic-*` images.
Pass `generation_settings=Settings(...)` when the API caller needs explicit provider settings;
otherwise `Settings.from_env()` is used.

When a project does not yet have metadata, generate it and immediately run the video pipeline:

```bash
./shell/create-video.sh --generate-metadata "What is AI" \
  --language vi \
  --input-dir ./sample/input7/ \
  --output-dir ./sample/output7/
```

This writes `video-metadata.md` and schema-validated `source-metadata.json` into the input
directory, sets the generated video path to `./sample/output7/video.mp4`, then uses that JSON as
the request configuration for video creation. Generation mode requires all four values:
`--generate-metadata`, `--language`, `--input-dir`, and `--output-dir`. Explicit CLI options still
override generated metadata.

Generate metadata from the main readable content of a public web page:

```bash
./shell/create-video.sh \
  --generate-metadata-from-url https://www.bethinking.org/human-life/sapiens-review \
  --language vi \
  --input-dir ./sample/input8/ \
  --output-dir ./sample/output8/ \
  --content-type book_summary \
  --total-generated-images 3
```

The page is fetched as HTML, its navigation and boilerplate are removed, and the extracted
evidence is used to generate `video-metadata.md` and schema-valid `source-metadata.json`.
All runnable metadata and extracted web artifacts (`video-metadata.md`,
`source-metadata.json`, `web-content.md`, and `web-content.json`) are written to `--input-dir`.
The `--output-dir` is used only for generated delivery files such as `video.mp4`.
The normal command options override generated metadata. Python callers can use the same workflow:

```python
from leo_video_creator import generate_metadata_from_url

generated = generate_metadata_from_url(
    "https://www.bethinking.org/human-life/sapiens-review",
    "sample/input8",
    "sample/output8",
    language="vi",
    overrides={
        "content_type": "book_summary",
        "total_generated_images": 3,
    },
)
```

Image generation uses `AI_PROVIDER` by default. Select a separate provider with `IMAGE_PROVIDER`
and configure the corresponding model:

```dotenv
# google
IMAGE_PROVIDER=google
GEMINI_IMAGE_MODEL_ID=gemini-2.5-flash-image

# openai
IMAGE_PROVIDER=openai
OPENAI_IMAGE_MODEL=gpt-image-2.6-flare

# openrouter
IMAGE_PROVIDER=openrouter
OPENROUTER_IMAGE_MODEL=meta/muse-image-2
OPENROUTER_IMAGE_SIZE=768
OPENROUTER_IMAGE_ASPECT_RATIO=3:4
```

`OPENROUTER_IMAGE_MODEL` accepts any model route exposed by the configured OpenRouter account.
The resolution tier and aspect ratio are independent settings, allowing FLUX-style and other
OpenRouter models to be configured without changing library code.

Google output is requested directly at 3:4. OpenAI-compatible outputs use a portrait generation
size and are center-cropped locally to 3:4. OpenRouter outputs use `OPENROUTER_IMAGE_SIZE` and
`OPENROUTER_IMAGE_ASPECT_RATIO`, then are center-cropped locally to 3:4. Python/API requests remain
image-free unless the caller supplies image bytes; automatic directory generation is a local CLI behavior.

### 🖼️ Content-aware visual rendering

Each source image is classified before layout is chosen:

- `infographic`
- `chart`
- `screenshot`
- `photography`
- `illustration`
- `document`

Content-rich images use `contain` fitting, preserve their complete boundaries, and remain static.
Photography may use controlled `cover` cropping. Detail scenes use separate safe zones for:

- title and highlight;
- the complete source image;
- burned-in subtitles.

The result avoids cropped labels, chart edges, title/image collisions, and subtitle overlap.

### 🎬 Production-ready audio and video assembly

The media layer is synchronized, validated, and delivery-safe:

- Renders sentence-level TTS with bounded concurrency and a content-addressed speech cache.
- Builds a sample-accurate global narration timeline with subtitle synchronization.
- Rejects implausibly long TTS clips and incompatible WAV formats.
- Enforces minimum scene duration, including at least five seconds for the opening hook.
- Adds sentence pauses, scene tails, and an isolated silent closing-card interval.
- Loudness-normalizes the voiceover before delivery.
- Supports optional background music with trimming, looping, fades, and side-chain ducking.
- Renders bounded parallel scene jobs with per-worker CPU/thread limits.
- Crossfades scene boundaries without changing narration, subtitles, or total video duration.
- Encodes the final MP4 as H.264/AAC with `faststart`.
- Validates audio, frame count, stream duration, sample rate, and final A/V delta with FFmpeg and
  `ffprobe`.
- Delivers the generated MP4 and MP3 atomically so partial files are not published.

### 📝 Synchronized subtitles

- Generated directly from the same sentence clips used for TTS timing.
- Burned in with ASS subtitles through FFmpeg/libass.
- Supports phrase highlighting and configurable font, outline, and margins.
- Wraps long Vietnamese and multilingual text into balanced, mobile-readable cards.
- Prevents subtitles from entering the source-image safe zone.
- Balances multi-line subtitle cards and highlights configured emphasis words.
- Uses ASS escaping and target-language-aware word display widths.

### ♻️ Durable and resumable jobs

Every job runs through a fixed, ordered ten-stage workflow:

1. analyze source images;
2. enrich the evidence brief;
3. verify and correct the brief;
4. write narration;
5. extract exactly three ranked key takeaways when summaries are enabled;
6. generate exactly two summary scenes, or a validated empty plan when summaries are disabled;
7. plan editorial visuals;
8. create narration audio;
9. render editorial, summary, and closing scenes;
10. assemble and validate the final video.

Durability has three complementary layers:

- **Job records** persist the immutable request, status, attempt count, error, and completed result.
- **LangGraph checkpoints** record the active stage. Checkpoints are durably flushed before the
  next stage starts, so a failed or restarted worker can resume at the recorded node.
- **SHA-256 stage receipts** bind each completed stage to its job specification, dependency
  artifacts, and output artifacts. Missing, changed, or corrupt artifacts invalidate that stage
  before execution continues.

Recovery is incremental rather than “start over”:

- valid completed AI stages are skipped, so paid generation calls are not repeated;
- TTS clips are cached independently by provider, model, voice, locale, style, and sentence;
- rendered scene files are retained, so a rendering failure resumes at the missing scene;
- a missing or stale checkpoint falls back to receipt validation and reruns only work whose
  artifacts are not valid;
- an identical job request resolves to the same job ID and reuses a valid completed result;
- attempts on the same job are serialized by a per-job lock, returning a busy response to a
  concurrent worker instead of executing duplicate work.

Provider failures are recorded by the job store and the job can be executed again. A retry reuses
all valid upstream artifacts and reruns only the failed or invalidated work. Because SQLite and the
local artifact store are filesystem-backed, preserve their database and artifact directories
together when moving or restoring a deployment.

Choose storage according to deployment scope:

- **in-memory** for tests and ephemeral local processes; no restart durability;
- **SQLite** for development and single-host workers; uses separate durable job, checkpoint, and
  per-job lock databases;
- **PostgreSQL** for shared or multi-host workers; keep the artifact store durable and shared as
  well.

### 🛡️ Fault-tolerant, deterministic workflows

- Identical validated requests reuse the same deterministic job ID.
- Job identity covers source hashes, request fields, generation settings, metadata, and pipeline
  version while excluding secrets and operational settings.
- A stage runs only when its dependency and output fingerprints still match.
- Missing, changed, or corrupt stage outputs invalidate only the required downstream work.
- Completed TTS clips and rendered scenes can be reused after an interrupted stage.
- Per-job locks prevent duplicate workers from performing the same paid generation.
- Repeated failed submissions are requeued; successful cached results are integrity-checked before
  they are returned.
- Closing timestamps, receipts, result metadata, and usage records are persisted with the artifacts.
- Result metadata exposes narration duration and A/V synchronization delta for monitoring.

### 📦 Package-quality public API

- Stable `leo_video_creator` import surface with PEP 561 typing markers.
- Immutable Pydantic request and result models.
- CLI, JSON metadata, Python, and web applications use the same `VideoJobRequest`.
- `VideoCreator.open(...)` and `open_creator(...)` manage scoped database and checkpoint resources.
- Lifecycle methods:
  - `submit(request)`
  - `execute(job_id)`
  - `run(request, output=...)`
  - `deliver(job_id, output)`
- Atomic MP4 and MP3 delivery.
- `VideoJobRequest.from_directory(...)` for local-file workflows.
- The same request model can be reused by application, HTTP, and orchestration adapters.
- Public imports and PEP 561 typing metadata are regression-tested.
- Source metadata keeps author, optional contact/publisher website, canonical `source_url`, final
  title, CTA, and optional default music in the reproducible job specification.
- URL-generated metadata always stores the original canonical page in `source_url`. The opening
  card displays this compactly as `SOURCE URL`; it does not render the publisher website.
- Blank or null `email` and `source_url` values do not render credit rows.
- Closing `final_title` and `call_to_action` are localized into the configured `language` before
  rendering, keeping the narration, summary, and closing card consistent.

### 🤖 Automation and deployment integrations

- Run one process locally, or embed the public API in FastAPI and orchestration workers.
- The repository documents integration patterns; application-specific service adapters remain the
  host application's responsibility.
- Durable workflows can use SQLite for single-host execution or PostgreSQL plus a shared artifact
  mount for multiple workers.
- CLI JSON metadata, local-file directories, and in-memory uploads enter through the same
  validated request model; persisted job IDs resume through `execute(job_id)`.
- `open_creator` scopes database resources and LangGraph checkpoint lifecycle safely.

## Requirements

- Python 3.11 through 3.14
- FFmpeg and `ffprobe`
- FFmpeg built with `libass`
- Credentials for at least one configured AI provider
- Optional Docker Compose for PostgreSQL

## Quick start

Set up the development environment:

```bash
./shell/setup-dev.sh
```

Configure a provider in `.env`.

### OpenRouter

```dotenv
AI_PROVIDER=openrouter
OPENROUTER_API_KEY=your-openrouter-api-key
TTS_PROVIDER=openrouter
```

### OpenAI

```dotenv
AI_PROVIDER=openai
OPENAI_API_KEY=your-openai-api-key
TTS_PROVIDER=openai
```

### Google Gemini

```dotenv
AI_PROVIDER=google
GEMINI_API_KEY=your-gemini-api-key
TTS_PROVIDER=google
GOOGLE_CLOUD_PROJECT=your-project
```

### Anthropic generation with separate speech

```dotenv
AI_PROVIDER=anthropic
ANTHROPIC_API_KEY=your-anthropic-api-key
TTS_PROVIDER=openai
OPENAI_API_KEY=your-openai-api-key
```

Run the included example:

```bash
./shell/create-video.sh \
  --source-metadata sample/input1/source-metadata.json
```

Create a video directly from an authored Markdown script:

```bash
leo-video-creator --script ./sample/input9/video-script.md
```

Script mode reuses every authored scene's narration, visual direction, caption, duration, motion,
emphasis, and image assignment. It does not call the language-model planning stages; only speech
and media rendering providers are used.

Force a new deterministic revision after changing code, prompts, settings, or source inputs:

```bash
./shell/create-video.sh \
  --source-metadata sample/input1/source-metadata.json \
  --overwrite
```

Convert a readable Markdown metadata document into the JSON consumed by the pipeline:

```bash
./shell/create-video.sh \
  --create-metadata-json sample/input6/video-metadata.md
```

This writes `sample/input6/source-metadata.json`. To create a browser preview instead:

```bash
./shell/create-video.sh \
  --create-metadata-html sample/input6/video-metadata.md
```

This writes `sample/input6/source-metadata.html`. Both commands validate the Markdown document
against the video-job schema before writing the output.

## Python usage

Install or upgrade to the latest published release:

```bash
python -m pip install --upgrade leo-video-creator
```

For a reproducible deployment, pin the desired published version in your dependency lock file.

The optional web demo in [`apps/`](./apps/)
is intentionally independent from the published Python package. It uses FastAPI to
host the static frontend and API routes, and Uvicorn as the local ASGI server.
FastAPI and Uvicorn are declared in `requirements-app.txt`; they are not package
dependencies or package extras.

Load environment configuration and create a request from a local directory:

```python
from dotenv import load_dotenv

from leo_video_creator import SourceMetadata, VideoCreator, VideoJobRequest

load_dotenv()

source_metadata = SourceMetadata(
    author="Trieu",
    email=None,
    website=None,
    final_title="Top skills for the future of work",
    call_to_action="Which skill will you develop next?",
)

request = VideoJobRequest.from_directory(
    "sample/input1",
    topic="Top skills for the future of work",
    content_type="business_report",
    distribution_type="short_form",
    language="vi",
    source_notes="Explain only supported WEF figures and distinguish percentages from net points.",
    source_metadata=source_metadata,
)

with VideoCreator.open() as creator:
    result = creator.run(request, output="output/final-video.mp4")
    print(result.model_dump())
```

For an authored Markdown script:

```python
from leo_video_creator import VideoCreator, VideoJobRequest

request = VideoJobRequest.from_script("./sample/input9/video-script.md")

with VideoCreator.open() as creator:
    result = creator.run(request)
    print(result.model_dump())
```

`from_script(...)` resolves the script's input directory relative to the Markdown file and preserves
the authored narration and visual plans in the persisted job.

`run(request, output=...)` is the API equivalent of the CLI's create-and-deliver workflow. It
returns the same `VideoJobResult`, with `video` and `voiceover` replaced by the delivered paths.
The functional `open_creator(...)` context manager remains available for applications that prefer
it.

Submit and execute as separate workflow steps:

```python
with VideoCreator.open(storage_backend="sqlite") as creator:
    submission = creator.submit(request)
    result = creator.execute(submission.job_id)
```

Deliver final files to a requested path:

```python
with VideoCreator.open() as creator:
    result = creator.deliver("vid-your-job-id", "output/final-video.mp4")
```

`deliver` writes:

- `output/final-video.mp4`
- `output/narration_full.mp3`

`email` and `website` are optional. Omit them or pass `None`/blank values to suppress those rows in
the opening credit. `language` controls narration, summaries, subtitles, and the closing card:
`final_title` and `call_to_action` are translated into that language before `render_scenes`.

## Publish a generated video to YouTube Shorts

Publishing is a separate `video-to-social` LangGraph pipeline. It accepts the unchanged output of a
succeeded `text-to-video` job, validates the committed MP4, and publishes it to YouTube without
changing the generation job or re-rendering the media.

The workflow is: configure credentials, create a publishing JSON, plan from the generation
`job_id`, approve the destination channel, then execute and inspect the publishing record.

```bash
leo-video-creator publish plan \
  --config publishing.json \
  --job-id vid-your-generation-job-id
leo-video-creator publish approve publish-your-record-id \
  --channel-id UC_your_channel_id \
  --channel-title "Your Channel" \
  --actor-ref "operator:your-name" \
  --consent-version "youtube-v1"
leo-video-creator publish execute publish-your-record-id
leo-video-creator publish result publish-your-record-id
```

See the [video-to-social user guide](docs/video-to-social.md) for OAuth setup, the complete
publishing JSON, Python usage, scheduling, retries, and manual reconciliation.

## CLI

```bash
leo-video-creator \
  --input-dir photos \
  --topic "How AI changes the future of work" \
  --content-type business_report \
  --distribution-type short_form \
  --language vi \
  --provider openrouter \
  --tts-provider openrouter \
  --output output/video.mp4
```

Common options:

| Option | Purpose |
|---|---|
| `--source-metadata FILE` | Load metadata and request defaults |
| `--script MARKDOWN` | Create a video from authored narration and visual scenes |
| `--create-metadata-json MARKDOWN` | Create `source-metadata.json` beside the Markdown file |
| `--create-metadata-html MARKDOWN` | Create `source-metadata.html` beside the Markdown file |
| `--input-dir DIR` | Source image directory |
| `--topic TEXT` | Required generation topic |
| `--source-notes TEXT` | High-priority evidence and constraints |
| `--content-type TYPE` | Editorial strategy |
| `--distribution-type TYPE` | `long_form` or `short_form` |
| `--no-summary` | Disable the default two-scene key-takeaways section |
| `--language CODE` | Narration, summary, subtitle, scene, and closing-card language |
| `--provider NAME` | LLM/vision provider override |
| `--tts-provider NAME` | Speech provider override |
| `--storage-backend NAME` | `memory`, `sqlite`, or `postgres` |
| `--job-id ID` | Resume or execute an existing job |
| `--overwrite` | Create a fresh revision |

## Media and layout behavior

Videos follow this presentation order:

1. **Opening** — meaningful text-only hook with a specific title and caption.
2. **Details** — exactly one evidence-matched explanation for each input image.
3. **Summary 1** — `Key Takeaways` with exactly three supported ranked bullet points.
4. **Summary 2** — `One-line recap` synthesizing at least two supported takeaways into one answer.
5. **Final** — separately rendered title and CTA card.

For a three-image request, each image receives one explanation scene after the opening. The
distribution may add image-free editorial text cards to satisfy its segment range, then two summary
scenes and one closing card follow when summaries are enabled. Summary scenes never reuse source
images. The same source-image index is persisted through editorial narration, visual planning,
rendering, and subtitles.

Visual safe zones can be configured:

```dotenv
DETAIL_TITLE_ZONE=0.22
DETAIL_IMAGE_BOTTOM=0.80
DETAIL_IMAGE_PADDING=0.055
```

## Testing and development

```bash
pytest -m "not integration"
pytest tests/test_visuals.py::test_rendered_detail_video_frame_preserves_chart_edges
ruff check leo_video_pipeline leo_video_creator tests
python -m build --wheel
```

The test suite covers:

- provider payloads and structured outputs;
- retries, recovery, and artifact integrity;
- all seven content types combined with both distribution formats;
- exactly three ranked ideas and exactly two summary scenes when summaries are enabled, plus
  disabled-summary compatibility;
- summary ordering, scene counts, narration timing, and disabled-summary compatibility;
- multilingual narration and Vietnamese number pronunciation;
- image-to-audio/subtitle consistency;
- portrait, landscape, square, chart, screenshot, and content-rich rendering;
- mobile summary text safe zones and clipping prevention;
- actual FFmpeg-rendered frame edge preservation;
- package exports and PEP 561 typing metadata.

## Documentation

- [Architecture](https://github.com/trieu/leo-video-creator/blob/main/docs/architecture.md)
- [Kiến trúc hệ thống (Tiếng Việt)](https://github.com/trieu/leo-video-creator/blob/main/docs/architecture-vi.md)
- [Developer notes](https://github.com/trieu/leo-video-creator/blob/main/docs/developer-notes.md)
- [Publish videos to YouTube Shorts](docs/video-to-social.md)
- [Video publishing architecture and release contract](https://github.com/trieu/leo-video-creator/blob/main/docs/video-publishing.md)
- [Content types and distribution formats](https://github.com/trieu/leo-video-creator/blob/main/docs/content-types.md)
- [Loại nội dung và định dạng video (Tiếng Việt)](https://github.com/trieu/leo-video-creator/blob/main/docs/content-types-vi.md)

## Security

Keep credentials in `.env` or your deployment secret manager. Never commit:

- provider API keys;
- YouTube OAuth access, refresh, and client secrets;
- database URLs or passwords;
- service-account credentials;
- private source media.

## Funding

LEO Video Creator is independently developed and maintained. Community support helps fund
development, infrastructure, AI research, maintenance, and open-source documentation.

See [funding details](https://github.com/trieu/leo-video-creator/blob/main/funding/FUNDING.md), or scan the TPBank QR code:

[![TPBank QR Code](https://raw.githubusercontent.com/trieu/leo-video-creator/main/funding/tpbank.JPG)](https://github.com/trieu/leo-video-creator/blob/main/funding/FUNDING.md)

## Community

Use GitHub issues for bugs and feature proposals. Contributions should preserve the public Python
API, strict structured-output schemas, evidence-first behavior, and deterministic job identity.
