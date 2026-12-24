# ADR 0014: Deliver learning notes to Obsidian

## Status

Accepted

## Date

2026-12-24

## Supersedes

- [ADR 0010: Deliver learning notes to Outline](0010-deliver-notes-to-outline.md)
- [ADR 0011: Store Outline Publication Links Explicitly](0011-outline-publication-links.md)

## Context

`yt-learner` previously published learning notes to self-hosted Outline. Notes are moving to a self-hosted headless Obsidian instance exposed via the Local REST API (`http://obsidian.lab:27123`) and synced to clients over CouchDB E2EE.

Postgres `learning_records.markdown` remains the canonical store, and `external_document_links` already keys mappings by `(provider, source_type, source_key)` -> `remote_id`, so no SQL migration is required.

## Decision

Perform a single-PR cutover from Outline to Obsidian:

- Remove `app/outline.py`, `app/outline_migrate.py`, and `OUTLINE_*` configuration in favor of `app/obsidian.py` and `OBSIDIAN_*` configuration (`OBSIDIAN_URL`, `OBSIDIAN_API_KEY`, optional `OBSIDIAN_ROOT_FOLDER` defaulting to `Learning`).
- Store notes in folders by channel (`<root_folder>/<safe_group_title>/<safe_title>.md`) without empty channel placeholder files.
- Encode each path segment individually with `urllib.parse.quote(segment, safe="")` for `PUT /vault/{encoded_path}` and `DELETE /vault/{encoded_path}?permanent=true`.
- Emit minimal YAML frontmatter (`title`, `type`, `collection`, optional `parent`, `breadcrumb`, `url`, `tags`, `created_at`, `updated_at`) without `source`, `source_key`, or `status`.
  - Jobs originating from a tracked playlist add a nested `playlist/<slug>` tag derived from `watched_sources.youtube_source_title` while still filing the note under its owning channel folder.
  - Re-runs preserve the existing `created_at` date when readable from the previous vault path.
- Keep `provider='outline'` rows in `external_document_links` as harmless historical records and seed `provider='obsidian'` rows mapping each source to its unencoded vault-relative path.
- On rename (when `existing_path != new_path`), `PUT` the new path first, update `external_document_links`, and issue a best-effort `DELETE /vault/{encoded_old_path}?permanent=true` (required because the headless container's system trash is a no-op).

## Consequences

- Notes are published as plain Markdown files with Obsidian-native properties and tags, synced across desktop and mobile clients.
- No dual-provider switch or new Python dependencies are introduced (stdlib `urllib.request` is used).
- Outline (CT `121`) is no longer called by `yt-learner` and can be left read-only or retired independently.
- Postgres remains authoritative for source identity, link tracking, and canonical note content.
