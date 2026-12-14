import dagster as dg

from .jobs import requeue_failed_job

requeue_failed_schedule = dg.ScheduleDefinition(
    job=requeue_failed_job, cron_schedule="*/30 * * * *", default_status=dg.DefaultScheduleStatus.RUNNING)
