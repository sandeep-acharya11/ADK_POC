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
# The chat application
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
    },
    var.openai_api_base != "" ? { OPENAI_API_BASE = var.openai_api_base } : {},
    var.agent_instruction != "" ? { AGENT_INSTRUCTION = var.agent_instruction } : {},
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
  env            = local.app_env

  target_port             = 8080
  cpu                     = var.cpu
  memory                  = var.memory
  min_replicas            = var.min_replicas
  max_replicas            = var.max_replicas
  max_concurrent_requests = var.max_concurrent_requests

  tags = local.tags
}
