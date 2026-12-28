# Publish a Generated Video to YouTube Shorts

LEO uses two independent pipelines:

1. `text-to-video` generates and persists the final MP4.
2. `video-to-social` validates a succeeded generation job and publishes that unchanged MP4 to
   YouTube.

Publishing is a separate operation. It never rerenders, crops, transcodes, or modifies the
generation job. The CLI examples below require the completed generation job to be stored in SQLite
or PostgreSQL.

## Before you start

You need:

- A completed generation job and its `job_id`.
- A Google account with access to the destination YouTube channel.
- The YouTube Data API v3 enabled in Google Cloud.
- A Google OAuth **Desktop app** client.
- `http://localhost:9191/` registered as the OAuth redirect URI.
- The project virtual environment at `.venv`.

Run the commands below from the repository root.

## Fast path: `./shell/publish.sh --job-id`

From the repository root, publish one completed generation job with:

```bash
./shell/publish.sh --job-id <VIDEO_JOB_ID>
```

Example:

```bash
./shell/publish.sh --job-id vid-528d0d8550316aa6d0ea7371
```

Before running it:

1. Complete the Google OAuth client setup in section 1.
2. Save the client JSON as `_secret/client_secret.json`, or configure
   `YOUTUBE_OAUTH_CLIENT_SECRET_FILE`.
3. Create `sample/publish-youtube/publishing.json` as described in section 2.
4. Confirm the generation job succeeded and is available under `<VIDEO_JOB_ID>` in
   `.video_store/state.sqlite3`.

The script uses `sample/publish-youtube/publishing.json` as the upload metadata, replaces its
`job_id` with the supplied value, loads that exact persisted generation result, validates the actual
MP4 against the YouTube Shorts rules, resolves the authorized channel from `.env`, and uploads the
video. Create that file as described in section 2 before running the script. If the required local
YouTube credentials are missing or invalid, the script opens the Google OAuth flow, writes the
credentials to `.env`, and resumes after you sign in and grant permission. The publishing record ID
is printed when the script finishes.

The remaining sections show the underlying steps for developers who need to inspect or customize
the flow.

## 1. Configure Google OAuth

### 1.1 Prepare the Google OAuth client

In Google Cloud:

1. Enable **YouTube Data API v3**.
2. Configure the OAuth consent screen and add the channel owner as a test user if the application
   is still in testing mode.
3. Create or open an OAuth client of type **Desktop app**.
4. Use the loopback redirect configured by the desktop OAuth client:

   ```text
   http://localhost:9191/
   ```

5. Download the client JSON and save it as `_secret/client_secret.json`, the helper's default
   location.

The `_secret` directory is ignored by Git. Do not commit the client JSON or any OAuth token.

### 1.2 Authorize the channel and write `.env`

Run:

```bash
.venv/bin/python -m leo_auth.youtube --env-file .env
```

The helper uses port `9191`, opens the Google consent page, and requests offline access. It writes
the publishing credentials to `.env` and does not print the token values.

The fast-path publish script runs this helper automatically when the referenced local credential
configuration cannot be resolved. It uses `_secret/client_secret.json` and opens a browser by
default. These optional `.env` settings override that behavior:

```dotenv
YOUTUBE_OAUTH_CLIENT_SECRET_FILE=/path/to/client_secret.json
YOUTUBE_OAUTH_NO_OPEN_BROWSER=true
```

`YOUTUBE_OAUTH_NO_OPEN_BROWSER` only changes how the authorization URL is presented. The Google
account owner must still complete the consent flow.

For a headless machine, add `--no-open-browser`. The helper prints the authorization URL to the
terminal:

```bash
.venv/bin/python -m leo_auth.youtube \
  --env-file .env \
  --no-open-browser
```

The helper can use a different client file or port:

```bash
.venv/bin/python -m leo_auth.youtube \
  --client-secret /path/to/client_secret.json \
  --env-file .env \
  --port 9191
```

If you change the port, the redirect URI in Google Cloud must match exactly. For example, port
`8080` requires `http://localhost:8080/`.

Omit `--env-file` if you want to print dotenv assignments for a deployment secret manager:

```bash
.venv/bin/python -m leo_auth.youtube
```

### 1.3 Verify the environment contract

The generated values have this shape:

```dotenv
PUBLISHING_CREDENTIAL_PREFIX=PUBLISHING_
PUBLISHING_YOUTUBE_PRIMARY_ACCESS_TOKEN=ya29.your-access-token
PUBLISHING_YOUTUBE_PRIMARY_REFRESH_TOKEN=your-refresh-token
PUBLISHING_YOUTUBE_PRIMARY_CLIENT_ID=your-client-id.apps.googleusercontent.com
PUBLISHING_YOUTUBE_PRIMARY_CLIENT_SECRET=your-client-secret
PUBLISHING_YOUTUBE_PRIMARY_TOKEN_URI=https://oauth2.googleapis.com/token
PUBLISHING_YOUTUBE_PRIMARY_EXPIRES_AT=2026-12-31T23:59:59+00:00
```

The helper writes the six `PUBLISHING_YOUTUBE_PRIMARY_*` values. The credential prefix defaults to
`PUBLISHING_`, so setting `PUBLISHING_CREDENTIAL_PREFIX` is optional unless you use a different
prefix.

The publishing configuration in the next step uses:

```json
"credentials_ref": "YOUTUBE_PRIMARY"
```

That reference is why LEO looks for variables beginning with `PUBLISHING_YOUTUBE_PRIMARY_`.
Keep credentials in `.env` or a secret manager. Never put OAuth tokens in `publishing.json`.

Re-run the helper if Google revokes the application or the refresh authorization expires.

If a command reports `quotaExceeded`, publishing is blocked by the Google Cloud project's YouTube
Data API quota. Wait for quota to reset or request an increase in Google Cloud Console; changing
the LEO command will not create additional quota.

## 2. Create the publishing configuration

For the fast-path script, create `sample/publish-youtube/publishing.json`. For manual commands, you
may keep the file at that path or choose another path and pass it with `--config`.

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

Replace `vid-your-generation-job-id` with the actual succeeded generation job ID. The JSON
`job_id` must exactly match the `--job-id` value passed to `publish plan`.

Important fields:

- `privacy`: `public`, `unlisted`, or `private`.
- `contains_synthetic_media`: set from the actual video and the YouTube altered or synthetic
  content policy. Do not assume every AI-assisted video uses the same disclosure.
- `publishing_revision`: increase this when creating a new publishing intent for the same
  generation job.
- `require_approval`: `true` binds the destination channel and operator consent before upload.

To schedule a video, set its privacy to `private` and provide a future ISO-8601 timestamp:

```json
{
  "privacy": "private",
  "scheduled_at": "2027-01-15T09:00:00+00:00"
}
```

## 3. Create the publishing plan

Plan the upload from a succeeded generation job:

```bash
.venv/bin/leo-video-creator publish plan \
  --config sample/publish-youtube/publishing.json \
  --job-id vid-your-generation-job-id
```

The command prints JSON containing a `publishing_record_id`. Copy that value and reuse it for every
remaining command:

```bash
export RECORD_ID=publish-your-record-id
```

The plan is immutable. If its title, privacy, channel intent, or other publishing settings change,
create a new publishing revision instead of modifying the existing plan.

### Separate storage locations

The default local setup uses SQLite under `.video_store`, so no storage arguments are required. If
generation and publishing use different locations, identify them explicitly:

```bash
.venv/bin/leo-video-creator publish plan \
  --config sample/publish-youtube/publishing.json \
  --job-id vid-your-generation-job-id \
  --generation-storage-backend sqlite \
  --generation-sqlite-path .video_store/state.sqlite3 \
  --generation-artifact-dir .video_store \
  --storage-backend sqlite \
  --sqlite-path .video_store/publishing.sqlite3 \
  --artifact-dir .video_store
```

The `--generation-*` options identify where to load the completed generation job. The publishing
options identify where to store the publishing record and checkpoints.

## 4. Approve the destination channel

Approve the intended channel and record operator consent:

```bash
.venv/bin/leo-video-creator publish approve "$RECORD_ID" \
  --channel-id UC_your_channel_id \
  --channel-title "Your Channel" \
  --actor-ref "operator:your-name" \
  --consent-version "youtube-v1"
```

Use the channel ID and title belonging to the account authorized during OAuth. Approval validates
the bound destination before upload.

## 5. Execute and verify the upload

Start or resume the publishing pipeline:

```bash
.venv/bin/leo-video-creator publish execute "$RECORD_ID"
```

LEO then:

1. Resolves and validates the committed media.
2. Checks its bytes, digest, duration, dimensions, frame rate, codecs, and container with FFprobe.
3. Starts a resumable YouTube upload.
4. Polls YouTube for processing completion.
5. Applies the configured thumbnail after processing succeeds, if one was configured.
6. Stores the normalized result.

Inspect the durable publishing record:

```bash
.venv/bin/leo-video-creator publish status "$RECORD_ID"
```

Retrieve the normalized publishing result:

```bash
.venv/bin/leo-video-creator publish result "$RECORD_ID"
```

## 6. Retry and recovery

For a failure classified as retryable, retry with:

```bash
.venv/bin/leo-video-creator publish retry "$RECORD_ID"
```

Known YouTube operation IDs are reused, so a normal retry does not create another video.

If YouTube may have accepted an upload but the response was lost, LEO moves the record to
`awaiting_manual_reconciliation`. Do **not** blindly retry this state. First check the destination
YouTube channel and confirm whether the video exists.

If it exists, reconcile using its video ID:

```bash
.venv/bin/leo-video-creator publish reconcile "$RECORD_ID" \
  --platform-post-id youtube-video-id \
  --actor-ref "operator:your-name"
```

If it does not exist, reconcile the absent remote operation:

```bash
.venv/bin/leo-video-creator publish reconcile "$RECORD_ID" \
  --remote-operation-absent \
  --actor-ref "operator:your-name"
```

## How YouTube Shorts classification works

YouTube does not provide a separate Shorts upload endpoint. LEO uploads the MP4 with
`videos.insert`. YouTube classifies an eligible vertical or square video as a Short. Adding
`#Shorts` is optional metadata; it is not the classification mechanism.

Publishing only validates the existing generation artifact. If the video does not satisfy the
current YouTube requirements, fix or regenerate it through `text-to-video` and create a new
publishing plan. The publishing pipeline never modifies the video to make it conform.

## Python API

The generation and publishing APIs remain separate. After generation, adapt the succeeded result
and create a publishing plan:

```python
from pathlib import Path

from leo_video_creator import (
    PublishingConfig,
    VideoCreator,
    VideoToSocialInputAdapter,
    open_publisher,
)

config = PublishingConfig.model_validate_json(
    Path("sample/publish-youtube/publishing.json").read_text(encoding="utf-8")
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

For an approval workflow, call `publisher.approve(...)` and then `publisher.execute(...)`.
Applications can inject a credential store, media probe, artifact store, or YouTube adapter factory.

See [video-publishing.md](./video-publishing.md) for the technical architecture, schemas, release
contracts, and platform details.
