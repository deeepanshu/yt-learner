from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from app.outline import OutlineClient, OutlineError
from app.pipeline import ProcessedSource


class FakeOutline:
    def __init__(self) -> None:
        self.documents: dict[str, dict[str, object]] = {}
        self.forwarded_proto_values: list[str | None] = []
        self.next_id = 1
        self.server: HTTPServer | None = None

    def __enter__(self) -> "FakeOutline":
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                outer.forwarded_proto_values.append(self.headers.get("X-Forwarded-Proto"))
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                if self.path == "/api/collections.list":
                    self._send(200, {"ok": True, "data": [{"id": "collection-uuid", "urlId": "FuBlx35cfL"}]})
                    return
                if self.path == "/api/documents.search":
                    query = body["query"]
                    matches = [
                        {"document": document}
                        for document in outer.documents.values()
                        if query in str(document["text"])
                    ]
                    self._send(200, {"ok": True, "data": matches})
                    return
                if self.path == "/api/documents.create":
                    document_id = f"document-{outer.next_id}"
                    outer.next_id += 1
                    document = {
                        "id": document_id,
                        "urlId": f"url-{outer.next_id}",
                        **body,
                    }
                    outer.documents[document_id] = document
                    self._send(200, {"ok": True, "data": document})
                    return
                if self.path == "/api/documents.update":
                    document = outer.documents[body["id"]]
                    document.update({key: value for key, value in body.items() if key != "id"})
                    self._send(200, {"ok": True, "data": document})
                    return
                self._send(404, {"ok": False, "error": "not found"})

            def log_message(self, format: str, *args) -> None:
                return

            def _send(self, status: int, payload: dict[str, object]) -> None:
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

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


def make_client(fake: FakeOutline, link_store: FakeLinkStore | None = None) -> OutlineClient:
    return OutlineClient(
        base_url=fake.url,
        token="secret",
        collection_id="FuBlx35cfL",
        link_store=link_store or FakeLinkStore(),
        ui_url="https://outline.example",
    )

def source(title: str = "Demo", markdown: str = "# Learned") -> ProcessedSource:
    return ProcessedSource(
        learning_record_id=1,
        source_type="youtube_url",
        source_key="abc123xyz89",
        title=title,
        url="https://www.youtube.com/watch?v=abc123xyz89",
        filename="demo.md",
        markdown=markdown,
        reused_existing=False,
        group_title="AI Engineer",
    )

def test_find_document_ignores_full_text_search_false_positive() -> None:
    client = OutlineClient(
        base_url="http://outline.example",
        token="secret",
        collection_id="collection",
        link_store=FakeLinkStore(),
    )

    def fake_request(method: str, body: dict[str, object]) -> dict[str, object]:
        assert method == "documents.search"
        return {
            "ok": True,
            "data": [
                {"document": {"id": "wrong", "text": "A video mentioning AI Engineer"}},
                {"document": {"id": "right", "text": "<!-- yt-learner-channel:AI Engineer -->"}},
            ],
        }

    client._request = fake_request

    assert client._find_document("<!-- yt-learner-channel:AI Engineer -->", "collection") == "right"


def test_publish_source_notes_creates_group_and_document() -> None:
    with FakeOutline() as fake:
        published = make_client(fake).publish_source_notes(
            source(
                markdown=(
                    "# Demo\n\n"
                    "Source: https://www.youtube.com/watch?v=abc123xyz89\n"
                    "Processed: 2026-11-15T03:30:12.894889+00:00\n\n"
                    "## Learned"
                )
            )
        )

    assert published.note_id == "document-2"
    assert published.url == "https://outline.example/doc/url-3"
    channel = fake.documents["document-1"]
    note = fake.documents["document-2"]
    assert channel["title"] == "AI Engineer"
    assert note["title"] == "Demo"
    assert note["collectionId"] == "collection-uuid"
    assert note["parentDocumentId"] == "document-1"
    assert "# Demo" not in note["text"]
    assert "## Learned" in note["text"]
    assert "Source: https://www.youtube.com/watch?v=abc123xyz89" not in note["text"]
    assert "Processed: 2026-11-15T03:30:12.894889+00:00" not in note["text"]
    assert fake.forwarded_proto_values == ["https", "https", "https", "https", "https"]


def test_publish_source_notes_updates_existing_document() -> None:
    with FakeOutline() as fake:
        client = make_client(fake)
        first = client.publish_source_notes(source())
        second = client.publish_source_notes(source(title="New title", markdown="# New"))

    assert first.note_id == second.note_id == "document-2"
    assert fake.documents["document-2"]["title"] == "New title"
    assert "# New" in fake.documents["document-2"]["text"]


def test_publish_uses_persisted_link_without_search() -> None:
    links = FakeLinkStore()
    with FakeOutline() as fake:
        first = make_client(fake, links).publish_source_notes(source())
        second = make_client(fake, links).publish_source_notes(source(title="Updated"))

    assert first.note_id == second.note_id == "document-2"
    assert len(fake.documents) == 2


def test_outline_error_is_raised_for_api_error() -> None:
    client = OutlineClient(
        base_url="http://127.0.0.1:1",
        token="secret",
        collection_id="FuBlx35cfL",
        link_store=FakeLinkStore(),
    )
    try:
        client.publish_source_notes(source())
    except OutlineError as exc:
        assert "failed" in str(exc)
    else:
        raise AssertionError("expected OutlineError")


def test_article_source_groups_under_its_site_and_keeps_its_own_link_type() -> None:
    links = FakeLinkStore()
    with FakeOutline() as fake:
        result = source(title="A Post", markdown="# A Post\n\n## Body")
        result = type(result)(
            learning_record_id=result.learning_record_id,
            source_type="article",
            source_key=result.source_key,
            title=result.title,
            url="https://example.com/post-1",
            filename="post.md",
            markdown=result.markdown,
            reused_existing=False,
            group_key="example.com",
            group_title="Example Blog",
        )

        published = make_client(fake, links).publish_source_notes(result)

    assert published.note_id == "document-2"
    assert fake.documents["document-1"]["title"] == "Example Blog"
    assert fake.documents["document-2"]["parentDocumentId"] == "document-1"
    assert "https://example.com/post-1" in fake.documents["document-2"]["text"]
    assert links.get(
        provider="outline", source_type="article", source_key="abc123xyz89"
    ) is not None
    assert links.get(
        provider="outline", source_type="youtube_video", source_key="abc123xyz89"
    ) is None
