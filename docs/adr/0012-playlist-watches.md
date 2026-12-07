# ADR 0012: Watch Playlists Alongside Channels

## Status

Accepted

## Context

Watch targets were channels only. `watched_channels` stored a channel id, and discovery used the channel's uploads playlist. A second, common source of learning material is a curated playlist: an "AI" playlist that videos get saved into instead of subscribing to the channel.

YouTube's Watch Later (`WL`) and watch history (`HL`) playlists are explicitly excluded from the YouTube Data API — `playlistItems.list` returns an empty list for them, and Google closed the request as infeasible. Reading them requires account cookies against the private InnerTube endpoint, which puts a live account session on the server.

## Decision

Treat playlists as a second watch source type, using only the public YouTube Data API:

- `watched_channels` becomes `watched_sources` with `source_type` (`channel` | `playlist`), `youtube_source_id`, and `backfill_on_add`.
- `watched_channel_videos` becomes `watched_source_videos` and gains `owner_channel_id` / `owner_channel_title` from `playlistItem.snippet`.
- A playlist item is "new" when its video id is absent from `watched_source_videos`; publish dates are not used, because a playlist can receive an old video at any position.
- Channels keep batch discovery through the uploads playlist. Playlists are fetched per target with `pageToken` pagination, capped at 200 items.
- Playlists must be Unlisted or Public. A private playlist resolves to an empty `playlists.list` response and surfaces an actionable error.
- Watch Later and watch history are rejected by id, with a message pointing at normal playlists.
- Jobs carry the uploading channel id so notes still file under the real channel's Outline folder, and `JobQueue.pending_job_for_video` prevents the same video being enqueued twice when it appears in both a watched channel and a watched playlist.

## Consequences

### Positive

- No OAuth, no cookies, no account session on the server; one API key covers both source types.
- Deduplication is by video id, so a curated playlist and a channel subscription can overlap safely.
- Notes keep their channel grouping, so Outline structure does not change.

### Negative

- The schema rename is not backwards compatible with a running old image; deploys must stop the containers before applying migration 005. `scripts/005_watch_sources_down.sql` restores the previous schema.
- Playlist polling is one API call per page per playlist instead of one batched call per channel.
- The default loop is now interval-based (60 minutes), so a new playlist or channel item is picked up within an hour instead of waiting for the next daily pass.
- Backfill is capped, so a playlist longer than the cap leaves older items unlearned unless the cap is raised.
