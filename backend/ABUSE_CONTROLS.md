# Free short-report abuse controls

`POST /check-car` remains free to the user and does not debit the wallet. It
does make a paid provider request, so the backend atomically enforces both a
per-client rate limit and provider-spend reservations before contacting the
provider.

## Configuration

Set these variables on the backend host:

| Variable | Default | Meaning |
| --- | ---: | --- |
| `AUTOCHECK_SHORT_CHECK_COST_RUB` | `2.10` | Maximum expected provider charge reserved for each short check. Set this at or above the highest possible provider price per invocation. |
| `AUTOCHECK_PROVIDER_DAILY_BUDGET_RUB` | `100.00` | Maximum reserved/settled provider spend per UTC day. |
| `AUTOCHECK_PROVIDER_TOTAL_BUDGET_RUB` | `1000.00` | Cumulative spend ceiling stored in the database; it does not reset daily. Increase deliberately to authorize a larger lifetime budget. |
| `AUTOCHECK_TRUSTED_PROXIES` | empty | Comma-separated proxy IPs/CIDRs allowed to supply `X-Forwarded-For`. Keep empty for direct connections. |
| `AUTOCHECK_DB_PATH` | `backend/autocheck.sqlite3` | SQLite database path used while `AUTOCHECK_DATABASE_BACKEND=sqlite`. |
| `AUTOCHECK_DATABASE_BACKEND` | `sqlite` | Set to `postgres` only after a verified migration to the shared PostgreSQL database. |
| `DATABASE_URL` | unset | Required connection URL when `AUTOCHECK_DATABASE_BACKEND=postgres`; keep it in the host's secret environment, never in source control. |

Budgets use the provider's reported amount when it is valid, but never settle
below the configured reservation. If the provider price is omitted or
unparseable, the configured reservation remains counted. A timeout or uncertain
provider error also remains reserved because the provider may already have
charged the request. Limits fail closed: database/configuration errors produce
HTTP 503 and no provider call; exhausted limits produce HTTP 429 and no provider
call.

## Monitoring and recovery

The selected primary database is the sole source of truth for reservations and
completed responses. Each new reservation has a 120-second execution lease.
While that lease is active, a duplicate request with the same idempotency key
returns HTTP 409 (still running). If the lease expires without a saved result,
the API returns HTTP 424 with an explicit uncertain state; it keeps the spend
reservation and blocks another provider call for that key. The mobile client
preserves the key for this response. If the original worker later completes,
the saved result can still be replayed with that key.

If the provider returns a result but the database cannot persist it, the API
returns HTTP 503 and leaves the reservation in place. The report may need
manual support/reconciliation; do not release an uncertain reservation or
retry with a new key until the provider billing outcome is checked. This
deliberate fail-closed behavior avoids a second independent journal whose
backup could be out of sync with the wallet and spend ledger.

Distinguish HTTP 429 (request-rate or configured spend ceiling reached) from
HTTP 503 (abuse-control storage/configuration unavailable). Check the configured
daily and cumulative ceilings in `AUTOCHECK_PROVIDER_DAILY_BUDGET_RUB` and
`AUTOCHECK_PROVIDER_TOTAL_BUDGET_RUB`, and compare them with
`provider_spend_reservations` in the primary SQLite database.

## Deployment topology and proxies

The SQLite backend uses `BEGIN IMMEDIATE` to serialize reservations across workers sharing one local persistent database file. The PostgreSQL adapter uses a transaction-scoped advisory lock to preserve the same serialized-write behavior across replicas. PostgreSQL remains opt-in: first stop writes, take and verify a SQLite backup, run `python -m backend.migrate_sqlite_to_postgres --sqlite-path <backup.sqlite3>` with `DATABASE_URL` pointing to an empty PostgreSQL schema, inspect the printed row counts, then set `AUTOCHECK_DATABASE_BACKEND=postgres` in the deployment environment. Do not point the live app at an empty PostgreSQL database or run the migration against a non-empty schema. Keep the SQLite backup until production smoke tests and balance reconciliation are complete. Losing/restoring an older database also restores older counters and budget state, so protect and monitor backups.

Only configure proxy CIDRs that are under operator control. The proxy must
overwrite or correctly append `X-Forwarded-For`; the application ignores
forwarding headers when the direct peer is not on the trusted list. The
Procfile disables Uvicorn's independent proxy-header rewriting so the
application can validate the actual peer against this allowlist. Do not trust
arbitrary client-provided proxy headers or broad public CIDRs.

The mobile client stores a short-report idempotency key in secure storage and
reuses it after an uncertain network failure. Completed responses and their
spend reservations are committed together in the single primary database.
There is no sidecar database: backups and restores therefore have one
authoritative consistency boundary. If the primary database is unavailable
after the provider responds, the response cannot be durably recovered and the
reservation remains pending; the same key is blocked to prevent a duplicate
provider call. Operators must reconcile uncertain provider billing before
manually releasing a reservation or authorizing a fresh request.

The existing per-client short-report limit is 10 requests per 5-minute fixed
window. IPv4 addresses are limited individually and IPv6 addresses by `/64`.
The fixed-window counter is shared by every worker using the configured
database.

Full reports continue to use their existing provider selection and wallet
pricing/charging behavior; short reports do not gain a user-facing price.
