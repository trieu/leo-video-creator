import json
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from leo_video_pipeline.publishing import (
    ApprovalRequiredError,
    PlatformPublishResult,
    PublishError,
    PublishingConfig,
    PublishingPlan,
    PublishingResult,
    VideoToSocialInput,
    YouTubePublishConfig,
)


def youtube_config(**updates):
    values = {
        "platform": "youtube",
        "mode": "upload",
        "credentials_ref": "YOUTUBE_PRIMARY",
        "title": "A valid title",
        "description": "A valid description.",
        "tags": ("research", "video"),
        "category_id": "27",
        "privacy": "private",
        "self_declared_made_for_kids": False,
        "contains_synthetic_media": True,
        "paid_product_placement": False,
        "notify_subscribers": False,
    }
    values.update(updates)
    return YouTubePublishConfig.model_validate(values)


def publishing_config(**updates):
    values = {
        "schema_version": "1.0",
        "job_id": "vid-" + "a" * 24,
        "publishing_revision": 1,
        "require_approval": True,
        "platforms": [youtube_config()],
    }
    values.update(updates)
    return PublishingConfig.model_validate(values)


def video_input(**updates):
    values = {
        "generation_job_id": "vid-" + "a" * 24,
        "artifact_key": "jobs/video.mp4",
        "delivered_path": "/tmp/video.mp4",
        "sha256": "a" * 64,
        "size_bytes": 123456,
        "duration_seconds": 62.5,
        "mime_type": "video/mp4",
        "width": 1080,
        "height": 1920,
        "fps": 30.0,
        "video_codec": "h264",
        "audio_codec": "aac",
    }
    values.update(updates)
    return VideoToSocialInput.model_validate(values)


def publishing_schema():
    schema_path = Path(resources.files("leo_video_pipeline.schema").joinpath("publishing.schema.json"))
    return json.loads(schema_path.read_text(encoding="utf-8"))


def test_publishing_schema_is_draft_2020_12_and_accepts_model_payload():
    schema = publishing_schema()
    Draft202012Validator.check_schema(schema)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    Draft202012Validator(schema).validate(
        publishing_config().model_dump(mode="json", exclude_none=True)
    )


def test_youtube_contract_rejects_non_youtube_and_non_upload_values():
    with pytest.raises(ValidationError):
        youtube_config(platform="tiktok")
    with pytest.raises(ValidationError):
        youtube_config(mode="direct")


def test_publishing_contract_is_strict_and_rejects_tokens_and_unknown_properties():
    with pytest.raises(ValidationError):
        youtube_config(access_token="secret")
    with pytest.raises(ValidationError):
        youtube_config(refresh_token="secret")
    with pytest.raises(ValidationError):
        youtube_config(unknown_property=True)
    with pytest.raises(ValidationError):
        publishing_config(platforms=(youtube_config(), youtube_config()))


def test_youtube_schedule_requires_private_privacy_and_timezone():
    scheduled = youtube_config(
        privacy="private",
        scheduled_at=datetime(2030, 1, 1, tzinfo=UTC),
    )
    assert scheduled.scheduled_at is not None

    with pytest.raises(ValidationError):
        youtube_config(
            privacy="public",
            scheduled_at=datetime(2030, 1, 1, tzinfo=UTC),
        )
    with pytest.raises(ValidationError):
        youtube_config(scheduled_at=datetime(2030, 1, 1))


def test_youtube_metadata_limits_and_tag_total_are_validated():
    with pytest.raises(ValidationError):
        youtube_config(title="x" * 101)
    with pytest.raises(ValidationError):
        youtube_config(description="x" * 5001)
    with pytest.raises(ValidationError):
        youtube_config(tags=("duplicate", "duplicate"))
    with pytest.raises(ValidationError):
        youtube_config(tags=("x" * 100, "y" * 100, "z" * 100, "q" * 100, "r" * 100, "s"))


def test_video_handoff_is_immutable_and_carries_inspected_media_properties():
    video = video_input()
    assert video.artifact_key == "jobs/video.mp4"
    assert video.width == 1080
    assert video.height == 1920
    with pytest.raises(Exception, match="frozen"):
        video.size_bytes = 1
    with pytest.raises(ValidationError):
        video_input(artifact_key=None, delivered_path=None)
    with pytest.raises(ValidationError):
        video_input(sha256="not-a-digest")


def test_plan_and_result_contracts_capture_lifecycle_and_sanitized_errors():
    config = youtube_config()
    video = video_input()
    plan = PublishingPlan(
        publishing_record_id="publish-record-1",
        job_id=video.generation_job_id,
        publishing_revision=1,
        config=config,
        video=video,
        config_fingerprint="b" * 64,
        artifact_sha256=video.sha256,
        artifact_size=video.size_bytes,
        operation_status="awaiting_approval",
    )
    assert plan.approval_status == "pending"

    error = PublishError(
        category="quota",
        code="quotaExceeded",
        message="Upload quota exceeded.",
        retryable=True,
    )
    outcome = PlatformPublishResult(
        operation_status="waiting_retry",
        error=error,
        attempts=1,
    )
    result = PublishingResult(
        job_id=video.generation_job_id,
        publishing_revision=1,
        operation_status="waiting_retry",
        results=(outcome,),
    )
    assert result.results[0].error == error

    with pytest.raises(ValidationError):
        PlatformPublishResult(operation_status="failed_permanent")
    with pytest.raises(ValidationError):
        PublishingPlan(
            **{
                **plan.model_dump(),
                "approval_status": "pending",
                "operation_status": "processing",
            }
        )
    with pytest.raises(ValidationError):
        PublishingResult(
            job_id=video.generation_job_id,
            publishing_revision=1,
            operation_status="completed",
            results=(outcome,),
        )
    with pytest.raises(ValidationError):
        PlatformPublishResult(
            operation_status="awaiting_manual_reconciliation",
            error=PublishError(
                category="unknown_outcome",
                code="response_lost",
                message="The initialization response was lost.",
                retryable=True,
            ),
        )


def test_public_publishing_exports_and_exception_type_are_available():
    assert issubclass(ApprovalRequiredError, RuntimeError)
    assert PublishingConfig is not None
