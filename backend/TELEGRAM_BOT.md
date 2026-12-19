# AutoCheck Telegram Bot

## Purpose and product rules

The bot is an additional iPhone-friendly client for AutoCheck. It uses the same backend providers and PostgreSQL database as the API when `DATABASE_URL` is configured.

- Full PDF report: 180 RUB is the current retail target in the app. Telegram has a separate Stars price; do not infer a Stars amount directly from RUB.
- AutoCheck offers full PDF reports only; ApiPoint and short checks are disabled. Full PDF reports use Antiperekup.
- Full-report provider calls must happen only after a valid successful payment.
- No Robokassa integration is required for the Telegram bot. Digital reports sold inside Telegram use Telegram Stars (`XTR`), not card checkout or external payment links.
- Leave `TELEGRAM_FULL_REPORT_PRICE_STARS` empty until the owner approves a Stars price after checking net proceeds, provider costs and refund exposure.

## Implemented bot flow

- Private-chat menu and commands for full report, balance, report history and support; `/id` displays the sender's numeric Telegram ID and `/admin` is restricted to `TELEGRAM_ADMIN_IDS`.
- The owner-only Telegram admin menu lists registered Telegram users and their shared wallet balances, and grants gift checks by Telegram ID. Grants are transactional and recorded in the wallet ledger.
- Stable internal Telegram account IDs; account IDs are derived from the verified Telegram sender ID, never accepted from message text.
- Stars invoice creation is disabled unless `TELEGRAM_FULL_REPORT_PRICE_STARS` is a valid positive integer.
- Pre-checkout validation checks invoice payload, Telegram user, currency and exact Stars amount.
- Successful payments are stored against a unique Telegram charge ID.
- Paid report jobs are processed by a separate durable worker.
- The worker sends the Antiperekup PDF and attempts a Stars refund if fulfillment fails.
- Webhook secret validation and Telegram update-ID deduplication are enabled.
- Payment confirmation and promotion of the report job are committed in one database transaction, so a failed queue update does not leave a paid order marked complete without a runnable job.

## Database and deployment architecture

Production API and worker must use the same PostgreSQL service through the same `DATABASE_URL`. The SQLite fallback is intended only for local development and tests; do not deploy the worker against a separate or ephemeral SQLite file.

### API application

Required environment:
- `DATABASE_URL`: existing Dada Cloud PostgreSQL connection string.
- `TELEGRAM_BOT_TOKEN`: bot token from BotFather.
- `TELEGRAM_WEBHOOK_SECRET`: long random secret used to authenticate webhook requests.
- `AUTOCHECK_VEHICLE_PROVIDER=none` (short checks disabled).
- `AUTOCHECK_FULL_REPORT_PROVIDER=antiperekup`.
- `ANTIPEREKUP_API_KEY`: Antiperekup server-side key for full PDF reports.
- `AUTOCHECK_ADMIN_ACCOUNT_ID`: stable account ID of the web administrator. `TELEGRAM_ADMIN_IDS`: comma-separated numeric Telegram user IDs allowed to use `/admin`.

### Worker application

Build from the repository root with `Dockerfile.telegram-worker`. Start command:

```bash
python -m backend.telegram_worker
```

Required environment:
- The exact same `DATABASE_URL` as the API.
- The same `TELEGRAM_BOT_TOKEN` as the API.
- The same `ANTIPEREKUP_API_KEY` as the API.
- `AUTOCHECK_FULL_REPORT_PROVIDER=antiperekup`.
- Optional `TELEGRAM_WORKER_POLL_SECONDS=5`.

Run exactly one worker replica until job claiming is upgraded and verified for multiple concurrent workers. The worker does not need a public HTTP port.

## Safe activation checklist

1. Merge and deploy reviewed application code only after tests pass.
2. Configure API and worker with the same PostgreSQL service and server-side provider keys.
3. Verify `/health/database` reports PostgreSQL healthy.
4. Start one worker replica and confirm it can read the shared report-job table.
5. Set `TELEGRAM_WEBHOOK_URL=https://<AutoCheck-domain>/telegram/webhook` and `TELEGRAM_WEBHOOK_SECRET` on the API service. Register the webhook once with `python -m backend.register_telegram_webhook`; the helper validates HTTPS and never prints the bot token or secret.
6. Test `/start`, `/full`, balance and report history. Confirm `/check` reports that short checks are disabled.
7. Set `TELEGRAM_ADMIN_IDS` to the owner's numeric Telegram user ID and verify `/id` and `/admin`.
8. Keep Stars invoices disabled until the owner explicitly approves the Stars price.
9. After approval, make one controlled Stars test purchase and verify PDF delivery, duplicate-update handling and refund behavior.

Never commit tokens, webhook secrets, database URLs or provider keys. Do not register the production webhook, enable Stars invoices, make live provider calls or change Dada Cloud production settings as part of build-only validation.
