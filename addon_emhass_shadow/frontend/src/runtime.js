import {notices} from './Indicators'
import {readHistory} from './queries'
import {esc, fx, renderLearning} from './learningCards'
import {LANG, copyFor, langRead, langWrite, locale, pick, t} from './messages'
import PanelState from './panel_state.cjs'
import {active, battery, ports, publish, soc, splitLoad, timestamp, totals} from './readings'
import {renderBatteryLevel, renderLoadControl, renderOverview} from './overviewCards'
import {EC, TOOLTIP, axisX, axisY, chartOf, dayOption, drawHourAxis, periodLine, positionHours, renderPvSources, renderSunStory} from './forecastCharts'
import {addonInfo, initEntityPicker, lastSetup, loadAddonInfo, loadSetup, renderAddonInfo, renderEntities, renderOptions, updateTiltPreviews} from './editor'
import {EnergyStats} from './panel_energy'
import {labelTableCells, renderFloorProfile, renderOptimizer, renderPlanAdvice, renderReportGroups} from './planCards'
import {missText, renderDaily, renderHistory, renderJournal, renderSavings} from './reports'

let panelLoaded = false, panelAccess = 0;
let lastReport = null, lastStatus = {}, lastToday = null, panelOnline = true, panelError = '';
// Last resort when even the overview cannot be drawn.
function showPanelError() {
  notices.value=[t('panel_error',{v:panelError})];
}
let chartDay = 0, chartDayRange = [0, 1];  // the day chart: 0 today, 1 tomorrow, <0 past

const displayNumber = (v, digits=1) => v == null ? '—' : Number(v).toLocaleString(locale(), {maximumFractionDigits:digits});
function reportTime(value) {
  const stamp = Date.parse(value);
  return Number.isFinite(stamp) ? new Date(stamp).toLocaleString(locale(), {
    timeZone: lastReport?.site?.time_zone || undefined, day:'2-digit', month:'2-digit', hour:'2-digit', minute:'2-digit'
  }) : '—';
}
// A date (dd.mm) in the site's time zone, `days` after the instant.
function siteDate(ms, days = 0) {
  return new Date(ms + days * 86400e3).toLocaleDateString(locale(), {
    timeZone: lastReport?.site?.time_zone || undefined, day:'2-digit', month:'2-digit'});
}
// The site's local hour of an instant, 0-23.
function siteHour(ms) {
  return Number(new Date(ms).toLocaleString('en-GB', {
    timeZone: lastReport?.site?.time_zone || undefined, hour:'2-digit', hourCycle:'h23'}));
}

function renderBatteryGauge(pct, measured) {
  const tr = copyFor, kw = t('unit_kw'), kwh = t('unit_kwh');
  const load = measured ? PanelState.backupLoad(livePower) : null;
  const g = PanelState.batteryGauge(lastReport, pct, load);
  const port = PanelState.powerPort('battery', livePower?.battery);
  publish(battery,{arc:(pct||0)+' 100',visible:pct>0,
    title: measured ? tr('Аккумулятор','Battery') : t('battery_snapshot'),
    pct: pct == null ? '—' : displayNumber(pct,0)+'%',
    energy: g.stored == null ? '—' : displayNumber(g.stored,2)+' / '+displayNumber(g.capacity,2)+' '+kwh,
    power: port.kw == null ? t('power_unknown') : t('power_'+port.direction)+(port.kw ? ' '+flowNumber(port.kw)+' '+kw : ''),
    floor: tr('Выше резерва','Above reserve')+(g.aboveFloor == null ? '' : ' '+displayNumber(g.floor*100,0)+'%'),
    above: g.aboveFloor == null ? '—' : displayNumber(g.aboveFloor,2)+' '+kwh,
    min: g.min == null ? '' : tr('Минимум АКБ ','Battery minimum ')+displayNumber(g.min,0)+'%',
    offgrid: tr('Без солнца и сети','No solar or grid'),
    duration: g.minutes == null ? '—' : '≈ '+Math.floor(g.minutes/60)+' '+t('hours_unit')+' '+g.minutes%60+tr(' мин',' min'),
    load: g.limited ? tr('Выше лимита разряда','Above discharge limit') :
    load > 0 ? (livePower.non_backup != null ? 'UPS ' : tr('При нагрузке ','At '))+flowNumber(load)+' '+kw : tr('Нет нагрузки для оценки','Load unavailable'),
  });
}

let totalsTimer, totalsRequest;
const flowFormats = new Map();
function flowNumber(value) {
  const digits=value>0 && value<.01 ? 3 : 2;
  const key=locale()+digits;
  if(!flowFormats.has(key)) flowFormats.set(key,new Intl.NumberFormat(locale(), {
    minimumFractionDigits:2, maximumFractionDigits:digits
  }));
  return flowFormats.get(key).format(value);
}

async function refreshTotals() {
  clearTimeout(totalsTimer);
  totalsRequest?.abort();
  totalsRequest = null;
  if (document.hidden || !lastReport || document.getElementById('view-now').hidden) return;
  const request = new AbortController();
  totalsRequest = request;
  const timeout = setTimeout(()=>request.abort(), 20000);
  let data = {};
  try {
    const response = await fetch('api/power_today', {signal:request.signal, cache:'no-store'});
    if (response.ok) data = await response.json();
  } catch {
    // Leave missing readings blank instead of showing a previous day's energy.
  } finally {
    clearTimeout(timeout);
  }
  if (totalsRequest !== request) return;
  totalsRequest = null;
  const total = (field,port=field)=>{
    const value=data[field], partial=data.partial_fields?.includes(field) ?? data.partial?.includes(port);
    return Number.isFinite(value) ? (partial?'≈':'')+flowNumber(value) : '—';
  };
  for(const [field,port] of Object.entries({solar:'solar',home:'home',import:'grid',export:'grid',charge:'battery',discharge:'battery'}))
    totals[field].value=total(field,port);
  totals.partial.value=!!data.partial?.length;
  totalsTimer = setTimeout(refreshTotals, 30000);
}

let powerStream, powerTimer, powerRequest, livePower;
function refreshPower(refreshDaily = true) {
  if (refreshDaily) refreshTotals();
  clearTimeout(powerTimer);
  powerStream?.close();
  powerStream = null;
  powerRequest?.abort();
  powerRequest = null;
  if (document.hidden || !lastReport || (document.getElementById('view-now').hidden &&
      (document.getElementById('view-forecast').hidden || chartDay !== 0))) {
    renderPower({});
    return;
  }
  if (!window.EventSource) {
    pollPower();
    return;
  }
  const stream = new EventSource('api/power_flow?stream=1');
  powerStream = stream;
  const fallback = () => {
    if (powerStream !== stream) return;
    stream.close();
    powerStream = null;
    clearTimeout(powerTimer);
    renderPower({});
    pollPower();
  };
  const heartbeat = () => {
    if (powerStream !== stream) return;
    clearTimeout(powerTimer);
    powerTimer = setTimeout(fallback, 20000);
  };
  stream.onmessage = event => {
    if (powerStream !== stream) return;
    heartbeat();
    renderPower(JSON.parse(event.data), true);
  };
  stream.addEventListener('ping', heartbeat);
  stream.onerror = fallback;
  powerTimer = setTimeout(fallback, 8000);
}

async function pollPower() {
  const request = new AbortController();
  powerRequest = request;
  const timeout = setTimeout(()=>request.abort(), 12000);
  let power = {};
  try {
    const response = await fetch('api/power_flow', {signal:request.signal, cache:'no-store'});
    if (response.ok) power = await response.json();
  } catch {
    // Missing readings stop the animation, even when the plan is still visible.
  } finally {
    clearTimeout(timeout);
  }
  if (powerRequest !== request) return;
  powerRequest = null;
  renderPower(power);
  // Retry the stream without restarting the independent 30 s daily timer.
  powerTimer = setTimeout(() => refreshPower(false), 15000);
}

let powerAt, powerLive;
function renderPower(power, live = false, at = new Date()) {
  powerAt = at;
  powerLive = live;
  const previous = livePower;
  const previousGrid = previous?.grid_state, previousSoc = previous?.soc, previousPv = previous?.solar;
  livePower = power;
  const kw=t('unit_kw');
  let split;
  if(power.non_backup!=null && power.backup!=null){
    split={ups:flowNumber(power.backup)+' '+kw,label:copyFor('Вне UPS','Outside UPS'),other:flowNumber(power.non_backup)+' '+kw};
    if (power.phases?.length && power.grid_state === 'on') {
      const ok = power.phases.every(x=>Number.isFinite(x) && x >= -.05) &&
        Math.abs(power.phases.reduce((a,b)=>a+b,0)-power.non_backup) <= .15;
      split.note = ok ? power.phases.map((x,i)=>'L'+(i+1)+' '+flowNumber(Math.max(0,x))).join(' · ')+' '+kw
        : copyFor('Проверьте показания CT','Check CT readings');
    }
  }
  if (power.grid_state !== previousGrid) renderOverview();
  else {
    if (previousSoc !== power.soc) renderBatteryLevel();
    else if (previous?.home !== power.home || previous?.backup !== power.backup || previous?.battery !== power.battery)
      renderBatteryGauge(power.soc ?? PanelState.summary(lastReport,lastStatus).batteryPct, Number.isFinite(power.soc));
    if ((previousPv !== power.solar || previousSoc !== power.soc) && !document.getElementById('view-now').hidden)
      updateEnergyReadings(lastToday, power, previous);
  }

  if (!document.getElementById('view-forecast').hidden && chartDay === 0 && displayedDay) {
    if (previousGrid && previousGrid !== power.grid_state) loadDayChart();
    const h = displayedDay.hours.find(x=>x.current);
    const redrawSun = h && (h.live_kw !== power.solar || h.load_actual_kw !== power.home);
    if (h && updateCurrentReadings(displayedDay,power)) {
      if (redrawSun) renderSunStory(displayedDay);
      const el = document.getElementById('daychart0');
      const opt = dayOption(displayedDay, (Date.now()-Date.parse(h.start_utc))/3600000,
        el.offsetWidth<520, !!el.closest('#chart-dialog'), el.clientHeight);
      chartOf('daychart0').setOption({series:opt.series,animationDurationUpdate:0});
    }
  }

  soc.value=Number.isFinite(power.soc)?' · '+Math.round(power.soc)+'%':'';
  let available=0;
  function port(key){
    const {kw,direction,reverse}=PanelState.powerPort(key,power[key],power.grid_state);
    const outage=direction==='outage';
    if(outage || kw!=null) available++;
    return {outage,reverse,moving:kw>0,duration:kw>=4?'.6s':kw>=2?'.75s':kw>=1?'1s':'1.5s',
      title:t(direction?'power_'+direction:'power_unknown'),arrow:({charge:'↘ ',discharge:'↖ ',import:'↗ ',export:'↙ '})[direction]||'',
      text:kw!=null?flowNumber(kw):outage?t('power_outage'):'—', unit:kw!=null?t('unit_kw'):''};
  }
  for(const key of Object.keys(ports)) publish(ports[key],port(key));
  const stamp = at.toLocaleTimeString(locale(), {
    timeZone:lastReport?.site?.time_zone || undefined, hour:'2-digit',minute:'2-digit',second:'2-digit'
  });
  const time = available ? t(available < 4 ? 'power_partial' : live ? 'power_live' : 'power_poll',{v:stamp}) : t('power_missing');
  timestamp.value=time;
  active.value=available===4;
  publish(splitLoad,split);
}

function tiltDate(day, year=false) {
  return new Date(day+'T00:00:00Z').toLocaleDateString(LANG==='ru'?'ru-RU':'en-GB',
    {day:'numeric',month:'long',year:year?'numeric':undefined,timeZone:'UTC'});
}

function renderTilt(state) {
  const card = document.getElementById('tilt-reminder');
  const log = document.getElementById('tilt-log');
  if (document.querySelector('#pv-editor .tilt-manual input:checked')) updateTiltPreviews();
  const rows = (state?.rows || []).filter(r=>r.pending || r.soon);
  const due = rows.filter(r=>r.pending);
  card.hidden = !rows.length;
  log.hidden = !state?.journal?.length;
  log.querySelector('summary').textContent = copyFor('Журнал изменений наклона','Tilt change log');
  if (!log.hidden) {
    log.querySelector('div').innerHTML = state.journal.map(e=>
      '<div class="tilt-record"><span class="muted">'+tiltDate(e.date,true)+'</span><span>'+esc(e.name)+
      '</span><b>'+e.before+'° → '+e.angle+'°</b></div>').join('');
  }
  if (card.hidden || card.dataset.key===LANG+state.revision) return;
  card.dataset.key = LANG+state.revision;
  card.querySelector('h2 span').textContent = due.length ? copyFor('Пора изменить наклон панелей','Time to adjust panel tilt') :
    copyFor('Скоро нужно изменить наклон панелей','Panel tilt change coming up');
  card.querySelector('.sub').textContent = copyFor('До подтверждения прогноз учитывает прежний угол каждого массива.',
    'The forecast uses each array’s previous tilt until you confirm the change.');
  const confirm = copyFor('Изменил','Changed');
  const list = card.querySelector('.tilt-items');
  list.innerHTML = rows.map((r,i)=>
    '<div class="tilt-action"><svg viewBox="0 0 56 56" aria-hidden="true" fill="none" stroke-linecap="round">'+
    '<path d="M4 51H53" stroke="var(--tilt-outline)"/><g transform="translate(5 50)">'+
    '<path d="M0 0h46" stroke="var(--muted)" stroke-dasharray="3 4" stroke-width="2" transform="rotate(-'+r.angle+')"/>'+
    '<path d="M0 0h46" stroke="var(--sun)" stroke-width="4" transform="rotate(-'+r.target+')"/></g></svg>'+
    '<div><b>'+esc(r.name)+'</b><div class="muted">'+copyFor('По плану ','Scheduled for ')+tiltDate(r.due)+'</div></div>'+
    '<span>'+r.angle+'° → <strong>'+r.target+'°</strong></span>'+
    (r.pending ? '<button data-index="'+i+'" aria-label="'+esc(confirm+' · '+r.name)+'">✓　'+confirm+'</button>' : '')+'</div>').join('');
  const actions = card.querySelector('.tilt-actions');
  actions.hidden = !due.length;
  if (!due.length) return;
  const day = actions.querySelector('input');
  day.min = due.map(r=>r.earliest).sort()[0];
  day.value = day.max = state.today;
  day.setAttribute('aria-label',copyFor('Фактическая дата изменения','Actual change date'));
  day.onchange = ()=>{
    actions.querySelector('span').textContent = day.value===state.today ?
      copyFor('Сегодня, ','Today, ')+tiltDate(state.today) : day.value ? tiltDate(day.value,true) : copyFor('Выбрать дату','Choose date');
  };
  day.onchange();
  const all = actions.querySelector('button');
  all.hidden = due.length<2;
  all.textContent = copyFor('Изменил на всех','Changed all');
  all.onclick = ()=>submit(due);
  list.onclick = event=>{
    const button = event.target.closest('button');
    if (button) submit([rows[button.dataset.index]]);
  };
  async function submit(selected) {
    const message = document.getElementById('tilt-message');
    const min = selected.map(r=>r.earliest).sort().at(-1);
    if (!day.value || day.value<min || day.value>state.today) {
      message.textContent = copyFor('Выберите дату в пределах ','Choose a date within ')+tiltDate(min,true)+' – '+tiltDate(state.today,true);
      return;
    }
    const buttons = card.querySelectorAll('button');
    buttons.forEach(b=>b.disabled=true);
    message.textContent = '';
    try {
      const response = await fetch('api/tilt/confirm',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({date:day.value,ids:selected.map(r=>r.id),revision:state.revision})});
      if (response.status===409) {
        message.textContent = copyFor('Данные изменились. Проверьте дату и массивы.','Data changed. Check the date and arrays.');
        await load();
        return;
      }
      if (!response.ok) throw Error();
      lastStatus.tilt = await response.json();
      renderTilt(lastStatus.tilt);
      shadeData = null; shadeUntil = 0; shadeRequest++;
      message.textContent = copyFor('Изменение записано. Обновляем прогноз…','Change saved. Refreshing forecast…');
      setTimeout(()=>{message.textContent='';load();},5000);
    } catch {
      message.textContent = copyFor('Не удалось подтвердить запись. Обновите страницу и проверьте журнал.',
        'Could not verify the change. Refresh and check the log.');
    } finally { buttons.forEach(b=>b.disabled=false); }
  }
}

function riskDuration(minutes) {
  if (minutes == null) return '—';
  const hours = Math.floor(minutes/60), rest = minutes%60;
  return [hours && hours+' '+t('hours_unit'), (rest || !hours) && rest+' '+t('risk_minutes')].filter(Boolean).join(' ');
}

// A live sample only changes the current point on the two measured lines.
// Leave the forecast, axes, summary and tooltip mounted until the day refresh.
function updateEnergyReadings(day, power, previous) {
  const hours=day?.hours, current=hours?.find(h=>h.current);
  if (!current) return;
  const series=[];
  for (const [port,key,actual] of [['solar','live_kw','actual_kw'],['soc','soc_pct','soc_pct']]) {
    const value=power[port] ?? current[key] ?? null;
    if (value === (previous?.[port] ?? current[key] ?? null)) continue;
    series.push({id:port,data:hours.map(h=>h.current ? value : h.past ? h[actual] ?? null : null)});
  }
  if (series.length) chartOf('energy-chart').setOption({series});
}

function renderEnergy(day, power) {
  const card = document.getElementById('energy-card');
  card.hidden = !day?.hours?.length;
  if (card.hidden) return;
  const hours = day.hours;
  const labels = hours.map(h=>h.label+':00');
  const line = (name,axis,color,planned,value) => ({
    name:t(name), type:'line', xAxisIndex:axis, yAxisIndex:axis, showSymbol:false,
    itemStyle:{color}, lineStyle:{width:2,type:planned ? 'dashed' : 'solid'},
    data:hours.map(h=>value(h) ?? null),
  });
  const metric = (key,value,digits=1)=>{
    const reading = Number.isFinite(value)
      ? '<strong>'+displayNumber(value,digits)+'</strong> <span>'+t('unit_kwh')+'</span>'
      : '<strong>—</strong>';
    return '<div><small>'+t(key)+'</small>'+reading+'</div>';
  };
  document.getElementById('energy-totals').innerHTML =
    metric('energy_produced',day.actual_kwh,2)+metric('energy_day_forecast',day.forecast_kwh)+
    metric('energy_remaining',PanelState.remainingSolar(day));

  // Compare like-for-like hours. The unfinished hour's actual_kw is energy so far, not power.
  const baseline = h=>h.day_forecast?.p50 ?? h.forecast?.p50;
  const completed = hours.filter(h=>h.past && Number.isFinite(h.actual_kw) && Number.isFinite(baseline(h)));
  const summary = document.getElementById('energy-comparison');
  const actualKwh = completed.reduce((sum,h)=>sum+h.actual_kw,0);
  // Ignore overnight standby readings that round to 0.00 kWh.
  summary.hidden = Math.round(actualKwh*100) <= 0;
  if (!summary.hidden) {
    const predictedKwh = completed.reduce((sum,h)=>sum+baseline(h),0);
    const total = value=>displayNumber(value,2)+' '+t('unit_kwh');
    summary.innerHTML = '<span>'+t('energy_hours',{n:completed.length})+'</span><strong>'
      +t('energy_actual')+' '+total(actualKwh)+'</strong><b>'+t('energy_expected')+' '+total(predictedKwh)+'</b>';
  }
  const forecast = (h,key)=>h.past ? null : h.forecast?.[key];
  const measured = h=>h.current ? power?.solar ?? h.live_kw : h.past ? h.actual_kw : null;
  const actual = (id,key,axis,color,read)=>({
    id,
    ...line(key,axis,color,false,read),markLine:marker,showSymbol:true,showAllSymbol:true,
    symbol:'circle',symbolSize:5,lineStyle:{width:2.5,color},areaStyle:{opacity:.10},z:5,
  });
  const band = (value,opacity)=>({
    type:'line',stack:'range',silent:true,symbol:'none',lineStyle:{opacity:0},
    areaStyle:{color:EC.forecast,opacity},tooltip:{show:false},data:hours.map(value),
  });
  const now = hours.findIndex(h=>h.current);
  const marker = now < 0 ? undefined : {symbol:'none',silent:true,label:{show:false},
    lineStyle:{type:'dotted',color:EC.ink},data:[{xAxis:now}]};
  chartOf('energy-chart').setOption({
    animation:false, axisPointer:{link:[{xAxisIndex:'all'}]},
    tooltip:{...TOOLTIP,trigger:'axis',formatter:items=>{
      const h = hours[items[0].dataIndex];
      return [esc(labels[items[0].dataIndex]), ...items.filter(i=>Number.isFinite(i.value))
        .map(i=>i.marker+esc(h.current && i.seriesName===t('ser_actual') ? t('energy_live') : i.seriesName)+' '+displayNumber(i.value,2)+(i.axisIndex === 1 ? '%' : ' '+t('unit_kw'))),
        h.forecast && !h.past ? 'P10–P90 · '+displayNumber(h.forecast.p10,2)+'–'+displayNumber(h.forecast.p90,2)+' '+t('unit_kw') : ''].filter(Boolean).join('<br>');
    }},
    grid:[{left:36,right:16,top:24,height:112},{left:36,right:16,top:170,height:60}],
    xAxis:[0,1].map(i=>({...axisX(labels),gridIndex:i,boundaryGap:false,axisLabel:{show:!!i,color:EC.ink,hideOverlap:true}})),
    yAxis:[axisY(0,undefined,t('unit_kw')),{...axisY(0,100,'%'),gridIndex:1,interval:50}],
    series:[
      band(h=>forecast(h,'p10') ?? null,0),
      band(h=>forecast(h,'p90') == null || forecast(h,'p10') == null ? null : h.forecast.p90-h.forecast.p10,.16),
      actual('solar','ser_actual',0,EC.solarActual,measured),
      line('ser_forecast',0,EC.forecast,true,h=>h.past ? baseline(h) : h.forecast?.p50),
      actual('soc','ser_soc_actual',1,EC.socActual,h=>h.current ? power?.soc ?? h.soc_pct : h.past ? h.soc_pct : null),
      line('ser_soc_plan',1,EC.socPlan,true,h=>h.soc_plan_pct),
      {...line('ser_floor_plan',1,EC.ink,true,h=>h.floor_plan_pct),step:'middle'},
    ],
  },true);
}

function setAnswer(id, tone, value) {
  const card = document.getElementById('card-'+id);
  card.classList.remove('good','warn','bad');
  if (tone) card.classList.add(tone);
  const output = document.getElementById(id+'-value');
  output.textContent = value;
  output.classList.toggle('long', value.length > 10 || (id === 'night' && value.length > 9 && /[0-9]/.test(value)));
}
// The Now tab's answers: what happens in an outage, what the sun brings and
// whether the night buys from the grid, then one value per inverter zone.

function dayChartGrid(height, narrow, expanded) {
  const top = 32;
  const available = Math.max(0, (height || 390) - top - 35 - 36);
  const power = Math.round(available * (expanded ? .72 : .68));
  const left = narrow ? 34 : 44;
  return [{left, right:16, top, height:power},
    {left, right:16, top:top + power + 36, height:available - power}];
}
function resizeCharts() {
  document.querySelectorAll('.echart').forEach(el => {
    if (!el.getClientRects().length) return;
    const chart = echarts.getInstanceByDom(el);
    if (!chart) return;
    if (el.id === 'daychart0') {
      const expanded = !!el.closest('#chart-dialog');
      const grid = dayChartGrid(el.clientHeight, el.clientWidth < 520, expanded);
      const previous = chart.getOption().grid;
      // Do not re-render unchanged custom series immediately after a data refresh.
      if (grid.some((area,i)=>area.left !== previous[i].left || area.top !== previous[i].top || area.height !== previous[i].height)) {
        chart.setOption({grid, xAxis:[{}, {axisLabel:{interval:el.clientWidth < 520 ? 5 : 2}}], animationDurationUpdate:expanded ? 0 : 600}, {silent:true});
      }
    }
    if (chart.getWidth() !== el.clientWidth || chart.getHeight() !== el.clientHeight) chart.resize();
    if (el.id === 'sun-curve') drawHourAxis(chart);
  });
}
let expandedChart = null;
function expandChart(button) {
  const dialog = document.getElementById('chart-dialog');
  if (dialog.open) return;
  const el = document.getElementById(button.dataset.expandChart);
  document.getElementById('chart-dialog-title').textContent = el.id === 'daychart0'
    ? document.getElementById('day-label').textContent+' · '+document.getElementById('dayhead0').textContent
    : el.closest('.card').querySelector('h3').textContent;
  const placeholder = document.createComment('expanded chart');
  el.before(placeholder);
  expandedChart = {el, placeholder, button};
  // Move the existing canvas so zoom, legend selection and live updates survive.
  if (el.id === 'daychart0') dialog.append(document.getElementById('layer-controls'));
  dialog.append(el);
  document.body.classList.add('chart-open');
  dialog.showModal();
  resizeCharts();
}
function restoreChart() {
  if (!expandedChart) return;
  const {el, placeholder, button} = expandedChart;
  if (el.id === 'daychart0') placeholder.before(document.getElementById('layer-controls'));
  placeholder.replaceWith(el);
  expandedChart = null;
  document.body.classList.remove('chart-open');
  resizeCharts();
  button.focus({preventScroll:true});
}
function activateTab(name) {
  if (window.matchMedia('(max-width:640px)').matches) window.scrollTo(0,0);
  refreshPower();
  if(name==='forecast'){
    if (pendingDay) renderDayCharts(pendingDay.data,pendingDay.id,pendingDay.updateOverview);
    positionHours();
    loadShadeMap();
  }
  if (name === 'optimization') drawPlanDetails();
  if (name === 'learning') renderLearning(lastReport || {});
  if (name === 'history') { loadHistory(); EnergyStats.load(); loadArrayEnergy(); }
  if (name === 'now' && lastReport) renderEnergy(lastToday, livePower);
  resizeCharts();
}
function stepDay(delta) {
  const day = PanelState.clampDay(chartDay, delta, chartDayRange);
  if (day === chartDay) return;
  chartDay = day;
  displayedDay = null;
  refreshPower();
  loadDayChart();
}

function initPanelNavigation() {
  const layers = document.getElementById('toggle-layers');
  layers.addEventListener('click',()=>{
    layers.setAttribute('aria-expanded',String(layers.getAttribute('aria-expanded') !== 'true'));
    resizeCharts();
  });
  document.querySelectorAll('[data-expand-chart]').forEach(button=>{
    button.addEventListener('click',()=>expandChart(button));
  });
  const dialog = document.getElementById('chart-dialog');
  document.getElementById('chart-close').addEventListener('click',()=>dialog.close());
  dialog.addEventListener('close',restoreChart);
  window.addEventListener('beforeunload',event=>{
    if (!document.querySelector('.optinput.changed,.entinput.changed')) return;
    event.preventDefault(); event.returnValue='';
  });
  renderOverview();
}

let displayedDay;
function updateCurrentReadings(day,power) {
  const h = day.hours.find(x=>x.current);
  if (!h || !power) return false;
  let changed = false;
  for (const [port,key] of [['solar','live_kw'],['home','load_actual_kw'],['grid','grid_actual_kw'],['soc','soc_pct']]) {
    if (!(port in power)) continue;
    const value = power[port];
    if (value !== h[key]) { h[key]=value; changed=true; }
  }
  return changed;
}

let shadeData, shadeUntil = 0, shadeRequest = 0;
async function loadShadeMap() {
  if (shadeData && Date.now() < shadeUntil) return renderShadeMap(shadeData);
  const request = ++shadeRequest;
  const root = document.getElementById('shade-map');
  root.hidden = false;
  root.textContent = copyFor('Сравниваем историю MPPT…','Comparing MPPT history…');
  try {
    const data = await fetch('api/shading').then(r=>r.json());
    if (request !== shadeRequest) return;
    shadeData = data;
    shadeUntil = Date.now() + (data.status === 'ok' ? 3600000 : 60000);
    renderShadeMap(data);
  } catch {
    if (request === shadeRequest) renderShadeMap({status:'error'});
  }
}

function renderShadeMap(data) {
  const root = document.getElementById('shade-map');
  const tr = copyFor;
  root.innerHTML = '<h3>'+tr('Карта затенения','Shading map')+'</h3>';
  if (data.status !== 'ok') {
    const note = document.createElement('p');
    note.className = 'muted';
    note.textContent = ({
      setup:tr('В настройках укажите датчики мощности MPPT хотя бы для двух массивов.','Assign MPPT power sensors to at least two arrays in Settings.'),
      empty:tr('Нет совместной истории MPPT и станции. Проверьте почасовую статистику датчиков.','No matching MPPT and site history. Check hourly sensor statistics.'),
      unit:tr('Нужен датчик мощности в Вт или кВт · ','Power sensor in W or kW required · ')+data.sensor
    })[data.status] || tr('Не удалось загрузить статистику MPPT.','Could not load MPPT statistics.');
    root.append(note);
    return;
  }
  const period = root.dataset.period || data.current_season || 'year';
  const arrays = PanelState.shadePeriod(data.arrays,period);
  const periods = [
    ['12',tr('Декабрь – февраль','December – February')],
    ['3',tr('Март – май','March – May')],
    ['6',tr('Июнь – август','June – August')],
    ['9',tr('Сентябрь – ноябрь','September – November')],
    ['year',tr('Все 365 дней','All 365 days')]
  ];
  const ranked = a=>a.cells.filter(c=>c.suspect).sort((a,b)=>b.days-a.days);
  root.innerHTML += '<p class="muted">'+tr('За последние 365 дней · сравнение мощности массивов с учётом ориентации. Одновременную тень на всех массивах карта может пропустить.',
    'Last 365 days · power compared across arrays accounting for orientation. Shared shade may go undetected.')+'</p>'+
    '<label class="shade-period">'+tr('Период','Period')+'<select>'+periods.map(([id,name])=>
      '<option value="'+id+'"'+(period===id?' selected':'')+'>'+name+(data.current_season===id?tr(' · сейчас',' · current'):'')+'</option>').join('')+'</select></label>'+
    '<div class="shade-tabs">'+arrays.map(a=>'<button type="button" class="secondary">'+esc(a.name)+' · '+(a.cells.some(c=>c.days>=data.min_days)?ranked(a).length:'—')+'</button>').join('')+'</div>'+
    '<p class="shade-info"></p><div class="shade-activity muted"></div><div class="shade-hours" aria-live="polite"></div><div class="shade-scroll"><div class="shade-grid"></div></div>'+
    '<div class="shade-key">'+tr('↑ Высота · Азимут →','↑ Elevation · Azimuth →')+
    '<span style="color:var(--shade-good)">● '+tr('Нет устойчивой просадки','No persistent deficit')+'</span>'+
    '<span style="color:var(--shade-warn)">● '+tr('Возможная тень','Possible shade')+'</span>'+
    '<span>● '+tr('Мало данных','Sparse data')+'</span></div>'+
    '<div class="shade-detail" aria-live="polite"></div><p class="muted">'+
    tr('Для оценки нужно хотя бы '+data.min_days+' дней. Выделяем секторы, где мощность ниже ожидаемой по другим MPPT на '+data.threshold+'% и более хотя бы в '+data.repeat+'% дней. Возможны также неисправность или загрязнение.',
       'Flagged when output trails peers by at least '+data.threshold+'% on '+data.repeat+'% of days or more, with at least '+data.min_days+' days. Faults or dirt can also cause this.')+
    (data.unlinked ? tr(' Без датчика · ',' Unlinked · ')+data.unlinked : '')+'</p>';
  root.querySelector('.shade-period select').onchange = e=>{
    root.dataset.period = e.target.value;
    renderShadeMap(data);
    root.querySelector('.shade-period select').focus({preventScroll:true});
  };
  const tabs = [...root.querySelectorAll('.shade-tabs button')];
  const grid = root.querySelector('.shade-grid'), detail = root.querySelector('.shade-detail');
  function show(index) {
    const a = arrays[index], suspects = ranked(a);
    tabs.forEach((b,i)=>b.setAttribute('aria-pressed',String(i===index)));
    root.dataset.activeArray = a.sensor || a.name;
    const tab = tabs[index];
    tab.parentElement.scrollLeft = tab.offsetLeft+(tab.offsetWidth-tab.parentElement.clientWidth)/2;
    const eligible = a.cells.filter(c=>c.days>=data.min_days).length;
    const activity = a.activity, notes = [];
    if (activity && !activity.first) {
      notes.push(activity.leading_days ?
        tr('Выработка не подтверждена. Проверьте подключение MPPT и датчик.','No confirmed production. Check the MPPT connection and sensor.') :
        tr('Нет данных для подтверждения выработки.','Insufficient data to confirm production.'));
    } else if (activity?.leading_days) {
      notes.push(tr('Выработка видна с ','Production recorded from ')+activity.first+
        tr('. Исключено ранних дней без выработки · ','. Earlier days without production excluded · ')+activity.leading_days);
    }
    for (const gap of activity?.silent || []) {
      notes.push(tr('Нет выработки · ','No production · ')+gap.first+' — '+gap.last+' ('+gap.days+
        tr(' дн.). Период исключён. Проверьте MPPT и датчик.',' days). Period excluded. Check the MPPT and sensor.'));
    }
    root.querySelector('.shade-activity').textContent = notes.join('\n');
    root.querySelector('.shade-hours').textContent = !suspects.length ? '' : period==='year' ?
      tr('Выберите сезон, чтобы увидеть часы возможной тени.','Choose a season to see possible shading hours.') :
      tr('Возможная тень по истории · ','Historical shade indications · ')+PanelState.shadeHours(suspects)+tr(' по местному времени станции',' site local time');
    root.querySelector('.shade-info').textContent = !a.sensor ? tr('Назначьте датчик MPPT в настройках массива.','Assign an MPPT sensor in array settings.') : a.sensor+' · '+a.days+tr(' дн. · ',' days · ')+a.hours+tr(' ч · ',' h · ')+
      (eligible ? tr('Секторов с просадкой · ','Flagged sectors · ')+suspects.length+tr(' из ',' of ')+eligible :
        tr('Недостаточно наблюдений','Insufficient observations'));
    grid.replaceChildren();
    detail.textContent = '';
    if (!a.cells.length) return;
    const az = a.cells.map(c=>c.az), lo = Math.min(...az), hi = Math.max(...az);
    grid.style.gridTemplateColumns = '36px repeat('+((hi-lo)/15+1)+',minmax(35px,1fr))';
    const label = value=>{ const el=document.createElement('span'); el.textContent=value; grid.append(el); };
    const selected = suspects[0] || a.cells.reduce((p,q)=>p.days>=q.days?p:q);
    let first;
    for (let y=Math.max(...a.cells.map(c=>c.el)); y>=10; y-=10) {
      label(y+'°');
      grid.lastElementChild.className='elevation';
      for (let x=lo; x<=hi; x+=15) {
        const c=a.cells.find(v=>v.az===x && v.el===y);
        if (!c) { label(''); continue; }
        const button=document.createElement('button');
        button.type='button';
        button.className=c.suspect?'risk':c.days>=data.min_days?'normal':'';
        button.textContent=c.suspect?'−'+c.deficit+'%':c.days>=data.min_days?'·':'';
        const text=tr('Азимут ','Azimuth ')+x+'–'+(x+15)+'° · '+tr('высота ','elevation ')+y+'–'+(y+10)+'° · '+
          (c.hits ? PanelState.shadeHours([c]) : '~'+String(c.hour).padStart(2,'0')+':00')+' · '+
          tr('медианное отставание ','median deficit ')+c.deficit+'% · '+tr('просадка в ','deficit on ')+c.hits+tr(' из ',' of ')+c.days+tr(' дн.',' days')+' · '+c.first+' — '+c.last;
        button.setAttribute('aria-label',text);
        button.onclick=()=>{
          grid.querySelector('[aria-pressed="true"]')?.setAttribute('aria-pressed','false');
          button.setAttribute('aria-pressed','true');
          detail.textContent=text;
        };
        grid.append(button);
        if (c===selected) first=button;
      }
    }
    label('');
    for(let x=lo;x<=hi;x+=15) label(x+'°');
    first.click();
    grid.parentElement.scrollLeft=first.offsetLeft-grid.parentElement.clientWidth/2;
  }
  tabs.forEach((b,i)=>b.onclick=()=>show(i));
  show(Math.max(0,arrays.findIndex(a=>(a.sensor || a.name)===root.dataset.activeArray)));
}

// Array yield lives in History. Keep this fetch independent of the plan refresh.
let yieldData = null, yieldRange = 'today', yieldRequest = 0, yieldLoading = false, yieldUntil = 0;
let yieldSpecific = false;
const yieldEl = name => document.getElementById('array-'+name);

function selectYieldRange(range) {
  if (!range) return;
  yieldRange = range;
  yieldData = null;
  yieldLoading = false;
  loadArrayEnergy();
}

function setYieldMode(mode){
 yieldSpecific=mode==='specific';
 renderArrayEnergy();
}

async function loadArrayEnergy() {
  if (yieldLoading) return;
  if (yieldData && Date.now() < yieldUntil) return;
  const request = ++yieldRequest;
  yieldLoading = true;
  const params = new URLSearchParams();
  if (['7','30'].includes(yieldRange)) params.set('days', yieldRange);
  else if (yieldRange !== 'today') params.set('date', yieldRange);
  for (const button of yieldEl('ranges').querySelectorAll('button'))
    button.setAttribute('aria-pressed',String(button.dataset.range === yieldRange));
  if (!yieldData) {
    yieldEl('results').hidden = true;
    yieldEl('status').textContent = copyFor('Считаем выработку по истории MPPT…','Reading MPPT history…');
  }
  try {
    const response = await fetch('api/array_energy?'+params);
    const data = await response.json();
    if (request !== yieldRequest) return;
    yieldData = data;
    yieldUntil = Date.now() + (data.status === 'ok' ? 180000 : 60000);
  } catch {
    if (request !== yieldRequest) return;
    yieldData = {status:'error'};
    yieldUntil = 0;
  } finally {
    if (request === yieldRequest) yieldLoading = false;
  }
  renderArrayEnergy();
}

function renderArrayEnergy() {
  const tr = copyFor, data = yieldData;
  if (!data) return;
  const status = yieldEl('status');
  yieldEl('results').hidden = data.status !== 'ok';
  if (data.status !== 'ok') {
    status.textContent = ({
      setup:tr('Укажите датчик мощности MPPT в настройках каждого массива.','Assign the MPPT power sensor in each array’s settings.'),
      timezone:tr('Для границ суток нужен часовой пояс станции.','Set the site time zone for calendar days.'),
      wiring:tr('Проверьте привязки инверторов и уникальность датчиков.','Check inverter assignments and use separate sensors.')
    })[data.status] || tr('Не удалось загрузить выработку. Повторите выбор даты.','Could not load yields. Select the date again.');
    return;
  }
  const {days,arrays} = data, single = days.length === 1, last = days.at(-1);
  const fmt = n => n == null ? '—' : n.toLocaleString(locale(), {minimumFractionDigits:2, maximumFractionDigits:2});
  const kwh = t('array_abs'), kwp = tr('кВтп','kWp');
  const date = d => d.slice(8)+'.'+d.slice(5,7);
  const limited = new Set(data.limited || []);
  const estimated = d => d.arrays.some(a=>a.estimated);
  const {rows,total,count,summary:totals} = PanelState.yieldComparison(arrays,days);
  const partial = days.filter(d=>d.partial).length;
  const notes = [single ? last.date : days[0].date+' — '+last.date];
  if (last.live) notes.push(tr('сегодня без коррекции до конца суток','today is provisional until midnight'));
  if (partial) notes.push(single ? tr('Неполные данные, доли скрыты','Missing data, shares hidden') :
    tr('Пропущено неполных дней — ','Incomplete days excluded — ')+partial);
  if (!single && count !== days.length) notes.push(tr('Общих полных дней для сравнения — ','Complete shared days compared — ')+count);
  if (days.some(d=>d.pv_change)) notes.push(tr('◆ изменение состава панелей','◆ PV configuration changed'));
  if (days.some(estimated)) notes.push(tr('≈ оценка по часовой статистике HA','≈ estimated from HA hourly statistics'));
  if (days.some(d=>limited.has(d.date))) notes.push(tr('† инвертор ограничивал выработку','† inverter limited production'));
  status.textContent = notes.join(' · ');
  yieldEl('date').max = data.today;
  if (document.activeElement !== yieldEl('date')) yieldEl('date').value = single ? last.date : '';
  const colors = arrays.map((a,i)=>[EC.actual,EC.forecast,EC.soc,EC.night,EC.gridLine][i] || 'hsl('+i*137%360+',65%,65%)');
  if (total != null) rows.push({...totals,name:tr('Всего','Total')});
  const header = cells => '<thead><tr>'+cells.map(v=>'<th>'+v+'</th>').join('')+'</tr></thead>';
  yieldEl('totals').innerHTML = '<table>'+header([tr('Массив','Array'),kwp,'MPPT · '+kwh,tr('Итог','Yield')+' · '+kwh,tr('Доля','Share'),t('array_spec')])+
    '<tbody>'+rows.map((r,i)=>{
      const a = single && last.arrays[i];
      const warning = !arrays[i] ? '' : r.inactive ? (arrays[i].retired ? tr('Снят с эксплуатации','Retired') :
        tr('Ещё не подключён','Not connected yet')) : !arrays[i].mppt ? tr('Нет датчика','No sensor') :
        a?.partial ? (a.raw == null ? tr('Нет данных','No data') : tr('Пропуск ','Missing ')+(a.missing_s<60?'&lt;1':Math.round(a.missing_s/60))+tr(' мин',' min')) : '';
      return '<tr><td>'+(colors[i]?'<span style="color:'+colors[i]+'">●</span> ':'')+esc(r.name)+
        (warning?'<div style="color:var(--warn)">'+warning+'</div>':'')+'</td><td>'+(r.kwp??'—')+'</td><td>'+fmt(r.raw)+
        '</td><td><strong>'+fmt(r.kwh)+'</strong></td><td>'+(total>0 && r.kwh!=null?fmt(100*r.kwh/total)+'%':'—')+
        '</td><td>'+fmt(r.specific)+'</td></tr>';
    }).join('')+'</tbody></table>';
  const checks = days.slice().reverse().flatMap(d=>d.meters.map(m=>({...m,date:d.date})));
  const labels = {
    matched:tr('Сверено','Matched'), mismatch:tr('Расхождение > 3%','Difference > 3%'),
    unwired:tr('Счётчик не задан','Meter not set'), invalid:tr('Проверьте счётчик','Check meter'),
    live:tr('Предварительно','Provisional'), partial:tr('Пропуски MPPT','Missing MPPT data'),
    estimated:tr('Оценка HA','HA estimate')
  };
  const signed = v => (v>0?'+':'')+fmt(v);
  const summary = Object.keys(labels).map(key=>{
    const count = checks.filter(m=>m.status===key).length;
    return count ? labels[key]+(checks.length>1?' × '+count:'') : '';
  }).filter(Boolean);
  const detail = yieldEl('check'), open = detail.querySelector('details')?.open ?? single;
  detail.innerHTML = '<details '+(open?'open':'')+'><summary>'+tr('Сверка','Meter check')+' · '+summary.join(' · ')+'</summary>'+
    '<div class="yield-scroll"><table>'+header([tr('День','Day'),tr('Инвертор','Inverter'),'MPPT',tr('Счётчик','Meter'),'Δ '+kwh,tr('Статус','Status')])+
    '<tbody>'+checks.map(m=>'<tr><td>'+date(m.date)+(limited.has(m.date)?' †':'')+'</td><td>'+esc(m.name)+'</td><td>'+
      fmt(m.status==='partial'?null:m.raw)+'</td><td>'+fmt(m.meter)+'</td><td>'+signed(m.status==='partial'?null:m.delta)+
      (m.meter>0 && m.status!=='partial' ? '<div class="muted">'+signed(100*m.delta/m.meter)+'%</div>' : '')+'</td><td style="color:'+
      (m.status==='matched'?'var(--good)':m.status==='live'?'var(--muted)':'var(--warn)')+'">'+labels[m.status]+'</td></tr>').join('')+
    '</tbody></table></div><p class="sub">'+tr('Δ = счётчик − сумма MPPT. Коррекция пропорциональна выработке каждого массива, только за полные сутки с расхождением до 3%.',
    'Δ = meter − MPPT sum. Only complete days within 3% are adjusted in proportion to each array’s yield.')+'</p></details>';
  for (const table of yieldEl('results').querySelectorAll('table')) labelTableCells(table);
  yieldEl('absolute').setAttribute('aria-pressed',String(!yieldSpecific));
  yieldEl('specific').setAttribute('aria-pressed',String(yieldSpecific));
  const axis = single ? last.labels : days.map(d=>(d.pv_change?'◆ ':'')+date(d.date)+(d.partial?' *':estimated(d)?' ≈':'')+(limited.has(d.date)?' †':''));
  const chart = chartOf('array-chart');
  chart.resize();
  chart.setOption({
    animation:false, color:colors, grid:{top:35,bottom:28,left:48,right:14},
    tooltip:{...TOOLTIP,trigger:'axis',renderMode:'richText',valueFormatter:v=>fmt(v)},
    legend:{type:'scroll',top:0,textStyle:{color:EC.text},pageTextStyle:{color:EC.text}},
    xAxis:{type:'category',data:axis,axisLabel:{color:EC.ink,hideOverlap:true}},
    yAxis:{type:'value',min:0,axisLabel:{color:EC.ink},splitLine:{lineStyle:{color:EC.grid}}},
    series:arrays.map((a,i)=>({
      name:a.name, type:single?'line':'bar',showSymbol:false,
      data:(single?last.arrays[i].hours:days.map(d=>d.partial?null:d.arrays[i].kwh))
        .map((v,j)=>v==null?null:yieldSpecific?v/((single?last:days[j]).arrays[i].kwp??a.kwp):v),
      markLine:i || single ? undefined : {symbol:'none',silent:true,label:{show:false},
        lineStyle:{type:'dashed',color:EC.forecast},data:days.flatMap((d,j)=>d.pv_change?[{xAxis:j}]:[])}
    }))
  },true);
}

function applyStatic() {
  document.documentElement.lang = LANG;
  document.title = t("title");
  document.querySelectorAll("[data-i18n]").forEach(el => { el.textContent = t(el.dataset.i18n); });
  document.getElementById("langbtn").textContent = LANG === "ru" ? "EN" : "RU";
  const badge = document.getElementById("modebadge");
  if (!badge.dataset.applied) badge.textContent = t("badge_shadow");
  refreshHints();
}

// Language and hidden chart lines are kept by the add-on for each Home
// Assistant user (api/ui_prefs): browser storage is per address (local,
// remote, the apps) and the Home Assistant apps may wipe it. The browser copy
// above only picks the first language before the add-on answers.
let recentDays = [], archiveDays = null;
export {recentDays,archiveDays};
export function setArchive(days){archiveDays=days;}
let HIDDEN = {};
function savePrefs(fields) {
  fetch("api/ui_prefs", {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify(fields)}).catch(() => {});
}
async function loadPrefs() {
  let prefs;
  try { prefs = await fetch("api/ui_prefs").then(r => r.ok ? r.json() : {}); } catch (e) { return; }
  HIDDEN = prefs.hidden || {};
  if (prefs.lang && prefs.lang !== LANG) { setLang(prefs.lang, false); return; }
  if (!prefs.lang && langRead()) savePrefs({lang: LANG});  // carry over a choice made before
  if (Object.keys(HIDDEN).length && panelLoaded) redrawPanel();
}

function switchLang() { setLang(LANG === "ru" ? "en" : "ru"); }

function setLang(value, save = true) {
  langWrite(value);
  if (shadeData) renderShadeMap(shadeData);
  if (yieldData) renderArrayEnergy();
  EnergyStats.render();
  if (save) savePrefs({lang: LANG});
  applyStatic();
  renderEntities(lastSetup.checks);
  renderOptions(lastSetup.groups);
  renderAddonInfo(addonInfo);
  if (livePower) renderPower(livePower, powerLive, powerAt);
  redrawPanel();
  if (historyData) drawHistory();
}

function redrawPanel(redrawDay = true) {
  renderOverview();
  renderStatus(lastStatus);
  renderTilt(lastStatus.tilt);
  renderPvSources(lastReport?.data?.pv_sources);
  renderJournal(lastStatus.write_journal || []);
  if (lastReport) render(lastReport);
  if (redrawDay && lastDayData && displayedDay && lastDayData.day === chartDay)
    renderDayCharts(lastDayData, dayRequest, false);
}

let historyData, historyRequest;
function loadHistory() {
  if (historyRequest) return historyRequest;
  historyRequest = readHistory().then(([reports, metrics, daily]) => {
    historyData = {reports, savings: metrics.days || []};
    recentDays = daily.days || [];
    if (archiveDays && recentDays.length)
      archiveDays = archiveDays.filter(d => d.date < recentDays[0].date).concat(recentDays);
    document.getElementById("daily-error").hidden = true;
    drawHistory();
  }).catch(error => {
    console.error(error);
    document.getElementById("daily-error").hidden = false;
  }).finally(() => { historyRequest = null; });
  return historyRequest;
}

function drawHistory() {
  renderHistory(historyData.reports);
  renderSavings(historyData.savings);
  renderDaily(archiveDays || recentDays);
}

const pct = v => Math.round(v * 100) + "%";
const pp = v => (v > 0 ? "+" + v : v) + t("pp");

let panelTimer, panelRequest, panelFailures = 0;
function cancelPanelRefresh() {
  clearTimeout(panelTimer);
  panelRequest?.abort();
  panelRequest = null;
}

async function panelRead(url, signal) {
  const response = await fetch(url, {signal, cache:"no-store"});
  if (response.status === 404 && url === "api/latest") {
    const body = await response.json();
    if (body?.error === "no reports yet") return null;
  }
  if (!response.ok) throw Object.assign(new Error("Panel HTTP " + response.status), {status:response.status});
  return response.json();
}

// The minute refresh reads only the add-on's own files. Entity checks and the
// options ask Home Assistant / the Supervisor, so they load once (loadSetup)
// and after a save. The sensor picker loads the entity list on first focus.
async function load() {
  cancelPanelRefresh();
  if (document.hidden) return;
  const request = panelRequest = new AbortController();
  const timeout = setTimeout(() => request.abort(), 15000);
  let data;
  try {
    data = await Promise.all([
      panelRead("api/latest", request.signal),
      panelRead("api/status", request.signal),
      // Today for the sun tile; a failure only takes the tile back to 24 hours.
      panelRead("api/day_charts?day=0", request.signal).catch(() => null),
    ]);
    if (panelRequest !== request) return;
    if (typeof data[1]?.running !== "boolean") throw new Error("Invalid panel status");
    panelFailures = 0;
    panelAccess = 0;
  } catch (e) {
    if (panelRequest !== request) return;
    request.abort();
    panelFailures++;
    panelAccess = [401,403].includes(e.status) ? e.status : 0;
    if (panelFailures >= 2 || panelAccess) {
      panelOnline = false;
      panelLoaded = true;
      renderOverview();
    }
    return;
  } finally {
    clearTimeout(timeout);
    if (panelRequest === request) {
      panelRequest = null;
      // Keep one timer. A normal refresh falls just after the UTC minute.
      const delay = panelFailures ? [2000,5000,10000,20000][panelFailures-1] ?? 30000
        : 61000 - Date.now() % 60000;
      panelTimer = setTimeout(load, delay);
    }
  }
  // The add-on answered. A failure below is the page's own (an old script in
  // the browser cache, data it did not expect): say that, not "no connection".
  const [latest, status, todayData] = data;
  panelLoaded = true;
  const restartPower = !panelOnline || !!lastReport !== !!latest;
  lastReport = latest; lastStatus = status; panelOnline = true; panelError = "";
  if (restartPower) refreshPower();
  lastToday = todayData && todayData.day === 0 && Array.isArray(todayData.days) ? todayOf(todayData) : null;
  try {
    if (chartDay === 0) renderDayCharts(todayData, ++dayRequest, false);
    else loadDayChart();
    redrawPanel(false);
    if (!document.getElementById("view-history").hidden) {
      loadHistory();
      EnergyStats.refresh();
      loadArrayEnergy();
    }
  } catch (e) {
    console.error(e);
    // Where it failed, for the next report: "renderLearning (:1505:40)".
    const where = String(e && e.stack || "").split("\n").find(line => /:\d+:\d+/.test(line)) || "";
    panelError = String(e && e.message || e) + (where ? " @ " + where.trim().replace(/^at\s+/, "").replace(/https?:\/\/[^ )]*\//, "") : "");
    try { renderOverview(); } catch (again) { showPanelError(); }
  }
}

function renderStatus(s) {
  renderLoadControl(s.flexible || []);
  const el = document.getElementById("status");
  const parts = [];
  if (s.running) parts.push(t("st_running"));
  if (s.next_run) parts.push(t("st_next_run", {v: new Date(s.next_run).toLocaleString(locale())}));
  if (s.last_backfill) {
    const b = s.last_backfill;
    const got = t("st_got_recorder", {n: (b.recorder_rows ?? b.added_rows ?? 0)}) +
      (b.statistics_rows ? t("st_got_stats", {n: b.statistics_rows}) : "");
    parts.push(t("st_history_loaded", {got, at: new Date(b.at).toLocaleString(locale())}) +
      (b.statistics_error ? t("st_stats_unavailable") : ""));
  }
  if (!document.getElementById("view-learning").hidden) renderLearning(lastReport || {});
  el.innerHTML = '<p class="muted" style="margin-bottom:14px">' + parts.join(" · ") + "</p>";
  if (s.last_error) el.innerHTML += '<div class="notice error">' + esc(t("last_error")) + "\n" + esc(s.last_error) + "</div>";
}

async function runJob(endpoint, buttonId, label, busy, limit) {
  const button = document.getElementById(buttonId);
  button.disabled = true;
  button.textContent = t(busy);
  try {
    await fetch("api/" + endpoint, {method: "POST"});
    for (let i = 0; i <= limit; i++) {
      await new Promise(resolve => setTimeout(resolve, 3000));
      const status = await fetch("api/status").then(r => r.json());
      if (!status.running) break;
    }
  } catch (error) {
    console.error(error);
  } finally {
    button.disabled = false;
    button.textContent = t(label);
    if (historyRequest) await historyRequest;
    await load();
  }
}

function backfillNow() {
  return runJob("backfill", "backfill", "btn_backfill", "btn_backfilling", 200);
}

function retrainNow() {
  return runJob("retrain", "retrain", "btn_retrain", "btn_retraining", 100);
}

function render(r) {
  document.getElementById("content").style.display = "block";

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
  const sun = PanelState.plan(r, lastToday).solar, today = sun.window === "today";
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

function recalc() {
  return runJob("run", "refresh", "btn_recalc", "btn_recalcing", 60);
}

const todayOf = data => data.days[0] ? Object.assign({now_utc: data.now_utc}, data.days[0]) : null;
let lastDayData, pendingDay;
let dayRequest = 0;  // only the latest request may draw: fast clicks end on the last day asked
function loadDayChart() {
  const id = ++dayRequest;
  fetch("api/day_charts?day=" + chartDay).then(r => r.ok ? r.json() : null)
    .catch(() => null).then(data => renderDayCharts(data, id));
}

function dayArrows() {
  const prev = document.getElementById("day-prev"), next = document.getElementById("day-next");
  prev.disabled = chartDay <= chartDayRange[0]; next.disabled = chartDay >= chartDayRange[1];
  prev.setAttribute("aria-label", t("day_prev")); next.setAttribute("aria-label", t("day_next"));
}

function renderDayCharts(data, id, updateOverview = true) {
  const reply = PanelState.dayReply(data, id, dayRequest);
  if (reply === "stale") return;
  lastDayData = data;
  // The overview needs the totals, but ECharts needs a visible container.
  if(document.getElementById('view-forecast').hidden){
    pendingDay={data,id,updateOverview};
    return;
  }
  pendingDay=null;
  const card = document.getElementById("daycard");
  if (reply === "error") {
    // Before the first chart there is nothing to keep; after it, keep the
    // arrows so the user can step away from a day that failed to load.
    if (card.style.display === "block") {
      dayArrows();
      document.getElementById("daynote").textContent = t("day_load_failed");
    }
    return;
  }
  document.getElementById("forecast-empty").hidden = true;
  card.style.display = "block";
  chartDay = data.day ?? chartDay;  // the server may have clamped the offset
  chartDayRange = [data.min_day ?? 0, data.max_day ?? 1];
  const day = PanelState.chartForecast(todayOf(data));
  if (updateOverview && chartDay === 0) { lastToday = todayOf(data); renderOverview(); }  // one answer for the tile and the chart
  dayArrows();
  displayedDay = day;
  updateCurrentReadings(day, livePower);
  renderSunStory(day);
  const weekday = new Intl.DateTimeFormat(locale(), {weekday: "short", timeZone: "UTC"})
    .format(new Date(day.date_iso + "T00:00:00Z"));
  document.getElementById("day-label").textContent = (pick(day, "label") || weekday) + ", " + day.date;
  document.getElementById("daynote").textContent = pick(data, "plan_note") || "";
  const anyHour = flag => day.hours.some(h => h[flag]);
  document.getElementById("legendhatch").hidden = !anyHour("throttled");
  document.getElementById("legendcheap").style.display = anyHour("cheap") ? "" : "none";
  document.getElementById("legendoutage").style.display = anyHour("outage") ? "" : "none";
  const v = x => displayNumber(x);
  const made = day.forecast_from || day.forecast_issued;
  const fixed = t(day.forecast_from ? "day_forecast_first" : "day_forecast", {v: v(day.forecast_kwh)})
    + (made ? " (" + t("forecast_made", {h: made}) + ")" : "");
  let head;
  if (chartDay < 0) {
    const miss = day.forecast_from ? null
      : PanelState.solarMiss(day.forecast_kwh, day.actual_kwh, day.hours.filter(h => h.throttled).length, day.pv_partial);
    head = t("day_past", {f: fixed, a: v(day.actual_kwh), d: missText(miss, " " + t("unit_kwh")) || "—"});
  } else {
    head = fixed;
    if (chartDay === 0) {
      const sun = PanelState.todaySun(lastToday);
      head += t("day_produced", {v: v(sun ? sun.producedKwh : day.actual_kwh ?? 0)});
      if (sun) head += t("day_expected", {v: v(sun.pvKwh)});
    }
  }
  document.getElementById("dayhead0").innerHTML = head;
  const el = document.getElementById("daychart0");
  const chart = chartOf("daychart0");
  const option = dayOption(day, data.now_fraction || 0, el.offsetWidth < 520,
    !!el.closest('#chart-dialog'), el.clientHeight);
  chart.setOption(option, {replaceMerge:["series"]});
  // Keep ECharts in charge of toggling and saved visibility. Native buttons wrap on small screens.
  const layers = document.getElementById("day-layers");
  const focused = layers.contains(document.activeElement) ? document.activeElement.textContent : null;
  layers.replaceChildren();
  let group;
  for (const name of option.legend.data) {
    if (!group || [t("ser_load_actual"), t("ser_grid_actual"), t("ser_soc_actual")].includes(name)) {
      group = document.createElement("div");
      layers.append(group);
    }
    const series = option.series.find(item => item.name === name);
    const button = document.createElement("button");
    button.textContent = name;
    button.classList.toggle("bar-key", series.type === "custom");
    button.style.setProperty("--sample", series.lineStyle?.type || "solid");
    button.style.setProperty("--line", series.itemStyle.color);
    button.setAttribute("aria-pressed", String(option.legend.selected[name]));
    button.onclick = () => chart.dispatchAction({type:"legendToggleSelect",name});
    group.append(button);
    if (focused === name) button.focus({preventScroll:true});
  }
}

// Own tooltip, not the title attribute: the Home Assistant apps embed the
// panel in a web view that never shows title tooltips. Hover shows it after a
// short pause; a tap or click toggles it (phones have no hover).
// Hint texts live in the I18N tables; elements carry the key in data-hint.
function refreshHints() {
  document.querySelectorAll("[data-hint]").forEach(el => {
    el.dataset.hintText = t(el.dataset.hint);
    el.classList.add("hint");
  });
}

function applyHints() {
  refreshHints();
  const tip = document.createElement("div");
  tip.id = "tip";
  document.body.appendChild(tip);
  let timer = null, current = null;
  const show = el => {
    current = el;
    tip.textContent = el.dataset.hintText;
    tip.style.display = "block";
    const box = (el.closest(".answer") || el).getBoundingClientRect();
    let top = box.bottom + 6;
    if (top + tip.offsetHeight > window.innerHeight - 8) top = Math.max(8, box.top - tip.offsetHeight - 6);
    tip.style.left = Math.max(8, Math.min(box.left, window.innerWidth - tip.offsetWidth - 8)) + "px";
    tip.style.top = top + "px";
  };
  const hide = () => { clearTimeout(timer); tip.style.display = "none"; current = null; };
  document.addEventListener("focusout", e => { if (e.target === current) hide(); });
  document.addEventListener("keydown", e => { if (e.key === "Escape") hide(); });
  document.addEventListener("mouseover", e => {
    const el = e.target.closest(".hint");
    if (el === current) return;
    clearTimeout(timer);
    if (!el) { hide(); return; }
    timer = setTimeout(() => show(el), 200);
  });
  document.addEventListener("click", e => {
    const el = e.target.closest(".hint");
    if (!el) { hide(); return; }
    if (current === el && e.detail !== 0) hide();
    else { clearTimeout(timer); show(el); }
  });
  window.addEventListener("scroll", hide, {passive: true});
}

function watchPanel() {
  function resume() {
    refreshPower();
    return load();
  }
  document.addEventListener("visibilitychange", resume);
  window.addEventListener("online", resume);
  window.addEventListener("pageshow", event => {
    if (event.persisted) return resume();
  });
}

function start(){
window.addEventListener("resize", resizeCharts);
initEntityPicker();
applyStatic();
applyHints();
initPanelNavigation();
watchPanel();
load();
loadSetup();
loadAddonInfo();
loadPrefs();
}

function clearArrayCache(){
    shadeData = null; shadeUntil = 0; shadeRequest++;
    yieldData = null; yieldRequest++; yieldLoading = false;
}

export { clearArrayCache, HIDDEN, activateTab, backfillNow, chartDay, dayChartGrid, displayNumber, lastReport, lastStatus, lastToday, livePower, load, panelAccess, panelError, panelLoaded, panelOnline, pct, pp, recalc, renderBatteryGauge, renderEnergy, reportTime, retrainNow, riskDuration, savePrefs, selectYieldRange, setAnswer, setYieldMode, siteDate, siteHour, start, stepDay, switchLang, tiltDate };
