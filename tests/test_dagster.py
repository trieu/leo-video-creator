from contextlib import contextmanager

import dagster as dg
import pytest

from orchestration.dagster.jobs import JOB_TAG, generate_video_job, requeue_failed_job
from orchestration.dagster.resources import VideoServiceResource
from orchestration.dagster.sensors import (
    RUN_KEY_TAG,
    inbox_sensor,
    orphaned_jobs_sensor,
    queued_jobs_sensor,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def videos(env):
    class FakeResource(VideoServiceResource):
        @contextmanager
        def open(self):
            yield env.service()

    env.jobs.by_status = _only_this_run(env)  # the test database is shared
    return FakeResource()


def _only_this_run(env):
    original, mine = env.jobs.by_status, set()
    create = env.jobs.create

    def tracking_create(job_id, spec):
        mine.add(job_id)
        return create(job_id, spec)

    env.jobs.create = tracking_create
    return lambda status, limit=10_000: [r for r in original(status, limit) if r.job_id in mine]


def run_config(job_id):
    return {"ops": {"generate_video": {"config": {"job_id": job_id}}}}


def test_queue_sensor_then_job(env, videos):
    record, _ = env.submit()
    (request,) = queued_jobs_sensor(dg.build_sensor_context(), videos=videos)
    assert request.run_key == f"{record.job_id}:0" and request.tags[JOB_TAG] == record.job_id
    result = generate_video_job.execute_in_process(run_config=request.run_config, resources={"videos": videos})
    assert result.success and env.jobs.get(record.job_id).status == "succeeded"


def test_orphaned_running_job_is_requeued(env, videos):
    record, _ = env.submit()
    env.jobs.update(record.job_id, status="running", attempts=1)
    with env.jobs.lock(record.job_id):                      # a live worker holds the lock
        orphaned_jobs_sensor(dg.build_sensor_context(instance=dg.DagsterInstance.ephemeral()), videos=videos)
        assert env.jobs.get(record.job_id).status == "running"
    orphaned_jobs_sensor(dg.build_sensor_context(instance=dg.DagsterInstance.ephemeral()), videos=videos)
    assert (env.jobs.get(record.job_id).status, env.jobs.get(record.job_id).enqueue_count) == ("queued", 1)


def test_failed_job_is_requeued_with_a_new_run_key(env, videos):
    record, _ = env.submit()
    env.jobs.update(record.job_id, status="failed", attempts=4)
    assert requeue_failed_job.execute_in_process(resources={"videos": videos}).success
    (request,) = queued_jobs_sensor(dg.build_sensor_context(), videos=videos)
    assert request.run_key == f"{record.job_id}:1"


def test_inbox_submits_once_and_rejects_bad_manifests(env, videos):
    env.store.put_bytes("inbox/demo/1.png", b"png")
    env.store.put_json("inbox/demo.json", {"topic": f"inbox {env.tag}", "images": ["inbox/demo/1.png"]})
    env.store.put_json("inbox/bad.json", {"topic": "", "images": []})
    for _ in range(2):
        inbox_sensor(dg.build_sensor_context(), videos=videos)
    assert len(env.jobs.by_status("queued")) == 1
    assert len(env.store.list("inbox_done/")) == 2


def test_dead_and_failed_dagster_runs_are_cleaned_up(env, videos):
    instance = dg.DagsterInstance.ephemeral()
    running, _ = env.submit(revision="running")
    env.jobs.update(running.job_id, status="running", attempts=1)
    dead = instance.create_run_for_job(generate_video_job, tags={JOB_TAG: running.job_id},
                                       run_config=run_config(running.job_id), status=dg.DagsterRunStatus.STARTED)
    queued, _ = env.submit(revision="queued")               # its run failed before claiming the job
    instance.create_run_for_job(generate_video_job, tags={RUN_KEY_TAG: f"{queued.job_id}:0"},
                                run_config=run_config(queued.job_id), status=dg.DagsterRunStatus.FAILURE)
    orphaned_jobs_sensor(dg.build_sensor_context(instance=instance), videos=videos)
    assert instance.get_run_by_id(dead.run_id).status == dg.DagsterRunStatus.FAILURE
    for record in (running, queued):
        assert env.jobs.get(record.job_id).enqueue_count == 1
