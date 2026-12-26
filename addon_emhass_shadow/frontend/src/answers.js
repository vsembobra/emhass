import PanelState from './panel_state.cjs'
import {copyFor, locale, t} from './messages'
import {displayNumber, lastReport, lastToday, panelOnline, reportTime, riskDuration, setAnswer, siteDate, siteHour} from './runtime'
import {esc} from './format'
import {kwhText, localTime, renderFlow, setInfo} from './overviewCards'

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


function renderPlan(s, p) {
  if (!s.hasReport) { renderRisk(null); document.getElementById('decision').innerHTML = ''; return; }
  const r = lastReport, o = p.outage, sun = p.solar, night = p.night;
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

  return {r, s, p, night, holds, nightValue, nightWhy, applied};
}

export {renderPlan};
