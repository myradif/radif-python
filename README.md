# radif-python

> **In a nutshell:** the Python SDK for Pay with Radif. Create a payment and send the customer to Radif's page, read or cancel it, verify the signed message Radif sends when it ends, and match the payment to your order before you mark it paid. Python 3.9+, no dependencies.

## Install

```sh
pip install radif
```

## Create a payment and redirect

```python
import radif

client = radif.Client("rdf_test_...")  # from your server only, never the browser

idempotency_key = radif.new_idempotency_key()  # store it with the order to retry the same attempt
payment = client.create_payment(
    radif.CreatePaymentParams(
        order_id="1042",
        amount=1250000,
        currency="IRR",
        return_url="https://shop.example/radif/return?order=1042",
        description="Order 1042",
    ),
    idempotency_key,
)
# Store payment.id with the order, then send the customer to Radif's page.
redirect_to(payment.checkout_url)
```

When the customer comes back, or a message arrives, read the payment and match it:

```python
payment = client.get_payment(stored_payment_id)
match = radif.match_payment(
    payment,
    radif.ExpectedPayment(payment_id=stored_payment_id, order_id="1042", amount=1250000, currency="IRR"),
)
if match.verdict == radif.PAID:
    mark_order_paid()
```

The verdict is `paid`, `canceled`, `expired`, `waiting` or `mismatch` (with `match.mismatched` naming the fields). Mark an order paid only on `paid`. A state the SDK does not know is `waiting`.

## Handle a message

Verify the signature over the raw body, exactly as received. Then read the payment, because a message only tells you to look.

```python
from flask import Flask, request

app = Flask(__name__)

@app.post("/radif/messages")
def radif_message():
    try:
        event = radif.verify_message(
            request.get_data(),  # raw bytes, never a re-serialised body
            request.headers.get("Radif-Signature"),
            MESSAGE_SECRET,  # rdf_sig_...
        )
    except radif.SignatureError:
        return "", 400
    if not already_handled(event.id):
        payment = client.get_payment(event.payment.id)
        handle(payment)
    return "", 200
```

Messages older or newer than five minutes are refused; pass `tolerance_seconds` to change that. The same event can arrive more than once: handle each `event.id` once, and answer any 2xx within ten seconds.

## Errors

Every error is a `radif.RadifError` with `status`, `code`, `message` and, for validation, `fields`. Branch on `code`, never on `message`.

The table reads one row per error class.

| Class | When | Retried by the SDK |
| --- | --- | --- |
| `ValidationError` | 400, 422: a refused field (`fields` says which and why); also `idempotency_key_invalid` and `payment_id_invalid` (an empty id, `.` or `..`), raised before any request | No |
| `AuthenticationError` | 401: the key is unknown, revoked or of another environment | No |
| `PermissionDeniedError` | 403: the website cannot take payments now | No |
| `NotFoundError` | 404: no such payment for this website | No |
| `ConflictError` | 409: idempotency conflict, or the payment or order is at the bank or final | No |
| `RateLimitError` | 429 | Yes |
| `ServerError` | 5xx | Yes |
| `APIConnectionError` | No answer: the connection failed or timed out (`connection_failed`) | Yes |
| `SignatureError` | The message secret is empty (`signature_secret_missing`), or the signature is malformed, stale or does not match, or the verified body is not an event | — |
| `ConfigurationError` | A malformed key, a timeout of zero or less, or a key that contradicts `sandbox` (`configuration`) | — |
| `RadifError` itself | A redirect (3xx) or another status with no family (405, 413 …), or a 2xx that is not a payment (`invalid_response`) | No |

Errors the SDK raises itself carry status 0. Redirects are never followed, so the key never goes to another host. An answer cut off while it is read counts as a connection failure. An error answer that is not the documented JSON still raises its status's class, with code `unknown`. Retries happen up to `max_retries` times (default 2), after about 0.5 s and 1 s. A create is retried with the same idempotency key. After a `ServerError` or an `APIConnectionError` on a create, the outcome is unknown: send it again with the same key.

## Options

```python
radif.Client(api_key, base_url=None, timeout=30.0, max_retries=2, sandbox=None)
```

`base_url`, when given, wins over `sandbox` and the key.

## Production and sandbox

The client talks to production, `https://api.myradif.com/api/v1` (`radif.PRODUCTION_BASE_URL`), with an `rdf_live_` key. The sandbox, `https://api-stage.radif.me/api/v1` (`radif.SANDBOX_BASE_URL`), holds test money and a mock bank and takes `rdf_test_` keys. To get a sandbox website and key, email Radif with your business and your test domain.

The key picks the environment on its own. To state it, pass `sandbox=True` (or `False`):

```python
client = radif.Client(os.environ["RADIF_API_KEY"], sandbox=True)
```

A key that contradicts `sandbox` (an `rdf_live_` key with `sandbox=True`, or an `rdf_test_` key with `sandbox=False`) raises `ConfigurationError`, so a test key never reaches production by mistake.

## Tests

```sh
python -m unittest
```

The tests read the shared conformance kit from `conformance/`. Set `RADIF_SANDBOX_KEY` and `RADIF_SANDBOX_RETURN_URL` (https on your test website's approved domain) to also create, read and cancel one payment in the sandbox; `RADIF_SANDBOX_BASE_URL` overrides the sandbox address.
