# Publish a Video to YouTube Shorts

LEO uses two independent agentic pipelines:

1. `text-to-video` creates and persists the final MP4.
2. `video-to-social` validates a succeeded generation result and publishes that unchanged MP4 to
   YouTube.

The publishing flow never changes the generation job and never re-renders, crops, or transcodes the
video. To use the CLI workflow below, the generation job must use durable SQLite or PostgreSQL
storage so that its completed artifact can be loaded later.

## 1. Configure Google OAuth

Enable the YouTube Data API v3 in Google Cloud and authorize an OAuth user for the YouTube channel
that should receive the upload. The publishing pipeline needs permission to upload the video and
read its processing status.

LEO does not run an OAuth browser flow. Supply OAuth values from your existing authorized-user
integration through named environment variables:

```dotenv
PUBLISHING_CREDENTIAL_PREFIX=PUBLISHING_
PUBLISHING_YOUTUBE_PRIMARY_ACCESS_TOKEN=ya29.your-access-token
PUBLISHING_YOUTUBE_PRIMARY_REFRESH_TOKEN=your-refresh-token
PUBLISHING_YOUTUBE_PRIMARY_CLIENT_ID=your-client-id.apps.googleusercontent.com
PUBLISHING_YOUTUBE_PRIMARY_CLIENT_SECRET=your-client-secret
PUBLISHING_YOUTUBE_PRIMARY_TOKEN_URI=https://oauth2.googleapis.com/token
PUBLISHING_YOUTUBE_PRIMARY_EXPIRES_AT=2026-12-31T23:59:59+00:00
```

The example below uses `credentials_ref: YOUTUBE_PRIMARY`, so LEO resolves variables beginning
with `PUBLISHING_YOUTUBE_PRIMARY_`. Keep these values in `.env` or a deployment secret manager.
Never put tokens in the publishing JSON.

## 2. Create a publishing configuration

Save this as `publishing.json`:

```json
{
  "schema_version": "1.0",
  "job_id": "vid-your-generation-job-id",
  "publishing_revision": 1,
  "require_approval": true,
  "platforms": [
    {
      "platform": "youtube",
      "mode": "upload",
      "credentials_ref": "YOUTUBE_PRIMARY",
      "title": "Top skills for the future of work",
      "description": "A concise evidence-grounded explainer.\n\n#Shorts #FutureOfWork",
      "tags": [
        "Future of Work",
        "Skills",
        "AI"
      ],
      "category_id": "27",
      "privacy": "unlisted",
      "self_declared_made_for_kids": false,
      "contains_synthetic_media": false,
      "paid_product_placement": false,
      "notify_subscribers": false
    }
  ]
}
```

Supported privacy values are `public`, `unlisted`, and `private`.

To schedule publication, use `"privacy": "private"` and add a future ISO-8601
`scheduled_at` value:

```json
{
  "privacy": "private",
  "scheduled_at": "2027-01-15T09:00:00+00:00"
}
```

Set `contains_synthetic_media` according to the actual video and YouTube's altered or synthetic
content policy. Do not assume that every AI-assisted production requires the same disclosure.

## 3. Plan the publishing operation

Create an immutable publishing plan from a succeeded generation job:

```bash
leo-video-creator publish plan \
  --config publishing.json \
  --job-id vid-your-generation-job-id
```

The command prints a JSON publishing record. Keep its `publishing_record_id` for the remaining
commands.

With the default generation and publishing SQLite setup, no extra storage options are required.
If the two flows use different storage locations, provide them explicitly:

```bash
leo-video-creator publish plan \
  --config publishing.json \
  --job-id vid-your-generation-job-id \
  --generation-storage-backend sqlite \
  --generation-sqlite-path .video_store/state.sqlite3 \
  --generation-artifact-dir .video_store \
  --sqlite-path .video_store/publishing.sqlite3 \
  --artifact-dir .video_store
```

The `--generation-*` options identify where to read the completed generation job. The publishing
options identify where to store the independent publishing record and checkpoints.

## 4. Approve the destination channel

Approval binds the intended YouTube channel and operator consent to the immutable publishing
record:

```bash
leo-video-creator publish approve publish-your-record-id \
  --channel-id UC_your_channel_id \
  --channel-title "Your Channel" \
  --actor-ref "operator:your-name" \
  --consent-version "youtube-v1"
```

## 5. Execute the upload

Start or resume the independent publishing graph:

```bash
leo-video-creator publish execute publish-your-record-id
```

The publisher validates the committed media, uploads it through YouTube's resumable upload flow,
polls processing status, and applies a configured thumbnail after processing succeeds.

Inspect the durable record:

```bash
leo-video-creator publish status publish-your-record-id
```

Retrieve the normalized publishing result:

```bash
leo-video-creator publish result publish-your-record-id
```

## 6. Retry or reconcile safely

Retry a classified retryable failure:

```bash
leo-video-creator publish retry publish-your-record-id
```

Known operation IDs are reused, so a normal retry does not create another YouTube video. If
initialization may have succeeded but the response was lost, the record moves to
`awaiting_manual_reconciliation` instead of automatically retrying the mutation.

If an operator confirms the remote video ID:

```bash
leo-video-creator publish reconcile publish-your-record-id \
  --platform-post-id youtube-video-id
```

If an operator confirms that no remote video exists:

```bash
leo-video-creator publish reconcile publish-your-record-id \
  --remote-operation-absent
```

## YouTube Shorts behavior

YouTube does not expose a separate Shorts upload endpoint. LEO uploads the committed MP4 through
`videos.insert`; YouTube classifies an eligible square or vertical video, currently up to three
minutes, as a Short. Adding `#Shorts` is optional metadata, not the classification mechanism.

Before upload, the publishing pipeline checks the actual video bytes, digest, duration, dimensions,
frame rate, codecs, and container with FFprobe. Publishing never changes the generation artifact to
make it conform.

## Python API

The `text-to-video` and `video-to-social` APIs remain separate. After generation, validate the
completed result and create a publishing plan:

```python
from leo_video_creator import (
    PublishingConfig,
    VideoCreator,
    VideoToSocialInputAdapter,
    open_publisher,
)

config = PublishingConfig.model_validate_json(
    open("publishing.json", encoding="utf-8").read()
)

with VideoCreator.open(storage_backend="sqlite") as creator:
    result = creator.execute(config.job_id)
    job_record = creator.service.jobs.get(config.job_id)
    video = VideoToSocialInputAdapter(creator.service.store).from_video_result(
        result,
        job_record=job_record,
    )

    with open_publisher(
        storage_backend="sqlite",
        artifact_store=creator.service.store,
    ) as publisher:
        record = publisher.plan(config, video)
        print(record.model_dump(mode="json"))
```

For an approval workflow, call `publisher.approve(...)`, then `publisher.execute(...)`. A custom
application can inject a credential store, media probe, artifact store, or YouTube adapter factory.

See [video-publishing.md](./video-publishing.md) for the technical architecture, schema, release
contracts, and platform details.