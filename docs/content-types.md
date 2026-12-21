# Content Types and Distribution

[Back to README](../README.md) · [Vietnamese version](content-types-vi.md)

LEO separates **what the video is trying to communicate** from **how it is delivered**:

- `content_type` selects the editorial strategy: audience intent, evidence treatment, narrative
  structure, voice direction, hook, visual language, and summary ranking.
- `distribution_type` selects the delivery format: editorial segment limits, pacing, sentence
  length, title/caption length, hook timing, and visual density.

Every request combines exactly one value from each dimension. The same `PromptStrategy` composition
is used by vision analysis, content enrichment, narration, visual planning, takeaway extraction, and
summary generation. Unknown values are rejected; they are not silently mapped to another strategy.

## Contents

- [Content type matrix](#content-type-matrix)
- [How to choose a type](#how-to-choose-a-type)
- [Distribution matrix](#distribution-matrix)
- [Content and distribution combinations](#content-and-distribution-combinations)
- [End-to-end strategy flow](#end-to-end-strategy-flow)
- [Opening scene](#opening-scene)
- [Editorial, summary, and closing sections](#editorial-summary-and-closing-sections)
- [Evidence and attribution contract](#evidence-and-attribution-contract)
- [Language contract](#language-contract)
- [Request and compatibility rules](#request-and-compatibility-rules)
- [Examples](#examples)
- [Request field reference](#request-field-reference)

## Content type matrix

| `content_type` | Best use cases | Intended audience outcome | Evidence and narrative emphasis | Preferred voice and visuals | Do not use it to |
|---|---|---|---|---|---|
| `learning` | Concept explainers, tutorials, process walkthroughs, onboarding, technology or science education, training material | Understand a mechanism or concept, retain a definition, and apply a supported lesson | Progressive explanation, concrete examples, supported causal links, misconception handling only when relevant, memorable takeaway | Warm, clear educator; diagrams, definitions, sequences, comparisons, and principle cards | Invent examples, mechanisms, causal claims, or specialist definitions not present in the supplied material |
| `creative_ad` | Campaign concepts, product-use stories, launch ideas, audience-problem/solution creative, proof-led advertising concepts | Feel a specific audience tension and understand one credible solution or benefit | Supplied audience need, creative idea, value proposition, visible proof, supported benefit, and CTA only when supplied | Confident but credible commercial delivery; authentic product/use context and concise benefit cards | Invent product performance, safety claims, awards, testimonials, scarcity, pricing, offers, or guarantees |
| `business_report` | KPI reviews, dashboards, market updates, financial/operational reporting, risk and decision briefings | Extract the decision-relevant finding, understand comparisons and limitations, and identify implications | Metrics, periods, units, denominators, comparisons, risks, uncertainty, implications, and next steps; no estimated missing KPI | Measured executive presenter; legible charts/tables, KPI, trend, comparison, and risk cards; OCR uses high-resolution media and medium vision thinking | Fill missing values, smooth contradictory metrics, imply causality, or convert a metric's denominator/period into a different claim |
| `book_summary` | Summaries of supplied pages, chapter extracts, argument diagrams, annotated passages, lecture notes based on a book | Understand the author's supplied thesis, relationships, arguments, applications, and limits | Author-attributed claims separated from interpretation; thesis and supporting logic only from supplied book content | Thoughtful educator; pages, concept maps, argument flows, quotation cards, or a relevant cover | Infer the contents, thesis, quotations, or lessons from a title, cover, or bibliographic metadata alone |
| `promotional` | Brand positioning, service/product introductions, event promotion, benefit-led campaigns, audience-specific calls to action | Understand the supported value proposition, why it is relevant, and what credible action to take | Audience, benefits, brand position, supporting evidence, one desired action, and clear separation between promotion and verified fact | Confident audience-focused presenter; supplied brand assets, benefit cards, and only visible/supplied offer details | Fabricate logos, interfaces, testimonials, discounts, rankings, outcomes, urgency, or contact/CTA details |
| `documentary` | Historical explainer, place/community story, investigative or contextual subject, people/process documentary | Understand context, chronology, competing perspectives, significance, consequences, and uncertainty | Credible evidence, chronology, people/places/documents, multiple relevant perspectives, consequence, and restrained interpretation | Measured documentary narrator; authentic imagery, places, documents, timelines, and restrained context cards | Infer identities, intent, chronology, unseen events, dramatized scenes, or certainty not established by sources |
| `news_analysis` | A dated development, policy change, incident analysis, market event, source-attributed current-affairs explainer | Understand what changed, what is supported, who claims what, why it matters, and which questions remain | Dates, provenance, reporting, attributed claims, interpretation, competing explanations, uncertainty, and audience implications | Calm precise analyst; relevant source imagery, timeline cards, supported data, and attribution in narration | Treat headlines/screenshots as independent verification, manufacture a causal chain, omit dates/provenance, or use sensational certainty |

The content type is an interpretation policy, not permission to enlarge the evidence set. No content
strategy authorizes web browsing, external fact checking, or fabrication of missing facts.

## How to choose a type

### Similar content types

- **`creative_ad` vs `promotional`**
  Choose `creative_ad` for one focused creative hook, audience tension, solution, and supported
  benefit. Choose `promotional` for broader brand positioning, a clear value proposition, and a
  credible action.

- **`business_report` vs `documentary`**
  Choose `business_report` when numerical correctness, metric definitions, time periods, units,
  comparisons, risk, and decisions dominate. Choose `documentary` when chronology, people, places,
  multiple perspectives, and broader significance dominate.

- **`news_analysis` vs `documentary`**
  Choose `news_analysis` for a specific dated development, what changed, source attribution,
  competing interpretations, and why it matters now. Choose `documentary` for a broader factual
  subject that may span a longer historical or thematic arc.

- **`book_summary` vs `learning`**
  Choose `book_summary` when the output must faithfully summarize an author's supplied argument.
  Choose `learning` when the goal is to teach the underlying concept independently of a particular
  author's argument.

- **`business_report` vs `learning`**
  Choose `business_report` for executive interpretation of supplied metrics. Choose `learning` when
  the primary task is explaining a concept or mechanism rather than deciding from a report.

### Quick decision questions

1. Are numerical definitions and business decisions central? Use `business_report`.
2. Is the source specifically a dated development with competing claims? Use `news_analysis`.
3. Is the audience expected to learn a mechanism or concept? Use `learning`.
4. Is faithful author-attributed book content the point? Use `book_summary`.
5. Is the main frame a historical, thematic, or human-contextual subject? Use `documentary`.
6. Is it a focused campaign idea? Use `creative_ad`.
7. Is it broader brand positioning plus a credible action? Use `promotional`.

## Distribution matrix

| `distribution_type` | Best use cases | Editorial segment range | Preferred generation shape | Normal segment runtime | Sentence target | Visual/text limits | Hook target |
|---|---|---:|---|---|---|---|---|
| `long_form` | Full explainers, reports, documentary or news analysis, training, detailed book synthesis | 7-13 | 1 hook + 6-12 explanation scenes | Normally 8-22 seconds each | Ideally 8-18 words | Titles at most 7 words; captions at most 14 words; room for complete evidence and phone-readable text | Earn attention within the first 3 spoken seconds |
| `short_form` | Social clips, quick education, executive highlights, teaser-style campaign content, rapid explainers | 2-6 | 1 hook + 1-5 explanation scenes | Normally 3-8 seconds each | Ideally 5-12 words | Titles at most 4 words; captions at most 9 words; prompt describes this as “under 5” and “under 10” words | Strongest supported hook in the first spoken sentence, within 1-2 seconds and without a greeting |

The segment range is an enforced editorial validation boundary. The generation target is prompt
guidance, not a guarantee that every accepted result uses the middle of that range.

### Important image-count interaction

When images are supplied, every input image must be assigned exactly once to an explanation scene.
Additional explanation scenes use text cards and have `source_image_index=null`:

```text
1 opening segment + 1-5 explanation scenes  (short_form)
1 opening segment + 6-12 explanation scenes (long_form)
```

Images are not silently dropped or reused. Without images, the same scene ranges apply using supported
text-card explanations.

## Content and distribution combinations

Every content type composes with both distribution formats:

| `content_type` | `long_form` use case | `short_form` use case |
|---|---|---|
| `learning` | Complete concept progression with examples, contrasts, and recap | One mechanism or lesson with the strongest visual example |
| `creative_ad` | Developed campaign story with audience tension, solution, proof, and supported CTA | One immediate problem/benefit proposition with one proof point |
| `business_report` | Executive findings, KPI definitions, comparisons, risks, and decisions | One supported headline metric and one consequence |
| `book_summary` | Central thesis, major arguments, relationships, and supported applications | One central argument or distinction from supplied pages |
| `promotional` | Audience, value proposition, differentiated benefits, evidence, and desired action | One benefit-led audience outcome and a concise supported action |
| `documentary` | Chronology, context, perspectives, consequence, and conclusion | One defining fact, tension, or moment with restrained context |
| `news_analysis` | What changed, source claims, competing interpretations, causes/effects, and open questions | One dated change, why it matters, and the strongest uncertainty or attribution |

`short_form` does not force every strategy component into a small runtime. The prompt selects the
most important supported points. A CTA, example, risk analysis, chronology, or competing
interpretation appears only if the supplied evidence supports it.

## End-to-end strategy flow

```mermaid
flowchart TD
    REQ["VideoJobRequest<br/>content_type + distribution_type"]
    STRATEGY["PromptStrategy<br/>composes one content strategy + one distribution strategy"]
    VISION["Vision analysis<br/>content-specific reading priorities"]
    CONTENT["Content brief<br/>verified facts / claims / interpretations / gaps"]
    NARRATION["Editorial narration<br/>audio-first, language-safe, image-bound"]
    TAKEAWAYS["Key takeaway extraction<br/>content-specific ranking"]
    SUMMARY["Summary plan<br/>distribution-specific copy/runtime limits"]
    VISUALS["Visual plan<br/>content-specific layouts + one-to-one image mapping"]
    AUDIO["Audio timeline<br/>sentence-level TTS and timing"]
    RENDER["Scenes and closing<br/>opening + details + summary + final card"]

    REQ --> STRATEGY
    STRATEGY --> VISION --> CONTENT --> NARRATION
    NARRATION --> TAKEAWAYS --> SUMMARY
    NARRATION --> VISUALS
    VISION --> VISUALS
    NARRATION --> AUDIO
    SUMMARY --> AUDIO
    SUMMARY --> RENDER
    VISUALS --> RENDER
    AUDIO --> RENDER
```

| Pipeline stage | Content-type effect | Distribution-type effect |
|---|---|---|
| Vision analysis | Chooses what to inspect: concepts, offers, metrics, book passages, brand evidence, factual context, or news provenance. | None beyond the shared image evidence that later stages will prioritize. `business_report` uniquely forces high-resolution image/OCR media and medium vision thinking. |
| Content enrichment | Applies that strategy's objective and evidence policy while separating facts, attributed claims, interpretations, and gaps. | Chooses completeness and prioritization guidance. |
| Editorial narration | Shapes the argument, purpose, voice, and required treatment of evidence. | Enforces segment count/range, target duration, sentence length, and hook timing. |
| Key takeaways | Ranks the three most important content-specific ideas. | Does not change the maximum of three ideas; ranking and downstream presentation still use the selected evidence. |
| Summary generation | Uses content-specific ranking guidance and required uncertainty/attribution. | Enforces scene duration and title/caption word limits. |
| Visual planning | Chooses diagrams, metrics, authentic imagery, documents, concepts, campaign assets, or context cards according to the strategy. | Changes text density, pace, and motion/readability guidance. |
| TTS and rendering | Uses the composed voice direction and profile. | Uses measured timing, bounded scene runtime, and mobile readability constraints. |

## Opening scene

Every video begins with a text-only hook:

- scene 1 cannot use a source image;
- scene 1 must have a title, caption, and highlight;
- the opening title must be specific and descriptive, not a generic label such as `Introduction`;
- narration segment 1 must have `purpose="hook"`;
- the rendered opening lasts at least five seconds;
- long-form content should earn attention within three seconds;
- short-form content should deliver the hook in the first spoken sentence within one or two seconds.

Content-specific opening behavior:

| `content_type` | Opening strategy |
|---|---|
| `learning` | A specific curiosity-driving question or concise concept hook. |
| `creative_ad` | Immediate audience tension plus a supported benefit; no invented claim or CTA. |
| `business_report` | A decision question or the strongest supported headline metric. |
| `book_summary` | A supplied central question, tension, or idea; never an unseen thesis. |
| `promotional` | A relevant audience outcome plus a distinctive supported value proposition. |
| `documentary` | A central question, human stake, or mystery supported by the supplied evidence. |
| `news_analysis` | What changed or why it matters, in neutral date-anchored language. |

Source attribution, contact details, author credit, and the closing CTA are renderer concerns and
must not be duplicated in the planned opening text.

## Editorial, summary, and closing sections

The presentation order is:

1. **Opening:** a meaningful text-only hook.
2. **Editorial details:** normally one explanation for each supplied image, or text-card scenes for
   an image-free request.
3. **Summary:** two mobile-first text-card scenes before the closing card, unless
   `summary_enabled=False`.
4. **Closing:** a separately rendered title/CTA card owned by the renderer.

### Editorial contracts

With source images:

- there is exactly one opening plus one explanation segment per image;
- every input image is assigned exactly once;
- the narration's `source_image_index` must match the visual scene's `image_index`;
- the opening is the only editorial text card;
- image details are assigned by evidence relevance, while input manifest indices preserve the
  deterministic source order;
- figures in a scene title/caption/highlight are checked against the selected image's visible
  text/evidence;
- images cannot be reused.

For local CLI jobs, an image-free directory first receives one generated 3:4 topic image, so the
normal source-image editorial contract applies. Truly image-free Python/API requests can use text
cards for the narration segments, with the same one-scene-per-segment rule.

### Summary contract

When `summary_enabled=True`, the pipeline:

1. reads the complete content brief, all image evidence, source notes, and editorial narration;
2. extracts up to three distinct ranked ideas with concrete supporting evidence;
3. records an explicit evidence gap if fewer than three ideas are supportable;
4. generates exactly two summary scenes:
   - scene 1: exact `Key Takeaways` header with up to three ranked bullet points and an explicit evidence note when support is incomplete;
   - scene 2: an `One-line recap` containing only the strongest supported insight;
5. renders them as localized 9:16 text cards without source images; and
6. inserts them immediately before the closing card.

Summary cards use the selected distribution limits and the content strategy's ranking guidance. If
fewer than three supported ideas exist, scene 1 displays only the available bullets and explicitly
states the evidence limit. Scene 2 remains a recap of rank 1, or an explicit evidence limitation
when no ideas are supported. A measured summary narration that exceeds the runtime ceiling may
receive one validated summary-only repair; presentation metadata and unaffected scenes must remain
unchanged.

When `summary_enabled=False`, takeaway extraction and summary generation return validated empty
results, so the final sequence is editorial scenes plus the closing card.

### Counts reported by the result

`VideoJobResult` separates:

- `editorial_segments`;
- `editorial_content_segments`, excluding the opening;
- `summary_segments`;
- `opening_scenes`;
- `closing_scenes`;
- `rendered_scenes`; and
- `segments`, meaning all narrated segments including summary narration.

## Evidence and attribution contract

All content types share these rules:

- User `source_notes`, extracted image text, and visible image evidence are supplied source material,
  not independent verification.
- A URL in `source_notes` is context only; the current pipeline does not fetch or check that URL.
- `verified_facts`, attributed claims, `interpretations`, and `missing_evidence` remain distinct.
- Unsupported statistics, quotations, chronology, citations, causality, guarantees, testimonials,
  offers, outcomes, and hidden source context are not invented.
- If evidence is incomplete, the narrative is narrowed and the gap is recorded.
- Keywords guide prioritization; they do not add facts.
- OCR language is evidence, not automatically spoken script.
- Narration numbers, dates, percentages, units, and symbols are converted to natural
  target-language words before TTS.
- Source attribution, contact details, final title, and closing CTA are rendered separately and must
  not be duplicated in editorial or summary scene text.
- A `book_summary`, news image, brand asset, chart, or cover does not prove more than what is visibly
  or explicitly supplied.

`PromptRunner` validates each structured response and permits one corrective second prompt. Provider
adapters can separately retry transient transport/provider failures. Invalid schemas or contract
violations fail explicitly.

## Language contract

`language` applies to the generated content brief, narration, summary narration, and scene text. OCR
may preserve exact source-language text in the evidence inventory, but final narration must be in
the requested language and must not copy an unintended source-language sentence.

Supported codes:

| Code | Language | Locale |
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

The alias `vn` is normalized to `vi`. Language, provider voice compatibility, spoken numbers, and
the presence of unrecoverable digits are validated before TTS.

## Request and compatibility rules

### Shared validation

Across CLI, JSON metadata, and Python requests:

- `topic` must be non-empty;
- `content_type` must be one of the seven values in the content matrix;
- `distribution_type` must be `long_form` or `short_form`;
- image names must be unique, contain no path separators, and use a supported extension;
- the default image limit is 40 and is configured by `MAX_IMAGES`;
- provider and TTS provider values are validated enums;
- `summary_enabled` is a strict boolean;
- the selected language must be supported;
- the combined image count, editorial segment count, and distribution range must remain compatible.

### Provider selection

`provider` controls language and vision generation. It can be `google`, `openai`, `anthropic`, or
`openrouter`. `tts_provider` controls speech and can be `google`, `openai`, or `openrouter`. Anthropic
is generation-only, so a separate supported TTS provider must be configured.

An explicit CLI/Python request override is frozen into the job's generation settings. An omitted or
`null` override preserves the environment-derived provider configuration. Provider selection does
not change the evidence or content-type contracts.

## Examples

### CLI: educational short-form video

```bash
./shell/create-video.sh \
  --input-dir photos \
  --topic "How vector search works" \
  --content-type learning \
  --distribution-type short_form \
  --language en \
  --no-summary
```

### CLI: long-form factual analysis

```bash
./shell/create-video.sh \
  --input-dir photos \
  --topic "What the latest AI regulation changes mean" \
  --content-type news_analysis \
  --distribution-type long_form \
  --language en
```

### Python: content-specific requests

```python
from leo_video_creator import VideoJobRequest

learning_clip = VideoJobRequest(
    topic="How vector search works",
    content_type="learning",
    distribution_type="short_form",
    language="en",
    summary_enabled=False,
)

business_brief = VideoJobRequest(
    topic="Quarterly operating performance",
    content_type="business_report",
    distribution_type="long_form",
    language="en",
    source_notes=(
        "Use only supplied KPI periods and units. "
        "Do not infer missing values or causality."
    ),
)
```

### Python: local source directory

```python
from leo_video_creator import VideoJobRequest, open_creator

request = VideoJobRequest.from_directory(
    "sample/input1",
    topic="What the supplied evidence says",
    content_type="business_report",
    distribution_type="short_form",
    language="vi",
    source_notes="Preserve percentages and distinguish net points from percentages.",
)

with open_creator() as creator:
    result = creator.run(request)
```

`from_directory` loads supported image files from the directory and sorts them by file name for
deterministic manifest indices. The narration planner can assign the semantic evidence to those
indices in any valid order, but every image is used exactly once.

## Request field reference

| Field | Type | Default | Effect |
|---|---|---|---|
| `topic` | `str` | Required | Subject the narration explains. |
| `images` | `tuple[VideoInput, ...]` | `()` | In-memory image uploads; unique names and supported extensions are required. |
| `keywords` | `tuple[str, ...]` | `()` | Optional terms that guide content prioritization; not independent evidence. |
| `content_type` | enum | `learning` | Selects the editorial strategy and content-specific prompting. |
| `distribution_type` | enum | `long_form` | Selects pacing, editorial limits, runtime, sentence, and text-density constraints. |
| `summary_enabled` | `bool` | `true` | Generates the two-scene key-takeaways section; CLI uses `--no-summary` to disable it. |
| `language` | `str` | `vi` | Narration, summary, and scene language; `vn` becomes `vi`. |
| `source_notes` | `str` | `""` | High-priority user context, facts, constraints, and cautions. |
| `voice` | `str \| null` | `null` | Optional provider-compatible TTS voice override; omission uses configured voice. |
| `source_metadata` | `SourceMetadata` | Packaged/sample default | Author, contact, website, closing title/CTA, and optional default music. |
| `music` | `VideoInput \| null` | `null` | Optional uploaded background music; otherwise source metadata may supply a file. |
| `provider` | enum or `null` | `null` | Language/vision override: `google`, `openai`, `anthropic`, or `openrouter`. |
| `tts_provider` | enum or `null` | `null` | Speech override: `google`, `openai`, or `openrouter`. |
| `revision` | `str` | `""` | Changes deterministic job identity without changing source bytes. |

`revision`, request fields, provider-influenced generation settings, source metadata, input hashes,
and `PIPELINE_VERSION` participate in job identity. Operational secrets and concurrency settings do
not.

For pipeline architecture, see [Architecture](architecture.md). For CLI, API, provider, storage, and
deployment setup, see [Developer Notes](developer-notes.md).
