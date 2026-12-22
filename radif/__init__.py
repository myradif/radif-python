"""Pay with Radif: create, read and cancel payments, verify messages and match payments to orders.

Quick start::

    import radif

    client = radif.Client("rdf_test_...")
    payment = client.create_payment(
        radif.CreatePaymentParams(order_id="1042", amount=1250000, currency="IRR",
                                  return_url="https://shop.example/radif/return"),
        radif.new_idempotency_key(),
    )
"""

from ._client import (
    LIVE_KEY_PREFIX,
    PRODUCTION_BASE_URL,
    SANDBOX_BASE_URL,
    TEST_KEY_PREFIX,
    Client,
    CreatePaymentParams,
    new_idempotency_key,
)
from ._errors import (
    APIConnectionError,
    AuthenticationError,
    ConfigurationError,
    ConflictError,
    FieldError,
    NotFoundError,
    PermissionDeniedError,
    RadifError,
    RateLimitError,
    ServerError,
    SignatureError,
    ValidationError,
)
from ._matching import CANCELED, EXPIRED, MISMATCH, PAID, WAITING, ExpectedPayment, PaymentMatch, match_payment
from ._payment import Event, InvalidBodyError, Payment
from ._signature import DEFAULT_TOLERANCE_SECONDS, verify_message
from ._version import VERSION

__version__ = VERSION

__all__ = [
    "APIConnectionError",
    "AuthenticationError",
    "CANCELED",
    "Client",
    "ConfigurationError",
    "ConflictError",
    "CreatePaymentParams",
    "DEFAULT_TOLERANCE_SECONDS",
    "EXPIRED",
    "Event",
    "ExpectedPayment",
    "FieldError",
    "InvalidBodyError",
    "LIVE_KEY_PREFIX",
    "MISMATCH",
    "NotFoundError",
    "PAID",
    "Payment",
    "PaymentMatch",
    "PermissionDeniedError",
    "PRODUCTION_BASE_URL",
    "RadifError",
    "RateLimitError",
    "SANDBOX_BASE_URL",
    "ServerError",
    "SignatureError",
    "TEST_KEY_PREFIX",
    "VERSION",
    "ValidationError",
    "WAITING",
    "match_payment",
    "new_idempotency_key",
    "verify_message",
]
