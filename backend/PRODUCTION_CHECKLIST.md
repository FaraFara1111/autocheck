# AutoCheck — production readiness checklist

This project is still in development. Do not expose the current API publicly or accept real payments until the items below are completed and tested.

## Implemented in the development branch

- Passwords are stored as PBKDF2-HMAC-SHA256 hashes with individual salts.
- Session tokens are random bearer tokens; only token hashes are stored server-side.
- SQLite-backed throttling is shared across backend worker processes using the same database file.
- Free short reports have atomic per-network rate limits and daily/lifetime provider-spend budgets.
- CORS origins can be configured with AUTOCHECK_ALLOWED_ORIGINS.
- Wallet operations have an audit ledger and promo redemption is transactional.
- Vehicle history and favorites are currently stored locally on the device.
- The report warns when important data sources are not connected.

## Required before public launch

1. **Email ownership verification:** select an email delivery provider, configure a verified sending domain and implement expiring, single-use verification tokens. Do not treat a newly registered email as verified.
2. **Password recovery:** implement one-time, expiring reset tokens delivered to the verified email address; invalidate existing sessions after a password reset.
3. **Production rate limiting and provider budgets:** configure `AUTOCHECK_SHORT_CHECK_COST_RUB`, `AUTOCHECK_PROVIDER_DAILY_BUDGET_RUB` and `AUTOCHECK_PROVIDER_TOTAL_BUDGET_RUB` conservatively; see [ABUSE_CONTROLS.md](ABUSE_CONTROLS.md). The counters are atomic and shared by processes using the same SQLite database. This supports multiple workers on one host with one persistent local database; it is not safe for multiple hosts/replicas with separate or network-mounted SQLite files. Move wallet, limits and spend reservations together to PostgreSQL (or another transactional shared database) before horizontal scaling. Ensure the database path is persistent and backed up; losing the file resets abuse counters and lifetime budget.
4. **Proxy identity:** set `AUTOCHECK_TRUSTED_PROXIES` to the exact proxy IPs/CIDRs if requests arrive through a proxy. Forwarding headers are ignored unless the direct peer is in this allowlist; do not trust `0.0.0.0/0` or `::/0`. Keep Uvicorn's proxy-header middleware disabled so it cannot rewrite the peer address before the application validates it.
5. **CORS:** set AUTOCHECK_ALLOWED_ORIGINS to the exact trusted web origins. Do not use the wildcard in production.
6. **Transport security:** deploy only behind HTTPS; configure secure proxy headers and trusted hosts.
7. **Database operations:** use managed persistent storage, automated backups, restore tests, migrations and monitoring. The current SQLite setup is suitable only for early development/small single-host deployments.
8. **Privacy and legal:** publish a privacy policy, terms, data-retention schedule and user-data deletion procedure. Explain which vehicle and account data are stored.
9. **Payments:** integrate a payment provider with verified webhooks, idempotency and refund handling before selling check packages.
10. **Paid report flow:** the development branch authenticates /check-car/full, atomically allocates a per-account/per-vehicle active key through /check-car/full/prepare, and compare-and-deletes that exact key through /check-car/full/acknowledge only after the request is terminal. It persists per-account idempotency requests, atomically finalizes the wallet debit with the saved response, and returns a terminal-outcome header only when a failure was durably stored. All app instances and browser tabs must use the same persistent SQLite database for key allocation and request state. Before release, test the real reverse proxy: it must not fabricate or copy the terminal header onto its own 502/504 responses, and clients must retain the key for gateway errors, timeouts, and connection loss. Deploy the idempotent backend before clients that send Idempotency-Key. Treat rollback to any backend that does not read `full_report_requests` as unsafe: draining HTTP requests and preserving SQLite are not sufficient because a purchase can be committed while its response is still unacknowledged on the device. Keep `/check-car/full` routed to a compatible handler throughout recovery; if that is impossible, temporarily disable new full-report purchases and return a retryable 503 rather than routing them to the legacy handler. Do not re-enable purchases until the compatible handler and the original idempotency database are restored. Verify this rollback procedure in staging before launch.
11. **Data providers:** connect and validate Russian-market sources. A VIN decoder alone is not a full vehicle-history check.
12. **Testing:** add automated backend and Flutter tests, run static analysis, build Android and iOS release artifacts, and test printing/sharing on real devices.

## Important limitations

- The `/check-car` endpoint remains public and free. SQLite controls are durable across restarts and shared by same-host workers. Provider budget reservations are conservative: failed requests/timeouts remain counted because the supplier may have charged despite an interrupted response. Limits fail closed if SQLite is unavailable.
- Email verification, password reset, payment processing and deletion of accounts are not implemented.
- History/favorites/checklist data are stored on the current device; they do not sync across devices.
- The risk summary is deliberately cautious. If sources are not connected, it says that an assessment is impossible rather than presenting the vehicle as safe.
- A generated PDF is an informational snapshot, not a guarantee of legal cleanliness or a legally reviewed contract form.