# AutoCheck

Flutter application and FastAPI backend for vehicle checks.

## Backend — Windows / PowerShell

From the repository root:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r backend\requirements.txt
$env:AUTOCHECK_ADMIN_EMAIL = "your-admin-email@example.com"
py -m uvicorn backend.main:app --reload
```

The API is available at `http://127.0.0.1:8000`; interactive API documentation is at `http://127.0.0.1:8000/docs`.

For the existing local Flutter setup, the Android emulator uses `http://10.0.2.2:8000`; Windows/macOS/Linux and web use `http://127.0.0.1:8000`. To test from a physical phone, start the backend with `py -m uvicorn backend.main:app --reload --host 0.0.0.0`, then pass the computer's LAN IP with `--dart-define=API_BASE_URL=http://192.168.x.x:8000`. Allow port 8000 through the local firewall only on your trusted private network.

## Wallet pricing

Full-report prices are based on successfully completed paid reports:

| Report number | Price |
| --- | ---: |
| 1 | 200 ₽ |
| 2–4 | 180 ₽ |
| 5–9 | 170 ₽ |
| 10–19 | 160 ₽ |
| 20+ | 150 ₽ |

The loyalty counter is lifetime-based. Gifted checks do not advance it. The backend reserves a balance/check before requesting a paid report, finalizes only after successful report creation, and restores the reservation after a provider failure.

## Local wallet testing

To enable virtual test credits only on a local development server, temporarily set `AUTOCHECK_ENABLE_TEST_TOPUPS=1` in `backend/.env` and restart the backend. Set it back to `0` immediately after testing. Only the configured administrator account will see the clearly marked test top-up option for 100, 300, 500, 1000 or 2000 virtual rubles. No real payment is made. Leave this variable unset or set it to `0` on any public or production server.

The admin panel can also make manual support/test adjustments to user balances. These operations are not proof of payment.

## Current limitations

- The short report and VIN decoding are available, but full Russian vehicle-history data providers are not yet connected.
- Real payment processing is not connected. A payment provider account, merchant credentials and verified webhook configuration are required before real top-ups can be enabled.
- Email ownership verification and password recovery are not implemented yet.
- Do not expose the current development API publicly until the production checklist in `backend/PRODUCTION_CHECKLIST.md` is completed.

## Validation

```powershell
py -m unittest backend.test_wallet
flutter pub get
flutter analyze
flutter test
flutter build apk --debug
```
