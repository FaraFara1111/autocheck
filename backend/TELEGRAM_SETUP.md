# Telegram bot setup

The Telegram bot is a webhook client of the AutoCheck FastAPI backend. It does not need a separate always-running worker.

## Required Dada Cloud environment variables

Set these as private environment variables/secrets on the backend service:

- `TELEGRAM_BOT_TOKEN`: token issued by @BotFather.
- `TELEGRAM_WEBHOOK_SECRET`: a random URL-safe value of at least 32 characters. Use letters, digits, underscores, and hyphens.
- `AUTOCHECK_PUBLIC_URL`: the public HTTPS base URL of this FastAPI service, without a trailing slash.

Do not put the real token or webhook secret in GitHub, source files, screenshots, or chat messages. Keep the existing provider and database variables unchanged.

On application startup, the backend calls Telegram's `setWebhook` method and points it to `{AUTOCHECK_PUBLIC_URL}/telegram/webhook`. If Telegram configuration is absent or Telegram is temporarily unavailable, the API still starts; check application logs for webhook registration status.

## Commands

- `/start` — creates a Telegram-linked AutoCheck account (or retrieves the existing one).
- `/balance` — displays paid and gift checks.
- `/short VIN` — requests a free short report using the same durable provider-budget and idempotency protections as the HTTP API.
- `/full VIN` — requests a full report and consumes one available check only after a substantive provider report is received.
- `/help` — displays help.

The first version creates a Telegram-specific account. It does not merge an existing email/password account or transfer its wallet balance. Account linking and payment top-ups require a separate flow and must not be simulated by the bot.

Set `AUTOCHECK_TELEGRAM_ENABLED=false` to stop accepting new bot commands immediately. This kill switch is checked on every webhook request and remains effective even if Telegram still has the webhook registered. Re-enable it only after confirming the backend and provider configuration are safe. The webhook accepts only Telegram requests carrying the configured secret header. Updates and outgoing replies are persisted: if Telegram retries after a message-delivery failure, the bot resends the saved reply without repeating a provider call or wallet debit. If an update is claimed but no reply could be saved, the webhook returns an error for safe retry; it never repeats the paid operation for that update. Keep `AUTOCHECK_DB_PATH` on persistent storage; webhook update deduplication, reply recovery, and wallet state depend on the same database.

## Safe activation checklist

1. Deploy the reviewed code to the backend service.
2. Add the three Telegram environment variables in Dada Cloud.
3. Restart/redeploy the backend and confirm logs say the webhook was configured.
4. Open the bot in Telegram and send `/start`, then `/balance`.
5. Test short reports only with an explicitly approved test VIN/provider budget. Test full reports only with a funded test account and explicit approval because they consume a check.

Webhook delivery uses the persistent update ledger; keep the configured database path stable across restarts.


## Full-report retention

The backend keeps the complete provider response with the wallet charge for
safe retry/recovery. On the next wallet/report operation after 30 days, raw
full-report payloads are cleared by default; the wallet charge ledger remains
for accounting. Set
`AUTOCHECK_FULL_REPORT_RETENTION_DAYS` to a value from 1 to 3650 to change
the retention window. After expiry, the same purchase remains marked as
charged, but its report cannot be replayed and requires support/reconciliation.
