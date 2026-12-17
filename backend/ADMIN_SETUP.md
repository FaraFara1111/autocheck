# AutoCheck owner admin panel

## Server configuration

Set the immutable account ID of the already registered owner account in the backend environment:

```text
AUTOCHECK_ADMIN_ACCOUNT_ID=the-owner-account-id
```

`AUTOCHECK_ADMIN_EMAIL` may remain set as an informational contact value, but it does not grant administrator access. The API compares the authenticated session's `account_id` with `AUTOCHECK_ADMIN_ACCOUNT_ID`; matching an email address is not sufficient.

To obtain the owner account ID, sign in with the owner's account and copy the `ID аккаунта` value from the Account screen (the same value is returned by `GET /auth/me`). Set that exact value in Dada Cloud secrets/environment and restart the backend.

If `AUTOCHECK_ADMIN_ACCOUNT_ID` is missing, every account remains a regular user and all `/admin` routes return HTTP 403. Do not accept an admin flag or role from the mobile app.

## Admin API

All endpoints require the normal bearer token of the trusted owner account:

- `GET /admin/overview` — user and wallet statistics plus recent ledger operations.
- `GET /admin/users` — paginated user list and check balances.
- `POST /admin/wallet/adjust` — manually add or subtract paid/gift checks.
- `POST /admin/promocodes` — create promo codes with gifted checks and optional limits/expiry.

The Flutter account screen displays the admin panel entry only when `GET /auth/me` returns `is_admin: true`. The server independently checks every admin request; hiding the screen is not the security boundary.

## Production notes

- Configure the trusted account ID only in hosting secrets/environment.
- Never grant admin privileges by email alone.
- Email ownership verification and password reset are still required before public launch.
- Payment provider integration and wallet adjustments are separate operations.
