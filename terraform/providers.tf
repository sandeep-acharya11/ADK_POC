terraform {
  required_version = ">= 1.6.0"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.20"
    }
  }

  # For a team or a pipeline, move state into Azure Storage by filling this in
  # and running `terraform init -migrate-state`. Local state is fine for a POC.
  #
  # backend "azurerm" {
  #   resource_group_name  = "rg-tfstate"
  #   storage_account_name = "sttfstate<unique>"
  #   container_name       = "tfstate"
  #   key                  = "adk-supervisor.tfstate"
  # }
}

provider "azurerm" {
  features {}

  # Passing null lets the provider fall back to ARM_SUBSCRIPTION_ID /
  # ARM_TENANT_ID or to the account the Azure CLI is signed in to.
  subscription_id = var.subscription_id != "" ? var.subscription_id : null
  tenant_id       = var.tenant_id != "" ? var.tenant_id : null
}
