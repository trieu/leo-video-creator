# Content Types and Distribution

[Back to README](../README.md)

LEO separates editorial intent from delivery format:

- `content_type` controls how supplied evidence is interpreted, narrated, voiced, and visualized.
- `distribution_type` controls segment count, pacing, sentence length, hook timing, and visual
  density.

Use `content_type` and `distribution_type` consistently in CLI arguments, JSON metadata, Python
requests, and stored job specifications. Both values are validated enums; unknown values are
rejected rather than silently mapped to another strategy.

## Content strategies

| `content_type` | Use it for | Narration and evidence emphasis | Visual/voice emphasis |
|---|---|---|---|
| `learning` | Explaining a concept or process | Teach one cognitive unit at a time; define specialist terms; explain supported causal links; use examples and memorable takeaways. | Warm, clear educator; diagrams and concise definition, sequence, comparison, or principle cards. |
| `creative_ad` | Presenting a creative campaign or idea | Connect a supplied audience need to a supported benefit and solution; use proof or a CTA only when supplied. | Confident but credible commercial delivery; authentic product/use context; never fabricate offers, testimonials, guarantees, or performance. |
| `business_report` | Executive and KPI-oriented reporting | Preserve metric periods, units, denominators, comparisons, risks, implications, and uncertainty; never estimate missing KPIs or imply unsupported causality. | Measured executive voice; legible charts/tables and concise KPI, trend, comparison, or risk cards. OCR uses high-resolution image input and medium thinking. |
| `book_summary` | Summarizing supplied book material | Separate the author's stated ideas from interpretation; describe thesis, argument, relationships, and applications only when the supplied material supports them. | Calm, thoughtful educator; supplied pages, concept maps, argument flows, or quote cards. A cover alone does not establish the book's contents or thesis. |
| `promotional` | Communicating a supported value proposition and desired action | Identify the audience, supported benefits, brand position, evidence, and one credible action; keep promotional framing distinct from verified fact. | Confident, audience-focused delivery; supplied brand assets and supported benefits; do not fabricate logos, offers, interfaces, rankings, outcomes, or urgency. |
| `documentary` | Exploring a factual subject with context and significance | Organize supplied evidence into chronology, multiple relevant perspectives, uncertainty, consequences, and a meaningful conclusion. | Measured documentary voice; authentic imagery, places, documents, and restrained context cards; do not dramatize unseen events. |
| `news_analysis` | Explaining a current development and why it matters | Separate supplied reporting, attributed claims, interpretation, and open questions; preserve dates and competing interpretations. | Calm, precise analyst; relevant source imagery, timeline cards, supported data, and attribution in narration rather than scene text. |

Each strategy supplies dedicated guidance to:

1. vision analysis;
2. content enrichment;
3. audio-first narration;
4. visual planning;
5. key-idea extraction and summary prioritization.

The strategy constrains how a video is shaped. It never authorizes the model to fill evidence gaps.

### Choosing between similar strategies

- Use `creative_ad` for a focused creative hook, audience tension, and a supported solution or
  benefit. Use `promotional` for broader brand positioning, a clear value proposition, and a
  credible action.
- Use `business_report` when numerical correctness, metric definitions, periods, units,
  comparisons, and decision implications are central. Use `documentary` when chronology, people,
  places, multiple perspectives, and broader significance are central.
- Use `news_analysis` for a specific dated development, what changed, attribution, competing
  interpretations, and why the development matters. Do not use it as a general news-summary
  label when source dates and provenance are unavailable.
- Use `book_summary` only when the supplied material contains enough book content to summarize.
  A cover, title, or bibliographic metadata alone leads to an evidence-gap report rather than an
  invented thesis.

## Opening scene contract

Every generated video begins with a text-only hook:

- scene 1 cannot use a source image;
- scene 1 must contain a title, caption, or highlight;
- the rendered opening scene lasts at least five seconds;
- narration segment 1 must use the `hook` purpose;
- spoken attention timing still depends on `distribution_type`: within three seconds for
  `long_form`, or within one to two seconds for `short_form`.

The hook is adapted to the selected strategy:

| `content_type` | Attention strategy |
|---|---|
| `learning` | Turn the topic into a specific curiosity-driving question or concise concept hook. |
| `creative_ad` | Introduce an immediate audience need and a supported benefit; avoid invented claims. |
| `business_report` | Lead with a decision question or the strongest supported headline metric. |
| `book_summary` | Present a supplied central question, tension, or idea without inventing an unseen thesis. |
| `promotional` | Connect a relevant audience outcome to the distinctive supported value proposition. |
| `documentary` | Establish a central question, human stake, or evidence-backed mystery. |
| `news_analysis` | State what changed or why it matters in neutral, date-anchored language. |

The opening must earn attention without sensationalism, unsupported certainty, or a dense
infographic. Product images, logos, interfaces, offers, news images, and CTAs are deliberately
excluded from scene 1 when those details are relevant to the selected strategy.

When source images are supplied, the video uses these presentation sections:

1. **Opening:** scene 1 is a meaningful text-only hook with a specific title and supporting caption.
2. **Details:** each supplied source image receives exactly one explanation scene, in input order,
   with concise title, caption, highlight, and the matching narration segment.
3. **Summary:** four 9:16 text-card scenes appear before the closing card: one overview followed by
   one scene for each ranked key idea. Missing evidence is stated explicitly rather than fabricated.
4. **Final:** the renderer creates a separate closing title/CTA card; it is not part of the visual
   model plan.

For three input images, the narration plan therefore contains four segments:
one opening plus three image-explanation segments. The separate summary plan adds four more
text-card segments, followed by the renderer-owned closing card. Generic text-card detail scenes
and image reuse are rejected when image inputs exist. Images are assigned by evidence relevance,
not alphabetical file order; visible figures and labels in scene text must occur in the selected
image.

## Distribution formats

| `distribution_type` | Accepted segment range | Generation target | Sentence target | Visual limits |
|---|---:|---|---|---|
| `long_form` | 3-16 | 6-10 segments, normally 8-22 seconds each | Ideally 8-18 words | Titles up to 7 words; captions up to 14 words; varied visuals with room for phone-readable text. |
| `short_form` | 3-6 | 3-6 segments, normally 3-8 seconds each | Ideally 5-12 words | Titles under 5 words; captions under 10 words; one dominant idea per card and rapid but readable transitions. |

Any content strategy can be combined with either distribution format. For example,
`learning + short_form` creates an educational social clip, while
`news_analysis + long_form` creates a complete factual analysis.

The segment range is a validation boundary. The generation target is the preferred shape in the
prompt, not a guarantee that every accepted job uses the exact middle of the range. These limits
apply to editorial narration, including the opening and image-detail segments. They do not include
the four summary segments or the non-narrated closing card. Results report opening, editorial
content, summary, closing, and total rendered scene counts separately.

For short-form videos, the pipeline selects the most important supported points instead of forcing
every strategy element into the limited runtime. A hook, CTA, example, risk analysis, chronology,
or competing interpretation appears only when the supplied evidence supports it.

## Evidence and attribution rules

- User `source_notes`, extracted image text, and visible image evidence are supplied source material,
  not independent verification.
- A URL in `source_notes` does not mean the pipeline fetched or checked that URL.
- Verified evidence, attributed source claims, interpretations, and missing evidence are kept
  separate in the generated content brief.
- Unsupported statistics, quotations, citations, chronology, causality, guarantees, testimonials,
  and offers must not be invented.
- When evidence is incomplete, the narrative is narrowed and the gap is recorded.
- English or other source-language OCR is evidence, not spoken script. The narration must be
  localized to `language`.
- Narration numbers, dates, percentages, units, and symbols must be written as natural target-language
  words. For Vietnamese, `100` must be generated as speech such as `một trăm`, not read as an
  English number.
- Source attribution, contact details, and the closing CTA are rendered separately; scene prompts
  must not duplicate them.

## Language contract

`language` applies to the generated content brief, narration, and scene text. OCR may retain exact
source-language text in the evidence inventory, but the final spoken narration must not copy an
unintended English or other source-language sentence from an image or source note.

Supported codes are:

| Code | Language | Locale used for speech |
|---|---|---|
| `vi` | Vietnamese | `vi-VN` |
| `en` | English | `en-US` |
| `ja` | Japanese | `ja-JP` |
| `ko` | Korean | `ko-KR` |
| `zh` | Chinese | `cmn-CN` |
| `fr` | French | `fr-FR` |
| `de` | German | `de-DE` |
| `es` | Spanish | `es-ES` |
| `th` | Thai | `th-TH` |
| `id` | Indonesian | `id-ID` |

The alias `vn` is normalized to `vi`.

## CLI examples

```bash
# Educational short-form video
./create-video.sh \
  --input-dir photos \
  --topic "How vector search works" \
  --content-type learning \
  --distribution-type short_form \
  --language en

# Long-form factual analysis
./create-video.sh \
  --input-dir photos \
  --topic "What the latest AI regulation changes mean" \
  --content-type news_analysis \
  --distribution-type long_form \
  --language en
```

These arguments can be supplied through JSON source metadata as well. CLI arguments take
precedence during request resolution.

## Python examples

```python
from leo_video_creator import VideoJobRequest

learning_clip = VideoJobRequest(
    topic="How vector search works",
    content_type="learning",
    distribution_type="short_form",
    language="en",
)

news_analysis = VideoJobRequest(
    topic="What the latest AI regulation changes mean",
    content_type="news_analysis",
    distribution_type="long_form",
    language="en",
)
```

Use `VideoJobRequest.from_directory(...)` when images already exist on disk. It loads supported
image files into the request and sorts them by name for deterministic submission.

## Request fields

| Field | Type | Default | Description |
|---|---|---|---|
| `topic` | `str` | Required | Subject the narration explains. |
| `images` | `tuple[VideoInput, ...]` | `()` | In-memory image uploads; names must be unique and extensions must be supported. |
| `keywords` | `tuple[str, ...]` | `()` | Optional terms that guide fact selection. |
| `content_type` | enum | `learning` | Selects the editorial strategy. |
| `distribution_type` | enum | `long_form` | Controls pacing and visual density. |
| `summary_enabled` | `bool` | `true` | Generate the four-scene key-takeaways section; use CLI `--no-summary` to disable. |
| `language` | `str` | `vi` | Narration and scene language; `vn` is normalized to `vi`. |
| `source_notes` | `str` | `""` | Source context or constraints with high prompt priority. |
| `voice` | `str \| null` | `null` | Optional provider-specific voice override. |
| `source_metadata` | `SourceMetadata` | Packaged/sample default | Author, contact, website, final title, CTA, and optional background music. |
| `music` | `VideoInput \| null` | `null` | Optional in-memory background music upload. |
| `provider` | enum or `null` | `null` | Optional language/vision override: `google`, `openai`, `anthropic`, or `openrouter`. |
| `tts_provider` | enum or `null` | `null` | Optional speech override: `google`, `openai`, or `openrouter`. Anthropic requires an explicit TTS provider. |
| `revision` | `str` | `""` | Changes deterministic job identity without changing inputs. |

`source_notes` should contain source context, constraints, facts that must be covered, or claims that
must be treated cautiously. Supplied notes and image text are not independently verified, and
providing a URL does not mean the pipeline has fetched or checked it. `keywords` guide selection
but do not replace source verification. Short-form prompts prioritize the most important supported
points rather than forcing every suggested element into the available segments.

Use `revision` to distinguish a changed request from otherwise identical inputs. The job identity
also includes the persisted generation settings, request fields, input hashes, and pipeline version.
