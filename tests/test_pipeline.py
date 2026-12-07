from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from app.extractor import ExtractionError
from app.pipeline import SourceProcessor
from app.sources import SOURCE_YOUTUBE_VIDEO, SourceIdentity
from app.storage import OutputStore


def youtube_identity(
    title: str = "Real Video Title",
    source_key: str = "abc123xyz",
    group_title: str | None = "AI Engineer",
) -> SourceIdentity:
    return SourceIdentity(
        source_type=SOURCE_YOUTUBE_VIDEO,
        source_key=source_key,
        source_ref=f"https://www.youtube.com/watch?v={source_key}",
        title=title,
        group_title=group_title,
    )


@dataclass
class StubExtractor:
    last_title: str | None = None

    async def render_markdown(self, payload) -> str:
        self.last_title = payload.title
        return f"# {payload.title}\n\nSource: {payload.url}\n"


@dataclass
class FailingExtractor:
    async def render_markdown(self, payload) -> str:
        raise ExtractionError("boom")


def test_process_source_uses_fetched_title(database_url) -> None:
    extractor = StubExtractor()
    processor = SourceProcessor(
        store=OutputStore(database_url),
        extractor=extractor,
        resolve_identity=lambda url: youtube_identity(),
        fetch_body=lambda identity: "hello",
    )

    result = run_async(
        processor.process_source("https://www.youtube.com/watch?v=abc123xyz", requested_by="user-1")
    )

    assert result.title == "Real Video Title"
    assert result.group_title == "AI Engineer"
    assert result.source_type == SOURCE_YOUTUBE_VIDEO
    assert result.source_key == "abc123xyz"
    assert extractor.last_title == "Real Video Title"
    assert result.filename.endswith("__real-video-title__abc123xyz.md")
    assert result.markdown.startswith("# Real Video Title")


def test_process_source_reuses_existing_markdown_title(database_url) -> None:
    store = OutputStore(database_url)
    store.save_markdown(
        title="Existing Human Title",
        source_type=SOURCE_YOUTUBE_VIDEO,
        source_key="abc123xyz",
        source_ref="https://www.youtube.com/watch?v=abc123xyz",
        markdown="# Existing Human Title\n\nBody\n",
        requested_by="user-1",
        processed_at=datetime(2026, 5, 17, tzinfo=timezone.utc),
    )

    processor = SourceProcessor(
        store=store,
        extractor=StubExtractor(),
        resolve_identity=lambda url: youtube_identity(title="Ignored Title"),
        fetch_body=lambda identity: "hello",
    )

    result = run_async(
        processor.process_source(
            "https://www.youtube.com/watch?v=abc123xyz",
            requested_by="user-1",
        )
    )

    assert result.reused_existing is True
    assert result.title == "Existing Human Title"
    assert result.markdown == "# Existing Human Title\n\nBody\n"
    assert result.filename == "2026-05-17__existing-human-title__abc123xyz.md"


def test_process_source_saves_debug_on_extraction_failure(database_url) -> None:
    store = OutputStore(database_url)
    processor = SourceProcessor(
        store=store,
        extractor=FailingExtractor(),
        resolve_identity=lambda url: youtube_identity(title="Debug Title"),
        fetch_body=lambda identity: "line one\nline two",
    )

    try:
        run_async(
            processor.process_source("https://www.youtube.com/watch?v=abc123xyz", requested_by="user-1")
        )
    except ExtractionError:
        pass
    else:
        raise AssertionError("Expected ExtractionError")

    debug = store.get_latest_debug_artifact(source_type="youtube_url", source_key="abc123xyz")
    assert debug is not None
    assert debug.body == "line one\nline two"


def run_async(awaitable):
    import asyncio

    return asyncio.run(awaitable)


def test_existing_note_skips_body_fetch(database_url) -> None:
    store = OutputStore(database_url)
    store.save_markdown(
        title="Known",
        source_type=SOURCE_YOUTUBE_VIDEO,
        source_key="abc123xyz",
        source_ref="https://www.youtube.com/watch?v=abc123xyz",
        markdown="# Known",
        requested_by="user-1",
    )
    fetched: list[str] = []

    def explode(identity):
        fetched.append(identity.source_key)
        raise AssertionError("body must not be fetched when the note exists")

    processor = SourceProcessor(
        store=store,
        extractor=StubExtractor(),
        resolve_identity=lambda url: youtube_identity(title="Known"),
        fetch_body=explode,
    )

    result = run_async(
        processor.process_source("https://www.youtube.com/watch?v=abc123xyz", requested_by="user-1")
    )

    assert result.reused_existing is True
    assert fetched == []


def test_article_source_uses_identity_group(database_url) -> None:
    processor = SourceProcessor(
        store=OutputStore(database_url),
        extractor=StubExtractor(),
        resolve_identity=lambda url: SourceIdentity(
            source_type="article",
            source_key="post-1",
            source_ref=url,
            title="A Post",
            group_key="example.com",
            group_title="Example Blog",
        ),
        fetch_body=lambda identity: "article body",
    )

    result = run_async(processor.process_source("https://example.com/post-1", requested_by="user-1"))

    assert result.source_type == "article"
    assert result.source_key == "post-1"
    assert result.group_key == "example.com"
    assert result.group_title == "Example Blog"
    assert result.filename.endswith("__a-post__post-1.md")


def test_scheduler_group_override_wins_over_identity_group(database_url) -> None:
    processor = SourceProcessor(
        store=OutputStore(database_url),
        extractor=StubExtractor(),
        resolve_identity=lambda url: youtube_identity(group_title=None),
        fetch_body=lambda identity: "hello",
    )

    result = run_async(
        processor.process_source(
            "https://www.youtube.com/watch?v=abc123xyz",
            requested_by="user-1",
            group_key="UCowner0000000000000000",
            group_title="Owner Channel",
        )
    )

    assert result.group_key == "UCowner0000000000000000"
    assert result.group_title == "Owner Channel"
