"""City time. It runs on its own speed and never goes backwards."""
import time
from datetime import datetime, timedelta, timezone

DHAKA = timezone(timedelta(hours=6))


def parse(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=DHAKA)


def iso(moment: datetime) -> str:
    return moment.astimezone(DHAKA).isoformat(timespec="seconds")


def minutes(count: float) -> timedelta:
    return timedelta(minutes=count)


class CityClock:
    """City time now = the last time we were told + the real seconds since, at the run's speed."""

    def __init__(self, city: datetime, seconds_per_minute: float, seconds_ago: float = 0.0):
        self.seconds_per_minute = seconds_per_minute
        self._city = city
        self._real = time.monotonic() - seconds_ago

    def now(self) -> datetime:
        passed = time.monotonic() - self._real
        return self._city + timedelta(minutes=passed / self.seconds_per_minute)

    def correct(self, told: datetime) -> None:
        """Every event says what time it is. Jump forward if we are behind, never back."""
        if told > self.now():
            self._city, self._real = told, time.monotonic()

    def real_seconds_until(self, moment: datetime) -> float:
        return (moment - self.now()).total_seconds() / 60 * self.seconds_per_minute
