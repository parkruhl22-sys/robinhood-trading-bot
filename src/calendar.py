"""NYSE trading calendar: full holidays and 1:00 PM early closes, computed by rule.
Pure date math plus `now_et()`. Add one-off closures (e.g. national days of mourning)
to EXTRA_CLOSURES."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
REGULAR_OPEN = time(9, 30)
REGULAR_CLOSE = time(16, 0)
EARLY_CLOSE = time(13, 0)
EXTRA_CLOSURES: set[date] = set()


def _d(x) -> date:
    if isinstance(x, datetime):
        return x.date()
    return x if isinstance(x, date) else date.fromisoformat(str(x)[:10])


def _easter(y: int) -> date:
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7  # noqa: E741
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return date(y, month, day)


def _nth_weekday(y, m, weekday, n):
    d = date(y, m, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _last_weekday(y, m, weekday):
    d = date(y, m + 1, 1) - timedelta(days=1) if m < 12 else date(y, 12, 31)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def _observed(d: date) -> date | None:
    if d.weekday() == 5:      # Saturday -> Friday
        return d - timedelta(days=1)
    if d.weekday() == 6:      # Sunday -> Monday
        return d + timedelta(days=1)
    return d


@lru_cache(maxsize=None)
def holidays(y: int) -> frozenset:
    h = set()
    ny = date(y, 1, 1)
    if ny.weekday() != 5:      # NYSE does not observe New Year's on the prior Friday
        h.add(_observed(ny))
    h.add(_nth_weekday(y, 1, 0, 3))            # MLK Day
    h.add(_nth_weekday(y, 2, 0, 3))            # Presidents' Day
    h.add(_easter(y) - timedelta(days=2))      # Good Friday
    h.add(_last_weekday(y, 5, 0))              # Memorial Day
    if y >= 2022:
        h.add(_observed(date(y, 6, 19)))       # Juneteenth
    h.add(_observed(date(y, 7, 4)))            # Independence Day
    h.add(_nth_weekday(y, 9, 0, 1))            # Labor Day
    h.add(_nth_weekday(y, 11, 3, 4))           # Thanksgiving
    h.add(_observed(date(y, 12, 25)))          # Christmas
    h |= {d for d in EXTRA_CLOSURES if d.year == y}
    return frozenset(h)


@lru_cache(maxsize=None)
def early_closes(y: int) -> frozenset:
    e = set()
    jul3 = date(y, 7, 3)
    if jul3.weekday() < 4:                     # Mon-Thu (July 4 falls Tue-Fri)
        e.add(jul3)
    e.add(_nth_weekday(y, 11, 3, 4) + timedelta(days=1))   # day after Thanksgiving
    xmas_eve = date(y, 12, 24)
    if xmas_eve.weekday() < 5:
        e.add(xmas_eve)
    return frozenset(d for d in e if d not in holidays(y))


def is_trading_day(d) -> bool:
    d = _d(d)
    return d.weekday() < 5 and d not in holidays(d.year)


def is_early_close(d) -> bool:
    d = _d(d)
    return is_trading_day(d) and d in early_closes(d.year)


def session(d) -> tuple[datetime, datetime] | None:
    """(open, close) as aware ET datetimes, or None if closed."""
    d = _d(d)
    if not is_trading_day(d):
        return None
    close = EARLY_CLOSE if d in early_closes(d.year) else REGULAR_CLOSE
    return datetime.combine(d, REGULAR_OPEN, ET), datetime.combine(d, close, ET)


def next_trading_day(d) -> date:
    d = _d(d) + timedelta(days=1)
    while not is_trading_day(d):
        d += timedelta(days=1)
    return d


def previous_trading_day(d) -> date:
    d = _d(d) - timedelta(days=1)
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d


def trading_days_between(start, end) -> int:
    """Trading days after `start` up to and including `end` (0 if same day)."""
    s, e = _d(start), _d(end)
    if e <= s:
        return 0
    n, d = 0, s
    while d < e:
        d += timedelta(days=1)
        if is_trading_day(d):
            n += 1
    return n


def trading_days_until(today, target) -> int | None:
    """Trading days from today to target (0 = today). Negative if target is past."""
    t, g = _d(today), _d(target)
    if g < t:
        return -trading_days_between(g, t)
    return trading_days_between(t, g)


def now_et() -> datetime:
    return datetime.now(ET)
