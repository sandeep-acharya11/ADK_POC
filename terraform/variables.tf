###############################################################################
# Azure identity / placement
###############################################################################

variable "tenant_id" {
  description = "Azure AD tenant ID. Leave empty to use ARM_TENANT_ID or the signed-in az CLI context."
  type        = string
  default     = ""
}

variable "subscription_id" {
  description = "Azure subscription ID. Leave empty to use ARM_SUBSCRIPTION_ID or the signed-in az CLI context."
  type        = string
  default     = ""
}

variable "location" {
  description = "Azure region for every resource."
  type        = string
  default     = "westeurope"
}

###############################################################################
# Naming
###############################################################################

variable "project_name" {
  description = "Short lowercase project name used to build resource names (letters and digits only)."
  type        = string
  default     = "adkchat"

  validation {
    condition     = can(regex("^[a-z][a-z0-9]{2,11}$", var.project_name))
    error_message = "project_name must be 3-12 characters, lowercase letters and digits, starting with a letter."
  }
}

variable "environment" {
  description = "Environment suffix, e.g. dev / test / prod."
  type        = string
  default     = "dev"

  validation {
    condition     = can(regex("^[a-z0-9]{2,8}$", var.environment))
    error_message = "environment must be 2-8 lowercase alphanumeric characters."
  }
}

variable "resource_group_name" {
  description = "Resource group name. Leave empty to derive it from project_name and environment."
  type        = string
  default     = ""
}

variable "tags" {
  description = "Tags applied to every resource."
  type        = map(string)
  default = {
    managed-by = "terraform"
    workload   = "adk-multi-agent"
  }
}

###############################################################################
# Container image (Docker Hub)
###############################################################################

variable "dockerhub_username" {
  description = "Your Docker Hub username. Also the namespace of the image repository."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9_-]{1,254}$", var.dockerhub_username))
    error_message = "dockerhub_username must be lowercase; Docker Hub namespaces allow letters, digits, '-' and '_'."
  }
}

variable "dockerhub_token" {
  description = <<-EOT
    Docker Hub access token (preferred) or password, used by Azure to pull the
    image. Leave empty if the repository is PUBLIC - Azure then pulls
    anonymously and no credential is stored anywhere.
    Create a token at https://app.docker.com/settings/personal-access-tokens
    with the 'Public Repo Read-only' or 'Read-only' scope.
  EOT
  type        = string
  default     = ""
  sensitive   = true
}

variable "registry_server" {
  description = "Registry hostname. Docker Hub is docker.io; change only for a different registry."
  type        = string
  default     = "docker.io"
}

variable "image_name" {
  description = "Docker Hub repository name for the supervisor, without the username prefix."
  type        = string
  default     = "adk-supervisor"
}

variable "image_tag" {
  description = "Tag of the supervisor image to deploy. Deploy scripts build and apply latest."
  type        = string
  default     = "latest"

  validation {
    condition     = var.image_tag == "latest"
    error_message = "image_tag must be latest."
  }
}

variable "container_image" {
  description = "Full image reference. Leave empty to build it from registry_server, dockerhub_username, image_name and image_tag."
  type        = string
  default     = ""

  validation {
    condition     = var.container_image == "" || endswith(var.container_image, ":latest")
    error_message = "container_image must be empty or use the :latest tag."
  }
}

###############################################################################
# Application runtime
###############################################################################

variable "openai_api_key" {
  description = "OpenAI API key. Stored as a Container App secret, never as a plain env var."
  type        = string
  sensitive   = true
}

variable "openai_model" {
  description = "LiteLLM model string, including the provider prefix."
  type        = string
  default     = "openai/gpt-4o-mini"
}

variable "openai_api_base" {
  description = "Optional OpenAI-compatible endpoint (e.g. Azure OpenAI). Empty uses api.openai.com."
  type        = string
  default     = ""
}

variable "agent_instruction" {
  description = "System prompt for the supervisor. Empty uses the default baked into the image."
  type        = string
  default     = ""
}

variable "agents" {
  description = "Agent Container Apps to deploy in the shared Container Apps environment, keyed by agent name."
  type = map(object({
    image        = string
    app_name     = optional(string)
    internal     = optional(bool, false)
    cpu          = optional(number, 0.5)
    memory       = optional(string, "1Gi")
    min_replicas = optional(number, 1)
    max_replicas = optional(number, 2)
  }))
  default = {}

  validation {
    condition     = alltrue([for agent in values(var.agents) : endswith(agent.image, ":latest")])
    error_message = "Every agents[*].image must use the :latest tag."
  }
}

###############################################################################
# Agent registry
#
# These settings control how the supervisor discovers and tracks agents.
###############################################################################

variable "registry_token" {
  description = <<-EOT
    Shared secret required by the supervisor's registry write endpoints
    (X-Registry-Token header). Agents must be given the same value.
    Empty leaves the registry open: anyone who can reach the supervisor can
    point it at an agent of their choosing, so set this whenever ingress is
    public.
  EOT
  type        = string
  default     = ""
  sensitive   = true
}

variable "a2a_agent_urls" {
  description = <<-EOT
    Base URLs of agents to register at startup, for agents that cannot
    self-register. Normally empty: agents deployed with scripts/deploy_agent.ps1
    announce themselves.
  EOT
  type        = list(string)
  default     = []
}

variable "registry_refresh_seconds" {
  description = "How often the supervisor re-fetches every agent card and re-checks liveness."
  type        = number
  default     = 60
}

variable "registry_ttl_seconds" {
  description = <<-EOT
    Drop an agent that has been unreachable for this long. 0 keeps unreachable
    agents listed (and marked unreachable) indefinitely, which is friendlier
    during a POC because a restarted agent keeps its place.
  EOT
  type        = number
  default     = 0
}

###############################################################################
# Orchestration limits
###############################################################################

variable "max_delegations_per_turn" {
  description = "Most agent calls the supervisor may make for one user message."
  type        = number
  default     = 12
}

variable "max_llm_calls_per_turn" {
  description = "Hard ceiling on LLM calls for one user message, as a backstop against loops."
  type        = number
  default     = 40
}

variable "log_level" {
  description = "Application log level."
  type        = string
  default     = "INFO"
}

variable "extra_env" {
  description = "Additional plain (non-secret) environment variables for the container."
  type        = map(string)
  default     = {}
}

###############################################################################
# Scaling and sizing
###############################################################################

variable "min_replicas" {
  description = "Minimum replicas. 0 enables scale-to-zero, at the cost of a cold start."
  type        = number
  default     = 1
}

variable "max_replicas" {
  description = "Maximum replicas."
  type        = number
  default     = 3
}

variable "cpu" {
  description = "vCPU per replica. Must pair with memory per the Container Apps allowed combinations."
  type        = number
  default     = 0.5
}

variable "memory" {
  description = "Memory per replica, e.g. 1Gi. Container Apps requires memory = 2 x cpu in Gi."
  type        = string
  default     = "1Gi"
}

variable "max_concurrent_requests" {
  description = "HTTP concurrency per replica before Container Apps scales out."
  type        = number
  default     = 20
}

###############################################################################
# Observability
###############################################################################

variable "log_retention_days" {
  description = "Log Analytics retention in days."
  type        = number
  default     = 30
}
