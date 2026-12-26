# Solar Reserve

This add-on was previously called **EMHASS Shadow**. Its new name is **Solar Reserve**.
This is an update to the existing installation: `slug: emhass_shadow`, the repository URL,
`sensor.emhass_shadow_*` entity IDs, notification IDs, and data paths
are preserved. You do not need to reinstall the add-on or change your automations
for the rename.

A Home Assistant add-on that learns from your home's data and controls
a hybrid inverter's battery to:

1. **keep the lights on** during outages — maintain a reserve while a
   series of outages continues.
2. **use as much of your own solar energy as possible** — make room in the
   battery by sunrise and avoid buying grid energy that the panels will provide.
3. **pay less** — charge at the cheap night rate and use
   that energy during the day.

By default, it runs in **shadow mode**: it calculates, displays, and
explains its recommendations without writing to the inverter. Once you are satisfied that
its advice makes sense, the “Apply plan to inverter” switch enables control.

---

## Contents

- [How a planning run works](#how-a-planning-run-works)
- [Installation](#installation)
- [Sensors](#sensors)
- [Detailed logic](#detailed-logic)
- [Settings](#settings)
- [Several inverters and PV arrays](#several-inverters-and-pv-arrays)
- [Dashboard](#dashboard)
- [Safety](#safety)
- [Compatibility and limitations](#compatibility-and-limitations)

---

## How a planning run works

In the dashboard settings → “Weather and forecasts”, you can choose the **Open-Meteo
weather model** (`open_meteo_model`): `auto` (model comparison, the default),
`ecmwf` (IFS HRES), `icon` (ICON Seamless), or `gfs` (GFS Seamless).
The selection takes effect on the next run with the same LightGBM algorithm.
The live forecast and the historical forecasts used for training use the same
weather model. No other weather services or API keys are needed for this setting.

With `auto`, each run also computes the solar forecast from ECMWF, ICON and GFS
and logs all four. The base forecast uses Open-Meteo's own selection until a blend proves
itself on measured hours: at least 7 days and 24 daylight hours of the last 14
days, weights fitted on the earlier half, and at least 2 % less error on the
later half, better on most of its days. If any of the sources is missing or
stale, the base forecast uses Open-Meteo's own selection. Ensemble V3 + ECMWF then refines P50
when enough history is available.

**Solcast (optional).** With a Solcast API key (`solcast_api_key`, the
free Hobbyist plan is enough) and one or more rooftop site IDs
(`solcast_rooftop_id`, comma-separated, created on solcast.com with the site's
location, power and orientation), each run also logs Solcast's P10/P50/P90 next
to our own forecast. It is drawn as the dashed "Solar — Solcast" line on the day
chart and as the "Solcast" column in History (the forecast before sunrise),
so the two can be compared against the measured PV. Solcast can contribute
to Ensemble V3 and to the base forecast. Before a full week, Solcast can
only lower the base forecast, by half the difference. This requires at
least 12 distinct matched hours across three completed local days, with
better median and quantile scores on every day. The early correction
requires fresh weather and Solcast data at most 12 hours old. Once a week
of clean measured hours carries both forecasts,
a weight is chosen on the older half of those days and checked on the newer
half, and `(1 - w) × ours + w × Solcast` replaces our band only if it lowers
the P10/P50/P90 error there by at least 2 %, steadily from day to day (days in
the site's time zone). A blend in force stays while it is not worse. The check is repeated
every run over the last two weeks, so the blend switches itself off when it
stops helping. Without a key, with a failed download, or in hours Solcast does
not cover, the forecast is our own. Each rooftop costs one call; `solcast_daily_calls`
(default 4) spreads the calls over the UTC day, failed calls included, and a
rate-limit reply stops calls until the next day. The free plan allows about ten
calls a day per key, shared with other software such as the Home Assistant
Solcast integration. A saved key is never shown in the dashboard again; it is
removed from the diagnostics archive and never written to the cache
(`solcast_cache.json`, which also keeps the last error).

The first time you select another weather model, the add-on downloads its weather history separately and
trains the load and generation models — this run may take longer than usual.
If training fails, the standard fallback forecasts are used and identified in the
report. The initial PV forecast blends the cloud estimate with plane-of-array
irradiance where available. The cloud estimate caps median energy for each
local day in the horizon. Repeated solar charging above the configured limit
can restore training samples without changing battery settings or validation
targets. Early retraining keeps a separate test period after the current
model's training cutoff. Archives, trained models, corrections, and training state are kept separate:
Auto uses the existing paths. The other models use `/data/weather_models/<model>/`.
Switching back to Auto preserves compatibility with the accumulated data. Without
internet access, the add-on uses only the selected model's archive.
The selected model appears in `data.weather_model` in the JSON report.

```
HA history ──► hourly audit + outage log
weather (Open-Meteo) ──► 48-hour load and solar P10/P50/P90 forecasts
                         └─ daily load correction using errors from the last 2 weeks
outage log ──► outage series or quiet period ──► outage reserve (SOC floor)
P50 forecasts + tariff + reserve ──► 48-hour MILP battery plan
plan + priority scenario ──► night target: enough energy until the following night
plan ──► TOU zone SOC targets, grid-charge flags, BMS calibration
       ──► (apply mode) verified writes to the inverter
       ──► report, dashboard, notification, sensors
```

A full run takes place once a day at `run_time`, with **replanning every two
hours** in between (`replan_minutes`, 120 minutes by default). The add-on learns
immediately from Home Assistant when the grid goes down or returns (a WebSocket subscription to the
grid-status entity) and replans after about 15 seconds. The return of the grid
replans at once and writes the whole plan; an unstable grid gets at most one
outage and one return replan an hour. Polling every 10 minutes remains a fallback. It also replans
when SOC deviates from the plan by more than 10 percentage points (at most once every 20 minutes) and
every hour during an outage. During cheap-rate hours, only
falling behind the plan counts: Deye starts charging as soon as a zone's target exceeds SOC, while the plan schedules charging
for the last cheap-rate hours, so the battery being “ahead of plan” at night is normal.

In apply mode a run writes only what the inverter needs before the next
scheduled run, to spare its memory:

- only the zones in effect now or starting before the next scheduled replan
  (`replan_minutes`, 15–600, plus 30 minutes in case it starts late);
- only a change of at least one SOC step up or two steps down; once a zone was
  written for its period, two steps either way;
- a run that an event started (the grid went down or came back, SOC left the
  plan, an outage in progress) writes only the outage reserve; the rest waits
  for the scheduled replan. The daily run and "Replan now" are scheduled runs;
- a value the inverter did not take is sent at most twice a day, also when
  the zone is lowered for a grid-charge flag; the flag then stays off. A call
  that Home Assistant itself did not take (a restart) does not count.

Every command is in **Inverter commands** on the Optimization tab: time, setting, old
and new value, reason. Home Assistant shows a written value at once, before the
inverter is read again (ha-solarman reads these settings every 5 minutes), so
each command is checked a second time after 6 minutes. A value that changed
back counts as not taken. When one setting changes back twice within 24 hours,
the panel warns that another automation may be writing it.

**Reduce inverter writes** (`reduce_inverter_writes`) is off by default.
With it off, the add-on raises zones below the outage reserve immediately,
including future zones. To enable both delays below, open **Settings →
Inverter control** and turn it on just below **Apply plan to inverter**.
The change takes effect on the next calculation.

With this option on, a raise waits as long as the battery would still be 10 percentage
points above the new limit at the next scheduled replan, assuming the high load
forecast and no sun. With separate batteries the emptiest one decides. This does
not hold back night charge targets.

Future zones normally wait until the last scheduled replan before they start.
Both delays apply to the outage reserve and to increases in minimum SOC.
The inverter keeps the old, lower limit while a raise is pending. If demand
exceeds the forecast or a replan is missed, the battery can drop below the
new limit. The report lists held SOC changes and grid charging switches
by zone and, in independent mode, by inverter.

BMS calibration and zone changes needed when switching on grid charging
still go out immediately. The status line shows how many writes
the inverter got today and over the last seven days.

While the grid is down nothing is written at all: without the grid the
inverter discharges to its shutdown SOC whatever the zones say. A stretch
without the grid longer than `autonomy_after_hours` (24 h by default, 6–168)
counts as living off-grid by choice — a breaker switched off in spring and
summer — not as an outage: it raises no outage alerts and stays out of the
outage statistics, so the reserve is not held at a full battery for the whole
series memory after the grid is back.

---

## Installation

[Настройка на русском языке](DOCS.md)

**Solar Reserve works with [HA Solarman](https://github.com/davidrapan/ha-solarman)
on Deye hybrid inverters.** Automatic search uses the Deye profile. Other
integrations can be mapped manually. Available controls depend on the entities
exposed by the inverter profile.

On a fresh installation with no core sensors assigned, the dashboard opens
the setup wizard. You can also open it from Settings. Review the station,
arrays, battery and tariff, then choose **Save and check**. Discovery has
its own save button. The compatibility check reads saved settings and sensor
values without test writes. It cannot verify write permissions. Select a row
to jump to its settings. The wizard does not change the control mode.

**Via GitHub (recommended):**

1. Settings → Add-ons → Add-on Store → ⋮ → “Repositories” →
   add `https://github.com/vsembobra/emhass`.
2. “Solar Reserve” will appear in the store → Install (the build takes 10–20 minutes).
3. On the “Configuration” tab, set the tariff, minimum SOC, apply mode,
   and panel capacity. Then click “Start” and open the dashboard. In the entities section,
   click **“Automatic search”**, select the inverter, review the suggested
   values, and click **“Save discovered settings”**. You can also enter
   entities manually. The add-on does not assign sensors on its own.

**Via a local folder:** create the archive with `./make_dist.sh`, copy the
`emhass_shadow` folder to `/addons/` (using Samba or SSH), then in the store choose ⋮ → “Check
for updates” → “Local add-ons” → Install.

**After the required sensors are configured, the first run learns from your history.** The add-on retrieves detailed
recorder history from Home Assistant (`history_backfill_days`, usually
10–14 days), the outage log for the same period, and months of hourly long-term
statistics (`history_statistics_days`, one year by default), trains
the models, and only then builds the first plan. For an existing installation,
the **“Backfill history”** button in the dashboard does the same.

---

## Sensors

### What the add-on reads

The **“Automatic search”** button finds
[ha-solarman](https://github.com/davidrapan/ha-solarman) entities in the Home Assistant registry using
integration profile items (unique ID “entry_item”, for example
`…_battery_power_sensor`), so renaming a device or its entities
does not interfere. Select one inverter or a group sharing a battery and its master.
For separate batteries use the manual inverter cards. A list of suggestions is shown
before saving. The selected inverter's settings provide suggested capacity (Battery Capacity, Ah
× 51.2 V, or × the battery voltage for high-voltage batteries), charge limit (grid charging
current × voltage), and discharge limit (Battery Max Discharging Current ×
voltage), both capped at the inverter's rating. Discovery prefers a dedicated UPS or
backup load sensor. It proposes complete external/internal CT power pairs
in watts per device, ordered by phase. On the single-phase Deye hybrid
profile the internal channels are Grid L1/L2 Power. With no dedicated
UPS reading, confirm that the load includes non-backup consumption before
using CT subtraction. Without pairs, the load itself remains the fallback.
For a group of inverters, configure site-wide CTs manually after saving.
A single inverter’s CTs may cover only part of the site.

Discovery runs separately from planning, with an overall timeout of 30 seconds. A discovery error
keeps the current settings and allows you to retry the search. Opening the dashboard or starting a planning run
does not trigger discovery in the background. Until load, critical-load, PV, SOC, and grid-status sensors are configured, the add-on
waits for setup and keeps the dashboard available.

When you save the selected inverter, bindings that were not found are cleared — including
old TOU zones, charging flags, and the SOC threshold from another inverter. Empty
values are shown in the preview. General settings, such as the tariff, are preserved.

For another integration, enter the entities yourself. An empty field leaves the sensor unassigned.
`none` disables an optional entity. For long-term
statistics, a sensor needs a `state_class` (`measurement` for power and SOC,
`total_increasing` for counters).

| Setting | Purpose | Units and sign | Deye (found automatically) |
| --- | --- | --- | --- |
| `entity_load_power` | Household consumption | W | `sensor.inverter_load_power` |
| `entity_critical_load_power` | Load on the backup output (UPS) — what remains powered during an outage | W | `sensor.inverter_load_ups_power` |
| `entity_pv_power` | Panel power | W | `sensor.inverter_pv_power` |
| `entity_pv_counter` | Optional per-inverter PV production meter for array yield checks | kWh or Wh | Total Production, then Today Production |
| `entity_battery_power` | Battery power | W, **+ discharge / − charge** | `sensor.inverter_battery_power` |
| `entity_grid_power` | Grid exchange | W, **+ import / − export** | `sensor.inverter_grid_power` |
| `entity_battery_soc` | Battery state of charge | % | `sensor.inverter_battery` |
| `entity_grid_status` | Whether the grid is available | `on` / `off` | `binary_sensor.inverter_grid` |
| `entity_grid_voltage` | Grid voltage (optional) — a minimum ≤ 50 V in long-term statistics indicates outages | V | `sensor.inverter_grid_l1_voltage` |
| `entity_export_counter` | Grid export counter — distinguishes solar curtailment from exported energy; without it, export is read from the grid power sensor (negative = to the grid) | kWh | `sensor.inverter_total_energy_export` |
| `entity_outdoor_temperature` | Outdoor temperature (optional, defaults to the Open-Meteo temperature) | °C | — |
| `entity_battery_soh` | Battery state of health: an entity or a number (`99`) | % | `sensor.inverter_battery_soh` |
| `tou_soc_entity_template` | TOU zone SOC, `{n}` = zone number | % | `number.inverter_program_{n}_soc` |
| `tou_time_entity_template` | Zone start times | HH:MM | `time.inverter_program_{n}_time` |
| `tou_grid_charge_entity_template` | Zone grid-charge flag (optional): `switch`, `input_boolean`, or `select` | — | `select.inverter_program_{n}_charging` |
| `floor_input_entity` | Your read-only helper holding the current lower SOC threshold | % | `input_number.deye_soc_backup` |

The dashboard's “Entity check and setup” section shows the live value
of each entity and binding errors. You can also edit names there with autocomplete.

### What the add-on writes (only in apply mode)

| Destination | Service | When |
| --- | --- | --- |
| TOU zone SOC | `number.set_value` | Any raise; a lowering of at least one inverter SOC step |
| Zone grid-charge flag | `select.select_option`, `switch.turn_on/off`, `input_boolean.turn_on/off` | Only if a template is configured |

The add-on only reads the lower SOC threshold (`floor_input_entity`) and never changes it.

Each write is **read back** after 3 seconds: SOC must
match within half a step (half the change, for a raise smaller than a step),
and the switch must be in the requested
position. Otherwise, the write is listed under “write errors”, not “applied”.
A full write starts the write interval only when every value it sent was
confirmed: otherwise the next run sends again what is still off.

When the optimizer is on but could not make the plan (an error, or a floor
the battery cannot reach in time), the stand-in targets only raise zones: a
lowering waits for the next optimizer plan (also in a zone the inverters
disagree on), and the run does not start the write interval. After 24 hours
without an optimizer plan the stand-in targets are written like a plan. A zone whose
grid-charge flag is being switched on is always written to its target,
lowering included; when the target goes down, the flag is switched on only
after the lower target is confirmed, so the inverter never charges from the
grid towards the old value.

### What the add-on publishes (if `publish_sensors` is enabled)

| Sensor | State | Attributes |
| --- | --- | --- |
| `sensor.emhass_shadow_floor_soc` | Recommended SOC floor, % | Hourly floor profile, calculation time |
| `sensor.emhass_shadow_autonomy_hours` | How many hours the battery can power the critical load without grid or solar power | — |
| `binary_sensor.emhass_shadow_save_battery` | `on` — an outage is in progress and the battery cannot cover its likely remaining duration: reduce the load | Required load reduction in kW, autonomy |
| `sensor.emhass_shadow_outage_remaining_hours` | Estimated remaining duration of the current outage, with a margin, in hours. A value of 0 means the grid is available | Elapsed duration, typical remaining duration |
| `sensor.emhass_shadow_outage_stats` | Hours without the grid in the last 7 days | How long the outages of the last 30 days usually lasted (the middle half of them): `typical_from_h`, `typical_to_h`, `typical_text` (“2–4 ч”), empty with fewer than 5 outages; `count`; `week_count`, `week_hours` |
| `sensor.emhass_shadow_<load>_start` | Best start time for a deferrable load, HH:MM (Cyrillic names are transliterated: “Бойлер” → `boyler`; duplicate names get `_2`, `_3`) | Window, solar share, energy from avoided curtailment |
| `sensor.emhass_shadow_pv_forecast` / `_pv_forecast_p10` | Solar forecast for the current hour (P50 / pessimistic P10), W | Hour start |
| `sensor.emhass_shadow_load_forecast` | Load forecast for the current hour (P50), W | Hour start |
| `sensor.emhass_shadow_pv_forecast_day_ahead` / `_load_forecast_day_ahead` | What was forecast for this hour a day earlier (the forecast used to decide night charging), W | Time of that planning run |
| `sensor.emhass_shadow_weather_irradiance` / `_cloud_cover` / `_temperature` | Hourly Open-Meteo irradiance (W/m²), cloud cover (%), and temperature (°C) | — |

These are Home Assistant states for your automations, not writes to the inverter.
The forecast and weather sensors help assess forecast errors: they have a
`state_class`, so HA retains their hourly statistics indefinitely. A
“Statistics graph” card with `sensor.emhass_shadow_pv_forecast_day_ahead` and
`sensor.inverter_pv_power` shows how much the solar forecast missed
on each day. The value changes at every replan, shortly after the hour starts.

#### Example: tell the neighbours about an outage

The automation below sends a Telegram message when the grid goes down and when
it comes back. It needs the Telegram bot integration in Home Assistant;
replace `binary_sensor.grid` with your grid sensor (`on` — the grid is
available). Outages shorter than two minutes are not reported. Switch the
automation off before you open the breaker yourself: the sensor cannot tell
your breaker from a grid fault.

```yaml
alias: Grid outage message
mode: queued
triggers:
  - trigger: state
    entity_id: binary_sensor.grid
    from: "on"
    to: "off"
    for: "00:02:00"
    id: down
  - trigger: state
    entity_id: binary_sensor.grid
    from: "off"
    to: "on"
    for: "00:01:00"
    id: up
conditions:
  - condition: template
    value_template: >
      {{ trigger.id == 'down' or
         (trigger.to_state.last_changed - trigger.from_state.last_changed).total_seconds() >= 120 }}
actions:
  - action: telegram_bot.send_message
    data:
      message: >
        {% set at = as_local(trigger.to_state.last_changed).strftime('%H:%M') %}
        {% if trigger.id == 'down' %}
        🔴 Света нет с {{ at }}.
        {% set usual = state_attr('sensor.emhass_shadow_outage_stats', 'typical_text') %}
        {% if usual %}Обычно отключают на {{ usual }} (это статистика, не обещание).{% endif %}
        {% else %}
        {% set m = ((trigger.to_state.last_changed - trigger.from_state.last_changed).total_seconds() / 60) | round | int %}
        🟢 Свет есть с {{ at }}. Не было {{ m // 60 }} ч {{ m % 60 }} мин.
        {% endif %}
```

### Notifications

A single persistent notification, “Solar Reserve — battery plan”, is updated at
the daily run, when the grid state changes, after a manual replan, and when
a scheduled replan writes to the inverter or fails to write.

### Files

The primary storage location is `/data`. Automatic copies in `/share/emhass_shadow`
are no longer created. Logical filenames:
`hourly_audit.jsonl` (hourly history), `outages.sqlite` (outage
log), `forecast_log.jsonl` (issued forecasts), `models/` (models),
`retrain_state.json`, `drift_state.json`, `hardware.json`, `tuning.json`,
`metrics.jsonl`, `shadow_reports/` (each day's report), `weather_archive/`
(weather snapshots from the last 7 days), `solcast_cache.json` (the last
Solcast download, only when Solcast is set).

Hourly history, issued forecasts, weather history, metrics, training state,
reports, and weather snapshots are stored losslessly in gzip (`.jsonl.gz` / `.json.gz`). Legacy uncompressed
files are also readable. Known files are automatically converted to the
compressed format at startup. Writes are published atomically: the new file is synced first,
then replaces the primary file, and the original uncompressed copy is removed. If the two
formats contain different data, the old file is retained for investigation rather than deleted.

**Training history is not truncated:** all seasons, values, UTC timestamps,
and flags for quality, outages, and solar curtailment are retained. Weather-source
isolation, older models, and the last working model version are preserved. The dashboard and
training code read compressed files directly. To roll back to an older add-on version that
does not yet support gzip, decompress these files first. Their contents
still use the same JSON/JSONL format.

The working forecast log covers 45 days. Older issues move to compressed
UTC day files in `/data/forecast_archive/` before the working log is replaced.
Issued forecasts and daily metrics have no age limit. Charts, history and
diagnostic exports include archived forecasts. Disk usage and export size grow
over time. The operational weather archive covers 7 days. The latest weather snapshot
is always retained. Daily reports are compressed without deleting history.
Restarting does not restore an outdated seed over an existing
compressed file. At startup, old exported copies and seed data are checked against
primary storage. Missing hours from the seed history are added, identical copies
are deleted only after verification, and differing older versions are retained in compressed form
under `/data/legacy_imports/share/`. Current measurements take precedence over conflicting older rows. If migration fails, the source file remains
for another attempt. Unknown files and symbolic links are not removed.

The seed outage database is deleted only after verifying that its tables and records
already exist in the primary SQLite database. A differing closed version is archived.
Databases with WAL files stay in place. The working SQLite database format and reserve algorithm
are unchanged. Current and previous working models are retained for recovery.

---

## Detailed logic

### 1. Data and data quality

Each calculation appends to the hourly audit: time-weighted hourly mean
power, SOC, grid export, solar elevation, and grid status.
Each hour receives quality flags:

- **For load** — an hour with an outage or unknown grid status is excluded
  from model training because consumption during an outage is distorted.
  Exception: if the whole house is on the backup output (backup load is
  ≥ 95% of total load during normal hours), an outage does not disconnect
  any loads, so those hours remain in training.
- **For solar** — only daylight hours (solar elevation above 10°) are used,
  and hours with **curtailed** PV are excluded: nothing is exported, the
  house does not take more than the sun gives (no draw from the grid or the
  battery above 0.1 kW and 10% of the load), and the battery is full
  (SOC ≥ 95%), charging current is reduced near full charge (SOC ≥ 90%,
  charging, no import), or charging reaches 90% of maximum power. With
  export disabled, the inverter reduces generation in these hours, so the
  measurement understates the available power.

### 2. Forecasts

- **Weather** — Open-Meteo (no API key): 48 hours ahead and 48 hours back.
  Without internet access, the latest archived snapshot is used, and the
  report flags this.
- **Load** — LightGBM quantile models (P10/P50/P90). Features: hour, day of
  week, weekends, your holidays (`load_holidays`), load one day and one week
  ago, daily and weekly means, yesterday's temperature and the temperature
  forecast, and forecast horizon (1–24 h). It also uses seasonality after
  a year of history.
  The second day's forecast is based on the first day's predictions.
- **Solar** — a model of the fraction of clear-sky power (pvlib using the
  site's coordinates and panel orientation), based on forecast cloud cover,
  irradiance, and temperature. Exactly zero at night. Generation in the
  hour [H, H+1) is matched to Open-Meteo irradiance labelled H+1
  (Open-Meteo reports the mean over the preceding hour). Solar position and
  clear-sky power are evaluated at the middle of the hour. Before 0.15,
  the model received the preceding hour's irradiance: the morning forecast
  was almost zero while the panels were already generating. After the
  update, the solar model is retrained once from scratch (the
  `pv_quantiles_v2` directory). A simplified forecast is used until then.
  Panel orientation and capacity are stored in the model during its first
  training. If you change them in the settings (or autotuning accepts
  reliably learned geometry), the solar model is retrained with the new
  geometry on the next calculation, without waiting for the schedule.
- Until models are available, a simplified forecast is used: hourly means
  for the same day of the week, so a commercial site's weekends do not
  dilute its weekdays, and clear-sky power adjusted for cloud cover. The
  report explicitly identifies this fallback.

### 3. Self-learning

- **Daily load correction.** Every forecast is logged. Forecast–actual
  pairs from the last two weeks are used to shift load P50 by hour of day
  and adjust its P10–P90 interval to achieve about 80% coverage. The
  correction is tied to the model version and starts accumulating again
  after a model update. Solar has no such correction: on live data it made
  the solar forecast worse.
- **Solar right now (nowcast).** The latest two complete daylight hours
  are compared with what was forecast for them, and the ratio scales the
  solar forecast for the next four hours, fading linearly to no correction.
  It catches cloud the weather model missed. It is measured at most once in
  four hours; replans in between keep the same measurement. Hours where the
  inverter throttled solar for lack of a sink are not measured, and the
  ratio is bounded to 0.2–1.5.
- **Snow on the panels.** An hour with at least 1 cm of Open-Meteo snowfall
  onto a lying cover (≥ 1 cm) covers the array. From there the covered share
  follows the NREL model (`pvlib.snow.coverage_nrel`): while it is warm or
  bright enough, the snow slides off by 0.197 · sin(tilt) of the array per
  hour, so steep panels clear in hours and flat ones in days; arrays of
  different tilt are weighted by their kWp. The solar forecast of each hour
  is cut by that share instead of being closed outright. The depth of the
  snow is unknown, so the scenarios part ways: P50 lets light through the
  covered share by the depth of the layer (the snowfall summed since it
  covered the array, exp(−depth / 1 cm), an estimate). Until an unrestricted
  daylight reading confirms cover, P50 uses at most 1 cm of effective depth.
  P10 has no sun while snow remains. P90 initially assumes clear panels. Measured production
  overrules the model: a daylight hour that produces at least half of the
  snow-free forecast and at least 0.3 kW proves the panels clear at once, and
  an hour that should have given 0.6 kW or more and gave under a tenth of it
  keeps the forecast closed. If production is not measured at all, nothing is
  cut. Covered hours are marked `snow_cover` in the audit and are excluded
  from training, calibration and the nowcast.
- **Every solar correction is checked.** Each run logs what the daily
  correction, the snow closure and the nowcast made of the forecast they
  received, also while one is switched off. Once the hours are measured,
  the forecast before and after each correction are compared (P10/P50/P90
  quantile loss, last two weeks, only the hours the correction changed). A
  correction that made the forecast more than 2% worse, steadily from hour
  to hour rather than on one bad day, is switched off; it comes back as soon
  as what it would have done is no worse. With fewer than 24 changed hours
  over 3 days the previous decision stands (on at first). Load corrections
  are not checked this way.
- **Ensemble spread.** Each run reads the ECMWF ensemble from Open-Meteo
  (51 variants of the radiation forecast, refreshed at most every 3 hours,
  about 4 calls of the free tier per download) and logs how far the variants
  disagree in every plan hour. Open-Meteo keeps no history of ensemble
  forecasts issued in advance, so this is learned from the add-on's own log
  only and changes nothing at first. After 7 measured days the P10–P90
  half-widths may be scaled by (spread / typical spread)^k, bounded to
  ×0.5–×2.5 around the unchanged P50: k is chosen on the older half of the
  last two weeks and kept only if it lowers the P10/P90 loss on the newer
  half by at least 1%, steadily (two standard errors). Rechecked every run.
- **Drift.** Bias above 25% or interval coverage below 60% over a week
  triggers retraining ahead of schedule.
- **Retraining** (`retrain_interval_days`). A new model
  replaces the current one only if it performs at least as well on recent
  days. It is then refitted on the full history, with more weight given to
  recent data.
- **Throttled solar hours as lower bounds.** Hours where the inverter
  throttled solar for lack of a sink (battery full or charging at its limit,
  no export) are not dropped from PV training: P10 and P50 learn them as
  "at least what was measured", P90 learns from exact hours only and never
  sits below P50. Dropping them hid the hours that came out sunnier than
  forecast and biased the model low, most in winter. A model trained the
  old way is rebuilt once at the next retrain, without the comparison.
- **Sun position.** The solar model sees the sun's elevation and azimuth
  in the middle of each hour, besides the hour of day, so it can learn the
  hours a tree or a building shades the panels. A model saved before keeps
  its own feature list and keeps working until a retrained one beats it.
- **Hardware estimates from data** (weekly): battery capacity and
  efficiency from deep cycles, observed charge/discharge power, the hourly
  critical-load profile, and panel orientation. Orientation is considered
  reliable only with ≥ 20 sunny days, a fitting error ≤ 15% of peak power,
  and a difference from the configured values of no more than 45° in
  azimuth and 20° in tilt.
  A battery change (a module removed or added) is detected automatically:
  if energy per 1% SOC in recent cycles differs from earlier cycles by
  more than 15%, and this is seen in most cycles on each side of the
  change, capacity is learned only from cycles after the change rather
  than from a mixture of two battery configurations. Until enough new
  cycles are available, the configured capacity is used.
- **Margin selection from history** (daily): the last two weeks are
  replayed in a battery simulator for each allowed margin above the
  reserve (+0/+1/+2 h). Candidates are compared first by energy not supplied
  during outages, then by curtailed solar, then by cost.
- **Plan vs actual.** Each completed day is recalculated retrospectively.
  The import difference is split into forecast error and execution error.
  The replay covers the same 48 h as the plan (using the report's forecast
  for the following day), and the planned figures include the overnight
  margin.

Learned values are only displayed while **`autotune`** is disabled. When
it is enabled, the add-on applies capacity and efficiency estimates that
pass all checks, power limits only when they increase, reliable panel
orientation, the critical-load profile, and the selected margin within the
chosen priority's limits.

### 4. Outages: an active series or a quiet period

Outages tend to come in series. Once they start, more tend to follow.
Two quiet weeks mean that the series has ended. Outages are logged using
`entity_grid_status`. The load sensor is used to establish that the
recorder was running, so gaps in history are not treated as outages.

- **Active series** — the last outage was no more than `outage_memory_days`
  days ago (14 by default), or an outage is in progress. Reserve = critical
  load (P90 during outages) × outage duration within the series (P90 by default, P95 in `resilience`
  mode, and P80 in `economy`) + the additional margin.
  Outages separated by less than 30 minutes of restored power are treated
  as one: a few minutes of grid power cannot recharge the battery, and
  otherwise an intermittent grid would split outages into short events
  and understate their duration. An outage whose recording ended abruptly
  (the inverter shut down, often because the battery ran out) is counted
  with the recorded duration as a lower bound. Otherwise, an insufficient
  reserve would hide the very outages it failed to cover. During hours
  when the series has produced outages (≥ 3 outages over ≥ 2 days), the
  reserve is at least the energy needed for a typical outage. Solar during
  a potential outage window reduces the reserve using the pessimistic
  forecast (P10). Immediately after grid power returns, the reserve is
  restored from the grid at any tariff.
- **Quiet period** — the plan maintains only the minimum SOC and
  any minimum runtime you configured (`reserve_cold_start_hours`).

**SOC floor = reserve.** The plan uses the forecast and prices to decide
how much additional energy to keep for the evening and night.

**Runtime** in the notification means how many hours the battery can supply
critical load right now without grid power or solar.

**An outage is in progress.** During an outage, the inverter discharges the
battery to its shutdown SOC regardless of the zone settings. Only the load
can be controlled. The add-on calculates:

- how long the outage has already lasted (grid interruptions separated by
  less than 30 minutes of restored power count as one outage).
- how much longer it may last, using outages in the series that lasted
  longer: a typical estimate (median) and a conservative estimate (the
  priority's quantile, P90 for `balanced`). If the current outage has
  already outlasted every outage in the series, it looks one hour ahead
  and recalculates every 30 minutes.
- how long the battery can last at the household load observed during
  outages, allowing for the pessimistic solar forecast.

If the battery cannot cover the conservative estimate, the notification's
first line says how many kilowatts to reduce the load by, and
`binary_sensor.emhass_shadow_save_battery` turns on. You can use it to
trigger automations, such as switching off a water heater or space heater.

### 5. Plan

A MILP optimizer (EMHASS, CVXPY + HiGHS) plans 48 hours ahead in hourly steps:

- Load and solar use P50 (load with the daily correction). Excess solar is
  curtailed because grid export is disabled.
- The plan uses `tariff_cheap_price` during `tariff_cheap_windows` and
  `tariff_normal_price` otherwise. Without a tariff, it uses a single price.
- The hard lower bound is the SOC floor (reserve) at the end of every hour.
- The plan accounts for charge and discharge efficiencies, power limits,
  and capacity adjusted for battery state of health (SoH).
- Energy remaining at the end of the horizon is valued slightly below the
  cheapest electricity, so solar is always stored, while grid electricity
  is not bought just to leave energy at the end.

As a result, with an overnight tariff, the battery **charges overnight to
cover the daytime deficit** and discharges during the day. With a single
price, it **does not charge from the grid at all** (a charge/discharge cycle
loses about 10%). By sunrise, the battery **discharges to the reserve** to
make room for solar.

**Automatic solar forecast selection.** At retraining, the extended weather
model competes with the standard model on held-out measurements. It needs
at least 24 hours across seven days, over 5% less mean absolute error, a win
on a majority of days and no increase in quantile loss. The winner still
has to pass the existing comparison with the installed model.

Between retraining runs, the add-on compares the original forecast, the
weighted blend and the corrected blend for 1–4 h and 5–24 h separately.
It scores each measured hour once per horizon over the last 14 days.
The same minimum sample, daily majority and error improvement apply.
When evidence disappears, the original forecast takes over. A blend can
only change P50 within the existing P10–P90 band. Stale weather, fallback
operation and snow losses keep the original forecast. Historical errors
from another location or panel configuration do not qualify.

**Overnight charging for the priority scenario.** With a cheap tariff window,
the owner’s priority determines the solar scenarios available for charging.
Load stays at P50. The risk signals are an active outage series or current
outage, charge within 10 percentage points of the highest required reserve
in the next 24 hours or lower, and uncertain solar input. The latter means
stale or insufficient data, or a spread above 50% of the source mean
(with a 1 kWh denominator floor). These are policy thresholds, not probabilities.

| Priority | Normal | More cautious |
|---|---|---|
| `economy` | P90 | P50 for any risk signal |
| `balanced` | P50 | P10 for two or more signals |
| `resilience` | P10 | P10 throughout |

The reserve floor and BMS calibration remain separate constraints.
To compare archived forecasts and simulate charging offline, run
`python addon_emhass_shadow/tools/pv_replay.py output/*.zip` from the
repository root. The 14-day replay uses historical load forecasts and
reserve floors, the current array geometry, hourly grid status and
previous-day weather. For sites with tariffs disabled, the night test
alone assumes a 23:00–07:00 window and import prices of 1 and 2.
Matched days reset SOC to the preceding hour's measured mean. Continuous
runs carry it forward. The report lists infeasible days separately.

For the hours until the next cheap night, the difference between the
scenario and the central forecast is subtracted from the central plan.
If the battery would fall below the floor in that scenario, it charges
more overnight (a margin), but no more than the room below 100% left by the
central solar forecast. If there is surplus energy, the overnight zone
is lowered to the required level: the house draws as much as it needs from
the battery overnight, whether for a heater or a car, and buys less
that night when a sunny day is expected. Energy that the plan buys tonight
for later days is not affected. Example (31 kWh battery, 15 kWh daily load,
8 kWh solar, 40% in the evening): overnight target `economy` 35%, `balanced`
50%, `resilience` 70%. On the night of 23 November, with the battery at 95%:
40 / 55 / 90% — the house uses the battery overnight instead of holding it
at 95%.

It does not buy energy for the following day a night early: both nights
have the same price, and with equal prices the plan buys as late as
possible, using the energy already in the battery first. In the model,
each successive hour is a fraction of a percent cheaper, for a total
difference of 0.2% over 48 h. This breaks ties. The cost calculation uses
the actual prices.
Overnight recalculations therefore do not add the margin again to energy
already charged: before 0.17.2, the overnight target could reach 85–95%
where 50–60% was sufficient.

### 6. Translating the plan into inverter settings

The inverter is controlled through time-of-use (TOU) programs: each zone
has a start time and Batt%, which serves as both the **discharge floor**
and the **grid-charge target**.

- A **charge target** (above the current SOC) is set only for a zone that
  lies entirely within cheap hours. Other zones receive a discharge floor.
  “Entirely” refers to the zone's full window, even while it is already
  active: the written value remains in the inverter until that zone's
  next start. A 22:00–24:00 zone with cheap hours starting at 23:00 does not
  receive a battery-hold setting at 23:xx. Otherwise, the next day at the
  expensive 22:00 hour, the house would draw from the grid despite having
  a charged battery (as happened before 0.17.9).
- **`day_zone_strategy: flat`** (default): all zones outside cheap hours
  receive **the same floor** — minimum SOC, or the reserve during an
  outage series. The inverter does not discharge the battery below a
  zone's Batt%. Any higher setting would make the house buy daytime grid
  power while the battery is still charged. With one daytime price, there
  is no reason to save energy for another hour of the day. A cheap zone
  without charging holds its plan minimum, so the battery is held
  overnight.
- **`ladder`**: each zone's floor is the minimum planned SOC within its
  window, so the battery follows the hourly trajectory closely. This only
  makes sense when there is an expensive peak within the day.
- Solar charging needs no target: on Deye, the zone SOC does not limit
  charging from the panels.
- The **current zone** is calculated from its remaining hours and measured
  SOC, and cannot request more than the measured SOC, except for a cheap
  zone or the reserve.
- The **reserve** is the lower bound for every zone: the highest reserve
  within its window.
- Targets are rounded **up** to the inverter's step (`tou_soc_step_pct`).
- The **grid-charge flag** (if its template is configured) is enabled only
  when a zone falls within cheap hours, when SOC is significantly below
  the outage-series reserve (by more than 2 percentage points), or during
  BMS calibration. A reserve at minimum SOC does not enable grid charging:
  the inverter maintains this level itself, and BMS readings near the
  floor fluctuate by a percentage point, which would toggle the flag on
  every recalculation. For a `select`, the add-on finds the options
  automatically: `Grid` / `Disabled` on Deye, while preserving generator
  charging (`Generator` ↔ `Both`). For nonstandard names, use
  `tou_grid_charge_on_option` / `tou_grid_charge_off_option`.
- If the optimizer cannot meet the floor (for example, the reserve is
  higher than the battery can charge in time), the add-on writes the reserve floors.

### 7. BMS calibration

The BMS counts SOC through a shunt and corrects it at full charge. The counting error grows between full charges. If the battery has not
reached 100% for longer than `calibration_interval_days` (14 by default),
the add-on charges it to 100% during the next overnight window: the
tariff's cheap hours, or 00:00–07:00 without a tariff. The plan receives a
100% floor at the end of the window, and the zones lying wholly inside the
window receive a 100% target with grid charging enabled (a zone that only
overlaps it would charge at the day price outside the window). While no zone
lies wholly inside the window, nothing is planned and the report says the
calibration is postponed: move the zone boundaries to the start and the end of
the cheap hours. A full charge from solar, your automation, or
a previous calibration resets the timer. Once SOC reaches 99% (or the
maximum SOC if it is lower), the next recalculation ends calibration.
Disable it with `calibration_charge_enabled`.

### 8. Deferrable loads

For each load in `deferrable_loads` (water heater, washing machine, pump:
power, operating hours, time window), the add-on selects the best start
time: first hours when the plan expects **solar curtailment** (this energy
is free), then hours with surplus solar. The result appears on the
dashboard, in the notification, and, with `publish_sensors`, in a sensor.
The default `recommend` mode leaves switching to your automation. In
`observe`, the dashboard shows what the controller would do. The optional
`surplus` and `schedule` modes can operate a switch or climate entity even
when inverter writes are off. Set the actual fixed power, minimum SOC,
battery energy budget, delay and cooldown before enabling either mode.

For partial backup, provide a dedicated UPS power sensor or set both load
fields to the whole-house sensor and enter `ct_power_pairs` in watts,
external first, internal second, one pair per phase separated by commas.
For example, `sensor.ext1 sensor.int1, sensor.ext2 sensor.int2`.
The autonomy estimate uses backup power. Choose `backup_layout: flexible`
only if **all** non-UPS loads can be omitted from the baseline forecast.
Use `partial` to keep them in the normal forecast. CT pairs are optional.

---

## Settings

The add-on settings show only decisions for the owner: apply mode, reduced inverter writes,
notifications, sensor publishing, minimum SOC, tariff, priority mode,
autotuning, panel capacity, weather model, and deferrable loads.
All settings are available on the dashboard. Manually saved values take
precedence over built-in values. Clearing a field does not trigger
discovery or populate it from an old cache. Saved settings are no longer
automatically pruned.

Settings are on a separate Settings tab. Under Add-on settings, the first
group, **Weather and forecasts**, contains the Open-Meteo model selector.
It is followed by the site, panels, battery with BMS calibration, inverter
control, tariff and planning, reserve, deferrable loads, training and
history, and application operation.

Under **Flexible loads**, you can add an appliance, enter its name, power in
kW, duration in hours, and an optional `HH:MM-HH:MM` window, then click
Save. Removing the last appliance saves an empty list. These are the same
`deferrable_loads` as in the add-on configuration, with no separate store.
Sensors are edited in the adjacent entity card and grouped by purpose.

After an update, values that previously existed only in `discovery.json`
must be confirmed again through discovery or entered manually. The cache
file is not deleted, but it no longer controls bindings. Explicitly saved
bindings are preserved.

No restart is needed after saving: changes take effect on the next
calculation. The add-on reads settings from Supervisor rather than from
the file that Supervisor updates only at startup.
Groups:

- **Site:** `latitude`, `longitude`, `time_zone`, `panel_kwp`,
  `panel_tilt_deg`, `panel_azimuth_deg`. The add-on has no built-in location:
  left empty, latitude, longitude and time zone come from the Home Assistant
  settings (home location and time zone), marked “auto · Home Assistant” in
  the panel. Values you enter win. Without a location in either place, the
  add-on does not plan and asks for one. When the location moves by more
  than 2 km, the weather history is downloaded again for the new place and
  the solar model is rebuilt on it at once, without comparison with the old
  one.
- **Battery and inverter:** `capacity_kwh`, `min_soc_pct`, `max_soc_pct`,
  `charge_efficiency`, `discharge_efficiency`, `max_charge_kw` (for grid
  charging, the grid-charge current limit), `max_discharge_kw`,
  `entity_battery_soh`, `tou_zones`, `tou_soc_step_pct`.
- **Tariff:** `tariff_enabled`, `tariff_cheap_windows` (for example,
  `00:00-07:00`, with commas between multiple windows),
  `tariff_cheap_price`, `tariff_normal_price`.
- **Priority:** `priority_mode` (`economy` / `balanced` / `resilience`) —
  the allowed solar scenarios for overnight charging and the reserve held during an
  outage series (covering 80 / 90 / 95% of outage durations).
- **Outages and reliability:** `outage_memory_days`,
  `reserve_cold_start_hours`, `reserve_pv_aware`.
- **Control:** `apply_mode`, `reduce_inverter_writes`, `optimizer_enabled`, `day_zone_strategy`,
  `replan_minutes`, `run_time`, TOU entity and charge-flag templates.
- **BMS calibration:** `calibration_charge_enabled`,
  `calibration_interval_days`.
- **Training:** `retrain_enabled`, `retrain_interval_days`, `autotune`,
  `load_holidays`, `history_backfill_days`, `history_statistics_days`.
- **Other:** `deferrable_loads`, `publish_sensors`, `notifications`.

---

## Several inverters and PV arrays

One site has a common load, one plan and the same charge targets for every
inverter. In **Settings → Inverters and arrays**, choose how settings reach
the inverters and how batteries are connected. These are separate choices.

- **Shared battery** (`battery_layout: shared`, default). Enter the full
  capacity once and select the primary inverter's SOC sensor.
- **One battery per inverter** (`battery_layout: separate`). Enter the
  primary pack's capacity in `capacity_kwh` and each additional pack's
  capacity in its own `extra_inverters` entry. Each needs a distinct
  `entity_battery_soc` in percent. Review the primary capacity when
  switching modes. The planner adds capacities and weights SOC by capacity.
  A 10 kWh pack at 60% and a 30 kWh pack at 20% hold 12 kWh out of 40 kWh,
  so site SOC is 30%. A missing or invalid live reading stops a new plan
  and writes. Existing inverter settings stay in effect.

Power limits, efficiency, SOH and reserve settings apply to the whole site.
A combined SOC can hide an imbalance. Each inverter still uses the same
targets. This mode assumes the packs supply the same load. If one meter
already measures the entire house, enter that reading only once.

**Topology** (`inverter_topology`):

- `single`: one inverter.
- `parallel`: the add-on writes to the master inverter only; the others follow
  it, for example in a parallel system.
- `independent`: the add-on writes the same zone settings to every inverter.
  Every inverter then needs its zone templates, and the grid-charge flag
  template must be set on all of them or none.

Extra inverters go into `extra_inverters` (name, sensors and zone templates).
The first inverter, "Инвертор 1", is the main set of settings. With a shared
battery every extra inverter needs at least one power sensor (load, PV,
battery or grid).

**How sums are formed.** Load, critical load, PV, battery and grid power are
summed over the inverters, and so are the increments of the export counters.
Grid status, grid voltage, outdoor temperature and the SOC floor entity
come from the master. An empty sensor field does not
take part in the sum. If a configured sensor has no value in an hour, the sum for
that hour is missing: there are no partial sums. Changing the set of inverters
rebuilds the audit history of the affected rows. A load or PV model trained on
another set of inverters is never used: the plan runs on the simpler fallback
forecast until a model of the current set is trained.

**What blocks writes.** The run still plans, but writes nothing and says why
when: the inverter settings break a rule the settings page enforces (for
example, after an edit in the Supervisor Configuration tab); a zone or
grid-charge flag of any inverter is unreadable; zone start
times differ between inverters in `independent` mode (the add-on never writes
zone times); or, in shared battery mode, the inverters' SOCs differ by more than 3 percentage points
(more at high battery power, since the sensors are polled at different moments)
for two runs in a row, which usually means separate batteries. Writes go out in one
pass, followed by one read-back after a pause. In `independent` mode each
unconfirmed value gets one retry; there is no rollback. When inverters
share a battery in `independent` mode, each full planning run compares the
SOC targets and grid-charge states of the inverters. If they disagree, the
add-on corrects only the values that differ from the common plan, even for
a future zone, a small SOC difference or a battery with ample charge.
Already aligned zones retain the usual write-saving rules. Event-triggered
reserve updates keep their narrower scope. Start times are checked only.

If an option cannot be selected or a retry limit has been reached, the
affected shared zone is skipped for all inverters and the error is reported.
Grid charging is enabled only after all required SOC reductions for that zone
are confirmed. Device commands are separate, so a communication failure can
still leave the inverters out of sync until a later successful run.

**Discovery.** The automatic search lists every compatible inverter. Tick the
ones that share the battery, pick the master (by default the first one with
zone templates) and the topology, review the values and save. Discovery sums
the battery charge and discharge limits across the selected inverters. Saving
replaces the whole inverter set: the preview shows the topology, the extra
inverters with their sensors and the limits that will be saved, and warns when
the save would change the topology or remove extra inverters you configured.
An extra inverter you already have is recognised by its battery SOC sensor
(else its load sensor) and keeps its name; a new one is named "Inverter N", not
after the device. If the SOC readings of the selected inverters differ, the add-on
plans one shared battery regardless, so saving needs the explicit
"Save anyway — they share one battery" tick. In independent mode, if the
grid-charge flag was not found on every inverter, flag control is turned off.

For separate packs, use the manual inverter cards. Select **Add array** in
the matching inverter, enter kWp and tilt from horizontal, and pick a
compass direction or enter the exact azimuth clockwise from north.
Change the inverter in the array's dropdown to move it without retyping.

**PV arrays.** `extra_pv_arrays` adds arrays (name, kWp, tilt, azimuth; 180 = south, 90 = east, 270 = west) beside the main
array ("Поле 1", from the panel settings). The clear-sky production is summed over the arrays, so
an east plus west site gets a two-humped curve. Estimating the orientation from
data is turned off while the site has several arrays or inverters.

**Finding sensors.** Type part of the Home Assistant name or entity ID into
a sensor field. Multiple words can match in any order. Check the unit and
ID, then tap a result or use the arrow keys and Enter. Escape restores the
previous value. You can also enter an ID manually. Save to apply changes.

**MPPT power (optional).** Keep the station or inverter total in `entity_pv_power`.
Assign one distinct power sensor with hourly Home Assistant statistics (W or kW)
to each array. Use `panel_mppt` on the main array and `mppt` in each additional
array. Two or more sensors enable a shading map in Forecast. It opens on the
current three-month season at the site. Switch seasons to compare local hours
and the frequency of deficits, or select the 365-day overview to inspect
individual sectors. These are historical observations. A recurring deficit
can also reflect a fault or dirt.

The map and per-array model training skip days before the first hourly
mean reaching 1% of that array's rating. They retain shaded hours on
productive days. A later period without production is flagged separately
and excluded after seven observed days with zeros during at least two
hours of peer output at or above 10% of the peer's rating. Missing days
do not count and any production breaks the run. Array yield history is
unchanged. The map never subtracts power from the forecast.

For configured MPPTs, a diagnostics download includes `shading_map.json`
and, when available, `mppt_hourly_w.json` with the raw hourly means in watts.
Run `python tools/shade_lab.py ARCHIVE.zip` from the add-on directory to
replay the map offline. Older archives require a separate statistics file.

**When the grid was down longest.** During an active outage series with enough
history, each bar shows total downtime for one hour of the day across all
observed days, in station local time. Select a higher-risk interval above
the chart or tap one of its bars. The interval turns peach and the summary
shows its peak hour. For example, 6 hours offline from 19:00 to 20:00 over
30 days means the outages in that hour added up to about 6 hours across
those days. Future outages can occur at other times.

**Seasonal tilt.** Enable **Seasonal tilt** on an individual array and replace
the example dates and angles with your own. Choose at least two distinct
annual dates and angles from 0° to 90°. February 29 is unavailable. Each
position applies from local midnight until the next change, including
across New Year. For example, April 15 at 25° and October 20 at 60° keep
the array at 60° through April 14. The schedule describes the physical
installation for forecasts, training and shading. It does not move panels.

Use **Save with history** to date the start of a new schedule. **Just correct
settings** applies the schedule throughout the current installation period,
including past years. Seasonal transitions within a schedule do not reset
training. Disable the checkbox to restore the fixed tilt. The optional
settings are `panel_tilt_schedule` for the main array and `tilt_schedule`
for extra or archived arrays, e.g. `04-15=25,10-20=60`.

**Manual tilt.** Select **I adjust manually and confirm on the overview**
and set the initial tilt. The corresponding schedule has a `manual:` prefix,
e.g. `manual:04-15=25,10-20=60`. The overview shows a reminder three days
in advance. On or after the scheduled date, choose the actual day and confirm
one array or all due arrays. Until then the forecast keeps the last confirmed
angle. Confirmation refreshes the local forecast without writing inverter
settings or sending an HA notification. The tilt change log uses the MPPT
sensor ID or, if absent, the array name. Training skips the day of a manual
change because its exact time is unknown.

**Array installation dates.** Enter the local commissioning date in
**In operation since** (`panel_start` for the main array, `start` for the
others). Leave it blank for automatic detection when all arrays have
distinct MPPT sensors. Detection requires at least two arrays and evidence
of zero output while another array was producing. Check the suggested date
on the dashboard, especially after repairs. A manual date takes priority.

When you change the tilt, azimuth or an existing MPPT assignment, edit all
affected arrays before saving. In **Did the panels move?**, enter the first
local day of the new configuration for each array. **Save with history**
records the previous settings and updates **In operation since**. If you
are fixing a typo, choose **Just correct settings** to keep the same period.

Before a capacity-only change or removal, choose **Replace or retire** to copy
the old settings to **PV history** (`pv_history`). Enter the first date of
the new configuration in `until`. Update the current array or remove the
retired extra array. The same MPPT inherits the change date if its start
date is blank. Use **Add previous period** to enter earlier changes.

The station model skips change days and needs 24 usable daylight hours
under the current setup. Until then, the planner uses its physical forecast.
Older periods can contribute to training when their own panel geometry
improves forecasts on recent measurements. Historical measurements and
issued forecasts remain available. History marks the date of each change.

**History → Array yield.** Choose today, yesterday or a date for hourly kWh,
or compare the last 7 or 30 days (including today) by day. Use kWh/kWp to
compare arrays of different sizes. One MPPT reading shared by several strings
can only measure their combined yield. Keep each MPPT and the inverter's
production meter in Recorder. Use a meter covering exactly the same inputs.
Grid export and AC load energy measure different flows.

The MPPT column integrates the last recorded power over actual elapsed time,
split at local day boundaries and elapsed hours. Restricted output still counts.
A missing daylight interval or a positive reading held for more than ten
minutes makes the day partial. Single days show the recorded portion.
Multi-day comparisons use complete shared days and exclude change days
marked ◆. Specific yield uses the capacity installed on each day. The add-on
archives yesterday automatically and reads older days on demand. When only
hourly HA statistics remain, ≈ marks estimates without meter correction.

Meter check shows the difference between the hardware meter and the raw MPPT
sum for each inverter. Use Total Production where possible. A daily meter may
reset to zero in the first 15 minutes after local midnight, before it advances.
On complete, closed days with a valid meter and a difference within 3% of
metered energy, the yield column and chart scale that inverter's arrays by
the same ratio. Otherwise they retain raw values. This threshold cannot
establish the accuracy of individual inputs. The comparison is read-only
and independent of forecasting, battery planning and inverter writes.

With all arrays linked, retraining fits a separate model per array in the
background. The summed P50 competes within the station P10–P90 range on
the 1–4 and 5–24 hour horizons separately. Each comparison uses up to 14 days
of prior forecasts, at least 24 matched hours across seven days, a reduction
in mean absolute error of more than 5% versus baseline and wins on a majority
of days. If the set is unavailable, the other forecasts remain eligible.

The report carries `data.topology`, `data.inverters` (availability, notes and the
latest readings per inverter) and `data.pv_arrays`. The dashboard shows both
lists in the settings and a status per inverter.

---

## Dashboard

Select **Solar Reserve** in the Home Assistant sidebar.

- **Overview** shows live power flows, battery charge and grid status.
  The panel subscribes to Home Assistant sensor updates and falls back to
  polling. The planner keeps its own snapshot. The reserve and runtime
  estimates use the critical load at calculation time and assume no solar
  generation during an outage. The battery gauge estimates runtime at the current
  house load down to minimum SOC, accounting for discharge efficiency. It appears
  beside the power flow on screens at least 1024 pixels wide and below it on narrower screens.
- All tabs show grid status, the currently configured mode, the time of
  the last report, and warnings. Grid status older than 30 minutes is
  considered unknown. A plan is marked stale after the replanning
  interval plus 15 minutes. Confirmation refers to writes from the last
  report and does not mean that inverter values are checked continuously.
  Write errors remain visible after control is disabled until the next
  successful report.
- **Forecast** shows the daily energy balance, expected solar surplus
  before battery charging and a comparison with measured production.
  The chart and the hourly strip share one time axis. Swipe to scroll both
  on mobile. Temperatures and cloud cover come from the stored weather
  forecast when available. Use the arrows to browse local calendar days
  from the oldest logged forecast through tomorrow. The detailed chart
  retains the original forecast, measurements, charge plan and reserve.
- **Optimization** (**Plan** on mobile) shows the battery trajectory for
  24 hours or, when available, 48 hours. The cost comparison covers the first
  24 hours and uses a simulation without the battery as its baseline.
  Open **Full report** under **Why this plan?** for the complete explanation.
  Select a time zone in the inverter schedule to compare the current setting
  with the plan. The command journal shows what was actually sent.
- **History → Energy** shows charts and a balance for a local day, calendar
  week, month or inclusive date range. Open it from **Statistics** on the
  live flow card. Two rings show what powered the home and where solar
  production went. Above zero, the combined chart shows production (green),
  battery discharge (light blue) and imports (lilac). Below zero it shows
  home use (yellow), battery charge (blue) and exports (coral).
  In **Balance**, select a ribbon or device to inspect estimated routes
  based on hourly readings. The center shows battery charge and discharge.
  Their difference appears on the side. Routing does not change the meter
  totals. When readings are incomplete, rings and routes use only the
  intervals shared by all flows. Check coverage before comparing them
  with individual meter totals.
  For Deye via Solarman, today's overview and day totals use daily energy
  counters on the configured inverter. Other periods use hourly changes
  in lifetime counters from Home Assistant statistics. For gaps, the add-on
  checks hourly changes in daily counters before falling back to integrated
  power per direction. Five-minute charts show
  power-derived energy, so the points can differ from the meter total.
  A dash means missing data, an asterisk marks incomplete coverage and ≈
  marks estimates from old hourly means. Available flows remain visible
  even when the balance cannot be reconciled.
- **History** also shows daily data for 14 days, import savings
  and past recommendations. **Forecast before sunrise** shows the last forecast
  before the hour containing sunrise next to **Actual**. Missing daylight
  readings hide the full-day difference. Solcast totals require a forecast
  for every daylight hour. Curtailment losses are estimated only when all
  limited hours can be evaluated. The savings table compares the plan,
  a replay with measured solar and load, and meter readings over complete
  24-hour windows with uninterrupted grid power.
- **Learning** shows model status and automatic tuning.
  **Maintenance and diagnostics** lets you load history,
  retrain models and download a diagnostics archive. The archive contains
  the site's coordinates. API keys are removed.
- **Settings**: all parameters and sensors. Search matches names,
  help text, and parameter keys. Every parameter is visible. Help text
  expands with the **Details** button. Modified fields remain visible when filtering.
  A shared sticky bar saves or discards changes in both editors.
  Discarding restores the last loaded values without writing to HA.
- Tabs can be switched with ←/→ and Home/End. Russian and English,
  the mobile layout, and tap-to-open help remain available.
- Charts use bundled [Apache ECharts](https://echarts.apache.org) 5.5.1
  (Apache License 2.0). All JS files ship with the add-on so the interface works offline.
  Click the legend to toggle a series. Zoom with Ctrl+mouse wheel or a pinch gesture.

---

## Safety

- In shadow mode, the add-on writes only a notification to Home Assistant
  (and `sensor.emhass_shadow_*` sensors if you enabled them).
- In apply mode, it writes only zone SOC and configured grid-charge flags.
  The lower threshold helper is read-only. All SOC values are clamped to
  `min_soc_pct`…`max_soc_pct` and rounded up to the inverter's step. The
  add-on verifies each write by reading the value back.
- The add-on never switches loads on or changes other inverter settings.
- If you have your own automations that change zone SOC, such as weekly
  balancing, scheduled replanning in apply mode will overwrite them.
  It is better to leave BMS calibration to the add-on.

---

## Compatibility and limitations

- Inverters with time-of-use (TOU) programs: Deye/Sunsynk and similar.
  For another TOU inverter, configure the entity templates, number of
  zones, and SOC step. Inverters controlled through a power setpoint,
  such as Victron ESS, are not supported.
- Designed for sites **without grid export**: excess solar is modelled as
  curtailment.
- The first outage of a new series finds the battery without an outage
  reserve. This is intentional: the add-on does not hold a reserve for
  outages that have not occurred for two weeks.
- Forecast accuracy improves with history: actual-based correction in
  the first days, full models after a few weeks, and seasonality after a
  year.

### Ensemble V3 + ECMWF

With fresh weather and a trained station model, the planner uses a ridge
correction of solar P50 for leads of 1–4 and 5–24 hours. Each band needs 100
clean daylight observations across 21 UTC days within the working log.
The model uses irradiance, clouds, solar position and available forecasts
from MPPT, the weather challenger and Solcast. No Solcast account is needed.
Missing feeds are omitted per hour. The previous selector covers cold starts
and unavailable inputs. The current hour and longer leads retain their existing
forecasts. The correction stays within P10–P90. Snow and stale weather bypass V3.

In Auto mode, the next scheduled or manual PV retraining also trains a separate
solar model on historical ECMWF forecasts. It reuses the ECMWF weather feed
already fetched for the source comparison. Where both forecasts are available,
the planner blends V3 and ECMWF equally at first. After 30 matched daylight hours
across at least 7 UTC days in a band, each forecast gets a weight proportional
to `1 / (MAE in kW + 0.05)²` over the last 45 days. The result stays within
P10–P90. Missing ECMWF hours retain V3. Manual weather choices skip this blend.

Until V3 has its 21 days and 100 hours, hours 5–24 use an equal average of the
base model and ECMWF, bounded by P10–P90. In walk-forward tests on two station
layouts this cut the mean daily error by 11–13%. The first four hours and any
candidate already promoted for the plan stay as they are.

The Forecast tab compares V3 and the issued blend by mean absolute error
in watts. Each band counts only completed daylight hours with both forecasts
and a usable measurement, using the latest matching issue for each hour.
