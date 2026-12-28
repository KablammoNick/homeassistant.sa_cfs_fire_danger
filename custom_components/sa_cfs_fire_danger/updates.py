"""Work out what changed between two versions of the CFS forecast.

Kept free of Home Assistant imports so it can be unit tested on its own.

A "baseline" is the forecast last reported, as JSON-friendly data:
{district_key: {"2026-10-05": {"rating", "fbi", "fire_ban"}}}.
"""
from __future__ import annotations

from datetime import date, timedelta

from .const import MAX_FORECAST_DAYS
from .parser import rating_level

FIELDS = ("rating", "fbi", "fire_ban")

RATINGS_UPDATED = "ratings_updated"
FIRE_BAN_ISSUED = "fire_ban_issued"
FIRE_BAN_LIFTED = "fire_ban_lifted"


def merge_baseline(baseline: dict, districts: dict, today: date) -> dict:
    """Return the baseline updated with the latest feed, without past dates.

    Values missing from the feed keep their old value, so a day or district that
    drops out of the feed and comes back isn't reported as a change.
    """
    merged: dict[str, dict] = {}
    for key in {*baseline, *districts}:
        days = {
            day: dict(values)
            for day, values in baseline.get(key, {}).items()
            if day >= today.isoformat()
        }
        for day, values in districts.get(key, {}).get("days", {}).items():
            if day < today:
                continue
            known = days.setdefault(day.isoformat(), dict.fromkeys(FIELDS))
            known.update({f: values[f] for f in FIELDS if values[f] is not None})
        merged[key] = days
    return merged


def _fire_ban_change(old: bool | None, new: bool | None) -> str | None:
    if new and not old:
        return "issued"
    if old and not new:
        return "lifted"
    return None


def district_update(name: str, key: str, old: dict, new: dict, today: date) -> dict | None:
    """Describe one district's forecast change, or return None if nothing changed."""
    if old == new:
        return None

    forecast = []
    for number in range(1, MAX_FORECAST_DAYS + 1):
        day = today + timedelta(days=number - 1)
        values = new.get(day.isoformat())
        if values is None:
            continue
        before = old.get(day.isoformat(), {})
        previous_rating = before.get("rating")
        forecast.append(
            {
                "day_number": number,
                "date": day.isoformat(),
                "day": day.strftime("%A"),
                **values,
                "level": rating_level(values["rating"]),
                # Only set when the rating for this date changed.
                "previous_rating": (
                    previous_rating if previous_rating != values["rating"] else None
                ),
                "fire_ban_change": _fire_ban_change(before.get("fire_ban"), values["fire_ban"]),
            }
        )
    changes = {day["fire_ban_change"] for day in forecast}
    return {
        "key": key,
        "name": name,
        "fire_ban_issued": "issued" in changes,
        "fire_ban_lifted": "lifted" in changes,
        "forecast": forecast,
    }


def find_updates(
    old: dict, new: dict, districts: dict, selected: list[str], today: date
) -> list[dict]:
    """Return an update for each selected district whose forecast changed, by name."""
    # Days that have passed since the old baseline was saved aren't changes.
    old = merge_baseline(old, {}, today)
    updates = [
        update
        for key in selected
        if key in districts
        and (
            update := district_update(
                districts[key]["name"], key, old.get(key, {}), new.get(key, {}), today
            )
        )
    ]
    return sorted(updates, key=lambda update: update["name"])


def event_type(updates: list[dict]) -> str:
    """Return the most important thing that happened in an update."""
    if any(update["fire_ban_issued"] for update in updates):
        return FIRE_BAN_ISSUED
    if any(update["fire_ban_lifted"] for update in updates):
        return FIRE_BAN_LIFTED
    return RATINGS_UPDATED
