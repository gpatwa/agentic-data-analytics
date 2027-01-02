# ---- network: the database has no public address; only this network can reach it ----
resource "azurerm_virtual_network" "net" {
  name                = "${local.name}-net"
  location            = azurerm_resource_group.rg.location
  resource_group_name = azurerm_resource_group.rg.name
  address_space       = ["10.40.0.0/16"]
  tags                = local.tags
}

resource "azurerm_subnet" "apps" {
  name                 = "apps"
  resource_group_name  = azurerm_resource_group.rg.name
  virtual_network_name = azurerm_virtual_network.net.name
  address_prefixes     = ["10.40.0.0/24"]
  delegation {
    name = "container-apps"
    service_delegation {
      name    = "Microsoft.App/environments"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}

resource "azurerm_subnet" "database" {
  name                 = "database"
  resource_group_name  = azurerm_resource_group.rg.name
  virtual_network_name = azurerm_virtual_network.net.name
  address_prefixes     = ["10.40.1.0/28"]
  delegation {
    name = "postgresql"
    service_delegation {
      name    = "Microsoft.DBforPostgreSQL/flexibleServers"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }

  # Azure adds the Storage endpoint to this subnet itself.
  lifecycle {
    ignore_changes = [service_endpoints]
  }
}

resource "azurerm_private_dns_zone" "database" {
  name                = "${local.name}.private.postgres.database.azure.com"
  resource_group_name = azurerm_resource_group.rg.name
  tags                = local.tags
}

resource "azurerm_private_dns_zone_virtual_network_link" "database" {
  name                  = "database"
  resource_group_name   = azurerm_resource_group.rg.name
  private_dns_zone_name = azurerm_private_dns_zone.database.name
  virtual_network_id    = azurerm_virtual_network.net.id
  tags                  = local.tags
}

# ---- PostgreSQL: the API's own records, and the partner's sample ----
resource "azurerm_postgresql_flexible_server" "pg" {
  name                          = "${local.name}-pg"
  resource_group_name           = azurerm_resource_group.rg.name
  location                      = azurerm_resource_group.rg.location
  version                       = "16"
  sku_name                      = "B_Standard_B1ms"
  storage_mb                    = 32768
  backup_retention_days         = 7 # the agreement draft promises backups expire within 7 days
  geo_redundant_backup_enabled  = false
  administrator_login           = var.postgres_admin_user
  administrator_password        = var.postgres_admin_password
  public_network_access_enabled = false
  delegated_subnet_id           = azurerm_subnet.database.id
  private_dns_zone_id           = azurerm_private_dns_zone.database.id
  tags                          = local.tags

  depends_on = [azurerm_private_dns_zone_virtual_network_link.database]

  lifecycle {
    ignore_changes = [zone]
  }
}

resource "azurerm_postgresql_flexible_server_database" "db" {
  for_each  = toset(["analytics_control", "analytics_warehouse"])
  name      = each.value
  server_id = azurerm_postgresql_flexible_server.pg.id
  charset   = "UTF8"
  collation = "en_US.utf8"
}

# ---- secrets. The API and the setup job have different identities, so the API cannot read the administrator's password. ----
resource "azurerm_key_vault" "kv" {
  name                       = "${local.name}-kv"
  location                   = azurerm_resource_group.rg.location
  resource_group_name        = azurerm_resource_group.rg.name
  tenant_id                  = data.azurerm_client_config.current.tenant_id
  sku_name                   = "standard"
  enable_rbac_authorization  = true
  soft_delete_retention_days = 7
  purge_protection_enabled   = false
  tags                       = local.tags
}

resource "azurerm_role_assignment" "deployer_kv" {
  scope                = azurerm_key_vault.kv.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = data.azurerm_client_config.current.object_id
  lifecycle {
    ignore_changes = [principal_id]
  }
}

locals {
  secrets = {
    "run-id-key"        = var.run_id_key
    "api-key"           = var.api_key
    "control-db-url"    = local.control_db_url
    "warehouse-db-url"  = local.warehouse_db_url
    "openai-api-key"    = azurerm_cognitive_account.openai.primary_access_key
    "admin-db-url"      = local.admin_db_url
    "control-password"  = var.postgres_control_password
    "readonly-password" = var.postgres_readonly_password
  }
  api_env = {
    ANALYTICS_RUN_ID_KEY     = "run-id-key"
    ANALYTICS_API_KEY        = "api-key"
    ANALYTICS_CONTROL_DB_URL = "control-db-url"
    ANALYTICS_DB_URL         = "warehouse-db-url"
    AZURE_OPENAI_API_KEY     = "openai-api-key"
  }
  setup_env = {
    ADMIN_DB_URL      = "admin-db-url"
    CONTROL_PASSWORD  = "control-password"
    READONLY_PASSWORD = "readonly-password"
  }
}

resource "azurerm_key_vault_secret" "secret" {
  for_each     = nonsensitive(toset(keys(local.secrets)))
  name         = each.value
  value        = local.secrets[each.value]
  key_vault_id = azurerm_key_vault.kv.id
  depends_on   = [azurerm_role_assignment.deployer_kv]
}

resource "azurerm_user_assigned_identity" "id" {
  for_each            = toset(["api", "setup"])
  name                = "${local.name}-${each.value}"
  location            = azurerm_resource_group.rg.location
  resource_group_name = azurerm_resource_group.rg.name
  tags                = local.tags
}

resource "azurerm_role_assignment" "acr_pull" {
  for_each             = azurerm_user_assigned_identity.id
  scope                = azurerm_container_registry.acr.id
  role_definition_name = "AcrPull"
  principal_id         = each.value.principal_id
}

resource "azurerm_role_assignment" "secret_read" {
  for_each = merge(
    { for s in values(local.api_env) : "api/${s}" => { who = "api", secret = s } },
    { for s in values(local.setup_env) : "setup/${s}" => { who = "setup", secret = s } },
  )
  scope                = azurerm_key_vault_secret.secret[each.value.secret].resource_versionless_id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_user_assigned_identity.id[each.value.who].principal_id
}

# ---- the model: Data Zone Standard, so prompts are processed in the United States only (owner decision, 2027-01-01) ----
resource "azurerm_cognitive_account" "openai" {
  name                  = "${local.name}-openai"
  location              = azurerm_resource_group.rg.location
  resource_group_name   = azurerm_resource_group.rg.name
  kind                  = "OpenAI"
  sku_name              = "S0"
  custom_subdomain_name = "${local.name}-openai"
  tags                  = local.tags
}

resource "azurerm_cognitive_deployment" "intent" {
  name                 = "${var.model_name}-us"
  cognitive_account_id = azurerm_cognitive_account.openai.id
  rai_policy_name      = "Microsoft.DefaultV2"
  model {
    format  = "OpenAI"
    name    = var.model_name
    version = var.model_version
  }
  scale {
    type     = "DataZoneStandard" # never GlobalStandard: that may process prompts in any geography
    capacity = var.model_capacity
  }
}
