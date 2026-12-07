from app.job_queue import STATUS_DONE, STATUS_FAILED, STATUS_RUNNING, STATUS_QUEUED, JobQueue


def test_enqueue_and_claim_job(database_url) -> None:
    queue = JobQueue(database_url)

    queued = queue.enqueue_source(
        source_url="https://www.youtube.com/watch?v=abc123xyz",
        requested_by="youtube-channel-scheduler",
        source="youtube_channel_scheduler",
    )
    claimed = queue.claim_next_job()

    assert queued.status == STATUS_QUEUED
    assert claimed is not None
    assert claimed.id == queued.id
    assert claimed.status == STATUS_RUNNING
    assert claimed.attempts == 1
    assert claimed.source_url == "https://www.youtube.com/watch?v=abc123xyz"


def test_mark_done_and_failed(database_url) -> None:
    queue = JobQueue(database_url)

    first = queue.enqueue_source(
        source_url="https://www.youtube.com/watch?v=abc123xyz",
        requested_by="youtube-channel-scheduler",
        source="youtube_channel_scheduler",
    )
    second = queue.enqueue_source(
        source_url="https://www.youtube.com/watch?v=def456uvw",
        requested_by="youtube-channel-scheduler",
        source="youtube_channel_scheduler",
    )

    queue.claim_next_job()
    done = queue.mark_done(first.id, learning_record_id=12, result_filename="result.md")
    queue.claim_next_job()
    failed = queue.mark_failed(second.id, error="boom")

    assert done.status == STATUS_DONE
    assert done.learning_record_id == 12
    assert done.result_filename == "result.md"
    assert failed.status == STATUS_FAILED
    assert failed.error == "boom"


def test_pending_job_for_source_matches_queued_and_running(database_url) -> None:
    queue = JobQueue(database_url)
    job = queue.enqueue_source(
        source_url="https://www.youtube.com/watch?v=abc123xyz89",
        source_key="abc123xyz89",
        requested_by="user-1",
        source="ui_learn",
    )

    queued = queue.pending_job_for_source(source_key="abc123xyz89")
    assert queued is not None
    assert queued.id == job.id

    claimed = queue.claim_next_job()
    assert claimed is not None
    assert queue.pending_job_for_source(source_key="abc123xyz89").id == job.id

    queue.mark_done(job.id, learning_record_id=None, result_filename="x.md")
    assert queue.pending_job_for_source(source_key="abc123xyz89") is None


def test_pending_job_for_source_matches_legacy_url_only_rows(database_url) -> None:
    queue = JobQueue(database_url)
    job = queue.enqueue_source(
        source_url="https://www.youtube.com/watch?v=legacy12345",
        requested_by="user-1",
        source="ui_learn",
    )

    # legacy rows carry only video_url in input_json; the scheduler always
    # passes both key and url, so the url match is what finds them.
    pending = queue.pending_job_for_source(
        source_key="legacy12345",
        source_url="https://www.youtube.com/watch?v=legacy12345",
    )

    assert pending is not None
    assert pending.id == job.id


def test_pending_job_for_source_is_scoped_to_source(database_url) -> None:
    queue = JobQueue(database_url)
    queue.enqueue_source(
        source_url="https://www.youtube.com/watch?v=abc123xyz89",
        source_key="abc123xyz89",
        requested_by="user-1",
        source="ui_learn",
    )

    assert queue.pending_job_for_source(source_key="other123xyz") is None
