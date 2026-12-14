import os

import dagster as dg

from video_pipeline.service import JobBusy

from .resources import VideoServiceResource

MAX_ATTEMPTS = int(os.getenv("VIDEO_MAX_ATTEMPTS", "8"))
JOB_TAG = "video/job_id"


class VideoConfig(dg.Config):
    job_id: str


@dg.op(retry_policy=dg.RetryPolicy(
    max_retries=3, delay=float(os.getenv("VIDEO_RETRY_DELAY", "30")), backoff=dg.Backoff.EXPONENTIAL))
def generate_video(context: dg.OpExecutionContext, config: VideoConfig, videos: VideoServiceResource):
    """A retry resumes from the LangGraph checkpoint; finished artifacts are never regenerated."""
    with videos.open() as service:
        try:
            result = service.execute(config.job_id)
        except JobBusy as busy:
            context.log.warning(str(busy))
            return
    context.add_output_metadata({"job_id": config.job_id, **result})


@dg.op
def requeue_failed(context: dg.OpExecutionContext, videos: VideoServiceResource):
    with videos.open() as service:
        for record in service.jobs.by_status("failed"):
            if record.attempts < MAX_ATTEMPTS:
                service.jobs.requeue(record.job_id)
                context.log.info(f"Requeued {record.job_id} after {record.attempts} attempts")


@dg.job
def generate_video_job():
    generate_video()


@dg.job
def requeue_failed_job():
    requeue_failed()
