from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from app.metadata import VideoMetadataError, fetch_video_metadata
from app.transcript import fetch_transcript
from app.youtube_urls import parse_youtube_url

SOURCE_YOUTUBE_VIDEO = "youtube_url"
SOURCE_ARTICLE = "article"
YOUTUBE_GROUP_SOURCE_TYPE = "youtube_channel"


class SourceError(RuntimeError):
    """Raised when source content cannot be fetched."""


@dataclass(frozen=True)
class SourceIdentity:
    source_type: str
    source_key: str
    source_ref: str
    title: str
    group_key: str | None = None
    group_title: str | None = None


@dataclass(frozen=True)
class SourceContent:
    identity: SourceIdentity
    body: str


IdentityResolver = Callable[[str], SourceIdentity]
BodyFetcher = Callable[[SourceIdentity], str]


def resolve_youtube_source(source_url: str) -> SourceIdentity:
    parsed = parse_youtube_url(source_url)
    title = f"youtube-video-{parsed.video_id}"
    group_title: str | None = None
    try:
        metadata = fetch_video_metadata(parsed.canonical_url)
        title = metadata.title
        group_title = metadata.author_name
    except VideoMetadataError:
        pass
    return SourceIdentity(
        source_type=SOURCE_YOUTUBE_VIDEO,
        source_key=parsed.video_id,
        source_ref=parsed.canonical_url,
        title=title,
        group_title=group_title,
    )


def fetch_youtube_body(identity: SourceIdentity) -> str:
    return fetch_transcript(identity.source_key).text
