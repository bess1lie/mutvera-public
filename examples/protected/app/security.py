"""DEMO FIXTURE, NEVER DEPLOY.

Synthetic mutvera-demo-v1 signature and timestamp checks.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Callable

SIGNATURE_HEADER = "X-Signature"
TIMESTAMP_TOLERANCE_SECONDS = 300


def parse_signature_header(header: str | None) -> tuple[int, str] | None:
    if not header:
        return None

    values: dict[str, str] = {}
    for part in header.split(","):
        if "=" not in part:
            return None
        key, value = part.split("=", 1)
        if key in values:
            return None
        values[key] = value

    if set(values) != {"t", "v1"}:
        return None

    try:
        timestamp = int(values["t"])
    except ValueError:
        return None

    signature = values["v1"]
    if timestamp < 0 or len(signature) != 64:
        return None

    try:
        int(signature, 16)
    except ValueError:
        return None

    return timestamp, signature


def expected_signature(secret: str, timestamp: int, raw_body: bytes) -> str:
    message = str(timestamp).encode("ascii") + b"." + raw_body
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_signature(secret: str, header: str | None, raw_body: bytes) -> bool:
    parsed = parse_signature_header(header)
    if parsed is None:
        return False

    timestamp, provided = parsed
    expected = expected_signature(secret, timestamp, raw_body)
    return hmac.compare_digest(expected, provided)


def check_timestamp(
    header: str | None,
    now: Callable[[], float],
    tolerance_seconds: int = TIMESTAMP_TOLERANCE_SECONDS,
) -> bool:
    parsed = parse_signature_header(header)
    if parsed is None:
        return False

    timestamp, _ = parsed
    return abs(now() - timestamp) <= tolerance_seconds
