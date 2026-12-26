import {journal as journalTable,strategy,gridSchedule,loadSchedule} from './Indicators'
import PanelState from './panel_state.cjs'
import {dispName, LANG, copyFor, locale, pick, t} from './messages'
import {displayNumber, lastReport, lastStatus, pct, pp, resizeCharts, lastToday, reportTime, siteDate} from './runtime'
import {esc, fx, share} from './format'
import {kwhText, planView} from './overviewCards'
import {EC, TOOLTIP, axisX, axisY, chartFade, chartOf, clockAt, legendStyle} from './chart'

function periodLine(r) {
  const tz = (r.site && r.site.time_zone) || undefined;
  const fmt = (ms, withDate) => new Date(ms).toLocaleString(locale(), Object.assign(
    {timeZone: tz, hour: "2-digit", minute: "2-digit"},
    withDate ? {day: "2-digit", month: "2-digit"} : {}));
  const start = Date.parse(r.issue_utc);
  const hour = start + 3600e3, end = start + 24 * 3600e3;
  // The sun and load tiles count today when its hours are known (PanelState.plan).
  const today = planView.p.solar.window === "today";
  return t(today ? "period_line_today" : "period_line", {start: fmt(start, true), h0: fmt(start), h1: fmt(hour),
    startD: fmt(start, true), endD: fmt(end, true), day: lastToday ? lastToday.date : ""});
}

function renderJournal(journal) {
  const info = PanelState.journalSummary(journal);
  document.getElementById('journal-info').textContent = info.top
    ? t('journal_top',{id:info.top,n:info.count}) : journal.length ? '' : t('journal_none');
  journalTable.value={rows:journal.slice().reverse().map(item => {
    const soc = typeof item.expected === 'number';
    const format = v => String(v) + (soc ? '%' : '');
    const reason = soc ? t('reason_' + item.reason) : pick(item,'reason');
    const label = [dispName(item.inverter), t('zone_n',{n:item.n}), t(soc?'journal_soc':'journal_flag')].join(' · ');
    const change = format(item.before) + ' → ' + format(item.expected) + (item.attempts > 1 ? ' ×' + item.attempts : '');
    const result = t('check_' + item.status) + (item.status === 'changed' ? ' · ' + format(item.observed) : '');
    return [reportTime(item.time),label,change,reason,result];
  })};
}

function renderZones({r, s, p, night, holds, nightValue, nightWhy, applied}) {
  // One value per zone: what is (or would be) written, and why.
  const minPct = Math.min(...p.zones.map(z=>z.target).filter(v=>v != null));
  const reservePct = typeof (r.reserve || {}).floor_soc === 'number' ? Math.round(r.reserve.floor_soc * 100) : null;
  document.getElementById('zones-note').textContent = t(!p.fromOptimizer && p.hasPlan ? 'zones_note_fallback'
    : r.apply_mode === true ? 'zones_note_apply' : 'zones_note_shadow');
  document.getElementById('zones').innerHTML = p.zones.map(z => {
    const now = z.current == null ? '—' : Math.round(z.current)+'%';
    const planCell = z.target == null ? t('zone_unknown')
      : z.change === 'held' || z.change === 'ample' ? esc(t('zone_'+z.change,{v:z.target}))
      : z.change === 'raise' ? `<span class='zone-up'>↑ ${z.target}%</span>`
      : z.change === 'lower' ? `<span class='zone-down'>↓ ${z.target}%</span>`
      : esc(t('zone_same',{v:z.target}));
    // The flag's own reason (the tariff, the reserve) belongs to the flag;
    // "why" explains the zone's value.
    const flagWhy = (LANG === 'en' && z.reasonEn) || z.reason;
    const charge = z.gridCharge == null ? t('charge_none')
      : t((z.flagHeld ? 'flag_held_' : 'charge_') + (z.gridCharge ? 'on' : 'off')) + (flagWhy ? ' — ' + flagWhy : '');
    const reason = z.target == null ? '' : z.gridCharge ? t('zone_why_night')
      : !p.fromOptimizer || (reservePct != null && holds && z.target >= reservePct) ? t('zone_why_reserve')
      : z.target <= minPct ? t('zone_why_min') : t('zone_why_plan');
    return `<tr><td>${esc(t('zone_n',{n:z.n}))}</td><td>${esc(z.from)}</td><td data-label="${t('th_cur_soc')}">${now}</td><td data-label="${t('th_zone_plan')}">${planCell}</td>`
      + `<td data-label="${t('th_zone_charge')}">${esc(charge)}</td><td data-label="${t('th_why')}">${esc(reason)}</td></tr>`;
  }).join('');
  renderZoneTrack(p.zones);
  const strategyTitle = night.state === 'charge' ? t('head_night_charge',{v:kwhText(night.chargeKwh)})
    : night.state === 'none' ? t('head_night_none') : nightValue;
  renderStrategy(r,strategyTitle,nightWhy,s.batteryPct);
  renderReasons(r,s,nightWhy,applied);
}
// Keep the reasoning tied to the report, even when the live meter has moved on.
function renderReasons(r,s,nightWhy,applied) {
  const {solar,outage,night,fromOptimizer} = PanelState.plan(r);
  const tr = copyFor, v = displayNumber, unit = t('unit_kwh');
  const rows = [];
  const add = (tone,path,title,body)=>{
    const text = esc(body).replace(/(≈?\d+(?:[.,]\d+)?(?:%| (?:кВт·ч|кВт|ч|kWh|kW|h)))/gu,'<b>$1</b>');
    rows.push(`<article style="--tone:var(--${tone})"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>
      <div><h3>${esc(title)}</h3><p>${text}</p></div></article>`);
  };
  const alerts = PanelState.reportGroups(r.summary).groups.find(g=>g.key==='attention')?.lines || [];
  const warning = document.getElementById('why-alert');
  warning.hidden = !alerts.length;
  warning.textContent = alerts.join('\n');
  document.getElementById('why-when').textContent = t('report_time',{v:reportTime(r.issue_utc)});

  if (solar.pvKwh != null && solar.loadKwh != null) {
    const gap = solar.loadKwh-solar.pvKwh;
    const amount = v(Math.abs(gap))+' '+unit;
    const title = Math.abs(gap)<.05 ? tr('Генерация близка к расходу','Solar matches demand')
      : gap>0 ? tr('Дефицит солнечной энергии ','Solar shortfall of ')+amount : tr('Избыток ','Surplus of ')+amount;
    add('sun','M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0',
      title,t('head_solar',{pv:v(solar.pvKwh),load:v(solar.loadKwh)}));
  }
  if (outage.reserveKwh != null) {
    const held = outage.reserveKwh>0;
    let body = t('outage_none');
    if (held) {
      body = outage.active ? tr('Сейчас действует резерв на серию отключений.','A reserve for recurring outages is active.') : tr('На случай отключения сети.','For a grid outage.');
      if (outage.reserveHours != null && outage.criticalKw != null)
        body += tr(' При нагрузке ',' At ')+v(outage.criticalKw,2)+' '+t('unit_kw')
          +tr(' запас рассчитан на ',' the target covers ')+v(outage.reserveHours)+' '+t('hours_unit')+'.';
      if (outage.shortfallKwh > 0) body += ' '+t('outage_not_fit',{v:v(outage.shortfallKwh)});
    }
    add('good','M12 2 4 5v6q0 7 8 11 8-4 8-11V5Z M9 12l2 2 4-5',
      held ? t('outage_reserve',{v:v(outage.reserveKwh)}) : tr('Резерв','Reserve'),body);
  }
  const charge = night.state==='charge';
  const nightTitle = charge ? tr('Из сети ночью ≈','Overnight grid charge ≈')+v(night.chargeKwh)+' '+unit
    : night.state==='none' ? tr('Без ночной зарядки','No overnight charge') : tr('Заряд батареи','Battery charging');
  if (night.state==='none' && night.chargeKwh != null) {
    nightWhy = tr('По расчёту, батареи и солнца хватит на часы дорогого тарифа.',
      'The battery and solar generation should cover peak-rate hours.');
  }
  add('night','M20.5 14A9 9 0 0 1 10 3.5 9 9 0 1 0 20.5 14Z',
    fromOptimizer && night.chargeKwh != null ? nightTitle : tr('План зарядки','Charging plan'),
    r.advisory.optimizer?.floor_relaxed ? t('opt_floor_relaxed')
      : night.state==='none' && night.chargeKwh == null ? t('night_why_no_plan') : nightWhy);

  let changes = applied;
  if (s.application==='unchanged') changes = tr('В этом расчёте новых записей не было.','No writes during this run.');
  if (s.application==='held' && !r.advisory.held_commands?.length && Array.isArray(r.advisory.held_zones)) {
    const zones = r.advisory.held_zones.join(', ');
    changes = tr('По правилам записи пока не меняем настройки зон ','Write rules kept the settings for zones ')+zones+'.';
  }
  const floor = r.advisory.recommended_floor_soc;
  const floorText = Number.isFinite(floor) ? tr('Рекомендуемый минимум заряда ','Recommended charge floor ')+v(floor*100,0)+'%. ' : '';
  add(s.hasWriteErrors?'warn':'accent','M5 3h14v18H5Z M8 7h8v4H8Z M9 16h.1M12 16h.1M15 16h.1',
    tr('Инвертор','Inverter'),floorText+(changes || t('application_'+s.application)));
  document.getElementById('why-reasons').innerHTML = rows.join('');
}

// The full report groups its lines by subject, attention first.
function renderReportGroups(text) {
  const {groups} = PanelState.reportGroups(text);
  document.getElementById('noticefulltext').innerHTML = groups.map(g =>
    `<h4>${esc(t('group_'+g.key))}</h4><ul>${g.lines.map(line=>`<li>${esc(line)}</li>`).join('')}</ul>`).join('');
}

function batteryRuns(soc) {
  const runs = [];
  for (let i=1;i<soc.length;i++) {
    const delta = soc[i]-soc[i-1];
    const kind = Math.abs(delta)<.0001 ? 0 : Math.sign(delta);
    const prev = runs.at(-1);
    if (prev && prev.kind === kind) prev.end = i;
    else runs.push({start:i-1,end:i,kind});
  }
  return runs;
}

let planSpan = 24;
function renderStrategy(report, headline, why, initialPct) {
  const opt = report.advisory.optimizer;
  const el = document.getElementById('strategy');
  const start = Date.parse(report.issue_utc);
  el.hidden = !opt?.soc_opt?.length || !Number.isFinite(start) || initialPct == null;
  if (el.hidden) return;
  const byId = id=>document.getElementById(id);
  const range = byId('plan-range');
  range.hidden = opt.soc_opt.length < 48;
  const n = Math.min(range.hidden ? 24 : planSpan,opt.soc_opt.length);
  for (const button of range.children) {
    const span = Number(button.dataset.span);
    button.textContent = span+' '+t('hours_unit');
    button.setAttribute('aria-pressed',String(span===n));
    button.onclick = ()=>{ planSpan=span; renderStrategy(report,headline,why,initialPct); };
  }
  byId('strategy-title').textContent = opt.floor_relaxed ? t('zones_note_fallback') : headline;
  byId('strategy-why').textContent = (opt.floor_relaxed ? t('opt_floor_relaxed') : why)
    +' · '+reportTime(report.issue_utc);
  // SOC_opt records the END of each interval. The initial reading is time zero.
  const soc = [initialPct/100,...opt.soc_opt.slice(0,n)];
  const at = i=>start+i*3600000;
  const time = i=>clockAt(at(i));
  const pctAt = i=>displayNumber(soc[i]*100,0)+'%';
  const low = soc.indexOf(Math.min(...soc)), high = soc.indexOf(Math.max(...soc));
  strategy.value=[
    [copyFor('В начале','Start'),pctAt(0)],
    [copyFor('Мин.','Min')+' · '+time(low),pctAt(low),EC.predicted],
    [copyFor('Макс.','Max')+' · '+time(high),pctAt(high),EC.planCharge],
    ['+'+n+' '+t('hours_unit'),pctAt(n)]
  ];
  const floor = soc.map((_,i)=>report.advisory.floor_profile?.[Math.max(0,i-1)]?.floor_soc);
  const labels = soc.map((_,i)=>reportTime(new Date(at(i)).toISOString()));
  chartOf('strategy-chart').setOption({
    animation:false,grid:{left:40,right:24,top:16,bottom:28},
    tooltip:{...TOOLTIP,trigger:'axis',valueFormatter:x=>x==null?'—':displayNumber(x)+'%'},
    xAxis:{...axisX(labels),boundaryGap:false,axisLabel:{color:EC.ink,interval:n===48?11:5,
      hideOverlap:true,formatter:(_,i)=>time(i)}},
    yAxis:{...axisY(0,100,''),interval:25,axisLabel:{color:EC.ink,formatter:'{value}%'}},
    series:[{type:'line',name:t('ser_charge_plan'),showSymbol:false,data:soc.map(x=>x*100),
      itemStyle:{color:EC.planCharge},lineStyle:{width:3},areaStyle:{color:chartFade(EC.actual)},
      markPoint:{symbol:'circle',symbolSize:8,label:{show:false},data:[{type:'min'},{type:'max'}]}},
      {type:'line',name:t('ser_floor'),step:'start',showSymbol:false,data:floor.map(f=>f==null?null:f*100),
       itemStyle:{color:EC.predicted},lineStyle:{type:'dashed'},areaStyle:{opacity:.06}}],
  },true);
  byId('strategy-key').innerHTML = '<span style="color:var(--plan-charge)">━ '+t('ser_charge_plan')+'</span>'
    +(floor.some(Number.isFinite)?'<span style="color:var(--sun-predicted)">┄ '+copyFor('Порог заряда','Charge floor')+'</span>':'');
  const timeline = byId('schedule');
  const lines = batteryRuns(soc).map(({start:i,end:j,kind},idx,runs)=>{
    const action = kind>0 ? copyFor('Заряд','Charging') : kind<0 ? copyFor('Разряд','Discharging') : copyFor('Ожидание','Idle');
    const date = !idx || siteDate(at(i))!==siteDate(at(runs[idx-1].start)) ? siteDate(at(i)) : '';
    return (date ? '<small>'+date+'</small>' : '')+'<div class="schedule-line"><time>'+time(i)+'–'+time(j)+'</time><b style="color:'
      +(kind>0?EC.planCharge:kind<0?'var(--plan-discharge)':'var(--muted)')+'">'+action+'</b><span>'+pctAt(i)
      +(kind?' → '+pctAt(j):'')+'</span></div>';
  });
  const open = timeline.querySelector('details')?.open;
  timeline.innerHTML = '<h4>'+copyFor('Этапы плана','Battery schedule')+' · '+n+' '+t('hours_unit')+'</h4>'+lines.slice(0,4).join('')
    +(lines.length>4?'<details '+(open?'open':'')+'><summary>'+copyFor('Ещё','More')+' ('+(lines.length-4)+')</summary>'+lines.slice(4).join('')+'</details>':'');
  const cost = byId('plan-cost');
  const amounts = [opt.cost_baseline_day1,opt.cost_plan_day1,opt.savings_day1];
  cost.hidden = !opt.tariff_enabled || !amounts.every(Number.isFinite);
  if (!cost.hidden) {
    const titles = [copyFor('Без батареи','Without battery'),copyFor('По плану','Planned'),amounts[2]>=0 ? copyFor('Экономия','Saving') : copyFor('Разница','Difference')];
    cost.innerHTML = '<h4>'+copyFor('Прогноз затрат · 24 ч','Estimated cost · 24 h')+'</h4>'
      +amounts.map((a,i)=>'<p>'+titles[i]+'<b>'+displayNumber(a,2)+'</b></p>').join('')
      +'<small>'+copyFor('В единицах тарифа. Сравнение с работой без батареи.','Tariff units. Compared with running without a battery.')+'</small>';
  }
}

function renderZoneTrack(zones) {
  const track = document.getElementById('zone-track'), detail = document.getElementById('zone-detail');
  const clock = clockAt(Date.now());
  const current = zones.map(z=>z.from && z.from<=clock).lastIndexOf(true);
  const active = current<0 ? zones.length-1 : current;
  const rows = document.getElementById('zones').rows;
  const focused = track.contains(document.activeElement);
  const select = i=>{
    for (const button of track.children) button.setAttribute('aria-pressed',String(button===track.children[i]));
    const cells = Array.from(rows[i].cells);
    detail.textContent = (i===active ? copyFor('Сейчас','Now')+' · ' : '')+cells[0].textContent+' · '+cells.slice(2).filter(c=>c.textContent)
      .map(c=>c.dataset.label+' — '+c.textContent).join(' · ');
  };
  track.replaceChildren(...zones.map((z,i)=>{
    const button = document.createElement('button');
    button.type='button';
    button.innerHTML=esc(z.from)+'<b>'+(z.target==null?'—':esc(z.target)+'%')+'</b>';
    if (i===active) button.setAttribute('aria-current','time');
    button.onclick=()=>{track.dataset.selected=i; select(i);};
    return button;
  }));
  const index = Number(track.dataset.selected);
  if (!zones.length) { detail.textContent=''; return; }
  const selected = zones[index] ? index : active;
  select(selected);
  if (focused) track.children[selected].focus({preventScroll:true});
}

function renderPlanAdvice(a) {
  const flex = a.deferrable || [];
  document.getElementById("flexwrap").style.display = flex.length ? "block" : "none";
  loadSchedule.value={
    headers:['th_load','th_window','th_on_sun','th_from_curtailment'].map(k=>t(k)),
    rows:flex.map(f=>[f.name,f.start_local?f.start_local+'–'+f.end_local:pick(f,'reason')||'—',
      f.start_local?share(f.solar_share):'—',f.start_local?fx(f.free_solar_kwh,1)+' '+t('unit_kwh'):'—'])
  };
  const gc=a.grid_charge||[];
  document.getElementById('gcwrap').style.display=gc.length?'block':'none';
  gridSchedule.value={
    headers:['th_zone','th_now','th_needed','th_why'].map(k=>t(k)),
    rows:gc.map(g=>[t('zone_n',{n:g.n}),g.current??'—',g.target_state??t(g.desired?'gc_on':'gc_off'),pick(g,'reason')])
  };
}

function renderOptimizer(opt, profile, r) {
  const card = document.getElementById("optcard");
  if (!opt) { card.style.display = "none"; return; }
  card.style.display = "block";
  const bits = [t("opt_status", {v: opt.status})];
  if (opt.cost_plan != null) bits.push(t("opt_cost", {v: opt.cost_plan}));
  if (opt.cost_baseline != null) bits.push(t("opt_baseline", {v: opt.cost_baseline}));
  if (opt.savings != null) bits.push(t("opt_savings", {v: opt.savings}));
  if (opt.tariff_enabled && opt.grid_charge_kwh_cheap >= 0.3)
    bits.push(t("opt_night_charge", {v: opt.grid_charge_kwh_cheap}) +
      (opt.night_margin_kwh >= 0.3 ? t("opt_night_margin", {v: opt.night_margin_kwh}) : ""));
  if (opt.tariff_enabled && opt.night_scenario)
    bits.push(t("opt_night_scenario", {pv: opt.night_scenario.pv.toUpperCase(),
      load: opt.night_scenario.load.toUpperCase()}));
  if (opt.floor_relaxed) bits.push(t("opt_floor_relaxed"));
  document.getElementById("optnote").textContent = bits.join(" · ");
  const tz = (r.site && r.site.time_zone) || undefined;
  const start = Date.parse(r.issue_utc);
  const labels = opt.soc_opt.map((_, i) => new Date(start + i * 3600e3).toLocaleString(locale(),
    {timeZone: tz, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"}));
  const floor = opt.soc_opt.map((_, i) => profile[i] ? Math.round(profile[i].floor_soc * 100) : null);
  chartOf("optchart").setOption({
    animationDurationUpdate: document.getElementById('optchart').closest('#chart-dialog') ? 0 : 600,
    grid: {left: 44, right: 16, top: 30, bottom: 28},
    legend: legendStyle([t("ser_charge_plan"), t("ser_floor")], "optchart"),
    tooltip: Object.assign({trigger: "axis"}, TOOLTIP, {valueFormatter: v => v == null ? "—" : v + "%"}),
    xAxis: Object.assign(axisX(labels), {axisLabel: {color: EC.ink, interval: 5,
      formatter: v => v.slice(-5)}}),
    yAxis: axisY(0, 100, "%"),
    series: [
      {name: t("ser_charge_plan"), type: "line", smooth: 0.3, showSymbol: false,
       data: opt.soc_opt.map(v => Math.round(v * 100)),
       lineStyle: {width: 2, color: EC.soc}, itemStyle: {color: EC.soc},
       areaStyle: {color: new echarts.graphic.LinearGradient(0, 0, 0, 1,
         [{offset: 0, color: EC.socStart}, {offset: 1, color: EC.socEnd}])}},
      {name: t("ser_floor"), type: "line", step: "middle", showSymbol: false, data: floor,
       lineStyle: {width: 2, type: "dashed", color: EC.ink}, itemStyle: {color: EC.ink}},
    ],
  });
}

function renderFloorProfile(profile, risk) {
  const el = document.getElementById("floorchart");
  if (!profile.length) { el.innerHTML = '<span class="muted">' + t("no_data") + "</span>"; return; }
  chartOf("floorchart").setOption({
    animationDurationUpdate: el.closest('#chart-dialog') ? 0 : 600,
    grid: {left: 44, right: 16, top: 16, bottom: 28},
    tooltip: Object.assign({trigger: "axis"}, TOOLTIP, {valueFormatter: v => v + "%"}),
    xAxis: Object.assign(axisX(profile.map(s => s.start_local.slice(0, 5))),
      {axisLabel: {color: EC.ink, interval: 2}}),
    yAxis: axisY(0, 100, "%"),
    series: [{name: t("ser_floor_soc"), type: "line", step: "middle", showSymbol: false,
      data: profile.map(s => Math.round(s.floor_soc * 100)),
      lineStyle: {width: 2, color: EC.soc}, itemStyle: {color: EC.soc},
      areaStyle: {color: EC.socArea}}],
  });
  const note = document.getElementById("floornote");
  const maxF = Math.max(...profile.map(s => s.floor_soc));
  const minF = Math.min(...profile.map(s => s.floor_soc));
  let text = t("floor_range", {lo: Math.round(minF * 100), hi: Math.round(maxF * 100)});
  if (risk && risk.risk_windows && risk.risk_windows.length)
    text += t("floor_risk", {v: risk.risk_windows.join(", ")});
  note.textContent = text;
}

function render(r) {
  renderZones(planView);

  // Older reports have no short summary: show their full text as before.
  document.getElementById("noticetext").textContent = r.summary || r.notification;
  document.getElementById("noticefull").hidden = !(r.summary || r.notification);
  renderReportGroups(r.summary ? r.notification : "");
  const a = r.advisory;
  document.getElementById("period").innerHTML = periodLine(r);
  document.getElementById("rec").textContent = pct(a.recommended_floor_soc);
  const d = document.getElementById("delta");
  d.textContent = pp(a.delta_pp);
  d.className = "chip " + (a.delta_pp > 0 ? "up" : a.delta_pp < 0 ? "down" : "same");
  document.getElementById("curfloor").textContent =
    t("curfloor", {cur: pct(a.current_floor_soc), batt: r.battery_now_pct});
  const sun = planView.p.solar, today = sun.window === "today";
  const loadTitle = document.querySelector('[data-i18n="card_load"], [data-i18n="card_load_today"]');
  loadTitle.dataset.i18n = today ? "card_load_today" : "card_load";
  loadTitle.textContent = t(loadTitle.dataset.i18n);
  document.getElementById("load").textContent =
    (today ? fx(sun.loadKwh, 1) : r.load_forecast_kwh_24h.p50) + " " + t("unit_kwh");
  document.getElementById("loadband").textContent = today
    ? t("loadband_today", {done: fx(sun.loadDoneKwh, 1), ahead: fx(sun.loadAheadKwh, 1)})
    : t("loadband", {p10: r.load_forecast_kwh_24h.p10, p90: r.load_forecast_kwh_24h.p90});
  renderPlanAdvice(a);
  drawPlanDetails();
}

export function renderOptimization() {
  document.getElementById('optimization-content').hidden = !lastReport;
  document.getElementById('optimization-empty').hidden = !!lastReport;
  renderJournal(lastStatus.write_journal || []);
  if (lastReport) render(lastReport);
}

// The optimizer and reserve canvases are inside a collapsed <details>.
// Initialize them with the actual width, only once they can be seen.
export function drawPlanDetails() {
  if (!lastReport || document.getElementById('view-optimization').hidden ||
      !document.getElementById('plan-details').open) return;
  const {optimizer, floor_profile: profile = []} = lastReport.advisory;
  renderFloorProfile(profile || [], lastReport.outage_risk);
  renderOptimizer(optimizer, profile || [], lastReport);
  resizeCharts();
}
