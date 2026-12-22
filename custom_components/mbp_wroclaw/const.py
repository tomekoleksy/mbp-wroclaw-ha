"""Configuration constants for the MBP Wroclaw (Ex Libris Primo VE) integration."""

from __future__ import annotations

from datetime import time
from zoneinfo import ZoneInfo

from homeassistant.const import (  # noqa: F401  (CONF_* re-exported as contract)
    CONF_PASSWORD,
    CONF_USERNAME,
    Platform,
)

DOMAIN = "mbp_wroclaw"

BASE_URL = "https://omnis-mbpwr.primo.exlibrisgroup.com"
LOGIN_URL = f"{BASE_URL}/primaws/suprimaLogin?lang=pl"
LOANS_URL = f"{BASE_URL}/primaws/rest/priv/myaccount/loans"
RENEW_LOAN_URL = f"{BASE_URL}/primaws/rest/priv/myaccount/renew_loans?lang=pl"
REFERER_LOANS_URL = (
    f"{BASE_URL}/discovery/account?vid=48OMNIS_MBP:MBP&section=loans&lang=pl"
)

AUTHENTICATION_PROFILE = "Alma"
INSTITUTION = "48OMNIS_MBP"
VIEW = "48OMNIS_MBP:MBP"
TARGET_URL = f"{BASE_URL}/discovery/search?vid=48OMNIS_MBP:MBP"

WARSAW_TZ = ZoneInfo("Europe/Warsaw")

MIN_SCAN_INTERVAL_MINUTES = 60
DEFAULT_SCAN_INTERVAL_MINUTES = 240
DEFAULT_BULK_SIZE = 50
TOKEN_REFRESH_BUFFER_SECONDS = 60
MAX_LOAN_PAGES = 20
REQUEST_TIMEOUT_SECONDS = 30

CONF_SCAN_INTERVAL_MINUTES = "scan_interval_minutes"
CONF_WINDOW_ENABLED = "window_enabled"
CONF_WINDOW_START = "window_start"
CONF_WINDOW_END = "window_end"
DEFAULT_WINDOW_START = time(7, 0)
DEFAULT_WINDOW_END = time(23, 0)

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.CALENDAR]

SERVICE_RENEW_LOAN = "renew_loan"
SERVICE_RENEW_ALL = "renew_all"
SERVICE_GET_LOANS = "get_loans"
ATTR_LOAN_ID = "loan_id"
