# MBP Wrocław — Home Assistant Integration & Primo VE Client

[Polska wersja (PL)](README.pl.md)

Home Assistant custom integration (HACS-compatible, in progress) and async Python client for checking active book loans, branch locations, due dates, and renewing loans at the **Tadeusz Różewicz Municipal Public Library in Wrocław (MBP Wrocław)** via **Ex Libris Primo VE** (`omnis-mbpwr.primo.exlibrisgroup.com`).

---

## Project Status

| Phase | Scope | Status |
| :--- | :--- | :--- |
| **Phase 1** | Primo VE authentication (`suprimaLogin`), JWT lifecycle, error handling | Implemented |
| **Phase 2** | Active loans retrieval (`myaccount/loans`), pagination, field mapping, loan renewal (`myaccount/renew_loans`) | Implemented |
| **Phase 3** | Home Assistant integration (`ConfigFlow`, multi-account, `calendar`, `sensor`, `renew_loan` action) | Planned |
| **Phase 4** | Live HA verification & HACS packaging | Planned |

See [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) for the full technical design.

---

## Installation (HACS)

1. In HACS, open **Integrations → ⋮ → Custom repositories**.
2. Add the repository URL `https://github.com/tomekoleksy/mbp-wroclaw-ha` with category **Integration**.
3. Find **MBP Wrocław Library** in HACS, download it, and restart Home Assistant.

## Configuration

1. Go to **Settings → Devices & services → Add integration** and search for **MBP Wrocław Library**.
2. Enter your library card number and password. The credentials are verified with a login to the library system.
3. On the next step, set:
   * **Polling interval** — how often the library is queried, in minutes (minimum 60, default 240).
   * **Limit polling to a time window** (optional) — start and end time, e.g. 07:00–23:00. The window may cross midnight. If disabled, the library is queried around the clock.
4. To change these settings later, open the integration entry and select **Configure**.
5. To add another library card, repeat the steps above. Each card is a separate entry with its own device and connection.

---

## Development Setup (`uv`)

This project is managed with [`uv`](https://docs.astral.sh/uv/).

### 1. Install dependencies

```bash
uv sync
```

### 2. Run unit tests

With `pytest` (installed via `uv sync`):

```bash
uv run pytest -v
```

Or using the standard library `unittest` runner (also works offline without `pytest`):

```bash
uv run python -m unittest discover -s tests -v
```

### 3. Test against a live MBP Wrocław account

Use [scripts/test_login.py](scripts/test_login.py) to verify authentication, loan parsing, and optional renewal with your real library card:

```bash
uv run python scripts/test_login.py
```

Non-interactive usage and flags:

```bash
# Pass credentials via environment variables
MBP_USERNAME="your_card_number" MBP_PASSWORD="your_password" uv run python scripts/test_login.py

# Output structured JSON
uv run python scripts/test_login.py --username "your_card_number" --json

# Renew a specific loan by its loan_id
uv run python scripts/test_login.py --username "your_card_number" --renew "10367483870007662"
```

---

## API Overview & Data Mapping

The async client in [custom_components/mbp_wroclaw/api.py](custom_components/mbp_wroclaw/api.py) (`MbpWroclawApiClient`) handles:

1. **Authentication (`POST /primaws/suprimaLogin?lang=pl`)**
   * Sends `multipart/form-data` (`authenticationProfile=Alma`, `institution=48OMNIS_MBP`, `view=48OMNIS_MBP:MBP`).
   * Parses `jwtData` (double-quoted JSON string), preserves the raw token format for `Authorization: Bearer ...`, and decodes the JWT `exp` claim for preemptive re-authentication and reactive retry on `401`/`403`.
2. **Active Loans (`GET /primaws/rest/priv/myaccount/loans`)**
   * Fetches all active loans across pages (`showmore`) and maps each record into a `LoanItem`:
     * `loan_id` (from `loanid` — the sole retained identifier, mapped 1:1 to `renew_loans`),
     * `title`, `author`, `volume` (`description`),
     * `library_name` (`mainlocationname`), `library_code` (`mainlocationcode`), `sub_location`,
     * `due_date` (`YYYYMMDD` in `Europe/Warsaw`, date-only), `days_remaining`, `is_overdue`, `loan_date`,
     * `renewable` (`renew == "Y"`), `max_renew_date`, `loan_period`, `loan_status`, `alerts`.
3. **Loan Renewal (`POST /primaws/rest/priv/myaccount/renew_loans?lang=pl`)**
   * Sends `{"id": "<loan_id>"}` and raises `RenewLoanError` if the library server rejects the renewal.

---

## Planned Home Assistant Integration (Phase 3)

* **UI Configuration (`ConfigFlow`) & Multi-Account Support:** Add one or more library cards from the Home Assistant UI, each with an isolated coordinator and device.
* **Entities per account:**
  * `calendar.<account>_returns` — all-day calendar events on each item's `due_date` with title and branch.
  * `sensor.<account>_loans` — active loan count as state, with the sorted `loans` list (including branch, due date, days remaining, and renewal eligibility) in `extra_state_attributes`.
  * `sensor.<account>_earliest_due_date` (`device_class: date`) — soonest return due date.
* **Action:** `mbp_wroclaw.renew_loan` accepting `loan_id` (and optional `config_entry_id`) to renew a loan and refresh entity state.
* **Credential Security:** Credentials are stored in `ConfigEntry.data`, redacted in diagnostics (`async_redact_data`), never logged or exposed in attributes, and invalid credentials trigger `ConfigEntryAuthFailed` (`reauth` flow) to prevent repeated failed logins.

---

## Repository Structure

```text
.
├── pyproject.toml
├── README.md
├── README.pl.md
├── IMPLEMENTATION_PLAN.md
├── custom_components/
│   └── mbp_wroclaw/
│       ├── __init__.py
│       ├── api.py
│       └── const.py
├── scripts/
│   └── test_login.py
└── tests/
    └── test_api.py
```
