# BrewOps

Telemetry app for the office coffee machines. Python 3.11+, FastAPI, SQLite (stdlib `sqlite3`, no ORM), vanilla-JS frontend. Code is in `src/brewops/`.

## Run and test

```
uv sync                  # install deps
uv run seed              # rebuild brewops.db from data/inbox/ (wipes everything, incl. manual entries)
uv run start             # serve API + frontend on http://localhost:8123
uv run ingest [path]     # load more CSVs (file or folder; default data/inbox/) without wiping
uv run pytest            # test suite
uv run scripts/lab_a_check.py   # workshop lab check (needs a seeded DB)
```

The DB file is `./brewops.db`, or `$BREWOPS_DB` if set. Run everything from the repo root.

## Architecture: ingest → db → api → frontend

| Layer | Files | Role |
|---|---|---|
| ingest | `ingest/loader.py`, `ingest/cli.py` | Parse, validate and insert CSV rows. Bad rows are skipped and reported; the rest of the file still loads. |
| db | `db/schema.py`, `db/connection.py`, `db/queries.py` | Schema plus reference data (machines, drink types), connection, and all SQL. |
| api | `api/main.py` | FastAPI routes under `/api/*`. Also serves `frontend/` as static files at `/`. |
| frontend | `frontend/index.html`, `app.js`, `style.css` | Dashboard and forms; `fetch`es the API. |

Tables: `machines`, `drink_types`, `brew_events` (with `source` = `'csv'` or `'manual'`), `maintenance_events` (type `descale`/`refill`/`repair`/`error`; errors carry `error_code`).

Example flow, the machine health card: `loadDashboard()` → `GET /api/machines/{id}` → `machine_health()` → `queries.get_machine_health()` → `renderMachineCards()`.

## Two ingestion paths

1. **CSV** (machines with telemetry), via `uv run ingest` / `uv run seed`. The file name decides how a file is read:
   - `brews_*.csv`: `machine_id, drink, timestamp, duration_s, temp_c`, stored with `source='csv'`
   - `maintenance_*.csv`: `machine_id, type, timestamp, note, error_code`
   - `manual_*.csv`: brew columns, stored with `source='manual'` (exports of the paper log)
   - anything else is skipped
2. **Manual entry in the UI** (Old Faithful has no telemetry): the forms `POST /api/brews` (stored with `source='manual'`) and `POST /api/maintenance`. The API checks machine, drink and type against the DB.

Both paths reject unknown machines/drinks/types and timestamps in the future.

## Conventions

- **SQL lives in `db/queries.py`.** Route handlers stay thin: validate, call a query function, commit if they write.
- **Timestamps** are naive local time stored as `'YYYY-MM-DD HH:MM:SS'` strings. The API also accepts the form's `YYYY-MM-DDTHH:MM` and normalizes it (`parse_timestamp`).
- **Reference data** (`MACHINES`, `DRINK_TYPES`) is defined only in `db/schema.py`, and everything else reads it from the DB. A drink has a stable key `name` (`hot_water`, stored on brew rows, never rename it) and a display `label` (`Hot water`). Show the label in the UI. Changes take effect only after `uv run seed`; see the `add-drink-type` skill.
- **Frontend:** no build step, no dependencies, no external URLs (`tests/test_frontend.py` enforces this).
- **Tests:** no `httpx`/`TestClient`. API tests use the stdlib client in `tests/asgi_client.py`. Each test gets a temporary DB via `tmp_path` and `monkeypatch.setenv("BREWOPS_DB", ...)`. Add tests for new query fields in `tests/test_db.py`.
- Work items are in `tickets/` as markdown.

## Gotchas

- `uv run seed` wipes the DB, including brews logged by hand in the UI.
- If nothing is running on port 8123, `lab_a_check.py` starts the app itself. On Windows that copy can keep running after the check ends, still serving old code on the port. If `uv run start` fails with `WinError 10048`, or the API doesn't reflect your change, find and stop the old process (`Get-NetTCPConnection -LocalPort 8123`, then `taskkill //PID <pid> //F`).
