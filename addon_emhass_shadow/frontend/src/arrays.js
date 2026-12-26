import PanelState from './panel_state.cjs'
import {copyFor, locale, t} from './messages'
import {esc} from './format'
import {EC, TOOLTIP, chartOf} from './chart'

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

function labelTableCells(table) {
  const titles = [...table.tHead.rows[0].cells].map(cell=>cell.textContent);
  for (const cell of table.querySelectorAll('td')) cell.dataset.label = titles[cell.cellIndex];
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

function clearYield() { yieldData = null; yieldRequest++; yieldLoading = false; }
function translateYield() { if (yieldData) renderArrayEnergy(); }
export { selectYieldRange, setYieldMode, loadArrayEnergy, clearYield, translateYield };
