# Content Types and Distribution

[Back to README](../README.md)

LEO separates editorial intent from delivery format. `content_type` selects how the story is
researched and presented; `distribution_type` independently controls pace, segment count, and visual
density.

Use `content_type` and `distribution_type` consistently in CLI arguments, JSON metadata, Python
requests, stored job specifications, and generated schemas.

## Content strategies

| `content_type` | Objective | Prompt emphasis |
|---|---|---|
| `learning` | Knowledge transfer | Progressive explanation, examples, misconceptions, and retention. |
| `creative_ad` | Creative persuasion | Audience tension, emotional story, benefits, and distinctive visuals. |
| `business_report` | Decision support | KPI accuracy, trends, uncertainty, risks, and implications. |
| `book_summary` | Faithful synthesis | Central thesis, key ideas, argument structure, and source fidelity. |
| `promotional` | Awareness and conversion | Value proposition, brand position, evidence, and CTA. |
| `documentary` | Factual exploration | Historical evidence, chronology, perspectives, and significance. |
| `news_analysis` | Timely interpretation | Source verification, context, causes, perspectives, and implications. |

## Distribution formats

| `distribution_type` | Typical narration shape | Intended use |
|---|---|---|
| `long_form` | 6-10 segments, normally 8-22 seconds each | Complete explanation with examples, context, contrast, and recap. |
| `short_form` | 3-6 segments, normally 3-8 seconds each | Immediate hook, one central message, rapid pacing, and concise visuals. |

Any content strategy can be combined with either distribution format. For example,
`learning + short_form` creates an educational social clip, while
`news_analysis + long_form` creates a complete factual analysis.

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
must be treated cautiously. `keywords` guide selection but do not replace source verification.
