from __future__ import annotations

import html
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.error import HTTPError
from urllib.parse import parse_qs
from urllib.parse import urlencode
from urllib.parse import urlparse
from urllib.request import urlopen


YOUTUBE_DATA_API_BASE_URL = "https://www.googleapis.com/youtube/v3"
YOUTUBE_DATA_API_KEY_ENV = "YOUTUBE_DATA_API_KEY"
CHANNEL_ID_PATTERN = re.compile(r'"channelId":"(UC[\w-]{20,})"')
TITLE_META_PATTERN = re.compile(r'<meta\s+property="og:title"\s+content="([^"]+)"', re.IGNORECASE)
TITLE_TAG_PATTERN = re.compile(r"<title>([^<]+)</title>", re.IGNORECASE)
EXTERNAL_ID_PATTERN = re.compile(r'"externalId":"(UC[\w-]{20,})"')
OG_URL_PATTERN = re.compile(r'<meta\s+property="og:url"\s+content="https://www\.youtube\.com/channel/(UC[\w-]{20,})"', re.IGNORECASE)
PLAYLIST_ITEMS_PAGE_SIZE = 50
DEFAULT_PLAYLIST_MAX_ITEMS = 200
SOURCE_CHANNEL = "channel"
SOURCE_PLAYLIST = "playlist"
SOURCE_TYPES = (SOURCE_CHANNEL, SOURCE_PLAYLIST)
UNSUPPORTED_PLAYLIST_IDS = {"WL": "Watch Later", "HL": "Watch history"}
LOGGER = logging.getLogger(__name__)


class YouTubeChannelError(RuntimeError):
    """Raised when a watch target cannot be resolved or fetched."""


@dataclass(frozen=True)
class ResolvedWatchTarget:
    source_type: str
    source_id: str
    title: str
    canonical_url: str


@dataclass(frozen=True)
class ChannelFeedVideo:
    video_id: str
    title: str
    video_url: str
    published_at: datetime | None
    owner_channel_id: str | None = None
    owner_channel_title: str | None = None


class YouTubeDataClient:
    def __init__(self, api_key: str) -> None:
        self.api_key = api_key.strip()
        if not self.api_key:
            raise YouTubeChannelError(f"{YOUTUBE_DATA_API_KEY_ENV} is required for channel discovery")

    @classmethod
    def from_environment(cls) -> YouTubeDataClient:
        return cls(os.getenv(YOUTUBE_DATA_API_KEY_ENV, ""))

    def fetch_channel_feeds(
        self, channel_ids: list[str]
    ) -> dict[str, tuple[str, list[ChannelFeedVideo]]]:
        unique_channel_ids = list(dict.fromkeys(channel_ids))
        if not unique_channel_ids:
            return {}

        response = self._request_json(
            "channels",
            {
                "part": "snippet,contentDetails",
                "id": ",".join(unique_channel_ids),
            },
        )
        channels_by_id = {
            str(resource.get("id", "")): resource
            for resource in response.get("items", [])
            if isinstance(resource, dict) and resource.get("id")
        }
        feeds: dict[str, tuple[str, list[ChannelFeedVideo]]] = {}
        for channel_id in unique_channel_ids:
            resource = channels_by_id.get(channel_id)
            if resource is None:
                LOGGER.warning("youtube_api_channel_not_found channel_id=%s", channel_id)
                continue
            try:
                feeds[channel_id] = self._fetch_uploads(resource, channel_id=channel_id)
            except YouTubeChannelError:
                LOGGER.exception("youtube_api_uploads_fetch_failed channel_id=%s", channel_id)
        return feeds

    def fetch_channel_feed(self, channel_id: str) -> tuple[str, list[ChannelFeedVideo]]:
        feeds = self.fetch_channel_feeds([channel_id])
        feed = feeds.get(channel_id)
        if feed is None:
            raise YouTubeChannelError(f"Unable to fetch YouTube channel {channel_id}")
        return feed

    def fetch_playlist_feed(
        self,
        playlist_id: str,
        *,
        max_items: int = DEFAULT_PLAYLIST_MAX_ITEMS,
    ) -> tuple[str, list[ChannelFeedVideo]]:
        playlist = self._playlist_resource(playlist_id)
        snippet = playlist.get("snippet")
        title = str(snippet.get("title", "")).strip() if isinstance(snippet, dict) else ""
        title = title or playlist_id

        videos: list[ChannelFeedVideo] = []
        page_token: str | None = None
        truncated = False
        while len(videos) < max_items:
            params = {
                "part": "snippet,contentDetails",
                "playlistId": playlist_id,
                "maxResults": str(PLAYLIST_ITEMS_PAGE_SIZE),
            }
            if page_token:
                params["pageToken"] = page_token
            response = self._request_json("playlistItems", params)
            for item in response.get("items", []):
                video = _playlist_item_to_feed_video(item)
                if video is not None:
                    videos.append(video)
                if len(videos) >= max_items:
                    break
            page_token = str(response.get("nextPageToken", "") or "").strip() or None
            if page_token is None:
                break
            if len(videos) >= max_items:
                truncated = True
        if truncated:
            LOGGER.warning(
                "youtube_api_playlist_truncated playlist_id=%s max_items=%s title=%r",
                playlist_id,
                max_items,
                title,
            )
        LOGGER.info(
            "youtube_api_playlist_fetch_succeeded playlist_id=%s video_count=%s truncated=%s title=%r",
            playlist_id,
            len(videos),
            truncated,
            title,
        )
        return title, videos

    def _playlist_resource(self, playlist_id: str) -> dict[str, object]:
        response = self._request_json(
            "playlists",
            {
                "part": "snippet,status",
                "id": playlist_id,
            },
        )
        items = response.get("items", [])
        resource = items[0] if isinstance(items, list) and items else None
        if not isinstance(resource, dict):
            LOGGER.warning("youtube_api_playlist_not_found playlist_id=%s", playlist_id)
            raise YouTubeChannelError(
                f"Playlist {playlist_id} is private, deleted, or does not exist. "
                "Set the playlist to Unlisted or Public so it can be read without OAuth."
            )
        return resource

    def _fetch_uploads(
        self, resource: dict[str, object], *, channel_id: str
    ) -> tuple[str, list[ChannelFeedVideo]]:
        snippet = resource.get("snippet")
        content_details = resource.get("contentDetails")
        if not isinstance(snippet, dict) or not isinstance(content_details, dict):
            raise YouTubeChannelError(f"YouTube API returned incomplete channel data for {channel_id}")
        related_playlists = content_details.get("relatedPlaylists")
        if not isinstance(related_playlists, dict):
            raise YouTubeChannelError(f"YouTube API returned no uploads playlist for {channel_id}")
        uploads_playlist_id = str(related_playlists.get("uploads", "")).strip()
        if not uploads_playlist_id:
            raise YouTubeChannelError(f"YouTube API returned no uploads playlist for {channel_id}")

        response = self._request_json(
            "playlistItems",
            {
                "part": "snippet,contentDetails",
                "playlistId": uploads_playlist_id,
                "maxResults": "50",
            },
        )
        videos: list[ChannelFeedVideo] = []
        channel_title = str(snippet.get("title", "")).strip() or channel_id
        for item in response.get("items", []):
            if not isinstance(item, dict):
                continue
            item_snippet = item.get("snippet")
            item_content_details = item.get("contentDetails")
            if not isinstance(item_snippet, dict) or not isinstance(item_content_details, dict):
                continue
            video_id = str(item_content_details.get("videoId", "")).strip()
            if not video_id:
                continue
            title = str(item_snippet.get("title", "")).strip() or video_id
            published_at = _parse_video_datetime(
                str(
                    item_content_details.get("videoPublishedAt")
                    or item_snippet.get("publishedAt")
                    or ""
                )
            )
            videos.append(
                ChannelFeedVideo(
                    video_id=video_id,
                    title=title,
                    video_url=f"https://www.youtube.com/watch?v={video_id}",
                    published_at=published_at,
                    owner_channel_id=channel_id,
                    owner_channel_title=channel_title,
                )
            )
        LOGGER.info(
            "youtube_api_channel_fetch_succeeded channel_id=%s video_count=%s title=%r",
            channel_id,
            len(videos),
            channel_title,
        )
        return channel_title, videos

    def _request_json(self, resource: str, params: dict[str, str]) -> dict[str, object]:
        request_url = f"{YOUTUBE_DATA_API_BASE_URL}/{resource}?{urlencode({**params, 'key': self.api_key})}"
        try:
            with urlopen(request_url, timeout=10) as response:
                payload = json.loads(response.read())
        except HTTPError as exc:
            LOGGER.warning("youtube_api_request_failed resource=%s status=%s", resource, exc.code)
            raise YouTubeChannelError(f"YouTube API request failed for {resource}") from exc
        except (OSError, TypeError, ValueError) as exc:
            LOGGER.warning("youtube_api_request_failed resource=%s error=%s", resource, exc)
            raise YouTubeChannelError(f"Unable to fetch YouTube API resource {resource}") from exc
        if not isinstance(payload, dict):
            raise YouTubeChannelError(f"YouTube API returned invalid data for {resource}")
        return payload


def _playlist_item_to_feed_video(item: object) -> ChannelFeedVideo | None:
    if not isinstance(item, dict):
        return None
    snippet = item.get("snippet")
    content_details = item.get("contentDetails")
    if not isinstance(snippet, dict):
        return None
    if not isinstance(content_details, dict):
        content_details = {}
    resource_id = snippet.get("resourceId")
    video_id = ""
    if isinstance(resource_id, dict):
        video_id = str(resource_id.get("videoId", "")).strip()
    if not video_id:
        video_id = str(content_details.get("videoId", "")).strip()
    if not video_id:
        return None
    title = str(snippet.get("title", "")).strip()
    if title in {"Deleted video", "Private video"}:
        LOGGER.info("youtube_api_playlist_item_skipped video_id=%s title=%r", video_id, title)
        return None
    owner_channel_id = str(snippet.get("videoOwnerChannelId", "")).strip() or None
    owner_channel_title = str(snippet.get("videoOwnerChannelTitle", "")).strip() or None
    return ChannelFeedVideo(
        video_id=video_id,
        title=title or video_id,
        video_url=f"https://www.youtube.com/watch?v={video_id}",
        published_at=_parse_video_datetime(
            str(content_details.get("videoPublishedAt") or snippet.get("publishedAt") or "")
        ),
        owner_channel_id=owner_channel_id,
        owner_channel_title=owner_channel_title,
    )


def fetch_channel_feeds(
    channel_ids: list[str],
) -> dict[str, tuple[str, list[ChannelFeedVideo]]]:
    return YouTubeDataClient.from_environment().fetch_channel_feeds(channel_ids)


def fetch_channel_feed(channel_id: str) -> tuple[str, list[ChannelFeedVideo]]:
    return YouTubeDataClient.from_environment().fetch_channel_feed(channel_id)


def fetch_playlist_feed(
    playlist_id: str,
    *,
    max_items: int = DEFAULT_PLAYLIST_MAX_ITEMS,
) -> tuple[str, list[ChannelFeedVideo]]:
    return YouTubeDataClient.from_environment().fetch_playlist_feed(playlist_id, max_items=max_items)


def resolve_youtube_watch_target(reference: str) -> ResolvedWatchTarget:
    raw = reference.strip()
    LOGGER.info("youtube_watch_target_resolve_started raw_reference=%r", reference)
    if not raw:
        LOGGER.info("youtube_watch_target_resolve_failed reason=missing_reference raw_reference=%r", reference)
        raise YouTubeChannelError("Missing YouTube channel or playlist reference")

    playlist_id = _playlist_id_from_reference(raw)
    if playlist_id is not None:
        return _resolve_playlist_id(playlist_id, reference=reference)

    if _looks_like_channel_id(raw):
        return _resolve_channel_id(raw, reference=reference, via="direct_channel_id")

    url = _normalize_channel_reference(raw)
    parsed = urlparse(url)
    path = parsed.path.rstrip("/")
    if path.startswith("/channel/"):
        channel_id = path.split("/", 2)[2].strip()
        if not _looks_like_channel_id(channel_id):
            LOGGER.info(
                "youtube_watch_target_resolve_failed reason=unsupported_channel_path raw_reference=%r parsed_path=%r",
                reference,
                path,
            )
            raise YouTubeChannelError("Unsupported YouTube channel reference")
        return _resolve_channel_id(channel_id, reference=reference, via="canonical_channel_url")

    page_html = _fetch_text(url)
    match = CHANNEL_ID_PATTERN.search(page_html) or EXTERNAL_ID_PATTERN.search(page_html) or OG_URL_PATTERN.search(page_html)
    if match is None:
        LOGGER.info(
            "youtube_watch_target_resolve_failed reason=no_channel_id_in_page raw_reference=%r normalized_url=%s",
            reference,
            url,
        )
        raise YouTubeChannelError("Unable to resolve YouTube channel ID")
    channel_id = match.group(1)
    title = _extract_page_title(page_html) or channel_id
    LOGGER.info(
        "youtube_watch_target_resolve_succeeded raw_reference=%r source_type=%s source_id=%s via=page_parse title=%r",
        reference,
        SOURCE_CHANNEL,
        channel_id,
        title,
    )
    return ResolvedWatchTarget(
        source_type=SOURCE_CHANNEL,
        source_id=channel_id,
        title=title,
        canonical_url=f"https://www.youtube.com/channel/{channel_id}",
    )


def _resolve_playlist_id(playlist_id: str, *, reference: str) -> ResolvedWatchTarget:
    unsupported = UNSUPPORTED_PLAYLIST_IDS.get(playlist_id)
    if unsupported is not None:
        LOGGER.info(
            "youtube_watch_target_resolve_failed reason=unsupported_playlist raw_reference=%r playlist_id=%s",
            reference,
            playlist_id,
        )
        raise YouTubeChannelError(
            f"{unsupported} is not readable through the YouTube Data API. "
            "Use a normal playlist instead."
        )
    try:
        title, _ = fetch_playlist_feed(playlist_id, max_items=0)
    except YouTubeChannelError:
        LOGGER.info(
            "youtube_watch_target_resolve_failed reason=playlist_unreadable raw_reference=%r playlist_id=%s",
            reference,
            playlist_id,
        )
        raise
    LOGGER.info(
        "youtube_watch_target_resolve_succeeded raw_reference=%r source_type=%s source_id=%s via=data_api title=%r",
        reference,
        SOURCE_PLAYLIST,
        playlist_id,
        title,
    )
    return ResolvedWatchTarget(
        source_type=SOURCE_PLAYLIST,
        source_id=playlist_id,
        title=title,
        canonical_url=f"https://www.youtube.com/playlist?list={playlist_id}",
    )


def _playlist_id_from_reference(reference: str) -> str | None:
    if _looks_like_playlist_id(reference):
        return reference
    if not (reference.startswith("http://") or reference.startswith("https://")):
        return None
    parsed = urlparse(reference)
    host = parsed.netloc.lower().removeprefix("www.")
    if host not in {"youtube.com", "m.youtube.com", "music.youtube.com"}:
        return None
    candidates = parse_qs(parsed.query).get("list", [])
    for candidate in candidates:
        value = candidate.strip()
        if value:
            return value
    return None


def _looks_like_playlist_id(value: str) -> bool:
    return bool(re.fullmatch(r"(PL|UU|OL|FL)[\w-]{10,}", value))


def _normalize_channel_reference(reference: str) -> str:
    if reference.startswith("@"):
        return f"https://www.youtube.com/{reference}"
    if reference.startswith("http://") or reference.startswith("https://"):
        return reference
    raise YouTubeChannelError("Unsupported YouTube channel reference")


def _resolve_channel_id(channel_id: str, *, reference: str, via: str) -> ResolvedWatchTarget:
    canonical_url = f"https://www.youtube.com/channel/{channel_id}"
    try:
        title, _ = fetch_channel_feed(channel_id)
        resolution_via = via
    except YouTubeChannelError:
        page_html = _fetch_text(canonical_url)
        title = _extract_page_title(page_html) or channel_id
        resolution_via = f"{via}_page_fallback"
    LOGGER.info(
        "youtube_watch_target_resolve_succeeded raw_reference=%r source_type=%s source_id=%s via=%s title=%r",
        reference,
        SOURCE_CHANNEL,
        channel_id,
        resolution_via,
        title,
    )
    return ResolvedWatchTarget(
        source_type=SOURCE_CHANNEL,
        source_id=channel_id,
        title=title,
        canonical_url=canonical_url,
    )


def _fetch_text(url: str) -> str:
    try:
        with urlopen(url, timeout=10) as response:
            return response.read().decode("utf-8", errors="replace")
    except Exception as exc:
        raise YouTubeChannelError("Unable to fetch YouTube channel page") from exc


def _extract_page_title(page_html: str) -> str | None:
    meta_match = TITLE_META_PATTERN.search(page_html)
    if meta_match is not None:
        return html.unescape(meta_match.group(1)).strip() or None
    title_match = TITLE_TAG_PATTERN.search(page_html)
    if title_match is None:
        return None
    raw_title = html.unescape(title_match.group(1)).strip()
    return raw_title.removesuffix(" - YouTube").strip() or None


def _looks_like_channel_id(value: str) -> bool:
    return bool(re.fullmatch(r"UC[\w-]{20,}", value))


def _parse_video_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
