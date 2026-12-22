# MBP Wrocław — Integracja Home Assistant i klient Primo VE

[English version (EN)](README.md)

Niestandardowa integracja do Home Assistanta (gotowa pod HACS) oraz asynchroniczny klient Pythona do sprawdzania aktywnych wypożyczeń, oddziału biblioteki, terminów zwrotu, pozycji przeterminowanych i przedłużania wypożyczeń w **Miejskiej Bibliotece Publicznej im. Tadeusza Różewicza we Wrocławiu (MBP Wrocław)** przez system **Ex Libris Primo VE** (`omnis-mbpwr.primo.exlibrisgroup.com`).

---

## Instalacja w Home Assistant

### Opcja A: HACS (niestandardowe repozytorium)

1. Otwórz **HACS → Integracje** w Home Assistantcie.
2. W menu w prawym górnym rogu (`⋮`) wybierz **Niestandardowe repozytoria**.
3. Dodaj URL repozytorium i wybierz kategorię **Integracja**.
4. Zainstaluj **MBP Wrocław Library** i zrestartuj Home Assistanta.

### Opcja B: Instalacja ręczna

1. Skopiuj katalog `custom_components/mbp_wroclaw` do `<konfiguracja-ha>/custom_components/mbp_wroclaw`.
2. Zrestartuj Home Assistanta.

### Konfiguracja

1. Przejdź do **Ustawienia → Urządzenia oraz usługi → Dodaj integrację** i wyszukaj **MBP Wrocław Library**.
2. Podaj numer karty bibliotecznej / UrbanCard oraz hasło (możesz dodać wiele kart jako osobne wpisy — każda karta ma własną, izolowaną sesję HTTP i osobne urządzenie).
3. Ustaw interwał odpytywania (minimum 60 minut, domyślnie 240 minut / 4 godziny) oraz opcjonalne okno godzinowe (np. `07:00–23:00`, z obsługą przejścia przez północ). Ustawienia można zmieniać później przez **Konfiguruj** (`OptionsFlow`).

---

## Wystawiane encje i akcje

Każda skonfigurowana karta tworzy własne urządzenie (`Karta ***1234`) i następujące encje:

* **`calendar`** (`loans`): całodniowe wydarzenia zwrotu w dniu `due_date` (`uid` = `loan_id`, `summary` = `Zwrot: <tytuł>`, w opisie autor, oddział i status prolongaty; pozycje przeterminowane są rozciągnięte do dzisiaj). Pełna lista wypożyczeń żyje wyłącznie w kalendarzu (bez ciężkich atrybutów listowych na sensorach).
* **`sensor`** (`active_loans`): liczba aktywnych wypożyczeń.
* **`sensor`** (`next_due_date`, `device_class: date`): najbliższa nadchodząca (nieprzeterminowana) data zwrotu.
* **`sensor`** (`days_to_next_due`, jednostka `d`): liczba dni do najbliższego zwrotu (`0` = zwrot dzisiaj).
* **`sensor`** (`overdue_loans`): liczba przeterminowanych wypożyczeń.
* **`binary_sensor`** (`has_overdue`, `device_class: problem`): `on`, gdy przynajmniej jedna pozycja jest przeterminowana.

### Akcje (usługi)

* **`mbp_wroclaw.renew_loan`**: przedłuża jedno wypożyczenie możliwe do prolongaty (`config_entry` + `loan_id`, zwracany przez `get_loans`) i od razu odświeża dane.
* **`mbp_wroclaw.get_loans`**: zwraca aktywne wypożyczenia wybranej karty jako dane odpowiedzi (`loans`: lista z `loan_id`, `title`, `due_date`, `days_remaining`, `is_overdue`, `renewable` — czy można przedłużyć — oraz `max_renew_date` — do kiedy można przedłużać — i innymi polami). Dane z ostatniego odświeżenia, bez dodatkowego zapytania do biblioteki. W skrypcie/automatyzacji użyj `response_variable`.
* **`mbp_wroclaw.renew_all`**: przedłuża wszystkie wypożyczenia wybranej karty oznaczone jako możliwe do przedłużenia; w razie odrzucenia pojedynczej pozycji kontynuuje pozostałe i odświeża stan, jeśli udało się przedłużyć chociaż jedną książkę.

---

## Bezpieczeństwo i przechowywanie haseł

* Dane logowania są przechowywane w standardowym `ConfigEntry.data` Home Assistanta (`.storage/core.config_entries`), nigdy nie trafiają do logów, błędów formularza ani atrybutów encji, a w diagnostyce są maskowane przez `async_redact_data` (`username` i `password`).
* Odrzucenie hasła przez bibliotekę powoduje podniesienie `ConfigEntryAuthFailed`, zatrzymanie odpytywania (ochrona przed blokadą konta) i uruchomienie w UI procedury ponownego logowania (`reauth`).

---

## Środowisko deweloperskie (`uv`)

Projekt wymaga **Pythona 3.13+** i korzysta z menedżera [`uv`](https://docs.astral.sh/uv/).

### 1. Instalacja zależności

```bash
uv sync
```

### 2. Linter i testy

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -v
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

## Struktura repozytorium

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
