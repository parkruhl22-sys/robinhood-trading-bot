from datetime import date

from src import calendar as cal


def test_2026_holidays():
    expected = {date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3), date(2026, 5, 25),
                date(2026, 6, 19), date(2026, 7, 3), date(2026, 9, 7), date(2026, 11, 26), date(2026, 12, 25)}
    assert cal.holidays(2026) == expected


def test_2027_holidays_observed_rules():
    h = cal.holidays(2027)
    assert date(2027, 1, 1) in h               # Friday
    assert date(2027, 6, 18) in h              # Juneteenth Sat -> Fri
    assert date(2027, 7, 5) in h               # July 4 Sun -> Mon
    assert date(2027, 12, 24) in h             # Christmas Sat -> Fri
    assert date(2027, 3, 26) in h              # Good Friday


def test_new_year_on_saturday_not_observed():
    assert date(2021, 12, 31) not in cal.holidays(2021)
    assert date(2022, 1, 1) not in cal.holidays(2022)


def test_early_closes():
    assert cal.early_closes(2026) == {date(2026, 11, 27), date(2026, 12, 24)}  # July 3 is a holiday in 2026
    assert date(2025, 7, 3) in cal.early_closes(2025)
    assert cal.session("2026-11-27")[1].hour == 13
    assert cal.session("2026-12-02")[1].hour == 16


def test_weekends_and_holidays_closed():
    assert not cal.is_trading_day("2026-12-05")
    assert not cal.is_trading_day("2026-12-25")
    assert cal.session("2026-12-25") is None
    assert cal.is_trading_day("2026-12-02")


def test_trading_day_math():
    assert cal.next_trading_day("2026-12-24") == date(2026, 12, 28)
    assert cal.previous_trading_day("2026-11-30") == date(2026, 11, 27)
    assert cal.trading_days_between("2026-12-21", "2026-12-28") == 4   # 22, 23, 24, 28
    assert cal.trading_days_until("2026-12-02", "2026-12-02") == 0
    assert cal.trading_days_until("2026-12-02", "2026-12-07") == 3
    assert cal.trading_days_until("2026-12-07", "2026-12-02") == -3
