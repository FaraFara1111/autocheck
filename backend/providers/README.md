# AutoCheck vehicle-data providers

This package isolates external vehicle-history services from the FastAPI
routes and from the Flutter client.

## Current state

- A common provider contract is defined in `base.py`.
- Provider selection is centralized in `registry.py`.
- An ApiPoint adapter scaffold is present in `apipoint.py`.
- No external API request is sent yet. The ApiPoint endpoint, authentication
  format, request body and response schema must be verified against the
  supplier's official documentation before implementation.

## Configuration

Set these variables on the backend only:

```env
AUTOCHECK_VEHICLE_PROVIDER=apipoint
APIPOINT_API_KEY=your_server_side_key
APIPOINT_REPORT_URL=the_verified_report_endpoint
```

Do not put provider credentials in Flutter, commit them to Git, or return them
from health/status endpoints.

## Next implementation step

After ApiPoint supplies its documentation, implement the HTTP request in
`apipoint.py`, including timeouts, safe error handling and response parsing.
Then normalize the supplier response into the stable structure produced by
`backend/report.py`. Add mocked tests for successful reports, empty results,
authentication failures, rate limits and upstream timeouts.

## Fallback providers

A second adapter can implement the same `VehicleReportProvider` contract.
The report layer can then switch providers through configuration without
changing the Flutter app or the report schema.
