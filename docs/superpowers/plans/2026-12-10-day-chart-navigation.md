# Day Chart Navigation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the panel's two day charts (today, tomorrow) with one chart and ◀ ▶ arrows. A past day shows the previous evening's forecast and plan against the measured values.

**Architecture:** `charts.day_charts` gains a `day` offset and returns that one day plus the allowed range. `main.py` reads `?day=N`. The panel shows one chart, fetches one day per arrow press, and ignores responses for a day it has since left.

**Tech Stack:** Python 3 / pandas (add-on app), vanilla JS + ECharts (panel), pytest, node for the panel test.

**Spec:** `docs/superpowers/specs/2026-12-10-day-chart-navigation-design.md`

## Global Constraints

- The range is `day ∈ [min_day, 1]`, where 0 is today and 1 is tomorrow. Today is the default. Values outside the range are clamped.
- `min_day` is the offset of the day after the local date of the oldest forecast-log entry, never above 0. With an empty log it is 0.
- Past day forecast (PV and load): the newest log entry issued strictly before the local midnight that starts the day.
- Past day plan (SOC, floor, grid): only `shadow_reports/<local date of the day before>.json`.
- Past day: every hour is `past: true`, none is `current`, and there are no live readings.
- Today and tomorrow output stays byte-for-byte as today, apart from the added top-level keys.
- Day boundaries are local midnights, stepped with `pd.DateOffset(days=…)`. Never add `pd.Timedelta(days=…)` to an aware local timestamp, because on a DST day it lands at 23:00 or 01:00.
- No client data in tests, commits or messages. Use synthetic fixtures only.
- Every UI string has Russian and English versions.
- Commits are prefixed `feat(addon):` / `docs(addon):` and end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never commit `output/`, `.tmp_friend/`, `data/forecast_training/` or `.superpowers/`.

## Review Focus

1. **A past day across a DST change.** It has 25 or 23 hours, starting at local 00. Tested in Task 1 (`test_past_day_across_dst_keeps_local_midnights`).
2. **A log entry issued exactly at local midnight.** It is not "the previous evening's" forecast and must be skipped. Tested in Task 1 (`test_past_day_uses_the_forecast_issued_before_its_midnight`).
3. **A past day whose evening report is missing.** Plan lines are None and `plan_note` says why. Tested in Task 1 (`test_past_day_without_evening_report_says_so`).
4. **A garbage or out-of-range `?day=`.** `abc` → 0 and `-999` → `min_day`; the request never returns 500. Tested in Task 1 (`test_day_offset_is_clamped`), with the parse in `main.py`.
5. **Fast arrow clicks.** A slow response for a day already left must not overwrite the day now shown. The panel guards on `data.day !== chartDay` (Task 2), checked by hand in Step 5.

---

### Task 1: Server — one day by offset

**Files:**
- Modify: `addon_emhass_shadow/app/charts.py` (`_forecast`, `day_charts`, module docstring)
- Modify: `addon_emhass_shadow/app/main.py:476-480` (`/api/day_charts` route)
- Test: `tests/test_addon_day_charts.py`

**Interfaces:**
- Produces `charts.day_charts(report: dict | None, now: datetime | None = None, live: bool = True, day: int = 0) -> dict`. It returns the existing keys plus `day: int`, `min_day: int` and `max_day: int` (= 1). `days` is a one-element list.
- Each day dict adds `date_iso: "YYYY-MM-DD"` (local date).
- `label` / `label_en`:
  - `"Вчера"/"Yesterday"` for −1, `"Сегодня"/"Today"` for 0, `"Завтра"/"Tomorrow"` for 1.
  - `""` otherwise; the panel then formats the weekday.
- Produces `charts._forecast(entries, hour, source="pv", before: pd.Timestamp | None = None)`.
  - `before is None` keeps today's rule (issue ≤ hour).
  - Otherwise it takes the newest entry with issue < `before` that covers the hour.

- [ ] **Step 1: Update existing tests to the one-day shape**

  - `test_today_shows_…`: `today = data["days"][0]` with `len(data["days"]) == 1`.
  - Every `["days"][1]`: call with `day=1` and take `["days"][0]`.
  - `test_consumption_…` reads both days: call twice, with `day=0` and `day=1`.

- [ ] **Step 2: Write the new failing tests** in `tests/test_addon_day_charts.py`, reusing `_entry`. NOW = 2026-11-21 12:30 UTC, site in UTC.

```python
def test_past_day_uses_the_forecast_issued_before_its_midnight(site, tmp_path):
    # Log: 11-20 20:00 (pv 2.0), 11-21 00:00 (pv 1.0, exactly midnight), 11-21 10:00 (pv 3.0)
    # now = one day later, so 2026-11-21 is the past day ("Вчера")
    data = charts.day_charts(site, now=NOW + timedelta(days=1), live=False, day=-1)
    day = data["days"][0]
    assert (day["label"], day["date_iso"]) == ("Вчера", "2026-11-21")
    assert all(h["past"] and not h["current"] for h in day["hours"])
    assert {h["forecast"]["p50"] for h in day["hours"]} == {2.0}   # 20:00 run, not 00:00/10:00
    assert day["hours"][9]["actual_kw"] == 1.0

def test_past_day_plan_comes_from_the_evening_before(site, tmp_path):
    # shadow_reports/2026-11-20.json issued 2026-11-20T21:00Z, soc_opt all 0.4;
    # shadow_reports/2026-11-21.json issued 2026-11-21T22:00Z, soc_opt all 0.9 (must be ignored)
    day = charts.day_charts(site, now=NOW + timedelta(days=1), live=False, day=-1)["days"][0]
    assert {h["soc_plan_pct"] for h in day["hours"]} == {40.0}

def test_past_day_without_evening_report_says_so(site):
    data = charts.day_charts(site, now=NOW + timedelta(days=1), live=False, day=-1)
    assert all(h["soc_plan_pct"] is None for h in data["days"][0]["hours"])
    assert data["plan_note"] and data["plan_note_en"]

def test_day_offset_is_clamped(site):
    # oldest log entry 2026-11-20 20:00 -> min_day is the day of 2026-11-21 -> 0 at NOW, -1 at NOW+1d
    late = NOW + timedelta(days=1)
    assert charts.day_charts(site, now=late, live=False, day=-999)["day"] == -1
    assert charts.day_charts(site, now=late, live=False, day=5)["day"] == 1
    data = charts.day_charts(site, now=late, live=False)
    assert (data["day"], data["min_day"], data["max_day"]) == (0, -1, 1)

def test_empty_log_allows_only_today_and_tomorrow(site, tmp_path):
    (tmp_path / "forecast_log.jsonl").write_text("")
    assert charts.day_charts(site, now=NOW, live=False)["min_day"] == 0

def test_past_day_across_dst_keeps_local_midnights(tmp_path, monkeypatch):
    # options time_zone Europe/Berlin; one log entry issued 2026-10-24 20:00 local;
    # now = 2026-10-27 10:00 UTC; day=-2 is 2026-10-25 (clocks go back)
    day = charts.day_charts(None, now=datetime(2026, 10, 27, 10, 0, tzinfo=UTC), live=False, day=-2)["days"][0]
    assert day["date_iso"] == "2026-10-25" and len(day["hours"]) == 25
    assert day["hours"][0]["label"] == "00" and day["hours"][-1]["label"] == "23"
```

  Add the 11-20 20:00 entry (pv 2.0) to the `site` fixture log as the oldest entry. It is issued before every existing entry, so today's tests are unaffected: hours of 11-21 still take the newer runs. Write the fixtures the comments describe.

- [ ] **Step 3: Run them and see the new ones fail**

  Run: `DYLD_LIBRARY_PATH=$PWD/.venv/lib .venv/bin/python -m pytest tests/test_addon_day_charts.py -q -p no:cacheprovider -W ignore`

  Expected: the new tests fail with `TypeError: unexpected keyword 'day'`.

- [ ] **Step 4: Implement in `charts.py`**

  - `_forecast(..., before=None)` as in Interfaces.
  - `day_charts(..., day=0)`:
    1. Compute `min_day` from `entries[0]["issue_utc"]`'s local date + 1. The log is in issue order.
    2. Clamp `day`.
    3. Compute `start = today + pd.DateOffset(days=day)`.
    4. For `day < 0`:
       - `reports` = only the archived report whose path stem is `f"{start - pd.DateOffset(days=1):%Y-%m-%d}"`, found via `data_store.json_paths`.
       - `before = start` (UTC) for both `_forecast` calls.
       - `past=True`, `current=False`, no live read.
       - Skip `optimize._cheap_windows` work only if it is free to keep; otherwise keep it as is.
    5. For `day >= 0`, keep the current path unchanged.
  - `plan_note` for a past day without a report: «нет плана предыдущего вечера — линии плана пустые» / «no plan from the evening before — plan lines are empty».
  - Update the module docstring: one chart, any day from the oldest logged forecast up to tomorrow; past days show the previous evening's forecast and plan.

- [ ] **Step 5: Parse `?day=` in `main.py`**

  Use `urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)`. A non-integer becomes 0. Then call `charts.day_charts(latest_report(), day=n)`.

- [ ] **Step 6: Run the add-on suite and lint**

  Run: `DYLD_LIBRARY_PATH=$PWD/.venv/lib .venv/bin/python -m pytest tests -k "addon or pv_quantiles" -q -p no:cacheprovider -W ignore && .venv/bin/ruff check --no-fix .`

  Expected: all pass (715 before this task, plus the new ones), and ruff is clean.

- [ ] **Step 7: Commit**

  Commit `charts.py`, `main.py` and the test as `feat(addon): day chart API serves any day from the logged forecasts up to tomorrow`.

### Task 2: Panel — one chart with ◀ ▶

**Files:**
- Modify: `addon_emhass_shadow/app/panel.html`
  - Markup at ~161–180.
  - i18n tables at ~424 and ~609.
  - The `api/day_charts` fetch at ~795.
  - `legendChanged` at ~1625.
  - `renderDayCharts` at ~1790.
- Modify: `addon_emhass_shadow/app/panel_ui.js`
  - `chartDays` at :83.
  - `setChartDays` at :209.
  - `range_today` / `range_both` keys at :13 and :51.
- Modify: `addon_emhass_shadow/CHANGELOG.md`, `addon_emhass_shadow/README.md` (the panel section that mentions the two charts).

**Interfaces:**
- Consumes the Task 1 response: `day`, `min_day`, `max_day`, `days[0].date_iso`, `days[0].label(_en)`, `forecast_kwh` and `actual_kwh`.
- Produces in `panel_ui.js`:
  - `let chartDay = 0, chartDayRange = [0, 1]`.
  - `function stepDay(delta)`: clamps to the range, sets `chartDay`, calls `loadDayChart()`.
- Produces in `panel.html`: `function loadDayChart()`, which fetches `api/day_charts?day=${chartDay}` into `renderDayCharts`.

- [ ] **Step 1: Markup**

  - Replace the `.chart-range` group with `#day-prev` (◀), `#day-label`, `#day-next` (▶), keeping the class `chart-range`.
  - The arrows get `aria-label` via new i18n keys `day_prev` / `day_next`: «Предыдущий день» / «Previous day», «Следующий день» / «Next day».
  - Delete `#tomorrow-chart` (`dayhead1`, its expand button and `daychart1`).

- [ ] **Step 2: Script**

  - Delete `chartDays`, `setChartDays`, the `range_today` / `range_both` keys, and the `["daychart0","daychart1"]` legend-sync loop in `legendChanged`. With one chart, there is nothing to sync.
  - The refresh at ~795 calls `loadDayChart()`, so auto-refresh reloads the day being viewed.
  - `renderDayCharts(data)`:
    1. Return early when `data && data.day !== chartDay`, so stale responses are ignored.
    2. Store `chartDayRange = [data.min_day, data.max_day]`.
    3. Disable `#day-prev` / `#day-next` at the edges.
    4. Label = `pick(day, "label")`, or, when that is empty, the weekday from `Intl.DateTimeFormat(locale(), {weekday: "short"})` on `date_iso`. Show it with `dd.mm`.
    5. Render the single chart into `daychart0`.
  - Headers:
    - Today keeps `day_forecast` + `day_produced` + `day_ahead`.
    - Tomorrow keeps `day_forecast`.
    - A past day (`data.day < 0`) uses a new key `day_past`: «прогноз {f} кВт·ч · факт {a} кВт·ч ({d})» / «forecast {f} kWh · actual {a} kWh ({d})». Here `d` is the signed percent `(a − f) / f`, rounded, e.g. `+12 %`, and `—` when `f` is 0 or missing.
  - Keep the last response so that a language switch re-renders the label, matching how other cards re-render on `setLang`.

- [ ] **Step 3: Syntax and panel test**

  Run: `node tests/test_addon_panel_state.cjs`, plus `node --check` on each extracted `<script>` block of `panel.html` and on `panel_ui.js`.

  Expected: the test passes, and `node --check` prints nothing.

- [ ] **Step 4: Docs**

  - Add a CHANGELOG bullet under the current unreleased version: one day chart with ◀ ▶, past days show the previous evening's forecast and plan against the measured values.
  - Update the README panel section to match.

- [ ] **Step 5: Look at it**

  Serve the panel locally with synthetic data, the same way as the earlier panel checks this session, and open it in the in-app browser. Check that:
  - ◀ steps back and the header shows forecast vs actual;
  - ◀ disables at `min_day`, and ▶ disables at tomorrow;
  - quick double clicks end on the right day;
  - «Развернуть» works;
  - switching RU/EN relabels the arrows and the weekday.

- [ ] **Step 6: Commit**

  Commit `panel.html`, `panel_ui.js`, `CHANGELOG.md` and `README.md` as `feat(addon): one day chart with day arrows; past days compare forecast and fact`.
