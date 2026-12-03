# ADK Chat on Azure Container Apps

A minimal but production-shaped chat application built with **Google's Agent
Development Kit (ADK)**, running an **OpenAI** model, containerised, and
deployed to **Azure Container Apps** with **Terraform**.

ADK normally pairs with Gemini. Here it talks to OpenAI through LiteLLM, so no
Google Cloud project or credentials are needed — only an OpenAI API key.

```
                    image pulled from Docker Hub
                                 │
                                 ▼
Browser ──► Container App (FastAPI + ADK Runner) ──► OpenAI API
                   │
                   ├── agent: chat_agent, tool: get_current_time
                   └── sessions: in-memory (or a database)
```

The image lives in **your Docker Hub account**, not in an Azure registry.
Terraform creates no registry, so it never has to bootstrap one — you push the
image first, then apply.

**Contents**

1. [Layout](#1-layout) · 2. [Prerequisites](#2-prerequisites) ·
3. [Running locally](#3-running-locally) · 4. [Using the API](#4-using-the-api) ·
5. [How the code works](#5-how-the-code-works) · 6. [Running the container](#6-running-the-container-locally) ·
7. [Deploying to Azure](#7-deploying-to-azure) · 8. [What Terraform creates](#8-what-terraform-creates) ·
9. [Configuration](#9-configuration-reference) · 10. [Operating it](#10-operating-it) ·
11. [CI/CD](#11-cicd-sample) · 12. [Troubleshooting](#12-troubleshooting) ·
13. [Production gaps](#13-before-you-call-this-production)

---

## 1. Layout

| Path | What it is |
|---|---|
| [app/chat_agent/agent.py](app/chat_agent/agent.py) | The ADK agent: model, system prompt, and a `get_current_time` tool |
| [app/chat_service.py](app/chat_service.py) | Wraps the ADK `Runner`; owns sessions and runs one turn |
| [app/main.py](app/main.py) | FastAPI app: `/api/chat`, `/api/reset`, `/healthz`, `/readyz`, static UI |
| [app/static/index.html](app/static/index.html) | Self-contained chat UI, no build step |
| [app/config.py](app/config.py) | All configuration, read from environment variables |
| [Dockerfile](Dockerfile) | Two-stage build, non-root runtime user |
| [terraform/](terraform/) | Root module + `container_app_environment`, `container_app` |
| [scripts/](scripts/) | `run_local.ps1`, `build_and_push.ps1`, `deploy.ps1`, `deploy.sh`, `destroy.ps1` |

---

## 2. Prerequisites

| Tool | Needed for | Install |
|---|---|---|
| Python 3.10+ | Local runs (the image uses 3.12) | [python.org](https://www.python.org/downloads/) |
| Docker Desktop | Building and pushing the image | `winget install Docker.DockerDesktop` |
| Azure CLI | Sign-in, logs | `winget install Microsoft.AzureCLI` |
| Terraform ≥ 1.6 | Provisioning | `winget install HashiCorp.Terraform` |

You also need:

- An **OpenAI API key** from <https://platform.openai.com/api-keys>
- A **Docker Hub account**, plus a **Personal Access Token** from
  <https://app.docker.com/settings/personal-access-tokens>. Use the token as
  the password when you `docker login` — Docker Hub rejects account passwords
  for CLI logins once 2FA is on. `Read & Write` scope is enough to push.
- An **Azure subscription** with **Contributor** on it. Nothing here creates
  role assignments, so Owner or User Access Administrator is *not* required.
- Your **Azure tenant ID**:
  ```powershell
  az account show --query tenantId -o tsv
  ```

Verify your toolchain in one go:

```powershell
python --version      # 3.10 or newer
docker --version
az --version
terraform --version   # 1.6 or newer
```

---

## 3. Running locally

### 3.1 Set your API key

```powershell
Copy-Item env.example .env
notepad .env          # set OPENAI_API_KEY=sk-...
```

`.env` is gitignored. If you would rather not use a file, set the variable in
your shell instead:

```powershell
$env:OPENAI_API_KEY = "sk-..."
```

### 3.2 Start the app

```powershell
.\scripts\run_local.ps1
```

The script creates `.venv`, installs [requirements.txt](requirements.txt), and
starts uvicorn. Useful flags:

```powershell
.\scripts\run_local.ps1 -Reload          # auto-restart on code changes
.\scripts\run_local.ps1 -Port 9000       # different port
.\scripts\run_local.ps1 -SkipInstall     # skip pip, faster restarts
```

Expected output:

```
==> Creating virtual environment (.venv)
==> Installing dependencies
==> Starting on http://localhost:8080
2026-12-02 08:19:56,632 INFO     adk-chat | Starting adk-chat with model openai/gpt-4o-mini
2026-12-02 08:19:56,632 INFO     app.chat_service | Using InMemorySessionService for session storage
INFO:     Uvicorn running on http://0.0.0.0:8080 (Press CTRL+C to quit)
```

If `OPENAI_API_KEY` is missing, startup fails immediately and loudly — by
design, so you find out now rather than on the first user message:

```
RuntimeError: OPENAI_API_KEY is not set. Set it in .env for local runs, or as
a Container App secret in Azure.
```

### 3.3 Try it

Open <http://localhost:8080> and ask:

> **what time is it in Tokyo?**

The reply carries a small `tools used: get_current_time` note. That note is the
point of the demo — it confirms the ADK tool loop actually ran and the model
did not guess the time.

### 3.4 Manual setup, without the script

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:OPENAI_API_KEY = "sk-..."
python -m app.main
```

### 3.5 ADK's own developer UI

ADK ships a debugging UI that shows the event stream, tool calls and state for
each turn — more detail than the simple chat page:

```powershell
.\.venv\Scripts\Activate.ps1
adk web app
```

`app` is the agents directory; ADK discovers `app/chat_agent` by importing it
and looking for the module-level `root_agent`. Run it from the repo root so
`app.config` stays importable.

---

## 4. Using the API

Three endpoints matter. `session_id` is what carries conversation memory —
omit it on the first call and reuse the one you get back.

### `POST /api/chat`

```jsonc
// request
{ "message": "What is ADK?", "session_id": null, "user_id": "web-user" }

// response
{
  "reply": "ADK is Google's Agent Development Kit...",
  "session_id": "6f1d2c9ab4e84f0b9a3c7d5e2f108bc4",
  "tool_calls": []
}
```

### curl

```bash
# First turn - no session_id, one comes back
curl -s -X POST http://localhost:8080/api/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"Hello, who are you?"}'

# Follow-up - pass the session_id back to keep context
curl -s -X POST http://localhost:8080/api/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"What did I just ask you?","session_id":"6f1d2c9ab4e84f0b9a3c7d5e2f108bc4"}'
```

### PowerShell

```powershell
$body = @{ message = "What time is it in Tokyo?" } | ConvertTo-Json
$r = Invoke-RestMethod -Uri http://localhost:8080/api/chat -Method Post `
        -ContentType 'application/json' -Body $body

$r.reply        # the answer
$r.tool_calls   # -> get_current_time
$r.session_id   # reuse this for the next turn
```

### A short Python client

Needs `pip install requests` — it is a client-side example, not a project
dependency.

```python
import requests

BASE = "http://localhost:8080"
session_id = None

for message in ["My name is Sandeep.", "What is my name?"]:
    res = requests.post(
        f"{BASE}/api/chat",
        json={"message": message, "session_id": session_id},
        timeout=120,
    ).json()
    session_id = res["session_id"]          # keeps the conversation going
    print(f"you : {message}")
    print(f"bot : {res['reply']}")
    if res["tool_calls"]:
        print(f"      (tools: {', '.join(res['tool_calls'])})")
```

The second answer recalls the name from the first — that is the ADK session
service doing its job, not anything in the HTTP layer.

### Other endpoints

```bash
curl -X POST http://localhost:8080/api/reset \
  -H "Content-Type: application/json" \
  -d '{"session_id":"6f1d2c9ab4e84f0b9a3c7d5e2f108bc4"}'   # {"status":"reset"}

curl http://localhost:8080/healthz   # {"status":"ok"}            liveness, no LLM call
curl http://localhost:8080/readyz    # {"status":"ready",...}     readiness
```

Interactive OpenAPI docs are at <http://localhost:8080/docs>.

| Status | Meaning |
|---|---|
| `200` | Fine |
| `422` | Validation failed — empty message, or over 8000 characters |
| `502` | The agent turn failed (bad API key, rate limit, upstream outage) |
| `503` | Still starting up |

---

## 5. How the code works

Three small pieces. Worth reading before you change anything.

### The agent

A tool is just a Python function. ADK builds the JSON schema the model sees
from the signature, type hints and docstring — so those are load-bearing, not
decoration. Write the docstring for the model.

```python
# app/chat_agent/agent.py
def get_current_time(timezone: str = "UTC") -> dict:
    """Return the current date and time in the given IANA timezone.

    Args:
        timezone: IANA timezone name, e.g. "UTC", "Asia/Kolkata".
    """
    ...

root_agent = Agent(
    name="chat_agent",
    model=LiteLlm(model="openai/gpt-4o-mini"),   # the "openai/" prefix is required
    description="A general purpose conversational assistant.",
    instruction=settings.agent_instruction,       # the system prompt
    tools=[get_current_time],                     # a plain function, nothing else
)
```

To add a tool, write another function and append it to `tools`. Nothing else
to register.

### Running a turn

The `Runner` loads the session, calls the LLM, dispatches any tool calls, and
appends events back to the session. You iterate those events:

```python
# app/chat_service.py
async for event in self._runner.run_async(
    user_id=user_id, session_id=session_id, new_message=content
):
    for call in event.get_function_calls() or []:
        tool_calls.append(call.name)              # what the UI shows

    if event.is_final_response() and event.content:
        for part in event.content.parts:
            if part.text:
                final_text_parts.append(part.text)
```

### Swapping the model

Any LiteLLM-supported model works. Change one environment variable:

```powershell
$env:OPENAI_MODEL = "openai/gpt-4o"        # or openai/o4-mini, etc.
```

For Azure OpenAI or any OpenAI-compatible gateway, also set `OPENAI_API_BASE`.
In Azure, set `openai_model` and `openai_api_base` in `terraform.tfvars`.

---

## 6. Running the container locally

Reproduces exactly what Azure runs, which makes it the fastest way to rule out
"works on my machine":

```powershell
docker build -t adk-chat:dev .
docker run --rm -p 8080:8080 -e OPENAI_API_KEY=$env:OPENAI_API_KEY adk-chat:dev
```

Then browse to <http://localhost:8080> as before. Override anything at run time:

```powershell
docker run --rm -p 8080:8080 `
  -e OPENAI_API_KEY=$env:OPENAI_API_KEY `
  -e OPENAI_MODEL="openai/gpt-4o" `
  -e AGENT_INSTRUCTION="You are a terse assistant. Answer in one sentence." `
  -e LOG_LEVEL=DEBUG `
  adk-chat:dev
```

Check the image's own healthcheck:

```powershell
docker ps --format "table {{.Names}}\t{{.Status}}"   # look for (healthy)
```

---

## 7. Deploying to Azure

### 7.1 Configure

```powershell
Copy-Item terraform\terraform.tfvars.example terraform\terraform.tfvars
notepad terraform\terraform.tfvars
```

Set at minimum:

```hcl
tenant_id          = "00000000-0000-0000-0000-000000000000"   # your tenant
location           = "westeurope"
project_name       = "adkchat"
environment        = "dev"
dockerhub_username = "your-dockerhub-username"
image_name         = "adk-chat"
```

The image reference Azure pulls is assembled from those values:

```
docker.io/<dockerhub_username>/<image_name>:<image_tag>
```

Keep secrets out of the file and pass them as environment variables:

```powershell
$env:TF_VAR_openai_api_key = "sk-..."          # always
$env:DOCKERHUB_TOKEN       = "dckr_pat_..."    # so the push can log in
```

### 7.2 Public or private Docker Hub repository?

This is the one decision to make, and it changes exactly one variable.

| | `dockerhub_token` | What happens |
|---|---|---|
| **Public repo** | leave **empty** | Azure pulls anonymously. No credential is stored in Azure or in Terraform state at all. Simplest — recommended for a POC |
| **Private repo** | set it | Terraform stores the token as a Container App secret and Azure authenticates on every pull |

For a private repository, also export it for Terraform:

```powershell
$env:TF_VAR_dockerhub_token = "dckr_pat_..."
```

Either way, create the repository on Docker Hub first (or let the first
`docker push` create it — pushes create public repos by default).

### 7.3 Deploy

```powershell
.\scripts\deploy.ps1 -TenantId "<your-tenant-id>" -DockerHubUser "<your-dockerhub-username>" -AutoApprove
```

On Linux or a CI agent:

```bash
export TF_VAR_openai_api_key="sk-..."
export DOCKERHUB_TOKEN="dckr_pat_..."
./scripts/deploy.sh --tenant-id <tenant> --dockerhub-user <user> --auto-approve
```

The username can also come from `terraform.tfvars`, so once that is filled in
you can simply run `.\scripts\deploy.ps1 -AutoApprove`.

Expect roughly 4–6 minutes on the first run. Output looks like this:

```
==> Checking prerequisites
==> Signing in to Azure
    subscription : My Subscription (xxxxxxxx-xxxx-...)
    tenant       : 00000000-0000-0000-0000-000000000000
    image        : docker.io/myuser/adk-chat:20261202-083145
==> Phase 1/2: building and pushing to Docker Hub
==> Pushed docker.io/myuser/adk-chat:20261202-083145
==> terraform init
==> Phase 2/2: deploying to Azure Container Apps

=========================================================
 Deployed.  https://ca-adkchat-dev.politemoss-1a2b3c4d.westeurope.azurecontainerapps.io
=========================================================

Tail the logs with:
  az containerapp logs show -n ca-adkchat-dev -g rg-adkchat-dev --follow
```

Open that URL and the chat UI is live.

### 7.4 Why two phases

Because the image lives in Docker Hub, it does not depend on anything
Terraform creates. Push first, then apply:

| Phase | Command | Does |
|---|---|---|
| 1 | `docker build` + `docker push` | Publishes the image to Docker Hub |
| 2 | `terraform apply` | Resource group, environment, identity, Container App |

### 7.5 Shipping a new version

Re-run the same command. Each run tags the image with a timestamp, so every
deploy creates a new Container App revision you can roll back to:

```powershell
.\scripts\deploy.ps1 -DockerHubUser myuser -AutoApprove
```

Pin an explicit tag when you want a reproducible build:

```powershell
.\scripts\deploy.ps1 -DockerHubUser myuser -ImageTag "v1.2.0" -AutoApprove
```

Already pushed the image yourself? Skip the build and just roll it out:

```powershell
.\scripts\deploy.ps1 -DockerHubUser myuser -ImageTag "v1.2.0" -SkipBuild -AutoApprove
```

### 7.6 Doing it by hand

Useful when something went wrong mid-script and you want to resume:

```powershell
# Phase 1 - build and push
.\scripts\build_and_push.ps1 -DockerHubUser myuser -ImageTag v1

# or plain docker, if you prefer
docker build --platform linux/amd64 -t myuser/adk-chat:v1 .
docker login
docker push myuser/adk-chat:v1

# Phase 2 - deploy
cd terraform
terraform init
terraform apply -var="dockerhub_username=myuser" -var="image_tag=v1"
terraform output app_url
```

### 7.7 Rollback

```powershell
$app = terraform output -raw container_app_name
$rg  = terraform output -raw resource_group_name

az containerapp revision list -n $app -g $rg -o table
az containerapp revision activate -n $app -g $rg --revision <previous-revision>
```

Or re-apply the previous tag: `terraform apply -var="image_tag=v1.1.0"`.

---

## 8. What Terraform creates

| Resource | Purpose |
|---|---|
| Resource group | `rg-<project>-<env>` holds everything |
| Log Analytics workspace | Destination for container logs |
| Container Apps environment | The compute boundary for the app |
| User-assigned managed identity | An Azure identity for the app to use later (Key Vault, Storage, a database) |
| Container App | Runs the Docker Hub image, external HTTPS ingress, autoscaling |

No container registry, and **no role assignments** — which is why Contributor
is enough to run this.

The module layout:

```
terraform/
├── main.tf                 resource group + wires the modules together
├── variables.tf            every input, with validation
├── outputs.tf              app_url, image_reference, resource group, ...
├── providers.tf            azurerm ~> 4.20; remote-state template
└── modules/
    ├── container_app_environment/  Log Analytics + Container Apps environment
    └── container_app/              identity + the app itself
```

The identity is kept even though Docker Hub does not need it: it costs
nothing, and it is what you would grant Key Vault access to when you move the
OpenAI key out of Terraform state. Its principal ID is an output.

### Secrets and the registry block

The OpenAI key is always injected as a secret-backed environment variable,
never as plain text:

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
disappears when `dockerhub_token` is empty, so a public image is pulled with
no stored credential at all:

```hcl
locals {
  use_registry_credentials = nonsensitive(var.registry_password) != ""
}

dynamic "registry" {
  for_each = local.use_registry_credentials ? toset(["registry"]) : toset([])
  content {
    server               = var.registry_server     # docker.io
    username             = var.registry_username
    password_secret_name = "registry-password"
  }
}
```

`nonsensitive()` is required there, not cosmetic: `registry_password` is a
sensitive variable, anything derived from it inherits that mark, and Terraform
refuses sensitive values in a `for_each`. Whether the token is empty is not
itself a secret — only its contents are — so unmarking just that boolean leaks
nothing into plan output.

---

## 9. Configuration reference

Every setting is an environment variable, so the same image runs unchanged
locally and in Azure. Terraform sets them on the Container App.

| Env var | Terraform variable | Default | Notes |
|---|---|---|---|
| `OPENAI_API_KEY` | `openai_api_key` | — | **Required.** A secret in Azure |
| `OPENAI_MODEL` | `openai_model` | `openai/gpt-4o-mini` | LiteLLM string; prefix required |
| `OPENAI_API_BASE` | `openai_api_base` | `""` | For Azure OpenAI or a gateway |
| `AGENT_INSTRUCTION` | `agent_instruction` | built-in | The system prompt |
| `APP_NAME` | derived | `adk-chat` | ADK application name |
| `PORT` | fixed `8080` | `8080` | Ingress target port |
| `LOG_LEVEL` | `log_level` | `INFO` | `DEBUG` for verbose tracing |
| `ALLOWED_ORIGINS` | via `extra_env` | `*` | CORS; narrow this in production |
| `SESSION_DB_URL` | via `extra_env` | `""` | Empty = in-memory sessions |

Infrastructure-only variables:

| Variable | Default | Notes |
|---|---|---|
| `tenant_id` | `""` | Your Azure AD tenant |
| `subscription_id` | `""` | Empty uses the signed-in `az` context |
| `location` | `westeurope` | Any region supporting Container Apps |
| `project_name` | `adkchat` | 3–12 lowercase alphanumerics |
| `environment` | `dev` | Name suffix |
| `dockerhub_username` | — | **Required.** Your Docker Hub namespace |
| `dockerhub_token` | `""` | Empty = public repo, pulled anonymously |
| `image_name` | `adk-chat` | Docker Hub repository name |
| `image_tag` | `latest` | The deploy scripts pass a timestamp |
| `registry_server` | `docker.io` | Change only for a non-Docker-Hub registry |
| `container_image` | `""` | Overrides the computed reference entirely |
| `min_replicas` | `1` | `0` enables scale-to-zero (adds a cold start) |
| `max_replicas` | `3` | Upper autoscale bound |
| `cpu` / `memory` | `0.5` / `1Gi` | Container Apps requires memory = 2 × cpu Gi |
| `max_concurrent_requests` | `20` | HTTP concurrency before scaling out |
| `log_retention_days` | `30` | Log Analytics retention |

Using a registry other than Docker Hub (GHCR, Quay, a private ACR) needs no
code change — set `registry_server`, `dockerhub_username` (the namespace) and
`dockerhub_token`, or set `container_image` to the full reference.

Full descriptions: [terraform/variables.tf](terraform/variables.tf).

Adding your own plain env vars without touching the module:

```hcl
extra_env = {
  ALLOWED_ORIGINS = "https://chat.example.com"
  FEATURE_FLAG_X  = "true"
}
```

---

## 10. Operating it

```powershell
cd terraform
$app = terraform output -raw container_app_name
$rg  = terraform output -raw resource_group_name

az containerapp logs show -n $app -g $rg --follow        # live logs
az containerapp revision list -n $app -g $rg -o table    # revisions
az containerapp show -n $app -g $rg --query properties.configuration.ingress.fqdn -o tsv
```

Query historical logs in Log Analytics:

```kusto
ContainerAppConsoleLogs_CL
| where ContainerAppName_s == "ca-adkchat-dev"
| where TimeGenerated > ago(1h)
| project TimeGenerated, Log_s
| order by TimeGenerated desc
```

Scale without a redeploy:

```powershell
az containerapp update -n $app -g $rg --min-replicas 2 --max-replicas 10
```

Keep it in Terraform too, or the next `apply` will revert it.

Tear everything down — this deletes the resource group, the registry and every
pushed image, and cannot be undone:

```powershell
.\scripts\destroy.ps1 -AutoApprove
```

---

## 11. CI/CD sample

GitHub Actions, using OIDC so no secrets beyond the OpenAI key:

```yaml
# .github/workflows/deploy.yml
name: Deploy to Azure Container Apps

on:
  push:
    branches: [main]

permissions:
  id-token: write        # required for OIDC federated sign-in
  contents: read

jobs:
  deploy:
    runs-on: ubuntu-latest
    env:
      TF_VAR_openai_api_key: ${{ secrets.OPENAI_API_KEY }}
      DOCKERHUB_TOKEN:       ${{ secrets.DOCKERHUB_TOKEN }}
      # Only needed when the Docker Hub repository is private:
      # TF_VAR_dockerhub_token: ${{ secrets.DOCKERHUB_TOKEN }}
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

      - name: Deploy
        run: |
          ./scripts/deploy.sh \
            --auto-approve \
            --dockerhub-user "${{ vars.DOCKERHUB_USER }}" \
            --image-tag "${GITHUB_SHA::8}"
```

Repository secrets needed: `OPENAI_API_KEY`, `DOCKERHUB_TOKEN`,
`AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, plus a
`DOCKERHUB_USER` variable.

Before using this, move Terraform state into Azure Storage — the backend
template is commented at the top of
[terraform/providers.tf](terraform/providers.tf). Local state does not survive
a CI runner.

---

## 12. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `RuntimeError: OPENAI_API_KEY is not set` | No `.env` and no shell variable. See [3.1](#31-set-your-api-key) |
| `502` from `/api/chat`, logs show `AuthenticationError` | Bad or expired OpenAI key |
| `502`, logs show `RateLimitError` | OpenAI rate limit or no quota on the key |
| `ZoneInfoNotFoundError` | `tzdata` not installed — `pip install -r requirements.txt` |
| `denied: requested access to the resource is denied` on push | Not logged in, or the repository belongs to another account. Run `docker login` and check `dockerhub_username` matches the image namespace |
| `unauthorized: incorrect username or password` on `docker login` | Use a Personal Access Token as the password, not your account password. If the PAT is definitely valid, see the PowerShell note below |
| Same error from PowerShell even with a valid PAT | `$env:DOCKERHUB_TOKEN \| docker login --password-stdin` is broken on Windows PowerShell 5.1: the stdin writer prepends a UTF-8 BOM, so Docker sends `<EF BB BF>dckr_pat_…` as the password. `$OutputEncoding` does not fix it. Use `.\scripts\build_and_push.ps1`, which writes the raw bytes, or test with `cmd /c "type pat.txt \| docker login docker.io -u <user> --password-stdin"` |
| Revision fails with `UNAUTHORIZED` / `manifest unknown` pulling the image | The repo is private but `dockerhub_token` is empty, or the tag does not exist. Confirm with `docker pull docker.io/<user>/adk-chat:<tag>` from a clean machine |
| Pull fails with `toomanyrequests` | Docker Hub anonymous pull-rate limit. Set `dockerhub_token` so Azure pulls authenticated |
| `terraform apply` prompts for `dockerhub_username` | Not set anywhere. Pass `-var`, set `TF_VAR_dockerhub_username`, or add it to `terraform.tfvars` |
| App returns `503` | Still starting. Check `az containerapp logs show --follow` |
| The bot forgets the previous message | You are not passing `session_id` back, or you have `max_replicas > 1` with in-memory sessions. See [section 13](#13-before-you-call-this-production) |
| `exec format error` in the container logs | Image built for ARM. The build scripts pass `--platform linux/amd64`; use them, or add that flag |
| `project_name must be 3-12 characters...` | Terraform validation. Use lowercase letters and digits only, no dashes |
| `dockerhub_username must be lowercase...` | Docker Hub namespaces are lowercase; `-` and `_` are allowed |

Turn on verbose logging to see the full LiteLLM request and the ADK event
stream:

```powershell
$env:LOG_LEVEL = "DEBUG"
.\scripts\run_local.ps1 -SkipInstall
```

---

## 13. Before you call this production

This is a POC. The gaps that matter most:

- **Sessions are in-memory.** They live in one replica's process, so with
  `max_replicas > 1` a user can hit a replica that has never seen their
  history. Set `SESSION_DB_URL` to a PostgreSQL async URL
  (`postgresql+asyncpg://...`), install the `google-adk[db]` extra, or keep
  replicas pinned at 1.
- **No authentication.** Ingress is public and anonymous. Put Container Apps
  built-in auth (Entra ID) or API Management in front of it before exposing it.
- **The OpenAI key is a Container App secret** set from a Terraform variable,
  which means it lands in Terraform state. For production, store it in Key
  Vault and reference it via the app's managed identity, and move state into
  an Azure Storage backend.
- **`ALLOWED_ORIGINS` defaults to `*`.** Narrow it once you know your origins.
- **No rate limiting or cost ceiling.** An open chat endpoint on a metered LLM
  is a billing risk. Add a quota, and an Azure budget alert.

---

## 14. Verified against

The code in this repo was checked against a real install of these versions:

| Component | Version |
|---|---|
| `google-adk` | 2.15.1 |
| `litellm` | 1.112.0 |
| `azurerm` provider | ~> 4.20 |
| Terraform (validation) | 1.9.8 |
| Python (image) | 3.12 |

ADK 2.x detail: `Runner` takes `auto_create_session=False` by default, and
`create_session` / `get_session` / `delete_session` are all coroutines — which
is why [app/chat_service.py](app/chat_service.py) awaits them and creates the
session explicitly.

`tzdata` is a dependency on purpose: Windows ships no system timezone
database, so without it the `get_current_time` tool fails for every zone.
