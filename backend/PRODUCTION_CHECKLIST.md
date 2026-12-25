# AutoCheck — production readiness checklist

This project is still in development. Do not expose the current API publicly or accept real payments until the items below are completed and tested.

## Implemented in the development branch

- Passwords are stored as PBKDF2-HMAC-SHA256 hashes with individual salts.
- Session tokens are random bearer tokens; only token hashes are stored server-side.
- SQLite remains the default backend for development; an opt-in PostgreSQL adapter and a fail-closed one-time data migration utility are being added and must pass integration tests before production use.
- Free short reports have atomic per-network rate limits and daily/lifetime provider-spend budgets.
- CORS origins can be configured with AUTOCHECK_ALLOWED_ORIGINS.
- Wallet operations have an audit ledger and promo redemption is transactional.
- Vehicle history and favorites are currently stored locally on the device.
- The report warns when important data sources are not connected.

## Required before public launch

1. **Email ownership verification:** select an email delivery provider, configure a verified sending domain and implement expiring, single-use verification tokens. Do not treat a newly registered email as verified.
2. **Password recovery:** implement one-time, expiring reset tokens delivered to the verified email address; invalidate existing sessions after a password reset.
3. **Production rate limiting and provider budgets:** configure `AUTOCHECK_SHORT_CHECK_COST_RUB`, `AUTOCHECK_PROVIDER_DAILY_BUDGET_RUB` and `AUTOCHECK_PROVIDER_TOTAL_BUDGET_RUB` conservatively; see [ABUSE_CONTROLS.md](ABUSE_CONTROLS.md). The counters are atomic and shared by processes using the same SQLite database. This supports multiple workers on one host with one persistent local database; it is not safe for multiple hosts/replicas with separate or network-mounted SQLite files. Use the shared PostgreSQL adapter for wallet, accounts/sessions, report idempotency, rate limits and provider-spend reservations together before horizontal scaling. Do not set `AUTOCHECK_DATABASE_BACKEND=postgres` until the SQLite migration is run from a verified backup and every table's row count is checked. Ensure the database path is persistent and backed up; losing the file resets abuse counters and lifetime budget.
4. **Proxy identity:** set `AUTOCHECK_TRUSTED_PROXIES` to the exact proxy IPs/CIDRs if requests arrive through a proxy. Forwarding headers are ignored unless the direct peer is in this allowlist; do not trust `0.0.0.0/0` or `::/0`. Keep Uvicorn's proxy-header middleware disabled so it cannot rewrite the peer address before the application validates it.
5. **CORS:** set AUTOCHECK_ALLOWED_ORIGINS to the exact trusted web origins. Do not use the wildcard in production.
6. **Transport security:** deploy only behind HTTPS; configure secure proxy headers and trusted hosts.
7. **Database operations:** use managed persistent storage, automated backups, restore tests, migrations and monitoring. The SQLite backend remains active by default. PostgreSQL support is opt-in and is not active until `AUTOCHECK_DATABASE_BACKEND=postgres` and `DATABASE_URL` are configured after migration.
8. **Privacy and legal:** publish a privacy policy, terms, data-retention schedule and user-data deletion procedure. Explain which vehicle and account data are stored.
9. **Payments:** integrate a payment provider with verified webhooks, idempotency and refund handling before selling check packages.
10. **Paid report flow:** `/check-car/full` uses per-account idempotency keys and atomically finalizes the wallet debit with the saved response. `/prepare` returns the same active key for a vehicle; `/acknowledge` releases only terminal failures. Successful keys remain bound to their saved report so a lost acknowledgement or retry from another tab cannot create a second charge. Completed response payloads are discarded after 90 days while compact idempotency tombstones remain, and per-account/global quotas fail closed rather than allowing unbounded growth. Insufficient balance releases the processing claim without calling the supplier, allowing the same key to be retried after a top-up. All app instances and browser tabs must use the same configured persistent database. Before release, test the real reverse proxy and keep rollback on a handler that reads the same idempotency store; never route purchases to a legacy handler.
11. **Data providers:** connect and validate Russian-market sources. A VIN decoder alone is not a full vehicle-history check.
12. **Testing:** add automated backend and Flutter tests, run static analysis, build Android and iOS release artifacts, and test printing/sharing on real devices.

## Important limitations

- The `/check-car` endpoint remains public and free. The SQLite backend's controls are durable across restarts and shared by same-host workers. PostgreSQL is supported only after the migration and integration tests pass. Provider budget reservations are conservative: failed requests/timeouts remain counted because the supplier may have charged despite an interrupted response. Limits fail closed if SQLite is unavailable.
- Email verification, password reset, payment processing and deletion of accounts are not implemented.
- History/favorites/checklist data are stored on the current device; they do not sync across devices.
- The risk summary is deliberately cautious. If sources are not connected, it says that an assessment is impossible rather than presenting the vehicle as safe.
- A generated PDF is an informational snapshot, not a guarantee of legal cleanliness or a legally reviewed contract form.