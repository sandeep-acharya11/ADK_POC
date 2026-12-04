###############################################################################
# Naming
###############################################################################

locals {
  base_name = "${var.project_name}-${var.environment}"

  resource_group_name = var.resource_group_name != "" ? var.resource_group_name : "rg-${local.base_name}"

  tags = merge(var.tags, {
    environment = var.environment
    project     = var.project_name
  })
}

###############################################################################
# Resource group
###############################################################################

resource "azurerm_resource_group" "main" {
  name     = local.resource_group_name
  location = var.location
  tags     = local.tags
}

###############################################################################
# Container Apps environment (includes the Log Analytics workspace)
###############################################################################

module "container_app_environment" {
  source = "./modules/container_app_environment"

  name                = "cae-${local.base_name}"
  workspace_name      = "log-${local.base_name}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  retention_in_days   = var.log_retention_days
  tags                = local.tags
}

###############################################################################
# The supervisor
#
# The supervisor and configured agent apps share the environment, but each
# agent keeps an independent image and settings entry. The supervisor discovers
# each agent at runtime from its A2A card.
###############################################################################

locals {
  # The image lives in Docker Hub and is built and pushed before Terraform
  # runs, so there is no registry to bootstrap here. Set container_image to
  # override the computed reference entirely.
  image_reference = var.container_image != "" ? var.container_image : "${var.registry_server}/${var.dockerhub_username}/${var.image_name}:${var.image_tag}"

  app_env = merge(
    {
      APP_NAME     = "${var.project_name}-${var.environment}"
      PORT         = "8080"
      LOG_LEVEL    = var.log_level
      OPENAI_MODEL = var.openai_model

      # Registry behaviour. Agents self-register, so a_2a_agent_urls is usually
      # empty; it pins agents that cannot call back.
      A2A_AGENT_URLS           = join(",", var.a2a_agent_urls)
      REGISTRY_REFRESH_SECONDS = tostring(var.registry_refresh_seconds)
      REGISTRY_TTL_SECONDS     = tostring(var.registry_ttl_seconds)

      # Bounds on one user turn, so a looping orchestration cannot run up an
      # unbounded bill.
      MAX_DELEGATIONS_PER_TURN = tostring(var.max_delegations_per_turn)
      MAX_LLM_CALLS_PER_TURN   = tostring(var.max_llm_calls_per_turn)
    },
    var.openai_api_base != "" ? { OPENAI_API_BASE = var.openai_api_base } : {},
    var.agent_instruction != "" ? { SUPERVISOR_INSTRUCTION = var.agent_instruction } : {},
    var.extra_env,
  )
}

module "chat_app" {
  source = "./modules/container_app"

  name                         = "ca-${local.base_name}"
  resource_group_name          = azurerm_resource_group.main.name
  location                     = azurerm_resource_group.main.location
  container_app_environment_id = module.container_app_environment.id

  image = local.image_reference

  # Leave dockerhub_token empty for a public repository: Azure then pulls
  # anonymously and no credentials are stored at all.
  registry_server   = var.registry_server
  registry_username = var.dockerhub_username
  registry_password = var.dockerhub_token

  openai_api_key = var.openai_api_key
  registry_token = var.registry_token
  env            = local.app_env

  target_port             = 8080
  cpu                     = var.cpu
  memory                  = var.memory
  min_replicas            = var.min_replicas
  max_replicas            = var.max_replicas
  max_concurrent_requests = var.max_concurrent_requests

  tags = local.tags
}

###############################################################################
# Onboarded agents
###############################################################################

module "agent_apps" {
  source   = "./modules/container_app"
  for_each = var.agents

  name                         = each.value.app_name != null ? each.value.app_name : "ca-agent-${replace(trimsuffix(each.key, "_agent"), "_", "-")}"
  resource_group_name          = azurerm_resource_group.main.name
  location                     = azurerm_resource_group.main.location
  container_app_environment_id = module.container_app_environment.id

  image = each.value.image

  registry_server   = var.registry_server
  registry_username = var.dockerhub_username
  registry_password = var.dockerhub_token

  openai_api_key = var.openai_api_key
  registry_token = var.registry_token
  env = merge(
    {
      AGENT_PUBLIC_URL          = "https://${each.value.app_name != null ? each.value.app_name : "ca-agent-${replace(trimsuffix(each.key, "_agent"), "_", "-")}"}${each.value.internal ? ".internal" : ""}.${module.container_app_environment.default_domain}"
      SUPERVISOR_URL            = module.chat_app.url
      OPENAI_MODEL              = var.openai_model
      PORT                      = "8080"
      REGISTER_INTERVAL_SECONDS = "30"
    },
    var.openai_api_base != "" ? { OPENAI_API_BASE = var.openai_api_base } : {}
  )

  target_port             = 8080
  external_enabled        = !each.value.internal
  cpu                     = each.value.cpu
  memory                  = each.value.memory
  min_replicas            = each.value.min_replicas
  max_replicas            = each.value.max_replicas
  max_concurrent_requests = var.max_concurrent_requests

  tags = local.tags
}
