from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app import scheduler_loop


def test_next_run_after_returns_same_day_before_target_time() -> None:
    config = scheduler_loop.SchedulerLoopConfig(
        interval_minutes=0,
        timezone_name="Asia/Bangkok",
        hour=8,
        minute=0,
    )

    current_time = datetime(2026, 5, 21, 0, 30, tzinfo=timezone.utc)

    assert scheduler_loop.next_run_after(current_time, config=config) == datetime(
        2026,
        5,
        21,
        1,
        0,
        tzinfo=timezone.utc,
    )


def test_next_run_after_rolls_to_next_day_at_target_time() -> None:
    config = scheduler_loop.SchedulerLoopConfig(
        interval_minutes=0,
        timezone_name="Asia/Bangkok",
        hour=8,
        minute=0,
    )

    current_time = datetime(2026, 5, 21, 1, 0, tzinfo=timezone.utc)

    assert scheduler_loop.next_run_after(current_time, config=config) == datetime(
        2026,
        5,
        22,
        1,
        0,
        tzinfo=timezone.utc,
    )


def test_load_scheduler_loop_config_rejects_invalid_timezone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("YT_LEARNER_SCHEDULER_TIMEZONE", "Not/A_Timezone")

    with pytest.raises(RuntimeError, match="valid IANA timezone"):
        scheduler_loop.load_scheduler_loop_config()


def test_interval_config_defaults_to_sixty_minutes(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "YT_LEARNER_SCHEDULER_INTERVAL_MINUTES",
        "YT_LEARNER_SCHEDULER_TIMEZONE",
        "YT_LEARNER_SCHEDULER_HOUR",
        "YT_LEARNER_SCHEDULER_MINUTE",
    ):
        monkeypatch.delenv(name, raising=False)

    config = scheduler_loop.load_scheduler_loop_config()

    assert config.interval_minutes == 60


def test_interval_config_reads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("YT_LEARNER_SCHEDULER_INTERVAL_MINUTES", "15")

    config = scheduler_loop.load_scheduler_loop_config()

    assert config.interval_minutes == 15


def test_interval_config_rejects_out_of_range(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("YT_LEARNER_SCHEDULER_INTERVAL_MINUTES", "0")

    with pytest.raises(RuntimeError, match="between 1 and 1440"):
        scheduler_loop.load_scheduler_loop_config()


def test_next_run_after_uses_interval_mode() -> None:
    config = scheduler_loop.SchedulerLoopConfig(interval_minutes=60)

    current_time = datetime(2026, 5, 21, 0, 30, tzinfo=timezone.utc)

    assert scheduler_loop.next_run_after(current_time, config=config) == datetime(
        2026,
        5,
        21,
        1,
        30,
        tzinfo=timezone.utc,
    )


def test_wall_clock_config_still_available(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YT_LEARNER_SCHEDULER_INTERVAL_MINUTES", raising=False)
    monkeypatch.setenv("YT_LEARNER_SCHEDULER_TIMEZONE", "Asia/Bangkok")
    monkeypatch.setenv("YT_LEARNER_SCHEDULER_HOUR", "8")
    monkeypatch.setenv("YT_LEARNER_SCHEDULER_MINUTE", "0")
    config = scheduler_loop.SchedulerLoopConfig(
        interval_minutes=0,
        timezone_name="Asia/Bangkok",
        hour=8,
        minute=0,
    )

    assert scheduler_loop.next_run_after(
        datetime(2026, 5, 21, 0, 30, tzinfo=timezone.utc), config=config
    ) == datetime(2026, 5, 21, 1, 0, tzinfo=timezone.utc)


def test_interval_mode_runs_repeatedly_without_wall_clock_wait() -> None:
    sleeps: list[float] = []
    runs: list[int] = []
    times = iter(
        [
            datetime(2026, 5, 21, 0, 0, tzinfo=timezone.utc),
            datetime(2026, 5, 21, 1, 0, tzinfo=timezone.utc),
            datetime(2026, 5, 21, 2, 0, tzinfo=timezone.utc),
        ]
    )

    def now_fn(tz):
        try:
            return next(times)
        except StopIteration:
            raise KeyboardInterrupt

    def sleep_fn(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) >= 3:
            raise KeyboardInterrupt

    async def run_once():
        runs.append(1)
        return 0

    try:
        scheduler_loop.run_scheduler_loop(
            config=scheduler_loop.SchedulerLoopConfig(interval_minutes=60),
            now_fn=now_fn,
            sleep_fn=sleep_fn,
            run_once=run_once,
        )
    except KeyboardInterrupt:
        pass

    assert sleeps == [3600.0, 3600.0, 3600.0]
    assert len(runs) == 2
