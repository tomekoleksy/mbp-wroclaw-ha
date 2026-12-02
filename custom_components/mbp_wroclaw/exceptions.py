"""Shared exceptions for the MBP Wroclaw API client."""


class MbpWroclawError(Exception):
    """Base exception for the MBP Wroclaw API client."""


class CannotConnectError(MbpWroclawError):
    """Raised on network failures, timeouts, or 5xx server responses."""


class InvalidAuthError(MbpWroclawError):
    """Raised when credentials are rejected or session authorization fails."""


class InvalidResponseError(MbpWroclawError):
    """Raised when the Primo VE API returns an unexpected payload structure."""


class RenewLoanError(MbpWroclawError):
    """Raised when renewing a loan fails on the library server."""
