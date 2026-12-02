# Home Assistant Integration Implementation Plan — MBP Wroclaw (Ex Libris Primo VE)

This document outlines the architecture and implementation phases for a custom Home Assistant integration (HACS-compatible) monitoring active loans at the Tadeusz Różewicz Municipal Public Library in Wrocław (`omnis-mbpwr.primo.exlibrisgroup.com`).

---

## Project Phases Overview

1. **Phase 1: Authentication & JWT Lifecycle** *(implemented)*
2. **Phase 2: Active Loans Retrieval & Renewal (Primo VE API)** *(implemented)*
3. **Phase 3: Home Assistant Integration (Config Flow, Coordinator, Entities, Actions)** *(planned)*
4. **Phase 4: End-to-End Verification & HACS Release** *(planned)*

---

## Phase 1: Authentication & Token Lifecycle

### 1.1. Connection & Request Parameters

* **Base URL:** `https://omnis-mbpwr.primo.exlibrisgroup.com`
* **Login endpoint:** `POST /primaws/suprimaLogin?lang=pl`
* **Full URL:** `https://omnis-mbpwr.primo.exlibrisgroup.com/primaws/suprimaLogin?lang=pl`
* **Request format:** `multipart/form-data` (`aiohttp.FormData`)
* **MBP Wroclaw constants:**
  * `INSTITUTION = "48OMNIS_MBP"`
  * `VIEW = "48OMNIS_MBP:MBP"`
  * `AUTHENTICATION_PROFILE = "Alma"`
  * `TARGET_URL = "https://omnis-mbpwr.primo.exlibrisgroup.com/discovery/search?vid=48OMNIS_MBP:MBP"`

### 1.2. Form Payload (`POST`)

| Field | Value / Source | Notes |
| :--- | :--- | :--- |
| `authenticationProfile` | `"Alma"` | Fixed profile for MBP Wroclaw |
| `username` | Library card / UrbanCard / Nasz Wrocław ID | Provided by user in `ConfigFlow` |
| `password` | Patron password | Stored in `ConfigEntry.data` |
| `institution` | `"48OMNIS_MBP"` | Institution code |
| `view` | `"48OMNIS_MBP:MBP"` | View identifier |
| `targetUrl` | `"https://omnis-mbpwr.primo.exlibrisgroup.com/discovery/search?vid=48OMNIS_MBP:MBP"` | Target discovery view URL |

### 1.3. Response Format & `jwtData` Parsing Gotcha

A successful `200 OK` response returns:

```json
{
    "jwtData": "\"eyJraWQiOiJwcmltYVByaXZhdGVLZXktNDhPTU5JU19NQlAiLCJhbGciOiJFUzI1NiJ9.eyJpc3MiOiJQcmltYSIsImp0aSI6Ii4uLiJ9.<signature>\""
}
```

**Key implementation details:**
* `jwtData` is a **double-quoted JSON string** (contains literal leading and trailing `"` characters).
* The browser sends the **raw `jwtData` string including quotes** in the `Authorization` header:
  `Authorization: Bearer "eyJraWQi..."`
* The client preserves the raw value for the `Authorization` header while unwrapping the quotes (`json.loads` / `.strip('"')`) to decode the JWT payload locally.
* The token is an `ES256` JWS (`kid: primaPrivateKey-48OMNIS_MBP`, `iss: Prima`).

### 1.4. Token Lifecycle & Session Management

1. **Expiration parsing (`exp`):**
   * Decode the middle Base64URL segment of the unwrapped JWT (without verifying the signature) to extract `exp`.
2. **Preemptive & reactive refresh:**
   * Re-authenticate before calling private endpoints if no token is cached or `exp` is within `TOKEN_REFRESH_BUFFER_SECONDS` (`60s`).
   * On HTTP `401` / `403` during a private API call, invalidate the cached token, re-authenticate once, and retry the request.
3. **Session cookies:**
   * Reuse a single `aiohttp.ClientSession` so Primo VE cookies (`JSESSIONID`, `institute`, etc.) persist across requests.

### 1.5. Error Hierarchy

* `CannotConnectError` — network errors, timeouts, or `5xx` responses.
* `InvalidAuthError` — HTTP `401`/`403` on login or missing `jwtData` / rejected credentials.
* `InvalidResponseError` — invalid JSON or unexpected Primo VE response shape.
* `RenewLoanError` — loan renewal rejected by the library server.

---

## Phase 2: Active Loans & Renewal (Primo VE API)

### 2.1. Loans Request Parameters

* **Endpoint:** `GET /primaws/rest/priv/myaccount/loans`
* **Query parameters:**
  * `bulk`: page size (`50` in the integration; `10` in the browser)
  * `lang`: `"pl"`
  * `offset`: 1-based record offset (`1`, incremented by fetched record count when `showmore` contains `"Y"`)
  * `type`: `"active"`
* **Headers:**
  * `Accept: application/json, text/plain, */*`
  * `Authorization: Bearer <raw_jwtData>`
  * `Referer: https://omnis-mbpwr.primo.exlibrisgroup.com/discovery/account?vid=48OMNIS_MBP:MBP&section=loans&lang=pl`

### 2.2. Response Validation & Pagination

* Verify HTTP `200`, `status == "ok"`, and `reply-code == "0000"`.
* Handle missing `data.loans.loan` (0 active loans), single-dict normalization, and multi-page pagination via `data.loans.showmore` (`["Y"]` / `["N"]`, capped by `MAX_LOAN_PAGES = 20`).

### 2.3. Field Mapping (`data.loans.loan[]` → `LoanItem`)

#### A. Borrowed Item Identification
> Only **`loanid`** (mapped to `loan_id`) is retained as an identifier, because it maps 1:1 to `id` in the `renew_loans` endpoint. `year`, `itemid`, `mmsid`, `nzmmsid`, and `itembarcode` are omitted.

| Source Field | Sample Value | Target Field | Type / Parsing | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `loanid` | `"10367483870007662"` | `loan_id` | `str` | Primary unique loan identifier (used for renewal) |
| `title` | `"Radosna gromadka / ..."` | `title` | `str` | Item title |
| `author` | `"Cholewińska-Szkolik, Aniela"` | `author` | `str \| None` | Optional (e.g. omitted for some media/games) |
| `description` | `"1"` | `volume` | `str \| None` | Optional volume/part |

#### B. Library Branch
| Source Field | Sample Value | Target Field | Type / Parsing | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `mainlocationname` | `"05 - Namysłowska"` | `library_name` | `str` | Fallback to `secondarylocationname` or `"Unknown"` |
| `mainlocationcode` | `"05"` | `library_code` | `str \| None` | Branch code |
| `secondarylocationname` | `"05 - Namysłowska"` | `sub_location` | `str \| None` | Stored only if different from `library_name` |

#### C. Due Date (Date-Only in `Europe/Warsaw`)
> Because library due time is always end of day (`duehour = "2359"`), only calendar `date` values are stored.

| Source Field | Sample Value | Target Field | Type / Parsing | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `duedate` | `"20261214"` | `due_date` | `date` (`YYYYMMDD`) | Return due date |
| *(computed)* | *(delta vs today)* | `days_remaining` | `int` | `(due_date - today_warsaw).days` (`< 0` = overdue) |
| *(computed)* | `false` | `is_overdue` | `bool` | `days_remaining < 0` |
| `loandate` | `"20261114"` | `loan_date` | `date \| None` (`YYYYMMDD`) | Checkout date |
| `itemcategoryname` | `"Na 30 dni"` | `loan_period` | `str \| None` | Loan category |
| `loanstatus` | `"Zwykłe"` | `loan_status` | `str \| None` | Loan status |
| `alerts` | `[]` | `alerts` | `tuple[str, ...]` | Per-loan alerts |

#### D. Renewal Eligibility
| Source Field | Sample Value | Target Field | Type / Parsing | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `renew` | `"Y"` | `renewable` | `bool` (`val == "Y"`) | Whether renewal is allowed |
| `maxrenewdate` | `"20270114"` | `max_renew_date` | `date \| None` (`YYYYMMDD`) | Maximum renewal boundary date |

### 2.4. Loan Renewal (`renew_loans`)

* **Endpoint:** `POST /primaws/rest/priv/myaccount/renew_loans?lang=pl`
* **Headers:** `Accept: application/json, text/plain, */*`, `Authorization: Bearer <raw_jwtData>`, `Referer: ...`
* **JSON payload:** `{"id": "<loan_id>"}` (matching `loanid`).
* **HA integration behavior:** triggers `async_request_refresh()` on the owning coordinator after success.

---

## Phase 3: Home Assistant Integration Architecture *(Planned)*

### 3.1. Repository Layout (Managed with `uv`)

```text
.
├── pyproject.toml                     # uv & pytest configuration
├── README.md                          # Main documentation (English)
├── README.pl.md                       # Polish documentation
├── IMPLEMENTATION_PLAN.md
├── hacs.json
├── scripts/
│   └── test_login.py                  # Standalone CLI verification script
├── custom_components/
│   └── mbp_wroclaw/
│       ├── __init__.py                # ConfigEntry setup, coordinator & renew_loan service
│       ├── manifest.json              # Home Assistant integration manifest
│       ├── const.py                   # URLs, timeouts, configuration constants
│       ├── api.py                     # Async Primo VE client (Phases 1 & 2)
│       ├── coordinator.py             # DataUpdateCoordinator (polling every 4 hours)
│       ├── config_flow.py             # UI configuration (multi-account + reauth flow)
│       ├── diagnostics.py             # Diagnostics with async_redact_data
│       ├── sensor.py                  # Loan count (with list attribute) & earliest due date sensors
│       ├── calendar.py                # Due-date calendar entity
│       ├── services.yaml              # UI service schema for mbp_wroclaw.renew_loan
│       └── translations/
│           ├── en.json
│           └── pl.json
└── tests/
    └── test_api.py                    # Unit tests
```

### 3.2. Multi-Account Support
* Each library card is added as its own `ConfigEntry` via the HA UI with an optional friendly account label (e.g., `"Tomek Card"`), normalized `username` as `unique_id` (prevents duplicates), and `password`.
* Each `ConfigEntry` gets an isolated `MbpWroclawApiClient`, `DataUpdateCoordinator`, and `DeviceInfo`.

### 3.3. Password Storage & Security in Home Assistant
* Because Primo VE issues short-lived JWTs without an OAuth2 refresh token, `username` and `password` are stored in `ConfigEntry.data` (standard HA `.storage/core.config_entries`).
* Passwords are never logged, placed in exception messages, `ConfigEntry.title`, or entity attributes, and are redacted in `diagnostics.py` via `async_redact_data`.
* `InvalidAuthError` during polling raises `ConfigEntryAuthFailed`, immediately halting polling to avoid account lockouts and triggering HA's UI `reauth` flow.

### 3.4. Entities & Actions
* **`calendar.<account>_returns`** (`CalendarEntity`) — all-day events on `due_date` with book title + branch summary and loan details in the description.
* **`sensor.<account>_loans`** (`SensorEntity`, `MEASUREMENT`) — active loan count in `state`; full sorted list of loans (`loans`), `overdue_count`, and `renewable_count` in `extra_state_attributes` (HA states have a 255-character limit).
* **`sensor.<account>_earliest_due_date`** (`SensorEntity`, `SensorDeviceClass.DATE`) — earliest `due_date` (`None` when no active loans), with `days_remaining`, `title`, `library`, `renewable`, and `loan_id` in attributes.
* **`mbp_wroclaw.renew_loan` action** — accepts `loan_id` (and optional `config_entry_id`; auto-locates the owning account across coordinators when omitted) and refreshes coordinator state upon renewal.

---

## Phase 4: Verification & Release *(Planned)*

1. Run unit tests via `uv run pytest` / `uv run python -m unittest discover -s tests -v`.
2. Verify live login, loans retrieval, and renewal using `uv run python scripts/test_login.py`.
3. Add Home Assistant component tests (`config_flow`, `coordinator`, `sensor`, `calendar`, `renew_loan` service).
4. Validate in a live Home Assistant instance and publish with `hacs.json`.
