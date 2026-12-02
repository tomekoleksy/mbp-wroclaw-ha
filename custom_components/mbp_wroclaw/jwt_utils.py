"""JWT helpers for the Primo VE login token."""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any

from .exceptions import InvalidResponseError


def normalize_jwt_token(raw_jwt: Any) -> tuple[str, str]:
    """Unwrap `jwtData` and return `(header_value, unwrapped_jwt)`.

    Primo VE returns `jwtData` as a double-quoted JSON string (`"\"eyJ...\""`),
    and the browser sends the raw quoted value in `Authorization: Bearer ...`.
    """
    if not isinstance(raw_jwt, str) or not raw_jwt.strip():
        raise InvalidResponseError("Missing a valid token in the `jwtData` field.")

    header_value = raw_jwt.strip()
    unwrapped = header_value
    if unwrapped.startswith('"') and unwrapped.endswith('"') and len(unwrapped) >= 2:
        try:
            decoded = json.loads(unwrapped)
        except json.JSONDecodeError:
            decoded = unwrapped.strip('"')
        unwrapped = decoded if isinstance(decoded, str) else unwrapped.strip('"')

    unwrapped = unwrapped.strip()
    parts = unwrapped.split(".")
    if len(parts) != 3 or any(not part for part in parts):
        raise InvalidResponseError("The `jwtData` token is not a valid JWS string.")

    return header_value, unwrapped


def decode_jwt_expiration(jwt_token: str) -> float | None:
    """Extract the `exp` Unix timestamp from the JWT payload without verifying signature."""
    parts = jwt_token.split(".")
    if len(parts) != 3:
        return None

    payload_b64 = parts[1]
    padded = payload_b64 + "=" * (-len(payload_b64) % 4)
    try:
        raw_bytes = base64.urlsafe_b64decode(padded.encode("ascii"))
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (ValueError, binascii.Error, UnicodeDecodeError, json.JSONDecodeError):
        return None

    if not isinstance(payload, dict):
        return None

    exp = payload.get("exp")
    if isinstance(exp, (int, float)) and not isinstance(exp, bool):
        return float(exp)
    return None
