# A design partner's own deployment (stage 1: de-identified sample)

Status: **prepared, never deployed.** No workflow plans or applies this folder; creating it needs the owner's go-ahead for a named
deployment. One copy of this stack, with its own state, serves one partner.

It is separate from `../azure-analytics-pilot` because merging a change there applies it to the live pilot.

## How it differs from the pilot

| | Pilot | Here |
|---|---|---|
| Model | Global Standard: prompts may be processed in any geography | Data Zone Standard, US regions only: processed in the United States |
| Database | Public address, open to any Azure service | No public address; reachable only from this deployment's network |
| API's database access | The administrator | Two limited roles: one owns the API's records, one reads the named sample tables |
| Administrator password | Readable by the API | Readable only by the setup job |
| Public demo | On | Off, with no variable to turn it on |
| Contract | `sales-core`, `sales-demo` | The partner's only; the public ones are refused |

Everything is in `centralus` by default: the subscription may not create PostgreSQL in `eastus`, and a private database must be in
its network's region.

Cost: roughly the pilot's 30 to 70 USD a month, plus Azure's charges for running Container Apps in a private network (a load balancer
and public IP) and a DNS zone. Not measured; check the Azure pricing calculator.

## Not ready yet

- **Loading the sample.** The database is private, so a laptop cannot reach it, and no transfer method has been chosen. Nothing here
  loads data.
- **Stage 2, live Databricks.** Left out on purpose: it waits for the independent security review. It also needs work: the API image
  does not install the Azure Key Vault or Databricks packages that Connect imports.
- **Never run on Azure.** Quota for Data Zone Standard, and the model's answers on that deployment type, are untested.

## Names and contracts stay private

This repository is public. Use a code such as `dp1` for `partner_code` (it appears in hostnames), and keep the partner's contract, which
holds its table names and definitions, in a private repository. The contract must be certified by the partner's approver; this stack
does not check who certified it.

## Create it (only after the owner's go-ahead)

Needs the Azure CLI signed in, Terraform 1.9 or later, Docker, and rights to create resources, role assignments and app registrations.

1. Copy the two `.example` files (dropping `.example`) and edit them, then run `./secrets.sh > secrets.auto.tfvars`.
   All three results are git-ignored.
2. `terraform init -backend-config=backend.hcl`, then plan and apply with `rollout = "base"`.
3. Build and push the image. From the repository root, with `<private>` the partner's contract repository (it holds `contracts/`):
   ```bash
   docker build --platform linux/amd64 -t analytics-api-base -f services/analytics-api/Dockerfile .
   docker build --platform linux/amd64 --build-arg BASE=analytics-api-base -t <registry>/analytics-api:<tag> \
     -f infra/terraform/azure-partner/image/Dockerfile <private>
   az acr login -n <registry> && docker push <registry>/analytics-api:<tag>
   ```
4. Set `image_tag` and `rollout = "database"`, apply, then start the setup job and wait for `Succeeded`:
   ```bash
   az containerapp job start -n <setup_job> -g <resource_group>
   az containerapp job execution list -n <setup_job> -g <resource_group> -o table
   ```
5. Set `certified_contract` and `rollout = "app"`, and apply.
6. Publish `apps/analytics-web` as the pilot's README describes, with this stack's `api_url` and deployment token.
7. Invite the partner's people as guests, and assign each one `Analytics.Analyst` or `Analytics.Reviewer` on this deployment's app.
8. After the sample is loaded as the administrator, set `warehouse_tables`, apply, and start the setup job again. It fails if a listed
   table is missing, and removes access to any table not listed.

Before the partner's data arrives, check on synthetic data that a question is answered, and that
`az cognitiveservices account deployment list` shows `DataZoneStandard`.

## Delete it

`terraform destroy`, after giving the partner what the agreement promises. Then delete the sign-in app if it remains, the local secret
files, this partner's state file and its older versions, and any local image. Deleted secrets stay recoverable for 7 days. This has not
been rehearsed, and the time Azure keeps a deleted server's backups has not been confirmed.

## Check a change

Mock providers, no Azure account:

```bash
terraform init -backend=false && terraform validate && terraform test
```
