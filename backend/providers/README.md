# AutoCheck vehicle-data providers

This package isolates external vehicle-history services from FastAPI routes and the Flutter client.

## ApiPoint integration

The adapter uses the official ApiPoint API contract:
- `POST https://apipoint.ru/api/call` with `Authorization: Bearer <token>`.
- A plate-only lookup first calls `number2vin` with `gosnomer` to resolve the VIN.
- The full report uses `reportjson` in three stages: `create`, `check`, and `result`.
- ApiPoint documents a 50 ₽ price for `reportjson`; verify the current account tariff before production use.

## Backend configuration

Set the following environment variable on the backend host (not in Flutter and not in source control):

```env
AUTOCHECK_VEHICLE_PROVIDER=apipoint
APIPOINT_API_KEY=replace_with_a_new_api_token
APIPOINT_TIMEOUT_SECONDS=30
APIPOINT_REPORT_MAX_WAIT_SECONDS=300
APIPOINT_POLL_INTERVAL_SECONDS=10
```

Never commit a real token or return it from health/status endpoints. The token shared in a chat should be revoked and replaced before production.

## Important integration boundary

`ApiPointProvider.get_report()` returns the native ApiPoint JSON payload. The existing `/check-car` route remains the free partial check and does not invoke this paid provider. A dedicated authenticated full-report route must validate the provider result, persist the report, and only then debit the user’s AutoCheck wallet. Do not charge a user when the upstream request fails or the report is incomplete.

## Testing

The adapter should be exercised with mocked HTTP responses before a live request is made. Do not use a paid production call as a connectivity probe; use the ApiPoint balance endpoint or a low-cost method if account access needs to be verified.