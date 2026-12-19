# LEO Video Creator

[![PyPI version](https://img.shields.io/pypi/v/leo-video-creator.svg)](https://pypi.org/project/leo-video-creator/)
[![Python versions](https://img.shields.io/pypi/pyversions/leo-video-creator.svg)](https://pypi.org/project/leo-video-creator/)

An audio-first, fact-grounded Python library for turning a topic and a set of source images into a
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
<img src="https://raw.githubusercontent.com/trieu/leo-video-creator/main/sample/video-demo-screenshot.png" alt="Generated LEO video preview" height="450" />
</center>

<a href="https://youtube.com/shorts/h8r1oDrNp64?feature=share" target="_blank" >CDP là gì? Vì sao quan trọng? </a>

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

### Two-scene key takeaways, by default

LEO analyzes the **complete content brief, source notes, image evidence, and editorial narration** after the main content is written. It identifies up to three distinct ideas ranked by importance and builds **exactly two summary scenes**:

1. `Key Takeaways` — a header followed by up to three distinct bullet points highlighting the most important supported findings, insights, lessons, or implications.
2. `One-line recap` — a single concise sentence capturing the most important insight from the entire content. It reinforces the central message without introducing a new idea.

Summary behavior is evidence-first and content-aware:

- Learning, advertising, reporting, books, promotion, documentaries, and news use dedicated ranking guidance to identify relevant takeaways.
- The available takeaways are ranked by importance, based on the complete content and available evidence.
- The one-line recap expresses only the single most important idea. It must not combine multiple insights or introduce unsupported claims.
- Facts, metrics, periods, units, denominators, attribution, and uncertainty are preserved.
- Unsupported statistics, causality, quotes, and interpretations are rejected.
- When fewer than three distinct ideas are supported, the available takeaways are presented and missing points explicitly indicate an evidence gap instead of fabricating content.
- Summary scenes are designed for 9:16 mobile viewing, with short headlines, readable captions, strong visual hierarchy, safe-zone spacing, localized narration, and synchronized subtitles.
- The `Key Takeaways` scene uses a clear, readable layout with as many distinct supported bullets as are available, up to three. The `One-line recap` scene emphasizes one central message with minimal text.
- Summary scenes never reuse source images and never duplicate the author, contact details, or closing CTA.
- Both summary scenes are inserted immediately before the unchanged final-scene renderer.
- Use `--no-summary` or `summary_enabled=False` to render only the editorial sequence and closing scene.

**Expected scene structure:**

```text
Main Editorial Content
        |
        v
Key Takeaways
  • Supported takeaway 1
  • Supported takeaway 2 (when available)
  • Supported takeaway 3 (when available)
  Evidence gap note when fewer than three are supported
        |
        v
One-line recap
  The single most important insight.
        |
        v
Unchanged Final Scene
```

**Scene count: exactly 2 summary scenes**, regardless of content type.

### Evidence-grounded generation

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

### Audio-first storytelling

- Narration is generated and validated before visual planning.
- Supports long-form explanations and short-form social content.
- Editorial segment limits remain separate from summary and closing presentation scenes.
- Long-form summary titles allow up to 11 words and each visible bullet/recap up to 28 words.
  Short-form titles allow up to 8 words and each bullet/recap up to 18 words.
- Seven built-in content strategies:
  - `learning`
  - `creative_ad`
  - `business_report`
  - `book_summary`
  - `promotional`
  - `documentary`
  - `news_analysis`
- Opens with a meaningful text hook, assigns exactly one narration explanation to each input
  image, adds two evidence-grounded summary scenes by default, and renders a separate
  closing CTA card.
- Binds every narration segment to a `source_image_index`, so audio, subtitles, and visuals explain
  the same evidence.
- Extracts exactly three highest-value ideas from the complete content brief and evidence inventory,
  and rejects the summary rather than inventing unsupported takeaways.
- Returns explicit `editorial_segments`, `editorial_content_segments`, `summary_segments`,
  opening/closing counts, `rendered_scenes`, total duration, recorded token total, actual text/TTS
  model IDs, and total recorded model cost. Cost is `null` when provider cost data is incomplete.

### Language-safe narration

- Supported codes: `vi` (Vietnamese), `en` (English), `ja` (Japanese), `ko` (Korean),
  `zh` (Chinese), `fr` (French), `de` (German), `es` (Spanish), `th` (Thai), and `id`
  (Indonesian).
- `vn` is normalized to `vi`.
- OCR and image text in another language remain evidence; they are not copied into the spoken
  script.
- Detects and rejects source-language narration mixed into the requested language.
- Normalizes Vietnamese integers, decimals, percentages, dates, year ranges, and compound
  number words before TTS.
- Example: `82%` becomes `tám mươi hai phần trăm`; `2027–2032` is rendered as a natural
  Vietnamese spoken range.

### Provider-neutral AI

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

Generation and speech providers can be mixed. Anthropic is generation-only, so configure
`TTS_PROVIDER` explicitly.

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

### Content-aware visual rendering

Every image is classified before rendering:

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

### Production-ready audio and video assembly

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

### Synchronized subtitles

- Generated directly from the same sentence clips used for TTS timing.
- Burned in with ASS subtitles through FFmpeg/libass.
- Supports phrase highlighting and configurable font, outline, and margins.
- Wraps long Vietnamese and multilingual text into balanced, mobile-readable cards.
- Prevents subtitles from entering the source-image safe zone.
- Balances multi-line subtitle cards and highlights configured emphasis words.
- Uses ASS escaping and target-language-aware word display widths.

### Durable and resumable jobs

The pipeline uses LangGraph checkpoints and SHA-256 integrity receipts:

1. analyze source images;
2. enrich evidence;
3. write narration;
4. extract ranked key takeaways;
5. generate two summary scenes;
6. plan editorial visuals;
7. create narration audio;
8. render editorial and summary scenes;
9. assemble and validate the final video.

Completed stages resume without repeating paid provider calls. Failed requests can be requeued.
Per-job locks prevent two workers from executing the same job concurrently.

Storage backends:

- in-memory for tests and local workflows;
- SQLite for development and single-host deployments;
- PostgreSQL for shared workers.

### Fault-tolerant, deterministic workflows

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

### Package-quality public API

- Stable `leo_video_creator` import surface with PEP 561 typing markers.
- Immutable Pydantic request and result models.
- CLI, JSON metadata, Python, and web applications use the same `VideoJobRequest`.
- Scoped `open_creator` context manager manages database and checkpoint resources.
- Lifecycle methods:
  - `submit(request)`
  - `execute(job_id)`
  - `run(request)`
  - `deliver(job_id, output)`
- Atomic MP4 and MP3 delivery.
- `VideoJobRequest.from_directory(...)` for local-file workflows.
- The same request model is shared by CLI, JSON metadata, Python, FastAPI, Dagster, and Airflow
  adapters.
- Public imports and PEP 561 typing metadata are regression-tested.
- Source metadata keeps author, contact, website, final title, CTA, and optional default music in
  the reproducible job specification.

### Automation and deployment integrations

- Run one process locally, submit/execute through FastAPI, or enqueue workers with an orchestrator.
- The repository includes Dagster and Airflow adapter examples.
- Durable workflows can use SQLite for single-host execution or PostgreSQL plus a shared artifact
  mount for multiple workers.
- CLI JSON metadata, local-file directories, in-memory uploads, and resumed job IDs all enter
  through the same validated request boundary.
- `open_creator` scopes database resources and LangGraph checkpoint lifecycle safely.

## Requirements

- Python 3.11 or newer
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

Force a new deterministic revision after changing code, prompts, settings, or source inputs:

```bash
./shell/create-video.sh \
  --source-metadata sample/input1/source-metadata.json \
  --overwrite
```

## Python usage

Install the current `0.2.5` release:

```bash
python -m pip install "leo-video-creator==0.2.5"
```

To install the latest published release instead, omit the version constraint:

```bash
python -m pip install leo-video-creator
```

Create from a local directory:

```python
from leo_video_creator import VideoJobRequest, open_creator

request = VideoJobRequest.from_directory(
    "sample/input1",
    topic="Top skills for the future of work",
    content_type="business_report",
    distribution_type="short_form",
    language="vi",
    source_notes="Explain only supported WEF figures and distinguish percentages from net points.",
)

with open_creator() as creator:
    result = creator.run(request)
    print(result.model_dump())
```

Submit and execute as separate workflow steps:

```python
with open_creator(storage_backend="sqlite") as creator:
    submission = creator.submit(request)
    result = creator.execute(submission.job_id)
```

Deliver final files to a requested path:

```python
with open_creator() as creator:
    result = creator.deliver("vid-your-job-id", "output/final-video.mp4")
```

`deliver` writes:

- `output/final-video.mp4`
- `output/narration_full.mp3`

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
| `--input-dir DIR` | Source image directory |
| `--topic TEXT` | Required generation topic |
| `--source-notes TEXT` | High-priority evidence and constraints |
| `--content-type TYPE` | Editorial strategy |
| `--distribution-type TYPE` | `long_form` or `short_form` |
| `--no-summary` | Disable the default two-scene key-takeaways section |
| `--language CODE` | Narration and scene language |
| `--provider NAME` | LLM/vision provider override |
| `--tts-provider NAME` | Speech provider override |
| `--storage-backend NAME` | `memory`, `sqlite`, or `postgres` |
| `--job-id ID` | Resume or execute an existing job |
| `--overwrite` | Create a fresh revision |

## Media and layout behavior

Videos follow this presentation order:

1. **Opening** — meaningful text-only hook with a specific title and caption.
2. **Details** — exactly one evidence-matched explanation for each input image.
3. **Summary 1** — `Key Takeaways` with up to three ranked bullet points and an explicit evidence note when needed.
4. **Summary 2** — `One-line recap` containing only the strongest supported insight.
5. **Final** — separately rendered title and CTA card.

For a three-image request, LEO creates one opening, three image explanation scenes, two summary
scenes, and one closing card. Summary scenes use text cards and never reuse source images. The same
source-image index is persisted through editorial narration, visual planning, rendering, and
subtitles.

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
- up to three ranked ideas, evidence gaps, and exactly two summary scenes;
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
- [Content types and distribution formats](https://github.com/trieu/leo-video-creator/blob/main/docs/content-types.md)
- [Loại nội dung và định dạng video (Tiếng Việt)](https://github.com/trieu/leo-video-creator/blob/main/docs/content-types-vi.md)

## Security

Keep credentials in `.env` or your deployment secret manager. Never commit:

- provider API keys;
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
