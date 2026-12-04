output "resource_group_name" {
  description = "Name of the created resource group."
  value       = azurerm_resource_group.main.name
}

output "location" {
  description = "Region everything was deployed to."
  value       = azurerm_resource_group.main.location
}

output "image_reference" {
  description = "The exact image reference the Container App is configured to run."
  value       = local.image_reference
}

output "container_app_name" {
  description = "Name of the supervisor's Container App."
  value       = module.chat_app.name
}

output "container_app_fqdn" {
  description = "Public hostname of the supervisor."
  value       = module.chat_app.fqdn
}

output "app_url" {
  description = "Open this in a browser to use the chat UI. Also the SUPERVISOR_URL agents register with."
  value       = module.chat_app.url
}

# These let scripts/deploy_agent.ps1 report where Terraform placed an agent.

output "container_app_environment_name" {
  description = "Container Apps environment that onboarded agents are deployed into."
  value       = module.container_app_environment.name
}

output "container_app_environment_default_domain" {
  description = "Domain suffix Container Apps gives every app here; an agent's FQDN is <app-name>.<this>."
  value       = module.container_app_environment.default_domain
}

output "agent_registry_url" {
  description = "GET this to see every agent the supervisor can currently delegate to."
  value       = "${module.chat_app.url}/api/registry/agents"
}

output "agent_app_names" {
  description = "Container App names keyed by configured agent name."
  value       = { for agent_name, app in module.agent_apps : agent_name => app.name }
}

output "agent_app_urls" {
  description = "Agent URLs keyed by configured agent name."
  value       = { for agent_name, app in module.agent_apps : agent_name => app.url }
}

output "container_app_principal_id" {
  description = "Principal ID of the app's managed identity (grant it access to other Azure resources)."
  value       = module.chat_app.principal_id
}
