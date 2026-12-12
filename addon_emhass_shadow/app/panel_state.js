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
    let application = mode === 'shadow' ? 'shadow' : 'unknown';
    if (mode === 'apply' && report) {
      if (r.apply_mode !== true) application = 'pending';
      else if (a.apply_errors && a.apply_errors.length) application = 'error';
      else if (Array.isArray(a.applied)) {
        // Held back by the write interval is not "nothing to change".
        application = a.applied.length ? 'verified' : deferredCount > 0 ? 'deferred' : 'unchanged';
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
      deferredCount, deferredNextUtc: typeof deferred.next_utc === 'string' ? deferred.next_utc : null,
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
  // What the plan means for the owner's three questions (an outage, the sun,
  // the night charge) and what each TOU zone gets. Unknown stays null: a
  // missing figure is never shown as zero.
  function plan(report) {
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
        // A raise is written however small; a lowering needs a whole 5 % step.
        change: delta == null ? 'unknown' : delta > 0 ? 'raise' : delta <= -5 ? 'lower' : 'same',
        gridCharge: flag ? flag.desired === true : null,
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
    };
    if (pv && load && curtail) {
      // The site does not export: sun that is neither used nor curtailed charges the battery.
      const used = pv.map((v, i) => Math.max(0, v - Math.max(0, curtail[i])));
      solar.toHomeKwh = sum(used.map((v, i) => Math.min(v, Math.max(0, load[i]))));
      solar.toBatteryKwh = Math.max(0, sum(used) - solar.toHomeKwh);
    }
    const soc = opt ? series(opt.soc_opt, 24) : null;
    const starts = Array.isArray(hourly.starts_utc) ? hourly.starts_utc : [];
    if (soc) {
      const low = soc.indexOf(Math.min(...soc));
      solar.lowestSocPct = Math.round(soc[low] * 100);
      const start = Date.parse(starts[low]);  // soc_opt is the SOC at the END of its hour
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
    ['plan', /^(Оптимизатор|Ночной заряд|Целев|Зоны TOU|Записано|Инвертор|Изменений ждут|зона \d|Калибровк|Переносим|Заряд из сети|Экономия|Гибк)/i],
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
  function daily(days) {
    const list = Array.isArray(days) ? days : [];
    const own = (load, grid) => load > 0 && grid != null
      ? Math.round(Math.min(1, Math.max(0, 1 - grid / load)) * 100) : null;
    const total = key => {
      const values = list.map(d => number(d[key])).filter(v => v != null);
      return values.length ? Math.round(values.reduce((a, b) => a + b, 0) * 10) / 10 : null;
    };
    const both = list.filter(d => number(d.load_kwh) != null && number(d.grid_import_kwh) != null);
    const sum = (rows, key) => rows.reduce((a, d) => a + d[key], 0);
    return {
      rows: list.map(d => Object.assign({}, d, {
        ownPct: own(number(d.load_kwh), number(d.grid_import_kwh)),
        pvDiffPct: diffPct(d.pv_plan_kwh, d.pv_measured_kwh),
      })),
      pvMaxKwh: Math.max(0, ...list.map(d => number(d.pv_measured_kwh) || 0)),
      totals: {
        days: list.length, loadKwh: total('load_kwh'), pvKwh: total('pv_measured_kwh'),
        gridKwh: total('grid_import_kwh'), lostKwh: total('pv_curtailment_loss_kwh'),
        gridDownHours: total('grid_down_hours'),
        ownPct: own(sum(both, 'load_kwh'), both.length ? sum(both, 'grid_import_kwh') : null),
      },
    };
  }
  const api = {summary, plan, reportGroups, clampDay, diffPct, dayReply, daily};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.PanelState = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
