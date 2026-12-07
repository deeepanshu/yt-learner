ALTER TABLE watched_channels RENAME TO watched_sources;

ALTER TABLE watched_sources
    ADD COLUMN source_type TEXT NOT NULL DEFAULT 'channel',
    ADD COLUMN backfill_on_add BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE watched_sources
    RENAME COLUMN youtube_channel_id TO youtube_source_id;

ALTER TABLE watched_sources
    RENAME COLUMN youtube_channel_ref TO youtube_source_ref;

ALTER TABLE watched_sources
    RENAME COLUMN youtube_channel_title TO youtube_source_title;

ALTER TABLE watched_sources
    RENAME CONSTRAINT watched_channels_pkey TO watched_sources_pkey;

ALTER TABLE watched_sources
    RENAME CONSTRAINT watched_channels_youtube_channel_id_key TO watched_sources_source_type_youtube_source_id_key;

ALTER INDEX idx_watched_channels_active RENAME TO idx_watched_sources_active;

ALTER TABLE watched_channel_videos RENAME TO watched_source_videos;

ALTER TABLE watched_source_videos
    RENAME COLUMN watched_channel_id TO watched_source_id;

ALTER TABLE watched_source_videos
    ADD COLUMN owner_channel_id TEXT,
    ADD COLUMN owner_channel_title TEXT;

ALTER TABLE watched_source_videos
    RENAME CONSTRAINT watched_channel_videos_pkey TO watched_source_videos_pkey;

ALTER TABLE watched_source_videos
    RENAME CONSTRAINT watched_channel_videos_watched_channel_id_video_id_key TO watched_source_videos_watched_source_id_video_id_key;

ALTER TABLE watched_source_videos
    RENAME CONSTRAINT watched_channel_videos_watched_channel_id_fkey TO watched_source_videos_watched_source_id_fkey;

ALTER INDEX idx_watched_channel_videos_job RENAME TO idx_watched_source_videos_job;

CREATE INDEX idx_watched_sources_type_active ON watched_sources (source_type, is_active, id);
