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
