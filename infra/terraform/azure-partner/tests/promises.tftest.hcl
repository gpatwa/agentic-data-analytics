# Checks the promises in the partner agreement against the plan. Uses mock providers: needs no Azure account, creates nothing.
# Run: terraform init -backend=false && terraform test

mock_provider "azurerm" {
  mock_data "azurerm_client_config" {
    defaults = {
      tenant_id = "00000000-0000-0000-0000-000000000001"
      object_id = "00000000-0000-0000-0000-000000000002"
    }
  }
}
mock_provider "azuread" {}

variables {
  partner_code               = "dp1"
  analytics_tenant           = "dp1"
  budget_emails              = ["a@example.com"]
  budget_start               = "2027-02-01T00:00:00Z"
  postgres_admin_password    = "test"
  postgres_control_password  = "test"
  postgres_readonly_password = "test"
  run_id_key                 = "0123456789abcdef0123456789abcdef"
  api_key                    = "test"
}

run "base_starts_no_container" {
  command = plan
  assert {
    condition     = length(azurerm_container_app.api) + length(azurerm_container_app_job.setup) + length(azurerm_container_app_job.purge) == 0
    error_message = "The base stage must not need an image."
  }
  assert {
    condition     = azurerm_cognitive_deployment.intent.scale[0].type == "DataZoneStandard" && azurerm_cognitive_account.openai.location == "centralus"
    error_message = "The model must be a United States data zone deployment."
  }
  assert {
    condition     = azurerm_postgresql_flexible_server.pg.public_network_access_enabled == false && azurerm_postgresql_flexible_server.pg.backup_retention_days == 7
    error_message = "The database must be private, with 7-day backups."
  }
}

run "database_stage_adds_only_the_setup_job" {
  command = plan
  variables {
    rollout   = "database"
    image_tag = "t1"
  }
  assert {
    condition     = length(azurerm_container_app_job.setup) == 1 && length(azurerm_container_app.api) == 0
    error_message = "The database stage adds the setup job and not the API."
  }
}

run "app_stage" {
  command = plan
  variables {
    rollout            = "app"
    image_tag          = "t1"
    certified_contract = "partner-orders@v1"
  }
  assert {
    condition     = local.plain_env.ANALYTICS_DEMO_ENABLED == "false" && local.plain_env.ANALYTICS_V2_CONTRACTS == "partner-orders@v1" && local.plain_env.ANALYTICS_MIN_COHORT == "10"
    error_message = "No demo, the partner's contract only, and small groups withheld."
  }
  assert {
    condition     = length(setintersection(values(local.api_env), values(local.setup_env))) == 0 && !contains(values(local.api_env), "admin-db-url")
    error_message = "The API must not share a secret with the setup job."
  }
}

run "refuses_a_region_outside_the_us" {
  command = plan
  variables {
    location = "westeurope"
  }
  expect_failures = [var.location]
}

run "refuses_the_public_contracts" {
  command = plan
  variables {
    rollout            = "app"
    image_tag          = "t1"
    certified_contract = "sales-demo@v1"
  }
  expect_failures = [var.certified_contract]
}

run "refuses_the_app_without_a_contract" {
  command = plan
  variables {
    rollout   = "app"
    image_tag = "t1"
  }
  expect_failures = [var.certified_contract]
}
