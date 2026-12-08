# Plan: dashboard date filter (ticket 005)

Ticket: `tickets/005-date-filter.md`. Goal: let the user pick a date range, and have the dashboard
numbers and charts follow it. Read `AGENTS.md` first (conventions are binding).

## Scope

**In scope:** everything fed by `GET /api/stats`: the "brews total" tile, the "brews on last
active day" tile, the "Per drink" bars, the "Brews over time" timeline.

**Out of scope (do not touch):** `GET /api/machines`, `GET /api/machines/{id}`,
`get_machine_health`, the machine cards, the forms, ingestion. The machine cards stay all-time.
The "machines" tile stays as is. Mention this in the final summary so the user can decide on a
follow-up.

**Default behaviour must not change:** no filter set = all time, same response as today.

## Rules from AGENTS.md that apply

- All SQL goes in `src/brewops/db/queries.py`. Route handlers stay thin.
- Timestamps are naive local-time strings `'YYYY-MM-DD HH:MM:SS'`.
- Frontend: vanilla JS, no build step, no dependencies, no external URLs
  (`tests/test_frontend.py` enforces this). Use native `<input type="date">`.
- Tests: no `httpx` / `TestClient`. API tests use `tests/asgi_client.py` (`request(app, "GET", url)`),
  with a temp DB. Don't use `uv run seed` (it wipes the DB).

## Step 1: `src/brewops/db/queries.py`, `get_stats`

Change the signature to:

```python
def get_stats(conn, start: str | None = None, end: str | None = None) -> dict[str, Any]:
```

`start` and `end` are `'YYYY-MM-DD'` strings, both **inclusive**, either may be `None` (open-ended).
The function does no validation, because the API does that.

Convert to a half-open timestamp range once, at the top:

- `lo = f"{start} 00:00:00"` if `start` else `None`
- `hi` = the day after `end`, as `'YYYY-MM-DD 00:00:00'`, if `end` else `None`
  (compute with `datetime.strptime(end, "%Y-%m-%d").date() + timedelta(days=1)`)
- Condition: `timestamp >= lo AND timestamp < hi`. The exclusive upper bound is what makes the
  whole end day count (brews at 17:30 on the end date must be included).
  Do NOT use `BETWEEN` or `<= end`, which would drop that day's brews.

Build a small helper that returns `(sql_fragment, params)` so all three queries share it. For
example, a fragment like `"be.timestamp >= ? AND be.timestamp < ?"` with whichever of the two
bounds are present, or an empty fragment with no params.

Apply it to the three queries:

1. **total_brews**: add `WHERE <cond>` to `SELECT COUNT(*) FROM brew_events`.
2. **per_drink**: the condition goes in the **`LEFT JOIN ... ON`** clause, e.g.
   `LEFT JOIN brew_events be ON be.drink_type = dt.name AND be.timestamp >= ? AND be.timestamp < ?`.
   It must NOT go in `WHERE`: that turns the LEFT JOIN into an inner join and drinks with 0 brews
   in the range vanish from the bars. All 6 drinks must always be returned, with `count = 0` where
   applicable.
3. **per_day**: add `WHERE <cond>` before `GROUP BY DATE(timestamp)`.

Use `?` placeholders and a params list. Never format dates into the SQL string.

**Zero-fill days (decision made, implement it):** when BOTH `start` and `end` are given, `per_day`
must contain one entry for every calendar day from `start` to `end` inclusive, with `count: 0` for
days that had no brews. Do this in Python after the query (build a dict from the rows, then loop
over the days). When one or both bounds are missing, return only days that have brews (current
behaviour), because there is no well-defined span to fill.

Add `"range": {"start": start, "end": end}` to the returned dict (values may be `null`). Keep the
existing keys `total_brews`, `per_drink`, `per_day` unchanged in shape.

## Step 2: `src/brewops/api/main.py`, `stats` route

Change the route (currently `main.py:73`) to:

```python
@app.get("/api/stats")
def stats(start: str | None = None, end: str | None = None,
          conn: sqlite3.Connection = Depends(get_db)):
```

Add a small helper `parse_date(value: str, name: str) -> str` next to `parse_timestamp`:

- Parse with `datetime.strptime(value, "%Y-%m-%d")`. On `ValueError` raise
  `HTTPException(400, f"{name} must be a date like YYYY-MM-DD, got {value!r}")`.
- Return the normalized `'YYYY-MM-DD'` string.
- Do **not** reuse `parse_timestamp` (it rejects future times and requires a time component).
- Future dates are allowed. They simply yield an empty range.

In the route:

- Treat an empty string (`?start=`) the same as missing (`None`).
- Parse each given value with `parse_date`.
- If both are present and `start > end` (string comparison is fine for ISO dates), raise
  `HTTPException(400, "start must not be after end")`.
- Return `queries.get_stats(conn, start, end)`.

## Step 3: frontend

### `src/brewops/frontend/index.html`

Inside `<section id="dashboard">`, **above** `.stat-tiles`, add a filter bar:

```html
<div class="filter-bar" id="date-filter">
  <label for="filter-start">From</label>
  <input type="date" id="filter-start">
  <label for="filter-end">To</label>
  <input type="date" id="filter-end">
  <button type="button" data-days="7">Last 7 days</button>
  <button type="button" data-days="30">Last 30 days</button>
  <button type="button" id="filter-reset">All time</button>
  <p id="filter-message" class="message" role="status"></p>
</div>
```

Also give the first tile's label an id so JS can change it:
`<span class="tile-label" id="total-label">brews total</span>`, and the second tile's label
`id="last-day-label"`.

Add an empty-state element inside the "Brews over time" panel, after the `<svg>`:
`<p id="timeline-empty" class="hint" hidden>No brews in this range.</p>`.

### `src/brewops/frontend/app.js`

- Add `function currentRange()`: returns `{start, end}` from the two inputs (empty string = none).
- Change `loadDashboard()` so the stats call is `fetchJSON("/api/stats" + qs)`. Build `qs` with
  `URLSearchParams`, including only non-empty values (`""` if none).
- Before fetching, check client-side: if both are set and `start > end`, write
  "'From' is after 'To'" into `#filter-message` (add class `error`), **do not call the API**,
  and return. Clear the message otherwise.
- After rendering:
  - Total tile label: "brews total" when no filter is active, "brews in range" otherwise
    (set `#total-label`).
  - Second tile label: "brews on last active day" with no filter, "brews on last day in range"
    otherwise. Keep using `stats.per_day[stats.per_day.length - 1]` for the number. Because of
    zero-filling, with a full range this is the last *calendar* day, which can be 0. That is
    acceptable, and the label says "last day in range".
  - Show `#timeline-empty` (remove `hidden`) when `stats.total_brews === 0`, hide it otherwise.
- In `renderTimeline`, guard the divide: `max` can be `0` when every day is zero-filled. Use
  `Math.max(1, ...perDay.map(d => d.count))`.
- Wire the controls once, in a new `setupFilter()` called next to `setupForms()` at the bottom:
  - `change` on both date inputs calls `loadDashboard()` (catch and `console.error`).
  - Preset buttons (`[data-days]`): set `end` = today, `start` = today minus `N-1` days, using
    **local** dates. Do not use `toISOString()` directly, which is UTC and can be off by one day.
    Reuse the `localNow()` offset trick (`localNow().slice(0, 10)` gives local today). Then call
    `loadDashboard()`.
  - `#filter-reset` clears both inputs and calls `loadDashboard()`.
- `submitForm` already calls `loadDashboard()` after a successful log, so the filter persists
  across logging a brew. No change needed there.
- Do not change machine-card code.

### `app.js`: function-by-function checklist

| Function | Status | Change |
|---|---|---|
| `fetchJSON` | unchanged | Already throws with the API's `detail` text on 400. |
| `renderDrinkBars(perDrink)` | unchanged | The API still returns all 6 drinks, with 0 counts. `max` is already guarded by `Math.max(1, ...)`. |
| `renderTimeline(perDay)` | **edit** | Change `const max = Math.max(...perDay.map(d => d.count))` to `Math.max(1, ...perDay.map(d => d.count))`. Without this, an all-zero `per_day` gives `0/0 = NaN` bar heights. Keep the existing `if (perDay.length === 0) return;`. |
| `renderMachineCards(healths)` | unchanged | Out of scope. |
| `loadDashboard()` | **edit** | (1) Read the range via `currentRange()`. (2) If `start > end`, show the message and `return` before any fetch. (3) Fetch `"/api/stats" + qs` instead of `"/api/stats"`. (4) After the fetch, set `#total-label` and `#last-day-label` text depending on whether a range is active. (5) Toggle `#timeline-empty`'s `hidden` based on `stats.total_brews === 0`. The machines fetch and `renderMachineCards` stay as they are. |
| `currentRange()` | **new** | Returns `{start, end}` read from `#filter-start` / `#filter-end`; `""` means not set. |
| `setupFilter()` | **new** | Called once at the bottom of the file, next to `setupForms()`. Wires `change` on both inputs, the two `[data-days]` preset buttons, and `#filter-reset`. All handlers call `loadDashboard()`. |
| `localNow`, `fillSelect`, `setupForms`, `submitForm` | unchanged | `submitForm` already calls `loadDashboard()`, which now reads the filter, so the filter persists after logging. `localNow().slice(0, 10)` is reused for "today" in the presets. |

### What the per-day chart shows when the range has zero brews

| Request | `per_day` from the API | Chart |
|---|---|---|
| `start` and `end` both given, no brews in range | One entry per calendar day, all `count: 0` | `renderTimeline` draws N bars of height 0, so the plot area is empty. With the `Math.max(1, ...)` fix there is no NaN. `#timeline-empty` shows "No brews in this range." beneath it. |
| Only one bound given (or none), no brews match | `[]` | `renderTimeline` hits its early return and the `<svg>` stays empty. `#timeline-empty` shows the same message. |

In both cases the "brews total" tile shows 0, the "last day" tile shows 0, and every drink bar
shows a count of 0 with an empty track. The page must not show an error, and the console must stay clean.

### `src/brewops/frontend/style.css`

Add `.filter-bar` styles. `.form-panel input` styles do **not** apply to the dashboard, so style
the inputs and buttons inside `.filter-bar` directly. Look at the existing `.form-panel select,
.form-panel input` and `.form-panel button` rules (around lines 403-450) and reuse the same colours,
borders, radii and focus styles for a consistent look.

- `display: flex; flex-wrap: wrap; gap: ...; align-items: center;` and a bottom margin so it sits
  above the tiles.
- `#filter-message` should take the full row (`flex-basis: 100%`), and be empty by default.
- Reuse the existing `.message.error` style if there is one. Check with grep before adding.
- Narrow-screen behaviour: the bar wraps, and nothing overflows horizontally. Add the rule inside the
  existing `@media` block near the bottom if needed.

## Step 4: tests

`tests/test_db.py` (use the `conn` fixture, `insert_brew`, `get_stats`):

1. `test_stats_date_range`: brews on 2026-06-01, 06-02, 06-05. `get_stats(conn, "2026-06-02", "2026-06-02")`
   → `total_brews == 1`.
2. `test_stats_end_date_is_inclusive`: a brew at `2026-06-02 17:30:00`, range ending `2026-06-02` → counted.
   A brew at `2026-06-03 00:00:00` → not counted.
3. `test_stats_range_keeps_all_drinks`: a range containing only espresso brews → `per_drink` still has 6
   entries, with the others at 0.
4. `test_stats_range_zero_fills_days`: `start="2026-06-01", end="2026-06-05"` with brews only on
   06-01 and 06-05 → `per_day` has 5 entries, days 02-04 with `count 0`, in order.
5. `test_stats_open_ended`: only `start` given, then only `end` given → correct filtering, and `per_day`
   NOT zero-filled.
6. `test_stats_empty_range`: range with no brews → `total_brews == 0`, `per_drink` all 0, `per_day`
   zero-filled (when both bounds are given).
7. Existing `test_stats_math` must still pass unchanged (no filter = old behaviour).

`tests/test_api.py` (use the `db` fixture, which has brews on 2026-06-01 ×2 and 2026-06-02 ×1):

1. `GET /api/stats?start=2026-06-02&end=2026-06-02` → 200, `total_brews == 1`.
2. `GET /api/stats?start=2026-06-03&end=2026-06-01` → 400, with "after" in the body detail.
3. `GET /api/stats?start=not-a-date` → 400.
4. `GET /api/stats?start=&end=` → 200, same as unfiltered (`total_brews == 3`).
5. `GET /api/stats?start=2030-01-01&end=2030-01-31` → 200, `total_brews == 0`, no error.

Look at how existing tests call `request(...)` and read `.status` / `.json()` in `tests/test_api.py`,
and follow the same style for the query string.

## Edge-case checklist

| Case | Expected behaviour |
|---|---|
| No params | Identical to today (all time, not zero-filled) |
| `start` only / `end` only | Open-ended range, per_day not zero-filled |
| `start == end` | One day, inclusive, so the whole day counts |
| `start > end` | API: 400 "start must not be after end". UI: message shown, no API call, charts keep their previous content |
| Range with no brews | 200; total 0; all 6 drinks listed with 0; per_day zero-filled; UI shows "No brews in this range." |
| Days with no brews inside the range | Present in `per_day` with `count: 0` (both bounds given); timeline draws them as empty slots |
| Future dates | Allowed, yield an empty range |
| Malformed date | API: 400 |
| Brew at 23:59:59 on the end date | Included |
| Brew at 00:00:00 on the day after `end` | Excluded |
| Logging a brew while a filter is active | Dashboard reloads with the same filter |
| All-zero `per_day` | Timeline must not divide by zero (`Math.max(1, ...)`) |

## Verification

1. `uv run pytest` passes, including the new tests and the untouched existing ones
   (`tests/test_frontend.py` included).
2. Manual API check on a seeded DB. If `brewops.db` has no data, `uv run seed` rebuilds it from
   `data/inbox/`. Ask the user first if the DB may contain manual entries, since seed wipes them.
   Then `uv run start` and open `http://localhost:8123`:
   - `/api/stats` and `/api/stats?start=<d1>&end=<d2>`: the filtered total is ≤ the all-time total.
   - `/api/stats?start=2030-01-01&end=2030-01-02` returns zero totals with no error.
   - `/api/stats?start=2026-06-05&end=2026-06-01` returns 400.
3. In the browser:
   - The page loads with the filter bar and all-time numbers, as before.
   - Pick a narrow range and the tiles, bars and timeline all change. The first tile's label reads
     "brews in range".
   - Pick From later than To and the message appears; the numbers don't change.
   - Pick a far-future range and the empty message appears, with no console errors.
   - "Last 7 days" and "Last 30 days" fill the inputs with correct local dates. "All time" clears them
     and restores the original numbers.
   - Log a brew with a filter active and the dashboard stays filtered.
   - Narrow the window and the filter bar wraps without horizontal scroll.
4. Gotcha (from AGENTS.md): if `uv run start` fails with `WinError 10048`, or the API doesn't reflect
   your changes, an old server process is still on port 8123. Find it with
   `Get-NetTCPConnection -LocalPort 8123` and stop it with `taskkill //PID <pid> //F`.
5. Do not commit unless asked.

## Suggested order

Step 1 + its db tests → Step 2 + its API tests → run `uv run pytest` → Step 3 → manual verification.
