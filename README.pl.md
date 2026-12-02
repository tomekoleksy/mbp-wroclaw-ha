# MBP Wrocław — Integracja Home Assistant i klient Primo VE

[English version (EN)](README.md)

Niestandardowa integracja do Home Assistanta (w budowie, docelowo pod HACS) oraz asynchroniczny klient Pythona do sprawdzania aktywnych wypożyczeń, oddziału biblioteki, terminów zwrotu i przedłużania wypożyczeń w **Miejskiej Bibliotece Publicznej im. Tadeusza Różewicza we Wrocławiu (MBP Wrocław)** przez system **Ex Libris Primo VE** (`omnis-mbpwr.primo.exlibrisgroup.com`).

---

## Status projektu

| Faza | Zakres | Status |
| :--- | :--- | :--- |
| **Faza 1** | Logowanie do Primo VE (`suprimaLogin`), cykl życia JWT, obsługa błędów | Zaimplementowano |
| **Faza 2** | Pobieranie wypożyczeń (`myaccount/loans`), paginacja, mapowanie pól, przedłużanie (`myaccount/renew_loans`) | Zaimplementowano |
| **Faza 3** | Integracja Home Assistant (`ConfigFlow`, wiele kont, `calendar`, `sensor`, akcja `renew_loan`) | Planowane |
| **Faza 4** | Testy w żywym Home Assistantcie i publikacja pod HACS | Planowane |

Szczegóły techniczne znajdują się w [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).

---

## Instalacja (HACS)

1. W HACS otwórz **Integracje → ⋮ → Niestandardowe repozytoria**.
2. Dodaj adres repozytorium `https://github.com/tomekoleksy/mbp-wroclaw-ha` z kategorią **Integration** (integracja).
3. Znajdź **MBP Wrocław Library** w HACS, pobierz ją i zrestartuj Home Assistanta.

## Konfiguracja

1. Przejdź do **Ustawienia → Urządzenia i usługi → Dodaj integrację** i wyszukaj **MBP Wrocław Library**.
2. Podaj numer karty bibliotecznej i hasło. Dane są sprawdzane logowaniem do systemu biblioteki.
3. W kolejnym kroku ustaw:
   * **Interwał odpytywania** — co ile minut biblioteka ma być odpytywana (minimum 60, domyślnie 240).
   * **Ograniczenie odpytywania do przedziału godzin** (opcjonalnie) — godzina od i do, np. 07:00–23:00. Przedział może przechodzić przez północ. Po wyłączeniu biblioteka jest odpytywana całą dobę.
4. Aby później zmienić te ustawienia, otwórz wpis integracji i wybierz **Konfiguruj**.
5. Aby dodać kolejną kartę biblioteczną, powtórz powyższe kroki. Każda karta to osobny wpis z własnym urządzeniem i połączeniem.

---

## Środowisko deweloperskie (`uv`)

Projekt korzysta z menedżera [`uv`](https://docs.astral.sh/uv/).

### 1. Instalacja zależności

```bash
uv sync
```

### 2. Uruchomienie testów jednostkowych

Za pomocą `pytest` (po `uv sync`):

```bash
uv run pytest -v
```

Lub przy użyciu wbudowanego w Pythona `unittest`:

```bash
uv run python -m unittest discover -s tests -v
```

### 3. Test na prawdziwym koncie MBP Wrocław

Skrypt [scripts/test_login.py](scripts/test_login.py) pozwala sprawdzić logowanie, pobieranie listy wypożyczeń oraz opcjonalne przedłużenie pozycji na prawdziwej karcie bibliotecznej:

```bash
uv run python scripts/test_login.py
```

Dodatkowe opcje uruchomienia:

```bash
# Przekazanie danych logowania przez zmienne środowiskowe
MBP_USERNAME="numer_karty" MBP_PASSWORD="haslo" uv run python scripts/test_login.py

# Wyjście w formacie JSON
uv run python scripts/test_login.py --username "numer_karty" --json

# Przedłużenie wybranego wypożyczenia po loan_id
uv run python scripts/test_login.py --username "numer_karty" --renew "10367483870007662"
```

---

## Przegląd API i mapowania danych

Asynchroniczny klient w [custom_components/mbp_wroclaw/api.py](custom_components/mbp_wroclaw/api.py) (`MbpWroclawApiClient`) realizuje:

1. **Logowanie (`POST /primaws/suprimaLogin?lang=pl`)**
   * Wysyła `multipart/form-data` (`authenticationProfile=Alma`, `institution=48OMNIS_MBP`, `view=48OMNIS_MBP:MBP`).
   * Parsuje `jwtData` (podwójnie zacytowany string JSON), zachowuje surową wartość dla nagłówka `Authorization: Bearer ...` i dekoduje `exp` z JWT do wyprzedzającego odświeżania oraz ponowienia po `401`/`403`.
2. **Aktywne wypożyczenia (`GET /primaws/rest/priv/myaccount/loans`)**
   * Pobiera wszystkie strony (`showmore`) i mapuje każdą pozycję na `LoanItem`:
     * `loan_id` (z `loanid` — jedyny zachowywany identyfikator, używany 1:1 w `renew_loans`),
     * `title`, `author`, `volume` (`description`),
     * `library_name` (`mainlocationname`), `library_code` (`mainlocationcode`), `sub_location`,
     * `due_date` (`YYYYMMDD` w strefie `Europe/Warsaw`, sama data), `days_remaining`, `is_overdue`, `loan_date`,
     * `renewable` (`renew == "Y"`), `max_renew_date`, `loan_period`, `loan_status`, `alerts`.
3. **Przedłużenie wypożyczenia (`POST /primaws/rest/priv/myaccount/renew_loans?lang=pl`)**
   * Wysyła `{"id": "<loan_id>"}` i zgłasza `RenewLoanError`, jeśli serwer odrzuci przedłużenie.

---

## Planowana integracja Home Assistant (Faza 3)

* **Konfiguracja przez UI (`ConfigFlow`) i wiele kont:** możliwość dodania kilku kart bibliotecznych jako osobnych wpisów z izolowanym koordynatorem i urządzeniem.
* **Encje dla każdego konta:**
  * `calendar.<konto>_returns` — kalendarz całodniowych wydarzeń z tytułem książki i oddziałem w dniu zwrotu.
  * `sensor.<konto>_loans` — liczba aktualnych wypożyczeń w stanie sensora oraz posortowana lista `loans` (z oddziałem, datą zwrotu, pozostałymi dniami i możliwością przedłużenia) w `extra_state_attributes`.
  * `sensor.<konto>_earliest_due_date` (`device_class: date`) — najszybsza data zwrotu.
* **Akcja:** `mbp_wroclaw.renew_loan` przyjmująca `loan_id` (i opcjonalnie `config_entry_id`) do przedłużenia wypożyczenia oraz odświeżenia danych.
* **Bezpieczeństwo hasła:** dane logowania są przechowywane standardowo w `ConfigEntry.data`, maskowane w diagnostyce (`async_redact_data`), nigdy nie trafiają do logów ani atrybutów encji, a błędne hasło uruchamia `ConfigEntryAuthFailed` (przepływ `reauth`), wstrzymując dalsze próby logowania.

---

## Struktura repozytorium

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
