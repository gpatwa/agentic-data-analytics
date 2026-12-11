#!/usr/bin/env bash
# One-time setup for the Cloudflare landing deploy (.github/workflows/deploy-landing-cloudflare.yml).
#
# The owner runs this once. It:
#   1. opens Cloudflare's API-token page, where the owner creates a token from the "Edit Cloudflare Workers" template
#      (Account resources: their account; Zone resources: koraiq.dev) and pastes it here (input is hidden),
#   2. checks the token with Cloudflare and finds the account ID,
#   3. stores the token as the CLOUDFLARE_API_TOKEN secret and the account ID as the CLOUDFLARE_ACCOUNT_ID variable in
#      the GitHub `pilot-deploy` environment,
#   4. starts the deploy workflow, which publishes https://analytics.koraiq.dev and checks the live site.
# After this, every push to main that changes apps/landing deploys by itself.
#
# The token is never printed, written to disk or passed on a command line: it goes from the hidden prompt to curl and
# gh through stdin only. Needs: gh (signed in with access to the repo), curl, python3.
set -euo pipefail

REPO="${REPO:-gpatwa/agentic-data-analytics}"
ENVIRONMENT="${ENVIRONMENT:-pilot-deploy}"
ZONE="${ZONE:-koraiq.dev}"
WORKFLOW="deploy-landing-cloudflare.yml"
TOKEN_PAGE="https://dash.cloudflare.com/profile/api-tokens"

for cmd in gh curl python3; do
  command -v "$cmd" >/dev/null || { echo "Missing required command: $cmd" >&2; exit 1; }
done
gh auth status >/dev/null 2>&1 || { echo "Run gh auth login first" >&2; exit 1; }
[ -t 0 ] || { echo "Run this in an interactive terminal (the token prompt is hidden)." >&2; exit 1; }

cat <<EOF
Step 1 of 4: create a Cloudflare API token.
  In the page that opens: Create Token -> "Edit Cloudflare Workers" template -> Use template
    Account Resources: Include -> your account
    Zone Resources:    Include -> Specific zone -> $ZONE
  Continue to summary -> Create Token, then copy it.
EOF
if command -v open >/dev/null; then open "$TOKEN_PAGE"; elif command -v xdg-open >/dev/null; then xdg-open "$TOKEN_PAGE"; else echo "  Open: $TOKEN_PAGE"; fi

IFS= read -rsp "Paste the token (hidden), then press Enter: " CF_TOKEN; echo
[ -n "$CF_TOKEN" ] || { echo "No token entered." >&2; exit 1; }
trap 'unset CF_TOKEN' EXIT

# Calls the Cloudflare API with the token in a header read from stdin, so it never appears in the process list.
cf_api() {
  printf 'header = "Authorization: Bearer %s"\n' "$CF_TOKEN" | curl -fsS --config - "https://api.cloudflare.com/client/v4$1"
}

echo "Step 2 of 4: checking the token with Cloudflare"
cf_api /user/tokens/verify | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("success") and d["result"]["status"]=="active" else 1)' \
  || { echo "Cloudflare did not accept the token (not active)." >&2; exit 1; }

ACCOUNTS_JSON="$(cf_api '/accounts?per_page=50')"
ACCOUNT_ID="$(python3 -c '
import json, sys
accts = json.loads(sys.argv[1]).get("result") or []
if len(accts) == 1:
    print(accts[0]["id"])
else:
    for a in accts:
        print("  " + a["id"] + "  " + a["name"], file=sys.stderr)
' "$ACCOUNTS_JSON")"
if [ -z "$ACCOUNT_ID" ]; then
  read -rp "The token can see several accounts (listed above). Account ID to use: " ACCOUNT_ID
fi
[[ "$ACCOUNT_ID" =~ ^[0-9a-f]{32}$ ]] || { echo "That is not a Cloudflare account ID." >&2; exit 1; }

ZONE_OK="$(cf_api "/zones?name=$ZONE&account.id=$ACCOUNT_ID" | python3 -c 'import json,sys; print(len(json.load(sys.stdin).get("result") or []))')"
[ "$ZONE_OK" = "1" ] || { echo "The token cannot see the $ZONE zone in that account; add it under Zone Resources." >&2; exit 1; }
echo "  Token is active and can reach account $ACCOUNT_ID and zone $ZONE."

echo "Step 3 of 4: saving to the GitHub $ENVIRONMENT environment of $REPO"
printf '%s' "$CF_TOKEN" | gh secret set CLOUDFLARE_API_TOKEN --repo "$REPO" --env "$ENVIRONMENT"
gh variable set CLOUDFLARE_ACCOUNT_ID --repo "$REPO" --env "$ENVIRONMENT" --body "$ACCOUNT_ID"
unset CF_TOKEN

echo "Step 4 of 4: starting the first deploy"
gh workflow run "$WORKFLOW" --repo "$REPO" --ref main -f mode=deploy
echo "Started. Follow it with: gh run watch --repo $REPO \$(gh run list --repo $REPO --workflow $WORKFLOW --limit 1 --json databaseId -q '.[0].databaseId')"
echo "From now on every push to main that changes apps/landing deploys by itself."
