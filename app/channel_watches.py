from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from app.db import as_datetime, connect


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class WatchTarget:
    id: int
    source_type: str
    youtube_source_id: str
    youtube_source_ref: str
    youtube_source_title: str
    backfill_on_add: bool
    is_active: bool
    bootstrap_completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class WatchedVideo:
    id: int
    watched_source_id: int
    video_id: str
    video_url: str
    title: str
    published_at: datetime | None
    discovered_at: datetime
    queued_job_id: int | None
    learning_record_id: int | None
    owner_channel_id: str | None
    owner_channel_title: str | None


class WatchRepository:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def add_or_update_subscription(
        self,
        *,
        source_type: str,
        youtube_source_id: str,
        youtube_source_ref: str,
        youtube_source_title: str,
        backfill_on_add: bool = False,
    ) -> WatchTarget:
        timestamp = utc_now()
        with connect(self.database_url) as conn:
            row = conn.execute(
                """
                INSERT INTO watched_sources (
                    source_type,
                    youtube_source_id,
                    youtube_source_ref,
                    youtube_source_title,
                    backfill_on_add,
                    is_active,
                    created_at,
                    updated_at
                )
                VALUES (%s, %s, %s, %s, %s, TRUE, %s, %s)
                ON CONFLICT (youtube_source_id)
                DO UPDATE SET
                    source_type = excluded.source_type,
                    youtube_source_ref = excluded.youtube_source_ref,
                    youtube_source_title = excluded.youtube_source_title,
                    backfill_on_add = excluded.backfill_on_add,
                    is_active = TRUE,
                    updated_at = excluded.updated_at
                RETURNING *
                """,
                (
                    source_type,
                    youtube_source_id,
                    youtube_source_ref,
                    youtube_source_title,
                    backfill_on_add,
                    timestamp,
                    timestamp,
                ),
            ).fetchone()
        if row is None:
            raise RuntimeError("Unable to create watched source")
        return self._row_to_watch_target(row)

    def list_subscriptions(self, *, active_only: bool = True) -> list[WatchTarget]:
        query = "SELECT * FROM watched_sources"
        if active_only:
            query += " WHERE is_active"
        query += " ORDER BY youtube_source_title ASC, id ASC"
        with connect(self.database_url) as conn:
            rows = conn.execute(query).fetchall()
        return [self._row_to_watch_target(row) for row in rows]

    def get_active_subscriptions(self) -> list[WatchTarget]:
        return self.list_subscriptions(active_only=True)

    def deactivate_subscription_by_id(self, *, subscription_id: int) -> WatchTarget | None:
        timestamp = utc_now()
        with connect(self.database_url) as conn:
            row = conn.execute(
                """
                UPDATE watched_sources
                SET is_active = FALSE, updated_at = %s
                WHERE id = %s AND is_active
                RETURNING *
                """,
                (timestamp, subscription_id),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_watch_target(row)

    def deactivate_subscription_by_source_id(self, *, youtube_source_id: str) -> WatchTarget | None:
        timestamp = utc_now()
        with connect(self.database_url) as conn:
            row = conn.execute(
                """
                UPDATE watched_sources
                SET is_active = FALSE, updated_at = %s
                WHERE youtube_source_id = %s AND is_active
                RETURNING *
                """,
                (timestamp, youtube_source_id),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_watch_target(row)

    def mark_bootstrap_complete(self, subscription_id: int) -> None:
        timestamp = utc_now()
        with connect(self.database_url) as conn:
            conn.execute(
                """
                UPDATE watched_sources
                SET bootstrap_completed_at = %s, updated_at = %s
                WHERE id = %s
                """,
                (timestamp, timestamp, subscription_id),
            )

    def record_discovered_video(
        self,
        *,
        subscription_id: int,
        video_id: str,
        video_url: str,
        title: str,
        published_at: datetime | None,
        owner_channel_id: str | None = None,
        owner_channel_title: str | None = None,
    ) -> bool:
        timestamp = utc_now()
        with connect(self.database_url) as conn:
            row = conn.execute(
                """
                INSERT INTO watched_source_videos (
                    watched_source_id,
                    video_id,
                    video_url,
                    title,
                    published_at,
                    discovered_at,
                    owner_channel_id,
                    owner_channel_title
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (watched_source_id, video_id) DO NOTHING
                RETURNING id
                """,
                (
                    subscription_id,
                    video_id,
                    video_url,
                    title,
                    published_at,
                    timestamp,
                    owner_channel_id,
                    owner_channel_title,
                ),
            ).fetchone()
        return row is not None

    def mark_video_enqueued(self, *, subscription_id: int, video_id: str, queued_job_id: int) -> None:
        with connect(self.database_url) as conn:
            conn.execute(
                """
                UPDATE watched_source_videos
                SET queued_job_id = %s
                WHERE watched_source_id = %s AND video_id = %s
                """,
                (queued_job_id, subscription_id, video_id),
            )

    def mark_video_indexed_by_job(self, *, queued_job_id: int, learning_record_id: int) -> None:
        with connect(self.database_url) as conn:
            conn.execute(
                """
                UPDATE watched_source_videos
                SET learning_record_id = %s
                WHERE queued_job_id = %s
                """,
                (learning_record_id, queued_job_id),
            )

    def get_owner_for_job(self, *, queued_job_id: int) -> tuple[str | None, str | None]:
        with connect(self.database_url) as conn:
            row = conn.execute(
                """
                SELECT ws.source_type, ws.youtube_source_id, wsv.owner_channel_id, wsv.owner_channel_title
                FROM watched_source_videos AS wsv
                JOIN watched_sources AS ws ON ws.id = wsv.watched_source_id
                WHERE wsv.queued_job_id = %s
                LIMIT 1
                """,
                (queued_job_id,),
            ).fetchone()
        if row is None:
            return None, None
        owner_channel_id = row["owner_channel_id"]
        owner_channel_title = row["owner_channel_title"]
        if owner_channel_id is None and str(row["source_type"]) == "channel":
            owner_channel_id = str(row["youtube_source_id"])
        return (
            str(owner_channel_id) if owner_channel_id is not None else None,
            str(owner_channel_title) if owner_channel_title is not None else None,
        )

    def get_playlist_title_for_job(self, *, queued_job_id: int) -> str | None:
        with connect(self.database_url) as conn:
            row = conn.execute(
                """
                SELECT ws.youtube_source_title
                FROM watched_source_videos AS wsv
                JOIN watched_sources AS ws ON ws.id = wsv.watched_source_id
                WHERE wsv.queued_job_id = %s AND ws.source_type = 'playlist'
                LIMIT 1
                """,
                (queued_job_id,),
            ).fetchone()
        if row is None:
            return None
        title = str(row["youtube_source_title"]).strip()
        return title or None

    def mark_video_existing_learning(
        self, *, subscription_id: int, video_id: str, learning_record_id: int
    ) -> None:
        with connect(self.database_url) as conn:
            conn.execute(
                """
                UPDATE watched_source_videos
                SET learning_record_id = %s
                WHERE watched_source_id = %s AND video_id = %s
                """,
                (learning_record_id, subscription_id, video_id),
            )

    def list_discovered_videos(self, *, subscription_id: int) -> list[WatchedVideo]:
        with connect(self.database_url) as conn:
            rows = conn.execute(
                """
                SELECT * FROM watched_source_videos
                WHERE watched_source_id = %s
                ORDER BY discovered_at ASC, id ASC
                """,
                (subscription_id,),
            ).fetchall()
        return [self._row_to_watched_video(row) for row in rows]

    def _row_to_watch_target(self, row: dict[str, object]) -> WatchTarget:
        return WatchTarget(
            id=int(row["id"]),
            source_type=str(row["source_type"]),
            youtube_source_id=str(row["youtube_source_id"]),
            youtube_source_ref=str(row["youtube_source_ref"]),
            youtube_source_title=str(row["youtube_source_title"]),
            backfill_on_add=bool(row["backfill_on_add"]),
            is_active=bool(row["is_active"]),
            bootstrap_completed_at=as_datetime(row["bootstrap_completed_at"]),
            created_at=as_datetime(row["created_at"]) or utc_now(),
            updated_at=as_datetime(row["updated_at"]) or utc_now(),
        )

    def _row_to_watched_video(self, row: dict[str, object]) -> WatchedVideo:
        queued_job_id = row["queued_job_id"]
        learning_record_id = row["learning_record_id"]
        owner_channel_id = row["owner_channel_id"]
        owner_channel_title = row["owner_channel_title"]
        return WatchedVideo(
            id=int(row["id"]),
            watched_source_id=int(row["watched_source_id"]),
            video_id=str(row["video_id"]),
            video_url=str(row["video_url"]),
            title=str(row["title"]),
            published_at=as_datetime(row["published_at"]),
            discovered_at=as_datetime(row["discovered_at"]) or utc_now(),
            queued_job_id=int(queued_job_id) if queued_job_id is not None else None,
            learning_record_id=int(learning_record_id) if learning_record_id is not None else None,
            owner_channel_id=str(owner_channel_id) if owner_channel_id is not None else None,
            owner_channel_title=str(owner_channel_title) if owner_channel_title is not None else None,
        )
