"""Injectable clock and Asia/Kolkata open-hours evaluation."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


class Clock:
    """Provides current UTC/IST time; supports injection for deterministic tests."""

    def __init__(self, now_fn: Callable[[], datetime] | None = None) -> None:
        self._now_fn = now_fn

    def now_utc(self) -> datetime:
        if self._now_fn is not None:
            dt = self._now_fn()
            return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
        return datetime.now(UTC)

    def now_ist(self) -> datetime:
        return self.now_utc().astimezone(IST)

    def now_iso(self) -> str:
        return self.now_utc().isoformat()

    @classmethod
    def fixed(cls, iso_timestamp: str) -> Clock:
        parsed = datetime.fromisoformat(iso_timestamp.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=IST)
        fixed_utc = parsed.astimezone(UTC)
        return cls(lambda: fixed_utc)


def _parse_hhmm(value: str) -> time:
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid HH:MM time string: {value!r}")
    hour = int(parts[0])
    minute = int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Out-of-range time string: {value!r}")
    return time(hour=hour, minute=minute)


def is_within_open_hours(open_hours: str, now_ist: datetime) -> bool:
    """Return True if now_ist falls inside HH:MM-HH:MM (handles overnight windows like 18:00-02:00)."""
    if not open_hours or "-" not in open_hours:
        return False
    start_str, end_str = open_hours.split("-", 1)
    start = _parse_hhmm(start_str)
    end = _parse_hhmm(end_str)
    current = now_ist.astimezone(IST).time()

    if start == end:
        return True  # 24h window
    if start < end:
        return start <= current < end
    # Overnight window (e.g. 18:00-02:00)
    return current >= start or current < end


def restaurant_availability(is_open_flag: bool, open_hours: str, clock: Clock) -> tuple[bool, str | None]:
    """Check both the restaurant's is_open flag and current IST open_hours."""
    if not is_open_flag:
        return False, "Restaurant is currently closed (is_open is false)."
    now_ist = clock.now_ist()
    if not is_within_open_hours(open_hours, now_ist):
        return (
            False,
            f"Restaurant is outside open hours ({open_hours} IST). Current IST time is {now_ist.strftime('%H:%M')}.",
        )
    return True, None
