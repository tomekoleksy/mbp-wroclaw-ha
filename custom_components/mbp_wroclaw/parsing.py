"""Parsing helpers for Primo VE API payloads."""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from .const import WARSAW_TZ
from .exceptions import InvalidResponseError
from .models import LoanItem


def today_warsaw() -> date:
    """Return today's calendar date in the Europe/Warsaw timezone."""
    return datetime.now(WARSAW_TZ).date()


def clean_optional_str(value: Any) -> str | None:
    """Return a trimmed non-empty string, or None."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def parse_yyyymmdd(value: Any) -> date | None:
    """Parse a date formatted as `YYYYMMDD`."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if len(cleaned) != 8 or not cleaned.isdigit():
        return None
    try:
        return datetime.strptime(cleaned, "%Y%m%d").date()
    except ValueError:
        return None


def normalize_alerts(raw_alerts: Any) -> tuple[str, ...]:
    """Normalize the `alerts` field into a tuple of non-empty strings."""
    if not raw_alerts:
        return ()
    if isinstance(raw_alerts, str):
        cleaned = raw_alerts.strip()
        return (cleaned,) if cleaned else ()
    if not isinstance(raw_alerts, list):
        return (str(raw_alerts),)

    result: list[str] = []
    for item in raw_alerts:
        if isinstance(item, str):
            cleaned = item.strip()
            if cleaned:
                result.append(cleaned)
        elif isinstance(item, dict):
            text = (
                clean_optional_str(item.get("message"))
                or clean_optional_str(item.get("text"))
                or json.dumps(item, ensure_ascii=False)
            )
            result.append(text)
        elif item is not None:
            result.append(str(item))
    return tuple(result)


def parse_loan(raw_loan: dict[str, Any], *, today: date | None = None) -> LoanItem:
    """Map a single raw loan dict from `data.loans.loan[]` to `LoanItem`."""
    if not isinstance(raw_loan, dict):
        raise InvalidResponseError("Loan record is not a JSON object.")

    loan_id = clean_optional_str(raw_loan.get("loanid"))
    if not loan_id:
        raise InvalidResponseError("Missing `loanid` in loan record.")

    due_date = parse_yyyymmdd(raw_loan.get("duedate"))
    if due_date is None:
        raise InvalidResponseError(
            f"Missing or invalid due date (`duedate`) for loan {loan_id}."
        )

    main_name = clean_optional_str(raw_loan.get("mainlocationname"))
    sec_name = clean_optional_str(raw_loan.get("secondarylocationname"))
    library_name = main_name or sec_name or "Unknown"
    library_code = clean_optional_str(
        raw_loan.get("mainlocationcode")
    ) or clean_optional_str(raw_loan.get("secondarylocationcode"))
    sub_location = sec_name if (sec_name and sec_name != library_name) else None

    ref_today = today or today_warsaw()
    days_remaining = (due_date - ref_today).days

    return LoanItem(
        loan_id=loan_id,
        title=clean_optional_str(raw_loan.get("title")) or "Unknown title",
        author=clean_optional_str(raw_loan.get("author")),
        volume=clean_optional_str(raw_loan.get("description")),
        library_name=library_name,
        library_code=library_code,
        sub_location=sub_location,
        loan_date=parse_yyyymmdd(raw_loan.get("loandate")),
        due_date=due_date,
        days_remaining=days_remaining,
        is_overdue=days_remaining < 0,
        renewable=str(raw_loan.get("renew") or "").strip().upper() == "Y",
        max_renew_date=parse_yyyymmdd(raw_loan.get("maxrenewdate")),
        loan_period=clean_optional_str(raw_loan.get("itemcategoryname")),
        loan_status=clean_optional_str(raw_loan.get("loanstatus")),
        alerts=normalize_alerts(raw_loan.get("alerts")),
    )


def extract_reply_error(payload: dict[str, Any]) -> str:
    """Extract a human-readable error message from a Primo VE JSON payload."""
    return (
        clean_optional_str(payload.get("reply-text"))
        or clean_optional_str(payload.get("errorMessage"))
        or clean_optional_str(payload.get("error"))
        or "Unknown Primo VE API error"
    )
