"""Verification of the ``Radif-Signature`` header of a message."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from typing import Callable, List, Optional, Tuple, Union

from ._errors import SignatureError
from ._payment import Event

DEFAULT_TOLERANCE_SECONDS = 300

_SIGNED_INT64 = re.compile(r"[+-]?[0-9]{1,19}")
_INT64_LIMIT = 2**63 - 1


def verify_message(
    raw_body: Union[bytes, bytearray, str],
    signature_header: Optional[str],
    secret: str,
    *,
    tolerance_seconds: float = DEFAULT_TOLERANCE_SECONDS,
    clock: Callable[[], float] = time.time,
) -> Event:
    """Check a message's ``Radif-Signature`` over its raw body, then answer its event.

    Pass the body exactly as received, never a re-serialised one; a ``str`` is
    encoded as UTF-8. ``clock`` answers the current unix time in seconds.

    An empty ``secret`` raises :class:`SignatureError` with code
    ``signature_secret_missing`` before anything is checked. Otherwise it raises
    :class:`SignatureError` with code ``signature_malformed``,
    ``signature_stale`` or ``signature_mismatch``; no event is answered then.
    A body that verifies but is not an event is a ``signature_mismatch`` too.
    """
    if not isinstance(secret, str) or not secret:
        raise SignatureError("The message secret is empty.", code="signature_secret_missing")
    body_bytes = raw_body.encode("utf-8") if isinstance(raw_body, str) else bytes(raw_body)
    signed_at, candidate_signatures = _parse_signature_header(signature_header or "")
    if abs(clock() - signed_at) > tolerance_seconds:
        raise SignatureError("The message is older or newer than the tolerance allows.", code="signature_stale")
    if not _any_signature_matches(secret, signed_at, body_bytes, candidate_signatures):
        raise SignatureError("The message's signature does not match its body.", code="signature_mismatch")
    try:
        return Event.from_dict(json.loads(body_bytes.decode("utf-8")))
    except (UnicodeDecodeError, ValueError) as unreadable:
        raise SignatureError(
            f"The message verified but is not an event: {unreadable}", code="signature_mismatch"
        ) from unreadable


def _parse_signature_header(header: str) -> Tuple[int, List[str]]:
    signed_at: Optional[int] = None
    candidate_signatures: List[str] = []
    for part in header.split(","):
        name, separator, value = part.strip().partition("=")
        if not separator:
            continue
        if name == "t":
            if not _SIGNED_INT64.fullmatch(value) or abs(int(value)) > _INT64_LIMIT:
                raise SignatureError("The signature's time is not a 64-bit integer.", code="signature_malformed")
            signed_at = int(value)
        elif name == "v1":
            candidate_signatures.append(value)
    if signed_at is None or not candidate_signatures:
        raise SignatureError("The signature needs a t and a v1 part.", code="signature_malformed")
    return signed_at, candidate_signatures


def _any_signature_matches(secret: str, signed_at: int, body: bytes, candidate_signatures: List[str]) -> bool:
    expected = hmac.new(secret.encode("utf-8"), f"{signed_at}.".encode("ascii") + body, hashlib.sha256)
    expected_hex = expected.hexdigest().encode("ascii")
    matched = False
    for candidate in candidate_signatures:
        matched |= hmac.compare_digest(expected_hex, candidate.encode("utf-8"))
    return matched
