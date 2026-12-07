# Database connect and statement timeouts — plan

**Goal:** A Postgres outage or a runaway query must fail fast instead of holding a gunicorn
worker until gunicorn's own 30 s kill. Approved by the product owner on 2026-12-07
(resilience checklist item "strict timeouts"; values below agreed in chat).

**Scope:** settings only, plus one parsing helper, tests and the operations doc. No migration,
no dependency change, no CI change. SQLite (local fallback when `DB_NAME` is unset) is unchanged.

## Global constraints

- `DB_CONNECT_TIMEOUT` — seconds, default **5**. Passed to psycopg as `connect_timeout`.
- `DB_STATEMENT_TIMEOUT` — seconds, default **20**. Passed as the libpq startup option
  `-c statement_timeout=<seconds * 1000>` (milliseconds).
- For both: unset or blank → default; `0` → no limit (Postgres/libpq native meaning);
  a value that is not a whole number ≥ 0 stops startup with `ImproperlyConfigured` that names the
  variable and does **not** echo the bad value (same style as `parse_trusted_proxies`).
- Both only apply inside the existing `if os.environ.get("DB_NAME"):` Postgres branch of
  `config/settings.py`. The SQLite branch gets no `OPTIONS`.
- Follow `AGENTS.md`: targeted tests + `ruff check .` only; no full suite locally;
  `python manage.py makemigrations --check --dry-run` reports no changes.

## Task 1: timeouts in settings, helper, tests, docs

**Files**
- `config/deployment_safety.py`: add
  `parse_seconds(name, raw, default)` → `int`. Blank/None → `default`. Strip whitespace. Accept
  only digits (`"0"`, `"5"`, `"30"`); reject negatives, decimals, words with
  `ImproperlyConfigured(f"{name} must be a whole number of seconds (0 means no limit).")`.
  Docstring in the style of the neighbouring helpers.
- `config/settings.py`: in the Postgres branch, read both variables with `parse_seconds` and add
  ```python
  "OPTIONS": {
      "connect_timeout": DB_CONNECT_TIMEOUT,
      "options": f"-c statement_timeout={DB_STATEMENT_TIMEOUT * 1000}",
  },
  ```
  with a short comment: why (fail fast before gunicorn's 30 s worker kill), and that a long
  one-off command can run with `DB_STATEMENT_TIMEOUT=0`.
- `core/tests/test_security_gate2_deployment_safety.py`: add
  - `SecondsParsingTests(SimpleTestCase)`: unset and blank → default; `"0"` → 0; `" 7 "` → 7;
    `"-1"`, `"1.5"`, `"abc"` each raise `ImproperlyConfigured` whose message names the variable
    and does not contain the bad value.
  - In `SettingsImportTests` (clean subprocess, uses existing `read_settings`): with
    `DB_NAME=x` and env that lets it start, `DATABASES["default"]["OPTIONS"]` equals
    `{"connect_timeout": 5, "options": "-c statement_timeout=20000"}`; with
    `DB_CONNECT_TIMEOUT=0, DB_STATEMENT_TIMEOUT=0` → `0` and `"-c statement_timeout=0"`;
    with `DB_STATEMENT_TIMEOUT=abc` the process fails and stderr names `DB_STATEMENT_TIMEOUT`;
    with no `DB_NAME`, the SQLite config has no `OPTIONS` key. Importing settings does not open a
    database connection, so `DB_NAME=x` is safe. Read how the existing tests in that class set
    DEBUG/secret-key env so the import succeeds.
  - One live check, skipped unless `connection.vendor == "postgresql"`:
    `SHOW statement_timeout` on the test connection returns `"20s"` — only if the test settings
    really use these `OPTIONS` (check `core/tests/test_test_settings.py` and how tests configure
    the DB). If the test DB config does not go through this branch, leave this test out and say
    so in the report.
- `docs/OPERATIONS.md`, "Production settings" table: two rows, `DB_CONNECT_TIMEOUT` and
  `DB_STATEMENT_TIMEOUT` — Required "No", purpose with default, `0` = no limit, a bad value stops
  startup, and that a long one-off command can be run with `DB_STATEMENT_TIMEOUT=0`.

**Verify**
- `python manage.py test core.tests.test_security_gate2_deployment_safety core.tests.test_test_settings --noinput`
- `ruff check .`
- `python manage.py makemigrations --check --dry-run`
- Local Postgres is the Docker container `everclass-postgres` (localhost:5432, running); also run
  the targeted tests against it so the live `SHOW statement_timeout` check executes.

**Commit:** one commit, message `fix(settings): database connect and statement timeouts`.
