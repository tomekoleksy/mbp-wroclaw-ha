"""Assert that login, token refresh and renewal never log the password or token."""

from __future__ import annotations

import base64
import json
import logging
from typing import Any, Self

import pytest

from custom_components.mbp_wroclaw.api import MbpWroclawApiClient
from custom_components.mbp_wroclaw.const import LOGIN_URL, RENEW_LOAN_URL
from custom_components.mbp_wroclaw.exceptions import InvalidAuthError

SECRET_PASSWORD = "secret-password-do-not-log"
SECRET_JTI = "jti-secret-do-not-log"
USERNAME = "12345678901"
LOAN_ID = "loan-id-123"


def _b64(data: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


def _make_token(exp: int = 4102444800) -> str:  # year 2100, stays valid
    header = _b64({"kid": "primaPrivateKey-48OMNIS_MBP", "alg": "ES256"})
    payload = _b64({"iss": "Prima", "jti": SECRET_JTI, "exp": exp})
    return f"{header}.{payload}.signature-bytes"


class _Response:
    def __init__(self, status: int, payload: Any = None) -> None:
        self.status = status
        self._payload = payload

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def json(self, content_type: Any = None) -> Any:
        return self._payload

    async def text(self) -> str:
        return ""


class _Session:
    """Replays queued responses; records every (method, url, kwargs) call."""

    def __init__(self, responses: list[_Response]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def _next(self, method: str, url: str) -> _Response:
        self.calls.append((method, url))
        return self._responses.pop(0)

    def post(self, url: str, **_: Any) -> _Response:
        return self._next("POST", url)

    def request(self, method: str, url: str, **_: Any) -> _Response:
        return self._next(method, url)


def _assert_no_secrets(caplog: pytest.LogCaptureFixture, token: str) -> None:
    text = caplog.text
    assert SECRET_PASSWORD not in text
    assert token not in text
    assert SECRET_JTI not in text
    assert "Bearer" not in text


async def test_login_refresh_and_renew_do_not_log_secrets(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    token = _make_token()
    session = _Session(
        [
            _Response(200, {"jwtData": token}),  # initial login
            _Response(401),  # renew rejected -> token refresh
            _Response(200, {"jwtData": token}),  # re-login
            _Response(200, {"status": "ok", "reply-code": "0000"}),  # renew
        ]
    )
    client = MbpWroclawApiClient(session, USERNAME, SECRET_PASSWORD)  # type: ignore[arg-type]

    await client.async_login()
    result = await client.async_renew_loan(LOAN_ID)

    assert result["status"] == "ok"
    assert [c for c in session.calls if c[1] == LOGIN_URL] == [
        ("POST", LOGIN_URL),
        ("POST", LOGIN_URL),
    ]
    assert ("POST", RENEW_LOAN_URL) in session.calls
    # Sanity check: the DEBUG logs we are guarding actually fired.
    assert "Successfully authenticated" in caplog.text
    assert "refreshing session" in caplog.text
    _assert_no_secrets(caplog, token)


async def test_rejected_login_does_not_log_secrets(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    token = _make_token()
    session = _Session([_Response(401)])
    client = MbpWroclawApiClient(session, USERNAME, SECRET_PASSWORD)  # type: ignore[arg-type]

    with pytest.raises(InvalidAuthError):
        await client.async_login()

    _assert_no_secrets(caplog, token)
