from app.youtube_channels import (
    ResolvedWatchTarget,
    YouTubeChannelError,
    YouTubeDataClient,
    resolve_youtube_watch_target,
)


def test_data_api_fetch_batches_channels_and_maps_uploads(monkeypatch) -> None:
    channel_id = "UC12345678901234567890"
    requests = []
    client = YouTubeDataClient("test-key")

    def fake_request_json(resource, params):
        requests.append((resource, params))
        if resource == "channels":
            return {
                "items": [
                    {
                        "id": channel_id,
                        "snippet": {"title": "AI Channel"},
                        "contentDetails": {
                            "relatedPlaylists": {"uploads": "UU12345678901234567890"}
                        },
                    }
                ]
            }
        return {
            "items": [
                {
                    "snippet": {
                        "title": "New lesson",
                        "publishedAt": "2026-06-01T00:00:00Z",
                    },
                    "contentDetails": {
                        "videoId": "video-1",
                        "videoPublishedAt": "2026-06-01T00:00:00Z",
                    },
                }
            ]
        }

    monkeypatch.setattr(client, "_request_json", fake_request_json)

    feeds = client.fetch_channel_feeds([channel_id, channel_id])

    assert requests == [
        (
            "channels",
            {"part": "snippet,contentDetails", "id": channel_id},
        ),
        (
            "playlistItems",
            {
                "part": "snippet,contentDetails",
                "playlistId": "UU12345678901234567890",
                "maxResults": "50",
            },
        ),
    ]
    assert feeds[channel_id][0] == "AI Channel"
    assert feeds[channel_id][1][0].video_id == "video-1"
    assert feeds[channel_id][1][0].video_url == "https://www.youtube.com/watch?v=video-1"
    assert feeds[channel_id][1][0].title == "New lesson"


def test_data_api_requires_key(monkeypatch) -> None:
    monkeypatch.delenv("YOUTUBE_DATA_API_KEY", raising=False)

    try:
        YouTubeDataClient.from_environment()
    except YouTubeChannelError as exc:
        assert "YOUTUBE_DATA_API_KEY" in str(exc)
    else:
        raise AssertionError("expected missing API key to fail")


def test_resolve_youtube_channel_uses_external_id_fallback(monkeypatch) -> None:
    page_html = """
    <html>
      <head>
        <meta property="og:title" content="Matt Pocock">
      </head>
      <body>
        {"externalId":"UCswG6FSbgZjbWtdf_hMLaow","canonicalBaseUrl":"/@mattpocockuk"}
      </body>
    </html>
    """
    monkeypatch.setattr("app.youtube_channels._fetch_text", lambda url: page_html)

    resolved = resolve_youtube_watch_target("https://www.youtube.com/@mattpocockuk")

    assert resolved == ResolvedWatchTarget(
        source_type="channel",
        source_id="UCswG6FSbgZjbWtdf_hMLaow",
        title="Matt Pocock",
        canonical_url="https://www.youtube.com/channel/UCswG6FSbgZjbWtdf_hMLaow",
    )


def test_resolve_youtube_channel_uses_og_url_fallback(monkeypatch) -> None:
    page_html = """
    <html>
      <head>
        <meta property="og:title" content="AI Engineer">
        <meta property="og:url" content="https://www.youtube.com/channel/UCLKPca3kwwd-B59HNr-_lvA">
      </head>
      <body></body>
    </html>
    """
    monkeypatch.setattr("app.youtube_channels._fetch_text", lambda url: page_html)

    resolved = resolve_youtube_watch_target("@aiengineer")

    assert resolved == ResolvedWatchTarget(
        source_type="channel",
        source_id="UCLKPca3kwwd-B59HNr-_lvA",
        title="AI Engineer",
        canonical_url="https://www.youtube.com/channel/UCLKPca3kwwd-B59HNr-_lvA",
    )


def test_resolve_youtube_channel_url_falls_back_to_page_when_feed_unavailable(monkeypatch) -> None:
    page_html = """
    <html>
      <head>
        <meta property="og:title" content="David Ondrej">
      </head>
      <body></body>
    </html>
    """
    monkeypatch.setattr(
        "app.youtube_channels.fetch_channel_feed",
        lambda channel_id: (_ for _ in ()).throw(YouTubeChannelError("feed unavailable")),
    )
    monkeypatch.setattr("app.youtube_channels._fetch_text", lambda url: page_html)

    resolved = resolve_youtube_watch_target("https://www.youtube.com/channel/UCPGrgwfbkjTIgPoOh2q1BAg")

    assert resolved == ResolvedWatchTarget(
        source_type="channel",
        source_id="UCPGrgwfbkjTIgPoOh2q1BAg",
        title="David Ondrej",
        canonical_url="https://www.youtube.com/channel/UCPGrgwfbkjTIgPoOh2q1BAg",
    )


def test_resolve_raw_channel_id_falls_back_to_page_when_feed_unavailable(monkeypatch) -> None:
    page_html = """
    <html>
      <head>
        <meta property="og:title" content="David Ondrej">
      </head>
      <body></body>
    </html>
    """
    monkeypatch.setattr(
        "app.youtube_channels.fetch_channel_feed",
        lambda channel_id: (_ for _ in ()).throw(YouTubeChannelError("feed unavailable")),
    )
    monkeypatch.setattr("app.youtube_channels._fetch_text", lambda url: page_html)

    resolved = resolve_youtube_watch_target("UCPGrgwfbkjTIgPoOh2q1BAg")

    assert resolved == ResolvedWatchTarget(
        source_type="channel",
        source_id="UCPGrgwfbkjTIgPoOh2q1BAg",
        title="David Ondrej",
        canonical_url="https://www.youtube.com/channel/UCPGrgwfbkjTIgPoOh2q1BAg",
    )


def test_playlist_feed_paginates_and_maps_owner(monkeypatch) -> None:
    playlist_id = "PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY"
    client = YouTubeDataClient("test-key")
    calls = []

    def fake_request_json(resource, params):
        calls.append((resource, params))
        if resource == "playlists":
            return {"items": [{"id": playlist_id, "snippet": {"title": "AI"}}]}
        if "pageToken" not in params:
            return {
                "items": [
                    {
                        "snippet": {
                            "title": "First lesson",
                            "videoOwnerChannelId": "UCowner0000000000000000",
                            "videoOwnerChannelTitle": "Owner Channel",
                            "resourceId": {"kind": "youtube#video", "videoId": "video-1"},
                        },
                        "contentDetails": {"videoPublishedAt": "2026-06-01T00:00:00Z"},
                    }
                ],
                "nextPageToken": "page-2",
            }
        return {
            "items": [
                {
                    "snippet": {
                        "title": "Second lesson",
                        "resourceId": {"kind": "youtube#video", "videoId": "video-2"},
                    },
                    "contentDetails": {"videoPublishedAt": "2026-06-02T00:00:00Z"},
                }
            ]
        }

    monkeypatch.setattr(client, "_request_json", fake_request_json)

    title, videos = client.fetch_playlist_feed(playlist_id)

    assert title == "AI"
    assert [(video.video_id, video.title) for video in videos] == [
        ("video-1", "First lesson"),
        ("video-2", "Second lesson"),
    ]
    assert videos[0].owner_channel_id == "UCowner0000000000000000"
    assert videos[0].owner_channel_title == "Owner Channel"
    assert videos[1].owner_channel_id is None
    assert calls[1][1]["playlistId"] == playlist_id
    assert calls[2][1]["pageToken"] == "page-2"
    assert "pageToken" not in calls[1][1]


def test_playlist_feed_respects_max_items(monkeypatch) -> None:
    client = YouTubeDataClient("test-key")

    def fake_request_json(resource, params):
        if resource == "playlists":
            return {"items": [{"id": "PLxxxxxxxxxxxxxx", "snippet": {"title": "AI"}}]}
        return {
            "items": [
                {"snippet": {"title": f"Video {n}", "resourceId": {"videoId": f"video-{n}"}}}
                for n in range(5)
            ],
            "nextPageToken": "more",
        }

    monkeypatch.setattr(client, "_request_json", fake_request_json)

    _, videos = client.fetch_playlist_feed("PLxxxxxxxxxxxxxx", max_items=3)

    assert [video.video_id for video in videos] == ["video-0", "video-1", "video-2"]


def test_playlist_feed_skips_placeholder_items(monkeypatch) -> None:
    client = YouTubeDataClient("test-key")

    def fake_request_json(resource, params):
        if resource == "playlists":
            return {"items": [{"id": "PLxxxxxxxxxxxxxx", "snippet": {"title": "AI"}}]}
        return {
            "items": [
                {"snippet": {"title": "Deleted video", "resourceId": {"videoId": "gone"}}},
                {"snippet": {"title": "Private video", "resourceId": {"videoId": "hidden"}}},
                {"snippet": {"title": "Real", "resourceId": {"videoId": "real"}}},
            ]
        }

    monkeypatch.setattr(client, "_request_json", fake_request_json)

    _, videos = client.fetch_playlist_feed("PLxxxxxxxxxxxxxx")

    assert [video.video_id for video in videos] == ["real"]


def test_playlist_feed_reports_private_playlist(monkeypatch) -> None:
    client = YouTubeDataClient("test-key")
    monkeypatch.setattr(client, "_request_json", lambda resource, params: {"items": []})

    try:
        client.fetch_playlist_feed("PLxxxxxxxxxxxxxx")
    except YouTubeChannelError as exc:
        assert "Unlisted" in str(exc)
    else:
        raise AssertionError("expected a private playlist to fail")


def test_resolve_watch_target_accepts_playlist_url(monkeypatch) -> None:
    playlist_id = "PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY"
    monkeypatch.setattr(
        "app.youtube_channels.fetch_playlist_feed",
        lambda target, max_items=0: ("AI", []),
    )

    resolved = resolve_youtube_watch_target(f"https://www.youtube.com/playlist?list={playlist_id}")

    assert resolved == ResolvedWatchTarget(
        source_type="playlist",
        source_id=playlist_id,
        title="AI",
        canonical_url=f"https://www.youtube.com/playlist?list={playlist_id}",
    )


def test_resolve_watch_target_accepts_watch_url_with_list(monkeypatch) -> None:
    playlist_id = "PLQGOZ4oWUTeoJdrfli__-lbMXYNPHVhcY"
    monkeypatch.setattr(
        "app.youtube_channels.fetch_playlist_feed",
        lambda target, max_items=0: ("AI", []),
    )

    resolved = resolve_youtube_watch_target(
        f"https://www.youtube.com/watch?v=SpKtpW9TGF0&list={playlist_id}&index=3"
    )

    assert resolved.source_type == "playlist"
    assert resolved.source_id == playlist_id


def test_resolve_watch_target_rejects_watch_later() -> None:
    try:
        resolve_youtube_watch_target("https://www.youtube.com/playlist?list=WL")
    except YouTubeChannelError as exc:
        assert "Watch Later" in str(exc)
    else:
        raise AssertionError("expected Watch Later to be rejected")


def test_playlist_feed_logs_truncation_when_capped(monkeypatch, caplog) -> None:
    client = YouTubeDataClient("test-key")

    def fake_request_json(resource, params):
        if resource == "playlists":
            return {"items": [{"id": "PLxxxxxxxxxxxxxx", "snippet": {"title": "AI"}}]}
        return {
            "items": [
                {"snippet": {"title": f"Video {n}", "resourceId": {"videoId": f"video-{n}"}}}
                for n in range(5)
            ],
            "nextPageToken": "more",
        }

    monkeypatch.setattr(client, "_request_json", fake_request_json)

    with caplog.at_level("WARNING", logger="app.youtube_channels"):
        _, videos = client.fetch_playlist_feed("PLxxxxxxxxxxxxxx", max_items=5)

    assert len(videos) == 5
    assert any("youtube_api_playlist_truncated" in record.message for record in caplog.records)


def test_playlist_feed_does_not_warn_when_complete(monkeypatch, caplog) -> None:
    client = YouTubeDataClient("test-key")

    def fake_request_json(resource, params):
        if resource == "playlists":
            return {"items": [{"id": "PLxxxxxxxxxxxxxx", "snippet": {"title": "AI"}}]}
        return {
            "items": [
                {"snippet": {"title": "Only", "resourceId": {"videoId": "video-1"}}}
            ]
        }

    monkeypatch.setattr(client, "_request_json", fake_request_json)

    with caplog.at_level("WARNING", logger="app.youtube_channels"):
        _, videos = client.fetch_playlist_feed("PLxxxxxxxxxxxxxx", max_items=5)

    assert len(videos) == 1
    assert not any("youtube_api_playlist_truncated" in record.message for record in caplog.records)
