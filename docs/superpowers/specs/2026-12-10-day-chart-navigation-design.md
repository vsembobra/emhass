# Day chart navigation — design

## Intent

The add-on panel shows two day charts, today and tomorrow. The user wants one
chart with ◀ ▶ arrows: ▶ goes to later days, ◀ to earlier days. A past day
shows what was forecast next to what happened, so the user can judge the
forecast.

## Goals, non-goals

- Goal: one day chart, stepping one day at a time from the earliest day that
  has a forecast up to tomorrow.
- Goal: a past day compares the previous evening's forecast and plan with the
  measured values: PV, load, SOC and grid.
- Non-goal: days after tomorrow. The forecast and the plan cover 48 h.
- Non-goal: any change to the forecast, the plan, retention or storage.
- Anti-goal: slowing the panel's first load or its auto-refresh.

## Approaches

1. **One day per arrow** (chosen). The API takes a day offset and returns that
   one day. Small responses, and past days are built only when opened.
2. All about 23 days in one response. Arrows switch instantly, but every page
   load and every refresh pays for three weeks. Rejected.
3. Two days on first load, the rest on demand. The same as 1, with more
   branches. Rejected.

## Design

**API.** `GET api/day_charts?day=N` with integer `N` in
`[min_day, 1]`. `N = 0` is today and is the default. The response keeps its
shape, `days` holding one day, and adds `day`, `min_day` and `max_day` (= 1).

- `min_day` is the offset of the day after the local date of the oldest
  forecast-log entry. It is the first day that has a forecast issued before
  its midnight. It is never above 0.
- `N` outside the range is clamped.
- The response also gives each day an ISO local date, so the panel can format
  the weekday.

**Past day (N < 0).**

- Forecast, PV and load: from the newest forecast-log entry issued before the
  local midnight that starts the day, for every hour of the day.
- SOC, floor and grid plan: from the archived report of the day before,
  `shadow_reports/<day-1>.json`. That is the last run of that evening, and it
  covers 48 h.
- When that report is missing, the plan lines are empty and `plan_note` says
  so.
- Every hour has `past: true`. No hour is current, and there is no live reading.

**Today and tomorrow (N = 0, 1).** They behave as now: the latest forecast
before each hour, and plans stitched from the latest report plus the last
three archived ones.

**Panel.**

- One chart (`daychart0`). The `daychart1` / `#tomorrow-chart` block is
  removed, and so are the «Сегодня / Сегодня и завтра» range buttons with
  `setChartDays`.
- Above the chart: ◀, the day label, ▶.
  - The label reads «Вчера» / «Сегодня» / «Завтра» for −1 / 0 / 1, and the
    localized weekday plus dd.mm for other days.
  - Each arrow is disabled at its edge.
- An arrow fetches `api/day_charts?day=N`. Auto-refresh reloads the day being
  viewed. The page opens on today.
- Past-day header: forecast kWh, actual kWh and their difference in percent.
  The headers for today and tomorrow stay as they are.
- «Развернуть» stays and expands the single chart.

## Constraints

- No client data in tests or commits. Tests use the synthetic fixtures in
  `tests/test_addon_day_charts.py`.
- Labels in both Russian and English.

## Left to the builder

- Markup and styling of the arrow row, matching the existing secondary
  buttons.
- How `day_charts` is split internally, as long as the today and tomorrow
  output stays unchanged.
