#!/usr/bin/env python3
"""Standalone CLI script to verify MBP Wroclaw login, loan fetching, and renewal."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from getpass import getpass
from pathlib import Path

import aiohttp

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from custom_components.mbp_wroclaw.api import MbpWroclawApiClient
from custom_components.mbp_wroclaw.exceptions import MbpWroclawError


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Test MBP Wroclaw (Ex Libris Primo VE) login, loans, and renewal."
    )
    parser.add_argument(
        "--username",
        default=os.environ.get("MBP_USERNAME"),
        help="Library card / UrbanCard number (defaults to MBP_USERNAME env var).",
    )
    parser.add_argument(
        "--renew",
        metavar="LOAN_ID",
        help="Optionally renew the loan with the given loan_id.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print active loans as formatted JSON.",
    )
    return parser.parse_args()


async def _run(args: argparse.Namespace) -> int:
    username = args.username or input("Library card / UrbanCard number: ").strip()
    # Password is never taken from argv (shell history / process list).
    password = os.environ.get("MBP_PASSWORD") or getpass("Password: ")

    async with aiohttp.ClientSession() as session:
        client = MbpWroclawApiClient(session, username, password)
        try:
            await client.async_login()
            print("Login successful.")

            if args.renew:
                result = await client.async_renew_loan(args.renew)
                print(
                    f"Renewal for {args.renew} completed: "
                    f"{result.get('reply-text', 'OK')}"
                )

            loans = await client.async_get_loans()
        except MbpWroclawError as err:
            print(f"API error: {err}", file=sys.stderr)
            return 1

    if args.json:
        print(
            json.dumps([loan.to_dict() for loan in loans], ensure_ascii=False, indent=2)
        )
        return 0

    print(f"\nActive loans ({len(loans)}):")
    if not loans:
        print("  No active loans.")
        return 0

    for loan in loans:
        renew_info = "yes" if loan.renewable else "no"
        overdue_tag = " [OVERDUE]" if loan.is_overdue else ""
        print(
            f"- {loan.title}\n"
            f"  Library: {loan.library_name} | "
            f"Due: {loan.due_date.isoformat()} ({loan.days_remaining} days){overdue_tag} | "
            f"Renewable: {renew_info} | loan_id: {loan.loan_id}"
        )

    return 0


def main() -> int:
    args = _parse_args()
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
