"""Data models for the MBP Wroclaw integration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any


@dataclass(frozen=True)
class LoanItem:
    """Normalized representation of a single active library loan."""

    loan_id: str
    title: str
    author: str | None
    volume: str | None
    library_name: str
    library_code: str | None
    sub_location: str | None
    loan_date: date | None
    due_date: date
    days_remaining: int
    is_overdue: bool
    renewable: bool
    max_renew_date: date | None
    loan_period: str | None
    loan_status: str | None
    alerts: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialize the loan item to a JSON-compatible dict for HA attributes."""
        return {
            "loan_id": self.loan_id,
            "title": self.title,
            "author": self.author,
            "volume": self.volume,
            "library": self.library_name,
            "library_code": self.library_code,
            "sub_location": self.sub_location,
            "loan_date": self.loan_date.isoformat() if self.loan_date else None,
            "due_date": self.due_date.isoformat(),
            "days_remaining": self.days_remaining,
            "is_overdue": self.is_overdue,
            "renewable": self.renewable,
            "max_renew_date": (
                self.max_renew_date.isoformat() if self.max_renew_date else None
            ),
            "loan_period": self.loan_period,
            "loan_status": self.loan_status,
            "alerts": list(self.alerts),
        }
