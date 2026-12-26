import {notices,health} from './Indicators'
import PanelState from './panel_state.cjs'
import {displayNumber, lastReport, lastStatus, lastToday, livePower, panelAccess, panelError, panelLoaded, panelOnline, renderBatteryGauge, renderEnergy, reportTime} from './runtime'
import {copyFor, dispName, locale, t} from './messages'
import {esc} from './learningCards'
import {setupError} from './editor'
import {renderPlan} from './planCards'

function renderOverview() {
  const s = PanelState.summary(lastReport, lastStatus);
  const badge = document.getElementById('modebadge');
  badge.textContent = t(s.mode === 'apply' ? 'badge_apply' : s.mode === 'shadow' ? 'badge_shadow' : 'mode_unknown');
  badge.style.cssText = s.mode === 'apply' ? 'color:var(--warn);border-color:var(--warn)' : '';
  if (livePower?.grid_state) s.grid = livePower.grid_state;
  const grid = livePower?.grid_state || (panelOnline ? s.grid : 'unknown');
  const items = [
    {strong:true,tone:grid==='on'?'ok':grid==='off'?'warning':'',text:t('grid_'+grid)},
    {text:s.application==='deferred'?t('application_deferred',{n:s.deferredCount}):t('application_'+s.application)},
    {text:s.hasReport?t('report_time',{v:reportTime(lastReport.issue_utc)}):t('report_missing')}
  ];
  if (s.writesToday != null && s.writesWeek != null)
    items.push({text:t('writes_count',{d:s.writesToday,w:s.writesWeek})});
  if(lastStatus.running) items.push({text:t('st_running')});
  const inverters=lastReport?.data?.inverters||[];
  if(inverters.length>1 || inverters.some(i=>!i.available)){
    for(const i of inverters){
      const state=!i.available?'inv_unavailable':i.notes?.length?'inv_blocked':'inv_available';
      const soc=i.soc_pct!=null?' · '+displayNumber(i.soc_pct,1)+'%':'';
      const notes=i.notes?.length?' ('+i.notes.map(n=>n.replace(i.name+': ','')).join('; ')+')':'';
      items.push({tone:state==='inv_available'?'ok':'warning',text:dispName(i.name)+': '+t(state)+soc+notes});
    }
  }
  const plan = s.hasReport ? PanelState.plan(lastReport, lastToday) : null;
  const o = plan?.outage;
  if (o?.reserveKwh > 0 && grid !== 'off' && !o.now && o.covered != null && !s.stale && panelOnline && !o.shortfallKwh && !s.floorRelaxed) {
    items.push({strong:true, tone:o.covered ? 'ok' : 'warning', text:t(o.covered ? 'ready' : 'insufficient')});
  }
  health.value=items;
  const alerts = [];
  for (const id of PanelState.journalSummary(lastStatus.write_journal || []).conflicts)
    alerts.push(t('conflict',{id}));
  const connection = document.getElementById('connection-notice');
  connection.hidden = panelOnline;
  if (!panelOnline) connection.querySelector('span').textContent = t(
    panelAccess === 401 ? 'connection_login' : panelAccess === 403 ? 'connection_denied' : 'connection_lost');
  if (panelError) alerts.push(t('panel_error',{v:panelError}));
  if (setupError) alerts.push(t('settings_load_error'));
  if (grid === 'off') alerts.push(t('outage_alert'));
  if (s.hasWriteErrors) alerts.push(t('write_alert'));
  if (s.reserveShortfallKwh > 0) alerts.push(t('reserve_shortfall',{v:displayNumber(s.reserveShortfallKwh)}));
  if (s.floorRelaxed) alerts.push(t('floor_relaxed'));
  if (s.stale) alerts.push(t('plan_stale'));
  if (lastStatus.last_error) alerts.push(t('last_error')+' '+lastStatus.last_error.trim().split('\n').at(-1));
  // weather_archive is the archived file used; none means there was no weather at all.
  if (lastReport?.data?.weather_stale) alerts.push(t(lastReport.data.weather_archive ? 'weather_archived' : 'weather_none'));
  const snowState = lastReport?.data?.snow || {};
  // Reports older than the coverage model carry no loss_pct: a cover was a full closure.
  const snowFull = snowState.held || (snowState.covered && snowState.loss_pct == null);
  if (snowState.applied !== false && (snowFull || snowState.loss_pct > 0)) alerts.push(
    (snowFull ? t('snow_closed') : t('snow_reduced',{p:snowState.loss_pct,
      d:snowState.depth_cm > 0 && snowState.depth_cm < 90 ? t('snow_layer',{v:displayNumber(snowState.depth_cm,1)}) : ''}))
    + (snowState.last_snowfall_utc && snowState.daylight_hours != null ? t('snow_since',{t:reportTime(snowState.last_snowfall_utc), n:snowState.daylight_hours}) : '')
    + (snowState.best_kw != null ? t('snow_best',{v:displayNumber(snowState.best_kw,2)}) : ''));
  else if (snowState.unmeasured) alerts.push(t('snow_unmeasured'));
  notices.value=alerts;
  document.getElementById('loading-now').hidden = panelLoaded;
  document.getElementById('empty-now').hidden = !panelLoaded || !panelOnline || s.hasReport;
  document.getElementById('content').style.display = s.hasReport ? 'block' : 'none';
  document.getElementById('overview-details').hidden = !s.hasReport;
  document.getElementById('optimization-content').hidden = !s.hasReport;
  document.getElementById('optimization-empty').hidden = s.hasReport;
  renderBatteryLevel(s);
  const floorPct = Number((lastReport?.advisory || {}).current_floor_soc) * 100;
  const hasFloor = lastReport?.advisory?.current_floor_soc != null && floorPct >= 0 && floorPct <= 100;
  document.getElementById('battery-floor').style.cssText = hasFloor ? 'left:'+floorPct+'%' : 'display:none';
  const recommended = lastReport?.advisory?.recommended_floor_soc;
  const planPct = Number.isFinite(recommended) ? Math.round(recommended * 100) : null;
  document.getElementById('battery-plan').style.cssText = planPct == null ? 'display:none' : 'background:var(--text);left:'+planPct+'%';
  document.getElementById('battery-limits').textContent = t('limits',{f:hasFloor ? Math.round(floorPct) : '—',p:planPct ?? '—'});
  const range = PanelState.todayBattery(lastToday);
  setInfo('battery', [
    hasFloor ? t('battery_floor_hint',{f:Math.round(floorPct)}) : '',
    range ? t('battery_today',{d:lastToday.date, min:Math.round(range.minPct), max:Math.round(range.maxPct)}) : '',
    s.hasReport ? t('snapshot_at',{v:reportTime(lastReport.issue_utc)}) : '']);
  renderPlan(s, plan);
  if (!document.getElementById('view-now').hidden && s.hasReport) renderEnergy(lastToday, livePower);
}
const kwhText = v => displayNumber(v);
function localTime(value) {
  const stamp = Date.parse(value);
  return Number.isFinite(stamp) ? new Date(stamp).toLocaleTimeString(locale(), {
    timeZone: lastReport?.site?.time_zone || undefined, hour:'2-digit', minute:'2-digit'
  }) : '—';
}
// The card's ⓘ: details that explain the answer, shown on hover or tap by the
// panel's own tooltip (applyHints); hidden when there is nothing to add.
function setInfo(id, lines) {
  const el = document.getElementById(id+'-info'), text = lines.filter(Boolean).join('\n\n');
  el.hidden = !text;
  el.classList.toggle('hint', !!text);
  el.dataset.hintText = text;
  el.setAttribute('aria-label',text);
}
function renderBatteryLevel(s = PanelState.summary(lastReport,lastStatus)) {
  const measured = Number.isFinite(livePower?.soc);
  const pct = measured ? livePower.soc : s.batteryPct;
  document.querySelector('#card-battery h3 span').textContent = t(measured ? 'overview_battery' : 'battery_snapshot');
  document.getElementById('battery-value').textContent = pct == null ? '—' : displayNumber(pct,0)+'%';
  document.getElementById('cell-level').setAttribute('y',(100-(pct ?? 0))+'%');
  document.querySelector('#card-battery .scene').style.visibility = pct == null ? 'hidden' : '';
  document.getElementById('battery-meter').hidden = pct == null;
  document.getElementById('battery-fill').style.width = (pct || 0)+'%';
  document.getElementById('battery-energy').textContent = s.energyKwh == null ? t('autonomy_unknown')
    : t(measured ? 'battery_at_plan' : 'battery_spend',{v:displayNumber(s.energyKwh)});
  renderBatteryGauge(pct, measured);
}

function renderLoadControl(rows) {
  const tr = copyFor;
  const container = document.getElementById('load-control');
  container.hidden = !rows.length;
  if (!rows.length) return;
  const labels = {
    grid:tr('Сеть недоступна','Grid unavailable'), plan:tr('Нет актуального плана','No current plan'),
    missing:tr('Нет свежих показаний','Stale readings'), device:tr('Проверьте прибор и связь с HA','Check device and HA connection'),
    duration:tr('Суточное время исчерпано','Daily duration reached'), window:tr('Вне окна','Outside window'),
    cooldown:tr('Пауза после отключения','Cooldown'), reserve:tr('Сохраняем резерв','Protecting reserve'),
    import:tr('Потребление из сети','Importing power'), limit:tr('Лимит мощности АКБ','Battery power limit'),
    budget:tr('Лимит энергии АКБ','Battery energy limit'), bridge:tr('Краткий разряд АКБ','Brief battery support'),
    deficit:tr('Длительный дефицит','Sustained deficit'), running:tr('Включено','Enabled'),
    waiting:tr('Ждём устойчивой мощности','Waiting for stable power'), shortfall:tr('Мало солнца','Insufficient solar'),
    pending:tr('Ждём подтверждения HA','Awaiting HA'), manual:tr('Ручное управление','Manual control'),
    busy:tr('Работает другой прибор','Another device is active'), disabled:tr('Автоматика отключена','Control disabled')
  };
  container.innerHTML = rows.map(r=>{
    const observe = r.mode === 'observe';
    const reason = r.reason === 'start' ? (observe ? tr('Можно включить','Ready to start') : tr('Отправлен пуск','Start sent')) : labels[r.reason];
    return '<span><b>'+esc(r.name)+'</b> · '+(observe ? tr('Наблюдение','Observe') : tr('Авто','Auto'))+' · '+(reason || '—')+
      (r.floor != null ? ' · '+tr('Порог ','Floor ')+displayNumber(r.floor,1)+'%' : '')+
      (r.used_kwh != null ? ' · '+tr('Разряд ','Discharge ')+displayNumber(r.used_kwh,2)+' / '+displayNumber(r.budget_kwh,2)+' '+t('unit_kwh') : '')+'</span>';
  }).join('');
}


function renderFlow(sun) {
  const el = document.getElementById('solar-split');
  const rows = [
    ['flow_home',sun.toHomeKwh,'var(--sun)'],
    ['flow_battery',sun.toBatteryKwh,'var(--accent)'],
    ['flow_lost',sun.curtailedKwh,'var(--warn)'],
  ];
  if (rows.some(([,v])=>v == null)) {
    el.textContent = t('no_data');
    return;
  }
  const total = rows.reduce((sum,[,v])=>sum+v,0);
  const bars = rows.filter(([,v])=>v>0).map(([,v,color])=>`<i style="flex:${v};background:${color}"></i>`);
  el.innerHTML = `<div class="sub">${t(sun.window === 'today' ? 'flow_today' : 'flow_next')}</div>`
    + (total ? `<div class="flow-bar">${bars.join('')}</div>` : '')
    + rows.map(([key,v,color])=>`<div class="flow-row"><span style="--dot:${color}">${t(key)}</span>
      <b>${kwhText(v)} ${t('unit_kwh')}${total ? ' · '+displayNumber(100*v/total,0)+'%' : ''}</b></div>`).join('');
}

export { kwhText, localTime, renderBatteryLevel, renderFlow, renderLoadControl, renderOverview, setInfo };
