# AutoCheck backend deployment

Deploy the FastAPI backend as a **separate service** from the Flutter/Gradle mobile app.

## Service settings

When the hosting platform uses the `backend` folder as its root directory:

- Repository: `https://github.com/FaraFara1111/autocheck.git`
- Branch: `fix/apipoint-report-and-sqlite-cleanup` (existing production branch; keep the current Dada Cloud service)
- Root directory: `backend`
- Install/build command: `pip install -r requirements.txt`
- Start command: `uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}`
- Port: use the platform's assigned `PORT` if it provides one.

If the platform builds from the repository root instead, use the root `Procfile` command:
`uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000}`.

Do not change the existing Flutter/Gradle service to run this backend.

## Environment variables

Required for production:

- `DATABASE_URL` — PostgreSQL connection URL. The production image includes the `psycopg` driver; SQLite is only a local-development fallback. Do not rely on an ephemeral SQLite file for Dada Cloud production.
- `AUTOCHECK_VEHICLE_PROVIDER=apipoint` — preliminary check provider.
- `APIPOINT_API_KEY` — private ApiPoint token for preliminary checks; enter only in hosting secrets.
- `AUTOCHECK_FULL_REPORT_PROVIDER=antiperekup` — full PDF report provider.
- `ANTIPEREKUP_API_KEY` — private Antiperekup token; enter only in hosting secrets.
- `AUTOCHECK_ADMIN_ACCOUNT_ID` — immutable ID of the registered owner account; this is the only value that grants administrator access.
- `AUTOCHECK_ADMIN_EMAIL` — informational owner email only; it does not grant administrator access. Copy the account ID from the Account screen after signing in.

Recommended:

- `APIPOINT_TIMEOUT_SECONDS=30`
- `ANTIPEREKUP_HTTP_TIMEOUT_SECONDS=30`
- `ANTIPEREKUP_REPORT_TIMEOUT_SECONDS=600` (provider PDF reports may take up to 10 minutes)
- `ANTIPEREKUP_REPORT_POLL_SECONDS=15`
- `AUTOCHECK_DB_PATH` — local SQLite fallback only; leave unset in production when `DATABASE_URL` points to PostgreSQL.

Optional:

- `AUTOCHECK_ALLOWED_ORIGINS` — comma-separated trusted web origins. The mobile app does not require a browser-origin allowlist.

Do not commit real API keys, passwords, database files, or tokens to Git.

## Health checks

After deployment, these endpoints should respond:

- `/` — project and API version.
- `/health` — `{"status":"healthy"}`.
- `/integrations/status` — provider readiness without exposing the API key.

PostgreSQL must be reachable from both the API and Telegram Worker services. Both services must use the same `DATABASE_URL`; otherwise accounts, sessions, balances, report jobs, and payment records will diverge.

## Vehicle-data providers

- Preliminary/short checks remain on ApiPoint using `reportnewcheck`.
- Paid full reports use Antiperekup's `report` method and return the provider's original PDF.
- A VIN-based full PDF report costs 39 ₽ at the published default tariff.
- A plate-based full report first resolves VIN/body number using `vin_by_plate` (published default 7 ₽), so the upstream total is normally 46 ₽. The backend reports the combined provider cost.
- Do not additionally call Antiperekup's registration, taxi, OSAGO, recall, or customs methods for the same report: these categories are already included in the provider's full PDF, and separate calls would duplicate cost.
- The signed PDF URL expires after 24 hours. The mobile app downloads/shares it immediately after report generation. The provider stores the PDF for 30 days.
- Antiperekup report generation is synchronous from the app's perspective and can take up to 10 minutes. The app waits up to 11 minutes. Confirm the hosting platform permits long-running HTTP requests before production traffic.

Do not disable or remove ApiPoint until the short-check flow has been independently tested after deployment.

Documentation: https://antiperekup-app.ru/api/b2b/
