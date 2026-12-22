# MBP Wrocław — Home Assistant Integration & Primo VE Client

[Polska wersja (PL)](README.pl.md)

Home Assistant custom integration (HACS-compatible) and async Python client for monitoring active book loans, branch locations, return dates, overdue items, and renewing loans at the **Tadeusz Różewicz Municipal Public Library in Wrocław (MBP Wrocław)** via **Ex Libris Primo VE** (`omnis-mbpwr.primo.exlibrisgroup.com`).

---

## Installation in Home Assistant

### Option A: HACS (Custom Repository)

1. Open **HACS → Integrations** in Home Assistant.
2. Open the top-right menu (`⋮`) → **Custom repositories**.
3. Add the repository URL and select category **Integration**.
4. Install **MBP Wrocław Library** and restart Home Assistant.

### Option B: Manual Installation

1. Copy `custom_components/mbp_wroclaw` into `<your-ha-config>/custom_components/mbp_wroclaw`.
2. Restart Home Assistant.

### Configuration

1. Go to **Settings → Devices & services → Add integration** and search for **MBP Wrocław Library**.
2. Enter your library card / UrbanCard number and password (multi-card setups are supported by adding multiple entries; each card gets its own isolated HTTP session and device).
3. Configure polling settings (minimum interval 60 minutes, default 240 minutes / 4 hours, plus an optional active time window such as `07:00–23:00` that also supports overnight windows). Settings can be changed later via **Configure** (`OptionsFlow`).

---

## Exposed Entities & Actions

Each configured card exposes its own device (`Karta ***1234`) and entities:

* **`calendar`** (`loans`): all-day return events on each item's `due_date` (`uid` = `loan_id`, `summary` = `Zwrot: <title>`, description with author, branch, and renewal status; overdue loans remain stretched through today).
* **`sensor`** (`active_loans`): total number of active loans (the loan list lives exclusively in the calendar entity, avoiding Home Assistant state/attribute size limits).
* **`sensor`** (`next_due_date`, `device_class: date`): earliest upcoming (non-overdue) return date.
* **`sensor`** (`days_to_next_due`, unit `d`): days remaining until `next_due_date` (`0` = due today).
* **`sensor`** (`overdue_loans`): number of overdue loans.
* **`binary_sensor`** (`has_overdue`, `device_class: problem`): `on` when at least one loan is overdue.

### Service Actions

* **`mbp_wroclaw.renew_loan`**: renews one renewable loan (`config_entry` + `loan_id`, as returned by `get_loans`) and immediately forces a refresh.
* **`mbp_wroclaw.get_loans`**: returns the active loans of the selected `config_entry` as response data (`loans`: list with `loan_id`, `title`, `due_date`, `days_remaining`, `is_overdue`, `renewable`, `max_renew_date` — the last day a renewal is possible — and more). Served from the last refresh, no extra library request. Call it with `response_variable` in a script/automation.
* **`mbp_wroclaw.renew_all`**: renews all renewable loans of the selected `config_entry`, continuing across per-item failures and forcing a refresh if at least one loan was renewed.

---

## Security & Password Storage

* Credentials are stored in Home Assistant's standard `ConfigEntry.data` (`.storage/core.config_entries`), never logged, never placed in form errors/placeholders/attributes, and redacted in diagnostics (`async_redact_data` on `username` and `password`).
* Rejected credentials raise `ConfigEntryAuthFailed`, halting polling to avoid account lockouts and triggering Home Assistant's UI re-authentication flow.

---

## Development Setup (`uv`)

This project targets **Python 3.13+** and is managed with [`uv`](https://docs.astral.sh/uv/).

### 1. Install dependencies

```bash
uv sync
```

### 2. Run linter & tests

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -v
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

## Repository Structure

```text
.
├── pyproject.toml
├── hacs.json
├── README.md
├── README.pl.md
├── IMPLEMENTATION_PLAN.md
├── HA_COMPLIANCE_PLAN.md
├── .github/workflows/
│   ├── ci.yml
│   └── validate.yml
├── custom_components/
│   └── mbp_wroclaw/
│       ├── __init__.py
│       ├── api.py
│       ├── binary_sensor.py
│       ├── calendar.py
│       ├── config_flow.py
│       ├── const.py
│       ├── coordinator.py
│       ├── diagnostics.py
│       ├── entity.py
│       ├── exceptions.py
│       ├── jwt_utils.py
│       ├── manifest.json
│       ├── models.py
│       ├── parsing.py
│       ├── sensor.py
│       ├── services.py
│       ├── services.yaml
│       ├── strings.json
│       ├── brand/
│       └── translations/
├── scripts/
│   └── test_login.py
└── tests/
```
