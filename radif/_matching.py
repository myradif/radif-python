"""Judging a payment read from Radif against the order it should pay."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List, Mapping, Union

from ._payment import Payment

PAID = "paid"
CANCELED = "canceled"
EXPIRED = "expired"
WAITING = "waiting"
MISMATCH = "mismatch"

_VERDICT_BY_FINAL_STATE = {"paid": PAID, "canceled": CANCELED, "expired": EXPIRED}


@dataclass(frozen=True)
class ExpectedPayment:
    """What the order expects of its payment: the payment id you stored and the order's own facts."""

    payment_id: str
    order_id: str
    amount: int
    currency: str


@dataclass(frozen=True)
class PaymentMatch:
    """The verdict on a payment, and the fields that differ when the verdict is ``mismatch``.

    The verdict is ``paid``, ``canceled``, ``expired``, ``waiting`` or
    ``mismatch``. Mark an order paid only on ``paid``.
    """

    verdict: str
    mismatched: List[str] = field(default_factory=list)


def match_payment(payment: Union[Payment, Mapping[str, Any]], expected: ExpectedPayment) -> PaymentMatch:
    """Judge a payment against what the order expects.

    ``payment`` is a :class:`Payment` or the payment's decoded JSON object.
    Every comparison is strict: a string field must be a string, the amount an
    integer, so ``"1250000"`` or ``1250000.0`` is not ``1250000``. Differing
    fields are listed in the order id, order_id, amount, currency, state. A
    state this SDK does not know is ``waiting``.
    """
    observed = _observed_fields(payment)
    mismatched = [
        name
        for name, expected_value in (
            ("id", expected.payment_id),
            ("order_id", expected.order_id),
            ("amount", expected.amount),
            ("currency", expected.currency),
        )
        if not _strictly_equal(observed.get(name), expected_value)
    ]
    state = observed.get("state")
    if type(state) is not str:
        mismatched.append("state")
    if mismatched:
        return PaymentMatch(MISMATCH, mismatched)
    return PaymentMatch(_VERDICT_BY_FINAL_STATE.get(state, WAITING))


def _observed_fields(payment: Union[Payment, Mapping[str, Any]]) -> Mapping[str, Any]:
    if isinstance(payment, Payment):
        return {
            "id": payment.id,
            "order_id": payment.order_id,
            "amount": payment.amount,
            "currency": payment.currency,
            "state": payment.state,
        }
    return payment


def _strictly_equal(observed: Any, expected: Any) -> bool:
    return type(observed) is type(expected) and observed == expected
