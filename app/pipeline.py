from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Protocol

from app.extractor import ExtractionError, ExtractionInput
from app.sources import (
    SOURCE_YOUTUBE_VIDEO,
    BodyFetcher,
    IdentityResolver,
    fetch_youtube_body,
    resolve_youtube_source,
)
from app.storage import OutputStore


def _prompt_hash(extra_prompt: str | None) -> str | None:
    if not extra_prompt:
        return None
    return hashlib.sha256(extra_prompt.encode("utf-8")).hexdigest()[:12]


class ExtractorProtocol(Protocol):
    async def render_markdown(self, payload: ExtractionInput) -> str: ...

    async def answer_question(
        self,
        *,
        title: str,
        url: str,
        source_text: str,
        question: str,
    ) -> str: ...


@dataclass(frozen=True)
class AnsweredSourceQuestion:
    learning_record_id: int | None
    source_type: str
    source_key: str
    title: str
    url: str
    markdown: str


@dataclass(frozen=True)
class ProcessedSource:
    learning_record_id: int
    source_type: str
    source_key: str
    title: str
    url: str
    filename: str
    markdown: str
    reused_existing: bool
    group_key: str | None = None
    group_title: str | None = None


class SourceProcessor:
    def __init__(
        self,
        *,
        store: OutputStore,
        extractor: ExtractorProtocol,
        resolve_identity: IdentityResolver = resolve_youtube_source,
        fetch_body: BodyFetcher = fetch_youtube_body,
    ) -> None:
        self.store = store
        self.extractor = extractor
        self.resolve_identity = resolve_identity
        self.fetch_body = fetch_body

    async def answer_source_question(
        self,
        *,
        source_type: str,
        source_key: str,
        question: str,
        requested_by: str,
    ) -> AnsweredSourceQuestion:
        existing = self.store.find_existing_learning_record(
            source_type=source_type,
            source_key=source_key,
            record_type="notes",
        )
        url = f"https://www.youtube.com/watch?v={source_key}"
        if existing is not None:
            title = existing.title
            url = existing.source_ref
        else:
            title = f"source-{source_key}"

        source_text = self.store.find_content_text(source_type=source_type, source_key=source_key)
        if source_text is None:
            identity = self.resolve_identity(url)
            source_text = self.fetch_body(identity)
            self.store.save_content(
                title=title,
                source_type=identity.source_type,
                source_key=identity.source_key,
                source_ref=identity.source_ref,
                body=source_text,
                requested_by=requested_by,
            )

        markdown = await self.extractor.answer_question(
            title=title,
            url=url,
            source_text=source_text,
            question=question,
        )
        return AnsweredSourceQuestion(
            learning_record_id=existing.id if existing is not None else None,
            source_type=source_type,
            source_key=source_key,
            title=title,
            url=url,
            markdown=markdown,
        )

    async def process_source(
        self,
        source_url: str,
        requested_by: str,
        extra_prompt: str | None = None,
        group_key: str | None = None,
        group_title: str | None = None,
        source_type: str = SOURCE_YOUTUBE_VIDEO,
    ) -> ProcessedSource:
        prompt_hash = _prompt_hash(extra_prompt)
        record_type = "notes" if prompt_hash is None else f"notes:prompt:{prompt_hash}"
        filename_suffix = None if prompt_hash is None else f"prompt-{prompt_hash}"

        identity = self.resolve_identity(source_url)
        source_type = identity.source_type
        source_key = identity.source_key
        effective_group_key = identity.group_key or group_key
        effective_group_title = identity.group_title or group_title

        existing = self.store.find_existing_learning_record(
            source_type=source_type,
            source_key=source_key,
            record_type=record_type,
        )
        if existing is not None:
            return ProcessedSource(
                learning_record_id=existing.id,
                source_type=source_type,
                source_key=source_key,
                title=existing.title,
                url=identity.source_ref,
                filename=existing.filename,
                markdown=existing.markdown,
                reused_existing=True,
                group_key=effective_group_key,
                group_title=effective_group_title,
            )

        body = self.fetch_body(identity)
        self.store.save_content(
            title=identity.title,
            source_type=source_type,
            source_key=source_key,
            source_ref=identity.source_ref,
            body=body,
            requested_by=requested_by,
        )
        try:
            markdown = await self.extractor.render_markdown(
                ExtractionInput(
                    title=identity.title,
                    url=identity.source_ref,
                    text=body,
                    extra_prompt=extra_prompt,
                )
            )
        except ExtractionError:
            self.store.save_content_debug(
                title=identity.title,
                source_type=source_type,
                source_key=source_key,
                body=body,
            )
            raise
        stored = self.store.save_markdown(
            title=identity.title,
            source_type=source_type,
            source_key=source_key,
            source_ref=identity.source_ref,
            markdown=markdown,
            requested_by=requested_by,
            record_type=record_type,
            filename_suffix=filename_suffix,
        )
        return ProcessedSource(
            learning_record_id=stored.learning_record_id,
            source_type=source_type,
            source_key=source_key,
            title=identity.title,
            url=identity.source_ref,
            filename=stored.filename,
            markdown=stored.markdown,
            reused_existing=stored.reused_existing,
            group_key=effective_group_key,
            group_title=effective_group_title,
        )
