"""The client of the Pay with Radif API."""

from __future__ import annotations

import http.client
import json
import platform
import random
import re
import secrets
import string
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Dict, Optional, Tuple

from ._errors import (
    INVALID_RESPONSE_CODE,
    APIConnectionError,
    ConfigurationError,
    RadifError,
    ValidationError,
    error_from_answer,
)
from ._payment import Payment
from ._version import VERSION

PRODUCTION_BASE_URL = "https://api.myradif.com/api/v1"
SANDBOX_BASE_URL = "https://api-stage.radif.me/api/v1"
TEST_KEY_PREFIX = "rdf_test_"
LIVE_KEY_PREFIX = "rdf_live_"
DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_RETRIES = 2

RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})
FIRST_RETRY_DELAY_SECONDS = 0.5
LONGEST_RETRY_DELAY_SECONDS = 8.0
RETRY_JITTER_RATIO = 0.25

IDEMPOTENCY_KEY_LENGTH = 32
_IDEMPOTENCY_KEY_ALPHABET = string.ascii_letters + string.digits
_ACCEPTED_IDEMPOTENCY_KEY = re.compile(r"[A-Za-z0-9_-]{8,64}")
_ACCEPTED_API_KEY = re.compile(r"rdf_(test|live)_[A-Za-z0-9_-]+")
_REFUSED_PAYMENT_IDS = frozenset({"", ".", ".."})

USER_AGENT = f"radif-python/{VERSION} ({platform.python_implementation()} {platform.python_version()})"


@dataclass(frozen=True)
class CreatePaymentParams:
    """The order a new payment pays.

    ``amount`` is a whole number in ``currency`` (``IRT`` toman or ``IRR``
    rial); ``return_url`` is ``https`` on a domain Radif approved for the
    website; ``description`` is shown on the payment page.
    """

    order_id: str
    amount: int
    currency: str
    return_url: str
    description: Optional[str] = None

    def to_json(self) -> bytes:
        """Answer the request body the API expects."""
        body: Dict[str, object] = {
            "order_id": self.order_id,
            "amount": self.amount,
            "currency": self.currency,
            "return_url": self.return_url,
        }
        if self.description is not None:
            body["description"] = self.description
        return json.dumps(body, ensure_ascii=False).encode("utf-8")


def new_idempotency_key() -> str:
    """Answer 32 random characters of ``A-Za-z0-9`` for one payment attempt; keep it to retry that attempt."""
    return "".join(secrets.choice(_IDEMPOTENCY_KEY_ALPHABET) for _ in range(IDEMPOTENCY_KEY_LENGTH))


class _NoAnswer(Exception):
    """The request got no HTTP answer, or its answer was cut off while it was read."""


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """Leaves every 3xx unanswered, so it surfaces as an error and the key never reaches another host."""

    def redirect_request(self, *_: object, **__: object) -> None:
        return None


class Client:
    """Talks to the Pay with Radif API with one website's API key.

    The key picks the environment: an ``rdf_live_`` key talks to production,
    an ``rdf_test_`` key to the sandbox. Pass ``sandbox=True`` (or ``False``)
    to state it; a key that contradicts it raises :class:`ConfigurationError`.
    ``base_url``, when given, wins over both. Connection failures, timeouts and the answers
    429, 500, 502, 503 and 504 are retried up to ``max_retries`` times.
    Redirects are never followed: a 3xx raises :class:`RadifError` with its status.

    A key that is not ``rdf_test_`` or ``rdf_live_`` followed only by
    ``A-Z a-z 0-9 _ -``, or a timeout of zero or less, raises
    :class:`ConfigurationError`.
    """

    def __init__(
        self,
        api_key: str,
        *,
        base_url: Optional[str] = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        sandbox: Optional[bool] = None,
    ) -> None:
        self._base_url = _resolve_base_url(api_key, base_url, sandbox)
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
            raise ConfigurationError("The timeout must be more than zero seconds.", code="configuration")
        self._api_key = api_key
        self._timeout = timeout
        self._opener = urllib.request.build_opener(_RefuseRedirects)
        self._max_retries = max(0, max_retries)
        self._sleep: Callable[[float], None] = time.sleep
        self._random: Callable[[], float] = random.random

    def __repr__(self) -> str:
        return f"Client(base_url={self._base_url!r})"

    @property
    def base_url(self) -> str:
        """The API address this client calls."""
        return self._base_url

    def create_payment(self, params: CreatePaymentParams, idempotency_key: str) -> Payment:
        """Create the payment of one order and answer it; send the customer to its ``checkout_url``.

        The same ``idempotency_key`` with the same params answers the same
        payment, so after an :class:`APIConnectionError` or a
        :class:`ServerError` send the request again with the same key. A key
        that is not 8–64 characters of ``A-Z a-z 0-9 _ -`` raises
        :class:`ValidationError` with code ``idempotency_key_invalid`` before
        any request.
        """
        if not isinstance(idempotency_key, str) or not _ACCEPTED_IDEMPOTENCY_KEY.fullmatch(idempotency_key):
            raise ValidationError(
                "The idempotency key must be 8-64 characters of A-Z a-z 0-9 _ -; make one with new_idempotency_key().",
                code="idempotency_key_invalid",
            )
        return self._request(
            "POST",
            "/shop/payments",
            body=params.to_json(),
            extra_headers={"Content-Type": "application/json", "Idempotency-Key": idempotency_key},
            outcome_unknown_on_failure=True,
        )

    def get_payment(self, payment_id: str) -> Payment:
        """Read a payment. Read it before marking an order paid, whatever the browser or a message said.

        An empty id, ``.`` or ``..`` raises :class:`ValidationError` with code
        ``payment_id_invalid`` before any request.
        """
        return self._request("GET", f"/shop/payments/{_path_segment(payment_id)}")

    def cancel_payment(self, payment_id: str) -> Payment:
        """Cancel a pending payment and answer it; the id is refused as :meth:`get_payment` refuses it."""
        return self._request("POST", f"/shop/payments/{_path_segment(payment_id)}/cancel")

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: Optional[bytes] = None,
        extra_headers: Optional[Dict[str, str]] = None,
        outcome_unknown_on_failure: bool = False,
    ) -> Payment:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "application/json",
            "Accept-Language": "en",
            "User-Agent": USER_AGENT,
            **(extra_headers or {}),
        }
        attempt = 0
        while True:
            try:
                status, answer_body = self._send(method, self._base_url + path, body, headers)
            except _NoAnswer as no_answer:
                if attempt < self._max_retries:
                    self._wait_before_retry(attempt)
                    attempt += 1
                    continue
                raise _connection_error(no_answer, outcome_unknown_on_failure) from no_answer.__cause__
            if 200 <= status < 300:
                return _payment_from_answer(status, answer_body)
            if status in RETRYABLE_STATUSES and attempt < self._max_retries:
                self._wait_before_retry(attempt)
                attempt += 1
                continue
            raise error_from_answer(status, answer_body)

    def _send(self, method: str, url: str, body: Optional[bytes], headers: Dict[str, str]) -> Tuple[int, bytes]:
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            answer = self._opener.open(request, timeout=self._timeout)
        except urllib.error.HTTPError as error_answer:
            if error_answer.fp is None:
                return error_answer.code, b""
            answer = error_answer
        except (OSError, http.client.HTTPException) as failure:
            raise _NoAnswer(str(failure) or type(failure).__name__) from failure
        try:
            with answer:
                return answer.getcode(), answer.read()
        except (OSError, http.client.HTTPException) as failure:
            raise _NoAnswer(str(failure) or type(failure).__name__) from failure

    def _wait_before_retry(self, attempt: int) -> None:
        delay = min(FIRST_RETRY_DELAY_SECONDS * (2**attempt), LONGEST_RETRY_DELAY_SECONDS)
        self._sleep(delay * (1 + RETRY_JITTER_RATIO * self._random()))


def _resolve_base_url(api_key: str, base_url: Optional[str], sandbox: Optional[bool]) -> str:
    if not isinstance(api_key, str) or not _ACCEPTED_API_KEY.fullmatch(api_key):
        raise ConfigurationError(
            f"The API key must be {TEST_KEY_PREFIX} or {LIVE_KEY_PREFIX} followed only by A-Z a-z 0-9 _ -.",
            code="configuration",
        )
    if sandbox is not None and not isinstance(sandbox, bool):
        raise ConfigurationError("sandbox must be True, False or None.", code="configuration")
    if sandbox is True and api_key.startswith(LIVE_KEY_PREFIX):
        raise ConfigurationError(
            "An rdf_live_ key works only in production: drop sandbox=True, or use an rdf_test_ key for the sandbox.",
            code="configuration",
        )
    if sandbox is False and api_key.startswith(TEST_KEY_PREFIX):
        raise ConfigurationError(
            "An rdf_test_ key works only in the sandbox: pass sandbox=True, or use an rdf_live_ key for production.",
            code="configuration",
        )
    if base_url:
        return base_url.rstrip("/")
    use_sandbox = api_key.startswith(TEST_KEY_PREFIX) if sandbox is None else sandbox
    return SANDBOX_BASE_URL if use_sandbox else PRODUCTION_BASE_URL


def _path_segment(payment_id: str) -> str:
    if not isinstance(payment_id, str) or payment_id in _REFUSED_PAYMENT_IDS:
        raise ValidationError("The payment id must not be empty, . or ..", code="payment_id_invalid")
    return urllib.parse.quote(payment_id, safe="")


def _payment_from_answer(status: int, answer_body: bytes) -> Payment:
    try:
        return Payment.from_dict(json.loads(answer_body.decode("utf-8")))
    except (UnicodeDecodeError, ValueError) as unreadable:
        raise RadifError(
            f"Radif answered HTTP {status} with a body that is not a payment: {unreadable}",
            code=INVALID_RESPONSE_CODE,
        ) from unreadable


def _connection_error(no_answer: _NoAnswer, outcome_unknown: bool) -> APIConnectionError:
    message = f"Radif could not be reached: {no_answer}."
    if outcome_unknown:
        message += " The outcome of this create is unknown: send it again with the same idempotency key."
    return APIConnectionError(message, code="connection_failed")
