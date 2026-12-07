from __future__ import annotations

from starlette.testclient import TestClient

from app.channel_watches import WatchRepository
from app.config import Settings
from app.web import create_app
from app.youtube_channels import ResolvedWatchTarget, YouTubeChannelError
from app.job_queue import JobQueue


def dummy_settings(database_url: str) -> Settings:
    return Settings(
        ollama_api_key="key",
        ollama_model="test-model",
        database_url=database_url,
        outline_url="http://outline.example",
        outline_api_key="token",
        outline_collection_id="collection",
        outline_ui_url="https://outline.example",
    )


def resolve_ai(_raw: str) -> ResolvedWatchTarget:
    return ResolvedWatchTarget(
        source_type="channel",
        source_id="UC12345678901234567890",
        title="AI Channel",
        canonical_url="https://www.youtube.com/channel/UC12345678901234567890",
    )


def test_watch_ui_lists_empty_state(database_url) -> None:
    app = create_app(settings=dummy_settings(database_url), resolve_target=resolve_ai)
    response = TestClient(app).get("/ui/")
    assert response.status_code == 200
    assert "No watched channels or playlists yet" in response.text


def test_root_redirects_to_ui(database_url) -> None:
    app = create_app(settings=dummy_settings(database_url), resolve_target=resolve_ai)
    response = TestClient(app, follow_redirects=False).get("/")
    assert response.status_code == 303
    assert response.headers["location"] == "/ui/"


def test_watch_ui_adds_and_removes_channel(database_url) -> None:
    app = create_app(settings=dummy_settings(database_url), resolve_target=resolve_ai)
    client = TestClient(app)

    added = client.post("/ui/watches", data={"channel": "@ai"}, follow_redirects=True)
    assert added.status_code == 200
    assert "Watching channel AI Channel" in added.text
    assert "UC12345678901234567890" in added.text

    subscription = WatchRepository(database_url).list_subscriptions()[0]
    removed = client.post(f"/ui/watches/{subscription.id}/delete", follow_redirects=True)
    assert removed.status_code == 200
    assert "Stopped watching channel AI Channel" in removed.text
    assert "No watched channels or playlists yet" in removed.text


def test_watch_ui_shows_resolve_error(database_url) -> None:
    def explode(_raw: str) -> ResolvedWatchTarget:
        raise YouTubeChannelError("nope")

    app = create_app(settings=dummy_settings(database_url), resolve_target=explode)
    response = TestClient(app).post("/ui/watches", data={"channel": "nope"}, follow_redirects=True)
    assert "I could not resolve that watch target. nope" in response.text

def test_learn_ui_queues_summarize_job(database_url) -> None:
    app = create_app(settings=dummy_settings(database_url), resolve_target=resolve_ai)
    response = TestClient(app).post(
        "/ui/learn",
        data={"url": "https://www.youtube.com/watch?v=abc123xyz89"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "Queued job #" in response.text
    assert "abc123xyz89" in response.text
    job = JobQueue(database_url).claim_next_job()
    assert job is not None
    assert job.source == "ui_learn"
    assert job.source_url == "https://www.youtube.com/watch?v=abc123xyz89"


def test_learn_ui_rejects_invalid_url(database_url) -> None:
    app = create_app(settings=dummy_settings(database_url), resolve_target=resolve_ai)
    response = TestClient(app).post("/ui/learn", data={"url": "https://example.com"}, follow_redirects=True)
    assert "I could not parse that YouTube URL." in response.text
    assert JobQueue(database_url).claim_next_job() is None


def resolve_ai_playlist(_raw: str) -> ResolvedWatchTarget:
    return ResolvedWatchTarget(
        source_type="playlist",
        source_id="PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
        title="AI",
        canonical_url="https://www.youtube.com/playlist?list=PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY",
    )


def test_watch_ui_adds_playlist_with_backfill(database_url) -> None:
    app = create_app(settings=dummy_settings(database_url), resolve_target=resolve_ai_playlist)
    client = TestClient(app)

    added = client.post(
        "/ui/watches",
        data={"channel": "https://www.youtube.com/playlist?list=PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY", "backfill": "on"},
        follow_redirects=True,
    )

    assert added.status_code == 200
    assert "Watching playlist AI" in added.text
    assert "PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY" in added.text
    assert "next poll backfills" in added.text
    subscription = WatchRepository(database_url).list_subscriptions()[0]
    assert subscription.source_type == "playlist"
    assert subscription.backfill_on_add is True


def test_watch_ui_shows_private_playlist_reason(database_url) -> None:
    def explode(_raw: str) -> ResolvedWatchTarget:
        raise YouTubeChannelError(
            "Playlist PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY is private, deleted, or does not exist. "
            "Set the playlist to Unlisted or Public so it can be read without OAuth."
        )

    app = create_app(settings=dummy_settings(database_url), resolve_target=explode)
    response = TestClient(app).post("/ui/watches", data={"channel": "PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY"}, follow_redirects=True)

    assert "Set the playlist to Unlisted" in response.text
