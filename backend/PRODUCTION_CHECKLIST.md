# AutoCheck — production readiness checklist

This project is still in development. Do not expose the current API publicly or accept real payments until the items below are completed and tested.

## Implemented in the development branch

- Passwords are stored as PBKDF2-HMAC-SHA256 hashes with individual salts.
- Session tokens are random bearer tokens; only token hashes are stored server-side.
- Basic per-process throttling is enabled for registration, login and promo redemption.
- CORS origins can be configured with AUTOCHECK_ALLOWED_ORIGINS.
- Wallet operations have an audit ledger and promo redemption is transactional.
- Ruble wallet balance and lifetime loyalty price tiers are implemented; report reservation/finalization/refund primitives are covered by unit tests.
- Development-only virtual top-ups are disabled by default and restricted to the configured admin account.
- Vehicle history and favorites are currently stored locally on the device.
- The report warns when important data sources are not connected.

## Required before public launch

1. **Email ownership verification:** select an email delivery provider, configure a verified sending domain and implement expiring, single-use verification tokens. Do not treat a newly registered email as verified.
2. **Password recovery:** implement one-time, expiring reset tokens delivered to the verified email address; invalidate existing sessions after a password reset.
3. **Production rate limiting:** replace the in-memory limiter with Redis or another shared store. The current limiter is per process and is not sufficient behind multiple workers or replicas.
4. **CORS:** set AUTOCHECK_ALLOWED_ORIGINS to the exact trusted web origins. Do not use the wildcard in production.
5. **Transport security:** deploy only behind HTTPS; configure secure proxy headers and trusted hosts.
6. **Database operations:** use managed persistent storage, automated backups, restore tests, migrations and monitoring. The current SQLite setup is suitable only for early development/small deployments.
7. **Privacy and legal:** publish a privacy policy, terms, data-retention schedule and user-data deletion procedure. Explain which vehicle and account data are stored.
8. **Payments:** integrate a payment provider with verified webhooks, idempotency and refund handling before accepting real wallet top-ups. The current test top-up endpoint only creates virtual development credits.
9. **Paid report flow:** integrate the internal reserve/finalize/refund wallet primitives into a dedicated authenticated full-report endpoint after a real data provider is connected. The current `/check-car` endpoint remains a free short report and does not charge users.
10. **Data providers:** connect and validate Russian-market sources. A VIN decoder alone is not a full vehicle-history check.
11. **Testing:** add automated backend and Flutter tests, run static analysis, build Android and iOS release artifacts, and test printing/sharing on real devices.

## Important limitations

- The current /check-car endpoint is still public and does not consume wallet credits.
- Email verification, password reset, payment processing and deletion of accounts are not implemented.
- History/favorites/checklist data are stored on the current device; they do not sync across devices.
- The risk summary is deliberately cautious. If sources are not connected, it says that an assessment is impossible rather than presenting the vehicle as safe.
- A generated PDF is an informational snapshot, not a guarantee of legal cleanliness or a legally reviewed contract form.