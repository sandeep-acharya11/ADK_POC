#!/usr/bin/env bash
# End-to-end deploy for Linux/macOS and CI agents.
# Mirrors scripts/deploy.ps1: build/push to Docker Hub -> terraform apply.
#
# Usage:
#   export TF_VAR_openai_api_key="sk-..."
#   export DOCKERHUB_TOKEN="dckr_pat_..."        # for a non-interactive login
#   ./scripts/deploy.sh --dockerhub-user myuser --tenant-id <tenant>
#
# For a PRIVATE repository, Azure also needs the token to pull:
#   export TF_VAR_dockerhub_token="dckr_pat_..."

set -euo pipefail

TENANT_ID="${ARM_TENANT_ID:-}"
SUBSCRIPTION_ID="${ARM_SUBSCRIPTION_ID:-}"
DOCKERHUB_USER="${DOCKERHUB_USER:-}"
IMAGE_NAME="adk-supervisor"
IMAGE_TAG="latest"
REGISTRY_SERVER="docker.io"
VAR_FILE="terraform.tfvars"
AUTO_APPROVE=""
SKIP_BUILD=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --tenant-id)       TENANT_ID="$2"; shift 2 ;;
    --subscription-id) SUBSCRIPTION_ID="$2"; shift 2 ;;
    --dockerhub-user)  DOCKERHUB_USER="$2"; shift 2 ;;
    --image-name)      IMAGE_NAME="$2"; shift 2 ;;
    --image-tag)       IMAGE_TAG="$2"; shift 2 ;;
    --var-file)        VAR_FILE="$2"; shift 2 ;;
    --auto-approve)    AUTO_APPROVE="-auto-approve"; shift ;;
    --skip-build)      SKIP_BUILD="1"; shift ;;
    *) echo "Unknown argument: $1" >&2; exit 1 ;;
  esac
done

if [[ "$IMAGE_TAG" != "latest" ]]; then
  echo "ERROR: Azure deployments must use the latest image tag." >&2
  exit 1
fi

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TF_DIR="$REPO_ROOT/terraform"

for tool in az terraform docker; do
  command -v "$tool" >/dev/null 2>&1 || { echo "ERROR: '$tool' not found on PATH." >&2; exit 1; }
done

# --- Docker Hub username ------------------------------------------------
if [[ -z "$DOCKERHUB_USER" ]]; then
  # POSIX sed rather than `grep -oP`, which is GNU-only and absent on macOS.
  DOCKERHUB_USER="$(sed -n 's/^[[:space:]]*dockerhub_username[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' \
    "$TF_DIR/$VAR_FILE" 2>/dev/null | head -1 || true)"
fi
if [[ -z "$DOCKERHUB_USER" || "$DOCKERHUB_USER" == "your-dockerhub-username" ]]; then
  echo "ERROR: set --dockerhub-user, DOCKERHUB_USER, or dockerhub_username in terraform/$VAR_FILE" >&2
  exit 1
fi

# --- Azure sign-in ------------------------------------------------------
if ! az account show >/dev/null 2>&1; then
  echo "==> Signing in to Azure"
  if [[ -n "$TENANT_ID" ]]; then az login --tenant "$TENANT_ID" >/dev/null; else az login >/dev/null; fi
fi

[[ -n "$SUBSCRIPTION_ID" ]] && az account set --subscription "$SUBSCRIPTION_ID"

SUBSCRIPTION_ID="${SUBSCRIPTION_ID:-$(az account show --query id -o tsv)}"
TENANT_ID="${TENANT_ID:-$(az account show --query tenantId -o tsv)}"
export ARM_SUBSCRIPTION_ID="$SUBSCRIPTION_ID"
export ARM_TENANT_ID="$TENANT_ID"
export TF_VAR_dockerhub_username="$DOCKERHUB_USER"

IMAGE="$REGISTRY_SERVER/$DOCKERHUB_USER/$IMAGE_NAME:$IMAGE_TAG"
echo "    subscription : $SUBSCRIPTION_ID"
echo "    tenant       : $TENANT_ID"
echo "    image        : $IMAGE"

if [[ -z "${TF_VAR_openai_api_key:-}" ]] && ! grep -qE '^\s*openai_api_key\s*=' "$TF_DIR/$VAR_FILE" 2>/dev/null; then
  echo "ERROR: set TF_VAR_openai_api_key or add openai_api_key to terraform/$VAR_FILE" >&2
  exit 1
fi

# --- Phase 1: build and push -------------------------------------------
if [[ -n "$SKIP_BUILD" ]]; then
  echo "==> Phase 1/2: skipped (--skip-build)"
else
  echo "==> Phase 1/2: building and pushing to Docker Hub"
  if [[ -n "${DOCKERHUB_TOKEN:-}" ]]; then
    echo "$DOCKERHUB_TOKEN" | docker login "$REGISTRY_SERVER" --username "$DOCKERHUB_USER" --password-stdin
  fi
  docker build --platform linux/amd64 -t "$IMAGE" -f "$REPO_ROOT/Dockerfile" "$REPO_ROOT"
  docker push "$IMAGE"
fi

# --- Phase 2: terraform -------------------------------------------------
cd "$TF_DIR"

TF_VAR_ARGS=()
[[ -f "$VAR_FILE" ]] && TF_VAR_ARGS=("-var-file=$VAR_FILE")

echo "==> terraform init"
terraform init -input=false

echo "==> Phase 2/2: deploying to Azure Container Apps"
terraform apply -input=false "${TF_VAR_ARGS[@]}" $AUTO_APPROVE \
  "-var=image_tag=$IMAGE_TAG" \
  "-var=image_name=$IMAGE_NAME" \
  "-var=dockerhub_username=$DOCKERHUB_USER"

echo
echo "Deployed: $(terraform output -raw app_url)"
echo "Logs: az containerapp logs show -n $(terraform output -raw container_app_name) -g $(terraform output -raw resource_group_name) --follow"
