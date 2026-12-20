"""Host system clock only. Store timestamps as UTC and use UTC+8 for training dates."""
from datetime import UTC, date, datetime, time, timedelta, timezone


BUSINESS_TZ = timezone(timedelta(hours=8))


def utc_now() -> datetime:
    """Read the local OS clock in UTC for the database's timezone-naive DATETIME."""
    return datetime.now(UTC).replace(tzinfo=None)


def local_day(utc_time: datetime) -> date:
    return utc_time.replace(tzinfo=UTC).astimezone(BUSINESS_TZ).date()


def utc_start(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=BUSINESS_TZ).astimezone(UTC).replace(tzinfo=None)


def period_bounds(utc_time: datetime, period: str) -> tuple[datetime, datetime]:
    """Half-open UTC bounds of the Beijing calendar period containing utc_time."""
    months = {"MONTH": 1, "QUARTER": 3, "HALF_YEAR": 6, "YEAR": 12}[period]
    day = local_day(utc_time)
    first = day.replace(day=1, month=(day.month - 1) // months * months + 1)
    year_delta, month_index = divmod(first.month - 1 + months, 12)
    following = date(first.year + year_delta, month_index + 1, 1)
    return utc_start(first), utc_start(following)
