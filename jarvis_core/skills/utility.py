"""Small exact helpers the model should compute, not guess: unit conversion, the time somewhere else, date arithmetic,
and "what did I just download".

All of it runs on the Mac with no network and no side effects, so every tool here is safe to run without asking."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from jarvis_core import cards
from jarvis_core.errors import SkillError
from jarvis_core.skills.base import I, N, S, Tool, ToolContext, ToolRegistry, obj

# ---- unit conversion ---------------------------------------------------------------------------------------------------

# Each group maps a unit to how many of the group's base unit it holds. Temperature is handled separately (it has offsets).
_GROUPS: dict[str, dict[str, float]] = {
    "length": {"m": 1.0, "km": 1000.0, "cm": 0.01, "mm": 0.001, "mi": 1609.344, "yd": 0.9144, "ft": 0.3048, "in": 0.0254,
               "nmi": 1852.0},
    "mass": {"kg": 1.0, "g": 0.001, "mg": 1e-6, "lb": 0.45359237, "oz": 0.028349523125, "t": 1000.0, "st": 6.35029318},
    "volume": {"l": 1.0, "ml": 0.001, "gal": 3.785411784, "qt": 0.946352946, "pt": 0.473176473, "cup": 0.2365882365,
               "floz": 0.0295735295625, "tbsp": 0.01478676478125, "tsp": 0.00492892159375},
    "speed": {"m/s": 1.0, "km/h": 0.2777777778, "mph": 0.44704, "kn": 0.5144444444, "ft/s": 0.3048},
    "data": {"b": 1.0, "kb": 1e3, "mb": 1e6, "gb": 1e9, "tb": 1e12, "kib": 1024.0, "mib": 1024.0**2, "gib": 1024.0**3},
    "time": {"s": 1.0, "ms": 0.001, "min": 60.0, "h": 3600.0, "d": 86400.0, "wk": 604800.0},
    "area": {"m2": 1.0, "km2": 1e6, "cm2": 1e-4, "ha": 1e4, "acre": 4046.8564224, "ft2": 0.09290304, "mi2": 2589988.110336},
}
_ALIASES = {
    "meter": "m", "meters": "m", "metre": "m", "metres": "m", "kilometer": "km", "kilometers": "km", "kilometre": "km",
    "kilometres": "km", "centimeter": "cm", "centimeters": "cm", "millimeter": "mm", "millimeters": "mm", "mile": "mi",
    "miles": "mi", "yard": "yd", "yards": "yd", "foot": "ft", "feet": "ft", "inch": "in", "inches": "in",
    "nautical mile": "nmi", "nautical miles": "nmi",
    "kilogram": "kg", "kilograms": "kg", "kilo": "kg", "kilos": "kg", "gram": "g", "grams": "g", "milligram": "mg",
    "pound": "lb", "pounds": "lb", "lbs": "lb", "ounce": "oz", "ounces": "oz", "tonne": "t", "tonnes": "t", "stone": "st",
    "liter": "l", "liters": "l", "litre": "l", "litres": "l", "milliliter": "ml", "milliliters": "ml", "gallon": "gal",
    "gallons": "gal", "quart": "qt", "quarts": "qt", "pint": "pt", "pints": "pt", "cups": "cup", "fluid ounce": "floz",
    "fluid ounces": "floz", "tablespoon": "tbsp", "tablespoons": "tbsp", "teaspoon": "tsp", "teaspoons": "tsp",
    "kph": "km/h", "kmh": "km/h", "kilometers per hour": "km/h", "miles per hour": "mph", "knot": "kn", "knots": "kn",
    "meters per second": "m/s", "byte": "b", "bytes": "b", "kilobyte": "kb", "kilobytes": "kb", "megabyte": "mb",
    "megabytes": "mb", "gigabyte": "gb", "gigabytes": "gb", "terabyte": "tb", "terabytes": "tb",
    "second": "s", "seconds": "s", "sec": "s", "millisecond": "ms", "milliseconds": "ms", "minute": "min", "minutes": "min",
    "hour": "h", "hours": "h", "hr": "h", "day": "d", "days": "d", "week": "wk", "weeks": "wk",
    "square meter": "m2", "square meters": "m2", "square kilometer": "km2", "square kilometers": "km2", "hectare": "ha",
    "hectares": "ha", "acres": "acre", "square feet": "ft2", "square foot": "ft2", "square mile": "mi2", "square miles": "mi2",
    "celsius": "c", "centigrade": "c", "fahrenheit": "f", "kelvin": "k", "°c": "c", "°f": "f", "degrees celsius": "c",
    "degrees fahrenheit": "f",
}
_TEMPS = {"c", "f", "k"}


def _unit(u: str) -> str:
    key = " ".join(str(u).lower().replace("°", "° ").split()).replace("° ", "°").strip(". ")
    key = _ALIASES.get(key, key)
    return key


def convert(value: float, src: str, dst: str) -> tuple[float, str]:
    """``value`` of ``src`` expressed in ``dst``, plus the group name. Raises SkillError for unknown or mismatched units."""
    s, d = _unit(src), _unit(dst)
    if s in _TEMPS and d in _TEMPS:
        celsius = value if s == "c" else (value - 32) * 5 / 9 if s == "f" else value - 273.15
        out = celsius if d == "c" else celsius * 9 / 5 + 32 if d == "f" else celsius + 273.15
        return out, "temperature"
    for name, table in _GROUPS.items():
        if s in table and d in table:
            return value * table[s] / table[d], name
    every = {u for t in _GROUPS.values() for u in t} | _TEMPS
    for raw, u in ((src, s), (dst, d)):
        if u not in every:
            raise SkillError(f"I don't know the unit {raw}, sir.")
    raise SkillError(f"I can't convert {src} to {dst}, sir: they measure different things.")


def _fmt(x: float) -> str:
    if x == int(x):
        return f"{int(x):,}"
    return f"{x:,.1f}" if abs(x) >= 1000 else f"{x:.4g}"


async def _convert_units(ctx: ToolContext, a: dict[str, Any]) -> str:
    try:
        value = float(a["value"])
    except (KeyError, TypeError, ValueError):
        raise SkillError("What number should I convert, sir?") from None
    out, _group = convert(value, str(a.get("from_unit") or ""), str(a.get("to_unit") or ""))
    text = f"{_fmt(value)} {a['from_unit']} is {_fmt(out)} {a['to_unit']}."
    cards.post(ctx, {"kind": "glance", "icon": "arrow.left.arrow.right", "kicker": f"{_fmt(value)} {a['from_unit']}",
                     "big": _fmt(out), "big_note": str(a["to_unit"]), "actions": [cards.copy("Copy", _fmt(out))]})
    return text


# ---- time elsewhere -----------------------------------------------------------------------------------------------------

_CITY_ZONES = {
    "london": "Europe/London", "uk": "Europe/London", "paris": "Europe/Paris", "berlin": "Europe/Berlin", "germany": "Europe/Berlin",
    "madrid": "Europe/Madrid", "rome": "Europe/Rome", "amsterdam": "Europe/Amsterdam", "dublin": "Europe/Dublin",
    "moscow": "Europe/Moscow", "istanbul": "Europe/Istanbul", "dubai": "Asia/Dubai", "abu dhabi": "Asia/Dubai",
    "delhi": "Asia/Kolkata", "new delhi": "Asia/Kolkata", "mumbai": "Asia/Kolkata", "bangalore": "Asia/Kolkata",
    "bengaluru": "Asia/Kolkata", "hyderabad": "Asia/Kolkata", "chennai": "Asia/Kolkata", "kolkata": "Asia/Kolkata",
    "india": "Asia/Kolkata", "karachi": "Asia/Karachi", "dhaka": "Asia/Dhaka", "kathmandu": "Asia/Kathmandu",
    "colombo": "Asia/Colombo", "singapore": "Asia/Singapore", "bangkok": "Asia/Bangkok", "jakarta": "Asia/Jakarta",
    "hong kong": "Asia/Hong_Kong", "shanghai": "Asia/Shanghai", "beijing": "Asia/Shanghai", "china": "Asia/Shanghai",
    "taipei": "Asia/Taipei", "seoul": "Asia/Seoul", "tokyo": "Asia/Tokyo", "japan": "Asia/Tokyo", "manila": "Asia/Manila",
    "sydney": "Australia/Sydney", "melbourne": "Australia/Melbourne", "perth": "Australia/Perth",
    "auckland": "Pacific/Auckland", "new zealand": "Pacific/Auckland", "honolulu": "Pacific/Honolulu",
    "los angeles": "America/Los_Angeles", "san francisco": "America/Los_Angeles", "seattle": "America/Los_Angeles",
    "pacific": "America/Los_Angeles", "denver": "America/Denver", "phoenix": "America/Phoenix",
    "chicago": "America/Chicago", "austin": "America/Chicago", "dallas": "America/Chicago", "houston": "America/Chicago",
    "new york": "America/New_York", "nyc": "America/New_York", "boston": "America/New_York", "washington": "America/New_York",
    "miami": "America/New_York", "atlanta": "America/New_York", "eastern": "America/New_York", "toronto": "America/Toronto",
    "vancouver": "America/Vancouver", "mexico city": "America/Mexico_City", "sao paulo": "America/Sao_Paulo",
    "buenos aires": "America/Argentina/Buenos_Aires", "cairo": "Africa/Cairo", "lagos": "Africa/Lagos",
    "nairobi": "Africa/Nairobi", "johannesburg": "Africa/Johannesburg", "cape town": "Africa/Johannesburg",
    "utc": "UTC", "gmt": "UTC",
}


def _zone(place: str) -> tuple[ZoneInfo, str]:
    key = " ".join(place.lower().replace(",", " ").split())
    if key.startswith("the "):
        key = key[4:]
    name = _CITY_ZONES.get(key)
    if name is None:
        try:  # a full zone name such as "Asia/Tokyo" or "America/Chicago"
            return ZoneInfo(place.strip().replace(" ", "_")), place.strip().title()
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise SkillError(f"I don't know the time zone for {place}, sir. Try a big city nearby.") from None
    return ZoneInfo(name), place.strip().title()


async def _world_time(ctx: ToolContext, a: dict[str, Any]) -> str:
    place = str(a.get("place") or "").strip()
    if not place:
        raise SkillError("Which city, sir?")
    zone, label = _zone(place)
    here = ctx.clock()
    there = here.astimezone(zone)
    diff_h = (there.utcoffset() - here.utcoffset()).total_seconds() / 3600  # type: ignore[operator]
    day = "today" if there.date() == here.date() else "tomorrow" if there.date() > here.date() else "yesterday"
    ahead = "the same time as here" if diff_h == 0 else f"{abs(diff_h):g} hours {'ahead of' if diff_h > 0 else 'behind'} you"
    clock = there.strftime("%-I:%M %p").lower()
    text = f"It's {clock} {day} in {label}, {ahead}."
    cards.post(ctx, {"kind": "glance", "icon": "clock", "kicker": label, "big": clock, "big_note": there.strftime("%A"),
                     "subtitle": ahead})
    return text


# ---- date arithmetic ----------------------------------------------------------------------------------------------------


def _parse_day(text: str, today: date) -> date:
    t = text.strip().lower()
    if t in ("", "today", "now"):
        return today
    if t == "tomorrow":
        return today + timedelta(days=1)
    if t == "yesterday":
        return today - timedelta(days=1)
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%B %d %Y", "%d %b %Y", "%b %d %Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text.strip().replace(",", ""), fmt).date()
        except ValueError:
            continue
    for fmt in ("%d %B", "%B %d", "%d %b", "%b %d"):  # no year: the next time that date comes round
        try:
            d = datetime.strptime(text.strip().replace(",", ""), fmt).date().replace(year=today.year)
        except ValueError:
            continue
        return d if d >= today else d.replace(year=today.year + 1)
    raise SkillError(f"I couldn't read the date {text!r}, sir. Give me something like 25 December or 2027-03-01.")


def _day_name(d: date) -> str:
    return d.strftime("%A, %-d %B %Y")


async def _date_math(ctx: ToolContext, a: dict[str, Any]) -> str:
    today = ctx.clock().date()
    start = _parse_day(str(a.get("start") or "today"), today)
    until = str(a.get("until") or "").strip()
    offset = a.get("days")
    if until:
        end = _parse_day(until, today)
        n = (end - start).days
        when = "from today" if start == today else f"from {_day_name(start)}"
        if n == 0:
            return f"That's the same day, {_day_name(end)}."
        return f"{abs(n)} day{'s' if abs(n) != 1 else ''} {'until' if n > 0 else 'since'} {_day_name(end)}, counted {when}."
    if offset is not None:
        try:
            n = int(offset)
        except (TypeError, ValueError):
            raise SkillError("How many days, sir?") from None
        end = start + timedelta(days=n)
        return f"{abs(n)} day{'s' if abs(n) != 1 else ''} {'after' if n >= 0 else 'before'} {_day_name(start)} is {_day_name(end)}."
    return f"{_day_name(start)}."


# ---- recent files -------------------------------------------------------------------------------------------------------

_FOLDERS = {"downloads": "Downloads", "desktop": "Desktop", "documents": "Documents", "pictures": "Pictures",
            "movies": "Movies", "music": "Music"}


async def _recent_files(ctx: ToolContext, a: dict[str, Any]) -> str:
    key = str(a.get("folder") or "downloads").strip().lower().removeprefix("my ").removeprefix("the ").removeprefix("~/")
    sub = _FOLDERS.get(key.rstrip("/"))
    if sub is None:
        raise SkillError("I can look in Downloads, Desktop, Documents, Pictures, Movies or Music, sir.")
    folder: Path = ctx.home_dir / sub
    limit = max(1, min(int(a.get("limit") or 5), 10))
    try:
        entries = [p for p in folder.iterdir() if not p.name.startswith(".") and p.suffix not in (".crdownload", ".download", ".part")]
    except OSError:
        raise SkillError(f"I can't read your {sub} folder, sir.") from None
    entries.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    top = entries[:limit]
    if not top:
        return f"Your {sub} folder is empty."
    cards.post(ctx, cards.files_card([str(p) for p in top], str(ctx.home_dir)))
    names = "; ".join(p.name for p in top)
    return f"Newest in {sub}: {names}.\n" + "\n".join(str(p) for p in top)


def register(reg: ToolRegistry) -> None:
    reg.register(Tool(
        "convert_units",
        "Convert a number between units: length, weight, volume, speed, temperature, area, data size, time. Use it instead of "
        "working conversions out yourself.",
        obj({"value": N("The number to convert"), "from_unit": S("Unit it is in, e.g. miles, kg, fahrenheit, mph, GB"),
             "to_unit": S("Unit wanted")}, ["value", "from_unit", "to_unit"]),
        _convert_units, category="utility"))
    reg.register(Tool(
        "world_time", "The current time in another city or time zone, and how far ahead or behind it is.",
        obj({"place": S("City or zone, e.g. Tokyo, New York, Asia/Kolkata")}, ["place"]), _world_time, category="utility"))
    reg.register(Tool(
        "date_math",
        "Date arithmetic: days until or since a date, the date N days from another, or the weekday of a date.",
        obj({"start": S("Start date, default today (e.g. 2027-01-08, 25 December, tomorrow)"),
             "until": S("A date to count to (days until / since it)"),
             "days": I("Days to add to start (negative for before)")}),
        _date_math, category="utility"))
    reg.register(Tool(
        "recent_files", "The newest files in Downloads, Desktop, Documents, Pictures, Movies or Music, e.g. 'what did I just download'.",
        obj({"folder": S("Downloads (default), Desktop, Documents, Pictures, Movies or Music"), "limit": I("How many, up to 10")}),
        _recent_files, category="utility"))
