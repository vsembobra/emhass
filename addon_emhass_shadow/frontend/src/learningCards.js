import {learning} from './Training'
import {I18N, LANG, copyFor, locale, pick, t} from './messages'
import {displayNumber, lastStatus} from './runtime'

function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
}

function marginLabel(m) { return t("margin_hours", {v: Math.round(Number(m))}); }

function calibrationNote(c) {
  if (!c || !c.enabled) return "";
  if (c.window_local) return t("calib_window", {v: c.window_local});
  if (c.days_since_full == null) return "";
  const left = Math.max(0, c.interval_days - c.days_since_full);
  return t("calib_next", {d: fx(c.days_since_full, 0), left: fx(left, 0)});
}

// A number with fixed decimals; "—" for a value the report does not carry
// (a block stored by an older version may lack a field): one missing figure
// must not take the whole page down.
function fx(v, digits) { return typeof v === "number" && Number.isFinite(v) ? v.toFixed(digits) : "—"; }

function share(v) { return v == null ? "—" : Math.round(v * 100) + "%"; }

function learningBadge(state, label) {
  const names = {
    active:copyFor('Активна','Active'), collecting:copyFor('Сбор данных','Collecting data'),
    off:copyFor('Отключена','Off'), issue:copyFor('Требует внимания','Needs attention'),
    unknown:copyFor('Нет данных','No data')
  };
  return {state,label:label||names[state]};
}

function renderTrainingSchedule(status,report) {
  const tr = copyFor, train = status.retrain || {}, models = train.models || {};
  const failed = ['load','pv'].filter(k=>models[k]?.status==='failed');
  const at = v => Number.isFinite(Date.parse(v)) ? new Date(v).toLocaleString(locale(),{
    timeZone:report.site?.time_zone || undefined,day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'
  }) : '—';
  const last = train.last_retrain_utc, next = train.next_retrain_utc;
  const schedule = train.enabled === false ? tr('Отключено','Disabled') :
    next ? at(next) : train.enabled ? tr('При следующем расчёте','Next calculation') : '—';
  const span = Date.parse(next)-Date.parse(last);
  const elapsed = span>0 ? Math.min(100,Math.max(0,100*(Date.now()-Date.parse(last))/span)) : null;
  const badge = failed.length ? learningBadge('issue') :
    train.enabled===false ? learningBadge('off',tr('Автообучение выключено','Auto-training off')) :
    train.enabled ? learningBadge('active',tr('Автообучение включено','Auto-training on')) : '';
  const messages = [];
  if(failed.length) messages.push(t('st_retrain_failed',{v:failed.map(k=>t(k==='pv'?'model_pv':'model_load')).join(', ')}));
  if(report.data?.self_learning_error) messages.push(report.data.self_learning_error);
  return {badge,elapsed,messages,
    last:[tr('Последнее обучение','Last training'),at(last)],
    next:[tr('Следующее обучение','Next training'),schedule],
    records:[tr('Часовых записей','Hourly records'),displayNumber(status.audit_rows,0)]};
}

function learningProgress(label,n,total,amount) {
  if (!Number.isFinite(n) || !(total>0)) return null;
  return {kind:'progress',label,amount:amount||displayNumber(n,0)+' / '+displayNumber(total,0),
    total,value:Math.min(n,total)};
}
const detail=text=>({kind:'sub',text});
const learningRows=rows=>rows.map(([title,text,note])=>({kind:'row',title,text,note}));

function solarInputs(d,sl) {
  const tr=copyFor, summaries=d.pv_sources || {}, sc=sl.pv_solcast;
  const rows=[];
  // Weather comparison candidates are not evidence that a source was used.
  const exposure=[];
  const weight=d.weather_comparison?.weights?.ecmwf;
  if(d.weather_model==='ecmwf' && !d.weather_stale) exposure.push(tr('Основной источник погоды','Primary weather source'));
  else if(weight>0) exposure.push(tr('В погодной смеси ','Weather blend ')+share(weight));
  const bands=summaries.v3 || {};
  for(const key of ['near','ahead']) {
    const band=bands[key], mix=band?.hybrid;
    const period=(key==='near'?'1–4':'5–24')+' '+t('hours_unit');
    if(mix?.active && mix.weight>0) exposure.push(period+' · '+share(mix.weight)+
      tr(' в смеси с V3',' in V3 blend')+' ('+displayNumber(mix.active,0)+' '+t('hours_unit')+')');
    if(band?.cold) exposure.push(period+' · 50%'+tr(' в смеси с P50',' in P50 blend')+
      ' ('+displayNumber(band.cold,0)+' '+t('hours_unit')+')');
  }
  const compare=Number.isFinite(summaries.sources?.ecmwf);
  rows.push(['ECMWF',exposure.length ? exposure : compare ?
    tr('Есть прогноз для сравнения','Forecast available for comparison') : tr('Нет данных об участии','Participation unknown')]);
  if(sc) {
    const info=sc.available===false ? t('learn_solcast_unavailable') :
      sc.status==='on' ? t(sc.early?'learn_solcast_early':'learn_solcast_on',{w:share(sc.weight),g:share(sc.gain)}) :
      sc.status==='off' ? t('learn_solcast_off') : tr('Проверяем на истории','Evaluating against history');
    rows.push(['Solcast',info,sc.status==='collecting' || sc.early ?
      learningProgress(tr('Дней сравнения','Days compared'),sc.days,sc.min_days) : '']);
  } else rows.push(['Solcast',tr('Нет данных о смешивании','No blend data')]);
  if(Object.values(bands).some(b=>b?.active && b.inputs?.includes('solcast'))) {
    rows.at(-1)[1]=[rows.at(-1)[1],detail(tr('Solcast также входит в модель V3.','V3 also uses Solcast as an input.'))];
  }
  const en=sl.pv_ensemble;
  if(en) rows.push([t('learn_ens'),en.available===false ? t('learn_ens_unavailable') :
    en.status==='on' ? t('learn_ens_on',{g:share(en.gain)}) :
    en.status==='off' ? t('learn_ens_off') : tr('Проверяем на истории','Evaluating against history'),
    en.status==='collecting' ? learningProgress(tr('Дней сравнения','Days compared'),en.days,en.min_days) :
    en.available!==false && en.status==='on' ? t('learn_ens_strength',{k:displayNumber(en.k,2)}) : '']);
  return learningRows(rows);
}

function renderLearning(r) {
  const cards={};
  function learningCard(key,title,state,parts){
    const badge=learningBadge(state,key==='battery' && state==='active'?copyFor('Оценка готова','Estimated'):null);
    const content=parts.filter(Boolean);
    cards[key]={title,badge,content:content.length?content:[detail(copyFor('Ждём первый отчёт станции.','Waiting for the first site report.'))]};
  }
  const tr=copyFor, d=r.data || {}, a=r.advisory || {}, sl=d.self_learning || {};
  const models=lastStatus.retrain?.models || {};
  const state=(key,method)=>models[key]?.status==='failed' ? 'issue' :
    method==='model' ? 'active' : method==='fallback' ? 'collecting' : 'unknown';
  const result=key=>{
    const model=models[key];
    if(!model) return '';
    const status=model.status;
    const text=status==='kept' ? t('word_kept') : ['promoted','ok'].includes(status) ? t('word_updated') :
      status==='failed' ? tr('ошибка обучения','training failed') : '';
    return text ? {kind:'result',text:tr('Последнее обучение','Last training')+' · '+text} : null;
  };
  const c=sl.load;
  const metrics=values=>({kind:'metrics',values});
  const load=[];
  if(c) {
    const correction=(c.hourly || []).reduce((sum,v)=>sum+v,0);
    load.push(metrics([[tr('Прогноз и факт, пар','Forecast pairs'),displayNumber(c.pairs,0)],
      [tr('Поправка за сутки','Daily correction'),c.active ? (correction>0?'+':'')+displayNumber(correction,2)+' '+t('unit_kwh') : '—']]));
    if(c.active) {
      if(Number.isFinite(c.coverage_raw) && Number.isFinite(c.coverage_calibrated)) {
        load.push({kind:'coverage',label:tr('Доля замеров в диапазоне P10–P90','Readings within P10–P90'),
          before:learningProgress(tr('До','Before'),c.coverage_raw,1,share(c.coverage_raw)),
          after:learningProgress(tr('После','After'),c.coverage_calibrated,1,share(c.coverage_calibrated))});
      }
      load.push(detail(tr('Множители границ ','Bound scales ')+displayNumber(c.scale_lo,2)+' / '+displayNumber(c.scale_hi,2)));
    } else load.push(learningProgress(tr('Для калибровки','Calibration pairs'),c.pairs,c.min_pairs));
  }
  if(d.load_method==='fallback') load.push(detail(tr('Пока используется резервный прогноз.','Using the fallback forecast.')));
  learningCard('load',tr('Потребление','Consumption'),state('load',d.load_method),[...load,result('load')]);
  const rows=[];
  const nc = sl.pv_nowcast;
  if (nc) rows.push([t("learn_nowcast"),
    t("learn_nowcast_val", {r: fx(nc.ratio, 2), a: fx(nc.actual_kwh, 1), f: fx(nc.forecast_kwh, 1)}),
    t("learn_nowcast_state", {time: new Date(nc.measured_utc).toLocaleTimeString(locale(), {hour: "2-digit", minute: "2-digit"})})]);
  const sn = d.snow || {};
  if (sn.applied !== false && (sn.held || (sn.covered && sn.loss_pct == null)))
    rows.push([t("learn_snow"), t("learn_snow_covered"), t("learn_snow_state")]);
  else if (sn.applied !== false && sn.loss_pct > 0)
    rows.push([t("learn_snow"), t("learn_snow_reduced", {p: sn.loss_pct}), t("learn_snow_model")]);
  else if ((sn.reduced_hours || sn.closed_hours) && sn.future_snowfall_utc) rows.push([t("learn_snow"),
    t("learn_snow_future", {time: new Date(sn.future_snowfall_utc).toLocaleString(locale(), {day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"})}),
    t("learn_snow_state")]);
  for (const [name, c] of Object.entries(sl.pv_checks || {})) {
    if (!c) continue;
    const pct = c.change == null ? null : (c.change > 0 ? "+" : "") + displayNumber(c.change * 100,1) + "%";
    rows.push([t("learn_stage_" + name), pct == null ? t("learn_check_collecting", {h: c.hours})
      : t("learn_check_change", {v: pct, d: c.days}), c.on ? t("learn_check_on") : t("learn_check_off")]);
  }
  const hwData=d.hardware || {}, hw=hwData.learned;
  const g=hw?.pv_geometry;
  if (g && g.skipped) rows.push([t("learn_panels"), t("learn_panels_settings"), g.skipped==='seasonal tilt' ? tr('Сезонный наклон','Seasonal tilt') : t("learn_panels_several")]);
  else if(g) rows.push([t("learn_panels"),t("learn_panels_geom",{kwp:fx(g.kwp,1),tilt:fx(g.tilt_deg,0),az:fx(g.azimuth_deg,0)}),
    g.reliable===false ? t("learn_panels_unreliable",{reason:pick(g,"reason") || ""}) : t("learn_panels_mae",{v:fx(g.mae_kw,2)})]);
  const pvMethod=d.pv_method ?? (d.models_learning===false ? 'model' : d.pv_fallback_reason ? 'fallback' : null);
  const daily=d.pv_sources?.daily;
  const solar=[];
  if(daily?.days && Number.isFinite(daily.mae_kwh)) solar.push(metrics([
    [tr('Ошибка за сутки, MAE','Daily error, MAE'),displayNumber(daily.mae_kwh,2)+' '+t('unit_kwh')],
    [tr('Дней с замерами','Measured days'),displayNumber(daily.days,0)]]));
  if(d.weather_stale) solar.push(detail(tr('Нет свежих данных о погоде.','Fresh weather data unavailable.')));
  if(pvMethod==='fallback') solar.push(detail(tr('Используется резервный прогноз солнца.','Using fallback solar forecast.')));
  if(r.data) solar.push(...solarInputs(d,sl));
  learningCard('solar',tr('Прогноз солнца','Solar forecast'), d.weather_stale ? 'issue' : state('pv',pvMethod),
    [...solar,...learningRows(rows),result('pv')]);

  const battery=hw?.battery, limits=hw?.limits;
  const ready=battery?.status==='ok';
  const pack=[];
  if(ready) pack.push(metrics([[tr('Ёмкость','Capacity'),displayNumber(battery.capacity_kwh,2)+' '+t('unit_kwh')],
    [tr('КПД цикла','Round-trip efficiency'),share(battery.round_trip_efficiency)]]));
  if(limits?.max_charge_kw || limits?.max_discharge_kw) {
    pack.push(metrics([[tr('Заряд до','Peak charge'),displayNumber(limits.max_charge_kw,2)+' '+t('unit_kw')],
      [tr('Разряд до','Peak discharge'),displayNumber(limits.max_discharge_kw,2)+' '+t('unit_kw')]]));
  }
  if(battery) {
    const since=battery.battery_change?.since_utc;
    const cycles=ready && battery.n_segments?.length===2 ?
      tr('Участков заряда и разряда','Charge and discharge segments')+' · '+battery.n_segments.map(n=>displayNumber(n,0)).join(' / ') :
      ready ? '' : battery.status==='error' ? tr('Не удалось оценить параметры АКБ.','Battery estimation failed.') : t('learn_battery_few');
    pack.push(detail(cycles+(since?t('learn_battery_since',{date:new Date(since).toLocaleDateString(locale())}):'')));
  }
  const calibration=calibrationNote(d.calibration);
  if(calibration) pack.push(detail(calibration));
  if(!pack.length && r.data) pack.push(detail(tr('Оценок ёмкости и мощности пока нет.','No capacity or power estimates yet.')));
  learningCard('battery',tr('Аккумулятор','Battery'),ready?'active':battery?.status==='error'?'issue':battery?'collecting':'unknown',pack);

  const tuning=[];
  const tun = d.tuning;
  if (tun && tun.best != null) {
    const cells = Object.entries(tun.candidates || {}).map(([m, v]) => {
      const best = Number(m) === Number(tun.best);
      return {best,text:t("learn_tuning_cell", {m: marginLabel(m), unserved: fx(v.unserved_critical_kwh, 1),
        curtailed: fx(v.curtailed_kwh, 1), cost: fx(v.net_cost, 1)})};
    });
    tuning.push([t("learn_tuning", {n: tun.windows}), cells, t("learn_tuning_legend")]);
  } else if (tun) tuning.push([t("learn_tuning_empty"), t("learn_tuning_nodata"), pick(tun, "reason") || ""]);

  const applied=(LANG==='en' && hwData.applied_en?.length ? hwData.applied_en : hwData.applied) || [];
  const regime=r.reserve?.regime;
  const priority='prio_'+d.priority_mode;
  const info=[];
  if(d.priority_mode) info.push([tr('Приоритет','Priority'),I18N[LANG][priority] ? t(priority) : d.priority_mode]);
  if(regime) info.push([tr('Резерв','Reserve'),regime.active ? t('learn_outages_live',{v:marginLabel(d.reserve_margin_hours || 0)}) : t('learn_outages_quiet')]);
  if(a.autonomy_hours!=null) info.push([tr('Автономность','Autonomy'),'≈ '+displayNumber(a.autonomy_hours,1)+' '+t('hours_unit')]);
  if(sl.drift?.drift) info.push([t('learn_drift'),(pick(sl.drift,'reasons') || []).join(', '),t('learn_drift_state')]);
  if(hwData.autotune!=null) info.unshift([tr('Применено','Applied'),applied.length ? applied.join(', ') :
    hwData.autotune ? tr('Пока без изменений','No changes yet') : tr('Только рекомендации','Advice only')]);
  learningCard('tuning',tr('Автонастройка','Auto-tuning'),hwData.autotune==null?'unknown':hwData.autotune?'active':'off',
    learningRows([...info,...tuning]));
  learning.value={schedule:renderTrainingSchedule(lastStatus,r),cards};
}

export { esc, fx, renderLearning, share };
