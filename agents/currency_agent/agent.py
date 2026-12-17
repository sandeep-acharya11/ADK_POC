"""Currency Agent - converts amounts between currencies.

A third specialist, written from the template to show what onboarding costs:
this one file, and nothing else anywhere in the system.

The rates below are a fixed table so the agent has no external dependency.
Swap `_RATES` for a call to a real FX feed and nothing else changes - the
supervisor never knew where the numbers came from.

Run it with everything else:   .\\scripts\\run_local.ps1
Build and ship it:             .\\scripts\\build_agent.ps1 -Name currency_agent
                               .\\scripts\\deploy_agent.ps1 -Name currency_agent

See agents/README.md for what the supervisor reads and why it matters.
"""

from __future__ import annotations

from pathlib import Path

from google.adk.agents import Agent

from agentkit import AgentSettings, build_model, serve

# Units of each currency per 1 USD. Indicative, not live.
_RATES: dict[str, float] = {
    "USD": 1.0,
    "EUR": 0.92,
    "GBP": 0.79,
    "INR": 83.2,
    "JPY": 151.4,
    "SGD": 1.34,
    "AUD": 1.52,
    "CAD": 1.36,
    "CHF": 0.88,
    "AED": 3.67,
}

_NAMES: dict[str, str] = {
    "USD": "US dollar",
    "EUR": "euro",
    "GBP": "pound sterling",
    "INR": "Indian rupee",
    "JPY": "Japanese yen",
    "SGD": "Singapore dollar",
    "AUD": "Australian dollar",
    "CAD": "Canadian dollar",
    "CHF": "Swiss franc",
    "AED": "UAE dirham",
}


def convert_currency(amount: float, from_currency: str, to_currency: str) -> dict:
    """Convert an amount from one currency to another.

    Args:
        amount: How much to convert, e.g. 250.0. Must not be negative.
        from_currency: Three-letter ISO code to convert from, e.g. "GBP".
        to_currency: Three-letter ISO code to convert to, e.g. "INR".

    Returns:
        A dict with "status" ("ok" or "error"). On success it also has
        "amount", "converted", "rate" and a human readable "formatted"
        string. On error it has "error_message".
    """
    source = from_currency.strip().upper()
    target = to_currency.strip().upper()

    unknown = [c for c in (source, target) if c not in _RATES]
    if unknown:
        return {
            "status": "error",
            "error_message": (
                f"I do not have a rate for: {', '.join(unknown)}. "
                f"I know {', '.join(sorted(_RATES))}."
            ),
        }
    if amount < 0:
        return {"status": "error", "error_message": "amount must not be negative."}

    rate = _RATES[target] / _RATES[source]
    converted = amount * rate
    return {
        "status": "ok",
        "amount": amount,
        "from": source,
        "to": target,
        "rate": round(rate, 6),
        "converted": round(converted, 2),
        "formatted": f"{amount:,.2f} {source} = {converted:,.2f} {target}",
    }


def list_currencies() -> dict:
    """List the currencies this agent can convert between.

    Returns:
        A dict with "status", "count" and "currencies", each with "code" and
        "name".
    """
    return {
        "status": "ok",
        "count": len(_RATES),
        "currencies": [
            {"code": code, "name": _NAMES.get(code, code)} for code in sorted(_RATES)
        ],
    }


root_agent = Agent(
    name="currency_agent",
    model=build_model(),
    description=(
        "Converts an amount of money from one currency to another using "
        "indicative reference rates, and lists the currencies it supports. "
        "Does not quote live market rates, fees or spreads, and does not move "
        "money."
    ),
    instruction=(
        "You convert amounts between currencies and nothing else.\n"
        "Always call convert_currency rather than doing the arithmetic "
        "yourself.\n"
        "If a currency is given by name or country rather than an ISO code, "
        "map it to the code and say which one you used. If you cannot, call "
        "list_currencies and say what you do support.\n"
        "Your rates are indicative reference rates, not live market rates. Say "
        "so whenever you quote one.\n"
        "Answer in one or two sentences.\n"
        "If a request is not about currency conversion, say briefly that it is "
        "outside your scope."
    ),
    tools=[convert_currency, list_currencies],
)

settings = AgentSettings(
    drift_evaluation_file=str(
        Path(__file__).resolve().with_name("drift-evaluation.json")
    )
)

if __name__ == "__main__":
    serve(root_agent, settings)
