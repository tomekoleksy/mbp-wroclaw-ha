"""Async Ex Libris Primo VE API client for Wroclaw Public Library (MBP Wroclaw).

Public names from the split modules are re-exported here for backward compatibility.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import date
from typing import Any

import aiohttp

from .const import (
    AUTHENTICATION_PROFILE,
    DEFAULT_BULK_SIZE,
    INSTITUTION,
    LOANS_URL,
    LOGIN_URL,
    MAX_LOAN_PAGES,
    REFERER_LOANS_URL,
    RENEW_LOAN_URL,
    REQUEST_TIMEOUT_SECONDS,
    TARGET_URL,
    TOKEN_REFRESH_BUFFER_SECONDS,
    VIEW,
)
from .exceptions import (
    CannotConnectError,
    InvalidAuthError,
    InvalidResponseError,
    MbpWroclawError,
    RenewLoanError,
)
from .jwt_utils import decode_jwt_expiration, normalize_jwt_token
from .models import LoanItem
from .parsing import clean_optional_str, extract_reply_error, parse_loan, today_warsaw

__all__ = [
    "CannotConnectError",
    "InvalidAuthError",
    "InvalidResponseError",
    "LoanItem",
    "MbpWroclawApiClient",
    "MbpWroclawError",
    "RenewLoanError",
    "decode_jwt_expiration",
    "normalize_jwt_token",
    "parse_loan",
]

_LOGGER = logging.getLogger(__name__)


class MbpWroclawApiClient:
    """Async Ex Libris Primo VE API client for MBP Wroclaw."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str,
        password: str,
        *,
        bulk_size: int = DEFAULT_BULK_SIZE,
        quote_bearer: bool = True,
    ) -> None:
        self._session = session
        self._username = username.strip()
        self._password = password
        self._bulk_size = max(1, bulk_size)
        self._quote_bearer = quote_bearer
        self._raw_jwt: str | None = None
        self._jwt_token: str | None = None
        self._token_expires_at: float | None = None

    def _invalidate_token(self) -> None:
        """Clear the cached JWT token."""
        self._raw_jwt = None
        self._jwt_token = None
        self._token_expires_at = None

    def _current_bearer_value(self) -> str | None:
        """Return the token value to use in the `Authorization: Bearer` header."""
        return self._raw_jwt if self._quote_bearer else self._jwt_token

    def _is_token_valid(self) -> bool:
        """Return True if a cached token exists and is not close to expiration."""
        if not self._raw_jwt or not self._jwt_token:
            return False
        if self._token_expires_at is None:
            return True
        return time.time() + TOKEN_REFRESH_BUFFER_SECONDS < self._token_expires_at

    async def _read_json_response(
        self, response: aiohttp.ClientResponse
    ) -> dict[str, Any]:
        """Parse an HTTP response as a JSON object."""
        try:
            payload = await response.json(content_type=None)
        except (ValueError, aiohttp.ContentTypeError, json.JSONDecodeError) as err:
            text_preview = (await response.text())[:200]
            raise InvalidResponseError(
                f"Server response is not valid JSON (HTTP {response.status}): "
                f"{text_preview}"
            ) from err

        if not isinstance(payload, dict):
            raise InvalidResponseError(
                f"Expected a JSON object, got {type(payload).__name__}."
            )
        return payload

    async def async_login(self) -> str:
        """Authenticate via `suprimaLogin` and cache the returned JWT token."""
        form = aiohttp.FormData()
        form.add_field("authenticationProfile", AUTHENTICATION_PROFILE)
        form.add_field("username", self._username)
        form.add_field("password", self._password)
        form.add_field("institution", INSTITUTION)
        form.add_field("view", VIEW)
        form.add_field("targetUrl", TARGET_URL)

        headers = {
            "Accept": "application/json, text/plain, */*",
            "Referer": TARGET_URL,
        }

        try:
            async with self._session.post(
                LOGIN_URL,
                data=form,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS),
            ) as response:
                if response.status in (401, 403):
                    self._invalidate_token()
                    raise InvalidAuthError("Invalid library card number or password.")
                if response.status >= 500:
                    raise CannotConnectError(
                        f"Library server error during login (HTTP {response.status})."
                    )
                if response.status != 200:
                    raise InvalidResponseError(
                        f"Unexpected HTTP status during login: {response.status}."
                    )
                payload = await self._read_json_response(response)
        except (TimeoutError, aiohttp.ClientError) as err:
            raise CannotConnectError(
                "Failed to connect to the library server during login."
            ) from err

        raw_jwt = payload.get("jwtData")
        if not raw_jwt:
            self._invalidate_token()
            error_msg = (
                clean_optional_str(payload.get("errorMessage"))
                or clean_optional_str(payload.get("error"))
                or clean_optional_str(payload.get("reply-text"))
            )
            if error_msg:
                raise InvalidAuthError(f"Login rejected: {error_msg}")
            raise InvalidAuthError(
                "Login response did not include `jwtData` (check card number and password)."
            )

        header_value, unwrapped_jwt = normalize_jwt_token(raw_jwt)
        self._raw_jwt = header_value
        self._jwt_token = unwrapped_jwt
        self._token_expires_at = decode_jwt_expiration(unwrapped_jwt)

        _LOGGER.debug(
            "Successfully authenticated to MBP Wroclaw (exp=%s)",
            self._token_expires_at,
        )
        return self._current_bearer_value() or unwrapped_jwt

    async def async_ensure_authenticated(self) -> str:
        """Return a valid bearer token, re-authenticating if missing or expiring."""
        if not self._is_token_valid():
            return await self.async_login()
        token = self._current_bearer_value()
        if not token:
            return await self.async_login()
        return token

    async def _async_request_json(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute an authenticated JSON request with a single retry on HTTP 401/403."""
        for attempt in range(2):
            token = await self.async_ensure_authenticated()
            headers = {
                "Accept": "application/json, text/plain, */*",
                "Authorization": f"Bearer {token}",
                "Referer": REFERER_LOANS_URL,
            }
            try:
                async with self._session.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS),
                ) as response:
                    if response.status in (401, 403):
                        self._invalidate_token()
                        if attempt == 0:
                            _LOGGER.debug(
                                "Received HTTP %s from %s; refreshing session and retrying.",
                                response.status,
                                url,
                            )
                            continue
                        raise InvalidAuthError(
                            "Session expired or unauthorized after re-authentication."
                        )
                    if response.status >= 500:
                        raise CannotConnectError(
                            f"Library server error (HTTP {response.status})."
                        )
                    if response.status != 200:
                        raise InvalidResponseError(
                            f"Unexpected HTTP status {response.status} for {url}."
                        )
                    return await self._read_json_response(response)
            except (TimeoutError, aiohttp.ClientError) as err:
                raise CannotConnectError(
                    f"Communication error with library server ({url})."
                ) from err

        raise InvalidAuthError("Unable to authenticate request.")

    async def async_get_loans(self, *, today: date | None = None) -> list[LoanItem]:
        """Fetch all active loans across pages and sort by earliest due date."""
        ref_today = today or today_warsaw()
        loans: list[LoanItem] = []
        offset = 1

        for _ in range(MAX_LOAN_PAGES):
            payload = await self._async_request_json(
                "GET",
                LOANS_URL,
                params={
                    "bulk": self._bulk_size,
                    "lang": "pl",
                    "offset": offset,
                    "type": "active",
                },
            )

            if payload.get("status") != "ok" or payload.get("reply-code") != "0000":
                raise InvalidResponseError(
                    f"API returned an error while fetching loans: "
                    f"{extract_reply_error(payload)}"
                )

            data = payload.get("data")
            loans_container = data.get("loans") if isinstance(data, dict) else None
            if not isinstance(loans_container, dict):
                raise InvalidResponseError(
                    "Missing `data.loans` section in API response."
                )

            raw_items = loans_container.get("loan")
            if raw_items is None:
                raw_list: list[Any] = []
            elif isinstance(raw_items, dict):
                raw_list = [raw_items]
            elif isinstance(raw_items, list):
                raw_list = raw_items
            else:
                raise InvalidResponseError(
                    "Field `data.loans.loan` has an unexpected type."
                )

            for raw_item in raw_list:
                loans.append(parse_loan(raw_item, today=ref_today))

            showmore = loans_container.get("showmore")
            if isinstance(showmore, list):
                has_more = any(str(flag).strip().upper() == "Y" for flag in showmore)
            else:
                has_more = str(showmore or "").strip().upper() == "Y"

            if not has_more or not raw_list:
                break

            offset += len(raw_list)

        loans.sort(key=lambda item: (item.due_date, item.title.lower(), item.loan_id))
        return loans

    async def async_renew_loan(self, loan_id: str) -> dict[str, Any]:
        """Renew an active loan identified by `loan_id` (`loanid`)."""
        cleaned_id = loan_id.strip()
        if not cleaned_id:
            raise ValueError("Parameter `loan_id` must not be empty.")

        payload = await self._async_request_json(
            "POST",
            RENEW_LOAN_URL,
            json_body={"id": cleaned_id},
        )

        if payload.get("status") != "ok" or payload.get("reply-code") != "0000":
            raise RenewLoanError(
                f"Failed to renew loan {cleaned_id}: {extract_reply_error(payload)}"
            )

        return payload
