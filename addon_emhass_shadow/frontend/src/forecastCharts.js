import {themeColor} from './theme'
import {forecast as forecastSummary} from './Indicators'
import {localTime} from './overviewCards'
import {esc, fx} from './learningCards'
import {HIDDEN, chartDay, dayChartGrid, displayNumber, lastReport, lastToday, savePrefs} from './runtime'
import PanelState from './panel_state.cjs'
import {I18N, copyFor, locale, t} from './messages'

// Hourly samples are indexed by UTC instant. Labels can repeat on a clock change.
function surplusWindow(hours) {
  let best = null, run = null;
  for (const h of hours) {
    const pv = h.forecast?.p50, load = h.load_forecast_kw, start = Date.parse(h.start_utc);
    if (h.past || h.current || h.outage || !Number.isFinite(start) ||
        !Number.isFinite(pv) || !Number.isFinite(load) || pv <= load) {
      run = null;
      continue;
    }
    if (run?.end !== start) run = {start, end:start, energy:0};
    run.end += 3600000;
    run.energy += pv-load;
    if (!best || run.energy > best.energy) best = {...run};
  }
  return best;
}


const clockAt = ms => localTime(new Date(ms).toISOString());
const chartFade = color => new echarts.graphic.LinearGradient(0,0,0,1,
  [{offset:0,color:color+'66'},{offset:1,color:color+'04'}]);

function renderSunStory(day) {
  const hours = day.hours, past = chartDay < 0;
  const estimate = !past && PanelState.todaySun(day);
  const sum = key => hours.length && hours.every(h=>Number.isFinite(h[key]))
    ? hours.reduce((a,h)=>a+h[key],0) : null;
  const pv = past ? sum('actual_kw') : estimate?.pvKwh ?? day.forecast_kwh;
  const load = past ? sum('load_actual_kw') : estimate?.loadKwh ?? sum('load_forecast_kw');
  const unit = t('unit_kwh'), v = displayNumber;
  const net = pv != null && load != null ? pv-load : null;
  const gap = net == null || Math.abs(net)<.05 ? copyFor('Баланс','Balance') : net > 0 ? copyFor('Избыток','Surplus') : copyFor('Дефицит','Deficit');
  const range = estimate && estimate.pvHighKwh > estimate.pvLowKwh
    ? copyFor('Диапазон','Range')+' · '+v(estimate.pvLowKwh)+'–'+v(estimate.pvHighKwh)+' '+unit : '';
  forecastSummary.value={label:t(past?'ser_actual':'ser_forecast'),value:v(pv),unit,range,figures:[
    [copyFor('Дом','Home')+' · '+unit,v(load),themeColor('sun-load')],
    [gap+' · '+unit,v(net==null?null:Math.abs(net))],
    [copyFor('Солнце / дом','Solar / home'),pv!=null && load>0?v(pv/load*100,0)+'%':'—']
  ]};

  const now = hours.findIndex(h=>h.current);
  const curve = (name,color,points,dashed) => ({
    name:t(name),type:'line',smooth:.3,showSymbol:false,data:points,itemStyle:{color},
    lineStyle:{color,width:2.5,type:dashed?'dashed':'solid'},areaStyle:{color:chartFade(color)},
  });
  // Today's log already selects the last run available at each hour's start.
  const forecasts = hours.map(h=>past ? h.day_forecast : h.forecast);
  const predicted = forecasts.map(f=>f?.p50 ?? null);
  const band = (upper)=>({
    type:'line',silent:true,stack:'uncertainty',symbol:'none',smooth:.3,tooltip:{show:false},
    lineStyle:{opacity:0},areaStyle:{color:themeColor('sun-predicted'),opacity:upper ? .12 : 0},
    data:forecasts.map(f=>f?.p10==null || f.p90==null ? null : upper ? f.p90-f.p10 : f.p10),
  });
  const actual = hours.map(h=>h.current ? h.live_kw ?? null : h.past ? h.actual_kw : null);
  const forecast = curve('ser_forecast',themeColor('sun-predicted'),predicted,true);
  const observed = curve('ser_actual',themeColor('sun-observed'),actual,false);
  if (now >= 0 && actual[now] != null) {
    observed.markPoint = {symbol:'circle',symbolSize:8,label:{show:false},data:[{coord:[now,actual[now]]}]};
  }
  if (now >= 0) forecast.markLine = {silent:true,symbol:'none',lineStyle:{color:EC.ink,type:'dotted'},
    label:{show:false},data:[{xAxis:now}]};
  // Each category and its weather cell share the same width, including 23/25-hour days.
  const scale = document.getElementById('hour-scale');
  const scroll = document.getElementById('hour-scroll');
  const left = 34;
  scale.style.setProperty('--plot-left',left+'px');
  scale.style.setProperty('--hours',hours.length);
  const chart = chartOf('sun-curve');
  if (scale.clientWidth && chart.getWidth() !== scale.clientWidth) chart.resize();
  chart.setOption({
    animation:false,grid:{top:26,left,right:0,bottom:4},
    tooltip:{...TOOLTIP,trigger:'axis',valueFormatter:x=>v(x,2)+' '+t('unit_kw'),
      // ECharts confines the tooltip to the full canvas, including off-screen hours.
      position:([x,y],params,dom,rect,{contentSize:[w,h],viewSize:[,height]})=>{
        const min = scroll.scrollLeft + left, max = scroll.scrollLeft + scroll.clientWidth - w;
        const pos = x + 12 <= max ? x + 12 : x - w - 12;
        return [Math.max(min,Math.min(pos,max)),y < height/2 ? height-h-4 : 4];
      }},
    xAxis:{...axisX(hours.map(h=>h.label+':00')),axisLabel:{show:false},
      axisTick:{show:true,alignWithLabel:true,interval:0,length:4,lineStyle:{color:EC.ink}}},
    yAxis:{...axisY(0,undefined,''),axisLabel:{show:false}},
    series:[band(false),band(true),forecast,observed],
  },true);

  drawHourAxis(chart);
  const win = past ? null : surplusWindow(hours);
  const strip = document.getElementById('hour-track');
  const block = document.getElementById('sun-window');
  block.innerHTML = (win ? '<b>'+clockAt(win.start)+'–'+clockAt(win.end)+'</b>'
    +'<span>'+copyFor('Сверх нагрузки дома','Above home demand')+' ≈ '+v(win.energy)+' '+unit+'</span>' : '')
    +'<span class="sun-key">'+copyFor('Прогноз','Forecast')+'</span>'
    +(actual.some(Number.isFinite) ? '<span class="sun-key measured">'+copyFor('Факт','Actual')+'</span>' : '')
    +'<small><span style="color:var(--sun-predicted)">'+copyFor('Солнце','Solar')+'</span> · <span style="color:var(--sun-load)">'+copyFor('Дом','Home')+'</span> · '+t('unit_kw')+'</small>';
  const values = hours.map((h,i)=>h.current ? [h.live_kw,h.load_actual_kw] :
    h.past ? [actual[i],h.load_actual_kw] : [predicted[i],h.load_forecast_kw]);
  const max = Math.max(.01,...values.flat().filter(Number.isFinite));
  const weatherAt = h=>h.weather ?? (h.current && Date.parse(h.start_utc) === Date.parse(lastReport?.issue_utc)
    ? lastReport?.weather_hour : null);
  const withWeather = hours.some(h=>weatherAt(h)?.temperature_c != null || weatherAt(h)?.cloud_cover_pct != null);
  strip.innerHTML = hours.map((h,i)=>{
    const [a,b] = values[i], w = weatherAt(h);
    const bars = [a,b].map(x=>'<i style="height:'+Math.round(44*(x || 0)/max)+'px"></i>').join('');
    const weather = withWeather ? '<div class="weather">'+(w?.temperature_c == null?'':v(w.temperature_c,0)+'°')
      +'<small>'+(w?.cloud_cover_pct == null?'':'☁ '+v(w.cloud_cover_pct,0)+'%')+'</small></div>' : '';
    return '<div class="'+(h.current?'present':'')+'"><small>'+esc(h.label)+':00</small>'+weather
      +'<div class="bars">'+bars+'</div><b>'+v(a)+'</b><span style="color:var(--sun-load)">'+v(b)+'</span></div>';
  }).join('');
  if (scroll.dataset.day !== day.date_iso) {
    scroll.dataset.day = day.date_iso;
    scroll.dataset.start = Math.max(0,now-1);
  }
  positionHours();
}

// Keep the power scale visible while the timeline moves underneath it.
function drawHourAxis(chart) {
  if (!chart.getHeight()) return;
  const axis = chart.getModel().getComponent('yAxis').axis;
  const label = (y,text)=>'<span style="top:'+y+'px">'+esc(text)+'</span>';
  document.getElementById('hour-axis').innerHTML = '<div style="height:'+chart.getHeight()+'px">'
    +label(10,t('unit_kw'))+axis.scale.getTicks().map(tick=>
      label(chart.convertToPixel({yAxisIndex:0},tick.value),displayNumber(tick.value,3))).join('')+'</div>';
}

function positionHours() {
  const scroll = document.getElementById('hour-scroll');
  if (scroll.clientWidth && scroll.dataset.start != null) {
    const cell = document.querySelector('#hour-track > div');
    const start = Number(scroll.dataset.start);
    scroll.scrollLeft = start && cell ? cell.offsetLeft + start*cell.getBoundingClientRect().width : 0;
    delete scroll.dataset.start;
  }
}


function renderPvSources(data) {
  const root = document.getElementById('pv-sources');
  root.hidden = !data;
  if (!data) return;
  const text = copyFor;
  const labels = {auto:'Open-Meteo Auto',model:'Solar Reserve',ecmwf:'ECMWF',icon:'ICON',gfs:'GFS',
    solcast:'Solcast',physical:text('По излучению','Irradiance estimate')};
  const levels = {high:text('Высокое','High'),medium:text('Среднее','Moderate'),
    low:text('Низкое','Low'),unknown:text('Мало данных','Insufficient data')};
  const values = Object.entries(data.sources).filter(([k,v])=>labels[k] && Number.isFinite(v));
  const max = Math.max(0.1,...values.map(([,v])=>v));
  const color = {low:themeColor('agreement-low'),medium:themeColor('agreement-medium'),high:themeColor('grid-out'),unknown:themeColor('agreement-unknown')}[data.agreement];
  const hint = data.stale ? text('Погода из кэша.','Cached weather.') :
    data.agreement==='low' ? text('Источники расходятся. Возможна большая ошибка.','Sources disagree. Expect greater uncertainty.') :
    text('Согласие источников не гарантирует точность.','Agreement does not guarantee accuracy.');
  const unit = text(' кВт·ч',' kWh');
  const experiment = Number.isFinite(data.mix) && Number.isFinite(data.adaptive)
    ? '<div class="sub">'+text('Смесь ','Blend ')+displayNumber(data.mix,2)+unit+
      text(' · с коррекцией ',' · corrected ')+displayNumber(data.adaptive,2)+unit+'</div>' : '';
  const weight = data.solcast_weight == null ? '' : text(' · Доля Solcast в базовом прогнозе ',' · Base Solcast share ')+
    displayNumber(100*data.solcast_weight,0)+'%';
  const models = {base:data.weather_model ? text('погодная модель','weather model') : text('базовая модель','base model'),
    mppt:text('по MPPT','per MPPT'),mix:text('смесь','blend'),adaptive:text('смесь с коррекцией','corrected blend')};
  const decision = (hours,pick) => '<div class="sub">'+hours+text(' ч · ',' h · ')+models[pick.model]+
    text(' · проверено часов ',' · hours checked ')+displayNumber(pick.hours,0)+'</div>';
  const mpptLine = !Object.hasOwn(data,'mppt') ? '' : '<div class="sub">'+
    (data.mppt == null ? text('MPPT · прогноз пока недоступен','MPPT · forecast unavailable') :
      text('Сумма MPPT · ','MPPT sum · ')+displayNumber(data.mppt,2)+unit+
      text(' · часов для сравнения (1–4 / 5–24 ч) · ',' · matched hours (1–4 / 5–24 h) · ')+
      displayNumber(data.selection.near.mppt_hours,0)+' / '+displayNumber(data.selection.ahead.mppt_hours,0))+'</div>';
  const band = (hours,key) => {
    const v = data.v3[key];
    const inputs = {mppt:'MPPT',weather:text('Погода','Weather'),solcast:'Solcast'};
    const mix = v.hybrid;
    const score = mix || v;
    const active = score.active;
    const state = active ? text('В плане','In use')+' · '+active+'/'+(key==='near'?4:20)+text(' ч',' h') :
      v.cold ? text('В плане P50 + ECMWF','Using P50 + ECMWF')+' · '+v.cold+'/20'+text(' ч',' h') :
      v.active ? text('В плане V3','Using V3') :
      (v.hours < 100 || v.days < 21 ? text('Сбор данных','Learning') : text('Резервная модель','Fallback'));
    const detail = mix && active ? 'V3 '+displayNumber(100*(1-mix.weight),0)+'% · ECMWF '+
      displayNumber(100*mix.weight,0)+'%' : mix && v.active ? text('Нет прогноза ECMWF','ECMWF unavailable') :
      v.active ? ['P50',text('излучение','irradiance'),...v.inputs.map(k=>inputs[k])].join(' + ') :
      v.days+text(' из 21 дн. · ',' of 21 days · ')+v.hours+text(' из 100 ч',' of 100 h');
    const unitW = text(' Вт',' W');
    const error = score.compared ?
      '<b>'+(mix?'V3 + ECMWF':'V3')+' · '+score.used+unitW+'</b> / '+
      (mix?'V3 · '+mix.v3:text('Прежняя · ','Previous · ')+v.previous)+unitW+
      '<div class="sub">'+text('Средняя абсолютная ошибка за ','Mean absolute error over ')+
      score.compared+text(' общих дневных часов',' matched daylight hours')+'</div>' :
      '<div class="sub">'+text('Ждём замеров для сравнения','Awaiting actuals for comparison')+'</div>';
    return '<div><b>'+hours+text(' ч · ',' h · ')+state+'</b><div class="sub">'+detail+'</div>'+error+'</div>';
  };
  const auto = data.v3 ? '<h4>Ensemble V3'+(data.v3.near.hybrid?' + ECMWF':'')+
    '</h4><div class="v3-bands">'+band('1–4','near')+band('5–24','ahead')+'</div>' :
    data.selection ? decision('1–4',data.selection.near)+decision('5–24',data.selection.ahead) : '';
  const upper = data.upper;
  const coverage = upper && upper.hours ? '<div class="sub">'+text('Выше P90 · ','Above P90 · ')+
    displayNumber(upper.exceeded,0)+text(' из ',' of ')+displayNumber(upper.hours,0)+
    text(' ч · прогноз на 5–24 ч',' h · 5–24 h ahead')+
    (upper.active ? text(' · поправка до +',' · adjustment up to +')+
      displayNumber(upper.shift_kw,2)+text(' кВт',' kW') : '')+'</div>' : '';
  root.innerHTML = '<div class="source-head"><h3>'+text('Прогнозы на ближайшие 24 часа','Next 24 hours')+
    '</h3><b style="color:'+color+'">'+text('Согласие · ','Agreement · ')+levels[data.agreement]+'</b></div>'+
    '<div class="sub">'+text('По плану · ','Plan · ')+displayNumber(data.plan,2)+unit+weight+'</div>'+
    '<div class="source-bars">'+values.map(([key,v])=>'<div>'+labels[key]+'<b>'+displayNumber(v,2)+
    text(' кВт·ч',' kWh')+'</b><i style="--fill:'+100*v/max+'%;--bar:'+
    (key==='physical'?themeColor('source-model'):key==='solcast'?themeColor('source-api'):themeColor('source-weather'))+'"></i></div>').join('')+
    '</div>'+dailyPvAccuracy(data.daily)+coverage+auto+experiment+mpptLine+'<div class="sub">'+hint+'</div>';
}

function dailyPvAccuracy(d) {
  if (!d || !d.window) return '';
  const t = copyFor;
  const unit = t(' кВт·ч',' kWh');
  const num = v => displayNumber(v,2);
  const bias = d.bias_pct;
  const title = Number.isFinite(bias) ?
    (bias<0 ? t('Занижение ','Underforecast ') : bias>0 ? t('Завышение +','Overforecast +') :
      t('Отклонение ','Bias '))+displayNumber(bias,1)+'%' : t('Недостаточно данных','Not enough data');
  const count = displayNumber(d.days,0)+t(' из ',' of ')+displayNumber(d.window,0);
  const error = Number.isFinite(d.mae_kwh) ?
    '<br>'+t('Средняя абсолютная ошибка за день ','Daily mean absolute error ')+num(d.mae_kwh)+unit : '';
  const limited = d.limited_days ? '<div><b>'+t('Возможное ограничение · ','Possible curtailment · ')+
    displayNumber(d.limited_days,0)+t(' дн.',' days')+'</b><div class="sub">'+
    t('За часы ограничения прогноз занижен минимум на ','Underforecast during affected hours at least ')+
    num(d.limited_min_kwh)+unit+'<br>'+t('За эти дни в целом минимум ','Across affected daily totals at least ')+
    num(d.limited_day_min_kwh)+unit+'</div></div>' : '';
  const trial = d.shadow_days ? '<div><b>'+t('Проверка поправки · не влияет на план','Trial only · no effect on plan')+
    '</b><div class="sub">'+t('Средняя абсолютная ошибка за одинаковые дни · ','Mean absolute error on matched days · ')+
    displayNumber(d.shadow_days,0)+'<br>'+num(d.paired_mae_kwh)+' → '+num(d.shadow_mae_kwh)+unit+'</div></div>' : '';
  return '<h4>'+t('Прогноз до восхода','Pre-sunrise forecast')+'</h4><div class="v3-bands"><div><b>'+
    title+'</b><div class="sub">'+t('Полных дней без ограничений · ','Complete unrestricted days · ')+
    count+error+'</div></div>'+limited+trial+'</div>';
}

// Solar coordinates keep a recurring shadow in the same cell across seasons.

// When the summary tiles apply: the plan's first hour and its 24 h window,
// in the site's time zone (the report's issue hour is UTC).
function periodLine(r) {
  const tz = (r.site && r.site.time_zone) || undefined;
  const fmt = (ms, withDate) => new Date(ms).toLocaleString(locale(), Object.assign(
    {timeZone: tz, hour: "2-digit", minute: "2-digit"},
    withDate ? {day: "2-digit", month: "2-digit"} : {}));
  const start = Date.parse(r.issue_utc);
  const hour = start + 3600e3, end = start + 24 * 3600e3;
  // The sun and load tiles count today when its hours are known (PanelState.plan).
  const today = PanelState.plan(r, lastToday).solar.window === "today";
  return t(today ? "period_line_today" : "period_line", {start: fmt(start, true), h0: fmt(start), h1: fmt(hour),
    startD: fmt(start, true), endD: fmt(end, true), day: lastToday ? lastToday.date : ""});
}

const kw = v => v == null ? "—" : fx(v, 2) + " " + t("unit_kw");

function hourHint(h, next) {
  const f = h.day_forecast;
  let txt = h.label + ":00–" + next + ":00 · " + t("hh_forecast") + " " +
    (f ? kw(f.p50) + " (P10 " + fx(f.p10, 2) + " … P90 " + fx(f.p90, 2) + ")" : t("hh_none"));
  if (h.updated_kw != null) txt += " · " + t("hh_forecast_now") + " " + kw(h.updated_kw);
  if (h.actual_kw != null)
    txt += " · " + t("hh_actual") + " " + (h.current ? t("hh_so_far", {v: fx(h.actual_kw, 2)}) + (h.live_kw != null ? t("hh_now", {v: kw(h.live_kw)}) : "") : kw(h.actual_kw)) +
      (h.throttled ? t("hh_throttled") : "");
  if (h.current && h.actual_kw == null && h.live_kw != null) txt += " · " + t("energy_live") + " " + kw(h.live_kw);
  if (h.load_actual_kw != null) txt += " · " + t("ser_load_actual") + " " + kw(h.load_actual_kw);
  if (h.grid_actual_kw != null) txt += " · " + t("hh_grid") + " " + kw(h.grid_actual_kw);
  if (h.grid_plan_kw != null) txt += " · " + t("hh_grid_plan") + " " + kw(h.grid_plan_kw);
  if (h.soc_pct != null) txt += " · " + t("hh_soc") + " " + Math.round(h.soc_pct) + "%";
  if (h.soc_plan_pct != null) txt += " · " + t("hh_soc_plan") + " " + Math.round(h.soc_plan_pct) + "%";
  if (h.solcast_kw != null) txt += " · " + t("hh_solcast") + " " + kw(h.solcast_kw);
  if (h.floor_plan_pct != null) txt += " · " + t("hh_floor") + " " + Math.round(h.floor_plan_pct) + "%";
  if (h.cheap) txt += " · " + t("hh_cheap");
  if (h.outage) {
    const clock = s => new Date((Number(h.label)*3600 + Math.floor(s))*1000).toISOString().slice(11,19);
    txt += " · " + t("hh_outage") + " " + (h.outage_seconds || [])
      .map(([a,b]) => clock(a) + "–" + clock(b)).join(", ");
  }
  return txt;
}

// Charts: Apache ECharts (bundled under vendor/, Apache-2.0).
const EC = {solarActual:themeColor('actual-solar'),socActual:themeColor('actual-soc'),
  socPlan:themeColor('planned-soc'),night:themeColor('night'),planCharge:themeColor('plan-charge'),
  predicted:themeColor('sun-predicted'),socStart:themeColor('soc-start'),socEnd:themeColor('soc-end'),
  socArea:themeColor('soc-area'),ink: themeColor('muted'), grid: themeColor('border'), text: themeColor('text'), surface: themeColor('card'),
  forecast: themeColor('sun'), band: themeColor('forecast-band'), actual: themeColor('good'), soc: themeColor('accent'),
  gridLine: themeColor('grid-in')};
const TOOLTIP = {backgroundColor: themeColor('tooltip'), borderColor: themeColor('tooltip-border'), confine: true,
  textStyle: {color: EC.text, fontSize: 13}, extraCssText: "border-radius:8px;max-width:min(320px,calc(100vw - 75px));white-space:normal"};

function chartOf(id) {
  const el = document.getElementById(id);
  let chart = echarts.getInstanceByDom(el);
  if (!chart) {
    chart = echarts.init(el, null, {renderer: "canvas"});
    chart.on("legendselectchanged", event => legendChanged(id, event));
  }
  return chart;
}

// Saved per chart kind under a language-independent series key ("ser_x" → "x").
const chartKind = id => id.startsWith("daychart") ? "day" : id;
function seriesKey(name) {
  for (const lang of ["ru", "en"])
    for (const key in I18N[lang]) if (key.startsWith("ser_") && I18N[lang][key] === name) return key.slice(4);
  return null;
}
function legendChanged(id, event) {
  const kind = chartKind(id), key = seriesKey(event.name);
  if (!key) return;
  if (kind === "day") {
    for (const button of document.querySelectorAll("#day-layers button"))
      button.setAttribute("aria-pressed", String(event.selected[button.textContent] !== false));
  }
  const hidden = new Set(HIDDEN[kind] || []);
  if (event.selected[event.name]) hidden.delete(key); else hidden.add(key);
  HIDDEN[kind] = [...hidden];
  savePrefs({hidden: HIDDEN});
}


function legendStyle(names, kind) {
  // One row always: on a phone it scrolls instead of wrapping over the plot.
  const hidden = HIDDEN[kind] || [];
  return {type: "scroll", data: names, top: 0, right: 8, itemWidth: 14, itemHeight: 8, itemGap: 14,
    selected: Object.fromEntries(names.map(name => [name, !hidden.includes(seriesKey(name))])),
    pageIconColor: EC.ink, pageTextStyle: {color: EC.ink},
    textStyle: {color: EC.ink, fontSize: 12}, inactiveColor: themeColor('legend-inactive')};
}
function axisX(labels) {
  return {type: "category", data: labels, boundaryGap: true,
    axisLine: {lineStyle: {color: EC.grid}}, axisTick: {show: false}, axisLabel: {color: EC.ink}};
}
function axisY(min, max, unitName) {
  return {type: "value", min, max, splitNumber: 2, name: unitName, nameGap: 8,
    nameTextStyle: {color: EC.ink, align: "right"}, axisLabel: {color: EC.ink},
    splitLine: {lineStyle: {color: EC.grid}}};
}

let HATCH = null;
function hatch() {
  if (HATCH) return HATCH;
  const c = document.createElement("canvas");
  c.width = c.height = 8;
  const g = c.getContext("2d");
  g.strokeStyle = EC.actual; g.lineWidth = 3;
  g.beginPath(); g.moveTo(-2, 10); g.lineTo(10, -2); g.moveTo(-2, 2); g.lineTo(2, -2);
  g.moveTo(6, 10); g.lineTo(10, 6); g.stroke();
  HATCH = {image: c, repeat: "repeat"};
  return HATCH;
}

// A bar from lo to hi (kW) on hour column i, rounded data end; shift moves
// it off the column's centre (share of the column width), so two bars of one
// hour stand side by side instead of one hiding the other.
function columnBar(widthShare, styleOf, shift = 0) {
  return (params, api) => {
    const i = api.value(0), lo = api.value(1), hi = api.value(2);
    const width = api.size([1, 0])[0] * widthShare;
    const top = api.coord([i, hi]), bottom = api.coord([i, lo]);
    return {type: "rect", shape: {x: top[0] - width / 2 + api.size([1, 0])[0] * shift, y: top[1], width,
      height: Math.max(0, bottom[1] - top[1]), r: lo === 0 ? [4, 4, 0, 0] : 3},
      style: styleOf(params.dataIndex, api)};
  };
}

// Contiguous runs of hours with a flag -> markArea [from, to] pairs on a
// category axis (half-step padding covers the full first and last hour).
function hourBands(hours, flag) {
  const data = [];
  let start = -1;
  hours.forEach((h, i) => {
    const on = !!h[flag];
    if (on && start < 0) start = i;
    if ((!on || i === hours.length - 1) && start >= 0) {
      data.push([{xAxis: start - 0.5}, {xAxis: (on ? i : i - 1) + 0.5}]);
      start = -1;
    }
  });
  return data;
}

function dayOption(day, nowFraction, narrow, expanded = false, height = 385) {
  const labels = day.hours.map(h => h.label + ":00");
  const now = day.hours.findIndex(h => h.current);
  const f = day.hours.map((h, i) => h.day_forecast ? [i, h.day_forecast.p10, h.day_forecast.p90, h.day_forecast.p50] : null)
    .filter(Boolean);
  const actual = day.hours.map((h, i) => {
    const value = h.current ? h.live_kw : h.actual_kw;
    return value == null ? null : [i, 0, value, h.throttled ? 1 : 0, h.current ? 1 : 0];
  })
    .filter(Boolean);
  const cheapBands = hourBands(day.hours, "cheap");
  // Category axes round fractional ticks. Position intervals inside the
  // hour's pixel width so a restoration stays visible at any zoom level.
  const outages = day.hours.flatMap((h, i) =>
    (h.outage_seconds || (h.outage ? [[0,3600]] : [])).map(([a,b]) => [i,a,b]));
  const outageLayer = grid => ({
    type: "custom", silent: true, clip: true, z: 0, animation: false,
    xAxisIndex: grid, yAxisIndex: grid, tooltip: {show: false},
    encode: {x: 0, y: -1}, data: outages,
    renderItem: (params, api) => {
      const unit = api.size([1,0])[0] / 3600;
      const end = api.coord([api.value(0),0])[0] + (api.value(2) - 1800) * unit;
      const width = Math.max(1, (api.value(2) - api.value(1)) * unit);
      return {type: "rect", shape: {x: end - width, y: params.coordSys.y,
        width, height: params.coordSys.height}, style: {fill: themeColor('danger-fill')}};
    },
  });
  const bandArea = {silent: true, animation: false, data: [
    ...cheapBands.map(pair => [Object.assign({itemStyle: {color: themeColor('cheap-band')}}, pair[0]), pair[1]]),
  ]};
  const nowLine = now < 0 ? undefined : {silent: true, symbol: "none", animation: false,
    lineStyle: {color: EC.text, type: "dotted", opacity: .7},
    label: {formatter: t("mark_now"), color: EC.text, position: "end"},
    data: [{xAxis: now + nowFraction - 0.5}]};
  const xAxis = (grid, show) => Object.assign(axisX(labels), {gridIndex: grid,
    axisLabel: {show, color: EC.ink, interval: narrow ? 5 : 2}});
  const legend = [t("ser_forecast"), t("ser_band"), t("ser_actual"),
    t("ser_load_actual"), t("ser_load_forecast"), t("ser_grid_actual"), t("ser_grid_plan"),
    t("ser_soc_actual"), t("ser_soc_plan"), t("ser_floor_plan")];
  const solcast = day.hours.some(h => h.solcast_kw != null);
  if (solcast) legend.splice(3, 0, t("ser_solcast"));
  const updated = day.hours.some(h => h.updated_kw != null);
  if (updated) legend.splice(1, 0, t("ser_forecast_now"));
  return {
    animationDurationUpdate: expanded ? 0 : 600,
    axisPointer: {link: [{xAxisIndex: "all"}], lineStyle: {color: themeColor('crosshair')}},
    legend: {...legendStyle(legend, "day"), show:false},
    tooltip: Object.assign({trigger: "axis", axisPointer: {type: "shadow",
      shadowStyle: {color: themeColor('cursor-fill')}}}, TOOLTIP, {
      formatter: params => {
        const first = params[0];
        const h = day.hours[Array.isArray(first.value) ? first.value[0] : first.dataIndex];
        if (!h) return "";
        const next = String((parseInt(h.label, 10) + 1) % 24).padStart(2, "0");
        return esc(hourHint(h, next)).replace(/ · /g, "<br>");
      }}),
    grid: dayChartGrid(height, narrow, expanded),
    xAxis: [xAxis(0, false), xAxis(1, true)],
    yAxis: [Object.assign(axisY(0, undefined, t("unit_kw")), {gridIndex: 0}),
            Object.assign(axisY(0, 100, "%"), {gridIndex: 1, interval: 50})],
    dataZoom: [{type: "inside", xAxisIndex: [0, 1], filterMode: "none", zoomOnMouseWheel: "ctrl",
      moveOnMouseWheel: false, preventDefaultMouseMove: false, minValueSpan: 4}],
    series: [
      {name: t("ser_band"), type: "custom", clip: true, xAxisIndex: 0, yAxisIndex: 0,
       itemStyle: {color: EC.band}, encode: {x: 0, y: [1, 2]}, data: f,
       renderItem: columnBar(.8, () => ({fill: EC.band})), markArea: bandArea},
      // Forecast on the left half of the hour, actual on the right: both stay
      // readable, and the P10–P90 band behind them is still visible as a halo.
      {name: t("ser_forecast"), type: "custom", clip: true, xAxisIndex: 0, yAxisIndex: 0, itemStyle: {color: EC.forecast},
       encode: {x: 0, y: 2}, data: f.map(v => [v[0], 0, v[3]]),
       renderItem: columnBar(.34, () => ({fill: EC.forecast}), -.18), markLine: nowLine},
      {name: t("ser_actual"), type: "custom", clip: true, xAxisIndex: 0, yAxisIndex: 0, itemStyle: {color: EC.actual},
       encode: {x: 0, y: 2}, data: actual, z: 3,
       renderItem: columnBar(.34, i => ({fill: actual[i][3] ? hatch() : EC.actual,
         opacity: actual[i][4] ? .75 : 1}), .18)},
      ...(updated ? [{name: t("ser_forecast_now"), type: "line", xAxisIndex: 0, yAxisIndex: 0, z: 4,
       showSymbol: false, connectNulls: false, lineStyle: {width: 2, type: "dashed", color: EC.forecast},
       itemStyle: {color: EC.forecast}, data: day.hours.map(h => h.updated_kw)}] : []),
      ...(solcast ? [{name: t("ser_solcast"), type: "line", xAxisIndex: 0, yAxisIndex: 0, z: 4,
       showSymbol: false, connectNulls: false, lineStyle: {width: 2, type: "dashed", color: themeColor('source-solcast')},
       itemStyle: {color: themeColor('source-solcast')}, data: day.hours.map(h => h.solcast_kw ?? null)}] : []),
      {name: t("ser_load_actual"), type: "line", xAxisIndex: 0, yAxisIndex: 0,
       showSymbol: false, connectNulls: false, lineStyle: {width: 2, color: themeColor('night')},
       itemStyle: {color: themeColor('night')}, data: day.hours.map(h => h.load_actual_kw ?? null)},
      {name: t("ser_load_forecast"), type: "line", xAxisIndex: 0, yAxisIndex: 0,
       showSymbol: false, connectNulls: false, lineStyle: {width: 2, type: "dashed", color: themeColor('night')},
       itemStyle: {color: themeColor('night')}, data: day.hours.map(h => h.load_forecast_kw ?? null)},
      {name: t("ser_grid_actual"), type: "line", xAxisIndex: 0, yAxisIndex: 0, smooth: 0.3,
       showSymbol: false, connectNulls: false, lineStyle: {width: 2, color: EC.gridLine},
       itemStyle: {color: EC.gridLine}, data: day.hours.map(h => h.grid_actual_kw)},
      {name: t("ser_grid_plan"), type: "line", xAxisIndex: 0, yAxisIndex: 0, smooth: 0.3,
       showSymbol: false, connectNulls: false,
       lineStyle: {width: 1.5, type: "dashed", color: EC.gridLine},
       itemStyle: {color: EC.gridLine}, data: day.hours.map(h => h.grid_plan_kw)},
      {name: t("ser_soc_actual"), type: "line", xAxisIndex: 1, yAxisIndex: 1, smooth: 0.3,
       showSymbol: false, connectNulls: false, lineStyle: {width: 2, color: EC.soc},
       itemStyle: {color: EC.soc}, data: day.hours.map(h => h.soc_pct),
       areaStyle: {color: themeColor('soc-band')},
       markPoint: now < 0 || day.hours[now].soc_pct == null ? undefined : {symbol: "circle",
         symbolSize: 10, itemStyle: {color: EC.soc, borderColor: EC.surface, borderWidth: 2},
         label: {show: false}, data: [{coord: [now, day.hours[now].soc_pct]}]},
       markLine: nowLine && Object.assign({}, nowLine, {label: {show: false}}),
       markArea: Object.assign({}, bandArea)},
      {name: t("ser_soc_plan"), type: "line", xAxisIndex: 1, yAxisIndex: 1, smooth: 0.3,
       showSymbol: false, lineStyle: {width: 2, type: "dashed", color: EC.soc},
       itemStyle: {color: EC.soc}, data: day.hours.map(h => h.soc_plan_pct)},
      {name: t("ser_floor_plan"), type: "line", xAxisIndex: 1, yAxisIndex: 1, step: "middle",
       showSymbol: false, lineStyle: {width: 1.5, type: "dashed", color: EC.ink},
       itemStyle: {color: EC.ink}, data: day.hours.map(h => h.floor_plan_pct)},
      outageLayer(0), outageLayer(1),
    ],
  };
}

// The day of an api/day_charts answer with the moment its figures were read.

export { EC, TOOLTIP, axisX, axisY, chartFade, chartOf, clockAt, dayOption, drawHourAxis, legendStyle, periodLine, positionHours, renderPvSources, renderSunStory };
