# Plan: zgodność z wymaganiami Home Assistant + refaktoryzacja `api.py`

Uzupełnia Phase 3/4 z `IMPLEMENTATION_PLAN.md`. Kolejność kroków jest celowa: najpierw refaktoryzacja (stabilne importy), potem warstwa HA.

## Założenia

- Domena: `mbp_wroclaw`. Dystrybucja: HACS (custom integration).
- `iot_class: cloud_polling`, `integration_type: service`.
- Dane logowania w `ConfigEntry.data` (`username`, `password`); `unique_id` = numer karty (lowercase, trim).
- Odpytywanie konfigurowalne **w config flow i options flow**: interwał (min. 60 min, domyślnie 4 h) oraz okno czasowe (od–do, np. 07:00–23:00; okno może przechodzić przez północ; można je wyłączyć = całą dobę).
- **Wiele kart:** każda karta = osobny config entry (`unique_id` = numer karty), osobne urządzenie, osobny klient API i **osobna sesja HTTP** (patrz Krok 3).
- **Hasło nigdy nie trafia do logów** (reguły w Kroku 10).
- Środowisko dev: Python ≥ 3.13 (zgodnie z aktualnym HA), `homeassistant` jako dev-dependency do testów.

---

## Krok 0 — Środowisko

1. `pyproject.toml`: `requires-python = ">=3.13"`; w grupie `dev` dodać `homeassistant`, `pytest-homeassistant-custom-component`, `pytest-asyncio`, `ruff`.
2. Odtworzyć `.venv` na Pythonie 3.13 (`uv venv --python 3.13 && uv sync`).
3. Uruchomić istniejące testy (`tests/test_api.py`) jako punkt odniesienia przed zmianami.

## Krok 1 — Rozbicie `api.py` (bez zmiany zachowania)

Docelowy układ (`custom_components/mbp_wroclaw/`):

| Plik | Zawartość |
|---|---|
| `exceptions.py` | `MbpWroclawError`, `CannotConnectError`, `InvalidAuthError`, `InvalidResponseError`, `RenewLoanError` |
| `models.py` | `LoanItem` (+ `to_dict`) |
| `jwt_utils.py` | `normalize_jwt_token`, `decode_jwt_expiration` |
| `parsing.py` | `today_warsaw`, `_clean_optional_str`, `_parse_yyyymmdd`, `_normalize_alerts`, `parse_loan`, `extract_reply_error` (upublicznić, bez `_`) |
| `api.py` | wyłącznie `MbpWroclawApiClient`; re-eksport wyjątków, `LoanItem`, `parse_loan`, `normalize_jwt_token`, `decode_jwt_expiration` (`__all__`) dla zgodności wstecznej |

Zasady:
- Przenosić kod 1:1, bez zmian logiki.
- Brak cyklicznych importów: `exceptions` ← `parsing`/`jwt_utils` ← `api`; `models` bez zależności od `api`.
- Zaktualizować `tests/test_api.py` i `scripts/test_login.py` (importy z nowych modułów lub przez re-eksport). Opcjonalnie rozbić testy na `test_parsing.py`, `test_jwt_utils.py`, `test_api.py`.

**Kryterium ukończenia:** wszystkie istniejące testy zielone bez zmian asercji.

## Krok 2 — Pliki obowiązkowe i metadane

1. `manifest.json`:
   ```json
   {
     "domain": "mbp_wroclaw",
     "name": "MBP Wrocław Library",
     "version": "0.1.0",
     "documentation": "<URL repo>",
     "issue_tracker": "<URL repo>/issues",
     "codeowners": ["@<github-login>"],
     "config_flow": true,
     "iot_class": "cloud_polling",
     "integration_type": "service",
     "requirements": []
   }
   ```
   (klucze posortowane: `domain`, `name`, potem alfabetycznie — wymóg hassfest).
2. `hacs.json` w korzeniu repo: `{"name": "MBP Wrocław Library", "homeassistant": "<min. wersja>"}`.
3. Opcjonalnie `brand/icon.png` (i `logo.png`).
4. Dopisać w README (EN/PL) instalację przez HACS i konfigurację.

## Krok 3 — Koordynator i setup

1. `coordinator.py`: `MbpWroclawCoordinator(DataUpdateCoordinator[list[LoanItem]])`
   - `update_interval` z konfiguracji wpisu (domyślnie `DEFAULT_SCAN_INTERVAL_HOURS`).
   - **Okno czasowe:** w `_async_update_data`, jeśli bieżąca godzina (`dt_util.now()`, strefa HA) jest poza oknem i nie jest to pierwsze odświeżenie ani odświeżenie wymuszone (po akcji renew / ręczne), zwracamy poprzednie `self.data` bez zapytania do serwera. Obsługa okna przez północ (`start > end`).
   - Aby dane odświeżyły się zaraz po otwarciu okna (a nie dopiero przy kolejnym ticku), zarejestrować `async_track_time_change` na godzinie `start` wywołujące `async_request_refresh()` (sprzątane przez `entry.async_on_unload`).
   - `_async_update_data`: `InvalidAuthError` → `ConfigEntryAuthFailed`; `CannotConnectError`/`InvalidResponseError` → `UpdateFailed`.
   - Pola pochodne: liczba wypożyczeń, najbliższy termin, liczba przeterminowanych.
2. `__init__.py`:
   - `type MbpWroclawConfigEntry = ConfigEntry[MbpWroclawCoordinator]`; dane w `entry.runtime_data`.
   - `async_setup_entry`: klient z **`async_create_clientsession(hass)`** (własny cookie jar na wpis — współdzielona sesja `async_get_clientsession` mieszałaby ciasteczka `JSESSIONID` różnych kart), `async_config_entry_first_refresh()`, `async_forward_entry_setups(entry, PLATFORMS)`, `entry.async_on_unload(entry.add_update_listener(...))` dla options.
   - `async_unload_entry`: `async_unload_platforms`.
   - `async_setup(hass, config)`: rejestracja akcji (Krok 6) — akcje rejestrujemy tu, nie w `async_setup_entry`.
   - `CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)`.
3. `const.py`: dodać `CONF_USERNAME`/`CONF_PASSWORD` (stałe HA), `CONF_SCAN_INTERVAL_MINUTES`, `CONF_WINDOW_ENABLED`, `CONF_WINDOW_START`, `CONF_WINDOW_END`, `PLATFORMS`.

## Krok 4 — Config flow

`config_flow.py`:
- `async_step_user`: formularz (karta, hasło — `TextSelector(type=PASSWORD)`) → `async_login` na tymczasowej sesji; mapowanie błędów: `CannotConnectError` → `cannot_connect`, `InvalidAuthError` → `invalid_auth`, inne → `unknown`.
- `await self.async_set_unique_id(username.lower())` + `self._abort_if_unique_id_configured()`.
- `async_step_reauth` / `async_step_reauth_confirm`: aktualizacja hasła przez `async_update_reload_and_abort`.
- `async_step_settings` (drugi krok po poprawnym logowaniu): interwał (`NumberSelector`, minuty, min. 60), przełącznik „ogranicz do przedziału godzin”, `TimeSelector` od/do. Walidacja: `start != end`; interwał ≥ 60 min.
- (opcjonalnie) `async_step_reconfigure`.
- `OptionsFlow` (`OptionsFlowWithReload`): te same pola co `async_step_settings` (ten sam schemat współdzielony przez helper).

## Krok 5 — Encje

- `entity.py`: bazowa `MbpWroclawEntity(CoordinatorEntity)` z `_attr_has_entity_name = True`, `DeviceInfo` (identyfikator = `entry.entry_id` lub karta, producent/nazwa biblioteki, `entry_type=SERVICE`).
- `sensor.py` (z `translation_key`, `unique_id = f"{entry_id}_{key}"`):
  - `active_loans` — liczba wypożyczeń, **bez atrybutu z listą** — lista wypożyczeń żyje wyłącznie w kalendarzu.
  - `next_due_date` — `SensorDeviceClass.DATE`.
  - `days_to_next_due` — jednostka dni.
  - `overdue_loans` — liczba przeterminowanych.
- `binary_sensor.py`: `has_overdue` (`BinarySensorDeviceClass.PROBLEM`).
- `calendar.py` (**w zakresie**): `MbpWroclawCalendar(CalendarEntity)`, jedno wydarzenie całodniowe na wypożyczenie.
  - `start = due_date`, `end = due_date + 1 dzień` (koniec wyłączny), `uid = loan_id`, `summary = „Zwrot: {title}”`, `description` = autor, biblioteka, czy można prolongować, `max_renew_date`.
  - Przeterminowane: `start = due_date`, `end = dziś + 1`, żeby były widoczne i liczyły się jako „bieżące”.
  - `async_get_events(hass, start_date, end_date)` filtruje dane z koordynatora (bez zapytań do API); `event` zwraca bieżące/najbliższe.
  - Dane z koordynatora, brak własnego odpytywania; okno czasowe dotyczy go automatycznie.
- (opcjonalnie) `button.py`/encje per wypożyczenie — odroczone; wystarczy akcja z Kroku 6.

## Krok 6 — Akcja `renew_loan`

- `services.yaml`: `renew_loan` z polem `loan_id` (i selektorem wyboru encji/konfiguracji, jeśli wiele kont: `config_entry` selector).
- `services.py`: schemat `vol`, wywołanie `client.async_renew_loan`, potem `coordinator.async_request_refresh()`.
- Błędy: `RenewLoanError` → `HomeAssistantError`; zły argument → `ServiceValidationError` (z `translation_key`).
- Opcjonalnie akcja `renew_all` (tylko `renewable=True`).

## Krok 7 — Tłumaczenia

- `strings.json` + `translations/en.json` + `translations/pl.json`: kroki config flow, błędy (`cannot_connect`, `invalid_auth`, `unknown`), abort (`already_configured`, `reauth_successful`), options, nazwy encji (`entity.sensor.*`), `services`, `exceptions`.

## Krok 8 — Testy

Z `pytest-homeassistant-custom-component` (`tests/conftest.py` z `enable_custom_integrations`), mock klienta API:
- `test_coordinator.py`: poza oknem brak zapytań, pierwsze/wymuszone odświeżenie ignoruje okno, okno przez północ.
- `test_config_flow.py`: sukces, `cannot_connect`, `invalid_auth`, duplikat, druga karta jako osobny wpis, walidacja interwału/okna, reauth, options.
- `test_init.py`: setup/unload, `ConfigEntryNotReady` przy awarii sieci, reauth przy `InvalidAuthError`.
- `test_sensor.py` / `test_binary_sensor.py`: wartości stanów dla fixture'ów z 0, 1 i wielu wypożyczeń, przeterminowane.
- `test_services.py`: sukces, `RenewLoanError`, nieprawidłowy `loan_id`.
- Zachować dotychczasowe testy API/parsowania.

## Krok 9 — Walidacja i wydanie (po Kroku 10)

1. `ruff check` + `ruff format`.
2. hassfest (`home-assistant/actions/hassfest`) i HACS validation (`hacs/action`) jako workflowy GitHub Actions w `.github/workflows/`.
3. Test ręczny w działającej instancji HA: dodanie integracji, błędne hasło, reauth, odnowienie wypożyczenia, restart HA.
4. Tag release `v0.1.0` (zgodny z `manifest.json`/`hacs.json`), GitHub Release.

---

## Krok 10 — Niedopuszczanie hasła (i tokenu) do logów

Reguły (egzekwowane testami i review):
1. Nigdy nie logować: `password`, formularza logowania, nagłówka `Authorization`, surowego/rozpakowanego JWT, `entry.data`.
2. Logować tylko: kody statusów HTTP, nazwę endpointu, `exp` tokenu, numer karty co najwyżej zamaskowany (np. `***1234`).
3. `InvalidResponseError` zawiera fragment treści odpowiedzi (`text_preview`) — nie zawiera danych wysłanych przez nas; ograniczyć do 200 znaków (już jest) i nie dołączać do logów na poziomie ≥ INFO.
4. Przy wyjątkach używać `raise ... from err` bez interpolowania `err` z danymi żądania; nie używać `_LOGGER.exception` w miejscach, gdzie w traceback mogłyby trafić argumenty z hasłem.
5. Config flow: `TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))`; nie zwracać hasła w `description_placeholders`/`errors`.
6. `diagnostics.py`: `async_redact_data(entry.data, {CONF_PASSWORD, CONF_USERNAME})`.
7. `scripts/test_login.py`: nie drukować hasła/tokenu; hasło z env/`getpass`.
8. Testy: `caplog` na poziomie DEBUG podczas logowania, odnowienia i błędów — assert, że hasło i token nie występują w `caplog.text`.
9. Przegląd `grep -rn "_LOGGER\|print(" custom_components scripts` przed wydaniem.

## Ryzyka / decyzje do podjęcia

- **Lista wypożyczeń** — wyłącznie w encji kalendarza (bez atrybutów, brak limitu 16 KB i brak obciążenia recordera). Kalendarz nie przechowuje historii oddanych książek — świadomie zaakceptowane.
- **Częstotliwość odpytywania** — nie schodzić poniżej 1 h (obciążenie serwera biblioteki, ryzyko blokady konta).
- **Wiele kart** — wspierane; osobna sesja HTTP na wpis, akcje wymagają `config_entry` (selektor), nazwy urządzeń zawierają końcówkę numeru karty.
- **Bezpieczeństwo** — patrz Krok 10.
- **Zgodność wsteczna importów** po rozbiciu `api.py` — utrzymywana przez re-eksporty.
