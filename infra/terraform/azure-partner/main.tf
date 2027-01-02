# One design partner's own deployment: its own resource group, private database, secrets, sign-in app and US-only model.
# Separate from the pilot (../azure-analytics-pilot) and its state. No workflow plans or applies this folder; see README.md.

terraform {
  required_version = ">= 1.9.0" # a variable's validation reads another variable
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 3.117"
    }
    azuread = {
      source  = "hashicorp/azuread"
      version = "~> 2.53"
    }
  }
  # Partial backend: terraform init -backend-config=backend.hcl, with a state key of its own per partner.
  backend "azurerm" {}
}

provider "azurerm" {
  features {
    key_vault {
      purge_soft_delete_on_destroy = false # recoverable for 7 days, as the agreement draft says
    }
    log_analytics_workspace {
      permanently_delete_on_destroy = true # otherwise deleted logs stay recoverable for 14 days
    }
  }
}

provider "azuread" {}

data "azurerm_client_config" "current" {}

locals {
  name = "${var.prefix}-${var.partner_code}"
  tags = {
    Product     = "koraiq-analytics"
    Environment = var.partner_code
    ManagedBy   = "terraform"
  }

  # Each rollout stage includes the ones before it: images can only run once the registry holds them, and the API can only
  # start once the setup job has created its database roles.
  run_setup_job = contains(["database", "app"], var.rollout)
  run_app       = var.rollout == "app"

  pg_host          = azurerm_postgresql_flexible_server.pg.fqdn
  admin_db_url     = "postgresql://${var.postgres_admin_user}:${urlencode(var.postgres_admin_password)}@${local.pg_host}:5432/analytics_warehouse?sslmode=require"
  control_db_url   = "postgresql://analytics_control:${urlencode(var.postgres_control_password)}@${local.pg_host}:5432/analytics_control?sslmode=require"
  warehouse_db_url = "postgresql://analytics_readonly:${urlencode(var.postgres_readonly_password)}@${local.pg_host}:5432/analytics_warehouse?sslmode=require"
  entra_audience   = "api://${local.name}-analytics"
  image            = "${azurerm_container_registry.acr.login_server}/analytics-api:${var.image_tag}"
}

resource "azurerm_resource_group" "rg" {
  name     = "${local.name}-rg"
  location = var.location
  tags     = local.tags
}
