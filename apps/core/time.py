from datetime import UTC, datetime
from zoneinfo import ZoneInfo

WAT = ZoneInfo("Africa/Lagos")


def wat_to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=WAT)
    return value.astimezone(UTC)


def utc_now() -> datetime:
    return datetime.now(UTC)
