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
  description = "Name of the Container App."
  value       = module.chat_app.name
}

output "container_app_fqdn" {
  description = "Public hostname of the chat app."
  value       = module.chat_app.fqdn
}

output "app_url" {
  description = "Open this in a browser to use the chat UI."
  value       = module.chat_app.url
}

output "container_app_principal_id" {
  description = "Principal ID of the app's managed identity (grant it access to other Azure resources)."
  value       = module.chat_app.principal_id
}
