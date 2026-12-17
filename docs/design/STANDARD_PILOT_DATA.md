# Where the standard-answers pilot data lives

Status: **proposal, awaiting the owner's decision.** Nothing here is approved, built or deployed. Written 2026-12-16.

## The problem

The security-review bar for one standard-answers pilot tenant is built (`app/runtime/standard_pilot.py`, PR #260). It cannot be
turned on in the deployment yet, for one reason:

- **Standard answers run only on an isolated DuckDB engine.** The wiring refuses any other gateway (`_wiring_fault`): the engine
  must copy the permitted columns into memory and then refuse every file path, with the restricted columns not present at all. This
  came from the 2026-12-08 review (N1), where a validator gap read a hidden column straight from a file.
- **The deployed pilot reads PostgreSQL.** One Azure Container App (0.5 CPU, 1 GiB memory, one replica) runs the certified path
  against the `analytics_warehouse` database on a B1ms PostgreSQL server. It serves `sales-core@v1` and the anonymous demo
  `sales-demo@v1`, both small synthetic tables loaded by `infra/terraform/azure-analytics-pilot/bootstrap.sql`.
- **Every live result we have is on DuckDB.** The standard eval reached 270 of 270 live on 2026-12-15 on Online Retail II (contract
  v4, 1,067,371 rows). The prompt, the validator, the join guard and the attack set are all written for DuckDB's dialect.

So the pilot tenant needs its data available to DuckDB inside the container, while its certified answers keep coming from PostgreSQL.

## Which data

Decision 7 of the security review says public or synthetic data only. **Recommended: UCI Online Retail II, contract
`online-retail-ii-v4`.**

- **Licence:** CC BY 4.0, verified (`REALISTIC_DATA_SOURCE_REVIEW.md`). It can be shown publicly with the credit line.
- **Evidence:** it is the dataset of every standard-answer eval, so the pilot runs on the measured setup.
- **Entitlements:** it passes the new wiring check: no filter set from the person, and one purpose (`analytics`) across all 9 policies.
- **Restricted column:** `customer_id`, hidden at the gateway.

The current deployed tenants are not suitable. `sales-demo` is anonymous (see "The demo tenant" below), and `sales-core` has 100
rows with nothing a model-written query would add to.

## Options

| | How the data reaches DuckDB | One copy of the data? | Infra change | Code | Main risk |
|---|---|---|---|---|---|
| **A. Snapshot at start-up** | The service reads the tenant's certified tables from PostgreSQL with the read-only role, leaves out restricted columns, writes Parquet to local disk, and DuckDB copies it into memory per query | **Yes**: PostgreSQL stays the source | Load Online Retail II into the warehouse; probably more memory | An exporter and a setting naming the tenant (M) | Start-up time grows; snapshot goes stale if the warehouse table changes |
| **B. Parquet in the image** | The Parquet file ships in the container image | No: a PostgreSQL copy for certified answers and a Parquet copy for standard answers | Same warehouse load, same memory | A setting and a start-up check that the two copies match (S) | The copies drift; a data change needs an image build |
| **C. Mounted storage** | Parquet on Azure Files or Blob storage, mounted into the container | No, as B | A storage account, a mount and access for the app's identity | As B (S) | The most new infrastructure for public data |
| **D. Model SQL on PostgreSQL** | Drop DuckDB for the standard path and run on a hardened read-only role | Yes | Little | Rewrite the validator, guards, prompt and isolation for PostgreSQL; rerun every eval and attack set (L) | Throws away the evidence; a new isolation design |

Rejected outright: DuckDB's `postgres` extension attached to the warehouse. It needs external access, which the isolated engine
turns off on purpose.

## Recommendation: A, the snapshot at start-up

- **One source of truth.** Certified and standard answers read the same rows, so they cannot disagree because of the data.
- **Restricted columns are never written to disk.** The exporter selects only the open columns, so the hidden-column rule holds
  before DuckDB is involved.
- **It is the shape real tenants need later.** A customer's data lives in their warehouse, not in our image. The same exporter,
  pointed at a connected warehouse, is how standard answers would reach it after the DuckDB proof. Today it stays PostgreSQL-only.
- **Start-up check:** the snapshot's row count must equal the warehouse's, or the service starts with standard answers off and
  says why in `/health`. It must not fail closed by crashing the certified path.

Pick B instead if you want the smallest change for a short pilot. It is about a day less work. The price is two copies and a
rebuild for any data change.

## Memory and cost

- **Data size.** The isolated engine copies the open columns into memory for each query. The design note in `duckdb_gateway.py`
  measures about 0.1 s per million rows, so about 0.1 s here. The DuckDB memory limit is 512 MB per connection.
- **The container has 1 GiB in all**, for the API and DuckDB together. Two standard queries at once could each reach 512 MB.
- **Two choices:**
  - (i) allow one standard query at a time on the 1 GiB container; or
  - (ii) raise the container to 1 CPU and 2 GiB.
- **Recommended:** (i) for the pilot, since it has one tenant and a 20-questions-per-person-per-hour limit. Revisit if people are
  seen waiting. (ii) changes the Azure bill. **Not checked:** what (ii) costs against the $100 monthly budget.

## The demo tenant

The public demo is anonymous. **Standard answers must not be turned on for the demo tenant.** Anyone could then make the
model write SQL against hosted data, which is a different risk from a signed-in pilot. The pilot tenant should be a new,
signed-in tenant (in `ANALYTICS_TENANT_MAP`). `build_pilot_standard` should refuse the demo tenant by name; that is a one-line
check to add with the wiring.

## What turning it on would take (option A)

1. **Code (local, DuckDB and SQLite tests only):**
   - the exporter;
   - a setting `ANALYTICS_STANDARD_PILOT_TENANT`, empty by default;
   - `build_pilot_runtime` calling `build_pilot_standard` for that tenant, with the durable audit chain on the control database;
   - one standard query at a time;
   - the demo-tenant refusal;
   - `/health` reporting whether standard answers are on and why not.
2. **Data:** a `bootstrap.sql` step that loads Online Retail II v4 into the warehouse (a scripted load from the UCI file), and the
   credit line wherever answers are shown.
3. **Deployment (needs your explicit ask):**
   - `online-retail-ii@v4` added to `v2_contracts`;
   - a new signed-in tenant in the tenant map;
   - the setting naming it;
   - apply, deploy and run the warehouse load.
4. **Before switching on (needs your go-ahead per run):** a live hostile run against that tenant (security review item 6).
5. **Switching on:** your go-ahead, recorded in the program file.

Steps 1 and 2 can be built and tested locally with nothing turned on. Steps 3 to 5 each need your words.

## Decisions for you

1. **Data:** Online Retail II v4 for the pilot tenant? (yes / other)
2. **Option:** A (snapshot at start-up) or B (Parquet in the image)?
3. **Memory:** one standard query at a time on 1 GiB, or raise the container to 2 GiB?
4. **Go-ahead to build steps 1 and 2** (code and the load script, nothing deployed)?

## Not verified

- No exporter or start-up timing was measured. The B1ms export time for 1.07 million rows is an estimate (tens of seconds).
- Peak memory for this table in the isolated engine was not measured on 1 GiB.
- Container Apps pricing for 1 CPU and 2 GiB was not checked.
- Whether the anonymous demo can reach standard answers today was not tested. It cannot in the deployment, because no standard
  service is wired; the refusal above is for when one is.
