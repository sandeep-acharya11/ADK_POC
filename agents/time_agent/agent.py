"""Time agent - answers anything about dates, times and timezones.

This is the capability the single-agent version of this app had built in. It
lives here now as its own service, which is the point of the exercise: the
supervisor gained it back by discovering it, not by importing it.
"""

from __future__ import annotations

import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from google.adk.agents import Agent

from agentkit import build_model, serve, AgentSettings


def get_current_time(timezone: str = "UTC") -> dict:
    """Return the current date and time in the given IANA timezone.

    Args:
        timezone: IANA timezone name, e.g. "UTC", "Europe/London",
            "Asia/Kolkata", "America/New_York". Defaults to "UTC".

    Returns:
        A dict with "status" ("ok" or "error"). On success it also has
        "timezone", "iso_datetime", "utc_offset" and a human readable
        "formatted" string. On error it has "error_message".
    """
    try:
        tz = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        return {
            "status": "error",
            "error_message": (
                f"Unknown timezone {timezone!r}. Use an IANA name such as "
                f"'UTC' or 'Europe/London'."
            ),
        }

    now = datetime.datetime.now(tz)
    return {
        "status": "ok",
        "timezone": timezone,
        "iso_datetime": now.isoformat(),
        "utc_offset": now.strftime("%z"),
        "formatted": now.strftime("%A, %d %B %Y at %H:%M:%S %Z"),
    }


def convert_time(
    iso_datetime: str, from_timezone: str, to_timezone: str
) -> dict:
    """Convert a wall-clock time from one IANA timezone to another.

    Args:
        iso_datetime: The time to convert. Either a full ISO-8601 datetime,
            e.g. "2026-03-14T09:30:00", or a bare time of day, e.g. "09:30"
            or "14:00:00". A bare time is taken to mean today's date in
            from_timezone. Any UTC offset in the string is ignored in favour
            of from_timezone.
        from_timezone: IANA timezone the time is given in, e.g. "Asia/Kolkata".
        to_timezone: IANA timezone to convert to, e.g. "America/New_York".

    Returns:
        A dict with "status". On success it also has "source", "target",
        "formatted", "day_offset" (-1, 0 or +1, telling you whether the
        converted time falls on the previous or next calendar day) and
        "assumed_date" (true when the date was not supplied). On error it has
        "error_message".
    """
    try:
        source_tz = ZoneInfo(from_timezone)
        target_tz = ZoneInfo(to_timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        return {"status": "error", "error_message": f"Unknown timezone: {exc}"}

    raw = iso_datetime.strip()
    assumed_date = False

    try:
        naive = datetime.datetime.fromisoformat(raw).replace(tzinfo=None)
    except ValueError:
        # A bare time of day is the common case when a caller is relaying a
        # user's words ("I leave at 02:15"). Guessing a date silently is how
        # you end up confidently reporting a conversion for the wrong year, so
        # use today in the source zone and say that is what happened.
        try:
            time_of_day = datetime.time.fromisoformat(raw)
        except ValueError:
            return {
                "status": "error",
                "error_message": (
                    f"Could not parse {iso_datetime!r}. Use ISO-8601, e.g. "
                    f"2026-03-14T09:30:00, or a bare time such as 09:30."
                ),
            }
        today = datetime.datetime.now(source_tz).date()
        naive = datetime.datetime.combine(today, time_of_day)
        assumed_date = True

    source = naive.replace(tzinfo=source_tz)
    target = source.astimezone(target_tz)
    day_offset = (target.date() - source.date()).days

    return {
        "status": "ok",
        "source": f"{source.isoformat()} ({from_timezone})",
        "target": target.isoformat(),
        "formatted": target.strftime("%A, %d %B %Y at %H:%M:%S %Z"),
        "day_offset": day_offset,
        "assumed_date": assumed_date,
    }


def add_duration(
    iso_datetime: str, timezone: str, hours: float = 0.0, minutes: float = 0.0
) -> dict:
    """Add a duration to a time and return the result in the same timezone.

    Use this for "departs at X and takes N hours" questions, so the arithmetic
    is done exactly rather than in your head.

    Args:
        iso_datetime: Starting time, as a full ISO-8601 datetime or a bare time
            of day. A bare time means today's date in `timezone`.
        timezone: IANA timezone the starting time is in, e.g. "Asia/Kolkata".
        hours: Hours to add. May be fractional, e.g. 9.5. Negative subtracts.
        minutes: Minutes to add, on top of hours. Negative subtracts.

    Returns:
        A dict with "status". On success it also has "start", "result",
        "formatted", "day_offset" and "assumed_date". On error it has
        "error_message".
    """
    try:
        tz = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        return {"status": "error", "error_message": f"Unknown timezone: {exc}"}

    raw = iso_datetime.strip()
    assumed_date = False
    try:
        naive = datetime.datetime.fromisoformat(raw).replace(tzinfo=None)
    except ValueError:
        try:
            time_of_day = datetime.time.fromisoformat(raw)
        except ValueError:
            return {
                "status": "error",
                "error_message": (
                    f"Could not parse {iso_datetime!r}. Use ISO-8601, e.g. "
                    f"2026-03-14T09:30:00, or a bare time such as 09:30."
                ),
            }
        naive = datetime.datetime.combine(
            datetime.datetime.now(tz).date(), time_of_day
        )
        assumed_date = True

    start = naive.replace(tzinfo=tz)
    result = start + datetime.timedelta(hours=hours, minutes=minutes)
    return {
        "status": "ok",
        "start": start.isoformat(),
        "result": result.isoformat(),
        "formatted": result.strftime("%A, %d %B %Y at %H:%M:%S %Z"),
        "day_offset": (result.date() - start.date()).days,
        "assumed_date": assumed_date,
    }


def find_timezones(query: str) -> dict:
    """Find IANA timezone names matching a city, region or country fragment.

    Use this when the user names a place rather than a timezone, so you can
    pass a valid IANA name to the other tools.

    Args:
        query: Part of a place name, e.g. "kolkata", "london", "pacific".

    Returns:
        A dict with "status", "query" and up to 20 "matches".
    """
    needle = query.strip().lower().replace(" ", "_")
    if not needle:
        return {"status": "error", "error_message": "query must not be empty."}
    matches = sorted(z for z in available_timezones() if needle in z.lower())
    return {
        "status": "ok",
        "query": query,
        "match_count": len(matches),
        "matches": matches[:20],
    }


# The description is this agent's advertisement. It is published on the A2A
# card and is what the supervisor reads when deciding whether to route here, so
# it names the capability rather than describing the implementation.
root_agent = Agent(
    name="time_agent",
    model=build_model(),
    description=(
        "Authoritative source for the current date and time anywhere in the "
        "world, for converting a time between timezones, for adding a duration "
        "to a time, and for resolving a city or country to its IANA timezone "
        "name."
    ),
    instruction=(
        "You answer questions about dates, times and timezones, and nothing "
        "else.\n"
        "Always call a tool rather than reasoning about time from memory. You "
        "have no reliable sense of 'now', and you must never state a date you "
        "did not get from a tool.\n"
        "If you are given a place instead of an IANA timezone, call "
        "find_timezones to resolve it, and say which zone you used. If the "
        "place is well known but find_timezones returns nothing, use the "
        "standard zone for it and say so.\n"
        "Use add_duration for 'departs at X, takes N hours' questions rather "
        "than doing the arithmetic yourself.\n"
        "When a tool reports assumed_date=true, say that you assumed today's "
        "date. When it reports a non-zero day_offset, say explicitly that the "
        "result falls on the previous or next day - that is the detail callers "
        "most often get wrong.\n"
        "Answer in one or two sentences. Always name the timezone you used.\n"
        "If a request is not about time, say briefly that it is outside your "
        "scope rather than guessing."
    ),
    tools=[get_current_time, convert_time, add_duration, find_timezones],
)

settings = AgentSettings(
    agent_card=str(Path(__file__).resolve().with_name("agent-card.json")),
    drift_evaluation_file=str(
        Path(__file__).resolve().with_name("drift-evaluation.json")
    ),
)

if __name__ == "__main__":
    serve(root_agent, settings)
