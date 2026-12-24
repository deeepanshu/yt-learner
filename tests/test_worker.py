from __future__ import annotations

from dataclasses import dataclass

from app.channel_watches import WatchRepository
from app.config import Settings
from app.job_queue import JobQueue
from app.obsidian import ObsidianError, PublishedNote
from app.pipeline import ProcessedSource
from app.worker import WorkerService


@dataclass
class StubProcessor:
    result: ProcessedSource
    last_group_key: str | None = None

    async def process_source(
        self,
        source_url: str,
        requested_by: str,
        extra_prompt: str | None = None,
        group_key: str | None = None,
        group_title: str | None = None,
    ) -> ProcessedSource:
        self.last_group_key = group_key
        return self.result

class FakePublisher:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.videos: list[ProcessedSource] = []

    def publish_source_notes(self, result: ProcessedSource) -> PublishedNote:
        if self.fail:
            raise ObsidianError("api down")
        self.videos.append(result)
        return PublishedNote(note_id="Learning/AI Channel/Demo.md", url=None)

    def publish_question_answer(self, result, *, question: str) -> PublishedNote:
        raise AssertionError("question publish should not run")


def dummy_settings(database_url: str) -> Settings:
    return Settings(
        ollama_api_key="key",
        ollama_model="test-model",
        database_url=database_url,
        obsidian_url="http://obsidian.example:27123",
        obsidian_api_key="token",
        obsidian_root_folder="Learning",
    )


def test_worker_publishes_notes_to_obsidian(database_url) -> None:
    repository = WatchRepository(database_url)
    queue = JobQueue(database_url)
    subscription = repository.add_or_update_subscription(
        source_type="channel",
        youtube_source_id="UC12345678901234567890",
        youtube_source_ref="https://www.youtube.com/channel/UC12345678901234567890",
        youtube_source_title="AI Channel",
    )
    job = queue.enqueue_source(
        source_url="https://www.youtube.com/watch?v=abc123xyz",
        source_key="abc123xyz",
        requested_by="youtube-channel-scheduler",
        source="youtube_channel_scheduler",
    )
    repository.record_discovered_video(
        subscription_id=subscription.id,
        video_id="abc123xyz",
        video_url=job.source_url,
        title="Demo",
        published_at=None,
    )
    repository.mark_video_enqueued(
        subscription_id=subscription.id,
        video_id="abc123xyz",
        queued_job_id=job.id,
    )

    processor = StubProcessor(
        result=ProcessedSource(
            learning_record_id=77,
            source_type="youtube_url",
            source_key="abc123xyz",
            title="Demo",
            url=job.source_url,
            filename="result.md",
            markdown="# Learned",
            reused_existing=False,
        )
    )
    publisher = FakePublisher()
    service = WorkerService(
        settings=dummy_settings(database_url),
        queue=queue,
        processor=processor,
        note_publisher=publisher,
        watch_repository=repository,
    )

    completed = run_async(service.run_next_job())

    assert completed is not None
    assert completed.status == "done"
    assert processor.last_group_key == subscription.youtube_source_id
    assert completed.learning_record_id == 77
    discovered = repository.list_discovered_videos(subscription_id=subscription.id)
    assert discovered[0].learning_record_id == 77
    assert publisher.videos[0].markdown == "# Learned"


def test_worker_adds_playlist_tag_for_playlist_watch_job(database_url) -> None:
    repository = WatchRepository(database_url)
    queue = JobQueue(database_url)
    subscription = repository.add_or_update_subscription(
        source_type="playlist",
        youtube_source_id="PL1234567890",
        youtube_source_ref="https://www.youtube.com/playlist?list=PL1234567890",
        youtube_source_title="AI Agents",
    )
    job = queue.enqueue_source(
        source_url="https://www.youtube.com/watch?v=ply123xyz",
        source_key="ply123xyz",
        requested_by="youtube-channel-scheduler",
        source="youtube_channel_scheduler",
    )
    repository.record_discovered_video(
        subscription_id=subscription.id,
        video_id="ply123xyz",
        video_url=job.source_url,
        title="Playlist Video",
        published_at=None,
        owner_channel_id="UC999",
        owner_channel_title="Owner Channel",
    )
    repository.mark_video_enqueued(
        subscription_id=subscription.id,
        video_id="ply123xyz",
        queued_job_id=job.id,
    )
    processor = StubProcessor(
        result=ProcessedSource(
            learning_record_id=88,
            source_type="youtube_url",
            source_key="ply123xyz",
            title="Playlist Video",
            url=job.source_url,
            filename="result.md",
            markdown="# Learned",
            reused_existing=False,
        )
    )
    publisher = FakePublisher()
    service = WorkerService(
        settings=dummy_settings(database_url),
        queue=queue,
        processor=processor,
        note_publisher=publisher,
        watch_repository=repository,
    )

    completed = run_async(service.run_next_job())

    assert completed is not None
    assert completed.status == "done"
    assert publisher.videos[0].extra_tags == ("playlist/ai-agents",)


def test_worker_fails_job_when_obsidian_publish_fails(database_url) -> None:
    queue = JobQueue(database_url)
    job = queue.enqueue_source(
        source_url="https://www.youtube.com/watch?v=abc123xyz",
        source_key="abc123xyz",
        requested_by="youtube-channel-scheduler",
        source="youtube_channel_scheduler",
    )
    processor = StubProcessor(
        result=ProcessedSource(
            learning_record_id=77,
            source_type="youtube_url",
            source_key="abc123xyz",
            title="Demo",
            url=job.source_url,
            filename="result.md",
            markdown="# Learned",
            reused_existing=False,
        )
    )
    service = WorkerService(
        settings=dummy_settings(database_url),
        queue=queue,
        processor=processor,
        note_publisher=FakePublisher(fail=True),
    )

    completed = run_async(service.run_next_job())

    assert completed is not None
    assert completed.status == "failed"
    assert completed.error == "I could not save the notes to Obsidian. Please try again later."


def run_async(awaitable):
    import asyncio

    return asyncio.run(awaitable)
