output "api_url" {
  value = local.run_app ? "https://${azurerm_container_app.api[0].ingress[0].fqdn}" : null
}

output "web_url" {
  value = "https://${azurerm_static_web_app.web.default_host_name}"
}

output "static_web_app_deploy_token" {
  value     = azurerm_static_web_app.web.api_key
  sensitive = true
}

output "registry_login_server" {
  value = azurerm_container_registry.acr.login_server
}

output "resource_group" {
  value = azurerm_resource_group.rg.name
}

output "setup_job" {
  value = local.run_setup_job ? azurerm_container_app_job.setup[0].name : null
}

output "entra_audience" {
  value = local.entra_audience
}
