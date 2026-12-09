# AutoCheck wallet and loyalty pricing

The wallet stores ruble balance in integer rubles and keeps the older gift/prepaid check buckets for compatibility.

## Full report prices

The next report price is based on the number of successfully charged paid reports on the account:

| Successful paid reports already completed | Price of the next report |
| --- | ---: |
| 0 (first report) | 200 ₽ |
| 1–3 | 180 ₽ |
| 4–8 | 170 ₽ |
| 9–18 | 160 ₽ |
| 19 or more | 150 ₽ |

The counter is lifetime-based and is not reset when the user spends their wallet balance. Gift checks do not advance the paid loyalty counter. Legacy prepaid checks do.

## API

- `GET /wallet/pricing` returns the current ruble balance, next report price, all price tiers, and whether development test top-ups are enabled.
- `POST /wallet/test-topup` is available only when the backend environment variable `AUTOCHECK_ENABLE_TEST_TOPUPS=1` is explicitly set. It accepts only 100, 300, 500, 1000 or 2000 virtual rubles and is disabled by default. Never enable this on a public/production server.
- `GET /wallet/history` includes both legacy check amounts and `amount_rub`.
- `POST /admin/wallet/adjust-money` is restricted to the configured administrator and is intended for controlled test/support adjustments only.

## Paid report flow

The backend wallet exposes three internal server-side operations:

1. `reserve_report_charge(account_id, report_id)` — call before contacting the report provider. It reserves a gift check, prepaid check or the current ruble price. Only one paid report may be in flight per account, so loyalty tiers remain deterministic. A reservation still pending after 15 minutes is automatically refunded before a new report is reserved.
2. `finalize_report_charge(account_id, report_id)` — call only after the provider returned a valid full report and the backend assembled it successfully.
3. `refund_report_reservation(account_id, report_id, reason)` — call on provider failure, timeout or report assembly failure to restore the reserved money/check.

The unique (account_id, report_id) record makes retries idempotent. Gift checks are consumed first, then legacy prepaid checks, then rubles. A paid report increments the lifetime loyalty counter only when finalized successfully. Never expose these operations as client-controlled endpoints or accept a client-supplied "success" flag.

The current `/check-car` endpoint still returns only the short report and does not reserve or charge a paid report. Keep it that way until a real full-report data provider is connected.

## Development top-up mode

To test wallet UI locally without a payment provider, set `AUTOCHECK_ENABLE_TEST_TOPUPS=1` in the local backend process environment and restart the API. The configured administrator account will see a clearly marked test top-up action. Credits are virtual, recorded in the ledger, and protected against duplicate request IDs. Remove the variable or set it to `0` to disable the endpoint. This is not a payment simulation that proves money was received.

## Payment integration status

No payment provider is connected yet. The app displays the ruble wallet and the top-up entry point, but it does not accept real payments. When a provider is selected, add a verified webhook flow that credits the wallet only after the provider confirms a successful payment. Do not credit a wallet from a client callback alone.
