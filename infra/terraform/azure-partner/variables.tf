variable "prefix" {
  type    = string
  default = "koraiq"
}

variable "partner_code" {
  description = "A neutral code for the partner (for example dp1). It appears in public hostnames, so never the partner's name."
  type        = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9]{1,9}$", var.partner_code)) && var.partner_code != "pilot"
    error_message = "partner_code must be 2 to 10 lower-case letters or digits, start with a letter, and not be \"pilot\"."
  }
}

variable "rollout" {
  description = "How far to go: base (no containers), database (adds the setup job), app (adds the API and the purge job)."
  type        = string
  default     = "base"
  validation {
    condition     = contains(["base", "database", "app"], var.rollout)
    error_message = "rollout must be base, database or app."
  }
}

variable "location" {
  description = "Region of everything, the database and model included. A United States region: the model deployment processes prompts in the United States only when its account is there."
  type        = string
  default     = "centralus" # the subscription may not create PostgreSQL in eastus
  validation {
    condition     = contains(["centralus", "eastus", "eastus2", "northcentralus", "southcentralus", "westus", "westus3"], var.location)
    error_message = "location must be a United States region that offers the model as Data Zone Standard."
  }
}

variable "image_tag" {
  description = "Tag of analytics-api in this deployment's registry (see image/Dockerfile). Required from the database stage on."
  type        = string
  default     = ""
  validation {
    condition     = var.rollout == "base" || var.image_tag != ""
    error_message = "image_tag is required once rollout is database or app."
  }
}

variable "certified_contract" {
  description = "The partner's certified contract as id@version, baked into the image. Required at the app stage. The public pilot and demo contracts are refused."
  type        = string
  default     = ""
  validation {
    condition     = var.certified_contract == "" ? var.rollout != "app" : can(regex("^[^@,]+@[^@,]+$", var.certified_contract)) && !can(regex("^(sales-core|sales-demo|olist-commerce)@", var.certified_contract))
    error_message = "certified_contract must be one id@version, the partner's own, and is required when rollout is app."
  }
}

variable "analytics_tenant" {
  description = "The tenant_id inside the partner's certified contract. Signed-in people map to it."
  type        = string
  validation {
    condition     = can(regex("^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$", var.analytics_tenant)) && !contains(["tenant-a", "tenant-demo"], var.analytics_tenant)
    error_message = "analytics_tenant must be a plain tenant id, and not the pilot's or the demo's."
  }
}

variable "warehouse_tables" {
  description = "The sample tables the API may read (schema public). The setup job grants these and nothing else."
  type        = list(string)
  default     = []
  validation {
    condition     = length(var.warehouse_tables) <= 5 && alltrue([for t in var.warehouse_tables : can(regex("^[a-z_][a-z0-9_]{0,62}$", t))])
    error_message = "At most 5 tables, each a plain lower-case name."
  }
}

variable "min_cohort" {
  description = "Smallest group a result may show (security finding F-03)."
  type        = number
  default     = 10
  validation {
    condition     = var.min_cohort >= 10
    error_message = "min_cohort must be at least 10; a lower value needs the partner's written agreement and a change here."
  }
}

variable "model_name" {
  type    = string
  default = "gpt-6-luna"
}

variable "model_version" {
  type    = string
  default = "2026-09-22"
}

variable "model_capacity" {
  description = "Thousands of tokens per minute. Data Zone Standard has its own quota in the subscription."
  type        = number
  default     = 10
}

variable "azure_openai_api_version" {
  type    = string
  default = "2025-04-01-preview"
}

variable "azure_openai_reasoning_effort" {
  type    = string
  default = "medium"
}

variable "postgres_admin_user" {
  type    = string
  default = "analyticsadmin"
}

variable "postgres_admin_password" {
  description = "Used only by the setup job, never by the API."
  type        = string
  sensitive   = true
}

variable "postgres_control_password" {
  description = "Password of the role that owns the API's own records. It cannot open the sample database."
  type        = string
  sensitive   = true
}

variable "postgres_readonly_password" {
  description = "Password of the role that reads the sample."
  type        = string
  sensitive   = true
}

variable "run_id_key" {
  type      = string
  sensitive = true
  validation {
    condition     = length(var.run_id_key) >= 32
    error_message = "run_id_key must be at least 32 characters."
  }
}

variable "api_key" {
  description = "Shared key the web app sends; identity comes from the Entra token."
  type        = string
  sensitive   = true
}

variable "monthly_budget_usd" {
  type    = number
  default = 150
}

variable "budget_emails" {
  description = "Who gets the budget alerts."
  type        = list(string)
  validation {
    condition     = length(var.budget_emails) > 0
    error_message = "Name at least one address for the budget alerts."
  }
}

variable "budget_start" {
  description = "First day of the month the deployment is created in, for example 2027-02-01T00:00:00Z."
  type        = string
  validation {
    condition     = can(regex("^20[0-9]{2}-[0-9]{2}-01T00:00:00Z$", var.budget_start))
    error_message = "budget_start must be the first day of a month, as YYYY-MM-01T00:00:00Z."
  }
}
