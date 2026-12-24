#!/usr/bin/env python3
"""One-time read-only Outline -> Obsidian backfill and link-seeding script.

Runs in --dry-run mode by default (no writes to Obsidian or Postgres).
Never modifies or deletes anything in Outline.

Usage (inside yt-learner container or with env vars set):
  python scripts/backfill_obsidian.py --dry-run
  python scripts/backfill_obsidian.py --apply
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.obsidian import (  # noqa: E402
    encode_vault_path,
    format_document_title,
    render_frontmatter,
    sanitize_filename,
)

_SOURCE_LINK_RE = re.compile(r"^\[(?:Watch on YouTube|Open source)\]\((https?://[^)\s]+)\)\s*$", re.MULTILINE)
_SOURCE_LINE_RE = re.compile(r"^Source:\s*(https?://\S+)\s*$", re.MULTILINE)


@dataclass(frozen=True)
class PlannedDoc:
    outline_id: str
    collection: str
    parent: str | None
    title: str
    vault_path: str
    note_type: str
    url: str | None
    tags: list[str]
    created_at: str
    updated_at: str
    content: str


def _outline_post(api_base: str, token: str, method: str, body: dict[str, object]) -> dict[str, object]:
    request = urllib.request.Request(
        f"{api_base}/{method}",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "X-Forwarded-Proto": "https",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def _list_collection_docs(api_base: str, token: str, collection_id: str) -> list[dict[str, object]]:
    documents: list[dict[str, object]] = []
    offset = 0
    while True:
        payload = _outline_post(
            api_base,
            token,
            "documents.list",
            {"collectionId": collection_id, "limit": 100, "offset": offset},
        )
        data = payload.get("data") or []
        documents.extend(d for d in data if isinstance(d, dict))
        pagination = payload.get("pagination") or {}
        total = int(pagination.get("total", len(documents)))
        if len(documents) >= total or not data:
            return documents
        offset += len(data)


def _date_part(value: object) -> str:
    raw = str(value or "").strip()
    if len(raw) >= 10 and raw[4] == "-" and raw[7] == "-":
        return raw[:10]
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _extract_source_url(text: str) -> str | None:
    match = _SOURCE_LINK_RE.search(text)
    if match:
        return match.group(1)
    match = _SOURCE_LINE_RE.search(text)
    if match:
        return match.group(1)
    return None


def _is_youtube_url(url: str | None) -> bool:
    if not url:
        return False
    host = urllib.parse.urlsplit(url).netloc.lower()
    return "youtube.com" in host or host.endswith("youtu.be")


def _clean_body(text: str, title: str, url: str | None) -> str:
    body = text.lstrip("\n")
    first_line, _sep, remainder = body.partition("\n")
    norm_heading = " ".join(first_line.removeprefix("# ").split())
    norm_title = " ".join(title.split())
    if first_line.startswith("# ") and norm_heading == norm_title:
        body = remainder.lstrip("\n")

    lines = body.splitlines()
    if url and lines and lines[0].strip() == f"Source: {url}":
        lines.pop(0)
    if lines and lines[0].strip().startswith("Processed: "):
        lines.pop(0)
    while lines and not lines[0].strip():
        lines.pop(0)
    return "\n".join(lines).rstrip()


def _plan_documents(api_base: str, token: str, target_collections: tuple[str, ...]) -> tuple[list[PlannedDoc], int]:
    collections = _outline_post(api_base, token, "collections.list", {"limit": 100})["data"]
    planned: list[PlannedDoc] = []
    skipped_empty = 0

    for collection in collections:
        name = str(collection.get("name") or "").strip()
        if name not in target_collections:
            continue
        docs = _list_collection_docs(api_base, token, str(collection["id"]))
        by_id = {str(d["id"]): d for d in docs if d.get("id")}
        for doc in docs:
            text = str(doc.get("text") or "")
            if not text.strip():
                skipped_empty += 1
                continue

            raw_title = str(doc.get("title") or "Untitled")
            title = format_document_title(raw_title)
            parent_id = doc.get("parentDocumentId")
            parent_title: str | None = None
            if parent_id and str(parent_id) in by_id:
                parent_title = " ".join(str(by_id[str(parent_id)].get("title") or "").split()) or None

            safe_title = sanitize_filename(title)
            if parent_title:
                safe_parent = sanitize_filename(parent_title)
                vault_path = f"{name}/{safe_parent}/{safe_title}.md"
            else:
                vault_path = f"{name}/{safe_title}.md"

            created_at = _date_part(doc.get("createdAt"))
            updated_at = _date_part(doc.get("updatedAt") or doc.get("createdAt"))

            if name == "Personal":
                note_type = "note"
                url = None
                tags = ["personal"]
                parent_for_fm = None
            else:
                url = _extract_source_url(text)
                if _is_youtube_url(url):
                    note_type = "youtube_video"
                    tags = ["learning", "youtube"]
                elif url:
                    note_type = "article"
                    tags = ["learning", "article"]
                else:
                    note_type = "note"
                    tags = ["learning"]
                parent_for_fm = parent_title

            frontmatter = render_frontmatter(
                title=title,
                note_type=note_type,
                collection=name,
                parent=parent_for_fm,
                url=url,
                tags=tags,
                created_at=created_at,
                updated_at=updated_at,
            )
            body = _clean_body(text, title, url)
            content = f"{frontmatter}\n\n{body}\n"
            planned.append(
                PlannedDoc(
                    outline_id=str(doc["id"]),
                    collection=name,
                    parent=parent_for_fm,
                    title=title,
                    vault_path=vault_path,
                    note_type=note_type,
                    url=url,
                    tags=tags,
                    created_at=created_at,
                    updated_at=updated_at,
                    content=content,
                )
            )
    return planned, skipped_empty


def _check_collisions(planned: list[PlannedDoc]) -> list[tuple[str, list[str]]]:
    seen: dict[str, list[str]] = {}
    for doc in planned:
        seen.setdefault(doc.vault_path, []).append(doc.outline_id)
    return [(path, ids) for path, ids in seen.items() if len(ids) > 1]


def _obsidian_put(base_url: str, token: str, vault_path: str, content: str) -> None:
    encoded = encode_vault_path(vault_path)
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/vault/{encoded}",
        data=content.encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "text/markdown",
        },
        method="PUT",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        if int(response.status) not in (200, 204):
            raise RuntimeError(f"PUT {vault_path} returned {response.status}")


def _obsidian_exists(base_url: str, token: str, vault_path: str) -> bool:
    encoded = encode_vault_path(vault_path)
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/vault/{encoded}",
        headers={"Authorization": f"Bearer {token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return int(response.status) == 200
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return False
        raise


def _seed_links(database_url: str, path_by_outline_id: dict[str, str]) -> tuple[int, int]:
    import psycopg
    from psycopg.rows import dict_row

    seeded = 0
    skipped = 0
    now = datetime.now(timezone.utc)
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        rows = conn.execute(
            """
            SELECT source_type, source_key, remote_id
            FROM external_document_links
            WHERE provider = 'outline'
            """
        ).fetchall()
        for row in rows:
            source_type = str(row["source_type"])
            source_key = str(row["source_key"])
            outline_id = str(row["remote_id"])
            vault_path = path_by_outline_id.get(outline_id)
            if vault_path is None:
                skipped += 1
                continue
            conn.execute(
                """
                INSERT INTO external_document_links (
                    provider, source_type, source_key, remote_id, created_at, updated_at
                ) VALUES ('obsidian', %s, %s, %s, %s, %s)
                ON CONFLICT (provider, source_type, source_key)
                DO UPDATE SET remote_id = excluded.remote_id, updated_at = excluded.updated_at
                """,
                (source_type, source_key, vault_path, now, now),
            )
            seeded += 1
    return seeded, skipped


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill Outline notes to Obsidian.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Plan only (default).")
    mode.add_argument("--apply", action="store_true", help="Write to Obsidian and seed Postgres links.")
    parser.add_argument("--verify-only", action="store_true", help="Check all planned paths exist in Obsidian.")
    args = parser.parse_args()

    outline_url = os.environ["OUTLINE_URL"].rstrip("/")
    api_base = outline_url if outline_url.endswith("/api") else f"{outline_url}/api"
    outline_token = os.environ["OUTLINE_API_KEY"]

    planned, skipped_empty = _plan_documents(api_base, outline_token, ("Learning", "Personal"))
    collisions = _check_collisions(planned)

    print(f"planned_docs={len(planned)} skipped_empty_shells={skipped_empty} collisions={len(collisions)}")
    for doc in planned[:5]:
        print(f"  sample: {doc.vault_path} (type={doc.note_type}, tags={doc.tags}, url={bool(doc.url)})")
    if collisions:
        for path, ids in collisions:
            print(f"COLLISION: {path} <- {ids}", file=sys.stderr)
        return 1

    if args.verify_only:
        obsidian_url = os.environ["OBSIDIAN_URL"]
        obsidian_token = os.environ["OBSIDIAN_API_KEY"]
        missing = [doc.vault_path for doc in planned if not _obsidian_exists(obsidian_url, obsidian_token, doc.vault_path)]
        print(f"verified_present={len(planned) - len(missing)} missing={len(missing)}")
        for path in missing:
            print(f"  MISSING: {path}", file=sys.stderr)
        return 1 if missing else 0

    if not args.apply:
        print("Dry run complete. Re-run with --apply to write to Obsidian and seed links.")
        return 0

    obsidian_url = os.environ["OBSIDIAN_URL"]
    obsidian_token = os.environ["OBSIDIAN_API_KEY"]
    database_url = os.environ["DATABASE_URL"]

    for idx, doc in enumerate(planned, start=1):
        _obsidian_put(obsidian_url, obsidian_token, doc.vault_path, doc.content)
        if idx % 25 == 0 or idx == len(planned):
            print(f"uploaded {idx}/{len(planned)}")

    path_by_outline_id = {doc.outline_id: doc.vault_path for doc in planned}
    seeded, skipped_links = _seed_links(database_url, path_by_outline_id)
    print(f"seeded_obsidian_links={seeded} skipped_outline_links={skipped_links}")

    missing = [doc.vault_path for doc in planned if not _obsidian_exists(obsidian_url, obsidian_token, doc.vault_path)]
    print(f"verified_present={len(planned) - len(missing)} missing={len(missing)}")
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
