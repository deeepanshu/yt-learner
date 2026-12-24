from __future__ import annotations

import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

from app.obsidian import (
    ObsidianClient,
    ObsidianError,
    encode_vault_path,
    sanitize_filename,
    slugify_tag,
)
from app.pipeline import ProcessedSource


class FakeObsidian:
    def __init__(self) -> None:
        self.files: dict[str, str] = {}
        self.requests: list[tuple[str, str, str | None]] = []
        self.delete_status = 204
        self.server: HTTPServer | None = None
        self.thread: threading.Thread | None = None

    def __enter__(self) -> "FakeObsidian":
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _decode_vault_path(self) -> tuple[str, str]:
                parsed = urllib.parse.urlsplit(self.path)
                rel = parsed.path.removeprefix("/vault/")
                decoded = "/".join(urllib.parse.unquote(seg) for seg in rel.split("/") if seg)
                return decoded, parsed.query

            def do_GET(self) -> None:
                path, query = self._decode_vault_path()
                outer.requests.append(("GET", self.path, query or None))
                content = outer.files.get(path)
                if content is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                encoded = content.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/markdown")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def do_PUT(self) -> None:
                path, query = self._decode_vault_path()
                outer.requests.append(("PUT", self.path, self.headers.get("Authorization")))
                length = int(self.headers.get("Content-Length", "0"))
                outer.files[path] = self.rfile.read(length).decode("utf-8")
                self.send_response(204)
                self.end_headers()

            def do_DELETE(self) -> None:
                path, query = self._decode_vault_path()
                outer.requests.append(("DELETE", self.path, query or None))
                if outer.delete_status in (200, 204):
                    outer.files.pop(path, None)
                self.send_response(outer.delete_status)
                self.end_headers()

            def log_message(self, format: str, *args) -> None:
                return

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        assert self.server is not None
        self.server.shutdown()
        self.server.server_close()
        if self.thread is not None:
            self.thread.join(timeout=2)

    @property
    def url(self) -> str:
        assert self.server is not None
        host, port = self.server.server_address
        return f"http://{host}:{port}"


class FakeLinkStore:
    def __init__(self) -> None:
        self.links: dict[tuple[str, str, str], str] = {}

    def get(self, *, provider: str, source_type: str, source_key: str):
        remote_id = self.links.get((provider, source_type, source_key))
        if remote_id is None:
            return None
        return type("Link", (), {"remote_id": remote_id})()

    def save(self, *, provider: str, source_type: str, source_key: str, remote_id: str):
        self.links[(provider, source_type, source_key)] = remote_id

    def delete(self, *, provider: str, source_type: str, source_key: str) -> None:
        self.links.pop((provider, source_type, source_key), None)


def make_client(
    fake: FakeObsidian,
    link_store: FakeLinkStore | None = None,
    root_folder: str = "Learning",
) -> ObsidianClient:
    return ObsidianClient(
        base_url=fake.url,
        token="secret",
        link_store=link_store or FakeLinkStore(),
        root_folder=root_folder,
    )


def source(
    *,
    title: str = "Should You Rewrite Your Entire Codebase Every Week?",
    markdown: str = "# Learned",
    group_title: str | None = "Boundary",
    source_type: str = "youtube_url",
    url: str = "https://www.youtube.com/watch?v=abc123xyz89",
    extra_tags: tuple[str, ...] = (),
) -> ProcessedSource:
    return ProcessedSource(
        learning_record_id=1,
        source_type=source_type,
        source_key="abc123xyz89",
        title=title,
        url=url,
        filename="demo.md",
        markdown=markdown,
        reused_existing=False,
        group_title=group_title,
        extra_tags=extra_tags,
    )


def test_sanitize_filename_and_url_encoding() -> None:
    assert sanitize_filename('Why? A: B* "C" <D> | E / F \\ G...') == "Why A B C D E F G"
    assert sanitize_filename("??? / \\") == "Untitled"
    encoded = encode_vault_path("Learning/AI, Data — Stuff/Hello World.md")
    assert encoded == "Learning/AI%2C%20Data%20%E2%80%94%20Stuff/Hello%20World.md"


def test_slugify_tag() -> None:
    assert slugify_tag("#Playlist / AI & Agents!") == "playlist/ai-agents"
    assert slugify_tag("learning") == "learning"


def test_publish_source_notes_writes_frontmatter_and_cleans_body() -> None:
    links = FakeLinkStore()
    with FakeObsidian() as fake:
        published = make_client(fake, links).publish_source_notes(
            source(
                markdown=(
                    "# Should You Rewrite Your Entire Codebase Every Week?\n\n"
                    "Source: https://www.youtube.com/watch?v=abc123xyz89\n"
                    "Processed: 2026-11-15T03:30:12.894889+00:00\n\n"
                    "## Learned\n\nSome notes."
                ),
                extra_tags=("playlist/ai",),
            )
        )

    expected_path = "Learning/Boundary/Should You Rewrite Your Entire Codebase Every Week.md"
    assert published.note_id == expected_path
    assert published.url is None
    assert expected_path in fake.files
    content = fake.files[expected_path]
    assert content.endswith("\n") and not content.endswith("\n\n")
    assert 'title: "Should You Rewrite Your Entire Codebase Every Week?"' in content
    assert "type: youtube_video" in content
    assert 'collection: "Learning"' in content
    assert 'parent: "Boundary"' in content
    assert 'breadcrumb: "Learning › Boundary"' in content
    assert 'url: "https://www.youtube.com/watch?v=abc123xyz89"' in content
    assert "  - learning\n  - youtube\n  - playlist/ai" in content
    assert "source_key:" not in content
    assert "status:" not in content
    assert "[Watch on YouTube](https://www.youtube.com/watch?v=abc123xyz89)" not in content
    assert "# Should You Rewrite Your Entire Codebase Every Week?" not in content
    assert "Source: https://www.youtube.com/watch?v=abc123xyz89" not in content
    assert "Processed: 2026-11-15T03:30:12.894889+00:00" not in content
    assert "## Learned\n\nSome notes." in content
    assert (
        links.get(
            provider="obsidian",
            source_type="youtube_video",
            source_key="abc123xyz89",
        ).remote_id
        == expected_path
    )
    assert any(method == "PUT" and auth == "Bearer secret" for method, _p, auth in fake.requests)


def test_publish_source_notes_without_group_title() -> None:
    with FakeObsidian() as fake:
        published = make_client(fake).publish_source_notes(source(title="Standalone", group_title=None))

    assert published.note_id == "Learning/Standalone.md"
    content = fake.files["Learning/Standalone.md"]
    assert "parent:" not in content
    assert 'breadcrumb: "Learning"' in content


def test_publish_source_notes_preserves_created_at_and_handles_rename() -> None:
    links = FakeLinkStore()
    old_path = "Learning/Old Channel/Old Title.md"
    new_path = "Learning/New Channel/New — Title, Here.md"
    links.save(
        provider="obsidian",
        source_type="youtube_video",
        source_key="abc123xyz89",
        remote_id=old_path,
    )
    with FakeObsidian() as fake:
        fake.files[old_path] = (
            "---\n"
            'title: "Old Title"\n'
            "created_at: 2026-01-15\n"
            "updated_at: 2026-01-15\n"
            "---\n\nold body\n"
        )
        published = make_client(fake, links).publish_source_notes(
            source(title="New — Title, Here", group_title="New Channel", markdown="## Updated")
        )

    assert published.note_id == new_path
    assert old_path not in fake.files
    assert new_path in fake.files
    assert "created_at: 2026-01-15" in fake.files[new_path]
    assert (
        links.get(
            provider="obsidian",
            source_type="youtube_video",
            source_key="abc123xyz89",
        ).remote_id
        == new_path
    )
    delete_reqs = [req for req in fake.requests if req[0] == "DELETE"]
    assert len(delete_reqs) == 1
    assert delete_reqs[0][2] == "permanent=true"


def test_publish_source_notes_rename_ignores_delete_failure() -> None:
    links = FakeLinkStore()
    old_path = "Learning/Boundary/Old.md"
    links.save(
        provider="obsidian",
        source_type="youtube_video",
        source_key="abc123xyz89",
        remote_id=old_path,
    )
    with FakeObsidian() as fake:
        fake.files[old_path] = "old"
        fake.delete_status = 500
        published = make_client(fake, links).publish_source_notes(source(title="New"))

    assert published.note_id == "Learning/Boundary/New.md"
    assert "Learning/Boundary/New.md" in fake.files


def test_obsidian_error_is_raised_for_api_error() -> None:
    client = ObsidianClient(
        base_url="http://127.0.0.1:1",
        token="secret",
        link_store=FakeLinkStore(),
    )
    try:
        client.publish_source_notes(source())
    except ObsidianError as exc:
        assert "failed" in str(exc)
    else:
        raise AssertionError("expected ObsidianError")


def test_article_source_keeps_its_own_link_type_and_tags() -> None:
    links = FakeLinkStore()
    with FakeObsidian() as fake:
        published = make_client(fake, links).publish_source_notes(
            source(
                title="A Post",
                markdown="# A Post\n\n## Body",
                source_type="article",
                group_title="Example Blog",
                url="https://example.com/post-1",
            )
        )

    assert published.note_id == "Learning/Example Blog/A Post.md"
    content = fake.files[published.note_id]
    assert "type: article" in content
    assert "  - learning\n  - article" in content
    assert "[Open source](https://example.com/post-1)" not in content
    assert links.get(provider="obsidian", source_type="article", source_key="abc123xyz89") is not None
    assert (
        links.get(provider="obsidian", source_type="youtube_video", source_key="abc123xyz89") is None
    )
