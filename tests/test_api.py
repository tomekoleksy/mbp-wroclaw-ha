"""Unit tests for the MBP Wroclaw API client (Phase 1 & Phase 2)."""

from __future__ import annotations

import base64
import json
import sys
import time
import types
import unittest
from datetime import date
from pathlib import Path
from typing import Any, Self

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _install_aiohttp_stub_if_missing() -> None:
    """Provide a minimal aiohttp stub only when aiohttp is absent in the test env."""
    try:
        import aiohttp  # noqa: F401

        return
    except ModuleNotFoundError:
        pass

    aiohttp_stub = types.ModuleType("aiohttp")

    class ClientError(Exception):
        pass

    class ContentTypeError(ClientError):
        pass

    class ClientTimeout:
        def __init__(self, total: float | None = None) -> None:
            self.total = total

    class FormData:
        def __init__(self) -> None:
            self.fields: list[tuple[str, str]] = []

        def add_field(self, name: str, value: str) -> None:
            self.fields.append((name, value))

    class ClientResponse:
        pass

    class ClientSession:
        pass

    aiohttp_stub.ClientError = ClientError
    aiohttp_stub.ContentTypeError = ContentTypeError
    aiohttp_stub.ClientTimeout = ClientTimeout
    aiohttp_stub.FormData = FormData
    aiohttp_stub.ClientResponse = ClientResponse
    aiohttp_stub.ClientSession = ClientSession
    sys.modules["aiohttp"] = aiohttp_stub


_install_aiohttp_stub_if_missing()

import aiohttp
import pytest

from custom_components.mbp_wroclaw.api import MbpWroclawApiClient
from custom_components.mbp_wroclaw.const import (
    LOANS_URL,
    LOGIN_URL,
    RENEW_LOAN_URL,
)
from custom_components.mbp_wroclaw.exceptions import (
    CannotConnectError,
    InvalidAuthError,
    InvalidResponseError,
    RenewLoanError,
)
from custom_components.mbp_wroclaw.jwt_utils import (
    decode_jwt_expiration,
    normalize_jwt_token,
)
from custom_components.mbp_wroclaw.parsing import parse_loan


@pytest.fixture(autouse=True)
def enable_event_loop_debug() -> None:
    """Shadow the HA plugin's autouse fixture of the same name.

    The plugin calls ``asyncio.get_event_loop()`` in every test's setup. After the
    first ``IsolatedAsyncioTestCase`` finishes, its runner calls
    ``set_event_loop(None)`` and the HA event loop policy then raises
    ``RuntimeError`` on that call, so all later async tests error in setup.
    Loop debug mode is not needed for these assertions.
    """


@pytest.fixture(autouse=True)
def verify_cleanup() -> None:
    """Shadow the HA plugin's autouse ``verify_cleanup`` (same loop-access problem)."""


def _make_jwt(exp: int | None) -> str:
    header = (
        base64.urlsafe_b64encode(
            json.dumps({"kid": "primaPrivateKey-48OMNIS_MBP", "alg": "ES256"}).encode()
        )
        .decode()
        .rstrip("=")
    )
    payload_dict: dict[str, Any] = {"iss": "Prima", "jti": "abc123"}
    if exp is not None:
        payload_dict["exp"] = exp
    payload = (
        base64.urlsafe_b64encode(json.dumps(payload_dict).encode()).decode().rstrip("=")
    )
    return f"{header}.{payload}.signature_part"


class _FakeResponse:
    def __init__(
        self,
        *,
        status: int = 200,
        json_data: Any = None,
        text_data: str = "",
        json_error: Exception | None = None,
    ) -> None:
        self.status = status
        self._json_data = json_data
        self._text_data = text_data
        self._json_error = json_error

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: types.TracebackType | None,
    ) -> bool:
        return False

    async def json(self, content_type: Any = None) -> Any:
        if self._json_error is not None:
            raise self._json_error
        return self._json_data

    async def text(self) -> str:
        return self._text_data


class _FakeSession:
    def __init__(self, handlers: list[Any]) -> None:
        self._handlers = list(handlers)
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, **kwargs: Any) -> Any:
        return self._dispatch("POST", url, **kwargs)

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        return self._dispatch(method, url, **kwargs)

    def _dispatch(self, method: str, url: str, **kwargs: Any) -> Any:
        self.calls.append({"method": method, "url": url, **kwargs})
        if not self._handlers:
            raise AssertionError(f"No mocked response queued for {method} {url}")
        next_item = self._handlers.pop(0)
        if isinstance(next_item, Exception):
            raise next_item
        if callable(next_item):
            return next_item(method, url, **kwargs)
        return next_item


SAMPLE_LOAN_RAW: dict[str, Any] = {
    "callnumber2": "N",
    "itemcategoryname": "Na 30 dni",
    "itemcategorycode": "02",
    "itemstatusname": "Wypożyczenie",
    "nzilsinstitutioncode": "48OMNIS_NETWORK",
    "duehour": "2359",
    "secondarylocationname": "05 - Namysłowska",
    "secondarylocationcode": "05",
    "renew": "Y",
    "mmsid": "9913968885505606",
    "title": "Radosna gromadka / Aniela Cholewińska-Szkolik ; ilustracje Agnieszka Filipowska. (1)",
    "author": "Cholewińska-Szkolik, Aniela",
    "duedate": "20261214",
    "itemid": "23120277910007662",
    "loanid": "10367483870007662",
    "loandate": "20261114",
    "loanstatus": "Zwykłe",
    "itembarcode": "4001563514",
    "nzmmsid": "9913968885505606",
    "maxrenewdate": "20270114",
    "mainlocationname": "05 - Namysłowska",
    "mainlocationcode": "05",
    "ilsinstitutionname": "Sprawdź dostępność w innych bibliotekach",
    "ilsinstitutioncode": "48OMNIS_NETWORK",
    "year": "2024.",
    "description": "1",
    "alerts": [],
}


class JwtHelpersTests(unittest.TestCase):
    def test_normalize_double_quoted_jwt(self) -> None:
        jwt_token = _make_jwt(1900000000)
        raw = json.dumps(jwt_token)
        header_val, unwrapped = normalize_jwt_token(raw)
        self.assertEqual(header_val, f'"{jwt_token}"')
        self.assertEqual(unwrapped, jwt_token)

    def test_normalize_unquoted_jwt(self) -> None:
        jwt_token = _make_jwt(1900000000)
        header_val, unwrapped = normalize_jwt_token(jwt_token)
        self.assertEqual(header_val, jwt_token)
        self.assertEqual(unwrapped, jwt_token)

    def test_normalize_invalid_jwt_raises(self) -> None:
        for invalid in ("", None, '"not-a-jwt"', '"a.b"', 123):
            with self.subTest(invalid=invalid), self.assertRaises(InvalidResponseError):
                normalize_jwt_token(invalid)

    def test_decode_jwt_expiration(self) -> None:
        jwt_token = _make_jwt(1796235218)
        self.assertEqual(decode_jwt_expiration(jwt_token), 1796235218.0)

        jwt_no_exp = _make_jwt(None)
        self.assertIsNone(decode_jwt_expiration(jwt_no_exp))
        self.assertIsNone(decode_jwt_expiration("bad.token"))


class ParseLoanTests(unittest.TestCase):
    def test_parse_sample_loan_keeps_only_loan_id_and_omits_year(self) -> None:
        item = parse_loan(SAMPLE_LOAN_RAW, today=date(2026, 12, 2))
        self.assertEqual(item.loan_id, "10367483870007662")
        self.assertEqual(item.library_name, "05 - Namysłowska")
        self.assertEqual(item.library_code, "05")
        self.assertIsNone(item.sub_location)
        self.assertEqual(item.loan_date, date(2026, 11, 14))
        self.assertEqual(item.due_date, date(2026, 12, 14))
        self.assertEqual(item.days_remaining, 12)
        self.assertFalse(item.is_overdue)
        self.assertTrue(item.renewable)
        self.assertEqual(item.max_renew_date, date(2027, 1, 14))

        as_dict = item.to_dict()
        self.assertEqual(as_dict["loan_id"], "10367483870007662")
        self.assertEqual(as_dict["due_date"], "2026-12-14")
        for forbidden_key in (
            "year",
            "item_id",
            "itemid",
            "mms_id",
            "mmsid",
            "nzmmsid",
            "barcode",
            "itembarcode",
            "due_at",
        ):
            self.assertNotIn(forbidden_key, as_dict)

    def test_parse_overdue_and_distinct_sub_location(self) -> None:
        raw = {
            "loanid": "999",
            "title": "Board game",
            "duedate": "20261130",
            "renew": "N",
            "mainlocationname": "22 - Mediateka",
            "secondarylocationname": "Reading Room",
            "alerts": ["Overdue"],
        }
        item = parse_loan(raw, today=date(2026, 12, 2))
        self.assertEqual(item.days_remaining, -2)
        self.assertTrue(item.is_overdue)
        self.assertFalse(item.renewable)
        self.assertIsNone(item.author)
        self.assertEqual(item.sub_location, "Reading Room")
        self.assertEqual(item.alerts, ("Overdue",))


class ApiClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_login_and_get_loans_with_pagination(self) -> None:
        jwt_token = _make_jwt(int(time.time()) + 3600)
        quoted_jwt = f'"{jwt_token}"'

        page1 = {
            "status": "ok",
            "reply-code": "0000",
            "reply-text": "OK",
            "data": {
                "loans": {
                    "showmore": ["Y"],
                    "loan": [
                        {
                            "loanid": "200",
                            "title": "Second book",
                            "duedate": "20261220",
                            "mainlocationname": "01 - Rynek",
                            "renew": "N",
                        }
                    ],
                }
            },
        }
        page2 = {
            "status": "ok",
            "reply-code": "0000",
            "reply-text": "OK",
            "data": {
                "loans": {
                    "showmore": ["N"],
                    "loan": [SAMPLE_LOAN_RAW],
                }
            },
        }

        session = _FakeSession(
            [
                _FakeResponse(status=200, json_data={"jwtData": quoted_jwt}),
                _FakeResponse(status=200, json_data=page1),
                _FakeResponse(status=200, json_data=page2),
            ]
        )
        client = MbpWroclawApiClient(session, "123456", "secret", bulk_size=1)

        loans = await client.async_get_loans(today=date(2026, 12, 2))

        self.assertEqual([loan.loan_id for loan in loans], ["10367483870007662", "200"])
        self.assertEqual(session.calls[0]["url"], LOGIN_URL)
        self.assertEqual(session.calls[1]["url"], LOANS_URL)
        self.assertNotIn("?", LOANS_URL)
        self.assertEqual(session.calls[1]["params"]["lang"], "pl")
        self.assertEqual(session.calls[1]["params"]["offset"], 1)
        self.assertEqual(session.calls[2]["params"]["offset"], 2)
        self.assertEqual(
            session.calls[1]["headers"]["Authorization"],
            f"Bearer {quoted_jwt}",
        )

    async def test_login_invalid_auth_when_401_or_missing_jwt(self) -> None:
        session_401 = _FakeSession([_FakeResponse(status=401)])
        client = MbpWroclawApiClient(session_401, "123", "wrong")
        with self.assertRaises(InvalidAuthError):
            await client.async_login()

        session_empty = _FakeSession([_FakeResponse(status=200, json_data={})])
        client2 = MbpWroclawApiClient(session_empty, "123", "wrong")
        with self.assertRaises(InvalidAuthError):
            await client2.async_login()

    async def test_login_network_and_server_errors(self) -> None:
        session_net = _FakeSession([aiohttp.ClientError("timeout")])
        client = MbpWroclawApiClient(session_net, "123", "pass")
        with self.assertRaises(CannotConnectError):
            await client.async_login()

        session_503 = _FakeSession([_FakeResponse(status=503)])
        client2 = MbpWroclawApiClient(session_503, "123", "pass")
        with self.assertRaises(CannotConnectError):
            await client2.async_login()

    async def test_empty_loans_list(self) -> None:
        jwt_token = _make_jwt(int(time.time()) + 3600)
        session = _FakeSession(
            [
                _FakeResponse(status=200, json_data={"jwtData": f'"{jwt_token}"'}),
                _FakeResponse(
                    status=200,
                    json_data={
                        "status": "ok",
                        "reply-code": "0000",
                        "data": {"loans": {"showmore": ["N"]}},
                    },
                ),
            ]
        )
        client = MbpWroclawApiClient(session, "123", "pass")
        loans = await client.async_get_loans(today=date(2026, 12, 2))
        self.assertEqual(loans, [])

    async def test_reauthenticates_on_401_during_loans_fetch(self) -> None:
        jwt_old = _make_jwt(int(time.time()) + 3600)
        jwt_new = _make_jwt(int(time.time()) + 7200)
        session = _FakeSession(
            [
                _FakeResponse(status=200, json_data={"jwtData": f'"{jwt_old}"'}),
                _FakeResponse(status=401),
                _FakeResponse(status=200, json_data={"jwtData": f'"{jwt_new}"'}),
                _FakeResponse(
                    status=200,
                    json_data={
                        "status": "ok",
                        "reply-code": "0000",
                        "data": {"loans": {"showmore": ["N"], "loan": []}},
                    },
                ),
            ]
        )
        client = MbpWroclawApiClient(session, "123", "pass")
        loans = await client.async_get_loans(today=date(2026, 12, 2))
        self.assertEqual(loans, [])
        self.assertEqual(len(session.calls), 4)
        self.assertEqual(
            session.calls[3]["headers"]["Authorization"],
            f'Bearer "{jwt_new}"',
        )

    async def test_preemptive_reauth_when_token_near_expiry(self) -> None:
        jwt_expiring = _make_jwt(int(time.time()) + 10)
        jwt_fresh = _make_jwt(int(time.time()) + 3600)
        session = _FakeSession(
            [
                _FakeResponse(status=200, json_data={"jwtData": f'"{jwt_expiring}"'}),
                _FakeResponse(status=200, json_data={"jwtData": f'"{jwt_fresh}"'}),
                _FakeResponse(
                    status=200,
                    json_data={
                        "status": "ok",
                        "reply-code": "0000",
                        "data": {"loans": {"showmore": ["N"], "loan": []}},
                    },
                ),
            ]
        )
        client = MbpWroclawApiClient(session, "123", "pass")
        await client.async_login()
        await client.async_get_loans(today=date(2026, 12, 2))
        self.assertEqual(len(session.calls), 3)
        self.assertEqual(
            session.calls[2]["headers"]["Authorization"],
            f'Bearer "{jwt_fresh}"',
        )

    async def test_renew_loan_success_and_failure(self) -> None:
        jwt_token = _make_jwt(int(time.time()) + 3600)
        session = _FakeSession(
            [
                _FakeResponse(status=200, json_data={"jwtData": f'"{jwt_token}"'}),
                _FakeResponse(
                    status=200,
                    json_data={
                        "status": "ok",
                        "reply-code": "0000",
                        "reply-text": "OK",
                    },
                ),
                _FakeResponse(
                    status=200,
                    json_data={
                        "status": "error",
                        "reply-code": "0012",
                        "reply-text": "Item cannot be renewed",
                    },
                ),
            ]
        )
        client = MbpWroclawApiClient(session, "123", "pass")
        result = await client.async_renew_loan("10367483870007662")
        self.assertEqual(result["reply-code"], "0000")
        self.assertEqual(session.calls[1]["url"], RENEW_LOAN_URL)
        self.assertEqual(session.calls[1]["json"], {"id": "10367483870007662"})

        with self.assertRaises(RenewLoanError):
            await client.async_renew_loan("10367483870007662")

        with self.assertRaises(ValueError):
            await client.async_renew_loan("   ")


if __name__ == "__main__":
    unittest.main()
