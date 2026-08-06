"""The seeded holiday calendar: US federal dates plus the drinking-adjacent ones that actually move
retail alcohol (`04-EXTERNAL-INTEGRATIONS.md` § US holidays).

No external API — a maintained seed file is enough and has no key, no quota, and no outage. Dates that
float (fourth Thursday of November) are computed per year rather than hard-coded, so re-seeding a new
year is one call.

`relevance` is read by the Phase 2 scoring engine: `categories` are the product categories the day
favours, `boost` is the multiplier applied to them. The client can edit any of it — these are seeds,
not rules baked into code.
"""

from __future__ import annotations

import calendar
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

MONDAY, TUESDAY, WEDNESDAY, THURSDAY, FRIDAY, SATURDAY, SUNDAY = range(7)


@dataclass(frozen=True, slots=True)
class HolidayDefinition:
    slug: str
    name: str
    relevance: dict[str, Any]
    #: Either a fixed (month, day) or an nth-weekday rule.
    month: int = 0
    day: int = 0
    weekday: int | None = None
    #: 1-4 for "nth <weekday> of the month", -1 for "last".
    nth: int = 0
    #: Offset in days from the computed date — how Blackout Wednesday is defined off Thanksgiving.
    offset_days: int = 0
    kind: Literal["fixed", "nth_weekday"] = "fixed"

    def observed_on(self, year: int) -> date:
        if self.kind == "fixed":
            base = date(year, self.month, self.day)
        else:
            assert self.weekday is not None
            base = _nth_weekday(year, self.month, self.weekday, self.nth)
        return base + timedelta(days=self.offset_days)


def _nth_weekday(year: int, month: int, weekday: int, nth: int) -> date:
    """`nth=1..4` for the first through fourth occurrence, `nth=-1` for the last."""
    if nth > 0:
        first = date(year, month, 1)
        shift = (weekday - first.weekday()) % 7
        return first + timedelta(days=shift + 7 * (nth - 1))

    last_day = calendar.monthrange(year, month)[1]
    last = date(year, month, last_day)
    shift = (last.weekday() - weekday) % 7
    return last - timedelta(days=shift)


def _rel(*categories: str, boost: float, notes: str = "") -> dict[str, Any]:
    return {"categories": list(categories), "boost": boost, "notes": notes}


HOLIDAYS: tuple[HolidayDefinition, ...] = (
    # --- January ---
    HolidayDefinition(
        "new-years-day",
        "New Year's Day",
        _rel("wine", boost=1.3, notes="Sparkling carry-over"),
        month=1,
        day=1,
    ),
    HolidayDefinition(
        "mlk-day",
        "Martin Luther King Jr. Day",
        _rel(boost=1.0),
        month=1,
        weekday=MONDAY,
        nth=3,
        kind="nth_weekday",
    ),
    # --- February ---
    HolidayDefinition(
        "super-bowl-sunday",
        "Super Bowl Sunday",
        _rel("beer", "whiskey", boost=1.9, notes="Biggest single beer day of the US year"),
        month=2,
        weekday=SUNDAY,
        nth=2,
        kind="nth_weekday",
    ),
    HolidayDefinition(
        "valentines-day",
        "Valentine's Day",
        _rel("wine", boost=1.8, notes="Sparkling and rosé; pairing and gifting angles"),
        month=2,
        day=14,
    ),
    HolidayDefinition(
        "presidents-day",
        "Presidents' Day",
        _rel(boost=1.0),
        month=2,
        weekday=MONDAY,
        nth=3,
        kind="nth_weekday",
    ),
    HolidayDefinition(
        "national-margarita-day",
        "National Margarita Day",
        _rel("tequila", boost=1.6, notes="Cocktail-recipe content performs"),
        month=2,
        day=22,
    ),
    # --- March ---
    HolidayDefinition(
        "national-whiskey-day",
        "National Whiskey Day",
        _rel("whiskey", boost=1.5),
        month=3,
        day=27,
    ),
    HolidayDefinition(
        "st-patricks-day",
        "St. Patrick's Day",
        _rel("beer", "whiskey", boost=1.9, notes="Irish whiskey and stout"),
        month=3,
        day=17,
    ),
    # --- April ---
    HolidayDefinition(
        "national-beer-day", "National Beer Day", _rel("beer", boost=1.5), month=4, day=7
    ),
    # --- May ---
    HolidayDefinition(
        "cinco-de-mayo",
        "Cinco de Mayo",
        _rel("tequila", "beer", boost=1.9, notes="Tequila and Mexican lager"),
        month=5,
        day=5,
    ),
    HolidayDefinition(
        "mothers-day",
        "Mother's Day",
        _rel("wine", boost=1.5, notes="Gifting; rosé and sparkling"),
        month=5,
        weekday=SUNDAY,
        nth=2,
        kind="nth_weekday",
    ),
    HolidayDefinition(
        "national-wine-day", "National Wine Day", _rel("wine", boost=1.5), month=5, day=25
    ),
    HolidayDefinition(
        "memorial-day",
        "Memorial Day",
        _rel("beer", boost=1.7, notes="Unofficial start of grilling season"),
        month=5,
        weekday=MONDAY,
        nth=-1,
        kind="nth_weekday",
    ),
    # --- June ---
    HolidayDefinition(
        "world-gin-day",
        "World Gin Day",
        _rel("gin", boost=1.5),
        month=6,
        weekday=SATURDAY,
        nth=2,
        kind="nth_weekday",
    ),
    HolidayDefinition(
        "national-bourbon-day", "National Bourbon Day", _rel("whiskey", boost=1.6), month=6, day=14
    ),
    HolidayDefinition("juneteenth", "Juneteenth", _rel(boost=1.0), month=6, day=19),
    HolidayDefinition(
        "fathers-day",
        "Father's Day",
        _rel("whiskey", "beer", boost=1.7, notes="Premium bottle gifting"),
        month=6,
        weekday=SUNDAY,
        nth=3,
        kind="nth_weekday",
    ),
    # --- July ---
    HolidayDefinition(
        "independence-day",
        "Independence Day",
        _rel("beer", boost=1.8, notes="Cookouts; American whiskey also indexes well"),
        month=7,
        day=4,
    ),
    HolidayDefinition(
        "national-tequila-day", "National Tequila Day", _rel("tequila", boost=1.7), month=7, day=24
    ),
    # --- August ---
    HolidayDefinition(
        "national-rum-day", "National Rum Day", _rel("rum", boost=1.5), month=8, day=16
    ),
    # --- September ---
    HolidayDefinition(
        "labor-day",
        "Labor Day",
        _rel("beer", boost=1.6, notes="Last cookout weekend of summer"),
        month=9,
        weekday=MONDAY,
        nth=1,
        kind="nth_weekday",
    ),
    HolidayDefinition(
        "oktoberfest-start",
        "Oktoberfest (start)",
        _rel("beer", boost=1.6, notes="Märzen and festbier; runs into early October"),
        month=9,
        weekday=SATURDAY,
        nth=3,
        kind="nth_weekday",
    ),
    # --- October ---
    HolidayDefinition(
        "national-vodka-day", "National Vodka Day", _rel("vodka", boost=1.5), month=10, day=4
    ),
    HolidayDefinition(
        "columbus-day",
        "Columbus Day / Indigenous Peoples' Day",
        _rel(boost=1.0),
        month=10,
        weekday=MONDAY,
        nth=2,
        kind="nth_weekday",
    ),
    HolidayDefinition(
        "halloween",
        "Halloween",
        _rel("vodka", "rum", boost=1.4, notes="Themed cocktails; keep it strictly 21+ framed"),
        month=10,
        day=31,
    ),
    # --- November ---
    HolidayDefinition("veterans-day", "Veterans Day", _rel(boost=1.0), month=11, day=11),
    HolidayDefinition(
        "blackout-wednesday",
        "Thanksgiving Eve ('Blackout Wednesday')",
        _rel(
            "beer",
            "whiskey",
            boost=1.8,
            notes=(
                "One of the biggest bar nights of the year. Do NOT reference the nickname's "
                "overconsumption connotation — frame as 'the night before Thanksgiving'."
            ),
        ),
        month=11,
        weekday=THURSDAY,
        nth=4,
        offset_days=-1,
        kind="nth_weekday",
    ),
    HolidayDefinition(
        "thanksgiving",
        "Thanksgiving",
        _rel("wine", boost=1.9, notes="Food pairing is the strongest angle of the year"),
        month=11,
        weekday=THURSDAY,
        nth=4,
        kind="nth_weekday",
    ),
    HolidayDefinition(
        "black-friday",
        "Black Friday",
        _rel(boost=1.5, notes="Deal and gift-set messaging"),
        month=11,
        weekday=THURSDAY,
        nth=4,
        offset_days=1,
        kind="nth_weekday",
    ),
    # --- December ---
    HolidayDefinition(
        "christmas-eve", "Christmas Eve", _rel("wine", "whiskey", boost=1.7), month=12, day=24
    ),
    HolidayDefinition("christmas-day", "Christmas Day", _rel("wine", boost=1.5), month=12, day=25),
    HolidayDefinition(
        "new-years-eve",
        "New Year's Eve",
        _rel(
            "wine",
            "vodka",
            boost=2.0,
            notes="Champagne and sparkling peak; the year's biggest night",
        ),
        month=12,
        day=31,
    ),
)


def holidays_for_year(year: int) -> Iterator[tuple[HolidayDefinition, date]]:
    for definition in HOLIDAYS:
        yield definition, definition.observed_on(year)
