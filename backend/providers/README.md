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

## Route integration

- `POST /check-car` remains the free partial check and does not call ApiPoint.
- `POST /check-car/full` is a separate authenticated endpoint. It requires a bearer session and at least one wallet check before calling the provider.
- The endpoint returns a conservative AutoCheck `vehicle/sections` structure plus the original provider payload. Recognized section names are mapped; unknown data is preserved and is never labelled as a clean result.
- The Flutter report screen now has a full-report action. It displays the normalized response and keeps the raw provider payload available from the API response.
- One wallet check is debited only after a non-empty report payload is returned; failed/empty responses are not charged. Requests are rate-limited.
- ApiPoint's public documentation shows the async task envelope, but not a complete finished-report example. The exact field mapping must be confirmed against a real sample response before treating every section as fully interpreted.

## Testing

The adapter should be exercised with mocked HTTP responses before a live request is made. Do not use a paid production call as a connectivity probe; use the ApiPoint balance endpoint or a low-cost method if account access needs to be verified.