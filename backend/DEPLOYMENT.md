# AutoCheck backend deployment

Deploy the FastAPI backend as a **separate service** from the Flutter/Gradle mobile app.

## Service settings

When the hosting platform uses the `backend` folder as its root directory:

- Repository: `https://github.com/FaraFara1111/autocheck.git`
- Branch: `fix/apipoint-report-and-sqlite-cleanup`
- Root directory: `backend`
- Install/build command: `pip install -r requirements.txt`
- Start command: `uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}`
- Port: use the platform's assigned `PORT` if it provides one.

If the platform builds from the repository root instead, use the root `Procfile` command:
`uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000}`.

Do not change the existing Flutter/Gradle service to run this backend.

## Environment variables

Required:

- `AUTOCHECK_VEHICLE_PROVIDER=apipoint`
- `APIPOINT_API_KEY` — private ApiPoint token; enter only in the hosting platform's secret/environment settings.
- `AUTOCHECK_ADMIN_EMAIL` — email address of the registered administrator account.

Recommended:

- `APIPOINT_TIMEOUT_SECONDS=30`
- `AUTOCHECK_DB_PATH` — absolute path to a file on a persistent mounted disk, for example `/data/autocheck.sqlite3` **only if** the platform confirms that `/data` is the persistent mount.

Optional:

- `AUTOCHECK_ALLOWED_ORIGINS` — comma-separated trusted web origins. The mobile app does not require a browser-origin allowlist.

Do not commit real API keys, passwords, database files, or tokens to Git.

## Health checks

After deployment, these endpoints should respond:

- `/` — project and API version.
- `/health` — `{"status":"healthy"}`.
- `/integrations/status` — provider readiness without exposing the API key.

The database must be on persistent storage. Otherwise accounts, sessions, balances, and wallet history can be lost when the service is recreated.

## ApiPoint methods used

- Preliminary check: `reportnewcheck`.
- Full JSON aggregate: `fullapi`.

The public ApiPoint documentation currently lists `reportnewcheck` at 2.10 ₽ and `fullapi` at 25.00 ₽. A plate-based full report first resolves the VIN with `number2vin`, which is a separate paid request. Confirm that the account token has access to these methods before running live paid checks.

Documentation: https://www.apipoint.ru/documentation
