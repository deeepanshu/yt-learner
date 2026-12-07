-- Manual rollback for app/migrations/005_watch_sources.sql.
-- Run after stopping the new containers: docker compose stop web worker scheduler
-- Data written for playlist watches has no channel equivalent, so deleting those
-- rows before the rename is what makes the downgrade lossless for channels.
BEGIN;

DELETE FROM watched_sources WHERE source_type <> 'channel';

DROP INDEX IF EXISTS idx_watched_sources_type_active;

ALTER INDEX idx_watched_source_videos_job RENAME TO idx_watched_channel_videos_job;

ALTER TABLE watched_source_videos
    RENAME CONSTRAINT watched_source_videos_watched_source_id_fkey TO watched_channel_videos_watched_channel_id_fkey;

ALTER TABLE watched_source_videos
    RENAME CONSTRAINT watched_source_videos_watched_source_id_video_id_key TO watched_channel_videos_watched_channel_id_video_id_key;

ALTER TABLE watched_source_videos
    RENAME CONSTRAINT watched_source_videos_pkey TO watched_channel_videos_pkey;

ALTER TABLE watched_source_videos
    DROP COLUMN owner_channel_title,
    DROP COLUMN owner_channel_id;

ALTER TABLE watched_source_videos
    RENAME COLUMN watched_source_id TO watched_channel_id;

ALTER TABLE watched_source_videos RENAME TO watched_channel_videos;

ALTER INDEX idx_watched_sources_active RENAME TO idx_watched_channels_active;

ALTER TABLE watched_sources
    RENAME CONSTRAINT watched_sources_source_type_youtube_source_id_key TO watched_channels_youtube_channel_id_key;

ALTER TABLE watched_sources
    RENAME CONSTRAINT watched_sources_pkey TO watched_channels_pkey;

ALTER TABLE watched_sources
    RENAME COLUMN youtube_source_title TO youtube_channel_title;

ALTER TABLE watched_sources
    RENAME COLUMN youtube_source_ref TO youtube_channel_ref;

ALTER TABLE watched_sources
    RENAME COLUMN youtube_source_id TO youtube_channel_id;

ALTER TABLE watched_sources
    DROP COLUMN backfill_on_add,
    DROP COLUMN source_type;

ALTER TABLE watched_sources RENAME TO watched_channels;

DELETE FROM schema_migrations WHERE filename = '005_watch_sources.sql';

COMMIT;
