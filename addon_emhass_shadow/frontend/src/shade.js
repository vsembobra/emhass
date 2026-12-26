import PanelState from './panel_state.cjs'
import {copyFor} from './messages'
import {esc} from './format'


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

function clearShade() { shadeData = null; shadeUntil = 0; shadeRequest++; }
function translateShade() { if (shadeData) renderShadeMap(shadeData); }
export { loadShadeMap, clearShade, translateShade };
