# A supervisor-orchestrated multi-agent system on Azure Container Apps

A **supervisor agent** that takes a goal from chat, plans it, and delegates the
steps to **specialist agents it discovers at runtime over A2A** — each one a
separate container, deployed separately, owned by whoever wrote it.

Built with **Google's Agent Development Kit (ADK)**, running an **OpenAI**
model through LiteLLM, containerised, and deployed to **Azure Container Apps**
with **Terraform**.

```
                                                  ┌─────────────────────────┐
                                             ┌───►│ time_agent   (own image)│
                                             │    └─────────────────────────┘
Browser ──► Supervisor ──┬── plan            │    ┌─────────────────────────┐
            (Container   │                   ├───►│ travel_agent (own image)│
             App)        ├── delegate ───────┤    └─────────────────────────┘
                         │     over A2A      │    ┌─────────────────────────┐
                         └── synthesize      ├───►│ currency_agent          │
                                             │    └─────────────────────────┘
                   ┌───────────────┐         │    ┌─────────────────────────┐
                   │ agent registry│◄────────┴────│ yours, next             │
                   └───────────────┘   self-      └─────────────────────────┘
                                    registration
```

Nothing in the supervisor names an agent. Agents announce themselves, the
supervisor reads their A2A cards, and a freshly onboarded agent is callable on
the **next message** — no restart, no redeploy, no code change.

**Contents**

1. [How it works](#1-how-it-works)
2. [Layout](#2-layout)
3. [Prerequisites](#3-prerequisites)
4. [Running locally](#4-running-locally)
5. [Onboarding an agent](#5-onboarding-an-agent)
6. [Using the API](#6-using-the-api)
7. [How the code works](#7-how-the-code-works)
8. [Running the containers locally](#8-running-the-containers-locally)
9. [Deploying to Azure](#9-deploying-to-azure)
10. [What Terraform creates](#10-what-terraform-creates)
11. [Configuration reference](#11-configuration-reference)
12. [Operating it](#12-operating-it)
13. [CI/CD sample](#13-cicd-sample)
14. [Troubleshooting](#14-troubleshooting)
15. [Before you call this production](#15-before-you-call-this-production)
16. [Verified against](#16-verified-against)

---

## 1. How it works

Four mechanisms, each doing one job. Understanding these is most of
understanding the repo.

### 1.1 The agent card is the only contract

Every agent serves `/.well-known/agent-card.json`, built by ADK from the
agent's `name`, `description` and one skill per tool. The supervisor reads that
card and nothing else. It never imports agent code, never shares a process with
an agent, and has no configuration naming one.

That is why an agent can be written by anyone, in anything, and deployed
anywhere reachable.

### 1.2 Agents register themselves

On startup an agent POSTs its own public URL to the supervisor's registry, then
repeats every 30 seconds.

The repetition is the point. It means the supervisor can restart with an empty
registry and refill it within one heartbeat; an agent can scale to zero and
re-announce itself when it comes back; and an agent that dies simply stops
heartbeating. No part of the system needs to be started in a particular order.

### 1.3 Tools are rebuilt per request, not per process

This is the hinge. ADK resolves a `BaseToolset` by calling `get_tools()`, and
with `disable_invocation_cache=True` it does so **before every LLM request**.

```python
# app/a2a_toolset.py
class A2AAgentToolset(BaseToolset):
    async def get_tools(self, readonly_context=None):
        if self._registry.version != self._cached_version:
            self._rebuild()          # one AgentTool(RemoteA2aAgent(...)) per live agent
        return list(self._tools)
```

So "discover the newly onboarded agent" is not a feature with a refresh button
behind it. The supervisor's tool list is derived from the registry every single
time it talks to the model.

### 1.4 The plan is enforced, not requested

Asking a model in a prompt to plan first produces a plan most of the time.
"Most of the time" is not a design. The supervisor's `before_tool_callback`
refuses any delegation until `record_plan` has been called, and that same hook
enforces two more rules learned from watching real turns go wrong:

| Rule | Why it exists |
|---|---|
| **Plan first** | Without it the model dives in, and a wrong first step compounds |
| **No repeats** | A model that re-asks the same agent the same question will do it forever; the second ask returns the first answer, flagged |
| **Delegation budget** | Past the budget it is told to answer with what it has — a capped honest answer beats an unbounded bill |

See [app/supervisor_agent/guardrails.py](app/supervisor_agent/guardrails.py).
Guardrail state is scoped to one invocation (`invocation_id`), so completed turns
do not reuse cached answers or delegation counts. Repeated requests are matched
after normalizing whitespace and letter case.
`RunConfig(max_llm_calls=...)` sits underneath as a backstop for loops nobody
anticipated.

---

## 2. Layout

### The supervisor

| Path | What it is |
|---|---|
| [app/supervisor_agent/agent.py](app/supervisor_agent/agent.py) | The orchestrator: live-roster instruction, `discover_agents`, `record_plan` |
| [app/supervisor_agent/guardrails.py](app/supervisor_agent/guardrails.py) | Plan-first, no-repeats, delegation budget |
| [app/registry.py](app/registry.py) | The agent registry: register, refresh, liveness, eviction |
| [app/a2a_toolset.py](app/a2a_toolset.py) | Turns the live registry into delegation tools |
| [app/chat_service.py](app/chat_service.py) | Wraps the ADK `Runner`; harvests the plan and delegation trace |
| [app/main.py](app/main.py) | FastAPI: `/api/chat`, `/api/registry/*`, health, static UI |
| [app/runtime.py](app/runtime.py) | The one registry instance, shared with `adk web` |
| [app/static/index.html](app/static/index.html) | Chat UI with the live roster and the plan, no build step |
| [app/config.py](app/config.py) | All configuration, read from environment variables |

### Agents

| Path | What it is |
|---|---|
| [agents/README.md](agents/README.md) | **The onboarding guide.** Start here to add an agent |
| [agents/_template/](agents/_template/) | What `new_agent.ps1` copies |
| [agents/Dockerfile](agents/Dockerfile) | One Dockerfile for every agent, selected by `--build-arg AGENT_DIR` |
| [agents/time_agent/](agents/time_agent/) | Example: dates, times, timezone conversion |
| [agents/travel_agent/](agents/travel_agent/) | Example: flight routes and airports |
| [agents/currency_agent/](agents/currency_agent/) | Example: currency conversion, written from the template |
| [agentkit/](agentkit/) | `serve()`, self-registration, health probes and drift-profile route |

### Everything else

| Path | What it is |
|---|---|
| [Dockerfile](Dockerfile) | The supervisor image. Contains no agent code |
| [docker-compose.yml](docker-compose.yml) | Supervisor + sample agents, each in its own container |
| [terraform/](terraform/) | The supervisor stack. Agents are **not** in it, on purpose |
| [scripts/](scripts/) | `run_local`, `new_agent`, `build_agent`, `deploy_agent`, `register_agent`, `deploy`, `destroy` |

---

## 3. Prerequisites

| Tool | Needed for | Install |
|---|---|---|
| Python 3.10+ | Local runs (the images use 3.12) | [python.org](https://www.python.org/downloads/) |
| Docker Desktop | Building and pushing images | `winget install Docker.DockerDesktop` |
| Azure CLI | Sign-in, deploying agents, logs | `winget install Microsoft.AzureCLI` |
| Terraform ≥ 1.6 | Provisioning the supervisor | `winget install HashiCorp.Terraform` |

You also need an OpenAI API key, a Docker Hub account, and an Azure
subscription where you have Contributor.

---

## 4. Running locally

### 4.1 Set your API key

```powershell
Copy-Item env.example .env
notepad .env          # set OPENAI_API_KEY
```

`.env` is gitignored. One file serves the supervisor and every local agent.

### 4.2 Start everything

```powershell
.\scripts\run_local.ps1
```

That creates `.venv` if needed, installs dependencies, starts every agent in
`agents/` on its own port, then starts the supervisor on
<http://localhost:8080>. The agents register themselves; nothing is wired up by
hand.

Watch for this in the output — it is the whole system working:

```
==> Starting currency_agent on http://localhost:8081
==> Starting time_agent on http://localhost:8082
==> Starting travel_agent on http://localhost:8083
==> Supervisor on http://localhost:8080

agentkit.registration | Registered with supervisor at http://127.0.0.1:8080
app.registry          | Registered agent 'time_agent' (time_agent) at http://127.0.0.1:8082
```

Useful variants:

```powershell
.\scripts\run_local.ps1 -SupervisorOnly          # then start agents yourself, to watch discovery
.\scripts\run_local.ps1 -Agents time_agent       # just one
.\scripts\run_local.ps1 -SkipInstall -Reload     # fast iteration on the supervisor
```

### 4.3 Try it

Open <http://localhost:8080>. Select **Agents** in the left navigation to view
the live roster and open an agent's card details. Ask
something that needs two specialists:

> I fly Mumbai to London Heathrow leaving at 02:15. When do I land, London time?

Expand **plan & delegation** under the answer to see what actually happened:

```
Plan
  Determine the landing time in London for a flight departing Mumbai at 02:15.
  1. travel_agent    How long is the flight from BOM to LHR?
  2. time_agent      Add 9h30m to 02:15 Asia/Kolkata and convert to Europe/London.

Agent calls
  travel_agent  ok
    → How long is the flight from BOM to LHR?
    ← The flight from Mumbai (BOM) to London Heathrow (LHR) typically takes 9h 30m...
  time_agent    ok
    → Add 9 hours 30 minutes to 02:15 in Asia/Kolkata, then convert to Europe/London.
    ← 06:15 GMT on the same day.
```

### 4.4 Watch discovery happen

The most instructive thing you can do with this repo:

```powershell
# Terminal 1 - supervisor alone. The roster is empty; ask it something and it says so.
.\scripts\run_local.ps1 -SupervisorOnly

# Terminal 2 - start one agent
$env:AGENT_MODULE     = 'agents.time_agent.agent'
$env:PORT             = '8081'
$env:AGENT_PUBLIC_URL = 'http://127.0.0.1:8081'
$env:SUPERVISOR_URL   = 'http://127.0.0.1:8080'
python -m agentkit
```

Within a few seconds the agent appears in the UI panel and the supervisor can
use it. Stop it with Ctrl+C, wait for `REGISTRY_REFRESH_SECONDS`, and it is
marked unreachable and dropped from the supervisor's tools.

### 4.5 ADK's own developer UI

`adk web` imports the agent package and looks for `root_agent`:

```powershell
.\.venv\Scripts\activate
adk web app
```

It shares the same registry instance, but the registry's HTTP endpoints only
exist in the FastAPI app, so agents cannot self-register into an `adk web`
session. Seed it instead:

```powershell
$env:A2A_AGENT_URLS = 'http://127.0.0.1:8081,http://127.0.0.1:8082'
```

---

## 5. Onboarding an agent

Full guide: **[agents/README.md](agents/README.md)**. The short version:

```powershell
.\scripts\new_agent.ps1 -Name invoice            # scaffolds agents\invoice_agent
# edit agents\invoice_agent\agent.py and drift-evaluation.json
.\scripts\build_agent.ps1  -Name invoice_agent -DockerHubUsername <you>
.\scripts\deploy_agent.ps1 -Name invoice_agent -DockerHubUsername <you>
```

You write `agent.py` and maintain a `drift-evaluation.json` profile:

```python
from google.adk.agents import Agent
from pathlib import Path
from agentkit import AgentSettings, build_model, serve

def lookup_invoice(invoice_number: str) -> dict:
    """Look up an invoice by its number.

    Args:
        invoice_number: The invoice reference, e.g. "INV-2026-0042".
    """
    ...

root_agent = Agent(
    name="invoice_agent",
    model=build_model(),
    description=(
        "Looks up invoices by number and reports amount, due date and payment "
        "status. Does not issue, edit or pay invoices."
    ),
    instruction="You answer questions about invoices and nothing else. ...",
    tools=[lookup_invoice],
)

settings = AgentSettings(
    drift_evaluation_file=str(
        Path(__file__).resolve().with_name("drift-evaluation.json")
    )
)

if __name__ == "__main__":
    serve(root_agent, settings)
```

`serve()` exposes it over A2A, publishes its card, adds health probes and
the drift profile, and registers it with `SUPERVISOR_URL`.

Three design decisions make this cheap:

* **One shared Dockerfile.** `agents/Dockerfile` builds any agent via
  `--build-arg AGENT_DIR`, so onboarding never includes writing one.
* **A generic entry point.** `python -m agentkit` imports `AGENT_MODULE` and
  serves its `root_agent`, so every image runs the same command.
* **The supervisor code is untouched.** No registration list or import is
  needed; Terraform only needs the agent's image and app settings.

What the supervisor actually reads is the `description`. Name the capability in
the words a user would use, **and name what the agent does not do** — that
second half is what stops work being routed to the wrong agent.

### Agents that do not use agentkit

Any A2A service works. Register it by URL:

```powershell
.\scripts\register_agent.ps1 -AgentUrl https://my-other-agent.example.com
```

The supervisor fetches `/.well-known/agent-card.json` and treats it like any
other agent. To be evaluated, the service must also expose
`/.well-known/drift-evaluation.json`. `agentkit` is a convenience, not the
interface.

---

## 6. Using the API

### `POST /api/chat`

```jsonc
// request
{ "message": "What time is it in Tokyo?", "session_id": null, "user_id": "web-user" }

// response
{
  "reply": "It is Friday, 04 December 2026 at 17:35 JST in Tokyo.",
  "session_id": "6f1d2c9ab4e84f0b9a3c7d5e2f108bc4",
  "tool_calls": ["record_plan", "time_agent"],
  "plan": {
    "goal": "Report the current time in Tokyo.",
    "steps": [{ "step": 1, "agent": "time_agent", "action": "What is the current time in Tokyo?" }]
  },
  "trace": [
    {
      "name": "time_agent",
      "kind": "delegation",
      "request": "What is the current time in Tokyo?",
      "status": "ok",
      "response": "The current time in Tokyo (Asia/Tokyo) is ..."
    }
  ]
}
```

Pass `session_id` back on the next turn to keep context. `plan` is `null` only
if the supervisor answered without delegating.

`trace[].status` is `ok`, `error`, `cached`, or `blocked`. `cached` means the
guardrails returned an earlier answer instead of re-asking; `blocked` means no
agent call was dispatched because the plan-first rule stopped it. Delegation
budget refusals are reported as `error`.

### Registry endpoints

```bash
# Who can the supervisor delegate to?
curl http://localhost:8080/api/registry/agents

# Onboard an agent by URL (this is what agentkit calls)
curl -X POST http://localhost:8080/api/registry/agents \
  -H "Content-Type: application/json" \
  -H "X-Registry-Token: $REGISTRY_TOKEN" \
  -d '{"base_url":"http://127.0.0.1:8081"}'

# Re-fetch every card now
curl -X POST http://localhost:8080/api/registry/refresh -H "X-Registry-Token: $REGISTRY_TOKEN"

# Run the agent's deterministic behavior checks
curl -X POST http://localhost:8080/api/registry/agents/time_agent/evaluate \
  -H "X-Registry-Token: $REGISTRY_TOKEN"

# Remove one
curl -X DELETE http://localhost:8080/api/registry/agents/time_agent -H "X-Registry-Token: $REGISTRY_TOKEN"
```

`X-Registry-Token` is only required when `REGISTRY_TOKEN` is set. Reads are
always open.

The agent popup shows the latest **Model drift scale**. The scale is the
percentage of benchmark cases that failed against a 100% pass target (0 is
best); it is benchmark conformance, not a statistical claim about model
internals. Use **Run evaluation** in the popup or the endpoint above to send
the configured prompts to that agent. Runs make real A2A calls and may incur
the agent's normal inference costs. Results are saved with registry state when
`REGISTRY_STATE_FILE` is configured. An agent without a valid benchmark profile
is shown as not measured.

Each sample agent keeps its own `drift-evaluation.json` beside `agent.py` and
serves it at `/.well-known/drift-evaluation.json`. New agents use the same
pattern, and externally hosted agents must implement that endpoint themselves;
see the mandatory contract in [`agents/README.md`](agents/README.md).
Evaluation writes are protected by `REGISTRY_TOKEN`, like other registry writes.

### Other endpoints

```bash
curl -X POST http://localhost:8080/api/reset \
  -H "Content-Type: application/json" \
  -d '{"session_id":"6f1d2c9ab4e84f0b9a3c7d5e2f108bc4"}'   # {"status":"reset"}

curl http://localhost:8080/healthz   # liveness, no LLM call
curl http://localhost:8080/readyz    # readiness, plus agents_registered / agents_live
```

Interactive OpenAPI docs: <http://localhost:8080/docs>.

| Status | Meaning |
|---|---|
| `200` | Fine |
| `400` | Registration refused — the card would not load, or is not an agent card |
| `401` | Bad or missing `X-Registry-Token` |
| `404` | No such agent in the registry |
| `409` | Agent is not live or its drift profile is missing/invalid |
| `422` | Validation failed — empty message, or over 8000 characters |
| `502` | The supervisor turn failed or an agent/profile endpoint is unavailable |
| `503` | Still starting up |

`/readyz` is deliberately **not** gated on having agents registered. A
supervisor with an empty roster is a working supervisor that says so, and
gating would deadlock a deployment where agents register only after the
supervisor is reachable.

---

## 7. How the code works

### 7.1 The supervisor's instruction is a function

```python
# app/supervisor_agent/agent.py
def instruction_provider(_: ReadonlyContext) -> str:
    return (
        f"{settings.supervisor_instruction}\n\n"
        "# Connected agents\n"
        f"{registry.roster_text()}\n"
    )
```

ADK accepts a callable and calls it before every request, so the model starts
each turn already knowing the team. `discover_agents(refresh=True)` exists for
when it wants to go and look again mid-conversation.

### 7.2 Delegation is an ordinary tool call

Each discovered agent becomes `AgentTool(RemoteA2aAgent(agent_card=<card URL>))`.
`RemoteA2aAgent` is ADK's A2A client — it resolves the card, negotiates
transport and converts content both ways. `AgentTool` exposes it with a single
`request` string, so delegating costs the model no more than calling a
function.

Tool descriptions are assembled from the card, with one deliberate trim: ADK
publishes each tool's **full docstring** as a skill description, Args section
included. Passing those through taught the supervisor to call
`time_agent(timezone="Asia/Kolkata")` — the remote agent's *internal*
parameters — instead of sending a sentence. `RegisteredAgent.tool_description()`
clips each skill to its first line and states the calling convention outright.

### 7.3 Session state stops at the A2A boundary

A delegated agent gets one self-contained request and nothing else: no
conversation history, no shared state. This is A2A behaving correctly, not a
limitation to work around. It is why the supervisor's instruction insists every
delegated request carry the facts it needs, and why agent instructions should
never refer to "the previous question".

### 7.4 Swapping the model

```powershell
$env:OPENAI_MODEL = "openai/gpt-4o"
```

Worth doing for the supervisor specifically. Planning and routing are the
hardest jobs in the system; the specialists are comparatively easy. With
`gpt-4o-mini` you will see the supervisor occasionally plan a sensible-looking
sequence that answers a slightly different question — the delegations succeed,
the synthesis drifts. The guardrails bound the cost of that; they cannot make a
small model reason better.

For Azure OpenAI or any OpenAI-compatible gateway, also set `OPENAI_API_BASE`.

---

## 8. Running the containers locally

Reproduces exactly what Azure runs:

```powershell
docker compose up --build
```

Supervisor on <http://localhost:8080>, agents on 8081+. The agents register
with `http://supervisor:8080`. ADK permits plain HTTP agent URLs only on
loopback, so the local-only Caddy sidecar shares the supervisor's network
namespace and forwards `127.0.0.1:8081` and `127.0.0.1:8082` to the agent
containers. In Azure, agents use their HTTPS Container Apps URLs directly.

To watch discovery in containers:

```powershell
docker compose up supervisor          # roster is empty
docker compose up time-agent agent-loopback-proxy  # appears within seconds
```

The `AGENT_PUBLIC_URL` values in [docker-compose.yml](docker-compose.yml) are
loopback URLs as seen by the supervisor. [compose/Caddyfile](compose/Caddyfile)
maps them to the agent service names and container ports. Do not change these
to `http://time-agent:8080`: ADK rejects non-loopback HTTP agent URLs.

Building one image by hand:

```powershell
docker build --platform linux/amd64 `
  -f agents/Dockerfile --build-arg AGENT_DIR=time_agent `
  -t myuser/adk-agent-time:latest .
```

---

## 9. Deploying to Azure

Two independent lifecycles, which is the whole point:

| What | How | When |
|---|---|---|
| Supervisor | `terraform apply` via `scripts\deploy.ps1` | Rarely |
| Each agent | `scripts\deploy_agent.ps1` (Terraform) | Whenever its owner likes |

The agents are configured independently in the `agents` map. Running
`deploy_agent.ps1` applies Terraform first, so the shared environment and the
requested Container App are in place before the script waits for registration.

### 9.1 Configure

```powershell
Copy-Item terraform\terraform.tfvars.example terraform\terraform.tfvars
notepad terraform\terraform.tfvars
```

```hcl
tenant_id          = "00000000-0000-0000-0000-000000000000"
location           = "westeurope"
project_name       = "adkchat"
environment        = "dev"
dockerhub_username = "your-dockerhub-username"
image_name         = "adk-supervisor"

agents = {
  time_agent = {
    image    = "docker.io/your-dockerhub-username/adk-agent-time:latest"
    internal = true
  }
}
```

Add one map entry per agent; set its `image` to the `:latest` image pushed by
`build_agent.ps1`. Optional settings include `app_name`, `internal`, `cpu`,
`memory`, `min_replicas`, and `max_replicas`.

Secrets stay out of the file:

```powershell
$env:TF_VAR_openai_api_key = "sk-..."          # always
$env:TF_VAR_registry_token = "<random-string>" # recommended; see 9.5
$env:DOCKERHUB_TOKEN       = "dckr_pat_..."    # so the push can log in
```

### 9.2 Public or private Docker Hub repository?

One decision, one variable.

| | `dockerhub_token` | What happens |
|---|---|---|
| **Public repo** | leave **empty** | Azure pulls anonymously. No credential stored anywhere. Simplest — recommended for a POC |
| **Private repo** | set it | Terraform stores it as a Container App secret and Azure authenticates on every pull |

For a private repository also export `TF_VAR_dockerhub_token`.

### 9.3 Deploy the supervisor

```powershell
.\scripts\deploy.ps1 -TenantId "<tenant-id>" -DockerHubUser "<dockerhub-username>" -AutoApprove
```

On Linux or CI:

```bash
export TF_VAR_openai_api_key="sk-..."
export DOCKERHUB_TOKEN="dckr_pat_..."
./scripts/deploy.sh --tenant-id <tenant> --dockerhub-user <user> --auto-approve
```

Expect 4–6 minutes on the first run. At the end you get the supervisor URL —
which is also the `SUPERVISOR_URL` every agent registers with.

Open it and you will see a working chat with an **empty roster**. That is
correct: no agents are deployed yet.

### 9.4 Deploy an agent

```powershell
.\scripts\build_agent.ps1  -Name time_agent -DockerHubUsername myuser
.\scripts\deploy_agent.ps1 -Name time_agent -DockerHubUsername myuser
```

`deploy_agent.ps1` runs `terraform init` and `terraform apply` before reading
the app and supervisor URLs from Terraform outputs. This creates the shared
infrastructure if needed and ensures the requested Container App exists before
the script **waits until the supervisor reports it live**. Supply the desired
image and settings in the `agents` map above; set `internal = true` to keep an
agent off the public internet.

```powershell
.\scripts\deploy_agent.ps1 -Name time_agent -DockerHubUsername myuser -AutoApprove
```

### 9.5 Secure the registry

With `REGISTRY_TOKEN` unset, anyone who can reach the supervisor can register
an agent with it — and a registered agent receives whatever the supervisor
decides to delegate. Fine on a laptop; not on a public URL.

```powershell
$env:TF_VAR_registry_token = "<random-string>"     # supervisor
.\scripts\deploy_agent.ps1 -Name time_agent -DockerHubUsername myuser -RegistryToken "<the same string>"
```

Reads stay open so the UI roster still works.

### 9.6 Shipping a new version

Supervisor — re-run the same command; the script builds and pushes `:latest`,
then passes `image_tag=latest` to Terraform:

```powershell
.\scripts\deploy.ps1 -DockerHubUser myuser -AutoApprove
.\scripts\deploy.ps1 -DockerHubUser myuser -SkipBuild -AutoApprove
```

An agent — build and push `:latest`, ensure its `agents` map entry also points
to `:latest`, then deploy:

```powershell
.\scripts\build_agent.ps1  -Name time_agent -DockerHubUsername myuser
```

`deploy_agent.ps1` applies Terraform using the image reference from the
`agents` map:

```powershell
.\scripts\deploy_agent.ps1 -Name time_agent -DockerHubUsername myuser -AutoApprove
```

If the new version changes the agent's description or tools, the supervisor
picks that up on the next registry refresh — its card changed, so its
delegation tool is rebuilt.

### 9.7 Rollback

```powershell
cd terraform
$app = terraform output -raw container_app_name
$rg  = terraform output -raw resource_group_name

az containerapp revision list -n $app -g $rg -o table
az containerapp revision activate -n $app -g $rg --revision <previous-revision>
```

Same commands for an agent, using its configured `app_name` (or the default
`ca-agent-<short-name>`).

---

## 10. What Terraform creates

| Resource | Purpose |
|---|---|
| Resource group | `rg-<project>-<env>` holds everything |
| Log Analytics workspace | Destination for container logs, supervisor and agents alike |
| Container Apps environment | The compute boundary; agents are deployed into this same environment |
| User-assigned managed identity | An Azure identity for later use (Key Vault, Storage, a database) |
| Container App | The supervisor and each entry in the `agents` map |

No container registry and **no role assignments**, which is why Contributor is
enough.

```
terraform/
├── main.tf                 resource group + wires the modules together
├── variables.tf            every input, with validation
├── outputs.tf              app_url, container_app_environment_name, ...
├── providers.tf            azurerm ~> 4.20; remote-state template
└── modules/
    ├── container_app_environment/  Log Analytics + Container Apps environment
    └── container_app/              identity + the app itself
```

Terraform exposes the agent app names and URLs by agent key:

```
agent_app_names    configured Container App names
agent_app_urls     configured agent URLs
```

### Secrets and the registry block

The OpenAI key and the registry token are injected as secret-backed environment
variables, never as plain text:

```hcl
secret {
  name  = "openai-api-key"
  value = var.openai_api_key
}

env {
  name        = "OPENAI_API_KEY"
  secret_name = "openai-api-key"
}
```

The Docker Hub credential is **conditional** — the whole `registry` block
disappears when `dockerhub_token` is empty, so a public image is pulled with no
stored credential at all:

```hcl
locals {
  use_registry_credentials = nonsensitive(var.registry_password) != ""
}

dynamic "registry" {
  for_each = local.use_registry_credentials ? toset(["registry"]) : toset([])
  content {
    server               = var.registry_server
    username             = var.registry_username
    password_secret_name = "registry-password"
  }
}
```

`nonsensitive()` is required there, not cosmetic: `registry_password` is a
sensitive variable, anything derived from it inherits that mark, and Terraform
refuses sensitive values in a `for_each`. Whether the token is empty is not
itself a secret — only its contents are.

---

## 11. Configuration reference

Every setting is an environment variable, so the same image runs unchanged
locally and in Azure.

### Supervisor

| Env var | Terraform variable | Default | Notes |
|---|---|---|---|
| `OPENAI_API_KEY` | `openai_api_key` | — | **Required.** A secret in Azure |
| `OPENAI_MODEL` | `openai_model` | `openai/gpt-4o-mini` | LiteLLM string; prefix required |
| `OPENAI_API_BASE` | `openai_api_base` | `""` | For Azure OpenAI or a gateway |
| `SUPERVISOR_INSTRUCTION` | `agent_instruction` | built-in | The orchestration prompt. `AGENT_INSTRUCTION` still works |
| `APP_NAME` | derived | `adk-supervisor` | ADK application name |
| `PORT` | fixed `8080` | `8080` | Ingress target port |
| `LOG_LEVEL` | `log_level` | `INFO` | `DEBUG` for verbose tracing |
| `ALLOWED_ORIGINS` | via `extra_env` | `*` | CORS; narrow this in production |
| `SESSION_DB_URL` | via `extra_env` | `""` | Empty = in-memory sessions |

### Registry

| Env var | Terraform variable | Default | Notes |
|---|---|---|---|
| `REGISTRY_TOKEN` | `registry_token` | `""` | Shared secret for registry writes. Empty = open |
| `A2A_AGENT_URLS` | `a2a_agent_urls` | `""` | Comma-separated base URLs to seed. For agents that cannot self-register |
| `REGISTRY_REFRESH_SECONDS` | `registry_refresh_seconds` | `60` | Card re-fetch and liveness interval |
| `REGISTRY_TTL_SECONDS` | `registry_ttl_seconds` | `0` | Drop an agent unreachable this long. `0` keeps it listed |
| `REGISTRY_STATE_FILE` | via `extra_env` | `""` | Mirror the roster to JSON so a restart remembers. Needs a writable volume |
| `REGISTRY_FETCH_TIMEOUT` | via `extra_env` | `10` | Seconds to fetch one card |
| `A2A_TIMEOUT_SECONDS` | via `extra_env` | `180` | Timeout for one delegated call |

### Orchestration limits

| Env var | Terraform variable | Default | Notes |
|---|---|---|---|
| `MAX_DELEGATIONS_PER_TURN` | `max_delegations_per_turn` | `12` | Agent calls allowed for one user message |
| `MAX_LLM_CALLS_PER_TURN` | `max_llm_calls_per_turn` | `40` | Hard ceiling, as a backstop against loops |

### Agent (read by `python -m agentkit`, not by the supervisor)

| Env var | Default | Notes |
|---|---|---|
| `AGENT_MODULE` | `agent.agent` | Module to import. The image sets this; locally use `agents.<name>.agent` |
| `AGENT_PUBLIC_URL` | bind address | **How others reach this agent.** Not derivable inside a container |
| `SUPERVISOR_URL` | `""` | Empty serves the agent without registering |
| `REGISTRY_TOKEN` | `""` | Must match the supervisor's |
| `REGISTER_INTERVAL_SECONDS` | `30` | Heartbeat interval |
| `REGISTER_REQUIRED` | `false` | `true` refuses to start if registration fails |
| `DRIFT_EVALUATION_FILE` | unset | Optional profile JSON path; expose the required sidecar when set |

### Infrastructure

| Variable | Default | Notes |
|---|---|---|
| `tenant_id` | `""` | Your Azure AD tenant |
| `subscription_id` | `""` | Empty uses the signed-in `az` context |
| `location` | `westeurope` | Any region supporting Container Apps |
| `project_name` | `adkchat` | 3–12 lowercase alphanumerics |
| `environment` | `dev` | Name suffix |
| `dockerhub_username` | — | **Required.** Your Docker Hub namespace |
| `dockerhub_token` | `""` | Empty = public repo, pulled anonymously |
| `image_name` | `adk-supervisor` | Docker Hub repository for the supervisor |
| `image_tag` | `latest` | The deploy scripts build, push, and apply this tag |
| `min_replicas` / `max_replicas` | `1` / `3` | See [section 15](#15-before-you-call-this-production) before raising the minimum |
| `cpu` / `memory` | `0.5` / `1Gi` | Container Apps requires memory = 2 × cpu Gi |
| `max_concurrent_requests` | `20` | HTTP concurrency before scaling out |
| `log_retention_days` | `30` | Log Analytics retention |

Full descriptions: [terraform/variables.tf](terraform/variables.tf).

---

## 12. Operating it

### What can the supervisor see?

```powershell
.\scripts\register_agent.ps1 -List -SupervisorUrl https://ca-adkchat-dev....azurecontainerapps.io
```

```
Registry version 7: 3 live of 4

  currency_agent  [live]  https://ca-agent-currency....azurecontainerapps.io
    Converts an amount of money from one currency to another...
    skills: convert_currency, list_currencies

  invoice_agent  [unreachable]  https://ca-agent-invoice....azurecontainerapps.io
    last error: Could not reach .../.well-known/agent-card.json: timed out
```

### Logs

```powershell
cd terraform
$rg = terraform output -raw resource_group_name

az containerapp logs show -n (terraform output -raw container_app_name) -g $rg --follow
az containerapp logs show -n ca-agent-time -g $rg --follow
```

Across every component at once:

```kusto
ContainerAppConsoleLogs_CL
| where ContainerAppName_s startswith "ca-adkchat" or ContainerAppName_s startswith "ca-agent-"
| where TimeGenerated > ago(1h)
| project TimeGenerated, ContainerAppName_s, Log_s
| order by TimeGenerated desc
```

### Retiring an agent

Deleting it from the registry only lasts until its next heartbeat. Stop the
agent first:

```powershell
Push-Location terraform
terraform apply -auto-approve
Pop-Location
.\scripts\register_agent.ps1 -Remove invoice_agent -SupervisorUrl <url>
```

Before applying, remove the agent entry from the `agents` map so Terraform
removes its Container App. Or set `REGISTRY_TTL_SECONDS` and let it fall out
of the roster on its own.

### Tear everything down

`destroy.ps1` removes the supervisor and every agent configured in the
Terraform state. Remove an agent from the `agents` map and apply to retire it,
or destroy the entire stack:

```powershell
.\scripts\destroy.ps1 -AutoApprove
```

---

## 13. CI/CD sample

Two pipelines, matching the two lifecycles.

**Supervisor** — GitHub Actions with OIDC:

```yaml
# .github/workflows/deploy-supervisor.yml
name: Deploy supervisor

on:
  push:
    branches: [main]
    paths: ['app/**', 'Dockerfile', 'requirements.txt', 'terraform/**']

permissions:
  id-token: write
  contents: read

jobs:
  deploy:
    runs-on: ubuntu-latest
    env:
      TF_VAR_openai_api_key: ${{ secrets.OPENAI_API_KEY }}
      TF_VAR_registry_token: ${{ secrets.REGISTRY_TOKEN }}
      DOCKERHUB_TOKEN:       ${{ secrets.DOCKERHUB_TOKEN }}
      ARM_USE_OIDC: "true"
    steps:
      - uses: actions/checkout@v4
      - uses: azure/login@v2
        with:
          client-id:       ${{ secrets.AZURE_CLIENT_ID }}
          tenant-id:       ${{ secrets.AZURE_TENANT_ID }}
          subscription-id: ${{ secrets.AZURE_SUBSCRIPTION_ID }}
      - uses: hashicorp/setup-terraform@v3
        with:
          terraform_version: 1.9.8
      - run: |
          ./scripts/deploy.sh \
            --auto-approve \
            --dockerhub-user "${{ vars.DOCKERHUB_USER }}" \
            --image-tag latest
```

**An agent** — this pipeline builds and pushes its image, updates the
corresponding `agents` map entry, then applies Terraform. The deployment
identity therefore needs access to the shared Terraform state.

```yaml
# .github/workflows/deploy-agent-time.yml
name: Deploy time agent

on:
  push:
    branches: [main]
    paths: ['agents/time_agent/**', 'agentkit/**', 'agents/Dockerfile']

permissions:
  id-token: write
  contents: read

jobs:
  deploy:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: azure/login@v2
        with:
          client-id:       ${{ secrets.AZURE_CLIENT_ID }}
          tenant-id:       ${{ secrets.AZURE_TENANT_ID }}
          subscription-id: ${{ secrets.AZURE_SUBSCRIPTION_ID }}

      - name: Build and push
        run: |
          echo "${{ secrets.DOCKERHUB_TOKEN }}" | \
            docker login -u "${{ vars.DOCKERHUB_USER }}" --password-stdin
          docker build --platform linux/amd64 \
            -f agents/Dockerfile --build-arg AGENT_DIR=time_agent \
            -t "${{ vars.DOCKERHUB_USER }}/adk-agent-time:latest" .
          docker push "${{ vars.DOCKERHUB_USER }}/adk-agent-time:latest"

      - name: Deploy
        run: |
          # agents.time_agent.image in the Terraform variable file must use
          # docker.io/${{ vars.DOCKERHUB_USER }}/adk-agent-time:latest.
          pwsh -File scripts/deploy_agent.ps1 \
            -Name time_agent \
            -DockerHubUsername "${{ vars.DOCKERHUB_USER }}" \
            -AutoApprove

      - name: Verify the supervisor can see it
        run: |
          sleep 45
          curl -fsS "${{ vars.SUPERVISOR_URL }}/api/registry/agents" \
            | grep -q '"tool_name": *"time_agent"'
```

Before using either, move Terraform state into Azure Storage — the backend
template is commented at the top of
[terraform/providers.tf](terraform/providers.tf).

---

## 14. Troubleshooting

### Discovery

| Symptom | Cause and fix |
|---|---|
| Agent logs `Supervisor at ... not reachable yet` | `SUPERVISOR_URL` is wrong, or the supervisor is not up. It retries with backoff from 2s to 60s; nothing is lost |
| Supervisor logs `Could not reach .../agent-card.json` | `AGENT_PUBLIC_URL` is not reachable *from the supervisor*. Usually `localhost`, or a published port instead of the container port |
| Registration refused, HTTP 401 | `REGISTRY_TOKEN` differs between the agent and the supervisor |
| Registration refused, HTTP 400 `has no 'name' field` | The URL serves JSON but not an agent card. Check `/.well-known/agent-card.json` directly |
| Listed but `unreachable` | It registered once and later stopped answering. Check the agent's own logs |
| Agent redeployed but the supervisor still shows the old description | Wait for `REGISTRY_REFRESH_SECONDS`, or `POST /api/registry/refresh` |
| Two entries for one agent | It changed its `name`. The old entry is superseded automatically on the next registration at the same URL |

### Orchestration

| Symptom | Cause and fix |
|---|---|
| Supervisor says no agent covers the goal | The roster is empty or the `description`s do not mention the capability in the user's words. Descriptions are the routing signal |
| Replies cite an agent that was not called | Model quality. Use a stronger `OPENAI_MODEL` for the supervisor |
| Turn hits `budget_exhausted` | Legitimately complex, or the model is churning. Check the trace; raise `MAX_DELEGATIONS_PER_TURN` only if the trace shows real progress |
| `trace` shows `blocked` entries | The supervisor attempted delegation before calling `record_plan`; call it first, then retry the planned delegation |
| `trace` shows `cached` entries | The guardrails returned an earlier answer instead of re-asking. Working as intended |
| Supervisor passes an agent's internal parameters instead of a sentence | Should not happen — the tool description states the convention. If it does, the agent's tool docstrings may be unusually long; shorten the summary line |

### Build and deploy

| Symptom | Cause and fix |
|---|---|
| `RuntimeError: OPENAI_API_KEY is not set` | No `.env` and no shell variable. See [4.1](#41-set-your-api-key) |
| `Build arg AGENT_DIR must name a folder under agents/` | Typo in `-Name`, or the folder has no `agent.py` |
| `ImportError: ... a2a-sdk[http-server]` | Missing the A2A extra. `pip install -r requirements.txt` — `google-adk[a2a]` is required, not optional |
| `ZoneInfoNotFoundError` | `tzdata` not installed — `pip install -r requirements.txt` |
| `denied: requested access to the resource is denied` on push | Not logged in, or the repository belongs to another account |
| `unauthorized: incorrect username or password` on `docker login` | Use a Personal Access Token, not your account password. If the PAT is valid, see the next row |
| Same error from PowerShell with a valid PAT | `$env:DOCKERHUB_TOKEN \| docker login --password-stdin` is broken on Windows PowerShell 5.1: the stdin writer prepends a UTF-8 BOM, so Docker sends `<EF BB BF>dckr_pat_…`. `$OutputEncoding` does not fix it. Use the build scripts, which write raw bytes |
| Revision fails with `UNAUTHORIZED` / `manifest unknown` | Private repo with `dockerhub_token` empty, or the tag does not exist |
| `toomanyrequests` on pull | Docker Hub anonymous rate limit. Set `dockerhub_token` |
| `exec format error` | Image built for ARM. The scripts pass `--platform linux/amd64`; use them |
| App returns `503` | Still starting. `az containerapp logs show --follow` |
| The supervisor forgets the previous message | Not passing `session_id` back, or `max_replicas > 1` with in-memory sessions |

Verbose logging shows the full LiteLLM request and the ADK event stream:

```powershell
$env:LOG_LEVEL = "DEBUG"
.\scripts\run_local.ps1 -SkipInstall
```

---

## 15. Before you call this production

This is a POC. The gaps that matter most, roughly in order:

- **The registry is in the supervisor's process.** A heartbeat lands on one
  replica, so with `max_replicas > 1` each replica holds a different view of
  who is onboarded. `REGISTRY_STATE_FILE` helps a restart, not a second
  replica. Doing this properly means putting the registry behind a database or
  splitting it into its own service — the code is already isolated in
  [app/registry.py](app/registry.py) behind a small interface, which is the
  point of it living there.
- **Sessions are in-memory**, with the same replica problem. Set
  `SESSION_DB_URL` to a PostgreSQL async URL, install `google-adk[db]`, or keep
  replicas pinned at 1.
- **An open registry is a real vulnerability.** Anyone who can register an
  agent receives whatever the supervisor delegates to it, including whatever
  the user put in their message. Set `REGISTRY_TOKEN`, and prefer internal
  ingress for agents.
- **No authentication on the chat endpoint.** Put Container Apps built-in auth
  (Entra ID) or API Management in front of it.
- **No mutual authentication between supervisor and agents.** A2A supports
  security schemes on the card; this repo does not use them. Today the trust
  boundary is the Container Apps environment.
- **Secrets land in Terraform state.** For production, store them in Key Vault,
  reference them via the app's managed identity, and move state to an Azure
  Storage backend.
- **`ALLOWED_ORIGINS` defaults to `*`.** Narrow it.
- **Cost.** Every turn is at least two LLM calls — the supervisor's, plus one
  per delegated agent, each of which runs its own model. `MAX_DELEGATIONS_PER_TURN`
  and `MAX_LLM_CALLS_PER_TURN` bound a single turn; they do not bound traffic.
  Add a quota and an Azure budget alert.
- **No tracing across the A2A boundary.** Each agent logs its own turn; nothing
  correlates them into one trace. ADK emits OpenTelemetry spans — wiring them
  to a collector is the obvious next step.

---

## 16. Verified against

Checked against a real install of these versions, with the supervisor and two
agents running and orchestrating:

| Component | Version |
|---|---|
| `google-adk` | 2.15.1 |
| `a2a-sdk` | 1.4.0 |
| `litellm` | 1.112.0 |
| `azurerm` provider | ~> 4.20 |
| Terraform (validation) | 1.9.8 |
| Python (images) | 3.12 |

Version notes worth knowing:

* **`google-adk[a2a]` is required, not optional.** The plain `google-adk`
  package has the A2A modules but not `a2a-sdk`, so `RemoteA2aAgent` cannot
  resolve a card and `to_a2a` cannot serve one.
* **`a2a-sdk` 1.x changed its types from Pydantic models to protobuf
  messages.** ADK 2.15 handles both behind `google/adk/a2a/_compat.py`. The
  registry sidesteps the difference by reading the card as plain JSON rather
  than constructing SDK types.
* **ADK 2.x:** `Runner` takes `auto_create_session=False` by default, and
  `create_session` / `get_session` / `delete_session` are coroutines — which is
  why [app/chat_service.py](app/chat_service.py) awaits them and creates the
  session explicitly.
* **`tzdata` is a deliberate dependency.** Windows ships no system timezone
  database, so without it every timezone lookup fails.
