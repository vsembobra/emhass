import {strategy,gridSchedule,loadSchedule} from './Indicators'
import PanelState from './panel_state.cjs'
import {LANG, copyFor, locale, pick, t} from './messages'
import {displayNumber, lastReport, lastToday, panelOnline, reportTime, riskDuration, setAnswer, siteDate, siteHour} from './runtime'
import {esc, fx, share} from './learningCards'
import {kwhText, localTime, renderFlow, setInfo} from './overviewCards'
import {EC, TOOLTIP, axisX, axisY, chartFade, chartOf, clockAt, legendStyle} from './forecastCharts'

function renderRisk(risk, reason) {
  const el = document.getElementById('risk');
  el.hidden = !Array.isArray(risk?.risk_hours);
  if (el.hidden) { delete el.dataset.start; return; }
  const windows = PanelState.riskPeriods(risk);
  const list = document.getElementById('risk-windows');
  const bars = document.getElementById('risk-hours');
  const summary = document.getElementById('risk-peak');
  const minutes = PanelState.hourlyOutageMinutes(risk);
  const max = Math.max(0,...minutes);
  const note = document.getElementById('risk-reason');
  note.textContent = reason || '';
  note.hidden = !reason;
  const mean = Number.isFinite(risk.mean_duration_hours) ? Math.round(60*risk.mean_duration_hours) : null;
  const days = Number.isFinite(risk.days_observed) ? risk.days_observed.toLocaleString(locale(),{
    style:'unit',unit:'day',unitDisplay:'long',maximumFractionDigits:1
  }) : '—';
  const count = risk.outages_count;
  const outages = t('risk_outages')[new Intl.PluralRules(locale()).select(count)];
  document.getElementById('risk-detail').textContent = t('risk_stats',{
    d:days,n:displayNumber(count)+' '+outages,v:riskDuration(mean).replaceAll(' ',' ')
  });
  list.hidden = !windows.length;
  el.querySelector('.risk-body').hidden = !max;
  document.getElementById('risk-max').textContent = t('risk_max',{v:riskDuration(max)});
  const pad = h=>String(h).padStart(2,'0');
  const range = (a,b)=>pad(a)+':00–'+pad(b)+':00';
  const label = hours=>range(hours[0],hours.at(-1)+1);
  const total = value=>t('risk_total',{v:riskDuration(value),d:days});
  bars.innerHTML = minutes.map((value,h)=>{
    const i = windows.findIndex(w=>w.hours.includes(h));
    const text = esc(range(h,h+1)+' · '+total(value)+' · '+t('risk_local'));
    return '<i role="img" aria-label="'+text+'" title="'+text+'" '+(i<0?'':'data-window="'+i+'" ')+
      'class="'+(value?'':'empty')+'" style="height:'+(max ? value/max*100 : 0)+'%"></i>';
  }).join('');
  if (!windows.length) {
    delete el.dataset.start;
    list.replaceChildren();
    summary.textContent = t(minutes.length ? 'risk_none' : 'risk_missing');
    return;
  }
  const icons = [
    'M20.5 14A9 9 0 0 1 10 3.5 9 9 0 1 0 20.5 14Z M17 3v6 M14 6h6',
    'M2 18h20 M5 21h14 M6 15a6 6 0 0 1 12 0 M12 2v4 M3.5 7l2 2 M20.5 7l-2 2 M1 14h2 M21 14h2',
    'M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0 M12 2v2 M12 20v2 M2 12h2 M20 12h2 M5 5l1.5 1.5 M17.5 17.5L19 19 M5 19l1.5-1.5 M17.5 6.5L19 5',
    'M20.5 14A9 9 0 0 1 10 3.5 9 9 0 1 0 20.5 14Z'
  ];
  const focused = list.contains(document.activeElement) ? document.activeElement.dataset.window : null;
  list.innerHTML = windows.map(({hours,peak,minutes},i)=>{
    const path = icons[Math.floor((peak ?? hours[0])/6)];
    const text = esc(label(hours)+(minutes==null ? '' : ' · '+total(minutes))+' · '+t('risk_local'));
    return '<button type="button" data-window="'+i+'" aria-controls="risk-hours risk-peak" title="'+text+'" aria-label="'+text+'">'+
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+path+'"/></svg>'+label(hours)+'</button>';
  }).join('');
  function select(i) {
    const {hours,peak} = windows[i];
    [...bars.children].forEach((bar,h)=>{
      bar.classList.toggle('selected',hours.includes(h));
      bar.classList.toggle('peak',h===peak);
    });
    [...list.children].forEach((button,index)=>button.setAttribute('aria-pressed',String(index===i)));
    const showPeak = max && peak!=null;
    const name = showPeak ? t('risk_peaks')[Math.floor(peak/6)] : t('risk_window');
    const value = showPeak ? range(peak,peak+1) : label(hours);
    const detail = showPeak ? total(minutes[peak]) : t(minutes.length ? 'risk_none' : 'risk_missing');
    summary.innerHTML = '<span>'+name+' · <strong>'+value+'</strong></span><span>'+detail+'</span>';
  }
  list.onclick = bars.onclick = event=>{
    const target = event.target.closest('[data-window]');
    if (!target) return;
    const i = +target.dataset.window;
    el.dataset.start = windows[i].hours[0];
    select(i);
  };
  let chosen = windows.findIndex(w=>w.hours[0]===Number(el.dataset.start));
  if (chosen<0) {
    delete el.dataset.start;
    const peaks = windows.map(w=>w.peak==null ? -1 : risk.hourly_probability[w.peak]);
    chosen = peaks.indexOf(Math.max(...peaks));
  }
  select(chosen);
  if (focused != null) list.children[focused]?.focus({preventScroll:true});
}


function renderPlan(s) {
  if (!s.hasReport) { renderRisk(null); document.getElementById('decision').innerHTML = ''; return; }
  const r = lastReport, p = PanelState.plan(r, lastToday), o = p.outage, sun = p.solar, night = p.night;
  const head = [];

  // 1. An outage.
  const hoursOf = v => v == null ? '—' : displayNumber(v);
  let tone = '', status, why = '';
  const holds = o.reserveKwh != null && o.reserveKwh > 0;
  if (o.now) {
    tone = o.now.enough ? 'warn' : 'bad';
    status = o.now.enough ? t('outage_now_enough',{h:hoursOf(o.now.autonomy_h)})
      : t('outage_now_short',{h:hoursOf(o.now.autonomy_h), v:kwhText(o.now.shortfall_kwh), kw:displayNumber(o.now.cut_kw,2)});
    head.push(t('head_outage_now'));
  } else if (o.reserveKwh == null) {
    status = t('outage_unknown');
  } else if (!holds) {
    tone = 'good';
    status = o.autonomyHours == null ? t('outage_quiet') : t('outage_quiet_ok',{h:hoursOf(o.autonomyHours)});
    head.push(t('head_quiet'));
  } else if (o.covered == null) {
    status = t('outage_unknown');
    head.push(t('head_reserve',{v:kwhText(o.reserveKwh), h:hoursOf(o.reserveHours)}));
  } else {
    tone = o.covered ? 'good' : 'warn';
    status = t(o.covered ? 'outage_covered' : 'outage_short',{v:kwhText(o.availableKwh), h:hoursOf(o.autonomyHours)});
    head.push(t(o.covered ? 'head_reserve_ok' : 'head_reserve_short',{v:kwhText(o.reserveKwh), h:hoursOf(o.reserveHours)}));
  }
  if (holds && o.criticalKw != null && o.reserveHours != null) {
    why = t(o.active ? 'outage_why_series' : 'outage_why_baseline',{kw:displayNumber(o.criticalKw,2), h:hoursOf(o.reserveHours)})
      + (o.active && o.holdUntil ? t('outage_until',{v:o.holdUntil}) : '');
  }
  if (o.shortfallKwh > 0) { tone = 'bad'; why = t('outage_not_fit',{v:kwhText(o.shortfallKwh)}); }
  const autonomy = o.now ? o.now.autonomy_h : o.autonomyHours;
  setAnswer('outage', tone, autonomy == null ? '—' : hoursOf(autonomy)+' '+t('hours_unit'));
  const shield = document.getElementById('shield-mark');
  shield.style.display = !panelOnline || s.stale || o.covered == null || !holds ? 'none' : '';
  shield.setAttribute('d',tone === 'good' && !s.floorRelaxed && s.grid !== 'off' ? 'M-10 0-3 7 11-8' : 'M0-10V2M0 10v1');
  const required = holds ? t('required',{h:hoursOf(o.reserveHours),v:kwhText(o.reserveKwh)}) : t('outage_none');
  document.getElementById('outage-status').textContent = o.now || o.reserveKwh == null ? status
    : o.shortfallKwh > 0 ? why : required;
  if (holds && s.grid !== 'off' && !o.now && o.covered != null && !s.stale && panelOnline && !o.shortfallKwh && !s.floorRelaxed) {
    const readiness = document.createElement('strong');
    readiness.className = o.covered ? 'ok' : 'warning';
    readiness.textContent = t(o.covered ? 'ready' : 'insufficient');
    document.getElementById('health').append(readiness);
  }
  document.getElementById('outage-load').textContent = !o.now && o.criticalKw > 0 ? t('critical',{kw:displayNumber(o.criticalKw,2)}) : '';
  const down = PanelState.todayGridDown(lastToday);
  setInfo('outage', [status,why,down == null ? '' : down ? t('outage_today_hours',{d:lastToday.date,h:down}) : t('outage_today_none',{d:lastToday.date})]);
  renderRisk(r.outage_risk, why);

  // 2. The sun: today from midnight, or the next 24 hours while today is unknown.
  const lost = sun.curtailedKwh;
  const today = sun.window === 'today';
  const title = document.querySelector('#card-solar h3 [data-i18n]');
  title.dataset.i18n = today ? 'q_solar_today' : 'q_solar';
  title.textContent = t(title.dataset.i18n);
  const issue = Date.parse(r.issue_utc);
  setAnswer('solar', '', sun.pvKwh == null ? t('solar_unknown') : kwhText(sun.pvKwh));
  if (sun.pvKwh != null) {
    const unit = document.createElement('small');
    unit.textContent = ' '+t('unit_kwh');
    document.getElementById('solar-value').append(unit);
  }
  document.getElementById('solar-now').textContent = today ? t('solar_expected',{v:kwhText(sun.producedKwh)})
    : sun.loadKwh == null ? '' : t('solar_vs_load',{v:kwhText(sun.loadKwh)});
  document.getElementById('solar-fixed').textContent = sun.forecastKwh == null ? ''
    : t(sun.forecastFrom ? 'solar_forecast_first' : 'solar_forecast',{v:kwhText(sun.forecastKwh),h:sun.forecastFrom || sun.forecastIssued});
  const range = document.getElementById('solar-range');
  range.hidden = sun.pvLowKwh == null || sun.pvHighKwh == null || sun.pvKwh == null;
  document.getElementById('solar-band').textContent = range.hidden ? '' : 'P10–P90 · '+kwhText(sun.pvLowKwh)+'–'+kwhText(sun.pvHighKwh)+' '+t('unit_kwh');
  if (!range.hidden) range.innerHTML = `<div class="sub">${t('quantiles')}, ${t('unit_kwh')}</div><div class="quantiles">`
    + [sun.pvLowKwh,sun.pvKwh,sun.pvHighKwh].map((v,i)=>`<span>P${10+i*40}<b>${kwhText(v)}</b></span>`).join('')+'</div>';
  renderFlow(sun);
  const gap = night.tomorrowGapKwh;
  setInfo('solar', [
    today ? t('solar_today_done',{done:kwhText(sun.producedKwh), ahead:kwhText(sun.aheadKwh)}) : '',
    !today && Number.isFinite(issue) ? t('when_24h',{a:reportTime(r.issue_utc),b:reportTime(new Date(issue+864e5).toISOString())}) : '',
    sun.lowestSocPct == null ? '' : t('solar_room',{v:sun.lowestSocPct, t:localTime(sun.lowestSocUtc)}),
    gap == null ? '' : t(gap >= 0.5 ? 'solar_tomorrow_short' : 'solar_tomorrow_ok',
      {pv:kwhText(sun.tomorrowPvKwh), load:kwhText(sun.tomorrowLoadKwh), gap:kwhText(gap)})]);
  if (sun.pvKwh != null && sun.loadKwh != null) {
    head.push(t((today ? 'head_solar_today' : 'head_solar') + (lost != null && lost >= 0.5 ? '_lost' : ''),
      {pv:kwhText(sun.pvKwh), load:kwhText(sun.loadKwh), lost:kwhText(lost)}));
  }

  // 3. The night charge.
  let nightValue, nightWhy, nightTone = '';
  if (night.state === 'charge') {
    const vars = {v:kwhText(night.chargeKwh), pct:night.targetPct};
    nightValue = t('night_charge', vars);
    nightWhy = gap != null && gap >= 0.5 ? t('night_why_gap',{v:kwhText(gap)}) : t('night_why_charge');
    if (night.marginKwh >= 0.3) nightWhy += ' ('+t('night_margin',{v:kwhText(night.marginKwh)})+')';
    head.push(t(night.targetPct == null ? 'head_night_charge' : 'head_night_charge_to', vars));
  } else if (night.state === 'none') {
    nightValue = t('night_none'); nightWhy = t('night_why_none'); nightTone = 'good';
    head.push(t('head_night_none'));
  } else if (night.state === 'no_tariff') {
    nightValue = t('night_no_tariff'); nightWhy = t('night_why_no_tariff');
    head.push(t('head_no_tariff'));
  } else {
    nightValue = t('night_no_plan'); nightWhy = t('night_why_no_plan'); nightTone = 'warn';
    head.push(t('head_no_plan'));
  }

  setAnswer('night', nightTone, nightValue);
  // The plan's night: tonight once past noon, the night just ending before it.
  const planIssue = Date.parse(r.issue_utc);
  const nightStart = Number.isFinite(planIssue) ? planIssue - (siteHour(planIssue) < 12 ? 864e5 : 0) : null;
  document.getElementById('night-when').textContent = nightStart == null ? ''
    : t('when_night',{a:siteDate(nightStart), b:siteDate(nightStart, 1)});
  document.getElementById('night-why').textContent = night.state === 'no_plan' || night.state === 'no_tariff' ? nightWhy
    : [night.state === 'none' ? t('bought',{v:kwhText(night.chargeKwh)}) : '',
       night.targetPct == null ? '' : t('zone_goal',{p:night.targetPct})].filter(Boolean).join(' · ');
  if (s.calibrationWindow) document.getElementById('night-when').textContent += ' · '+t('night_calibration',{v:s.calibrationWindow});
  const base = night.costDay != null && night.savingsDay != null ? night.costDay + night.savingsDay : null;
  const scenario = night.scenario && night.state !== 'no_plan' && night.state !== 'no_tariff' ? t('night_scenario_'+night.scenario)+'. ' : '';
  const riskLabels = {outage:copyFor('серия отключений','outage series'),low_soc:copyFor('заряд близок к резерву','charge near reserve'),
    uncertain:copyFor('неопределённый прогноз','uncertain forecast')};
  const risks = (r.advisory?.optimizer?.night_scenario?.risks || []).map(k=>riskLabels[k]).filter(Boolean);
  if (risks.length) document.getElementById('night-why').textContent += ' · '+scenario+risks.join(', ');
  setInfo('night', [nightWhy,scenario + (base == null ? ''
    : t('night_cost',{cost:displayNumber(night.costDay), base:displayNumber(base), save:displayNumber(night.savingsDay)}))]);

  // The headline: the three answers in one breath, then what reached the inverter.
  const a = r.advisory || {};
  let applied;
  if (s.mode === 'shadow' || r.apply_mode !== true) applied = t('head_shadow');
  else if (s.hasWriteErrors) applied = t('head_errors',{v:a.apply_errors.join('; ')});
  else if (s.application === 'paused') applied = t('head_paused');
  else if (Array.isArray(a.applied) && a.applied.length) applied = t('head_written',{v:a.applied.join(', ')});
  else if (a.held_commands?.length) applied = '';
  else if (s.application === 'held' || s.application === 'ample') applied = t('application_'+s.application);
  else applied = s.deferredCount > 0 ? '' : t('head_unchanged');
  if (a.held_commands?.length && s.mode === 'apply' && r.apply_mode === true) {
    const groups = new Map();
    for (const {inverter,kind,n} of a.held_commands) {
      const key = kind+'|'+inverter;
      if (!groups.has(key)) groups.set(key,{inverter,kind,zones:[]});
      groups.get(key).zones.push(n);
    }
    for (const {inverter,kind,zones} of groups.values()) {
      const label = t(zones.length === 1 ? 'zone_n' : 'held_zones',{n:zones.join(', ')});
      applied += (applied ? ' ' : '') + (inverter ? inverter+' · ' : '') + t('held_'+kind,{zones:label});
    }
  } else if (s.deferredCount > 0 && r.apply_mode === true) {
    applied += (applied ? ' ' : '') + t('head_deferred_plain',{n:s.deferredCount});
  }
  document.getElementById('decision').innerHTML = `<h2>${esc(t('decision_title'))}</h2><ul>`
    + head.map(line=>`<li>${esc(line)}</li>`).join('') + `</ul><div class='applied'>${esc(applied)}</div>`;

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
    [copyFor('Мин.','Min')+' · '+time(low),pctAt(low),'#ffca64'],
    [copyFor('Макс.','Max')+' · '+time(high),pctAt(high),'#6dddb1'],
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
      itemStyle:{color:'#62deb0'},lineStyle:{width:3},areaStyle:{color:chartFade('#42bd8a')},
      markPoint:{symbol:'circle',symbolSize:8,label:{show:false},data:[{type:'min'},{type:'max'}]}},
      {type:'line',name:t('ser_floor'),step:'start',showSymbol:false,data:floor.map(f=>f==null?null:f*100),
       itemStyle:{color:'#ffca64'},lineStyle:{type:'dashed'},areaStyle:{opacity:.06}}],
  },true);
  byId('strategy-key').innerHTML = '<span style="color:#62deb0">━ '+t('ser_charge_plan')+'</span>'
    +(floor.some(Number.isFinite)?'<span style="color:#ffca64">┄ '+copyFor('Порог заряда','Charge floor')+'</span>':'');
  const timeline = byId('schedule');
  const lines = batteryRuns(soc).map(({start:i,end:j,kind},idx,runs)=>{
    const action = kind>0 ? copyFor('Заряд','Charging') : kind<0 ? copyFor('Разряд','Discharging') : copyFor('Ожидание','Idle');
    const date = !idx || siteDate(at(i))!==siteDate(at(runs[idx-1].start)) ? siteDate(at(i)) : '';
    return (date ? '<small>'+date+'</small>' : '')+'<div class="schedule-line"><time>'+time(i)+'–'+time(j)+'</time><b style="color:'
      +(kind>0?'#62deb0':kind<0?'#80caff':'var(--muted)')+'">'+action+'</b><span>'+pctAt(i)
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

function labelTableCells(table) {
  const titles = [...table.tHead.rows[0].cells].map(cell=>cell.textContent);
  for (const cell of table.querySelectorAll('td')) cell.dataset.label = titles[cell.cellIndex];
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
         [{offset: 0, color: "rgba(57,135,229,.35)"}, {offset: 1, color: "rgba(57,135,229,0)"}])}},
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
      areaStyle: {color: "rgba(57,135,229,.18)"}}],
  });
  const note = document.getElementById("floornote");
  const maxF = Math.max(...profile.map(s => s.floor_soc));
  const minF = Math.min(...profile.map(s => s.floor_soc));
  let text = t("floor_range", {lo: Math.round(minF * 100), hi: Math.round(maxF * 100)});
  if (risk && risk.risk_windows && risk.risk_windows.length)
    text += t("floor_risk", {v: risk.risk_windows.join(", ")});
  note.textContent = text;
}

export { labelTableCells, renderFloorProfile, renderOptimizer, renderPlan, renderPlanAdvice, renderReportGroups };
