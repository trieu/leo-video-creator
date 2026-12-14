import dagster as dg
from dotenv import load_dotenv

load_dotenv()

from .jobs import generate_video_job, requeue_failed_job  # noqa: E402  (jobs read env at import)
from .resources import VideoServiceResource  # noqa: E402
from .schedules import requeue_failed_schedule  # noqa: E402
from .sensors import inbox_sensor, orphaned_jobs_sensor, queued_jobs_sensor  # noqa: E402

defs = dg.Definitions(
    jobs=[generate_video_job, requeue_failed_job],
    schedules=[requeue_failed_schedule],
    sensors=[queued_jobs_sensor, orphaned_jobs_sensor, inbox_sensor],
    resources={"videos": VideoServiceResource()},
)
