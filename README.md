# LEO Video Creator

Turn a topic and a folder of images into a narrated, captioned video. LEO analyzes the images,
builds a fact-grounded story, writes narration, plans visuals, generates speech, renders scenes,
and assembles the final MP4 with synchronized subtitles and optional background music.

## Core features

- **Audio-first workflow:** narration is planned before scene visuals.
- **Multiple content strategies:** learning, advertising, business reporting, book summaries,
  documentaries, news analysis, and promotion.
- **Flexible distribution:** long-form explanation or short-form social output.
- **Durable jobs:** resumable LangGraph execution with artifact integrity receipts and per-job locks.
- **Local or shared state:** memory, SQLite, or PostgreSQL job backends.
- **Python and CLI APIs:** run through the same `VideoCreator`/`VideoService` application boundary.
- **Multiple providers:** Google Gemini/Vertex AI and OpenRouter for generation, with Google or
  OpenRouter text-to-speech.
- **Atomic delivery:** generated MP4 and MP3 artifacts are staged and replaced safely.

## Quick start

Requirements:

- Python 3.11 or newer
- FFmpeg and `ffprobe`, with the FFmpeg `libass` subtitles filter
- Credentials for a configured AI provider

Create the development environment:

```bash
./setup-dev.sh
```

Configure one provider in `.env`, for example OpenRouter:

```dotenv
AI_PROVIDER=openrouter
OPENROUTER_API_KEY=your-openrouter-api-key
TTS_PROVIDER=openrouter
```

Direct OpenAI configuration supports both generation and speech:

```dotenv
AI_PROVIDER=openai
OPENAI_API_KEY=your-openai-api-key
TTS_PROVIDER=openai
```

Anthropic supports language and vision generation only; configure a separate speech provider:

```dotenv
AI_PROVIDER=anthropic
ANTHROPIC_API_KEY=your-anthropic-api-key
TTS_PROVIDER=openai
OPENAI_API_KEY=your-openai-api-key
```

Run the included real WEF 2027 sample:

```bash
./create-video.sh \
  --source-metadata sample/input/source-metadata.json
```

The sample images and metadata are in `sample/input/`. Its `source-metadata.json` contains the
WEF 2027–2032 topic, verified source notes, closing card, and output settings.

The CLI, Python API, and JSON metadata route submit the same `VideoJobRequest`.

```python
from leo_video_creator import VideoJobRequest, open_creator

request = VideoJobRequest.from_directory(
    "sample/input",
    topic="Top 10 skills on the rise between 2027 and 2032",
    content_type="business_report",
    distribution_type="short_form",
    language="en",
)

with open_creator() as creator:
    result = creator.run(request)
    print(result.model_dump())
```

<center>
<img src="cdp-demo-screenshot.png" alt="Generated LEO video preview" height="450" />
</center>

## Documentation

- [Architecture](docs/architecture.md): workflow stages, application boundaries, media flow,
  persistence, recovery, and delivery.
- [Developer notes](docs/developer-notes.md): setup, CLI and Python usage, provider configuration,
  storage, tests, packaging, and troubleshooting.
- [Content types](docs/content-types.md): editorial strategies, distribution formats, and prompt
  behavior.

## Funding

LEO Video Creator is independently developed and maintained. Community support helps fund
development, infrastructure, AI research, maintenance, and open-source documentation.

See [funding details](funding/FUNDING.md), or scan the TPBank QR code:

[![TPBank QR Code](funding/tpbank.JPG)](funding/FUNDING.md)

## Community

Use GitHub issues for bugs and feature proposals. Keep credentials in `.env`; never commit API keys,
database passwords, or other secrets.
