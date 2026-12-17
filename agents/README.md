# Onboarding an agent

Written for: a developer who wants their capability callable by the supervisor.

You write `agent.py` and maintain a small `drift-evaluation.json` profile. You
do not need to touch the supervisor, its Terraform, or any other agent. Your
agent is its own container, deployed on your own schedule, and the supervisor
finds it at runtime.

---

## The 60-second version

```powershell
.\scripts\new_agent.ps1 -Name invoice            # scaffold agents\invoice_agent
# edit agents\invoice_agent\agent.py and drift-evaluation.json
.\scripts\build_agent.ps1  -Name invoice_agent -DockerHubUsername <you>
.\scripts\deploy_agent.ps1 -Name invoice_agent -DockerHubUsername <you>
```

`deploy_agent.ps1` waits until the supervisor reports your agent as live, so
when it prints a tool name, orchestration already works.

---

## How discovery actually works

Nothing registers you. You register yourself.

1. Your container starts and serves the A2A protocol, including an **agent
   card** at `/.well-known/agent-card.json` and a drift profile at
   `/.well-known/drift-evaluation.json`. The card is built by reflecting over
   your agent: its `name`, its `description`, and one skill per tool.
2. `agentkit` POSTs your `AGENT_PUBLIC_URL` to the supervisor's registry, then
   repeats every 30 seconds as a heartbeat.
3. The supervisor fetches your card and adds you to its roster.
4. On its **next** LLM request the supervisor already has a tool named after
   you. No restart, no redeploy, no code change anywhere else.

The heartbeat is what makes this survive reality: the supervisor can be
restarted, your agent can scale to zero and back, and the roster refills on its
own within one interval.

Because the contract is just an agent card, an agent written in any language or
framework works. If it serves a valid A2A card, register its URL and the
supervisor will use it.

### Mandatory: publish behavioral drift cases

Every agent needs deterministic behavioral cases. The bundled sample agents
and scaffold template each have a `drift-evaluation.json`, and `agentkit`
serves the configured profile at the well-known URL. Agents not using
`agentkit`—including agents hosted elsewhere—must serve a JSON profile at
`<agent-base-url>/.well-known/drift-evaluation.json`. Keep it alongside the
agent-card endpoint. This sidecar avoids non-standard fields in the A2A card.
The supervisor sends each case as a normal A2A message and checks the response.
Without a profile the agent can still be registered and used, but its popup
will say **Not measured** and evaluation cannot run.

```json
{
  "cases": [
    {
      "id": "basic-conversion",
      "request": "Convert 100 USD to EUR using your rates.",
      "expected_contains": ["EUR"],
      "expected_any_of": ["92", "€92"]
    }
  ]
}
```

Each profile must contain 1–25 cases. Every case needs a unique, non-empty
`id`, a stable `request` no longer than 4,000 characters, and at least one of:

* `expected_contains`: strings that must all occur in the response
  (case-insensitive).
* `expected_any_of`: at least one string must occur in the response
  (case-insensitive).

Keep test prompts safe, deterministic, and representative of the advertised
capability. Avoid live dates, random values, account-specific data, or prompts
whose expected text changes with time. A perfect run is the 100% pass target;
the displayed drift scale is the percentage of cases missed. Update the cases
when the agent's intended behavior changes. The supervisor runs cases only
when an operator requests an evaluation, since every case is a real A2A
inference call. Cases must not trigger purchases, external messages, data
changes, or other side effects. The profile URL and A2A interface must both be
reachable from the supervisor; the evaluator does not currently attach
agent-specific authentication credentials.

---

## Writing the agent

The agent code is `agents/<name>_agent/agent.py`:

```python
from google.adk.agents import Agent
from agentkit import build_model, serve


def lookup_invoice(invoice_number: str) -> dict:
    """Look up an invoice by its number.

    Args:
        invoice_number: The invoice reference, e.g. "INV-2026-0042".

    Returns:
        A dict with "status" ("ok" or "error"). On success it also has
        "amount", "currency", "due_date" and "paid". On error it has
        "error_message".
    """
    ...


root_agent = Agent(
    name="invoice_agent",
    model=build_model(),
    description=(
        "Looks up invoices by number and reports amount, due date and "
        "payment status. Does not issue, edit or pay invoices."
    ),
    instruction=(
        "You answer questions about invoices and nothing else. Always call a "
        "tool; never answer from memory. If an invoice is not found, say so "
        "plainly rather than guessing."
    ),
    tools=[lookup_invoice],
)


if __name__ == "__main__":
    serve(root_agent)
```

### Three things a language model reads

These are your public API, not internal notes. Get them wrong and the
supervisor routes the wrong work to you, or none at all.

| What | Who reads it | Write it so that... |
|---|---|---|
| `description` | the **supervisor**, to decide whether a request is yours | it names the capability in the words a user would use, **and names what you do not do** |
| tool docstrings + type hints | **your own** model, as the tool schema | each argument is unambiguous from its description alone |
| `instruction` | **your own** model, every turn | it says what to answer, to prefer tools over memory, and what to do when out of scope |

The "does not" half of a description does real work. `"Does not issue, edit or
pay invoices"` is what stops the supervisor sending you "pay INV-2026-0042".

### Using a custom agent card

By default, `agentkit` builds the card from `root_agent`. To supply a prebuilt
JSON card, place it next to `agent.py` and define module-level settings:

```python
from agentkit import AgentSettings

settings = AgentSettings(agent_card="agent-card.json")
```

When launched with `python -m agentkit`, the relative path is resolved from the
agent module's directory. The card URL serves the supplied JSON as-is, including
custom fields; standard A2A tags belong in each skill's `tags` array. Set the
`supportedInterfaces` URL to the address callers use to reach this deployment.

### Your agent has no memory

Each delegation is a fresh task. You get one self-contained request and never
see the conversation. Do not write instructions that refer to "the previous
question" - there isn't one.

### Returning results

Return a dict with a `status` key. `{"status": "error", "error_message": "..."}`
travels all the way back to the user through the supervisor, so write the
message for a human to read.

---

## Running it locally

Against a supervisor on port 8080:

```powershell
$env:AGENT_MODULE      = 'agents.invoice_agent.agent'
$env:PORT              = '8090'
$env:AGENT_PUBLIC_URL  = 'http://127.0.0.1:8090'
$env:SUPERVISOR_URL    = 'http://127.0.0.1:8080'
python -m agentkit
```

Or start everything at once - the supervisor and every agent in `agents/`:

```powershell
.\scripts\run_local.ps1
```

Check your card directly:

```powershell
curl http://127.0.0.1:8090/.well-known/agent-card.json
```

If the card looks right but the supervisor does not see you, the problem is
almost always `AGENT_PUBLIC_URL`: it must be the address the **supervisor**
would use, not the one you type into your own browser.

---

## Shipping it

```powershell
.\scripts\build_agent.ps1  -Name invoice_agent -DockerHubUsername <you>
```

Add `invoice_agent` to the `agents` map in `terraform/terraform.tfvars`, using
the `:latest` image reference pushed above, then deploy:

```powershell
.\scripts\deploy_agent.ps1 -Name invoice_agent -DockerHubUsername <you>
```

* One shared `agents/Dockerfile` builds every agent, selected by
  `--build-arg AGENT_DIR`. You never write a Dockerfile.
* The build context is the repository root, because the image needs your folder
  and the shared `agentkit`. What comes out contains neither the supervisor nor
  any other agent.
* Terraform creates the Container App in the same environment as the
  supervisor and configures its self-registration URL. `deploy_agent.ps1`
  applies Terraform before waiting for the agent to appear in the registry.

Set `internal = true` on the agent's `agents` map entry to keep it private to
the Container Apps environment. The supervisor still reaches it; the internet
does not.

Extra Python dependencies go in `agents/<name>_agent/requirements.txt`. The
shared Dockerfile appends that file to the common list.

---

## Operating it

```powershell
.\scripts\register_agent.ps1 -List                    # what the supervisor sees
.\scripts\register_agent.ps1 -AgentUrl https://...    # register by hand
.\scripts\register_agent.ps1 -Remove invoice_agent    # remove
```

Removing an agent that is still running and still heartbeating only lasts until
its next heartbeat. Stop the agent to retire it.

### When it does not show up

| Symptom | Cause |
|---|---|
| Agent logs `Supervisor at ... not reachable yet` | `SUPERVISOR_URL` is wrong, or the supervisor is not up. It retries with backoff; nothing is lost. |
| Supervisor logs `could not reach <url>` | `AGENT_PUBLIC_URL` is not reachable *from the supervisor*. The usual cause is `localhost` or a published port instead of the service name and container port. |
| Registration refused with HTTP 401 | `REGISTRY_TOKEN` differs between the agent and the supervisor. |
| Listed, but status `unreachable` | It registered once and later stopped answering. Check the agent's own logs. |

---

## Files

| Path | What it is |
|---|---|
| `agents/_template/` | What `new_agent.ps1` copies. Edit it to change what every new agent starts from. |
| `agents/Dockerfile` | The one Dockerfile, shared by every agent. |
| `agents/requirements.txt` | Base dependencies for every agent. |
| `agents/time_agent/` | Working example: dates, times, timezone conversion. |
| `agents/travel_agent/` | Working example: flight routes and airports. |
| `agents/currency_agent/` | Working example, written from this template - read it to see what a finished one looks like. |
| `agentkit/` | `serve()`, self-registration, health probes. The code you do not have to write. |
