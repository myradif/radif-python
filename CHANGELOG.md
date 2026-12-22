# Changelog

## 1.1.0 — 2026-12-21

- The production address is built in: an `rdf_live_` key talks to `PRODUCTION_BASE_URL` without `base_url`; it used to raise `ConfigurationError`.
- The `sandbox` argument (`True` for the sandbox, `False` for production) states the environment; a key that contradicts it raises `ConfigurationError`. Left out, the key decides as before.

## 1.0.0 — 2026-12-19

First release, for the Pay with Radif API 1.0.0.

- `Client` with `create_payment`, `get_payment` and `cancel_payment`; the sandbox is the default for `rdf_test_` keys.
- `new_idempotency_key()`, and retries of connection failures, timeouts, 429 and 5xx with the same idempotency key.
- `verify_message()` for the `Radif-Signature` of a message.
- `match_payment()` to judge a payment against its order.
- One error family per kind of failure, all under `RadifError`.
