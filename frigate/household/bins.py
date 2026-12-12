"""Bin night: remind the household the evening before collection."""

import datetime
from dataclasses import dataclass

from frigate.config.household import BinCollectionConfig, BinNightConfig


def is_collection_day(bin_config: BinCollectionConfig, day: datetime.date) -> bool:
    """Whether a bin is collected on a given date."""
    if day.weekday() != bin_config.weekday.index:
        return False

    if bin_config.every_weeks == 1 or bin_config.start_date is None:
        return True

    weeks = (day - bin_config.start_date).days // 7
    return weeks % bin_config.every_weeks == 0


def bins_for_day(config: BinNightConfig, day: datetime.date) -> list[str]:
    """Names of the bins collected on a given date."""
    return [b.name for b in config.bins if is_collection_day(b, day)]


def next_collection(
    config: BinNightConfig, today: datetime.date
) -> tuple[datetime.date, list[str]] | None:
    """The next collection date from today onward and its bins."""
    # the longest cycle is 8 weeks, so this always finds one if bins exist
    for offset in range(0, 7 * 8 + 1):
        day = today + datetime.timedelta(days=offset)
        names = bins_for_day(config, day)

        if names:
            return day, names

    return None


def _at(day: datetime.date, clock: str) -> datetime.datetime:
    hour, minute = (int(part) for part in clock.split(":"))
    return datetime.datetime.combine(day, datetime.time(hour, minute))


@dataclass
class BinReminder:
    collection_date: datetime.date
    bins: list[str]
    repeat: bool


class BinNightScheduler:
    """Decide when to send bin night reminders.

    The first reminder goes out at reminder_time the evening before
    collection. Repeats follow every repeat_minutes until repeat_until, unless
    someone marks the bins as out.
    """

    def __init__(self, config: BinNightConfig) -> None:
        self.config = config
        self.done_for: datetime.date | None = None
        self._last_sent: datetime.datetime | None = None
        self._last_sent_for: datetime.date | None = None

    def mark_done(self, now: datetime.datetime) -> datetime.date | None:
        """Mark tonight's bins as out; returns the collection date it covers."""
        tomorrow = now.date() + datetime.timedelta(days=1)

        if bins_for_day(self.config, tomorrow):
            self.done_for = tomorrow
            return tomorrow

        return None

    def tonight(self, now: datetime.datetime) -> tuple[datetime.date, list[str]]:
        tomorrow = now.date() + datetime.timedelta(days=1)
        return tomorrow, bins_for_day(self.config, tomorrow)

    def check(self, now: datetime.datetime) -> BinReminder | None:
        """Return a reminder to send now, if one is due."""
        collection_date, names = self.tonight(now)

        if not names or self.done_for == collection_date:
            return None

        start = _at(now.date(), self.config.reminder_time)
        end = _at(now.date(), self.config.repeat_until)

        if now < start:
            return None

        if self._last_sent_for != collection_date:
            # a restart after the window should not send a late first reminder
            if now > max(end, start + datetime.timedelta(minutes=30)):
                return None

            self._last_sent = now
            self._last_sent_for = collection_date
            return BinReminder(collection_date, names, repeat=False)

        if (
            self.config.repeat_minutes <= 0
            or now > end
            or self._last_sent is None
            or now - self._last_sent
            < datetime.timedelta(minutes=self.config.repeat_minutes)
        ):
            return None

        self._last_sent = now
        return BinReminder(collection_date, names, repeat=True)
