# AutoCheck owner admin panel

## Server configuration

Configure the trusted owner's account ID on the backend host (not in the Git
repository):

```text
AUTOCHECK_ADMIN_ACCOUNT_ID=<trusted-account-id>
```

Provision the owner account through a trusted process and set this value to its
server-issued `account_id`, then restart/redeploy the backend. The account ID
can be read from the registration response or the authenticated `/auth/me`
response. Do not select the account by email: public registration does not
verify email ownership. Never accept an admin flag, account ID, or role from
the mobile app or a public registration request.

If the variable is missing or does not match an account, every account remains
a regular user and all `/admin` routes return HTTP 403.

## Admin API

All endpoints require the normal bearer token of the owner account:

- `GET /admin/overview` — user and wallet statistics plus recent ledger operations.
- `GET /admin/users` — paginated user list and check balances.
- `POST /admin/wallet/adjust` — manually add or subtract paid/gift checks. Requires email, bucket (`paid_checks` or `gift_checks`), integer delta, and reason.
- `POST /admin/promocodes` — create a promo code with gifted checks and optional activation limit / expiry.

The Flutter account screen displays the admin panel entry only when `GET /auth/me` returns `is_admin: true`. The server independently checks every admin request; hiding the screen is not the security boundary.

## Important production notes

- Configure this variable only in the hosting provider's environment/secrets settings.
- Keep the SQLite database persistent across deploys and backups enabled.
- Email ownership verification and password reset are still required before public launch.
- Payment provider integration is separate: manual wallet adjustments do not collect real money.
