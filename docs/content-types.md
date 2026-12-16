# Content Types and Distribution

[Back to README](../README.md)

LEO separates editorial intent from delivery format. `content_type` controls the evidence,
narrative, voice, and visual guidance used at every generation stage; `distribution_type`
independently controls pace, segment count, and visual density.

Use `content_type` and `distribution_type` consistently in CLI arguments, JSON metadata, Python
requests, stored job specifications, and generated schemas.

## Content strategies

| `content_type` | Objective | Prompt emphasis |
|---|---|---|
| `learning` | Knowledge transfer | One concept at a time, supported explanations, examples, and retained takeaways. |
| `creative_ad` | Creative persuasion | Relevant audience need, supplied benefits, credible proof, and supported offers. |
| `business_report` | Decision support | Metric periods and units, comparisons, uncertainty, risks, and implications. |
| `book_summary` | Faithful synthesis | Only supplied book content, author's thesis, argument structure, and explicit evidence gaps. |
| `promotional` | Awareness and conversion | Supplied value proposition, audience relevance, brand position, evidence, and action. |
| `documentary` | Factual exploration | Supported context, chronology, perspectives, uncertainty, and significance. |
| `news_analysis` | Timely interpretation | Dated and attributed claims, context, competing interpretations, and uncertainty. |

Each strategy supplies dedicated guidance to image analysis, content enrichment, narration, and
visual planning. The strategy is a constraint on how the video is shaped, not permission to invent
facts or fill in missing source material.

## Opening scene contract

Every content type starts with a text-only hook that lasts at least five seconds. Scene 1 must contain
visible text and cannot reference a source image. Segment 1 must use the `hook` purpose so the
spoken opening and visual hook remain aligned.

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

The opening must earn attention immediately without sensationalism, unsupported certainty, a
product image, or a dense infographic. Source images can appear after the opening hook.

## Distribution formats

| `distribution_type` | Typical narration shape | Intended use |
|---|---|---|
| `long_form` | 6-10 segments, normally 8-22 seconds each | Complete explanation with examples, context, contrast, and recap. |
| `short_form` | 3-6 segments, normally 3-8 seconds each | Immediate hook, one central message, rapid pacing, and concise visuals. |

Any content strategy can be combined with either distribution format. For example,
`learning + short_form` creates an educational social clip, while
`news_analysis + long_form` creates a complete factual analysis.

For short-form videos, the pipeline selects the most important supported points instead of forcing
every strategy element into the limited runtime. A hook, CTA, example, risk analysis, chronology, or
competing interpretation is included only when the supplied evidence supports it.

## Evidence and attribution rules

- User `source_notes`, extracted image text, and visible image evidence are supplied source material,
  not independent verification.
- A URL in `source_notes` does not mean the pipeline fetched or checked that URL.
- Verified evidence, attributed source claims, interpretations, and missing evidence are kept
  separate in the generated content brief.
- Unsupported statistics, quotations, citations, chronology, causality, guarantees, testimonials,
  and offers must not be invented.
- When evidence is incomplete, the narrative is narrowed and the gap is recorded.
- Source attribution, contact details, and the closing CTA are rendered separately; scene prompts
  must not duplicate them.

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

## Request fields

| Field | Type | Default | Description |
|---|---|---|---|
| `topic` | `str` | Required | Subject the narration explains. |
| `keywords` | `tuple[str, ...]` | `()` | Optional terms that guide fact selection. |
| `content_type` | enum | `learning` | Selects the editorial strategy. |
| `distribution_type` | enum | `long_form` | Controls pacing and visual density. |
| `language` | `str` | `vi` | Narration language code. Supported values include `vi`, `en`, `ja`, `ko`, `zh`, `fr`, `de`, `es`, `th`, and `id`; `vn` is normalized to `vi`. |
| `source_notes` | `str` | `""` | Source context or constraints with high prompt priority. |
| `voice` | `str \| null` | `null` | Optional provider-specific voice override. |
| `revision` | `str` | `""` | Changes deterministic job identity without changing inputs. |

`source_notes` should contain source context, constraints, facts that must be covered, or claims that
must be treated cautiously. Supplied notes and image text are not independently verified, and
providing a URL does not mean the pipeline has fetched or checked it. `keywords` guide selection
but do not replace source verification. Short-form prompts prioritize the most important supported
points rather than forcing every suggested element into the available segments. Use the optional
`revision` field to distinguish a changed prompt request from otherwise identical inputs.
