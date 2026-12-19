"""The payment and the event, as the API and its messages carry them."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional

FINAL_STATES = frozenset({"paid", "canceled", "expired"})

_RFC3339 = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[Tt ](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?([Zz]|[+-]\d{2}:\d{2})$"
)


class InvalidBodyError(ValueError):
    """A body does not have the documented shape: a field is missing or of the wrong type."""


@dataclass(frozen=True)
class Payment:
    """The payment of one order.

    ``state`` stays a string, so a state this SDK does not know parses too:
    treat it as waiting. Times are timezone-aware, in UTC.
    """

    id: str
    order_id: str
    amount: int
    currency: str
    amount_toman: int
    state: str
    checkout_url: str
    return_url: str
    description: Optional[str]
    created_at: datetime
    expires_at: datetime
    paid_at: Optional[datetime]
    reference: Optional[str]

    def is_final(self) -> bool:
        """Answer whether the payment can no longer change: paid, canceled or expired."""
        return self.state in FINAL_STATES

    @classmethod
    def from_dict(cls, body: Mapping[str, Any]) -> "Payment":
        """Parse a payment, ignoring unknown fields.

        Raises :class:`InvalidBodyError` when a field is missing or of the
        wrong JSON type, so a payment whose amount is a string can never be
        read as paid.
        """
        if not isinstance(body, Mapping):
            raise InvalidBodyError("a payment must be a JSON object")
        return cls(
            id=_required_string(body, "id"),
            order_id=_required_string(body, "order_id"),
            amount=_required_integer(body, "amount"),
            currency=_required_string(body, "currency"),
            amount_toman=_required_integer(body, "amount_toman"),
            state=_required_string(body, "state"),
            checkout_url=_required_string(body, "checkout_url"),
            return_url=_required_string(body, "return_url"),
            description=_optional_string(body, "description"),
            created_at=parse_timestamp(_required_string(body, "created_at")),
            expires_at=parse_timestamp(_required_string(body, "expires_at")),
            paid_at=_optional_timestamp(body, "paid_at"),
            reference=_optional_string(body, "reference"),
        )


@dataclass(frozen=True)
class Event:
    """A verified message about a payment. ``type`` may be one this SDK does not know: ignore it."""

    id: str
    type: str
    created_at: datetime
    payment: Payment

    @classmethod
    def from_dict(cls, body: Mapping[str, Any]) -> "Event":
        """Parse an event; the payment comes from its ``data`` field."""
        if not isinstance(body, Mapping):
            raise InvalidBodyError("an event must be a JSON object")
        return cls(
            id=_required_string(body, "id"),
            type=_required_string(body, "type"),
            created_at=parse_timestamp(_required_string(body, "created_at")),
            payment=Payment.from_dict(body.get("data")),
        )


def parse_timestamp(text: str) -> datetime:
    """Parse an RFC 3339 date-time into a UTC datetime, keeping microseconds of any longer fraction."""
    match = _RFC3339.match(text)
    if match is None:
        raise InvalidBodyError(f"not an RFC 3339 date-time: {text!r}")
    year, month, day, hour, minute, second, fraction, offset = match.groups()
    microseconds = int((fraction or "0")[:6].ljust(6, "0"))
    try:
        parsed = datetime(
            int(year), int(month), int(day), int(hour), int(minute), int(second), microseconds,
            tzinfo=_offset_timezone(offset),
        )
    except ValueError as invalid_date:
        raise InvalidBodyError(f"not a valid date-time: {text!r}") from invalid_date
    return parsed.astimezone(timezone.utc)


def _offset_timezone(offset: str) -> timezone:
    if offset in ("Z", "z"):
        return timezone.utc
    sign = -1 if offset[0] == "-" else 1
    hours, minutes = int(offset[1:3]), int(offset[4:6])
    return timezone(sign * timedelta(hours=hours, minutes=minutes))


def _required_string(body: Mapping[str, Any], name: str) -> str:
    value = body.get(name)
    if type(value) is not str:
        raise InvalidBodyError(f"{name} must be a string")
    return value


def _required_integer(body: Mapping[str, Any], name: str) -> int:
    value = body.get(name)
    if type(value) is not int:
        raise InvalidBodyError(f"{name} must be an integer")
    return value


def _optional_string(body: Mapping[str, Any], name: str) -> Optional[str]:
    value = body.get(name)
    if value is None:
        return None
    if type(value) is not str:
        raise InvalidBodyError(f"{name} must be a string or null")
    return value


def _optional_timestamp(body: Mapping[str, Any], name: str) -> Optional[datetime]:
    text = _optional_string(body, name)
    return None if text is None else parse_timestamp(text)
