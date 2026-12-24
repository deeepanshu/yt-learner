from __future__ import annotations

import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

from app.external_links import (
    OBSIDIAN_PROVIDER,
    YOUTUBE_VIDEO_SOURCE,
    ExternalDocumentLinkStore,
)
from app.pipeline import ProcessedSource
from app.sources import SOURCE_YOUTUBE_VIDEO

LOGGER = logging.getLogger(__name__)

MAX_DOCUMENT_TITLE_CHARS = 100
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_UNSAFE_PATH_CHARS_RE = re.compile(r'[:*"<>|/\\]')
_WHITESPACE_RE = re.compile(r"\s+")
_NON_SLUG_RE = re.compile(r"[^a-z0-9]+")
_CREATED_AT_RE = re.compile(r"^created_at:\s*(\d{4}-\d{2}-\d{2})\s*$", re.MULTILINE)


class ObsidianError(Exception):
    pass


@dataclass(frozen=True)
class PublishedNote:
    note_id: str
    url: str | None


class NotePublisher(Protocol):
    def publish_source_notes(self, result: ProcessedSource) -> PublishedNote: ...


class DocumentLinkStore(Protocol):
    def get(self, *, provider: str, source_type: str, source_key: str): ...

    def save(self, *, provider: str, source_type: str, source_key: str, remote_id: str): ...

    def delete(self, *, provider: str, source_type: str, source_key: str) -> None: ...


def format_document_title(title: str) -> str:
    cleaned = " ".join(title.split()) or "Untitled source"
    if len(cleaned) <= MAX_DOCUMENT_TITLE_CHARS:
        return cleaned
    return cleaned[: MAX_DOCUMENT_TITLE_CHARS - 3].rstrip() + "..."


def sanitize_filename(name: str) -> str:
    cleaned = _CONTROL_CHARS_RE.sub("", name)
    cleaned = cleaned.replace("?", "")
    cleaned = _UNSAFE_PATH_CHARS_RE.sub(" ", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    cleaned = cleaned.rstrip(". ")
    return cleaned or "Untitled"


def slugify_tag(value: str) -> str:
    parts = [part.strip() for part in value.lstrip("#").split("/") if part.strip()]
    slug_parts: list[str] = []
    for part in parts:
        slug = _NON_SLUG_RE.sub("-", part.lower()).strip("-")
        if slug:
            slug_parts.append(slug)
    return "/".join(slug_parts)


def encode_vault_path(path: str) -> str:
    segments = [segment for segment in path.split("/") if segment]
    return "/".join(urllib.parse.quote(segment, safe="") for segment in segments)


def _yaml_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ")
    return f'"{escaped}"'


def _today_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _link_source_type(source_type: str) -> str:
    """Keep the persisted link namespace stable for YouTube rows."""
    if source_type == SOURCE_YOUTUBE_VIDEO:
        return YOUTUBE_VIDEO_SOURCE
    return source_type


def _note_type(source_type: str) -> str:
    if source_type == SOURCE_YOUTUBE_VIDEO:
        return "youtube_video"
    if source_type == "article":
        return "article"
    if source_type == "note":
        return "note"
    return slugify_tag(source_type) or "note"


def _default_tags(source_type: str, extra_tags: tuple[str, ...] = ()) -> list[str]:
    tags: list[str] = ["learning"]
    if source_type == SOURCE_YOUTUBE_VIDEO:
        tags.append("youtube")
    else:
        slug = slugify_tag(source_type)
        if slug and slug != "learning":
            tags.append(slug)
    for raw_tag in extra_tags:
        slug = slugify_tag(raw_tag)
        if slug and slug not in tags:
            tags.append(slug)
    return tags


def _source_text(result: ProcessedSource) -> str:
    markdown = _remove_duplicate_title_heading(result.markdown, result.title)
    markdown = _remove_generated_metadata(markdown, result.url)
    label = "Watch on YouTube" if result.source_type == SOURCE_YOUTUBE_VIDEO else "Open source"
    return f"[{label}]({result.url})\n\n{markdown}"


def _remove_generated_metadata(markdown: str, source_url: str) -> str:
    lines = markdown.lstrip("\n").splitlines()
    if lines and lines[0].strip() == f"Source: {source_url}":
        lines.pop(0)
    if lines and lines[0].strip().startswith("Processed: "):
        lines.pop(0)
    while lines and not lines[0].strip():
        lines.pop(0)
    return "\n".join(lines).rstrip()


def _remove_duplicate_title_heading(markdown: str, title: str) -> str:
    body = markdown.lstrip("\n")
    first_line, _separator, remainder = body.partition("\n")
    normalized_heading = " ".join(first_line.removeprefix("# ").split())
    normalized_title = " ".join(title.split())
    if first_line.startswith("# ") and normalized_heading == normalized_title:
        return remainder.lstrip("\n").rstrip()
    return markdown.rstrip()


def _extract_created_at(markdown: str) -> str | None:
    if not markdown.startswith("---\n"):
        return None
    end = markdown.find("\n---", 4)
    if end == -1:
        return None
    frontmatter = markdown[4:end]
    match = _CREATED_AT_RE.search(frontmatter)
    return match.group(1) if match else None


def render_frontmatter(
    *,
    title: str,
    note_type: str,
    collection: str,
    parent: str | None,
    url: str | None,
    tags: list[str],
    created_at: str,
    updated_at: str,
) -> str:
    breadcrumb = f"{collection} › {parent}" if parent else collection
    lines = [
        "---",
        f"title: {_yaml_quote(title)}",
        f"type: {note_type}",
        f"collection: {_yaml_quote(collection)}",
    ]
    if parent:
        lines.append(f"parent: {_yaml_quote(parent)}")
    lines.append(f"breadcrumb: {_yaml_quote(breadcrumb)}")
    if url:
        lines.append(f"url: {_yaml_quote(url)}")
    lines.append("tags:")
    for tag in tags:
        lines.append(f"  - {tag}")
    lines.append(f"created_at: {created_at}")
    lines.append(f"updated_at: {updated_at}")
    lines.append("---")
    return "\n".join(lines)


class ObsidianClient:
    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        link_store: DocumentLinkStore,
        root_folder: str = "Learning",
        timeout_seconds: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.link_store = link_store
        self.root_folder = root_folder.strip().strip("/") or "Learning"
        self.timeout_seconds = timeout_seconds

    def build_vault_path(self, *, title: str, group_title: str | None) -> str:
        safe_title = sanitize_filename(title)
        cleaned_group = " ".join((group_title or "").split())
        if cleaned_group:
            safe_group = sanitize_filename(cleaned_group)
            return f"{self.root_folder}/{safe_group}/{safe_title}.md"
        return f"{self.root_folder}/{safe_title}.md"

    def publish_source_notes(self, result: ProcessedSource) -> PublishedNote:
        title = format_document_title(result.title)
        cleaned_group = " ".join((result.group_title or "").split()) or None
        new_path = self.build_vault_path(title=title, group_title=cleaned_group)
        link_source_type = _link_source_type(result.source_type)

        link = self.link_store.get(
            provider=OBSIDIAN_PROVIDER,
            source_type=link_source_type,
            source_key=result.source_key,
        )
        existing_path = link.remote_id if link is not None else None

        today = _today_iso()
        created_at = self._existing_created_at(existing_path) if existing_path else None
        if created_at is None:
            created_at = today

        frontmatter = render_frontmatter(
            title=title,
            note_type=_note_type(result.source_type),
            collection=self.root_folder,
            parent=cleaned_group,
            url=result.url,
            tags=_default_tags(result.source_type, result.extra_tags),
            created_at=created_at,
            updated_at=today,
        )
        body = _source_text(result).rstrip()
        content = f"{frontmatter}\n\n{body}\n"

        self._put_note(new_path, content)

        if existing_path != new_path:
            self.link_store.save(
                provider=OBSIDIAN_PROVIDER,
                source_type=link_source_type,
                source_key=result.source_key,
                remote_id=new_path,
            )

        if existing_path is not None and existing_path != new_path:
            self._delete_old_note(existing_path)

        return PublishedNote(note_id=new_path, url=None)

    def _existing_created_at(self, vault_path: str) -> str | None:
        encoded = encode_vault_path(vault_path)
        request = urllib.request.Request(
            f"{self.base_url}/vault/{encoded}",
            headers={"Authorization": f"Bearer {self.token}"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                if int(response.status) != 200:
                    return None
                raw = response.read().decode("utf-8", errors="replace")
        except (urllib.error.HTTPError, urllib.error.URLError, OSError):
            return None
        return _extract_created_at(raw)

    def _put_note(self, vault_path: str, content: str) -> None:
        encoded = encode_vault_path(vault_path)
        request = urllib.request.Request(
            f"{self.base_url}/vault/{encoded}",
            data=content.encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "text/markdown",
            },
            method="PUT",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                status = int(response.status)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise ObsidianError(
                f"Obsidian API PUT {vault_path} failed: {exc.code} {detail}"
            ) from exc
        except urllib.error.URLError as exc:
            raise ObsidianError(
                f"Obsidian API PUT {vault_path} failed: {exc.reason}"
            ) from exc
        if status not in (200, 204):
            raise ObsidianError(f"Obsidian API PUT {vault_path} returned {status}")

    def _delete_old_note(self, vault_path: str) -> None:
        encoded = encode_vault_path(vault_path)
        request = urllib.request.Request(
            f"{self.base_url}/vault/{encoded}?permanent=true",
            headers={"Authorization": f"Bearer {self.token}"},
            method="DELETE",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                status = int(response.status)
                if status not in (200, 204, 404):
                    LOGGER.warning(
                        "Failed to delete renamed Obsidian note %s: status=%s",
                        vault_path,
                        status,
                    )
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                LOGGER.warning(
                    "Failed to delete renamed Obsidian note %s: HTTP %s",
                    vault_path,
                    exc.code,
                )
        except (urllib.error.URLError, OSError) as exc:
            LOGGER.warning(
                "Failed to delete renamed Obsidian note %s: %s",
                vault_path,
                exc,
            )


def build_obsidian_client(settings) -> ObsidianClient:
    return ObsidianClient(
        base_url=settings.obsidian_url,
        token=settings.obsidian_api_key,
        link_store=ExternalDocumentLinkStore(settings.database_url),
        root_folder=settings.obsidian_root_folder,
    )
