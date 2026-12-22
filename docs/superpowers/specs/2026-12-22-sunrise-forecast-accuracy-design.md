# One fixed solar forecast per day

**Why.** The plan is recalculated every two hours, so the forecast on screen
keeps moving. The owner could not tell which forecast a day was judged by, and
an estimate that already contains measured hours looks better than it is.

**Decided with the owner**
- Each day has one fixed solar forecast: the last recalculation before sunrise.
  Later runs never change it.
- It is labelled "Forecast before sunrise", with the hour it was made, and is
  the same on the Solar today tile, the day chart, History and the accuracy table.
- The accuracy table shows it under the date it is about.
- The estimate that keeps moving during the day is labelled separately.

**Approaches**
- Freeze the forecast at midnight. Rejected: a run before sunrise is just as
  honest, because nothing has been produced yet, and it is fresher.
- Freeze it at 06:00. Rejected: in summer the sun is already up by then.
- Freeze it at sunrise. Chosen.

**Design**
- `charts.sun_cutoff`: runs log only their hour, so a run counts when that hour
  is before the one the sun rises in. Without a location or a sunrise, the
  cutoff is midnight's (`charts.day_cutoff`).
- `charts.day_forecast` takes the cutoff and returns `issued`, the local time of
  the run it used. Dark hours before a first night run count as zero.
- `daily.daily_stats` adds `pv_score` and `load_score` for each finished day.
  Curtailed and otherwise unusable hours stay out, as in training.
- Consumption is scored on the last forecast made by 00:00: by sunrise, part of
  the night's consumption is already known.
- A day without a run before sunrise gets no solar score and is labelled as the
  day's first forecast.
- `metrics.jsonl` keeps feeding plan-versus-actual and savings.

**Not included.** The schedule (`run_time`, `replan_minutes`), the forecast
models, inverter writes, and a breakdown of how a day's forecast changed.
