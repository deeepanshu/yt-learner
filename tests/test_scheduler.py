from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from app.channel_watches import WatchRepository
from app.job_queue import JobQueue
from app.scheduler import ChannelScheduler
from app.storage import OutputStore
from app.youtube_channels import ChannelFeedVideo, YouTubeChannelError


@dataclass
class FakeFeedFetcher:
    videos_by_channel: dict[str, list[ChannelFeedVideo]]

    def __call__(self, channel_id: str) -> tuple[str, list[ChannelFeedVideo]]:
        return channel_id, list(self.videos_by_channel.get(channel_id, []))


def test_bootstrap_records_existing_feed_without_queueing(database_url) -> None:
    repository = WatchRepository(database_url)
    queue = JobQueue(database_url)
    store = OutputStore(database_url)
    subscription = repository.add_or_update_subscription(
        source_type="channel",
        youtube_source_id="UC12345678901234567890",
        youtube_source_ref="https://www.youtube.com/channel/UC12345678901234567890",
        youtube_source_title="AI Channel",
    )
    feed_fetcher = FakeFeedFetcher(
        {
            subscription.youtube_source_id: [
                build_feed_video("old-1", 1),
                build_feed_video("old-2", 2),
            ]
        }
    )
    scheduler = ChannelScheduler(
        watch_repository=repository,
        queue=queue,
        store=store,
        feed_fetcher=feed_fetcher,
        batch_feed_fetcher=lambda channel_ids: {
            channel_id: feed_fetcher(channel_id) for channel_id in channel_ids
        },
    )

    result = run_async(scheduler.poll_once())

    assert result.subscriptions_polled == 1
    assert result.videos_seen == 2
    assert result.jobs_enqueued == 0
    assert queue.claim_next_job() is None
    videos = repository.list_discovered_videos(subscription_id=subscription.id)
    assert [video.video_id for video in videos] == ["old-1", "old-2"]
    assert repository.get_active_subscriptions()[0].bootstrap_completed_at is not None


def test_new_video_after_bootstrap_is_queued_once(database_url) -> None:
    repository = WatchRepository(database_url)
    queue = JobQueue(database_url)
    store = OutputStore(database_url)
    subscription = repository.add_or_update_subscription(
        source_type="channel",
        youtube_source_id="UC12345678901234567890",
        youtube_source_ref="https://www.youtube.com/channel/UC12345678901234567890",
        youtube_source_title="AI Channel",
    )
    fetcher = FakeFeedFetcher(
        {
            subscription.youtube_source_id: [
                build_feed_video("new-2", 2),
                build_feed_video("new-1", 1),
            ]
        }
    )
    scheduler = ChannelScheduler(
        watch_repository=repository,
        queue=queue,
        store=store,
        feed_fetcher=fetcher,
    )

    run_async(scheduler.poll_once())
    result = run_async(scheduler.poll_once())
    claimed = queue.claim_next_job()

    assert result.videos_seen == 0
    assert result.jobs_enqueued == 0
    assert claimed is None

    fetcher.videos_by_channel[subscription.youtube_source_id] = [
        build_feed_video("new-3", 3),
        build_feed_video("new-2", 2),
        build_feed_video("new-1", 1),
    ]

    result = run_async(scheduler.poll_once())
    claimed = queue.claim_next_job()

    assert result.videos_seen == 1
    assert result.jobs_enqueued == 1
    assert claimed is not None
    assert claimed.source_url == "https://www.youtube.com/watch?v=new-3"
    assert claimed.source == "youtube_channel_scheduler"
    assert claimed.group_key == subscription.youtube_source_id
    discovered = repository.list_discovered_videos(subscription_id=subscription.id)
    assert sorted(video.video_id for video in discovered) == ["new-1", "new-2", "new-3"]
    assert discovered[-1].queued_job_id == claimed.id


def test_existing_learning_record_is_not_requeued(database_url) -> None:
    repository = WatchRepository(database_url)
    queue = JobQueue(database_url)
    store = OutputStore(database_url)
    subscription = repository.add_or_update_subscription(
        source_type="channel",
        youtube_source_id="UC12345678901234567890",
        youtube_source_ref="https://www.youtube.com/channel/UC12345678901234567890",
        youtube_source_title="AI Channel",
    )
    store.save_markdown(
        title="Already Learned",
        source_type="youtube_url",
        source_key="known-video",
        source_ref="https://www.youtube.com/watch?v=known-video",
        markdown="# Already Learned",
        requested_by="user-1",
    )
    scheduler = ChannelScheduler(
        watch_repository=repository,
        queue=queue,
        store=store,
        feed_fetcher=FakeFeedFetcher(
            {
                subscription.youtube_source_id: [build_feed_video("known-video", 1)]
            }
        ),
    )

    run_async(scheduler.poll_once())
    result = run_async(scheduler.poll_once())

    assert result.videos_seen == 0
    assert result.jobs_enqueued == 0

    scheduler.feed_fetcher.videos_by_channel[subscription.youtube_source_id] = [
        build_feed_video("fresh-video", 2),
        build_feed_video("known-video", 1),
    ]
    result = run_async(scheduler.poll_once())
    jobs = [queue.claim_next_job(), queue.claim_next_job()]

    assert result.videos_seen == 1
    assert result.jobs_enqueued == 1
    assert jobs[0] is not None
    assert jobs[0].source_url == "https://www.youtube.com/watch?v=fresh-video"
    assert jobs[1] is None


def build_feed_video(
    video_id: str,
    day: int,
    *,
    owner_channel_id: str | None = None,
    owner_channel_title: str | None = None,
) -> ChannelFeedVideo:
    return ChannelFeedVideo(
        video_id=video_id,
        title=f"Video {video_id}",
        video_url=f"https://www.youtube.com/watch?v={video_id}",
        published_at=datetime(2026, 5, day, tzinfo=timezone.utc),
        owner_channel_id=owner_channel_id,
        owner_channel_title=owner_channel_title,
    )


def run_async(awaitable):
    import asyncio

    return asyncio.run(awaitable)


def test_playlist_backfill_enqueues_existing_items(database_url) -> None:
    repository = WatchRepository(database_url)
    queue = JobQueue(database_url)
    store = OutputStore(database_url)
    subscription = repository.add_or_update_subscription(
        source_type="playlist",
        youtube_source_id="PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_ref="https://www.youtube.com/playlist?list=PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_title="AI",
        backfill_on_add=True,
    )
    playlist_videos = [
        build_feed_video("item-1", 1, owner_channel_id="UCowner0000000000000000"),
        build_feed_video("item-2", 2, owner_channel_id="UCowner0000000000000000"),
    ]
    scheduler = ChannelScheduler(
        watch_repository=repository,
        queue=queue,
        store=store,
        playlist_feed_fetcher=lambda playlist_id: ("AI", list(playlist_videos)),
    )

    result = run_async(scheduler.poll_once())

    assert result.subscriptions_polled == 1
    assert result.videos_seen == 2
    assert result.jobs_enqueued == 2
    first = queue.claim_next_job()
    second = queue.claim_next_job()
    assert first is not None and second is not None
    # playlistItems returns playlist position order (newest addition first when
    # "add to top" is on), so backfill enqueues oldest first.
    assert [first.source_url, second.source_url] == [
        "https://www.youtube.com/watch?v=item-2",
        "https://www.youtube.com/watch?v=item-1",
    ]
    assert first.group_key == "UCowner0000000000000000"
    assert queue.claim_next_job() is None


def test_playlist_without_backfill_records_only(database_url) -> None:
    repository = WatchRepository(database_url)
    queue = JobQueue(database_url)
    store = OutputStore(database_url)
    repository.add_or_update_subscription(
        source_type="playlist",
        youtube_source_id="PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_ref="https://www.youtube.com/playlist?list=PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_title="AI",
    )
    scheduler = ChannelScheduler(
        watch_repository=repository,
        queue=queue,
        store=store,
        playlist_feed_fetcher=lambda playlist_id: ("AI", [build_feed_video("item-1", 1)]),
    )

    result = run_async(scheduler.poll_once())

    assert result.videos_seen == 1
    assert result.jobs_enqueued == 0
    assert queue.claim_next_job() is None


def test_playlist_later_poll_enqueues_only_new_item(database_url) -> None:
    repository = WatchRepository(database_url)
    queue = JobQueue(database_url)
    store = OutputStore(database_url)
    subscription = repository.add_or_update_subscription(
        source_type="playlist",
        youtube_source_id="PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_ref="https://www.youtube.com/playlist?list=PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_title="AI",
    )
    feed = {"videos": [build_feed_video("item-1", 1)]}
    scheduler = ChannelScheduler(
        watch_repository=repository,
        queue=queue,
        store=store,
        playlist_feed_fetcher=lambda playlist_id: ("AI", list(feed["videos"])),
    )

    run_async(scheduler.poll_once())
    feed["videos"] = [build_feed_video("item-2", 2), build_feed_video("item-1", 1)]
    result = run_async(scheduler.poll_once())

    assert result.videos_seen == 1
    assert result.jobs_enqueued == 1
    claimed = queue.claim_next_job()
    assert claimed is not None
    assert claimed.source_url == "https://www.youtube.com/watch?v=item-2"
    assert claimed.source == "youtube_channel_scheduler"
    discovered = repository.list_discovered_videos(subscription_id=subscription.id)
    assert sorted(video.video_id for video in discovered) == ["item-1", "item-2"]


def test_video_in_channel_and_playlist_is_enqueued_once(database_url) -> None:
    repository = WatchRepository(database_url)
    queue = JobQueue(database_url)
    store = OutputStore(database_url)
    repository.add_or_update_subscription(
        source_type="channel",
        youtube_source_id="UC12345678901234567890",
        youtube_source_ref="https://www.youtube.com/channel/UC12345678901234567890",
        youtube_source_title="AI Channel",
    )
    playlist = repository.add_or_update_subscription(
        source_type="playlist",
        youtube_source_id="PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_ref="https://www.youtube.com/playlist?list=PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_title="AI",
        backfill_on_add=True,
    )
    shared = build_feed_video("shared-video", 1)
    scheduler = ChannelScheduler(
        watch_repository=repository,
        queue=queue,
        store=store,
        feed_fetcher=lambda channel_id: ("AI Channel", [shared]),
        playlist_feed_fetcher=lambda playlist_id: ("AI", [shared]),
    )

    first_result = run_async(scheduler.poll_once())
    second_result = run_async(scheduler.poll_once())

    assert first_result.jobs_enqueued == 1
    assert second_result.jobs_enqueued == 0
    claimed = queue.claim_next_job()
    assert claimed is not None
    assert claimed.source_url == "https://www.youtube.com/watch?v=shared-video"
    assert queue.claim_next_job() is None
    videos = repository.list_discovered_videos(subscription_id=playlist.id)
    assert videos[0].queued_job_id == claimed.id


def test_playlist_owner_is_exposed_for_job(database_url) -> None:
    repository = WatchRepository(database_url)
    queue = JobQueue(database_url)
    store = OutputStore(database_url)
    repository.add_or_update_subscription(
        source_type="playlist",
        youtube_source_id="PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_ref="https://www.youtube.com/playlist?list=PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_title="AI",
        backfill_on_add=True,
    )
    scheduler = ChannelScheduler(
        watch_repository=repository,
        queue=queue,
        store=store,
        playlist_feed_fetcher=lambda playlist_id: (
            "AI",
            [build_feed_video("item-1", 1, owner_channel_id="UCowner0000000000000000", owner_channel_title="Owner Channel")],
        ),
    )

    run_async(scheduler.poll_once())
    claimed = queue.claim_next_job()
    assert claimed is not None

    channel_id, channel_title = repository.get_owner_for_job(queued_job_id=claimed.id)

    assert channel_id == "UCowner0000000000000000"
    assert channel_title == "Owner Channel"


def test_playlist_poll_failure_does_not_abort_other_targets(database_url) -> None:
    repository = WatchRepository(database_url)
    queue = JobQueue(database_url)
    store = OutputStore(database_url)
    repository.add_or_update_subscription(
        source_type="playlist",
        youtube_source_id="PLbroken000000000000000",
        youtube_source_ref="https://www.youtube.com/playlist?list=PLbroken000000000000000",
        youtube_source_title="Broken",
    )
    repository.add_or_update_subscription(
        source_type="playlist",
        youtube_source_id="PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_ref="https://www.youtube.com/playlist?list=PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_title="AI",
    )

    def fetch(playlist_id: str):
        if playlist_id == "PLbroken000000000000000":
            raise YouTubeChannelError("playlist is private")
        return "AI", [build_feed_video("item-1", 1)]

    scheduler = ChannelScheduler(
        watch_repository=repository,
        queue=queue,
        store=store,
        playlist_feed_fetcher=fetch,
    )

    result = run_async(scheduler.poll_once())

    assert result.subscriptions_polled == 1
    assert result.videos_seen == 1
