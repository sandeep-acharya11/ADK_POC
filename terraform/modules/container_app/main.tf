###############################################################################
# Variables
###############################################################################

variable "name" {
  description = "Container App name."
  type        = string
}

variable "resource_group_name" {
  type = string
}

variable "location" {
  type = string
}

variable "container_app_environment_id" {
  type = string
}

variable "image" {
  description = "Fully qualified image reference to run, e.g. docker.io/user/adk-supervisor:latest."
  type        = string
}

variable "registry_server" {
  description = "Registry hostname, e.g. docker.io. Only used when registry_password is set."
  type        = string
  default     = "docker.io"
}

variable "registry_username" {
  description = "Registry username. Leave empty for a public image."
  type        = string
  default     = ""
}

variable "registry_password" {
  description = "Registry password or access token. Empty means the image is public and pulled anonymously."
  type        = string
  default     = ""
  sensitive   = true
}

variable "openai_api_key" {
  description = "Stored as a Container App secret."
  type        = string
  sensitive   = true
}

variable "registry_token" {
  description = <<-EOT
    Shared secret guarding the supervisor's agent-registry write endpoints.
    Stored as a Container App secret. Empty leaves the registry open, which is
    acceptable only when nothing untrusted can reach it.
  EOT
  type        = string
  default     = ""
  sensitive   = true
}

variable "env" {
  description = "Plain (non-secret) environment variables."
  type        = map(string)
  default     = {}
}

variable "target_port" {
  type    = number
  default = 8080
}

variable "external_enabled" {
  description = "Whether ingress is reachable from outside the Container Apps environment."
  type        = bool
  default     = true
}

variable "cpu" {
  type    = number
  default = 0.5
}

variable "memory" {
  type    = string
  default = "1Gi"
}

variable "min_replicas" {
  type    = number
  default = 1
}

variable "max_replicas" {
  type    = number
  default = 3
}

variable "max_concurrent_requests" {
  type    = number
  default = 20
}

variable "tags" {
  type    = map(string)
  default = {}
}

locals {
  # Credentials are optional: a public Docker Hub repository is pulled
  # anonymously, a private one needs a username and access token.
  #
  # nonsensitive() is required here. registry_password is a sensitive
  # variable, so anything derived from it is sensitive too, and Terraform
  # rejects sensitive values in a dynamic block's for_each. Whether the token
  # is empty is not itself a secret - only its contents are - so unmarking
  # just this boolean is safe and leaks nothing into the plan output.
  use_registry_credentials = nonsensitive(var.registry_password) != ""

  # Same reasoning as above: whether a token was supplied is not itself
  # sensitive, only its value, and for_each rejects sensitive values.
  use_registry_token = nonsensitive(var.registry_token) != ""
}

###############################################################################
# Managed identity
#
# Not needed to pull the image from Docker Hub, but it gives the app an Azure
# identity to grant access to other resources later (Key Vault, Storage, a
# database). Its principal ID is exposed as an output.
###############################################################################

resource "azurerm_user_assigned_identity" "this" {
  name                = "id-${var.name}"
  resource_group_name = var.resource_group_name
  location            = var.location
  tags                = var.tags
}

###############################################################################
# The Container App
###############################################################################

resource "azurerm_container_app" "this" {
  name                         = var.name
  resource_group_name          = var.resource_group_name
  container_app_environment_id = var.container_app_environment_id
  revision_mode                = "Single"
  tags                         = var.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.this.id]
  }

  secret {
    name  = "openai-api-key"
    value = var.openai_api_key
  }

  # Docker Hub credentials, only when the repository is private.
  dynamic "secret" {
    for_each = local.use_registry_credentials ? toset(["registry"]) : toset([])
    content {
      name  = "registry-password"
      value = var.registry_password
    }
  }

  dynamic "secret" {
    for_each = local.use_registry_token ? toset(["registry-token"]) : toset([])
    content {
      name  = "registry-token"
      value = var.registry_token
    }
  }

  dynamic "registry" {
    for_each = local.use_registry_credentials ? toset(["registry"]) : toset([])
    content {
      server               = var.registry_server
      username             = var.registry_username
      password_secret_name = "registry-password"
    }
  }

  ingress {
    external_enabled           = var.external_enabled
    target_port                = var.target_port
    transport                  = "auto"
    allow_insecure_connections = false

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    min_replicas = var.min_replicas
    max_replicas = var.max_replicas

    # Scale out on HTTP concurrency. LLM calls are slow and IO-bound, so a
    # modest per-replica concurrency keeps latency predictable.
    http_scale_rule {
      name                = "http-concurrency"
      concurrent_requests = tostring(var.max_concurrent_requests)
    }

    container {
      name   = "app"
      image  = var.image
      cpu    = var.cpu
      memory = var.memory

      # The API key is injected from the secret above, never as plain text.
      env {
        name        = "OPENAI_API_KEY"
        secret_name = "openai-api-key"
      }

      dynamic "env" {
        for_each = local.use_registry_token ? toset(["registry-token"]) : toset([])
        content {
          name        = "REGISTRY_TOKEN"
          secret_name = "registry-token"
        }
      }

      dynamic "env" {
        for_each = var.env
        content {
          name  = env.key
          value = env.value
        }
      }

      liveness_probe {
        transport        = "HTTP"
        port             = var.target_port
        path             = "/healthz"
        initial_delay    = 10
        interval_seconds = 30
      }

      readiness_probe {
        transport               = "HTTP"
        port                    = var.target_port
        path                    = "/readyz"
        interval_seconds        = 10
        failure_count_threshold = 3
        success_count_threshold = 1
      }
    }
  }
}

###############################################################################
# Outputs
###############################################################################

output "name" {
  value = azurerm_container_app.this.name
}

output "fqdn" {
  value = azurerm_container_app.this.ingress[0].fqdn
}

output "url" {
  value = "https://${azurerm_container_app.this.ingress[0].fqdn}"
}

output "principal_id" {
  value = azurerm_user_assigned_identity.this.principal_id
}

output "identity_id" {
  value = azurerm_user_assigned_identity.this.id
}

output "identity_client_id" {
  value = azurerm_user_assigned_identity.this.client_id
}
