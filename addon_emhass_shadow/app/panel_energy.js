/* One calendar selection and one set of measured rows for all history views. */
const EnergyStats = (() => {
  const el = id => document.getElementById('stats-'+id);
  const fields = ['import','export','home','solar','charge','discharge'];
  const ports = {import:'grid',export:'grid',home:'home',solar:'solar',charge:'battery',discharge:'battery'};
  const palette = read => ({
    import:read('grid-in'), export:read('grid-out'), home:read('consumption'), solar:read('sun'),
    charge:read('night'), discharge:read('night')
  });
  let colors;
  const direction = k => ({import:'↗ ',export:'↙ '})[k] || '';
  const tr = copyFor;
  const name = key => t(({home:'th_consumption',solar:'total_solar',import:'total_import',
    export:'total_export',charge:'th_batt_charge',discharge:'th_batt_discharge'})[key]);
  const fmt = (v,d=2) => Number.isFinite(v) ? displayNumber(v,d) : '—';
  const day = (iso,year=false) => new Date(iso.slice(0,10)+'T00:00Z').toLocaleDateString(locale(),
    {timeZone:'UTC',day:'numeric',month:'short',year:year?'numeric':undefined});
  const range = (a,b) => a === b ? day(a,true) : day(a,a.slice(0,4)!==b.slice(0,4))+' – '+day(b,true);
  const clock = iso => iso.slice(11,16);
  const dateAt = (iso,n) => new Date(Date.parse(iso.slice(0,10))+n*86400000).toISOString().slice(0,10);
  const coverage = (row,k) => row.coverage?.[k] ?? row[ports[k]+'_s'] ?? 0;
  const complete = (row,k) => Number.isFinite(row[k]) && coverage(row,k) >= row.seconds-0.001;
  const estimated = (row,k) => row.estimated?.includes(k);
  const precision = v => v>0 && v<0.1 ? 4 : 2;
  const value = (row,k) => (row[k] == null ? '' : !complete(row,k) ? '* ' : estimated(row,k) ? '≈ ' : '')+fmt(row[k],precision(row[k]));
  let data=null, period='week', anchor='', end='', view='charts', request=null, updated=0;

  function labels(rows) {
    if (!rows[0]?.start.includes('T')) {
      const years=rows[0]?.start.slice(0,4)!==rows.at(-1)?.start.slice(0,4);
      return rows.map(r=>day(r.start,years));
    }
    const times = rows.map(r=>clock(r.start));
    return times.map((s,i)=>times.indexOf(s)===times.lastIndexOf(s) ? s : s+' '+rows[i].start.slice(-6));
  }

  function change(row,old,k) {
    if (!complete(row,k) || !complete(old,k) || !old[k] || estimated(row,k) || estimated(old,k)) return null;
    return (row[k]/old[k]-1)*100;
  }

  function series(rows,k) {
    return rows.map(r=>r[k]==null ? null : k==='export' && r[k] ? -r[k] : r[k]);
  }

  function csv(rows) {
    const number = v => v==null ? '' : v.toFixed(precision(v)).replace('.',tr(',','.'));
    return [[tr('Начало','Start'),...fields.map(k=>name(k)+' ('+t('unit_kwh')+')'),
      ...['seconds','grid_s','home_s','solar_s','battery_s','estimated'],
      ...fields.map(k=>k+'_meter_s'),...fields.map(k=>k+'_coverage_s')],
    ...rows.map(r=>[r.start,...fields.map(k=>number(r[k])),r.seconds,r.grid_s,r.home_s,r.solar_s,r.battery_s,
      (r.estimated||[]).join(','),...fields.map(k=>r.meter_s?.[k]||0),...fields.map(k=>coverage(r,k))])].map(r=>r.join(';')).join('\r\n');
  }

  function download() {
    const url=URL.createObjectURL(new Blob(['\ufeff'+csv(data.rows)],{type:'text/csv;charset=utf-8'}));
    const link=document.createElement('a');
    link.href=url;
    link.download='solar-'+data.first+'_'+data.last+'.csv';
    link.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }

  function controls() {
    el('title').textContent=tr('Энергия','Energy');
    const buttons = (id,items,selected,action) => {
      el(id).innerHTML=Object.entries(items).map(([k,text])=>
        '<button type="button" aria-pressed="'+(selected===k)+'" data-key="'+k+'">'+text+'</button>').join('');
      el(id).onclick=e=>{ if(e.target.dataset.key) action(e.target.dataset.key); };
    };
    buttons('period',{day:tr('День','Day'),week:tr('Неделя','Week'),month:tr('Месяц','Month'),
      custom:tr('Период','Custom')},period,k=>{
      if (k==='custom') {
        anchor=data?.first||anchor;
        end=data?.last||end;
        period=k;
        if(!request) { controls(); return; }
      } else if(period==='custom') anchor=end;
      period=k;
      load(true);
    });
    buttons('views',{charts:tr('Графики','Charts'),balance:tr('Баланс','Balance')},
      view,k=>{ view=k; render(); });
    if(!data) { el('period').querySelector('[data-key=custom]').disabled=true; return; }
    const input = (id,val,label)=>'<input type="date" id="stats-'+id+'" aria-label="'+label+
      '" max="'+data.today+'" value="'+val+'" required>';
    if(period==='custom') {
      el('dates').innerHTML='<label>'+tr('С','From')+' '+input('from',anchor,tr('С','From'))+'</label>'+
        '<label>'+tr('По','To')+' '+input('to',end,tr('По','To'))+'</label>'+
        '<button id="stats-apply">'+tr('Показать','Apply')+'</button>';
      el('apply').onclick=()=>{
        const a=el('from'), b=el('to');
        b.min=a.value;
        if(!a.reportValidity() || !b.reportValidity()) return;
        anchor=a.value; end=b.value; load(true);
      };
    } else {
      el('dates').innerHTML='<button id="stats-back" aria-label="'+tr('Назад','Previous')+'">‹</button>'+
        input('date',anchor||data.today,tr('Выбрать дату','Choose date'))+
        '<button id="stats-next" aria-label="'+tr('Вперёд','Next')+'" '+(data.next?'':'disabled')+'>›</button>'+
        '<button id="stats-today">'+t('array_today')+'</button>';
      el('date').onchange=e=>{if(e.target.reportValidity()){anchor=e.target.value;load(true);}};
      el('back').onclick=()=>{anchor=data.back;load(true);};
      el('next').onclick=()=>{anchor=data.next;load(true);};
      el('today').onclick=()=>{anchor='';load(true);};
    }
  }

  function inspect(i) {
    if(data.first===data.last || !data.rows[i]) return;
    anchor=data.rows[i].start.slice(0,10);
    period='day'; view='charts';
    load(true);
  }

  function tickStep(count,width) {
    const slots=Math.max(2,Math.floor((width-60)/45));
    return [1,2,3,6,12,24,36,48,72,96,144].find(n=>n*slots>=count) || 144;
  }

  let chartClick;
  function plot(rows) {
    const chart=chartOf('stats-chart'), axis=labels(rows), hourly=data.first===data.last;
    const titles=[tr('Дом и солнце','Home and solar'),tr('Обмен с сетью','Grid exchange')];
    const narrow=()=>el('chart').clientWidth<600;
    const gradient = color => new echarts.graphic.LinearGradient(0,0,0,1,[
      {offset:0,color:color+'50'}, {offset:1,color:color+'02'}
    ]);
    chart.setOption({
      animation:!window.matchMedia('(prefers-reduced-motion: reduce)').matches,
      animationDuration:380, animationDurationUpdate:260, animationEasing:'cubicOut',
      title:titles.map((text,i)=>({text:text+', '+t('unit_kwh'),top:i*220,left:0,textStyle:{color:EC.text,fontSize:14}})),
      legend:[0,1].map(i=>({top:i*220+24,left:0,textStyle:{color:EC.ink},itemHeight:9,itemWidth:16,
        formatter:text=>text===name('import')?'↗ '+text:text===name('export')?'↙ '+text:text,
        data:(i?fields.slice(0,2):fields.slice(2,4)).map(name)})),
      grid:[0,1].map(i=>({left:47,right:12,top:i*220+58,height:130})),
      axisPointer:{link:[{xAxisIndex:'all'}],type:'shadow',shadowStyle:{color:'rgba(147,207,255,.08)'}},
      tooltip:{...TOOLTIP,trigger:'axis',formatter:params=>{
        const i=params[0]?.dataIndex;
        if(!rows[i]) return '';
        return ['<b>'+esc(axis[i])+'</b>',...fields.slice(0,4).map(k=>'<span style="color:'+colors[k]+
          '">'+name(k)+'</span> <b>'+value(rows[i],k)+'</b> '+t('unit_kwh')),
          hourly?'':narrow()?tr('Ещё раз — открыть день','Tap again to open day'):tr('Нажмите, чтобы открыть день','Click to view day')].join('<br>');
      }},
      xAxis:[0,1].map(gridIndex=>({type:'category',gridIndex,data:axis,axisLabel:{color:EC.ink,hideOverlap:true,
        interval:rows===data.chart_rows ? i=>i%tickStep(rows.length,chart.getWidth())===0 : 'auto'},
        axisLine:{onZero:gridIndex===1,lineStyle:{color:gridIndex===1?'#7c889b':EC.grid}},
        axisTick:{show:false}})),
      yAxis:[0,1].map(gridIndex=>({type:'value',gridIndex,splitNumber:4,axisLabel:{color:EC.ink},
        splitLine:{lineStyle:{color:EC.grid}}})),
      series:['home','solar','import','export'].map((k,i)=>({
        type:i<2?'line':'bar',name:name(k),data:series(rows,k),xAxisIndex:i>>1,yAxisIndex:i>>1,
        itemStyle:{color:colors[k],borderRadius:k==='export'?[0,0,4,4]:[4,4,0,0]},
        emphasis:{scale:1.5},symbol:'circle',symbolSize:7,showSymbol:rows.length<12,
        ...(i<2?{lineStyle:{width:2.5},areaStyle:{color:gradient(colors[k])}}:{stack:'grid',barMaxWidth:54})
      }))
    },true);
    chart.resize();
    const zr=chart.getZr();
    if(chartClick) zr.off('click',chartClick);
    let selected=null;
    chartClick=event=>{
      const point=[event.offsetX,event.offsetY];
      if(!chart.containPixel({gridIndex:0},point) && !chart.containPixel({gridIndex:1},point)) return;
      const index=chart.convertFromPixel({xAxisIndex:0},point[0]);
      if(!rows[index]) return;
      if(!hourly && (!narrow() || selected===index)) {
        inspect(index);
        return;
      }
      selected=index;
      chart.dispatchAction({type:'showTip',x:point[0],y:point[1]});
    };
    zr.on('click',chartClick);
  }

  function balanceHTML(r,colors) {
    const left=['solar','import','discharge'], right=['home','export','charge'];
    const side=keys=>'<div>'+keys.map(k=>'<span data-port="'+k+'" style="color:'+colors[k]+'">'+name(k)+'<b>'+value(r,k)+'</b></span>').join('')+'</div>';
    const sum=keys=>keys.reduce((v,k)=>v+(r[k]||0),0);
    const input=sum(left),output=sum(right),scale=Math.max(input,output);
    const valid=fields.every(k=>complete(r,k) && !estimated(r,k));
    let ribbons='';
    if(scale>0) [left,right].forEach((keys,i)=>{
      let y=150-70*sum(keys)/scale;
      for(const [n,k] of keys.entries()) {
        if(!(r[k]>0)) continue;
        const h=140*r[k]/scale,a=67+83*n-h/2;
        const outline=h<2 ? ' stroke="'+colors[k]+'" stroke-width="1.5" vector-effect="non-scaling-stroke"' : '';
        ribbons+='<g data-port="'+k+'" '+(i?'transform="translate(500 0) scale(-1 1)"':'')+' fill="'+colors[k]+'">'+
          '<path opacity=".68"'+outline+' d="M6 '+a+'C120 '+a+' 130 '+y+' 246 '+y+'v'+h+'C130 '+(y+h)+' 120 '+(a+h)+' 6 '+(a+h)+'Z"/>'+
          '<rect y="'+a+'" width="6" height="'+h+'"/></g>';
        y+=h;
      }
    });
    const note = !fields.some(k=>Number.isFinite(r[k])) ?
      tr('Нет показаний за выбранный период.','No readings for this period.') :
      tr('Показаны доступные потоки. Для расчёта разницы нужны полные данные без оценок.',
        'Available flows are shown. The difference requires complete readings without estimates.');
    return '<div class="daily-head"><b>'+tr('Поступило','In')+'</b>'+t('unit_kwh')+'<b>'+tr('Ушло','Out')+'</b></div>'+
      '<div class="streams">'+side(left)+'<svg aria-hidden="true" viewBox="0 0 500 300" preserveAspectRatio="none">'+
      ribbons+'</svg>'+side(right)+'</div><p class="sub">'+(valid?
        tr('Разница между входом и выходом','Input minus output')+' '+fmt(input-output)+' '+t('unit_kwh')+
        tr('. Включает потери и расхождения замеров.','. Includes losses and measurement differences.'):
        note)+'</p>';
  }

  function balance(r) {
    el('detail').innerHTML=balanceHTML(r,colors);
    const streams=el('detail').querySelector('.streams');
    const highlight=key=>streams.querySelectorAll('[data-port]').forEach(node=>{
      node.classList.toggle('faded',!!key && node.dataset.port!==key);
    });
    streams.onpointerover=e=>highlight(e.target.closest('[data-port]')?.dataset.port);
    streams.onpointerleave=()=>highlight(null);
  }

  function render() {
    controls();
    if (!data || request) return;
    const theme=getComputedStyle(document.documentElement);
    colors=palette(key=>theme.getPropertyValue('--'+key).trim());
    const r=data.totals, old=data.previous, unit=t('unit_kwh');
    const running=data.last===data.today;
    const priorLast=clock(data.prior_until)==='00:00' && data.prior_until.slice(17,19)==='00' ?
      dateAt(data.prior_until,-1) : data.prior_until.slice(0,10);
    const until=running?' · '+tr('до ','until ')+clock(data.until):'';
    const missing=fields.some(k=>!complete(r,k));
    const step=view==='charts' && data.first===data.last ? (data.chart_rows?.length ?
      tr(' · график по мощности за 5 мин',' · 5 min chart from power'):tr(' · по часам',' · hourly')) : '';
    const metered = k=>r.meter_s?.[k] || 0;
    const source=fields.every(k=>metered(k)>0 && metered(k)>=r.seconds-0.001) ?
      tr('Счётчики Deye','Deye meters') : fields.some(k=>metered(k)>0) ?
      tr('Deye и расчёт по мощности','Deye and power readings') : tr('По мощности','Power readings');
    el('status').textContent=range(data.first,data.last)+until+' · '+data.zone+step+' · '+source+
      (missing?tr(' · * Неполные данные. Прочерк означает отсутствие замеров.',' · * Partial data. A dash means no readings.'):'')+
      (r.estimated.length?tr(' · ≈ Оценка по часовым средним.',' · ≈ Estimated from hourly means.'):'')+
      (data.recorder_error?tr(' · Recorder недоступен.',' · Recorder unavailable.'):'');
    el('totals').innerHTML=fields.slice(0,4).map(k=>{
      const delta=data.comparable?change(r,old,k):null;
      const below=!complete(r,k)?tr('Замеры ','Coverage ')+fmt(coverage(r,k)/3600,2)+' / '+fmt(r.seconds/3600,2)+' '+t('hours_unit'):
        delta==null?tr('Было ','Previously ')+value(old,k):((delta>0?'+':'')+fmt(delta,1)+'%');
      return '<div style="--tone:'+colors[k]+'"><span>'+direction(k)+name(k)+'</span><b>'+value(r,k)+'</b> <small>'+unit+'</small><br><small>'+below+'</small></div>';
    }).join('');
    el('views').insertAdjacentHTML('beforeend','<button type="button" id="stats-download">'+
      tr('Скачать CSV','Download CSV')+'</button><small>'+tr('Сравнение с периодом ','Compared with ')+
      range(data.back,priorLast)+(running && data.comparable?' · '+clock(data.prior_until):'')+'</small>');
    el('download').onclick=download;
    const net=r.import-r.export;
    const loadMark=estimated(r,'home')?'≈ ':!complete(r,'home') && r.home!=null?'* ':'';
    el('summary').innerHTML='<span>'+tr('Средняя нагрузка','Average load')+' <b>'+loadMark+fmt(data.average)+' '+t('unit_kw')+'</b></span>'+
      '<span>'+tr('Макс. за полный час','Highest hourly mean')+' <b>'+(data.peak?loadMark+fmt(data.peak.kw)+' '+t('unit_kw')+
        ' · '+day(data.peak.start)+' '+clock(data.peak.start):'—')+'</b></span>'+
      '<span>'+tr('Из сети минус отдача','Net import')+' <b>'+(complete(r,'import') && complete(r,'export')?fmt(net)+' '+unit:'—')+'</b></span>';
    el('help').textContent=tr('Как рассчитаны показатели','How totals are calculated');
    el('method').innerHTML=tr(
      'За сегодня используем суточные счётчики Deye. Для других периодов берём изменения накопительных счётчиков. Если показания недоступны, рассчитываем энергию по мощности отдельно для каждого направления. Пятиминутный график показывает расчёт по мощности, поэтому сумма точек может отличаться от показаний счётчика.',
      'Today uses daily Deye counters. Other periods use changes in lifetime counters. Missing readings are calculated from power for each direction. Five-minute charts use power readings and can differ from meter totals.')+
      '<br>'+tr('По счётчикам / всего с данными, ч','Metered / total coverage, h')+'<br>'+
      fields.map(k=>name(k)+' '+fmt(metered(k)/3600,2)+' / '+fmt(coverage(r,k)/3600,2)).join(' · ');
    el('body').hidden=false;
    el('chart').hidden=view!=='charts';
    el('detail').hidden=view==='charts';
    if(view==='charts') plot(data.chart_rows?.length ? data.chart_rows : data.rows);
    else balance(r);
  }

  async function load(force=false) {
    if(!force && (request || (data && Date.now()-updated<60000))) return;
    request?.abort();
    const current=request=new AbortController();
    controls();
    el('status').textContent=force || !data ?
      tr('Загружаем историю и сравнение…','Loading history and comparison…'):
      tr('Обновляем последние показания…','Updating recent readings…');
    if(force || !data) el('body').hidden=true;
    try {
      const query=new URLSearchParams({period,date:anchor,end});
      const response=await fetch('api/energy?'+query,{signal:current.signal,cache:'no-store'});
      if(!response.ok) throw new Error(response.status);
      const result=await response.json();
      if(current!==request) return;
      data=result;
      updated=Date.now();
      request=null;
      render();
    } catch(error) {
      if(current.signal.aborted) return;
      request=null;
      el('status').textContent=tr('Не удалось загрузить статистику. Проверьте даты и подключение.','Unable to load statistics. Check the dates and connection.');
      if(!data) el('dates').innerHTML='';
      updated=0;
    }
  }

  function refresh() {
    if(period==='custom' && el('from') && (el('from').value!==anchor || el('to').value!==end)) return;
    if(!request && (!data || data.last===data.today) && !el('dates').contains(document.activeElement)) load();
  }
  return {palette,value,balanceHTML,load,refresh,render,labels,tickStep,change,series,csv};
})();
