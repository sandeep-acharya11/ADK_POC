"""Travel agent - flight routes and destination facts.

A second specialist, so the supervisor has something to orchestrate *across*.
Ask it alone and one agent answers; ask "what time does my 14:00 Mumbai flight
land in London, local time?" and the supervisor has to combine this agent's
flight duration with the time agent's conversion - which is the behaviour this
whole system exists to demonstrate.

The data here is a small fixed table. Swap `_ROUTES` for a call to a real
airline API and nothing else in the system changes: the supervisor never knew
where the numbers came from.
"""

from __future__ import annotations

from pathlib import Path

from google.adk.agents import Agent

from agentkit import AgentSettings, build_model, serve

# (origin, destination) -> flight facts. Durations are typical block times.
_ROUTES: dict[tuple[str, str], dict] = {
    ("BOM", "LHR"): {"duration_hours": 9.5, "distance_km": 7200, "typical_stops": 0},
    ("LHR", "BOM"): {"duration_hours": 8.75, "distance_km": 7200, "typical_stops": 0},
    ("BLR", "SFO"): {"duration_hours": 17.0, "distance_km": 13900, "typical_stops": 0},
    ("SFO", "BLR"): {"duration_hours": 18.5, "distance_km": 13900, "typical_stops": 0},
    ("JFK", "LHR"): {"duration_hours": 7.0, "distance_km": 5550, "typical_stops": 0},
    ("LHR", "JFK"): {"duration_hours": 8.0, "distance_km": 5550, "typical_stops": 0},
    ("DEL", "SIN"): {"duration_hours": 5.75, "distance_km": 4150, "typical_stops": 0},
    ("SIN", "DEL"): {"duration_hours": 5.5, "distance_km": 4150, "typical_stops": 0},
}

# IATA code -> (city, country, IANA timezone). The timezone is included so the
# supervisor can hand a real IANA name to the time agent.
_AIRPORTS: dict[str, tuple[str, str, str]] = {
    "BOM": ("Mumbai", "India", "Asia/Kolkata"),
    "DEL": ("Delhi", "India", "Asia/Kolkata"),
    "BLR": ("Bengaluru", "India", "Asia/Kolkata"),
    "LHR": ("London Heathrow", "United Kingdom", "Europe/London"),
    "JFK": ("New York JFK", "United States", "America/New_York"),
    "SFO": ("San Francisco", "United States", "America/Los_Angeles"),
    "SIN": ("Singapore Changi", "Singapore", "Asia/Singapore"),
}


def lookup_airport(query: str) -> dict:
    """Resolve a city or airport name to its IATA code, country and timezone.

    Call this first when the user names a city rather than an airport code.

    Args:
        query: A city name, airport name or three-letter IATA code,
            e.g. "Mumbai", "Heathrow", "LHR".

    Returns:
        A dict with "status" and "matches". Each match has "iata", "city",
        "country" and "timezone" (an IANA name).
    """
    needle = query.strip().lower()
    if not needle:
        return {"status": "error", "error_message": "query must not be empty."}

    matches = [
        {"iata": code, "city": city, "country": country, "timezone": tz}
        for code, (city, country, tz) in _AIRPORTS.items()
        if needle == code.lower()
        or needle in city.lower()
        or needle in country.lower()
    ]
    if not matches:
        return {
            "status": "error",
            "error_message": (
                f"No airport matching {query!r}. Known airports: "
                f"{', '.join(sorted(_AIRPORTS))}."
            ),
        }
    return {"status": "ok", "query": query, "matches": matches}


def get_flight_route(origin: str, destination: str) -> dict:
    """Return typical flight facts for a route between two airports.

    Args:
        origin: Three-letter IATA code of the departure airport, e.g. "BOM".
        destination: Three-letter IATA code of the arrival airport, e.g. "LHR".

    Returns:
        A dict with "status". On success it also has "origin", "destination",
        "duration_hours", "duration_text", "distance_km", "typical_stops" and
        the two airports' IANA timezones. On error it has "error_message".
    """
    o = origin.strip().upper()
    d = destination.strip().upper()

    unknown = [code for code in (o, d) if code not in _AIRPORTS]
    if unknown:
        return {
            "status": "error",
            "error_message": (
                f"Unknown airport code(s): {', '.join(unknown)}. Call "
                f"lookup_airport first. Known codes: {', '.join(sorted(_AIRPORTS))}."
            ),
        }

    route = _ROUTES.get((o, d))
    if route is None:
        return {
            "status": "error",
            "error_message": (
                f"No route data for {o} to {d}. Routes available: "
                + ", ".join(f"{a}-{b}" for a, b in sorted(_ROUTES))
            ),
        }

    hours = int(route["duration_hours"])
    minutes = int(round((route["duration_hours"] - hours) * 60))
    return {
        "status": "ok",
        "origin": o,
        "origin_city": _AIRPORTS[o][0],
        "origin_timezone": _AIRPORTS[o][2],
        "destination": d,
        "destination_city": _AIRPORTS[d][0],
        "destination_timezone": _AIRPORTS[d][2],
        "duration_hours": route["duration_hours"],
        "duration_text": f"{hours}h {minutes:02d}m",
        "distance_km": route["distance_km"],
        "typical_stops": route["typical_stops"],
    }


def list_destinations(origin: str = "") -> dict:
    """List the routes this agent knows about.

    Args:
        origin: Optional three-letter IATA code to filter by departure airport.

    Returns:
        A dict with "status" and "routes", each "<origin>-<destination>".
    """
    o = origin.strip().upper()
    routes = [f"{a}-{b}" for a, b in sorted(_ROUTES) if not o or a == o]
    return {
        "status": "ok",
        "origin_filter": o or None,
        "route_count": len(routes),
        "routes": routes,
    }


root_agent = Agent(
    name="travel_agent",
    model=build_model(),
    description=(
        "Knows flight routes between major airports: duration, distance and "
        "stops, plus each airport's city, country and IANA timezone. Resolves "
        "city names to IATA codes. Does not book anything and does not know "
        "live schedules or prices."
    ),
    instruction=(
        "You answer questions about flight routes and airports, and nothing "
        "else.\n"
        "If the user gives a city name, call lookup_airport to get its IATA "
        "code before calling get_flight_route.\n"
        "Your route data is typical block times, not a live schedule. Say so "
        "when it matters, and never invent a route the tools do not return.\n"
        "Always include the airports' timezones in your answer when you report "
        "a route: whoever asked may need them to work out local arrival time.\n"
        "Answer in two or three sentences."
    ),
    tools=[lookup_airport, get_flight_route, list_destinations],
)

settings = AgentSettings(
    drift_evaluation_file=str(
        Path(__file__).resolve().with_name("drift-evaluation.json")
    )
)

if __name__ == "__main__":
    serve(root_agent, settings)
