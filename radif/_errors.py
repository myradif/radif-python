"""The errors this SDK raises, one family per kind of failure."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Type

UNKNOWN_CODE = "unknown"
INVALID_RESPONSE_CODE = "invalid_response"


@dataclass(frozen=True)
class FieldError:
    """Why one field of a request was refused."""

    code: str
    message: str


class RadifError(Exception):
    """The base of every error this SDK raises.

    ``status`` is the HTTP status (0 when no answer arrived), ``code`` is the
    stable error code to branch on, ``message`` is for people, and ``fields``
    names the refused fields of a validation error.
    """

    def __init__(
        self,
        message: str,
        *,
        status: int = 0,
        code: str = UNKNOWN_CODE,
        fields: Optional[Dict[str, List[FieldError]]] = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.fields: Dict[str, List[FieldError]] = fields or {}

    def __repr__(self) -> str:
        return f"{type(self).__name__}(status={self.status}, code={self.code!r}, message={self.message!r})"


class AuthenticationError(RadifError):
    """The API key is missing, unknown, revoked or of another environment (401)."""


class PermissionDeniedError(RadifError):
    """The website may not take payments at the moment (403)."""


class NotFoundError(RadifError):
    """No payment with this id belongs to the website (404)."""


class ConflictError(RadifError):
    """The request conflicts with the payment's or the key's state (409)."""


class ValidationError(RadifError):
    """The request was refused; ``fields`` names what and why (400, 422).

    An idempotency key of the wrong shape is refused before any request, with
    status 0 and code ``idempotency_key_invalid``.
    """


class RateLimitError(RadifError):
    """Too many calls; wait and retry (429)."""


class ServerError(RadifError):
    """Radif or a gateway failed (5xx). A create's outcome is unknown: send it again with the same key."""


class APIConnectionError(RadifError):
    """No answer arrived: the connection failed or timed out."""


class SignatureError(RadifError):
    """A message's ``Radif-Signature`` was refused.

    ``code`` is ``signature_malformed``, ``signature_stale`` or
    ``signature_mismatch``; a verified body that is not an event is a mismatch too.
    """


class ConfigurationError(RadifError):
    """The client cannot be built from the options it was given: status 0, code ``configuration``."""


_FAMILY_BY_STATUS: Dict[int, Type[RadifError]] = {
    400: ValidationError,
    401: AuthenticationError,
    403: PermissionDeniedError,
    404: NotFoundError,
    409: ConflictError,
    422: ValidationError,
    429: RateLimitError,
}


def error_family_for_status(status: int) -> Type[RadifError]:
    """Answer the error class raised for an HTTP status."""
    if status >= 500:
        return ServerError
    return _FAMILY_BY_STATUS.get(status, RadifError)


def error_from_answer(status: int, body: bytes) -> RadifError:
    """Build the error of a non-2xx answer; a body that is not the documented JSON gives code ``unknown``."""
    family = error_family_for_status(status)
    documented = _documented_error(body)
    if documented is None:
        return family(f"Radif answered HTTP {status} without a readable error.", status=status)
    code = documented.get("code")
    message = documented.get("message")
    return family(
        message if isinstance(message, str) else f"Radif answered HTTP {status}.",
        status=status,
        code=code,
        fields=_field_errors(documented.get("fields")),
    )


def _documented_error(body: bytes) -> Optional[Dict[str, Any]]:
    try:
        decoded = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(decoded, dict):
        return None
    error = decoded.get("error")
    if not isinstance(error, dict) or not isinstance(error.get("code"), str):
        return None
    return error


def _field_errors(raw_fields: Any) -> Dict[str, List[FieldError]]:
    if not isinstance(raw_fields, dict):
        return {}
    field_errors: Dict[str, List[FieldError]] = {}
    for field_name, reasons in raw_fields.items():
        if not isinstance(reasons, list):
            continue
        field_errors[field_name] = [
            FieldError(code=str(reason.get("code", "")), message=str(reason.get("message", "")))
            for reason in reasons
            if isinstance(reason, dict)
        ]
    return field_errors
