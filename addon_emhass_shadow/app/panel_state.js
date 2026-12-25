/* Display-only state derived from existing reports. Never controls devices. */
(function(root) {
  function number(value) {
    return typeof value === 'number' && Number.isFinite(value) ? value : null;
  }
  function summary(report, status = {}, now = Date.now()) {
    const r = report || {}, a = r.advisory || {}, reserve = r.reserve || {};
    const opt = a.optimizer || {};
    const issue = Date.parse(r.issue_utc);
    const ageMinutes = Number.isFinite(issue) ? (now - issue) / 60000 : null;
    const interval = number(status.replan_minutes) ?? 120;
    const stale = !!report && (ageMinutes == null || ageMinutes < -15 || ageMinutes > interval + 15);
    const gridAge = (now - Date.parse(status.grid_observed_utc)) / 60000;
    const grid = gridAge >= 0 && gridAge <= 30 && ['on', 'off'].includes(status.grid_state)
      ? status.grid_state : 'unknown';
    const mode = status.apply_mode === true ? 'apply' : status.apply_mode === false ? 'shadow' : 'unknown';
    const deferred = r.apply_deferred || {};
    const deferredCount = number(deferred.count) ?? 0;
    const writes = r.inverter_writes || {};
    let application = mode === 'shadow' ? 'shadow' : 'unknown';
    if (mode === 'apply' && report) {
      if (r.apply_mode !== true) application = 'pending';
      else if (a.apply_errors && a.apply_errors.length) application = 'error';
      else if (a.writes_paused === 'grid_down') application = 'paused';
      else if (Array.isArray(a.applied)) {
        // Held back (a stand-in plan lowers nothing) is not "nothing to change".
        if (a.applied.length) application = 'verified';
        else if (deferredCount > 0) application = 'deferred';
        else if (a.held_commands?.length) application = a.held_commands.every(c => c.kind === 'ample') ? 'ample' : 'held';
        else if (a.held_zones?.length) application = a.held_zones.every(n => a.ample_zones?.includes(n)) ? 'ample' : 'held';
        else application = 'unchanged';
      }
    }
    const criticalKw = number(reserve.critical_load_kw);
    const hours = number(a.autonomy_hours);
    const autonomyHours = criticalKw > 0 && hours != null && hours >= 0 ? hours : null;
    // HA state strings are preserved in the report; blank/unavailable is not 0%.
    const rawSoc = r.battery_now_pct;
    const batteryPct = number(typeof rawSoc === 'string' && rawSoc.trim() ? Number(rawSoc) : rawSoc);
    const curtail = opt.p_curtail_kw;
    return {
      hasReport: !!report, mode, application, grid, stale, ageMinutes,
      hasWriteErrors: Array.isArray(a.apply_errors) && a.apply_errors.length > 0,
      deferredCount,
      // Sends to the inverter's memory, only once the add-on writes to it.
      writesToday: mode === 'apply' ? number(writes.today) : null,
      writesWeek: mode === 'apply' ? number(writes.week) : null,
      batteryPct: batteryPct != null && batteryPct >= 0 && batteryPct <= 100 ? batteryPct : null,
      criticalKw, autonomyHours,
      energyKwh: autonomyHours == null ? null : Math.round(autonomyHours * criticalKw * 100) / 100,
      curtailedKwh: Array.isArray(curtail) && curtail.length && curtail.every(v => number(v) != null)
        ? curtail.slice(0, 24).reduce((sum, v) => sum + Math.max(0, v), 0) : null,
      reserveShortfallKwh: number(reserve.shortfall_reserve_kwh) ?? 0,
      reserveReason: reserve.regime && reserve.regime.active ? 'series' : reserve.reserve_kwh > 0 ? 'baseline' : 'minimum',
      floorRelaxed: opt.floor_relaxed === true,
      nightChargeKwh: opt.tariff_enabled ? number(opt.grid_charge_kwh_cheap) : null,
      calibrationWindow: (r.data && r.data.calibration || {}).window_local || null,
    };
  }
  const sum = values => values.reduce((total, v) => total + v, 0);
  const series = (values, n) => Array.isArray(values) && values.length >= n
    && values.slice(0, n).every(v => number(v) != null) ? values.slice(0, n) : null;
  function hourLeft(h, now) {
    const start = Date.parse(h.start_utc);
    return Number.isFinite(start) && Number.isFinite(now)
      ? Math.min(1, Math.max(0, 1 - (now - start) / 3600000)) : 1;
  }
  // The overview needs only PV. Missing load readings or an incomplete
  // morning history must not hide the forecast for the rest of today.
  function remainingSolar(day) {
    const now = Date.parse(day.now_utc);
    let ahead = 0;
    for (const h of day.hours) {
      if (h.past) continue;
      const p50 = number(h.forecast?.p50);
      if (p50 == null) return null;
      ahead += p50 * (h.current ? hourLeft(h, now) : 1);
    }
    return ahead;
  }
  // Today's sun, local midnight to midnight, from the day chart's hours: what
  // was produced in the past hours (the forecast where a measurement is
  // missing), the current hour's production so far plus the forecast for the
  // rest of it, and the forecast for the hours to come. Null when a figure is
  // missing: an unknown hour never counts as zero.
  function todaySun(day, now) {
    const hours = day && Array.isArray(day.hours) ? day.hours : null;
    if (!hours || !hours.length) return null;
    // The moment the figures were read, so the tile and the chart drawn from
    // the same answer agree however long the page stays open.
    now = now ?? (Number.isFinite(Date.parse(day.now_utc)) ? Date.parse(day.now_utc) : Date.now());
    let done = 0, loadDone = 0, loadAhead = 0;
    const ahead = {p10: 0, p50: 0, p90: 0};
    const starts = new Set();
    for (const h of hours) {
      const f = h.forecast || null;
      const p50 = f ? number(f.p50) : null;
      const loadForecast = number(h.load_forecast_kw);
      if (h.past) {
        const pv = number(h.actual_kw) ?? p50;
        const load = number(h.load_actual_kw) ?? loadForecast;
        if (pv == null || load == null) return null;
        done += pv; loadDone += load;
        continue;
      }
      const q = f ? ['p10', 'p50', 'p90'].map(k => number(f[k])) : [];
      if (q.length !== 3 || q.includes(null) || loadForecast == null) return null;
      let rest = 1;
      if (h.current) {
        rest = hourLeft(h, now);
        done += number(h.actual_kw) ?? p50 * (1 - rest);
        loadDone += loadForecast * (1 - rest);
      }
      ahead.p10 += q[0] * rest; ahead.p50 += q[1] * rest; ahead.p90 += q[2] * rest;
      loadAhead += loadForecast * rest;
      starts.add(Date.parse(h.start_utc));
    }
    return {
      producedKwh: done, aheadKwh: ahead.p50, pvKwh: done + ahead.p50,
      pvLowKwh: done + ahead.p10, pvHighKwh: done + ahead.p90,
      loadKwh: loadDone + loadAhead, loadDoneKwh: loadDone, loadAheadKwh: loadAhead, starts,
    };
  }
  // Today's battery: the lowest and highest charge from midnight to midnight,
  // measured for the hours gone (the plan where nothing was measured) and
  // planned for the rest. Null when an hour has neither.
  function todayBattery(day) {
    const hours = day && Array.isArray(day.hours) ? day.hours : null;
    if (!hours || !hours.length) return null;
    const values = hours.map(h => h.past || h.current
      ? number(h.soc_pct) ?? number(h.soc_plan_pct) : number(h.soc_plan_pct));
    if (values.includes(null)) return null;
    return {minPct: Math.min(...values), maxPct: Math.max(...values)};
  }
  // Hours without the grid today, among the hours gone. Null when one of them
  // was not observed: an unrecorded hour is not an hour with the grid up.
  function todayGridDown(day) {
    const hours = day && Array.isArray(day.hours) ? day.hours.filter(h => h.past) : null;
    if (!hours || hours.some(h => h.observed !== true)) return null;
    const seconds = hours.reduce((sum, h) => sum + (h.outage_seconds
      ? h.outage_seconds.reduce((n, [a,b]) => n + b - a, 0) : h.outage ? 3600 : 0), 0);
    return Math.round(seconds / 36) / 100;
  }
  // What the plan means for the owner's three questions (an outage, the sun,
  // the night charge) and what each TOU zone gets. Unknown stays null: a
  // missing figure is never shown as zero.
  function plan(report, today = null, now = undefined) {
    const r = report || {}, a = r.advisory || {}, reserve = r.reserve || {}, hourly = r.hourly || {};
    const opt = a.optimizer || null;
    const hasPlan = !!opt && Array.isArray(opt.zone_targets);
    // The zone values the add-on writes: the optimizer's, or the reserve
    // floors when it could not make a plan (pipeline.run does the same).
    const fromOptimizer = hasPlan && opt.floor_relaxed !== true;
    const targets = {};
    if (fromOptimizer) opt.zone_targets.forEach(z => { targets[z.n] = number(z.optimal_soc_pct); });
    const flags = {};
    (Array.isArray(a.grid_charge) ? a.grid_charge : []).forEach(g => { flags[g.n] = g; });
    const zones = (Array.isArray(a.programs) ? a.programs : []).map(p => {
      const current = number(p.soc_pct);
      const target = fromOptimizer ? targets[p.n] ?? null : number(p.recommended_soc_pct);
      const delta = current == null || target == null ? null : target - current;
      const flag = flags[p.n] || null;
      return {
        n: p.n, from: String(p.from || '').slice(0, 5), current, target,
        // New reports carry the actual write decision. Older reports only have targets.
        change: delta == null ? 'unknown' : a.ample_zones?.includes(p.n) ? 'ample' : a.held_zones?.includes(p.n) ? 'held' : delta > 0 ? 'raise' : delta <= -5 ? 'lower' : 'same',
        gridCharge: flag ? flag.desired === true : null,
        flagHeld: !!a.held_commands?.some(c => c.n === p.n && c.kind === 'flag'),
        reason: flag ? flag.reason || null : null, reasonEn: flag ? flag.reason_en || null : null,
      };
    });

    const criticalKw = number(reserve.critical_load_kw);
    const hours = number(a.autonomy_hours);
    const availableKwh = criticalKw > 0 && hours != null && hours >= 0 ? hours * criticalKw : null;
    const reserveKwh = number(reserve.reserve_kwh);
    const outage = {
      active: !!(reserve.regime && reserve.regime.active),
      reserveKwh, reserveHours: number(reserve.duration_hours), availableKwh,
      autonomyHours: availableKwh == null ? null : hours, criticalKw,
      covered: availableKwh == null || reserveKwh == null ? null : availableKwh + 1e-9 >= reserveKwh,
      holdUntil: reserve.hold_until_local || null,
      shortfallKwh: number(reserve.shortfall_reserve_kwh) ?? 0,
      now: a.outage_now && typeof a.outage_now === 'object' ? a.outage_now : null,
    };

    const pv = series(hourly.pv_p50_kw, 24), load = series(hourly.load_p50_kw, 24);
    const curtail = opt ? series(opt.p_curtail_kw, 24) : null;
    const total = kind => number((r[kind] || {}).p50);
    const solar = {
      pvKwh: pv ? sum(pv) : total('pv_forecast_kwh_24h'),
      loadKwh: load ? sum(load) : total('load_forecast_kwh_24h'),
      pvLowKwh: number((r.pv_forecast_kwh_24h || {}).p10),
      pvHighKwh: number((r.pv_forecast_kwh_24h || {}).p90),
      toHomeKwh: null, toBatteryKwh: null, curtailedKwh: curtail ? sum(curtail.map(v => Math.max(0, v))) : null,
      lowestSocPct: null, lowestSocUtc: null,
      tomorrowPvKwh: total('pv_forecast_kwh_day2'), tomorrowLoadKwh: total('load_forecast_kwh_day2'),
      window: '24h', producedKwh: null, aheadKwh: null,
      // What the app forecast for today, fixed at sunrise: the chart and the
      // history table show the same figure (charts.day_forecast).
      forecastKwh: null, forecastFrom: null, forecastIssued: null,
    };
    const starts = Array.isArray(hourly.starts_utc) ? hourly.starts_utc : [];
    // The plan's hours the figures below add up: the next 24, or the rest of today.
    let index = Array.from({length: 24}, (_, i) => i);
    const sun = todaySun(today, now);
    if (sun) {
      Object.assign(solar, {
        window: 'today', pvKwh: sun.pvKwh, pvLowKwh: sun.pvLowKwh, pvHighKwh: sun.pvHighKwh,
        loadKwh: sun.loadKwh, producedKwh: sun.producedKwh, aheadKwh: sun.aheadKwh,
        loadDoneKwh: sun.loadDoneKwh, loadAheadKwh: sun.loadAheadKwh,
        forecastKwh: number(today.forecast_kwh), forecastFrom: today.forecast_from || null,
        forecastIssued: today.forecast_issued || null,
      });
      index = starts.map((s, i) => sun.starts.has(Date.parse(s)) ? i : -1).filter(i => i >= 0);
    }
    const pick = values => Array.isArray(values) && index.length
      && index.every(i => number(values[i]) != null) ? index.map(i => values[i]) : null;
    const pvPlan = pick(hourly.pv_p50_kw), loadPlan = pick(hourly.load_p50_kw);
    const curtailPlan = opt ? pick(opt.p_curtail_kw) : null;
    solar.curtailedKwh = curtailPlan ? sum(curtailPlan.map(v => Math.max(0, v))) : null;
    if (pvPlan && loadPlan && curtailPlan) {
      // The site does not export: sun that is neither used nor curtailed charges the battery.
      const used = pvPlan.map((v, i) => Math.max(0, v - Math.max(0, curtailPlan[i])));
      solar.toHomeKwh = sum(used.map((v, i) => Math.min(v, Math.max(0, loadPlan[i]))));
      solar.toBatteryKwh = Math.max(0, sum(used) - solar.toHomeKwh);
    }
    const soc = opt ? pick(opt.soc_opt) : null;
    if (soc) {
      const low = soc.indexOf(Math.min(...soc));
      solar.lowestSocPct = Math.round(soc[low] * 100);
      const start = Date.parse(starts[index[low]]);  // soc_opt is the SOC at the END of its hour
      solar.lowestSocUtc = Number.isFinite(start) ? new Date(start + 3600000).toISOString() : null;
    }

    const chargeKwh = opt ? number(opt.grid_charge_kwh_cheap) : null;
    const charging = zones.filter(z => z.gridCharge && z.target != null);
    const gap = solar.tomorrowLoadKwh == null || solar.tomorrowPvKwh == null
      ? null : solar.tomorrowLoadKwh - solar.tomorrowPvKwh;
    const night = {
      state: !opt ? 'no_plan' : opt.tariff_enabled !== true ? 'no_tariff'
        : chargeKwh != null && chargeKwh >= 0.3 ? 'charge' : 'none',
      chargeKwh, marginKwh: opt ? number(opt.night_margin_kwh) : null,
      targetPct: charging.length ? Math.max(...charging.map(z => z.target)) : null,
      tomorrowGapKwh: gap,
      costDay: opt ? number(opt.cost_plan_day1) : null,
      savingsDay: opt ? number(opt.savings_day1) : null,
      scenario: opt && opt.night_scenario ? opt.night_scenario.pv || null : null,
    };
    return {hasPlan, fromOptimizer, zones, outage, solar, night};
  }
  // The full report's lines by subject, in a fixed order; a line that fits no
  // subject lands in "other", so nothing is ever dropped.
  const REPORT_GROUPS = [
    ['attention', /⚠️|^Внимание|^Ошибка|запись пропущена/i],
    ['forecast', /^(Нагрузка|Солнце|Завтра|Сегодня до|Снег|Ожидается снег|Погода)/],
    ['reserve', /^(Серия|Отключени|По журналу|Автономия|Пол SOC|Резерв|Подняла бы|Сеть |Идёт отключение)/],
    ['plan', /^(Оптимизатор|Ночной заряд|Целев|Зоны TOU|Записано|Инвертор|Изменений ждут|Отложено|Заряда с запасом|зона \d|Калибровк|Переносим|Заряд из сети|Экономия|Гибк)/i],
    ['learning', /^(Модели|Переобучение|Подбор|Железо|План vs факт|Самообучение|Прогноз солнца|Проверк)/],
  ];
  function reportGroups(text) {
    const lines = String(text || '').split('\n').map(line => line.trim()).filter(Boolean);
    const title = lines.length && !lines[0].startsWith('•') ? lines.shift() : null;
    const groups = {};
    for (const raw of lines) {
      const line = raw.replace(/^•\s*/, '');
      const hit = REPORT_GROUPS.find(([, pattern]) => pattern.test(line));
      (groups[hit ? hit[0] : 'other'] ||= []).push(line);
    }
    const order = [...REPORT_GROUPS.map(([key]) => key), 'other'];
    return {title, groups: order.filter(key => groups[key]).map(key => ({key, lines: groups[key]}))};
  }
  // The day chart's arrows: one day per press, never past the server's range.
  function clampDay(current, delta, range) {
    return Math.max(range[0], Math.min(range[1], current + delta));
  }
  // A past day's actual against its forecast, in whole signed percent.
  function diffPct(forecast, actual) {
    const f = number(forecast), a = number(actual);
    return f && a != null ? Math.round((a - f) / f * 100) : null;
  }
  // A finished day's sun against its forecast. When the inverter limited the
  // panels the measured total is not what they could give: no miss, just that.
  function solarMiss(forecast, actual, limitedHours, partial) {
    const f = number(forecast), a = number(actual);
    if (f != null && partial) return {partial:true};
    if (f == null || a == null) return null;
    if (limitedHours > 0) return {limitedHours};
    return {kwh: Math.round((a - f) * 10) / 10, pct: diffPct(f, a)};
  }
  // A day-chart reply: 'stale' when a newer request is out, 'error' when it
  // carries no day (a failed request), else 'show'. The reply's own day wins
  // over the one asked for: the server clamps the offset to the logged days.
  function dayReply(data, requestId, latestId) {
    if (requestId !== latestId) return 'stale';
    return data && Array.isArray(data.days) && data.days.length ? 'show' : 'error';
  }
  // The History tab's daily table: per day, how much of the consumption the
  // site covered itself and how far the sun was from its forecast; plus the
  // totals of the period. A total skips the days that lack the value.
  // Today is still running: its forecast is the sun tile's figure, with the
  // fixed one beside it, and it has no miss to show until it is over.
  function daily(days) {
    const list = Array.isArray(days) ? days : [];
    const ratio = (energy, load) => number(load) > 0 && number(energy) != null
      ? Math.round(1000 * energy / load) / 10 : null;
    const shares = d => ({
      autonomyPct: ratio(d.autonomous_kwh, d.autonomy_load_kwh),
      generationPct: ratio(d.generation_kwh, d.generation_load_kwh),
    });
    const total = key => {
      const values = list.map(d => number(d[key])).filter(v => v != null);
      return values.length ? Math.round(values.reduce((a, b) => a + b, 0) * 10) / 10 : null;
    };
    // Sum matched hourly energy before rounding, not daily percentages.
    const sum = key => list.reduce((a, d) => a + (number(d[key]) ?? 0), 0);
    return {
      rows: list.map(d => Object.assign({}, d, shares(d), {
        // A forecast made during the day already holds its measured hours.
        pvMiss: d.today || d.pv_plan_from ? null : solarMiss(d.pv_plan_kwh, d.pv_measured_kwh, d.pv_limited_hours, d.pv_partial),
      })),
      pvMaxKwh: Math.max(0, ...list.map(d => number(d.pv_measured_kwh) || 0)),
      totals: {
        days: list.length, loadKwh: total('load_kwh'), pvKwh: total('pv_measured_kwh'),
        gridKwh: total('grid_import_kwh'), lostKwh: total('pv_curtailment_loss_kwh'),
        gridDownHours: total('grid_down_hours'),
        autonomyPct: ratio(sum('autonomous_kwh'), sum('autonomy_load_kwh')),
        generationPct: ratio(sum('generation_kwh'), sum('generation_load_kwh')),
      },
    };
  }
  // Integrate specific yields with each day's installed capacity.
  function yieldComparison(arrays, days) {
    const single = days.length === 1;
    const sum = values => values.length && values.every(Number.isFinite) ? values.reduce((a,b)=>a+b,0) : null;
    const active = arrays.map((a,i)=>days.some(d=>!d.arrays[i].inactive));
    const shared = single ? days : days.filter(d=>!d.partial && !d.pv_change &&
      active.every((included,i)=>!included || !d.arrays[i].inactive));
    const rows = arrays.map((a,i)=>{
      const ratings = shared.map(d=>d.arrays[i].kwp ?? a.kwp);
      const values = shared.map(d=>d.arrays[i]);
      return {name:a.name, inactive:!active[i], kwp:active[i] && new Set(ratings).size===1 ? ratings[0] : null,
        raw:sum(values.map(v=>v.raw)), kwh:sum(values.map(v=>v.kwh)),
        specific:sum(values.map((v,j)=>v.kwh!=null && ratings[j]>0 ? v.kwh/ratings[j] : null))};
    });
    const used = rows.filter(r=>!r.inactive);
    const total = single && days[0].partial ? null : sum(used.map(r=>r.kwh));
    const specific = sum(shared.map(d=>{
      const capacity = sum(d.arrays.map((v,i)=>v.inactive?0:v.kwp??arrays[i].kwp));
      const energy = sum(d.arrays.map(v=>v.inactive?0:v.kwh));
      return capacity>0 && energy!=null ? energy/capacity : null;
    }));
    return {rows,total,count:shared.length,summary:{kwp:sum(used.map(r=>r.kwp)),raw:sum(used.map(r=>r.raw)),kwh:total,specific}};
  }

  function accuracy(days) {
    const rows = (Array.isArray(days) ? days : []).filter(d => d.pv_score || d.load_score);
    const recent = rows.slice(-7);
    const latest = Array.isArray(days) && days.at(-1)?.pv_period || '';
    const current = recent.filter(d=>!d.pv_change && (d.pv_period || '') === latest);
    const sample = key => key === 'pv_score' ? current : recent;
    const mean = (key, field) => {
      const values = sample(key).map(d=>number(d[key]?.[field])).filter(v=>v!=null);
      return values.length ? Math.round(values.reduce((a, b) => a + b, 0) / values.length * 10) / 10 : null;
    };
    const of = key => sample(key).some(d=>d[key])
      ? {errorKwh: mean(key, 'total_error_kwh'), coveragePct: mean(key, 'coverage_pct')} : null;
    const result = {rows, average: {days: recent.length, pv: of('pv_score'), load: of('load_score')}};
    if (latest) {
      const groups = new Map();
      for (const d of rows) {
        const error = number(d.pv_score?.total_error_kwh);
        if (d.pv_change || error == null) continue;
        const key = d.pv_period || '';
        if (!groups.has(key)) groups.set(key, {first:d.date, kwp:d.pv_kwp, count:0, sum:0});
        const group = groups.get(key);
        group.last = d.date; group.count++; group.sum += error;
      }
      result.periods = [...groups.values()].map(g=>({...g, errorKwh:g.sum/g.count}));
    }
    return result;
  }
  // The bars of the day chart are the day's own forecast; the latest run's is
  // drawn apart (updated_kw), today only and for the hours not over yet.
  // Without a day forecast the latest run is all there is to draw.
  function chartForecast(day) {
    const fixed = day.hours.some(h => h.day_forecast);
    const running = day.hours.some(h => h.current);
    return Object.assign({}, day, {hours: day.hours.map(h => Object.assign({}, h, {
      day_forecast: fixed ? h.day_forecast : h.forecast,
      updated_kw: fixed && running && !h.past && h.forecast ? number(h.forecast.p50) : null,
    }))});
  }
  // rows: oldest first. A reversion is a command whose value did not last: the
  // recheck found another one, or the next command started from another one.
  function journalSummary(rows, now = Date.now()) {
    const attempts = new Map(), changed = new Map(), last = new Map();
    const same = (a, b, step) => typeof b === 'number' ? Math.abs(Number(a) - b) < (step || 1)/2 : a === b;
    for (const row of rows) {
      const age = now - Date.parse(row.time);
      if (!(age >= 0 && age < 86400000)) continue;
      attempts.set(row.entity, (attempts.get(row.entity) || 0) + row.attempts);
      const previous = last.get(row.entity);
      const undone = previous?.status === 'verified' && !same(row.before, previous.expected, previous.step);
      const times = (row.status === 'changed') + undone;
      if (times) changed.set(row.entity, (changed.get(row.entity) || 0) + times);
      last.set(row.entity, row);
    }
    const [top, count] = [...attempts].sort((a,b) => b[1]-a[1])[0] || [];
    return {top, count, conflicts:[...changed].filter(([,n]) => n >= 2).map(([id]) => id)};
  }
  function batteryGauge(report, pct, load) {
    const opts = report?.data?.battery_limits ?? report?.replay?.options ?? {};
    const capacity = number(opts.capacity_kwh);
    const floor = number(report?.advisory?.current_floor_soc);
    const min = number(opts.min_soc_pct), efficiency = number(opts.discharge_efficiency);
    const limit = number(opts.max_discharge_kw);
    const stored = capacity > 0 && number(pct) != null && pct >= 0 && pct <= 100 ? capacity * pct / 100 : null;
    const aboveFloor = stored != null && floor != null && floor >= 0 && floor <= 1
      ? Math.max(0, stored - capacity * floor) : null;
    // Grid-connected reserve and the minimum SOC during an outage are distinct.
    const limited = limit != null && number(load) > limit;
    const minutes = !limited && number(load) > 0 && limit > 0 && stored != null &&
      min != null && min >= 0 && min <= 100 && efficiency > 0 && efficiency <= 1
      ? Math.round(Math.max(0, stored - capacity * min / 100) * efficiency / load * 60) : null;
    return {capacity, stored, aboveFloor, floor, min, limited, minutes};
  }
  // Wires run from each device to the inverter. Only grid and battery are bidirectional.
  function powerPort(port, value, gridState) {
    // The meter can still hold the last import or export after a grid loss.
    if (port === 'grid' && gridState === 'off') return {kw:null, direction:'outage', reverse:false};
    const power = number(value);
    if (power == null || (power < 0 && (port === 'solar' || port === 'home')))
      return {kw:null, direction:null, reverse:false};
    const direction = power === 0 ? 'idle' : port === 'solar' ? 'source' : port === 'home' ? 'load'
      : port === 'grid' ? (power > 0 ? 'import' : 'export') : (power > 0 ? 'discharge' : 'charge');
    return {kw:Math.abs(power), direction, reverse:power < 0 || (port === 'home' && power > 0)};
  }
  // Preview the draft against the last sensor check, using the same weighting as site_soc.
  function bankSummary(banks) {
    let capacity = 0, stored = 0;
    const seen = new Set();
    for (const {kwh, sensor, soc} of banks) {
      if (!Number.isFinite(kwh) || kwh < 1 || kwh > 200) return {capacity:null, soc:null};
      capacity += kwh;
      if (!sensor || seen.has(sensor) || !Number.isFinite(soc) || soc < 0 || soc > 100) stored = NaN;
      else stored += kwh * soc;
      seen.add(sensor);
    }
    return {capacity, soc:capacity && Number.isFinite(stored) ? stored / capacity : null};
  }

  const requiredSensors = ['entity_load_power','entity_critical_load_power','entity_pv_power','entity_battery_soc','entity_grid_status'];
  // A read-only check of saved settings. A readable TOU program doesn't prove write access.
  function stationCheck({checks, groups}) {
    const options = Object.fromEntries(groups.flatMap(g=>g.items).map(item=>[item.key,item.value]));
    const required = requiredSensors;
    const readable = c=>c?.status==='ok' && (c.key==='entity_grid_status'
      ? ['on','off'].includes(c.state)
      : c.state!=null && c.state!=='' && Number.isFinite(Number(c.state)) &&
        (!c.key?.endsWith('entity_battery_soc') || (c.state>=0 && c.state<=100)));
    const missing = required.filter(key=>!readable(checks.find(c=>c.key===key)));
    const location = ['latitude','longitude','time_zone'].filter(key=>!String(options[key]??'').trim());
    const panels = [options.panel_mppt,...(options.extra_pv_arrays||[]).map(a=>a.mppt)];
    const mppt = new Set(panels.filter(Boolean)).size;
    const extras = checks.filter(c=>c.key?.startsWith('extra_inverters.') && c.key.endsWith('.name'));
    const separate = options.battery_layout==='separate';
    const packs = groups.flatMap(g=>g.items).find(i=>i.key==='battery_layout')?.capacities || [];
    const battery = options.capacity_kwh>0 && !missing.includes('entity_battery_soc') &&
      (!separate || extras.every((c,i)=>packs[i]>0 && readable(checks.find(s=>s.key===c.key.replace(/name$/,'entity_battery_soc')))));
    const zones = checks.filter(c=>!c.key && !c.plain && c.entity);
    const expected = Number(options.tou_zones)*(options.inverter_topology==='independent'?extras.length+1:1);
    const tou = !!(expected && options.tou_soc_entity_template && options.tou_time_entity_template &&
      zones.length>=expected*2 && zones.every(c=>c.status==='ok'));
    return {options,required,missing,location,battery,tou,mppt,arrays:panels.length,
      fresh:required.every(key=>!checks.find(c=>c.key===key)?.entity)};
  }

  function shadePeriod(arrays, period) {
    return arrays.map(a=>({...a, ...a.seasons?.[period]}));
  }

  function hourlyOutageMinutes(risk) {
    const profile = risk?.hourly_probability, days = number(risk?.days_observed);
    if (!Array.isArray(profile) || profile.length!==24 || !(days>0)) return [];
    const minutes = [];
    for (const weight of profile) {
      if (!Number.isFinite(weight) || weight<0) return [];
      minutes.push(Math.round(weight*days*60));
    }
    return minutes;
  }

  function riskPeriods(risk) {
    if (!Array.isArray(risk?.risk_hours)) return [];
    const groups = [];
    for (let hour=0; hour<24; hour++) {
      if (!risk.risk_hours.includes(hour)) continue;
      if (groups.at(-1)?.at(-1) !== hour-1) groups.push([]);
      groups.at(-1).push(hour);
    }
    // A risk period may span midnight.
    if (groups.length>1 && groups[0][0]===0 && groups.at(-1).at(-1)===23) {
      groups.at(-1).push(...groups.shift());
    }
    const profile = risk.hourly_probability;
    const days = number(risk.days_observed);
    return groups.map(hours=>{
      if (!hours.every(h=>Number.isFinite(profile?.[h]) && profile[h]>=0)) {
        return {hours,peak:null,minutes:null};
      }
      // Each weight is the average fraction of this local hour spent offline per day.
      const sum = hours.reduce((total,h)=>total+profile[h],0);
      const peak = sum>0 ? hours.reduce((a,b)=>profile[a]>=profile[b] ? a : b) : null;
      return {hours,peak,minutes:days>0 ? Math.round(sum*days*60) : null};
    });
  }
  function shadeHours(cells) {
    const hours = [...new Set(cells.flatMap(c=>c.hit_hours ?? [c.hour]))].sort((a,b)=>a-b);
    const ranges = [];
    for (const h of hours) {
      const last = ranges.at(-1);
      if (last && last[1]===h) last[1]++;
      else ranges.push([h,h+1]);
    }
    return ranges.map(pair=>pair.map(h=>String(h).padStart(2,'0')+':00').join('–')).join(', ');
  }

  const entityText = text => String(text).toLowerCase().replace(/ё/g,'е').replace(/[\s_.-]+/g,'');
  function entityIndex({entity_ids, details = {}}) {
    return entity_ids.map(id=>{
      const {name='',unit=''} = details[id] || {};
      const text = entityText(id)+' '+entityText(name);
      return {id,name,unit,text,pv:/mppt|pv\d|панел|солнеч/.test(text)};
    });
  }

  function entityMatches(index, query, key) {
    const role = key.split('.').at(-1);
    const mppt = role === 'mppt' || role === 'panel_mppt';
    const meter = role === 'entity_pv_counter';
    const units = mppt || role.endsWith('_power') ? ['W','kW'] :
      meter || role === 'entity_export_counter' ? ['kWh','Wh'] :
      ['entity_battery_soc','entity_battery_soh'].includes(role) ? ['%'] :
      role === 'entity_grid_voltage' ? ['V'] : role === 'entity_outdoor_temperature' ? ['°C'] : [];
    const terms = query.trim().split(/\s+/).map(entityText);
    function rank(row) {
      if (row.id === query) return 0;
      if (units.includes(row.unit)) return mppt && row.pv ? 1 : 2;
      return row.id.startsWith('sensor.') ? 3 : 4;
    }
    return index.filter(row=>{
      if ((mppt || meter) && (!row.id.startsWith('sensor.') || (row.unit && !units.includes(row.unit)))) return false;
      return terms.every(term=>row.text.includes(term));
    }).sort((a,b)=>rank(a)-rank(b));
  }

  const api = {yieldComparison, entityIndex, entityMatches, requiredSensors, stationCheck, hourlyOutageMinutes, riskPeriods, shadePeriod, shadeHours, bankSummary, batteryGauge, powerPort, journalSummary, summary, plan, chartForecast, remainingSolar, todaySun, todayBattery, todayGridDown, reportGroups, clampDay, diffPct, dayReply, daily, accuracy, solarMiss};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.PanelState = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
