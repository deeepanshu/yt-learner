from app.channel_watches import WatchRepository


def test_add_list_and_deactivate_subscription(database_url) -> None:
    repository = WatchRepository(database_url)

    first = repository.add_or_update_subscription(
        source_type="channel",
        youtube_source_id="UC12345678901234567890",
        youtube_source_ref="https://www.youtube.com/channel/UC12345678901234567890",
        youtube_source_title="AI Channel",
    )
    second = repository.add_or_update_subscription(
        source_type="channel",
        youtube_source_id="UC09876543210987654321",
        youtube_source_ref="https://www.youtube.com/channel/UC09876543210987654321",
        youtube_source_title="Robotics Channel",
    )

    listed = repository.list_subscriptions()
    removed = repository.deactivate_subscription_by_id(subscription_id=first.id)
    active = repository.get_active_subscriptions()

    assert [subscription.id for subscription in listed] == [first.id, second.id]
    assert removed is not None
    assert removed.id == first.id
    assert [subscription.id for subscription in active] == [second.id]


def test_reactivate_existing_subscription_updates_title(database_url) -> None:
    repository = WatchRepository(database_url)

    original = repository.add_or_update_subscription(
        source_type="channel",
        youtube_source_id="UC12345678901234567890",
        youtube_source_ref="https://www.youtube.com/channel/UC12345678901234567890",
        youtube_source_title="AI Channel",
    )
    repository.deactivate_subscription_by_source_id(youtube_source_id="UC12345678901234567890")

    updated = repository.add_or_update_subscription(
        source_type="channel",
        youtube_source_id="UC12345678901234567890",
        youtube_source_ref="https://www.youtube.com/channel/UC12345678901234567890",
        youtube_source_title="AI Channel Reloaded",
    )

    assert updated.id == original.id
    assert updated.youtube_source_title == "AI Channel Reloaded"
    assert updated.is_active is True


def test_record_discovered_video_is_idempotent(database_url) -> None:
    repository = WatchRepository(database_url)
    subscription = repository.add_or_update_subscription(
        source_type="channel",
        youtube_source_id="UC12345678901234567890",
        youtube_source_ref="https://www.youtube.com/channel/UC12345678901234567890",
        youtube_source_title="AI Channel",
    )

    first = repository.record_discovered_video(
        subscription_id=subscription.id,
        video_id="abc123xyz",
        video_url="https://www.youtube.com/watch?v=abc123xyz",
        title="Demo",
        published_at=None,
    )
    second = repository.record_discovered_video(
        subscription_id=subscription.id,
        video_id="abc123xyz",
        video_url="https://www.youtube.com/watch?v=abc123xyz",
        title="Demo",
        published_at=None,
    )

    videos = repository.list_discovered_videos(subscription_id=subscription.id)

    assert first is True
    assert second is False
    assert len(videos) == 1


def test_playlist_target_round_trips_with_backfill(database_url) -> None:
    repository = WatchRepository(database_url)

    saved = repository.add_or_update_subscription(
        source_type="playlist",
        youtube_source_id="PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_ref="https://www.youtube.com/playlist?list=PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_title="AI",
        backfill_on_add=True,
    )

    assert saved.source_type == "playlist"
    assert saved.backfill_on_add is True
    assert repository.list_subscriptions()[0].youtube_source_id == "PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY"


def test_channel_and_playlist_with_same_title_coexist(database_url) -> None:
    repository = WatchRepository(database_url)

    channel = repository.add_or_update_subscription(
        source_type="channel",
        youtube_source_id="UC12345678901234567890",
        youtube_source_ref="https://www.youtube.com/channel/UC12345678901234567890",
        youtube_source_title="AI",
    )
    playlist = repository.add_or_update_subscription(
        source_type="playlist",
        youtube_source_id="PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_ref="https://www.youtube.com/playlist?list=PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_title="AI",
    )

    assert [target.id for target in repository.list_subscriptions()] == [channel.id, playlist.id]


def test_owner_channel_is_stored_and_returned(database_url) -> None:
    repository = WatchRepository(database_url)
    playlist = repository.add_or_update_subscription(
        source_type="playlist",
        youtube_source_id="PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_ref="https://www.youtube.com/playlist?list=PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        youtube_source_title="AI",
    )

    repository.record_discovered_video(
        subscription_id=playlist.id,
        video_id="abc123xyz",
        video_url="https://www.youtube.com/watch?v=abc123xyz",
        title="Demo",
        published_at=None,
        owner_channel_id="UCowner0000000000000000",
        owner_channel_title="Owner Channel",
    )

    video = repository.list_discovered_videos(subscription_id=playlist.id)[0]

    assert video.owner_channel_id == "UCowner0000000000000000"
    assert video.owner_channel_title == "Owner Channel"
