# AutoCheck Telegram worker deployment

The Telegram webhook and report worker are separate Dada Cloud applications.
The web/API application receives Telegram updates; the worker claims durable
jobs from the same PostgreSQL database and sends PDF reports or Stars refunds.

## Worker image

- Build context: repository root.
- Dockerfile: `Dockerfile.telegram-worker`.
- Start command: `python -m backend.telegram_worker`.
- No public HTTP port is required by the worker process itself.

## Required environment

Configure the worker in the same Dada Cloud project/environment as the API:

- `DATABASE_URL`: reference the existing `autocheck-db` PostgreSQL service.
- `TELEGRAM_BOT_TOKEN`: same bot token as the API application.
- `ANTIPEREKUP_API_KEY`: same server-side provider key as the API.
- `AUTOCHECK_FULL_REPORT_PROVIDER=antiperekup`.
- `TELEGRAM_WORKER_POLL_SECONDS=5` (optional).

Configure the API application with:

- `TELEGRAM_BOT_TOKEN`.
- `TELEGRAM_WEBHOOK_SECRET`: long random secret used only to authenticate Telegram webhook calls.
- `DATABASE_URL`: the existing PostgreSQL service.
- Existing provider settings.

Never commit tokens, webhook secrets, database URLs, or provider keys.

## Safe activation order

1. Deploy and verify the API/webhook application and worker image.
2. Confirm both applications connect to the same PostgreSQL database.
3. Start exactly one worker replica; multiple workers are not supported by the current job-claim implementation.
4. Set the Telegram webhook to `https://<AutoCheck-domain>/telegram/webhook` with the configured secret token.
5. Test `/start` and a free short check before enabling paid invoices.
6. Keep `TELEGRAM_FULL_REPORT_PRICE_STARS` unset until the owner approves a Stars price after reviewing net proceeds and provider costs.
7. Perform a controlled Stars purchase only after the PDF delivery and refund paths have been tested.

Do not enable invoices, register the production webhook, or run live provider calls
as part of a build-only validation.
