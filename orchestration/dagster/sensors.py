"""Queue -> Dagster run, orphan recovery, and an S3 inbox."""
import hashlib
from pathlib import PurePosixPath

import dagster as dg

from .jobs import JOB_TAG, MAX_ATTEMPTS, generate_video_job
from .resources import VideoServiceResource

RUNNING = dg.DefaultSensorStatus.RUNNING
INBOX_FIELDS = ("topic", "keywords", "video_type", "language", "voice", "source_notes", "revision")
RUN_KEY_TAG = "video/run_key"


def run_key(record) -> str:
    return f"{record.job_id}:{record.enqueue_count}"  # Dagster launches each key once


@dg.sensor(job=generate_video_job, minimum_interval_seconds=10, default_status=RUNNING)
def queued_jobs_sensor(videos: VideoServiceResource):
    with videos.open() as service:
        queued = service.jobs.by_status("queued")
    if not queued:
        return dg.SkipReason("No queued jobs")
    return [dg.RunRequest(
        run_key=run_key(r),
        run_config={"ops": {"generate_video": {"config": {"job_id": r.job_id}}}},
        tags={JOB_TAG: r.job_id, RUN_KEY_TAG: run_key(r)}) for r in queued]


def close_dead_runs(instance: dg.DagsterInstance, job_id: str) -> None:
    """A killed run worker leaves its run STARTED forever, holding a concurrency slot."""
    active = [dg.DagsterRunStatus.STARTED, dg.DagsterRunStatus.CANCELING]
    for run in instance.get_runs(dg.RunsFilter(tags={JOB_TAG: job_id}, statuses=active)):
        instance.report_run_failed(run, "Worker lost; the job was recovered by orphaned_jobs_sensor")


def launch_failed(instance: dg.DagsterInstance, record) -> bool:
    """The run for this queue entry ended without ever claiming the job."""
    runs = instance.get_runs(dg.RunsFilter(tags={RUN_KEY_TAG: run_key(record)}), limit=1)
    return bool(runs) and runs[0].status in (dg.DagsterRunStatus.FAILURE, dg.DagsterRunStatus.CANCELED)


@dg.sensor(job=generate_video_job, minimum_interval_seconds=60, default_status=RUNNING)
def orphaned_jobs_sensor(context: dg.SensorEvaluationContext, videos: VideoServiceResource):
    """'running' with a free lock means the worker died: queue it again."""
    recovered = []
    with videos.open() as service:
        stuck = [r for r in service.jobs.by_status("queued") if launch_failed(context.instance, r)]
        for record in [*service.jobs.by_status("running"), *stuck]:
            with service.jobs.lock(record.job_id) as free:
                if not free or service.jobs.get(record.job_id).status != record.status:
                    continue
                close_dead_runs(context.instance, record.job_id)
                if max(record.attempts, record.enqueue_count) >= MAX_ATTEMPTS:
                    service.jobs.update(record.job_id, status="failed", error="Worker lost; attempts exhausted")
                else:
                    service.jobs.requeue(record.job_id)
                    recovered.append(record.job_id)
    return dg.SkipReason(f"Recovered: {recovered}" if recovered else "No orphaned jobs")


@dg.sensor(job=generate_video_job, minimum_interval_seconds=30, default_status=RUNNING)
def inbox_sensor(context: dg.SensorEvaluationContext, videos: VideoServiceResource):
    """Upload images, then `inbox/<name>.json`, to request a video. queued_jobs_sensor runs it."""
    submitted = []
    with videos.open() as service:
        store = service.store
        for key in store.list("inbox/"):
            if not key.endswith(".json"):
                continue
            raw = store.get_bytes(key)
            marker = f"inbox_done/{hashlib.sha256(raw).hexdigest()}"
            if store.exists(marker):
                continue
            try:
                request = store.get_json(key)
                record, _ = service.submit(
                    images=[(PurePosixPath(k).name, store.get_bytes(k)) for k in request.get("images", [])],
                    music=((PurePosixPath(m).name, store.get_bytes(m)) if (m := request.get("music")) else None),
                    **{f: request[f] for f in INBOX_FIELDS if f in request})
            except (ValueError, TypeError, KeyError) as error:  # bad request: record it, do not loop
                context.log.error(f"Rejected {key}: {error}")
                store.put_json(marker, {"manifest": key, "error": str(error)})
                continue
            except Exception:  # missing image or outage: try again next tick
                context.log.exception(f"Could not submit {key}")
                continue
            store.put_json(marker, {"manifest": key, "job_id": record.job_id})
            submitted.append(record.job_id)
    return dg.SkipReason(f"Submitted: {submitted}" if submitted else "Inbox is empty")
