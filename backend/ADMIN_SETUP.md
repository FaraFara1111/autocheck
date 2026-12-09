# AutoCheck owner admin panel

## Server configuration

Set the environment variable on the backend host (not in the Git repository):

```text
AUTOCHECK_ADMIN_EMAIL=the-owner-email@example.com
```

Use the exact email of the already registered owner account, in lowercase, then restart/redeploy the backend. The API compares this value with the email attached to the authenticated server session. Do not accept an admin flag or role from the mobile app.

If the variable is missing, every account remains a regular user and all /admin routes return HTTP 403.

## Admin API

All endpoints require the normal bearer token of the owner account:

- `GET /admin/overview` — user and wallet statistics plus recent ledger operations.
- `GET /admin/users` — paginated user list and check balances.
- `POST /admin/wallet/adjust` — manually add or subtract paid/gift checks. Requires email, bucket (`paid_checks` or `gift_checks`), integer delta, and reason.
- `POST /admin/wallet/adjust-money` — manually add or subtract virtual rubles for support/testing. Requires email, integer `delta_rub`, and reason. This does not collect a payment and must not be used to confirm customer purchases.
- `POST /admin/promocodes` — create a promo code with gifted checks and optional activation limit / expiry.

The Flutter account screen displays the admin panel entry only when `GET /auth/me` returns `is_admin: true`. The server independently checks every admin request; hiding the screen is not the security boundary.

## Important production notes

- Configure this variable only in the hosting provider's environment/secrets settings.
- Keep the SQLite database persistent across deploys and backups enabled.
- Email ownership verification and password reset are still required before public launch.
- Payment provider integration is separate: manual wallet adjustments do not collect real money.
