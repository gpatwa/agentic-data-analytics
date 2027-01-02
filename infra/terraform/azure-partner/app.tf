resource "azurerm_log_analytics_workspace" "logs" {
  name                = "${local.name}-logs"
  location            = azurerm_resource_group.rg.location
  resource_group_name = azurerm_resource_group.rg.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  daily_quota_gb      = 1
  tags                = local.tags
}

resource "azurerm_container_registry" "acr" {
  name                = "${var.prefix}${var.partner_code}acr"
  resource_group_name = azurerm_resource_group.rg.name
  location            = azurerm_resource_group.rg.location
  sku                 = "Basic"
  admin_enabled       = false
  tags                = local.tags
}

# ---- sign-in: an app of its own, so only people assigned to it can use this deployment ----
resource "azuread_application" "api" {
  display_name     = "${local.name}-analytics-api"
  identifier_uris  = [local.entra_audience]
  sign_in_audience = "AzureADMyOrg"

  api {
    requested_access_token_version = 2
    oauth2_permission_scope {
      id                         = "0e5a2c64-6a3b-4a60-9a4d-6c1f8d2b7e11"
      value                      = "access_as_user"
      type                       = "User"
      admin_consent_display_name = "Use KoraIQ Analytics as the signed-in user"
      admin_consent_description  = "Allows the app to ask governed analytics questions as the signed-in user."
      user_consent_display_name  = "Use KoraIQ Analytics as you"
      user_consent_description   = "Allows the app to ask governed analytics questions as you."
      enabled                    = true
    }
  }

  optional_claims {
    access_token {
      name = "idtyp"
    }
    access_token {
      name = "preferred_username"
    }
  }

  app_role {
    allowed_member_types = ["User"]
    description          = "Ask governed analytics questions (purpose: analytics)."
    display_name         = "Analytics analyst"
    id                   = "1b4f816e-5eaf-48b9-8613-7923830595ad"
    value                = "Analytics.Analyst"
    enabled              = true
  }

  app_role {
    allowed_member_types = ["User"]
    description          = "Decide paused analytics reviews (never your own)."
    display_name         = "Analytics reviewer"
    id                   = "4e3f6c2a-8d1b-4f5e-9a7c-2b6d8e0f1a3c"
    value                = "Analytics.Reviewer"
    enabled              = true
  }

  lifecycle {
    ignore_changes = [owners]
  }
}

resource "azuread_service_principal" "api" {
  client_id                    = azuread_application.api.client_id
  app_role_assignment_required = true
}

# Lets an assigned person get a token with the Azure CLI without a consent prompt (the CLI's well-known client id).
resource "azuread_application_pre_authorized" "azure_cli" {
  application_id       = azuread_application.api.id
  authorized_client_id = "04b07795-8ddb-461a-bbee-02f9e1bf7b46"
  permission_ids       = ["0e5a2c64-6a3b-4a60-9a4d-6c1f8d2b7e11"]
}

resource "azurerm_static_web_app" "web" {
  name                = "${local.name}-web"
  resource_group_name = azurerm_resource_group.rg.name
  location            = "eastus2" # offered in a few regions only; it holds the page, never partner data
  sku_tier            = "Free"
  sku_size            = "Free"
  tags                = local.tags
}

resource "azurerm_container_app_environment" "env" {
  name                       = "${local.name}-cae"
  location                   = azurerm_resource_group.rg.location
  resource_group_name        = azurerm_resource_group.rg.name
  log_analytics_workspace_id = azurerm_log_analytics_workspace.logs.id
  infrastructure_subnet_id   = azurerm_subnet.apps.id
  tags                       = local.tags

  workload_profile {
    name                  = "Consumption"
    workload_profile_type = "Consumption"
  }

  # Azure names its own infrastructure group; a diff here would replace the environment.
  lifecycle {
    ignore_changes = [infrastructure_resource_group_name]
  }
}

# ---- creates the two database roles and grants the sample tables. Runs only when a person starts it. ----
resource "azurerm_container_app_job" "setup" {
  count                        = local.run_setup_job ? 1 : 0
  name                         = "${local.name}-setup"
  location                     = azurerm_resource_group.rg.location
  resource_group_name          = azurerm_resource_group.rg.name
  container_app_environment_id = azurerm_container_app_environment.env.id
  workload_profile_name        = "Consumption"
  replica_timeout_in_seconds   = 300
  replica_retry_limit          = 0
  tags                         = local.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.id["setup"].id]
  }

  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.id["setup"].id
  }

  dynamic "secret" {
    for_each = toset(values(local.setup_env))
    content {
      name                = secret.value
      identity            = azurerm_user_assigned_identity.id["setup"].id
      key_vault_secret_id = azurerm_key_vault_secret.secret[secret.value].versionless_id
    }
  }

  manual_trigger_config {
    parallelism              = 1
    replica_completion_count = 1
  }

  template {
    container {
      name    = "setup"
      image   = local.image
      cpu     = 0.25
      memory  = "0.5Gi"
      command = ["python", "-c", file("${path.module}/database_setup.py")]
      env {
        name  = "WAREHOUSE_TABLES"
        value = join(",", var.warehouse_tables)
      }
      dynamic "env" {
        for_each = local.setup_env
        content {
          name        = env.key
          secret_name = env.value
        }
      }
    }
  }

  depends_on = [azurerm_role_assignment.acr_pull, azurerm_role_assignment.secret_read, azurerm_postgresql_flexible_server_database.db]
}

locals {
  plain_env = {
    ENV                               = "prod"
    ANALYTICS_V2_ENABLED              = "true"
    ANALYTICS_V1_ENABLED              = "false"
    ANALYTICS_DEMO_ENABLED            = "false"
    ANALYTICS_V2_CONTRACTS            = var.certified_contract
    ANALYTICS_SEMANTIC_REGISTRY_PATH  = "/workspace/partner_registry"
    ANALYTICS_INTENT_COVERAGE_TENANTS = var.analytics_tenant
    ANALYTICS_MIGRATE_ON_START        = "true"
    ANALYTICS_LEASE_SECONDS           = "120"
    ANALYTICS_CORS_ORIGINS            = "https://${azurerm_static_web_app.web.default_host_name}"
    ANALYTICS_MIN_COHORT              = tostring(var.min_cohort)
    AZURE_OPENAI_ENDPOINT             = azurerm_cognitive_account.openai.endpoint
    AZURE_OPENAI_DEPLOYMENT           = azurerm_cognitive_deployment.intent.name
    AZURE_OPENAI_API_VERSION          = var.azure_openai_api_version
    AZURE_OPENAI_REASONING_EFFORT     = var.azure_openai_reasoning_effort
    ENTRA_TENANT_ID                   = data.azurerm_client_config.current.tenant_id
    ENTRA_AUDIENCE                    = azuread_application.api.client_id # v2 tokens carry the client id as `aud`
    ANALYTICS_TENANT_MAP              = jsonencode({ (data.azurerm_client_config.current.tenant_id) = var.analytics_tenant })
  }
}

resource "azurerm_container_app" "api" {
  count                        = local.run_app ? 1 : 0
  name                         = "${local.name}-api"
  resource_group_name          = azurerm_resource_group.rg.name
  container_app_environment_id = azurerm_container_app_environment.env.id
  workload_profile_name        = "Consumption"
  revision_mode                = "Single"
  tags                         = local.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.id["api"].id]
  }

  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.id["api"].id
  }

  dynamic "secret" {
    for_each = toset(values(local.api_env))
    content {
      name                = secret.value
      identity            = azurerm_user_assigned_identity.id["api"].id
      key_vault_secret_id = azurerm_key_vault_secret.secret[secret.value].versionless_id
    }
  }

  ingress {
    external_enabled = true
    target_port      = 8090
    transport        = "auto"
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    # Exactly one replica: the answer-row handoff is process-local.
    min_replicas = 1
    max_replicas = 1

    container {
      name   = "analytics-api"
      image  = local.image
      cpu    = 0.5
      memory = "1Gi"

      dynamic "env" {
        for_each = local.plain_env
        content {
          name  = env.key
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.api_env
        content {
          name        = env.key
          secret_name = env.value
        }
      }

      liveness_probe {
        transport = "HTTP"
        port      = 8090
        path      = "/health"
      }
    }
  }

  depends_on = [azurerm_role_assignment.acr_pull, azurerm_role_assignment.secret_read]
}

# Hourly retention purge (policy values when runs end; plans and links after 30 days).
resource "azurerm_container_app_job" "purge" {
  count                        = local.run_app ? 1 : 0
  name                         = "${local.name}-purge"
  location                     = azurerm_resource_group.rg.location
  resource_group_name          = azurerm_resource_group.rg.name
  container_app_environment_id = azurerm_container_app_environment.env.id
  workload_profile_name        = "Consumption"
  replica_timeout_in_seconds   = 300
  replica_retry_limit          = 1
  tags                         = local.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.id["api"].id]
  }

  registry {
    server   = azurerm_container_registry.acr.login_server
    identity = azurerm_user_assigned_identity.id["api"].id
  }

  secret {
    name                = "control-db-url"
    identity            = azurerm_user_assigned_identity.id["api"].id
    key_vault_secret_id = azurerm_key_vault_secret.secret["control-db-url"].versionless_id
  }

  schedule_trigger_config {
    cron_expression          = "17 * * * *"
    parallelism              = 1
    replica_completion_count = 1
  }

  template {
    container {
      name    = "purge"
      image   = local.image
      cpu     = 0.25
      memory  = "0.5Gi"
      command = ["python", "-m", "app.jobs.purge"]
      env {
        name        = "ANALYTICS_CONTROL_DB_URL"
        secret_name = "control-db-url"
      }
    }
  }

  depends_on = [azurerm_role_assignment.acr_pull, azurerm_role_assignment.secret_read]
}

resource "azurerm_consumption_budget_resource_group" "budget" {
  name              = "${local.name}-budget"
  resource_group_id = azurerm_resource_group.rg.id
  amount            = var.monthly_budget_usd
  time_grain        = "Monthly"

  time_period {
    start_date = var.budget_start
  }

  dynamic "notification" {
    for_each = [80, 100]
    content {
      enabled        = true
      threshold      = notification.value
      operator       = "GreaterThan"
      contact_emails = var.budget_emails
    }
  }
}
