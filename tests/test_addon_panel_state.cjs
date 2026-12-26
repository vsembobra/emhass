const {test} = require('node:test');
const assert = require('node:assert/strict');
const {bankSummary, chartForecast, summary, plan, todayBattery, todayGridDown, reportGroups, clampDay, diffPct, dayReply, daily, solarMiss} = require('../addon_emhass_shadow/frontend/src/panel_state.cjs');
const now = Date.parse('2026-11-25T12:00:00Z');
const report = () => ({
  issue_utc: '2026-11-25T11:30:00Z', apply_mode: true, battery_now_pct: 60,
  reserve: {critical_load_kw: 1.2, reserve_kwh: 4, regime: {active: true}},
  advisory: {autonomy_hours: 8, applied: ['zone 1'], apply_errors: [],
    optimizer: {p_curtail_kw: [0, 2, 1], grid_charge_kwh_cheap: 3}},
});
const status = () => ({apply_mode: true, replan_minutes: 120, grid_state: 'on',
  grid_observed_utc: '2026-11-25T11:55:00Z'});

test('empty and legacy data never become a safe zero or a verified plan', () => {
  const s = summary(null, {}, now);
  assert.equal(s.mode, 'unknown'); assert.equal(s.application, 'unknown');
  assert.equal(s.grid, 'unknown'); assert.equal(s.batteryPct, null);
  assert.equal(s.energyKwh, null); assert.equal(s.autonomyHours, null);
  assert.equal(s.hasReport, false);
});
test('calculation-time autonomy carries its load assumption and delivered energy', () => {
  const s = summary(report(), status(), now);
  assert.equal(s.batteryPct, 60); assert.equal(s.autonomyHours, 8);
  assert.equal(s.criticalKw, 1.2); assert.equal(s.energyKwh, 9.6);
  assert.equal(s.application, 'verified'); assert.equal(s.grid, 'on');
  assert.equal(s.curtailedKwh, 3); assert.equal(s.reserveReason, 'series');
});
test('current configured mode wins over an old report', () => {
  assert.equal(summary(report(), {...status(), apply_mode: false}, now).application, 'shadow');
  const r = {...report(), apply_mode: false};
  assert.equal(summary(r, status(), now).application, 'pending');
});
test('partial writes and no-change results are distinct from confirmed writes', () => {
  const r = report(); r.advisory.apply_errors = ['zone 2'];
  assert.equal(summary(r, status(), now).application, 'error');
  r.advisory.apply_errors = []; r.advisory.applied = [];
  assert.equal(summary(r, status(), now).application, 'unchanged');
  delete r.advisory.applied;
  assert.equal(summary(r, status(), now).application, 'unknown');
});
test('expired grid observations and overdue or future-dated plans are explicit', () => {
  const r = report(); r.issue_utc = '2026-11-25T08:00:00Z';
  assert.equal(summary(r, status(), now).stale, true);
  assert.equal(summary(report(), {...status(), grid_observed_utc:'2026-11-25T10:00:00Z'}, now).grid, 'unknown');
  assert.equal(summary(report(), {...status(), grid_state:'off'}, now).grid, 'off');
  r.issue_utc = '2026-11-26T08:00:00Z';
  assert.equal(summary(r, status(), now).stale, true);
});
test('null or invalid measurements do not masquerade as a calculated autonomy', () => {
  const r = report(); r.advisory.autonomy_hours = null; r.battery_now_pct = null;
  const s = summary(r, status(), now);
  assert.equal(s.autonomyHours, null); assert.equal(s.energyKwh, null);
  assert.equal(s.batteryPct, null);
  r.advisory.autonomy_hours = 5; r.reserve.critical_load_kw = 0;
  assert.equal(summary(r, status(), now).autonomyHours, null);
});
test('reserve shortfall and relaxed floors remain visible', () => {
  const r = report(); r.reserve.shortfall_reserve_kwh = 2.5;
  r.advisory.optimizer.floor_relaxed = true;
  const s = summary(r, status(), now);
  assert.equal(s.reserveShortfallKwh, 2.5); assert.equal(s.floorRelaxed, true);
});

const fs = require('node:fs');
const vm = require('node:vm');
const editor = fs.readFileSync(require('node:path').join(__dirname,'../addon_emhass_shadow/frontend/src/editor.js'),'utf8');
const setupFunction = editor.slice(editor.indexOf('async function loadSetup()'),editor.indexOf('// Dynamic editor rows'));
for (const failure of ['http', 'payload']) {
  test('settings fetch '+failure+' failure preserves the existing editors and pending edits', async () => {
    const rendered = [];
    const original = {groups:[{items:[{key:'capacity_kwh',value:32}]}],checks:[{key:'entity_grid_voltage'}]};
    const context = {
      lastSetup: original, console:{error(){}}, renderOverview(){}, setupError:false,
      renderEntities(value){ rendered.push(value); }, renderOptions(value){ rendered.push(value); },
      firstRead: async url => ({ok:failure !== 'http', json:async()=> failure === 'payload'
        ? {error:'Supervisor unavailable',checks:[]} : {groups:[],checks:[]}})
    };
    await vm.runInNewContext(setupFunction+'\nloadSetup()',context);
    assert.deepEqual(rendered,[]);
    assert.equal(context.lastSetup, original);
  });
}
const uiSource = fs.readFileSync(require('node:path').join(__dirname,'../addon_emhass_shadow/frontend/src/forecastCharts.js'),'utf8');
const runtime = fs.readFileSync(require.resolve('../addon_emhass_shadow/frontend/src/runtime.js'),'utf8');
const saveFunction = editor.slice(editor.indexOf('async function saveSettings()'),editor.indexOf('function initEntityPicker()'))+
  ['shade','arrays'].map(name=>{
    const code=fs.readFileSync(require.resolve('../addon_emhass_shadow/frontend/src/'+name+'.js'),'utf8');
    return code.slice(code.indexOf('function clear'),code.indexOf('function translate'));
  }).join('\n')+'\nconst views={forecast:{clearShade},history:{clearYield}};\n'+
  runtime.slice(runtime.indexOf('function clearArrayCache()'),runtime.indexOf('export { clearArrayCache'));
for (const entity of [true,false]) {
  test('successful reset is acknowledged for '+(entity ? 'entity' : 'scalar')+' settings', async () => {
    let dirty = true;
    const input = {value:'',dataset:{key:entity?'entity_grid_voltage':'capacity_kwh',original:'old'},
      classList:{contains:cls=>cls === 'entinput' && entity,remove:()=>{dirty=false;}}};
    const button = {disabled:false,textContent:''};
    const context = {
      clearTimeout,validateTimer:null,validateSeq:0,document:{querySelector:()=>null,querySelectorAll:()=>[input],getElementById:()=>button}, LANG:'en',t:key=>key,
      shadeData:{status:'ok'},shadeUntil:12345,shadeRequest:0,
      yieldData:{status:'ok'},yieldRequest:0,yieldLoading:true,
      optionValue:el=>el.value,optionSnapshot:el=>el.value,
      alert:message=>assert.fail(message), loadSetup:async()=>{}, load:async()=>{}, onEntityInput(){},onOptionInput(){},
      fetch:async()=>({ok:true,json:async()=>({saved:{},cleared:[input.dataset.key]})})
    };
    await vm.runInNewContext(saveFunction+'\nsaveSettings()',context);
    assert.equal(dirty,false); assert.equal(input.dataset.original,'');
    assert.equal(context.shadeData,null); assert.equal(context.shadeUntil,0); assert.equal(context.shadeRequest,1);
    assert.equal(context.yieldData,null); assert.equal(context.yieldRequest,1); assert.equal(context.yieldLoading,false);
  });
}
test('a save rejected for invalid fields marks them instead of an alert', async () => {
  const input = {value:'night',dataset:{key:'tariff_cheap_windows',original:'23:00-07:00'},
    classList:{contains:()=>false,remove:()=>assert.fail('an invalid field must stay changed')}};
  const button = {disabled:false,textContent:''};
  const marked = [];
  const errors = {tariff_cheap_windows:'Cheap windows: «night» — HH:MM-HH:MM required'};
  const context = {
    clearTimeout,validateTimer:null,validateSeq:0,document:{querySelector:()=>null,querySelectorAll:()=>[input],getElementById:()=>button}, LANG:'en',t:key=>key,
    optionValue:el=>el.value,optionSnapshot:el=>el.value,showFieldErrors:value=>marked.push(value),
    alert:message=>assert.fail(message), loadSetup:async()=>assert.fail('nothing was saved'), load:async()=>{},
    onEntityInput(){},onOptionInput(){},
    fetch:async()=>({ok:false,json:async()=>({error:errors.tariff_cheap_windows,errors})})
  };
  await vm.runInNewContext(saveFunction+'\nsaveSettings()',context);
  assert.deepEqual(marked,[errors]); assert.equal(button.disabled,false);
});
test('last-report write failures remain visible after switching to advisory mode', () => {
  const r = report(); r.advisory.apply_errors = ['zone 2'];
  const s = summary(r,{...status(),apply_mode:false},now);
  assert.equal(s.mode,'shadow'); assert.equal(s.hasWriteErrors,true);
});
test('Home Assistant SOC strings are displayed while empty or unavailable states stay unknown', () => {
  const r = report();
  for (const value of ['60', '60.5']) {
    r.battery_now_pct = value;
    assert.equal(summary(r,status(),now).batteryPct,Number(value));
  }
  for (const value of ['', ' ', 'unavailable', true, 'NaN', 'Infinity']) {
    r.battery_now_pct = value;
    assert.equal(summary(r,status(),now).batteryPct,null);
  }
});

test('day arrows stay inside the days the server can show', () => {
  assert.equal(clampDay(0, -1, [-5, 1]), -1);
  assert.equal(clampDay(-5, -1, [-5, 1]), -5);
  assert.equal(clampDay(1, 1, [-5, 1]), 1);
  assert.equal(clampDay(0, 1, [0, 1]), 1);
});
test('a past day compares its actual with the forecast in signed percent', () => {
  assert.equal(diffPct(10, 11.2), 12);
  assert.equal(diffPct(10, 7.5), -25);
  assert.equal(diffPct(0, 3), null);
  assert.equal(diffPct(null, 3), null);
  assert.equal(diffPct(10, null), null);
});
test('only the latest day request draws, and a failed one is an error, not an empty card', () => {
  const day = {day: -2, days: [{hours: []}]};
  assert.equal(dayReply(day, 3, 3), 'show');
  assert.equal(dayReply(day, 2, 3), 'stale');  // the user pressed again meanwhile
  assert.equal(dayReply({days: [], error: 'boom'}, 3, 3), 'error');
  assert.equal(dayReply(null, 3, 3), 'error');
  assert.equal(dayReply({...day, day: -1}, 3, 3), 'show');  // the server clamped the offset
});

test('the write counter shows only once the add-on writes', () => {
  const r = report(); r.inverter_writes = {today: 4, week: 19};
  const s = summary(r, status(), now);
  assert.deepEqual([s.writesToday, s.writesWeek], [4, 19]);
  const shadow = summary(r, {...status(), apply_mode: false}, now);
  assert.deepEqual([shadow.writesToday, shadow.writesWeek], [null, null]);
});

test('without the grid the panel says writes pause', () => {
  const r = report(); r.advisory.applied = []; r.advisory.writes_paused = 'grid_down';
  assert.equal(summary(r, status(), now).application, 'paused');
});

test('writes held back are not "no changes needed"', () => {
  const r = report(); r.advisory.applied = [];
  r.apply_deferred = {count: 3};
  const s = summary(r, status(), now);
  assert.equal(s.application, 'deferred'); assert.equal(s.deferredCount, 3);
  r.advisory.applied = ['zone 1'];
  assert.equal(summary(r, status(), now).application, 'verified');
  assert.equal(summary(r, status(), now).deferredCount, 3);
  r.advisory.apply_errors = ['zone 2'];
  assert.equal(summary(r, status(), now).application, 'error');
});
const planned = () => ({
  ...report(),
  hourly: {
    starts_utc: Array.from({length: 24}, (_, i) => new Date(Date.parse('2026-11-25T12:00:00Z') + i * 3600000).toISOString()),
    pv_p50_kw: Array.from({length: 24}, (_, i) => i < 3 ? 4 : 0),
    load_p50_kw: Array(24).fill(1),
  },
  pv_forecast_kwh_24h: {p10: 5, p50: 12}, load_forecast_kwh_24h: {p50: 24},
  pv_forecast_kwh_day2: {p50: 6}, load_forecast_kwh_day2: {p50: 20},
  reserve: {critical_load_kw: 1.2, reserve_kwh: 4, duration_hours: 3, regime: {active: true}},
  advisory: {
    autonomy_hours: 8, applied: [], apply_errors: [],
    programs: [
      {n: 1, from: '00:00:00', soc_pct: 30, recommended_soc_pct: 35},
      {n: 2, from: '07:00:00', soc_pct: 60, recommended_soc_pct: 35},
      {n: 3, from: '18:00:00', soc_pct: 37, recommended_soc_pct: 40},
    ],
    grid_charge: [
      {n: 1, desired: true, reason: 'дешёвый тариф', reason_en: 'cheap tariff'},
      {n: 2, desired: false, reason: 'дорогой тариф'},
    ],
    optimizer: {
      tariff_enabled: true, floor_relaxed: false, grid_charge_kwh_cheap: 6.5, night_margin_kwh: 1,
      cost_plan_day1: 3.3, savings_day1: 11.7, night_scenario: {pv: 'p10', load: 'p50'},
      p_curtail_kw: Array.from({length: 24}, (_, i) => i === 1 ? 1 : 0),
      soc_opt: Array.from({length: 24}, (_, i) => i === 19 ? 0.35 : 0.6),
      zone_targets: [{n: 1, optimal_soc_pct: 80}, {n: 2, optimal_soc_pct: 35}, {n: 3, optimal_soc_pct: 35}],
    },
  },
});
test('each zone shows the one value that gets written and why', () => {
  const zones = plan(planned()).zones;
  assert.deepEqual(zones.map(z => [z.n, z.from, z.current, z.target, z.change, z.gridCharge]), [
    [1, '00:00', 30, 80, 'raise', true], [2, '07:00', 60, 35, 'lower', false], [3, '18:00', 37, 35, 'same', null],
  ]);
  assert.equal(zones[0].reason, 'дешёвый тариф'); assert.equal(zones[0].reasonEn, 'cheap tariff');
  assert.equal(zones[2].reason, null);
  // A plan the optimizer could not make: the reserve floors are what is written.
  const r = planned(); r.advisory.optimizer.floor_relaxed = true;
  const fallback = plan(r);
  assert.equal(fallback.fromOptimizer, false);
  assert.deepEqual(fallback.zones.map(z => [z.target, z.change]), [[35, 'raise'], [35, 'lower'], [40, 'raise']]);
});
test('outage, sun and night charge answers come from the plan', () => {
  const p = plan(planned());
  assert.equal(p.outage.active, true); assert.equal(p.outage.reserveKwh, 4);
  assert.ok(Math.abs(p.outage.availableKwh - 9.6) < 1e-9); assert.equal(p.outage.covered, true);
  assert.equal(p.solar.pvKwh, 12); assert.equal(p.solar.loadKwh, 24);
  assert.equal(p.solar.curtailedKwh, 1); assert.equal(p.solar.toHomeKwh, 3); assert.equal(p.solar.toBatteryKwh, 8);
  assert.equal(p.solar.lowestSocPct, 35); assert.equal(p.solar.lowestSocUtc, '2026-11-26T08:00:00.000Z');
  assert.equal(p.night.state, 'charge'); assert.equal(p.night.chargeKwh, 6.5);
  assert.equal(p.night.targetPct, 80); assert.equal(p.night.tomorrowGapKwh, 14); assert.equal(p.night.scenario, 'p10');
  const low = planned(); low.advisory.autonomy_hours = 2;
  assert.equal(plan(low).outage.covered, false);
});
test('missing plan parts stay unknown instead of zero', () => {
  const p = plan({advisory: {programs: [{n: 1, from: '00:00:00', soc_pct: null}]}});
  assert.equal(p.hasPlan, false); assert.equal(p.night.state, 'no_plan');
  assert.equal(p.solar.pvKwh, null); assert.equal(p.solar.curtailedKwh, null); assert.equal(p.solar.lowestSocPct, null);
  assert.equal(p.outage.covered, null); assert.equal(p.zones[0].change, 'unknown');
  const flat = planned(); flat.advisory.optimizer.tariff_enabled = false;
  assert.equal(plan(flat).night.state, 'no_tariff');
  const none = planned(); none.advisory.optimizer.grid_charge_kwh_cheap = 0;
  assert.equal(plan(none).night.state, 'none');
  assert.equal(plan(null).zones.length, 0);
});
test('the full report is grouped by subject and loses no line', () => {
  const text = [
    'План батареи на 25.11 — применён в инвертор:',
    '• Нагрузка 24 ч, кВт·ч: P50 15.29', '• Серия отключений идёт: резерв 2.9 кВт·ч',
    '• Оптимизатор (MILP): сегодня обойдётся в 3.3', '• Записано в инвертор: зона 1 65→55%',
    '• Модели прогноза ещё обучаются', '• ⚠️ Проверь настройки сущностей: x', '• Что-то новое',
  ].join('\n');
  const {title, groups} = reportGroups(text);
  assert.equal(title, 'План батареи на 25.11 — применён в инвертор:');
  assert.deepEqual(groups.map(g => [g.key, g.lines.length]),
    [['attention', 1], ['forecast', 1], ['reserve', 1], ['plan', 2], ['learning', 1], ['other', 1]]);
  assert.equal(groups[0].lines[0], '⚠️ Проверь настройки сущностей: x');
  assert.deepEqual(reportGroups(''), {title: null, groups: []});
});

test('daily shares use matched hourly sums and permit generation above consumption', () => {
  const data = daily([
    {autonomous_kwh:15, autonomy_load_kwh:20, generation_kwh:12, generation_load_kwh:20,
     date: '2026-12-10', load_kwh: 20, grid_import_kwh: 5, pv_plan_kwh: 10, pv_measured_kwh: 12, grid_down_hours: 0},
    {autonomous_kwh:7, autonomy_load_kwh:10, generation_kwh:4, generation_load_kwh:3,
     date: '2026-12-11', load_kwh: 10, grid_import_kwh: 15, pv_plan_kwh: 8, pv_measured_kwh: 4,
      pv_curtailment_loss_kwh: 1.5, grid_down_hours: 3},
    {date: '2026-12-12', load_kwh: null, grid_import_kwh: 2, pv_plan_kwh: null, pv_measured_kwh: null},
  ]);
  assert.deepEqual(data.rows.map(r => r.autonomyPct), [75, 70, null]);
  assert.deepEqual(data.rows.map(r => r.generationPct), [60, 133.3, null]);
  assert.deepEqual(data.rows.map(r => r.pvMiss && r.pvMiss.pct), [20, -50, null]);
  assert.equal(data.pvMaxKwh, 12);
  assert.deepEqual(data.totals, {days: 3, loadKwh: 30, pvKwh: 16, gridKwh: 22, lostKwh: 1.5,
    gridDownHours: 3, autonomyPct: 73.3, generationPct: 69.6});
  assert.deepEqual(daily(null).totals.autonomyPct, null);
});

test('the sun tile and the daily table show the one forecast of the day', () => {
  const day = {...todayDay(), forecast_kwh: 22.1, forecast_from: null};
  const sun = plan(planned(), day, halfPast).solar;
  assert.deepEqual([sun.forecastKwh, sun.forecastFrom], [22.1, null]);
  const [past, today] = daily([
    {date: '2026-11-24', pv_plan_kwh: 10, pv_plan_from: null, pv_measured_kwh: 12, today: false},
    {date: '2026-11-25', pv_plan_kwh: 22.1, pv_plan_from: null, pv_measured_kwh: 1.94, today: true},
  ]).rows;
  assert.equal(today.pv_plan_kwh, sun.forecastKwh);
  assert.equal(today.pvMiss, null);  // the day is not over
  assert.equal(past.pvMiss.pct, 20);
  // The expected total still follows the measurements and the latest run.
  assert.notEqual(sun.pvKwh, sun.forecastKwh);
  assert.equal(plan(planned(), null, halfPast).solar.forecastKwh, null);
});
test('the sun tile names the time the evening forecast was made', () => {
  const day = {...todayDay(), forecast_kwh: 22.1, forecast_from: null, forecast_issued: '23:00'};
  assert.equal(plan(planned(), day, halfPast).solar.forecastIssued, '23:00');
});
test('today is added up at the moment the figures were read, not when the page is redrawn', () => {
  const day = {...todayDay(), now_utc: new Date(halfPast).toISOString()};
  assert.equal(plan(planned(), day).solar.pvKwh, plan(planned(), todayDay(), halfPast).solar.pvKwh);
});
test('the day chart draws the forecast of the day and, apart, the update for the hours to come', () => {
  const day = todayDay();
  day.hours.forEach((h, i) => { h.day_forecast = i < 3 ? null : {p10: 5, p50: 6, p90: 7}; });
  const hours = chartForecast(day).hours;
  assert.equal(hours[2].day_forecast, null);  // before the day's first run
  assert.deepEqual([hours[5].day_forecast.p50, hours[5].updated_kw], [6, null]);
  assert.equal(hours[20].updated_kw, day.hours[20].forecast.p50);
  // No forecast of the day: the latest run is drawn once, not twice.
  const plain = chartForecast(todayDay()).hours[20];
  assert.deepEqual([plain.day_forecast.p50, plain.updated_kw], [day.hours[20].forecast.p50, null]);
  // Tomorrow and past days have no running hour: nothing to update.
  day.hours.forEach(h => { h.current = false; });
  assert.ok(chartForecast(day).hours.every(h => h.updated_kw === null));
});
test('a forecast made during the day is not scored against the whole day', () => {
  const [row] = daily([{pv_plan_kwh: 28, pv_plan_from: '20:00', pv_measured_kwh: 24}]).rows;
  assert.equal(row.pvMiss, null);
});

test('daylight gaps hide the solar difference without suppressing complete PV days', () => {
  const row = {partial:true, pv_plan_kwh:48, pv_measured_kwh:24};
  assert.deepEqual(daily([{...row,pv_partial:true}]).rows[0].pvMiss, {partial:true});
  assert.deepEqual(solarMiss(48,24,0,true), {partial:true});
  assert.equal(daily([{...row,pv_partial:false}]).rows[0].pvMiss.pct, -50);
});
test('a day is compared with its forecast in kWh, and not at all when the output was limited', () => {
  assert.deepEqual(solarMiss(9.5, 8.68, 0), {kwh: -0.8, pct: -9});
  assert.deepEqual(solarMiss(9.5, 8.68), {kwh: -0.8, pct: -9});
  assert.deepEqual(solarMiss(24.7, 15.26, 3), {limitedHours: 3});  // the panels could have given more
  assert.deepEqual(solarMiss(0, 0.4, 0), {kwh: 0.4, pct: null});
  assert.equal(solarMiss(null, 3, 0), null);
  assert.equal(solarMiss(10, null, 3), null);
  const [row] = daily([{pv_plan_kwh: 24.7, pv_plan_from: null, pv_measured_kwh: 15.26, pv_limited_hours: 3}]).rows;
  assert.deepEqual(row.pvMiss, {limitedHours: 3});
});
test('the plan carries the optimistic solar forecast next to the pessimistic one', () => {
  const sun = plan({pv_forecast_kwh_24h: {p10: 1, p50: 3, p90: 6}}).solar;
  assert.deepEqual([sun.pvLowKwh, sun.pvKwh, sun.pvHighKwh], [1, 3, 6]);
});
// Today from local midnight: 12 hours past, the current hour half gone, 11 to come.
const todayDay = () => ({
  hours: Array.from({length: 24}, (_, i) => ({
    start_utc: new Date(Date.parse('2026-11-25T00:00:00Z') + i * 3600000).toISOString(),
    past: i < 12, current: i === 12,
    actual_kw: i < 12 ? (i >= 8 ? 1 : 0) : i === 12 ? 0.5 : null,
    load_actual_kw: i < 12 ? 1 : null, load_forecast_kw: 1,
    forecast: {p10: i >= 12 && i < 15 ? 1 : 0, p50: i >= 12 && i < 15 ? 2 : 0, p90: i >= 12 && i < 15 ? 4 : 0},
  })),
});
const halfPast = Date.parse('2026-11-25T12:30:00Z');
test('the sun tile counts today: produced so far plus the forecast to midnight', () => {
  const sun = plan(planned(), todayDay(), halfPast).solar;
  assert.equal(sun.window, 'today');
  assert.equal(sun.producedKwh, 4.5);  // 4 past hours of 1 kWh + 0.5 so far this hour
  assert.equal(sun.aheadKwh, 5);       // half of 2 kWh this hour + 2 hours of 2 kWh
  assert.deepEqual([sun.pvLowKwh, sun.pvKwh, sun.pvHighKwh], [7, 9.5, 14.5]);
  assert.equal(sun.loadKwh, 24);
  // The split covers the plan's hours left today (12:00-23:00), not the next 24.
  assert.equal(sun.curtailedKwh, 1); assert.equal(sun.toHomeKwh, 3); assert.equal(sun.toBatteryKwh, 8);
  assert.equal(sun.lowestSocPct, 60);  // the 35 % low lies tomorrow morning
});
test('a day with an unknown hour falls back to the next 24 hours, never to zero', () => {
  const day = todayDay(); day.hours[3].actual_kw = null; day.hours[3].forecast = null;
  const sun = plan(planned(), day, halfPast).solar;
  assert.equal(sun.window, '24h'); assert.equal(sun.pvKwh, 12); assert.equal(sun.producedKwh, null);
  const ahead = todayDay(); ahead.hours[20].forecast = null;
  assert.equal(plan(planned(), ahead, halfPast).solar.window, '24h');
  assert.equal(plan(planned(), null, halfPast).solar.window, '24h');
});
test('today\'s battery range takes measurements for the hours gone and the plan for the rest', () => {
  const day = todayDay();
  day.hours.forEach((h, i) => { h.soc_pct = h.past || h.current ? 40 + i : null; h.soc_plan_pct = h.past ? null : 70; });
  day.hours[20].soc_plan_pct = 95;
  assert.deepEqual(todayBattery(day), {minPct: 40, maxPct: 95});
  day.hours[3].soc_pct = null;  // neither measured nor planned
  assert.equal(todayBattery(day), null);
  assert.equal(todayBattery(null), null);
});
test('hours without the grid count only observed hours; an unrecorded one makes it unknown', () => {
  const day = todayDay();
  day.hours.forEach((h, i) => { h.observed = h.past; h.outage = i === 5 || i === 6; });
  assert.equal(todayGridDown(day), 2);
  day.hours.forEach(h => { h.outage = false; });
  assert.equal(todayGridDown(day), 0);
  day.hours[2].observed = false;
  assert.equal(todayGridDown(day), null);
});
test('a held flag alone keeps the report from claiming everything already matches', () => {
  const r = planned();
  r.advisory.held_commands = [{inverter:'Second', n:2, kind:'flag'}];
  assert.equal(summary(r,status(),now).application, 'held');
  assert.equal(plan(r).zones[1].flagHeld, true);
});
test('an unsent change is held even when large enough for an arrow', () => {
  const r = planned();
  r.advisory.held_zones = [2];
  assert.equal(plan(r).zones[1].change, 'held');
  assert.equal(summary(r,status(),now).application, 'held');
});
test('a raise that waits because the battery has plenty of charge says so', () => {
  const r = planned();
  r.advisory.held_zones = [1, 2]; r.advisory.ample_zones = [2];
  assert.deepEqual(plan(r).zones.slice(0, 2).map(z => z.change), ['held', 'ample']);
  assert.equal(summary(r,status(),now).application, 'held');  // another rule holds zone 1
  r.advisory.ample_zones = [1, 2];
  assert.equal(summary(r,status(),now).application, 'ample');
});
test('the plenty-of-charge line of the report belongs to the plan', () => {
  const {groups} = reportGroups('• Заряда с запасом: нижний предел зон 3 пока не поднимаю');
  assert.equal(groups[0].key, 'plan');
});

test('journal shows attempts per entity and warns about repeated reversions', () => {
  const {journalSummary} = require('../addon_emhass_shadow/frontend/src/panel_state.cjs');
  const row = {entity:'number.test',attempts:1,time:new Date(now-60000).toISOString(),status:'changed'};
  const result = journalSummary([row, {...row, attempts:2}, {...row,entity:'number.other'}],now);
  assert.equal(result.top,'number.test');
  assert.equal(result.count,3);
  assert.deepEqual(result.conflicts,['number.test']);
  assert.deepEqual(journalSummary([row,row],now+86400e3).conflicts,[]);
});

test('a value another automation put back after the check counts as a reversion', () => {
  const {journalSummary} = require('../addon_emhass_shadow/frontend/src/panel_state.cjs');
  const at = m => new Date(now - m*60000).toISOString();
  const sent = (m, before, expected, extra) => ({entity:'number.z1',attempts:1,status:'verified',step:5,time:at(m),before,expected,...extra});
  // Every command held at the recheck, yet the next one found 30 % again.
  const fight = [sent(360,30,50), sent(240,30,50), sent(120,30,50)];
  assert.deepEqual(journalSummary(fight,now).conflicts,['number.z1']);
  // The plan moving its own target is not a conflict.
  assert.deepEqual(journalSummary([sent(360,30,50), sent(240,50,30), sent(120,30,50)],now).conflicts,[]);
  // Nor is a command the inverter never took, sent again.
  assert.deepEqual(journalSummary(fight.map(r => ({...r,status:'failed'})),now).conflicts,[]);
  // A reversion the recheck saw is counted once, not again by the next command.
  assert.deepEqual(journalSummary([sent(240,30,50,{status:'changed'}), sent(120,30,50)],now).conflicts,[]);
});

test('live power paths follow inverter signs, with zero distinct from missing readings', () => {
  const {powerPort} = require('../addon_emhass_shadow/frontend/src/panel_state.cjs');
  for (const [port,value,direction,reverse] of [
    ['grid',1,'import',false], ['grid',-1,'export',true],
    ['battery',1,'discharge',false], ['battery',-1,'charge',true],
    ['solar',1,'source',false], ['home',1,'load',true], ['grid',0,'idle',false],
  ]) assert.deepEqual(powerPort(port,value), {kw:Math.abs(value),direction,reverse});
  for (const value of [null,undefined,NaN,Infinity,'unknown',-1])
    assert.deepEqual(powerPort('solar',value), {kw:null,direction:null,reverse:false});
});

test('only a confirmed outage suppresses the grid flow, including a stale import or export', () => {
  const {powerPort} = require('../addon_emhass_shadow/frontend/src/panel_state.cjs');
  for (const value of [0, null, 1.2, -2.4]) {
    assert.deepEqual(powerPort('grid', value, 'off'), {kw:null, direction:'outage', reverse:false});
  }
  for (const state of ['on', 'unknown', undefined]) {
    assert.equal(powerPort('grid', 0, state).direction, 'idle');
    assert.equal(powerPort('grid', null, state).direction, null);
    assert.equal(powerPort('grid', -1, state).direction, 'export');
  }
  for (const port of ['battery', 'solar', 'home']) {
    assert.deepEqual(powerPort(port, 1, 'off'), powerPort(port, 1));
  }
});

test('outage totals count only seconds without power', () => {
  const hours = [[[0,19]], [[3052,3174]], [[918,3600]]].map(outage_seconds =>
    ({past:true, observed:true, outage:true, outage_seconds}));
  assert.equal(todayGridDown({hours}), 0.78);
});

test('settings weight separate batteries and never preview a partial charge', () => {
  const first = {kwh:10, sensor:'sensor.main', soc:60};
  const extra = {kwh:30, sensor:'sensor.extra', soc:20};
  assert.deepEqual(bankSummary([first]), {capacity:10, soc:60});
  assert.deepEqual(bankSummary([first,extra]), {capacity:40, soc:30});
  assert.deepEqual(bankSummary([first,{...extra,soc:null}]), {capacity:40, soc:null});
  assert.equal(bankSummary([first,first]).soc, null);
  assert.equal(bankSummary([first,{...extra,soc:101}]).soc, null);
  assert.equal(bankSummary([first,{...extra,kwh:0}]).capacity, null);
});

test('hourly solar keeps the forecast issued for a completed hour beside actuals', () => {
  const render = uiSource.slice(uiSource.indexOf('function renderSunStory('), uiSource.indexOf('function drawHourAxis('));
  const element = {style:{setProperty(){}}, dataset:{}};
  let series;
  const day = {hours:[
    {label:'11',past:true,actual_kw:0,forecast:{p50:0}},
    {label:'12',past:true,actual_kw:6.56,forecast:{p50:4.2},day_forecast:{p50:3.1}},
    {label:'13',past:true,actual_kw:4.9,forecast:null},
    {label:'14',current:true,live_kw:2.7,forecast:{p50:2}},
    {label:'15',forecast:{p50:1.3}},
  ]};
  const context = {
    themeColor:require('./ui/shadow-theme.cjs'),
    day, chartDay:0, lastReport:null, PanelState:{todaySun:()=>null}, document:{getElementById:()=>element},
    chartOf:()=>({setOption:option=>{series=option.series;}}), EC:{}, TOOLTIP:{},
    displayNumber:String, t:String, copyFor:String, esc:String, forecastSummary:{}, chartFade(){},
    axisX(){}, axisY(){}, drawHourAxis(){}, surplusWindow(){}, positionHours(){},
  };
  vm.runInNewContext(render+'\nrenderSunStory(day)',context);
  const points = key=>Array.from(series.find(s=>s.name===key).data);
  assert.deepEqual(points('ser_forecast'),[0,4.2,null,2,1.3]);
  assert.deepEqual(points('ser_actual'),[0,6.56,4.9,2.7,null]);
  day.hours[3].live_kw = 3;
  day.hours[4].forecast.p50 = 1.6;
  context.renderSunStory(day);
  assert.deepEqual(points('ser_forecast'),[0,4.2,null,2,1.6]);
  context.chartDay = -1;
  context.renderSunStory(day);
  assert.equal(points('ser_forecast')[1],3.1);
});

test('wiring joins each array to its inverter and uses one or multiple battery nodes', () => {
  const draw = editor.slice(editor.indexOf('function drawConnections()'),editor.indexOf('let wireObserver'));
  const node = (x,y) => ({getBoundingClientRect:()=>({left:x,right:x+50,top:y,height:40})});
  const inverters = [node(100,30),node(100,120)];
  inverters[0].previousElementSibling = {querySelectorAll:()=>[node(0,0),node(0,60)]};
  inverters[1].previousElementSibling = {querySelectorAll:()=>[node(0,120)]};
  let banks = [node(200,60)];
  const links = {};
  const map = {...node(0,0),offsetWidth:250,querySelector:()=>links,
    querySelectorAll:selector=>selector==='.bank'?banks:inverters};
  const context = {document:{querySelector:()=>map}};
  vm.runInNewContext(draw+'\ndrawConnections()',context);
  const lines = ()=>Array.from(links.innerHTML.matchAll(/<path [^>]* d="([^"]+)"/g),m=>m[1]);
  assert.deepEqual(lines(),['M50 20H75V50H100','M50 80H75V50H100','M150 50H175V80H200',
    'M50 140H75V140H100','M150 140H175V80H200']);
  banks = [node(200,30),node(200,120)];
  context.drawConnections();
  assert.equal(lines()[2],'M150 50H175V50H200');
  assert.equal(lines()[4],'M150 140H175V140H200');
});

test('setup distinguishes missing bindings, broken sensors and optional features', () => {
  const {stationCheck} = require('../addon_emhass_shadow/frontend/src/panel_state.cjs');
  const values = {latitude:45, longitude:30, time_zone:'Europe/Kyiv', capacity_kwh:12,
    panel_mppt:'sensor.mppt1',extra_pv_arrays:[{mppt:'sensor.mppt1'}],
    tou_zones:1,tou_soc_entity_template:'number.z{n}',tou_time_entity_template:'time.z{n}'};
  const groups = [{items:Object.entries(values).map(([key,value])=>({key,value}))}];
  const checks = [];
  const check = ()=>stationCheck({checks,groups});
  assert.equal(check().fresh,true);
  assert.equal(check().missing.length,5);
  for (const key of check().required)
    checks.push({key,entity:'sensor.'+key,status:'ok',state:key==='entity_grid_status'?'off':'0'});
  assert.deepEqual(check().missing,[]);
  assert.equal(check().fresh,false);
  assert.equal(check().mppt,1);
  assert.equal(check().battery,true);
  assert.equal(check().tou,false);
  checks.push({entity:'number.z1',status:'ok',state:'60'},{entity:'time.z1',status:'ok',state:'09:00'});
  assert.equal(check().tou,true);
  checks.at(-1).status='missing';
  checks.find(c=>c.key==='entity_battery_soc').state='101';
  assert.equal(check().tou,false);
  assert.equal(check().battery,false);
  assert.deepEqual(check().missing,['entity_battery_soc']);
});

test('shade hours join adjacent local observations without inventing missing hours', () => {
  const {shadeHours} = require('../addon_emhass_shadow/frontend/src/panel_state.cjs');
  assert.equal(shadeHours([{hit_hours:[9,10]},{hit_hours:[9,14]}]), '09:00–11:00, 14:00–15:00');
  assert.equal(shadeHours([{hour:8}]),'08:00–09:00');
  assert.equal(shadeHours([]),'');
});

const {entityIndex, entityMatches} = require('../addon_emhass_shadow/frontend/src/panel_state.cjs');
const lookup = {
  entity_ids:['sensor.load','sensor.east','sensor.west','sensor.production','sensor.no_unit','switch.pv1'],
  details:{
    'sensor.east':{name:'Восток PV 1 Power',unit:'W'},
    'sensor.west':{name:'Запад PV2 Power',unit:'kW'},
    'sensor.load':{name:'Мощность дома',unit:'W'},
    'sensor.production':{name:'PV1 Total Production',unit:'kWh'},
    'switch.pv1':{name:'Восток PV1'}
  }
};
test('MPPT lookup searches names, identifiers and spaced or joined terms',()=>{
  const index = entityIndex(lookup);
  const ids = q => entityMatches(index,q,'mppt').map(row=>row.id);
  assert.deepEqual(ids('power воСток'),['sensor.east']);
  assert.deepEqual(ids('sensor.EAST'),['sensor.east']);
  assert.deepEqual(ids('pv1'),['sensor.east']);
  assert.deepEqual(ids('pv 2'),['sensor.west']);
  assert.deepEqual(ids('no unit'),['sensor.no_unit']);
  assert.deepEqual(ids('unknown'),[]);
  assert.deepEqual(ids('').slice(0,2),['sensor.east','sensor.west']);
});
test('entity lookup supports old ID-only responses and prioritizes compatible units',()=>{
  const index = entityIndex(lookup);
  assert.equal(entityMatches(index,'','entity_pv_counter')[0].id,'sensor.production');
  assert.equal(entityMatches(index,'switch.pv1','entity_grid_status')[0].id,'switch.pv1');
  assert.equal(entityMatches(entityIndex({entity_ids:['sensor.my_pv_1_power']}),'PV1 power','panel_mppt')[0].id,'sensor.my_pv_1_power');
});

test('shading selects a local season without carrying summer hours into winter', () => {
  const {shadePeriod,shadeHours} = require('../addon_emhass_shadow/frontend/src/panel_state.cjs');
  const summer = {days:12,hours:12,cells:[{suspect:true,hit_hours:[8]}]};
  const year = [{name:'West',sensor:'sensor.west',activity:{first:'2026-05-01'},...summer,
    seasons:{6:summer,12:{days:3,hours:4,cells:[]}}},{name:'East',sensor:null,cells:[]}];
  const winter = shadePeriod(year,'12');
  assert.equal(winter[0].days,3);
  assert.equal(shadeHours(winter[0].cells),'');
  assert.equal(winter[0].activity.first,'2026-05-01');
  assert.equal(winter[1].sensor,null);
  assert.equal(shadeHours(shadePeriod(year,'6')[0].cells),'08:00–09:00');
  assert.equal(shadePeriod(year,'year')[0].days,12);
});

test('remaining solar uses the latest P50 until local midnight even without load data', () => {
  const {remainingSolar} = require('../addon_emhass_shadow/frontend/src/panel_state.cjs');
  const day = {...todayDay(),now_utc:new Date(halfPast).toISOString(),actual_kwh:4.5,forecast_kwh:12};
  assert.equal(remainingSolar(day),plan(planned(),day).solar.aheadKwh);
  day.hours[14].load_forecast_kw = null;
  day.hours[14].forecast.p50 = 3;
  assert.equal(remainingSolar(day),6);
  day.hours[14].forecast = null;
  assert.equal(remainingSolar(day),null);
  day.hours.forEach(h=>{h.past=true; h.current=false;});
  assert.equal(remainingSolar(day),0);
});

test('array comparisons use shared days and the rating of each day', () => {
  const {yieldComparison} = require('../addon_emhass_shadow/frontend/src/panel_state.cjs');
  const arrays = [{name:'A',kwp:4},{name:'B',kwp:2}];
  const day = (kwp, b) => ({arrays:[{kwp,kwh:8,raw:8},b ? {kwp:2,kwh:4,raw:4}:{inactive:true,kwh:null,raw:null}]});
  const before = day(2,false);
  const past = yieldComparison(arrays,[before]);
  assert.equal(past.total,8);
  assert.equal(past.rows[0].specific,4);
  assert.equal(past.rows[1].inactive,true);
  const stats = yieldComparison(arrays,[before,day(2,true),day(4,true)]);
  assert.equal(stats.rows[0].specific,6);
  assert.equal(stats.rows[0].kwh,16);
  assert.equal(stats.total,24);
  assert.equal(stats.count,2);
});

test('daily solar diagnostics separate limited generation and observations and tolerate earlier reports', () => {
  const render = uiSource.slice(uiSource.indexOf('function renderPvSources('), uiSource.indexOf('// Solar coordinates'));
  const root = {};
  const data = {sources:{}, agreement:'unknown', plan:12};
  const draw = () => {
    vm.runInNewContext(render+'; renderPvSources(data)', {
      themeColor:require('./ui/shadow-theme.cjs'),
      data, document:{getElementById:()=>root}, copyFor:ru=>ru,
      displayNumber:(v,n)=>Number(v).toLocaleString('en',{maximumFractionDigits:n}), esc:String,
    });
    return root.innerHTML;
  };
  assert.doesNotMatch(draw(), /Точность за/);
  const learning = {hours:20, days:4, compared:0, active:0, inputs:[], hybrid:{active:0, weight:0.5, compared:0}};
  data.v3 = {near:learning, ahead:{...learning, cold:20}};
  assert.match(draw(), /5–24 ч · В плане P50 \+ ECMWF · 20\/20 ч/);
  assert.match(draw(), /1–4 ч · Сбор данных/);
  data.upper = {hours:100, exceeded:25, active:8, shift_kw:0.5};
  assert.match(draw(), /Выше P90 · 25 из 100/);
  assert.match(draw(), /0.5 кВт/);
  delete data.v3;
  data.daily = {days:0, window:14, bias_pct:null, mae_kwh:null, limited_days:0, shadow_days:0};
  assert.doesNotMatch(draw(), /NaN|null%|undefined/);
  data.daily = {...data.daily, days:9, bias_pct:-20, mae_kwh:3, limited_days:2, limited_hours:5,
    limited_min_kwh:7, limited_day_min_kwh:6, shadow_days:4, paired_mae_kwh:3, shadow_mae_kwh:2};
  const result = draw();
  assert.match(result, /-20%/);
  assert.match(result, /9 из 14/);
  assert.match(result, /минимум на 7 кВт·ч/);
  assert.match(result, /3 → 2 кВт·ч/);
  assert.match(result, /не влияет на план/);
});

const savedMain = {name:'Roof',kwp:4,tilt_deg:30,azimuth_deg:180,mppt:'sensor.a',start:'2026-03-01',inverter:''};
const savedExtra = {...savedMain,name:'Kitchen',mppt:'sensor.b',tilt_deg:50,start:''};
const pvMeta = {
  ...Object.fromEntries(Object.entries(savedMain).map(([k,value])=>['panel_'+k,{value}])),
  extra_pv_arrays:{value:[savedExtra]},pv_history:{value:[]}
};
function pvChanges(options, orders=[0], meta=pvMeta) {
  const source = editor.slice(editor.indexOf('function savedMainArray('),editor.indexOf('function renderArrays('));
  return JSON.parse(JSON.stringify(vm.runInNewContext(source+'\npvPeriodChanges(meta,options,orders)',{meta,options,orders})));
}
test('panel move archives the saved angles and sensors, including both sides of an MPPT swap',()=>{
  const options = {panel_tilt_deg:'42',panel_mppt:'sensor.b',extra_pv_arrays:[{...savedExtra,mppt:'sensor.a'}]};
  const meta = {...pvMeta,panel_start:{...pvMeta.panel_start,changes:{'sensor.b':{date:'2026-06-01'}}}};
  const changes = pvChanges(options,[0],meta);
  assert.deepEqual(changes.map(c=>c.old),[savedMain,{...savedExtra,start:'2026-06-01'}]);
  assert.deepEqual(changes.map(c=>c.index),[-1,0]);
  assert.equal(savedExtra.start,'');
});
test('new rows, equivalent angles and manually archived periods do not create duplicate history',()=>{
  assert.deepEqual(pvChanges({panel_tilt_deg:'30,0',extra_pv_arrays:[{...savedExtra,tilt_deg:20}]},[1]),[]);
  assert.deepEqual(pvChanges({panel_azimuth_deg:'195',pv_history:[{...savedMain,until:'2026-11-04'}]}),[]);
  const older = {...savedExtra,until:'2026-01-05'};
  const changes = pvChanges({extra_pv_arrays:[{...savedExtra,tilt_deg:20}]},[0],{...pvMeta,pv_history:{value:[older]}});
  assert.equal(changes[0].old.start,older.until);
});
test('PV dialog saves dates together, permits corrections and cancels without a write',async()=>{
  const source = editor.slice(editor.indexOf('function savedMainArray('),editor.indexOf('function renderArrays('));
  for (const action of ['archive','correct','cancel','']) {
    const options = {panel_tilt_deg:'45',extra_pv_arrays:[{...savedExtra,azimuth_deg:190}]};
    const original = structuredClone(options);
    const dialog = {
      addEventListener(event,fn){this.close=fn;},
      showModal(){this.returnValue=action; this.close();},
      querySelectorAll(){return [{value:'2026-11-04'},{value:'2026-11-05'}];}
    };
    const ok = await vm.runInNewContext(source+'\nconfirmPvPeriods(options)',{
      options,PanelState:{stationCheck:()=>({fresh:false})},pvRows:()=>[{dataset:{order:'0'}}],
      lastSetup:{groups:[{items:Object.entries(pvMeta).map(([key,m])=>({key,...m}))}]},
      document:{getElementById:()=>dialog},esc:String,copyFor:ru=>ru
    });
    assert.equal(ok,action==='archive'||action==='correct');
    if (action!=='archive') { assert.deepEqual(options,original); continue; }
    assert.equal(options.panel_start,'2026-11-04');
    assert.equal(options.extra_pv_arrays[0].start,'2026-11-05');
    assert.deepEqual(JSON.parse(JSON.stringify(options.pv_history)),[
      {...savedMain,until:'2026-11-04'},{...savedExtra,until:'2026-11-05'}
    ]);
    assert.deepEqual(pvMeta.pv_history.value,[]);
  }
});

test('seasonal schedules are part of the saved geometry and survive a later switch to fixed tilt',()=>{
  const schedule='03-01=30,11-01=65';
  assert.equal(pvChanges({panel_tilt_schedule:schedule}).length,1);
  const meta = {...pvMeta,panel_tilt_schedule:{value:schedule}};
  assert.equal(pvChanges({panel_tilt_schedule:''},[],meta)[0].old.tilt_schedule,schedule);
  assert.deepEqual(pvChanges({panel_tilt_schedule:schedule},[],meta),[]);
  const extra = {...savedExtra,tilt_schedule:schedule};
  assert.equal(pvChanges({extra_pv_arrays:[extra]})[0].index,0);
});
test('seasonal preview uses local date, inclusive boundaries and previous December',()=>{
  const code = editor.slice(editor.indexOf('function currentTilt('),editor.indexOf('function tiltRow('));
  const resolve = (time)=>vm.runInNewContext(code+'\ncurrentTilt("03-01=32.5,11-15=65","Europe/Paris", new Date(time))',{time});
  assert.equal(resolve('2026-02-28T22:59Z'),65);
  assert.equal(resolve('2026-02-28T23:00Z'),32.5);
  assert.equal(resolve('2026-11-14T23:00Z'),65);
});

const {riskPeriods, hourlyOutageMinutes} = require('../addon_emhass_shadow/frontend/src/panel_state.cjs');
test('hourly outage bars use the observed span and include hours outside risk periods',()=>{
  const profile = Array(24).fill(0);
  profile[7]=.02; profile[18]=.15; profile[19]=.2; profile[20]=.1;
  const risk={risk_hours:[18,19,20],hourly_probability:profile,days_observed:30};
  const bars=hourlyOutageMinutes(risk);
  assert.equal(bars.length,24);
  assert.equal(bars[0],0);
  assert.equal(bars[7],36);
  assert.equal(bars[riskPeriods(risk)[0].peak],360);
  assert.equal(hourlyOutageMinutes({...risk,days_observed:12.3})[19],148);
});
test('hourly outage bars distinguish missing history from zero downtime',()=>{
  const profile=Array(24).fill(0);
  assert.deepEqual(hourlyOutageMinutes({hourly_probability:profile,days_observed:5}),profile);
  for(const days_observed of [undefined,0,-1,Infinity]) {
    assert.deepEqual(hourlyOutageMinutes({hourly_probability:profile,days_observed}),[]);
  }
  const invalid=[null,-1,NaN,Infinity].map(v=>[v,...profile.slice(1)]);
  for(const hourly_probability of [undefined,profile.slice(1),Array(24),...invalid]) {
    assert.deepEqual(hourlyOutageMinutes({hourly_probability,days_observed:5}),[]);
  }
});
test('outage history uses flagged local hours, with total time offline and a peak for each period',()=>{
  const profile = Array(24).fill(0);
  profile[7]=.1; profile[8]=.15; profile[18]=.2; profile[19]=.3; profile[20]=.1;
  profile[13]=.05;
  const risk={risk_hours:[7,8,18,19,20],hourly_probability:profile,days_observed:10};
  const periods=riskPeriods(risk);
  assert.deepEqual(periods.map(p=>p.hours),[[7,8],[18,19,20]]);
  assert.deepEqual(periods.map(p=>p.peak),[8,19]);
  assert.deepEqual(periods.map(p=>p.minutes),[150,360]);
  assert.equal(riskPeriods({...risk,days_observed:13.9})[1].minutes,500);
});
test('outage history joins midnight, handles isolated and all-day hours and ignores duplicates',()=>{
  const risk={risk_hours:[0,1,8,22,23,23,-1,24],hourly_probability:Array(24).fill(.1),days_observed:5};
  risk.hourly_probability[0]=.2;
  const periods=riskPeriods(risk);
  assert.deepEqual(periods.map(p=>p.hours),[[8],[22,23,0,1]]);
  assert.equal(periods[1].peak,0);
  assert.equal(periods[1].minutes,150);
  assert.equal(riskPeriods({...risk,risk_hours:Array.from({length:24},(_,i)=>i)})[0].hours.length,24);
});
test('outage history never invents a peak or duration for incomplete reports',()=>{
  assert.deepEqual(riskPeriods(null),[]);
  assert.deepEqual(riskPeriods({risk_hours:[]}),[]);
  for(const hourly_probability of [undefined,[],[null,.1],[.2,NaN],[.2,-1]]) {
    const [period]=riskPeriods({risk_hours:[0,1],days_observed:10,hourly_probability});
    assert.equal(period.peak,null);
    assert.equal(period.minutes,null);
  }
  const [period]=riskPeriods({risk_hours:[0,1],hourly_probability:[.1,.2]});
  assert.equal(period.peak,1);
  assert.equal(period.minutes,null);
});

test('desktop battery uses live SOC and load, accounts for reserve, capacity and discharge limits', () => {
  const {batteryGauge} = require('../addon_emhass_shadow/frontend/src/panel_state.cjs');
  const r = report();
  r.advisory.current_floor_soc = .3;
  r.replay = {options: {capacity_kwh: 10, min_soc_pct: 10, max_discharge_kw: 4, discharge_efficiency: .9}};
  const g = batteryGauge(r, 80, 2);
  assert.equal(g.stored, 8);
  assert.equal(g.aboveFloor, 5);
  assert.equal(g.minutes, 189);
  assert.equal(batteryGauge(r, 80, 5).limited, true);
  assert.equal(batteryGauge(r, 80, 5).minutes, null);
  assert.equal(batteryGauge(r, 5, 1).minutes, 0);
  assert.equal(batteryGauge(r, 80, 0).minutes, null);
  assert.equal(batteryGauge(r, null, 2).stored, null);
  assert.equal(batteryGauge(report(), 60, 2).minutes, null);
});


test('autonomy uses the UPS reading, including zero, and distinguishes a missing reading from older panels', () => {
  const {backupLoad} = require('../addon_emhass_shadow/frontend/src/panel_state.cjs');
  assert.equal(backupLoad({home:6.5, backup:0.5}), 0.5);
  assert.equal(backupLoad({home:6, backup:0}), 0);
  assert.equal(backupLoad({home:6, backup:null}), null);
  assert.equal(backupLoad({home:6}), 6);
});
