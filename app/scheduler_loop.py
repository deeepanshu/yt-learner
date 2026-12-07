from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.scheduler_cli import run_scheduler_once
from app.telemetry import configure_logging, configure_telemetry

LOGGER = logging.getLogger(__name__)
DEFAULT_INTERVAL_MINUTES = 60


@dataclass(frozen=True)
class SchedulerLoopConfig:
    interval_minutes: int
    timezone_name: str | None = None
    hour: int | None = None
    minute: int | None = None


def _optional_env_int(name: str) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise RuntimeError(f"Environment variable {name} must be an integer") from exc


def load_scheduler_loop_config() -> SchedulerLoopConfig:
    interval_minutes = _optional_env_int("YT_LEARNER_SCHEDULER_INTERVAL_MINUTES")

    if interval_minutes is not None:
        if interval_minutes < 1 or interval_minutes > 1440:
            raise RuntimeError(
                "Environment variable YT_LEARNER_SCHEDULER_INTERVAL_MINUTES must be between 1 and 1440"
            )
        return SchedulerLoopConfig(interval_minutes=interval_minutes)

    timezone_name = os.getenv("YT_LEARNER_SCHEDULER_TIMEZONE", "Asia/Bangkok").strip() or "Asia/Bangkok"
    try:
        ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise RuntimeError(
            f"Environment variable YT_LEARNER_SCHEDULER_TIMEZONE is not a valid IANA timezone: {timezone_name}"
        ) from exc

    hour = _optional_env_int("YT_LEARNER_SCHEDULER_HOUR")
    minute = _optional_env_int("YT_LEARNER_SCHEDULER_MINUTE")
    hour = 8 if hour is None else hour
    minute = 0 if minute is None else minute
    if hour < 0 or hour > 23:
        raise RuntimeError("Environment variable YT_LEARNER_SCHEDULER_HOUR must be between 0 and 23")
    if minute < 0 or minute > 59:
        raise RuntimeError("Environment variable YT_LEARNER_SCHEDULER_MINUTE must be between 0 and 59")

    return SchedulerLoopConfig(
        interval_minutes=DEFAULT_INTERVAL_MINUTES,
        timezone_name=timezone_name,
        hour=hour,
        minute=minute,
    )


def next_run_after(current_time: datetime, *, config: SchedulerLoopConfig) -> datetime:
    if current_time.tzinfo is None:
        raise ValueError("current_time must be timezone-aware")

    if config.interval_minutes:
        return current_time + timedelta(minutes=config.interval_minutes)

    if config.timezone_name is None or config.hour is None or config.minute is None:
        raise ValueError("wall-clock scheduling requires timezone, hour, and minute")

    local_timezone = ZoneInfo(config.timezone_name)
    local_now = current_time.astimezone(local_timezone)
    next_local_run = local_now.replace(
        hour=config.hour,
        minute=config.minute,
        second=0,
        microsecond=0,
    )
    if local_now >= next_local_run:
        next_local_run += timedelta(days=1)
    return next_local_run.astimezone(timezone.utc)


def run_scheduler_loop(
    *,
    config: SchedulerLoopConfig,
    now_fn=datetime.now,
    sleep_fn=time.sleep,
    run_once=run_scheduler_once,
) -> None:
    if config.interval_minutes:
        LOGGER.info(
            "scheduler_loop_started mode=interval interval_minutes=%s",
            config.interval_minutes,
        )
    else:
        LOGGER.info(
            "scheduler_loop_started mode=wall_clock timezone=%s hour=%s minute=%s",
            config.timezone_name,
            config.hour,
            config.minute,
        )
    while True:
        current_time = now_fn(timezone.utc)
        next_run_at = next_run_after(current_time, config=config)
        sleep_seconds = max(0.0, (next_run_at - current_time).total_seconds())
        LOGGER.info(
            "scheduler_loop_sleeping next_run_at=%s sleep_seconds=%.3f",
            next_run_at.isoformat(),
            sleep_seconds,
        )
        sleep_fn(sleep_seconds)
        LOGGER.info("scheduler_loop_run_started")
        try:
            exit_code = asyncio.run(run_once())
        except Exception:
            LOGGER.exception("scheduler_loop_run_failed")
            continue
        LOGGER.info("scheduler_loop_run_finished exit_code=%s", exit_code)


def main() -> int:
    configure_logging("yt-learner-scheduler")
    telemetry = configure_telemetry("yt-learner-scheduler")
    config = load_scheduler_loop_config()
    run_scheduler_loop(config=config, run_once=lambda: run_scheduler_once(telemetry))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
