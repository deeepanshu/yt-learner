# ADR 0013: Source-Agnostic Processing Pipeline

## Status

Accepted

## Context

The pipeline assumed YouTube everywhere: the processor parsed a watch URL, called
`fetch_transcript(video_id)`, stored rows under `source_type="youtube_url"` with the
video id as key, and the Outline publisher grouped documents by channel id. Adding a
non-YouTube source (an RSS-fed blog, a newsletter archive) would have required editing
the processor, storage, extractor prompts, and publisher at once.

The database was already generic: `sources (source_type, source_key)` and
`learning_records (source_id, record_type)` carry no YouTube assumptions.

## Decision

Split source handling into identity resolution and body fetching, both injected:

- `SourceIdentity(source_type, source_key, source_ref, title, group_key, group_title)`
- `IdentityResolver` resolves a URL to an identity without network-heavy work where possible.
- `BodyFetcher` fetches the text body for an identity.

`SourceProcessor.process_source` resolves identity first, checks for an existing
learning record, and only fetches the body on a miss. Storage methods take
`source_type`/`source_key`/`source_ref` explicitly, content is stored under
`record_type="content"`, and the publisher groups by `group_key`/`group_title`.

Jobs carry `source_url` and `source_key`, and the task type is `learn_source`.
Legacy `summarize_video` jobs and `video_url`/`video_id` payloads still execute.

## Consequences

### Positive

- Adding a source type is a new `IdentityResolver` + `BodyFetcher`, not a pipeline change.
- Re-running an existing note costs no transcript or article fetch.
- The extractor prompt and Outline publisher no longer assume video transcripts.

### Negative

- Grouping is passed separately from identity, so callers must decide which wins; the
  scheduler override (real uploading channel) takes precedence over identity metadata.
- Legacy job payload keys remain readable, which leaves some compatibility surface in the
  queue.
- Migration 006 rewrites pre-existing `record_type='transcript'` rows to `content` so old
  videos are not re-fetched. Where both rows exist for one source, the transcript row is
  deleted first because `learning_records` is unique per `(source_id, record_type)`.
