from __future__ import annotations

from app.external_links import ExternalDocumentLinkStore


def test_external_document_link_upsert_and_delete(database_url) -> None:
    store = ExternalDocumentLinkStore(database_url)

    saved = store.save(
        provider="obsidian",
        source_type="youtube_video",
        source_key="video-1",
        remote_id="Learning/Channel/One.md",
    )
    assert saved.remote_id == "Learning/Channel/One.md"
    assert store.get(
        provider="obsidian",
        source_type="youtube_video",
        source_key="video-1",
    ).remote_id == "Learning/Channel/One.md"

    updated = store.save(
        provider="obsidian",
        source_type="youtube_video",
        source_key="video-1",
        remote_id="Learning/Channel/Two.md",
    )
    assert updated.remote_id == "Learning/Channel/Two.md"

    store.delete(provider="obsidian", source_type="youtube_video", source_key="video-1")
    assert store.get(
        provider="obsidian",
        source_type="youtube_video",
        source_key="video-1",
    ) is None
