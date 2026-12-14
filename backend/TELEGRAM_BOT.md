# AutoCheck Telegram Bot

## Purpose

Provide an iPhone-friendly Telegram interface to the existing AutoCheck service. The bot is an additional client; it does not replace the Flutter app, account system, vehicle providers, or Dada Cloud API.

## Product rules

- Preliminary report: free, up to 3 successful checks per account per Moscow calendar day.
- Full PDF report: 180 RUB retail target.
- The full report is fulfilled by the existing Antiperekup provider. Provider calls must not happen before a confirmed payment.
- No live charges, provider calls, production deployment, or bot polling are enabled by this feature branch.

## Telegram payment constraints

Digital vehicle-history reports sold inside the Telegram bot must be paid for with Telegram Stars (currency `XTR`). Do not expose Robokassa, bank-card, or external checkout links inside the bot for this digital service. A future web checkout can be evaluated separately outside the bot.

The user-facing Stars price must be set only after calculating the current regional Star purchase economics and the net proceeds. Do not assume that the Telegram reward value is the same as the amount paid by a buyer.

## Required implementation

1. Link a Telegram user ID to an AutoCheck account without trusting an account ID supplied by the client.
2. Implement Telegram webhook secret-token validation and strict update parsing.
3. Provide commands and menu actions: start, preliminary check, full report, balance, report history, support and payment support.
4. Create Stars invoices using currency `XTR`; accept only a matching successful-payment update.
5. Store payment updates with a unique Telegram charge ID and idempotency constraints before creating a report order.
6. Run full report generation as a durable background job. The Telegram webhook must acknowledge updates quickly; it must not wait for the Antiperekup report polling loop.
7. Send the completed PDF/document to the Telegram user and retain a recoverable job status if delivery fails.
8. Implement refund handling and support lookup by Telegram charge ID.
9. Add tests for forged webhook requests, duplicate updates, duplicate successful payments, wrong currency/amount/payload, provider failure, retry and PDF delivery failure.

## Deployment requirements

- Configure `TELEGRAM_BOT_TOKEN` and `TELEGRAM_WEBHOOK_SECRET` only as Dada Cloud environment variables.
- Configure the webhook URL after the feature is reviewed and merged.
- Keep bot secrets out of source control, logs, screenshots and chat messages.
- Keep the current production deployment unchanged until explicit approval.


## Current implementation

The feature branch now contains:
- Private-chat menu and commands for short check, full report, balance, report history and payment support.
- Telegram-user-to-internal-account mapping stored in SQLite; the bot does not ask users to expose an email or password.
- Per-user free short-check quota using the existing Moscow-day quota primitive.
- Stars invoice creation gated by `TELEGRAM_FULL_REPORT_PRICE_STARS`; when the value is absent or invalid, invoices are disabled.
- Webhook secret validation and update-ID deduplication.
- Pre-checkout validation of the user, invoice payload, currency and amount.
- Unique Telegram charge IDs and a durable SQLite order queue.
- Separate worker entry point: `python -m backend.telegram_worker`.
- PDF delivery through Telegram and a Stars refund attempt if report fulfillment fails.

## Deployment sequence (not yet performed)

1. Add `TELEGRAM_BOT_TOKEN` and a long random `TELEGRAM_WEBHOOK_SECRET` to the backend service environment.
2. Deploy the API code only after review and explicit owner approval.
3. Run `python -m backend.telegram_worker` as a second persistent process using the same persistent SQLite volume.
4. Register the webhook at `https://YOUR_DOMAIN/telegram/webhook` with Telegram's `setWebhook` method and the `secret_token` parameter.
5. Confirm webhook delivery and test a free short check.
6. Before enabling invoices, calculate the Stars amount so proceeds cover the provider cost, refunds and desired margin. Set `TELEGRAM_FULL_REPORT_PRICE_STARS` only after that decision.
7. Run a controlled Stars test purchase and verify the PDF delivery and refund path.

The API and worker must share the same persistent SQLite database. Do not run the worker on an ephemeral filesystem or as multiple competing workers.
