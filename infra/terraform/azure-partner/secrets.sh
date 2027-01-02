#!/usr/bin/env bash
# Prints a secrets.auto.tfvars with fresh random values. Keep the file out of git (it is ignored); store it in your password manager.
set -euo pipefail
umask 077
password() { echo "$(openssl rand -hex 20)Aa1!"; }
cat <<TFVARS
postgres_admin_password    = "$(password)"
postgres_control_password  = "$(password)"
postgres_readonly_password = "$(password)"
run_id_key                 = "$(openssl rand -hex 32)"
api_key                    = "$(openssl rand -hex 24)"
TFVARS
