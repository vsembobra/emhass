/* One calendar selection and one set of measured rows for all history views. */
const EnergyStats = (() => {
  const el = id => document.getElementById('stats-'+id);
  const fields = ['import','export','home','solar','charge','discharge'];
  const ports = {import:'grid',export:'grid',home:'home',solar:'solar',charge:'battery',discharge:'battery'};
  const palette = read => ({
    import:read('grid-in'), export:read('grid-out'), home:read('consumption'), solar:read('sun'),
    charge:read('night'), discharge:read('night')
  });
  const ocean = {import:'#05aeff',export:'#bf89ff',home:'#27e4ac',solar:'#ffd03e',
    charge:'#ff7998',discharge:'#ffa574',gap:'#98a4ba'};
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
  let displayed, combined=true;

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

  function series(rows,k,stacked=false) {
    const negative=stacked ? outgoing.includes(k) : k==='export';
    return rows.map(r=>r[k]==null ? null : negative && r[k] ? -r[k] : r[k]);
  }

  // Keep the actual bar heights. A dot makes sub-pixel exports discoverable.
  function exportMarkers(rows) {
    const scale=rows.reduce((max,r)=>Math.max(max,r.import||0,r.export||0),0);
    return rows.flatMap((r,i)=>r.export>0 && r.export<scale*.025 ? [{coord:[i,-r.export]}] : []);
  }

  function controls(refreshViews=false) {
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
    if(!data || refreshViews) buttons('views',{charts:tr('Графики','Charts'),balance:tr('Баланс','Balance')},
      view,k=>{ view=k; render(); });
    if(refreshViews && view==='charts') buttons('mode',{combined:tr('Сводно','Combined'),split:tr('Раздельно','Separate')},
      combined?'combined':'split',k=>{
        combined=k==='combined';
        render();
        el('mode').querySelector('[aria-pressed=true]').focus({preventScroll:true});
      });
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

  function sharesHTML(r,routes) {
    if(!routes || fields.some(k=>!complete(r,k) || estimated(r,k))) {
      return '<p class="sub">'+tr('Для расчёта долей нужны полные почасовые данные по всем потокам.',
        'Complete hourly readings for all flows are needed to estimate shares.')+'</p>';
    }
    const percent=share=>share>0 && share<.1 ? '&lt;'+fmt(.1,1)+'%' :
      share>99.95 && share<100-1e-9 ? '&gt;'+fmt(99.9,1)+'%' : fmt(share,1)+'%';
    function ring(key,title,parts,gap) {
      const total=r[key], unit=t('unit_kwh');
      if(gap>1e-9) parts.push(['gap',tr('Разница','Difference'),gap]);
      const local=parts[0][2]+parts[1][2];
      const caption=key==='home' ? tr('Солнце и АКБ','Solar + battery') : tr('Дом и АКБ','Home + battery');
      let offset=0, arcs='', gradients='';
      const lines=parts.map(([tone,label,amount])=>{
        const share=total ? amount/total*100 : 0;
        const route=tone==='solar' || tone==='home' ? 'direct' : key+'-'+tone;
        if(share>0) {
          const space=share>=100-1e-9 ? 0 : Math.min(.55,share*.12);
          const id='share-'+key+'-'+tone;
          gradients+='<linearGradient id="'+id+'" x2="1" y2="1">'+
            '<stop stop-color="'+ocean[tone]+'"/><stop offset="1" stop-color="'+ocean[tone]+'" stop-opacity=".68"/></linearGradient>';
          arcs+='<circle data-route="'+route+'" cx="60" cy="60" r="51" pathLength="100" stroke="url(#'+id+')"'+
            ' style="color:'+ocean[tone]+'" stroke-dasharray="'+(share-space)+' 100" stroke-dashoffset="'+(-offset-space/2)+'"/>';
          offset+=share;
        }
        return '<button type="button" class="share-line" data-route="'+route+'" aria-pressed="false"'+
          (amount ? '' : ' disabled')+' style="--tone:'+
          ocean[tone]+';--share:'+share+'%"><span>'+label+'</span><b>'+fmt(amount,precision(amount))+
          ' <small>'+unit+'</small></b><strong>'+percent(share)+'</strong></button>';
      }).join('');
      const icon=key==='home' ? '<path d="M2 11 12 3l10 8M5 9v12h5v-7h4v7h5V9"/>' :
        '<circle cx="12" cy="12" r="5"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4m11.2 11.2L19 19M5 19l1.4-1.4M17.6 6.4 19 5"/>';
      return '<div class="share-group"><div class="share-ring" style="--tone:'+ocean[key]+'">'+
        '<svg class="share-arcs" aria-hidden="true" viewBox="0 0 120 120" fill="none" stroke-width="11">'+
        '<defs>'+gradients+'</defs><circle cx="60" cy="60" r="51" stroke="var(--border)"/>'+arcs+
        '<circle cx="60" cy="60" r="42" stroke="currentColor" stroke-opacity=".32" stroke-width="2" pathLength="120" stroke-dasharray=".44 1.56"/></svg>'+
        '<svg aria-hidden="true" viewBox="0 0 24 24" width="23" height="23" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'+icon+'</svg>'+
        '<b>'+(total ? percent(local/total*100) : '0')+'</b><small>'+(total ? caption : unit)+'</small></div>'+
        '<div class="share-breakdown"><h3>'+title+'</h3>'+
        (total ? lines : '<small>'+(key==='solar' ? tr('Не было выработки.','No generation.') :
          tr('Не было потребления.','No consumption.'))+'</small>')+'</div></div>';
    }
    const pv=routes.solar;
    return '<div class="share-pair">'+ring('home',tr('Что питало дом','What powered the home'),[
      ['solar',tr('От солнца','Direct solar'),pv.home],
      ['discharge',tr('Из АКБ','Battery'),routes.battery.home],
      ['import',name('import'),routes.import.home]],routes.gap?.home)+
      ring('solar',tr('Куда пошла выработка','Where solar went'),[
      ['home',tr('В дом','To home'),pv.home],
      ['charge',tr('В АКБ','To battery'),pv.battery],
      ['export',name('export'),pv.export]],pv.gap)+'</div>'+
      '<div class="share-note">'+tr('Доли оценены по часовым данным.','Shares are estimated from hourly readings.')+'</div>';
  }

  function showShares(r,routes) {
    const box=el('shares');
    const selected=box.querySelector('.share-line[aria-pressed=true]')?.dataset.route;
    box.innerHTML=sharesHTML(r,routes);
    let pinned=selected && box.querySelector('circle[data-route="'+selected+'"]') ? selected : null;
    function highlight(route) {
      box.querySelectorAll('.share-group').forEach(group=>{
        const items=Array.from(group.querySelectorAll('[data-route]'));
        const active=items.some(item=>item.dataset.route===route && !item.disabled);
        items.forEach(item=>{
          item.classList.toggle('dim',active && item.dataset.route!==route);
          item.classList.toggle('lit',active && item.dataset.route===route);
          if(item.tagName==='BUTTON') item.setAttribute('aria-pressed',item.dataset.route===pinned);
        });
      });
    }
    if(pinned) highlight(pinned);
    box.onpointerover=e=>{ if(e.pointerType==='mouse') highlight(e.target.closest('[data-route]')?.dataset.route || pinned); };
    box.onpointerleave=()=>highlight(pinned);
    box.onclick=e=>{
      const route=e.target.closest('[data-route]')?.dataset.route;
      pinned=route && route!==pinned ? route : null;
      highlight(pinned);
    };
  }

  const incoming=['import','discharge','solar'], outgoing=['export','charge','home'];
  function combinedChart(rows,axis) {
    const legend=(keys,arrow)=>'<div><b>'+arrow+'</b>'+keys.map(k=>
      '<span style="--tone:'+ocean[k]+'">'+name(k)+'</span>').join('')+'</div>';
    el('legend').innerHTML=legend(incoming,'↑')+legend(outgoing,'↓');
    return {
      grid:{left:42,right:10,top:14,bottom:30},
      xAxis:{type:'category',data:axis,axisTick:{show:false},axisLine:{lineStyle:{color:EC.ink}},
        axisLabel:{color:EC.ink,hideOverlap:true}},
      yAxis:{type:'value',splitNumber:6,axisLabel:{color:EC.ink},splitLine:{lineStyle:{color:EC.grid}}},
      series:[...incoming,...outgoing].map(k=>({
        type:'bar',stack:'energy',name:name(k),data:series(rows,k,true),barWidth:'62%',barMaxWidth:52,
        itemStyle:{color:new echarts.graphic.LinearGradient(0,0,0,1,[
          {offset:0,color:ocean[k]+'fa'},{offset:1,color:ocean[k]+'bd'}
        ]),borderRadius:k==='solar'?[3,3,0,0]:k==='home'?[0,0,3,3]:0},
        emphasis:{itemStyle:{color:ocean[k]}}
      }))
    };
  }

  let chartClick;
  function plot(rows) {
    el('chart').dataset.mode=combined?'combined':'split';
    const chart=chartOf('stats-chart'), axis=labels(rows), hourly=data.first===data.last;
    const titles=[tr('Дом и солнце','Home and solar'),tr('Обмен с сетью','Grid exchange')];
    const narrow=()=>el('chart').clientWidth<600;
    const layout=compact=>({
      legend:[0,1].map(i=>({top:i*235+(compact?26:1),left:compact?0:'auto',right:compact?'auto':4})),
      grid:[0,1].map(i=>({top:i*235+(compact?62:44),height:compact?134:152}))
    });
    const markers=combined?[]:exportMarkers(rows);
    el('markers').hidden=!markers.length;
    el('markers').textContent=tr('Точки отмечают малую отдачу в сеть.','Dots mark small exports to the grid.');
    const gradient = (color,bar,reverse=false) => new echarts.graphic.LinearGradient(0,reverse?1:0,0,reverse?0:1,[
      {offset:0,color:color+(bar?'f0':'59')}, {offset:1,color:color+(bar?'61':'00')}
    ]);
    if(chart.getWidth()!==el('chart').clientWidth || chart.getHeight()!==el('chart').clientHeight) chart.resize();
    chart.setOption({
      animation:!chart.getOption()?.series?.length && !window.matchMedia('(prefers-reduced-motion: reduce)').matches,
      animationDuration:380, animationDurationUpdate:260, animationEasing:'cubicOut',
      axisPointer:{link:[{xAxisIndex:'all'}],type:'shadow',shadowStyle:{color:'rgba(255,255,255,.06)'}},
      tooltip:{...TOOLTIP,trigger:'axis',formatter:params=>{
        const i=params[0]?.dataIndex;
        if(!rows[i]) return '';
        return ['<b>'+esc(axis[i])+'</b>',...(combined?[...incoming,...outgoing]:fields.slice(0,4)).map(k=>'<span style="color:'+colors[k]+
          '">'+name(k)+'</span> <b>'+value(rows[i],k)+'</b> '+t('unit_kwh')),
          hourly?'':narrow()?tr('Ещё раз — открыть день','Tap again to open day'):tr('Нажмите, чтобы открыть день','Click to view day')].join('<br>');
      }},
      ...(combined ? combinedChart(rows,axis) : {
        title:titles.map((text,i)=>({text:text+'  {u|'+t('unit_kwh')+'}',top:i*235,left:0,
          textStyle:{color:EC.text,fontSize:15,rich:{u:{fontWeight:'normal',color:EC.ink,fontSize:12}}}})),
        media:[{query:{maxWidth:599},option:layout(true)},{option:layout(false)}],
        legend:[0,1].map(i=>({
          textStyle:{color:EC.text},itemHeight:6,itemWidth:14,itemGap:18,
          formatter:text=>text===name('import')?'↗ '+text:text===name('export')?'↙ '+text:text,
          data:(i?fields.slice(0,2):fields.slice(2,4)).map(k=>({name:name(k),icon:'roundRect',itemStyle:{color:colors[k]}}))})),
        grid:[0,1].map(()=>({left:44,right:12})),
        xAxis:[0,1].map(gridIndex=>({type:'category',gridIndex,data:axis,axisLabel:{color:EC.ink,hideOverlap:true,
          interval:rows===data.chart_rows ? i=>i%tickStep(rows.length,chart.getWidth())===0 : 'auto'},
          axisLine:{onZero:gridIndex===1,lineStyle:{color:gridIndex===1?EC.ink:EC.grid}},
          axisTick:{show:false}})),
        yAxis:[0,1].map(gridIndex=>({type:'value',gridIndex,splitNumber:4,axisLabel:{color:EC.ink},
          splitLine:{lineStyle:{color:EC.grid}}})),
        series:['home','solar','import','export'].map((k,i)=>({
          type:i<2?'line':'bar',name:name(k),data:series(rows,k),xAxisIndex:i>>1,yAxisIndex:i>>1,
          itemStyle:{color:i<2?colors[k]:gradient(colors[k],true,k==='export'),borderRadius:k==='export'?[0,0,4,4]:[4,4,0,0]},
          emphasis:{scale:1.5},symbol:'circle',symbolSize:6,showSymbol:rows.length<12,
          ...(i<2?{lineStyle:{color:colors[k],width:2.5,shadowBlur:9,shadowColor:colors[k]+'90'},
            areaStyle:{color:gradient(colors[k])}}:{stack:'grid',barWidth:'55%',barMaxWidth:49}),
          ...(k==='export' && markers.length ? {markPoint:{silent:true,symbol:'circle',symbolSize:7,symbolOffset:[0,4],
            label:{show:false},itemStyle:{color:colors.export,shadowColor:colors.export,shadowBlur:7},data:markers}}:{})
        }))
      })
    },true);
    const zr=chart.getZr();
    if(chartClick) zr.off('click',chartClick);
    let selected=null;
    chartClick=event=>{
      const point=[event.offsetX,event.offsetY];
      if(!chart.containPixel({gridIndex:0},point) && (combined || !chart.containPixel({gridIndex:1},point))) return;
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

  // The middle bar shows battery throughput, with separate charge and discharge
  // labels. Only their net difference belongs on an outer edge of the diagram.
  function routedBalance(r, routes, daily) {
    const unit=t('unit_kwh'), energy=v=>fmt(v,precision(v));
    const net=r.discharge-r.charge, difference=r.import+r.solar+net-r.home-r.export;
    const gap=Math.abs(difference)<1e-9 ? 0 : difference;
    const amount={...r, battery:Math.max(r.charge,r.discharge), net:Math.abs(net), gap:Math.abs(gap)};
    const names={import:name('import'),solar:tr('Солнце','Solar'),home:t('power_home'),export:name('export'),
      battery:t('power_battery'),net:net>0?tr('Из АКБ','From battery'):tr('В АКБ','To battery'),gap:tr('Разница','Difference')};
    const color={import:'#05aeff',solar:'#ffd03e',home:'#ffbc08',export:'#bf89ff',battery:'#00ec95',net:'#00ec95',gap:'#ff5964'};
    const left=['import','solar'], right=['home','export'];
    if(amount.net>1e-9) (net>0?left:right).push('net');
    if(amount.gap>1e-9) (gap<0?left:right).push('gap');
    const sum=keys=>keys.reduce((s,k)=>s+amount[k],0);
    const scale=Math.min(144/Math.max(sum(left),sum(right)),118/amount.battery);
    const bars=[], links=[], gradients=[], starts={}, ends={};
    const label=(key,y)=>'<button type="button" data-node="'+key+'" style="top:'+y/3.2+'%">'+
      names[key]+' <b>'+energy(amount[key])+'</b>'+(key==='net'?'<small>'+tr('нетто','net')+'</small>':'')+'</button>';
    function bar(key,x,y) {
      const h=Math.max(2,amount[key]*scale);
      if(amount[key]>1e-9) bars.push('<rect data-node="'+key+'" x="'+(x-4)+'" y="'+y+'" width="8" height="'+h+
        '" rx="3" fill="'+color[key]+'" style="color:'+color[key]+'"/>');
    }
    function side(keys,x,positions) {
      // Reserve space even for zero readings and keep adjacent labels apart.
      const heights=keys.map(k=>amount[k]*scale);
      const slots=heights.map(h=>Math.max(56,h));
      const space=(320-slots.reduce((a,b)=>a+b,0))/keys.length;
      let cursor=0;
      return '<div class="balance-side">'+keys.map((k,i)=>{
        const y=cursor+(slots[i]+space-heights[i])/2;
        cursor+=slots[i]+space;
        positions[k]=y;
        bar(k,x,y);
        return label(k,y+heights[i]/2);
      }).join('')+'</div>';
    }
    const sources=side(left,4,starts), sinks=side(right,996,ends);
    starts.battery=ends.battery=166;
    bar('battery',500,166);
    function ribbon(from,to,v) {
      if(!(v>1e-9)) return;
      const x=from==='battery'?500:4, X=to==='battery'?500:996;
      const y=starts[from], Y=ends[to], h=v*scale, bend=(X-x)*.48;
      starts[from]+=h;
      ends[to]+=h;
      const id='balance-'+from+'-'+to;
      gradients.push('<linearGradient id="'+id+'"><stop stop-color="'+color[from]+
        '" stop-opacity=".57"/><stop offset="1" stop-color="'+color[to]+'" stop-opacity=".52"/></linearGradient>');
      // Bypass the central battery on routes to the lower output ports.
      const low=x===4 && X===996 && to!=='home';
      const mid=Math.min(to==='export'?291:305,316-h/2);
      const path=low ?
        `M4 ${y} C260 ${y} 340 ${mid-h/2} 500 ${mid-h/2} S800 ${Y} 996 ${Y} v${h}
         C800 ${Y+h} 660 ${mid+h/2} 500 ${mid+h/2} S260 ${y+h} 4 ${y+h}Z` :
        `M${x} ${y} C${x+bend} ${y} ${X-bend} ${Y} ${X} ${Y} v${h}
         C${X-bend} ${Y+h} ${x+bend} ${y+h} ${x} ${y+h}Z`;
      const description=from==='net'?tr('Разряд минус заряд','Discharge minus charge'):
        to==='net'?tr('Заряд минус разряд','Charge minus discharge'):names[from]+' → '+names[to]+' ≈';
      const text=description+' '+energy(v)+' '+unit;
      links.push('<path data-ends="'+from+' '+to+'" data-reading="'+text+'" fill="url(#'+id+')" '+
        (h<1.5?'stroke="url(#'+id+')" stroke-width="1.5" vector-effect="non-scaling-stroke" ':'')+'d="'+path+'"/>');
    }
    for(const from of ['solar','import','battery','gap']) {
      for(const to of ['home','battery','export','gap']) ribbon(from,to,routes[from]?.[to]);
    }
    if(net>0) ribbon('net','battery',net);
    if(net<0) ribbon('battery','net',-net);
    const center='<button type="button" class="balance-acc" data-node="battery">'+names.battery+
      ' <b>'+energy(amount.battery)+'</b><small>'+name('charge')+' '+value(r,'charge')+' · '+name('discharge')+' '+value(r,'discharge')+'</small></button>';
    const title=daily?tr('Потоки за сутки','Daily energy flow'):tr('Потоки за период','Energy flow for period');
    const share=r.home>0 && routes.battery?.home>0 ? '≈ '+fmt(100*routes.battery.home/r.home,1)+
      tr('% потребления дома покрыла АКБ. ','% of home consumption came from the battery. ') : '';
    return '<div class="balance-panel"><div class="daily-head"><b>'+title+'</b> '+unit+
      '<button type="button" id="balance-expand" aria-haspopup="dialog"><svg viewBox="0 0 24 24" aria-hidden="true"><path/></svg></button></div>'+
      '<div class="balance-map">'+sources+
      '<div class="balance-river"><svg aria-hidden="true" viewBox="0 0 1000 320" preserveAspectRatio="none"><defs>'+
      gradients.join('')+'</defs>'+links.join('')+bars.join('')+'</svg>'+center+'</div>'+sinks+'</div>'+
      '<p class="sub" id="balance-reading" aria-live="polite">'+share+tr('Маршруты оценены по часам. Разница между входом и выходом',
        'Routes estimated from hourly data. Input minus output')+' '+fmt(gap)+' '+unit+
      tr('. Включает потери и расхождения замеров.','. Includes losses and measurement differences.')+'</p></div>'+
      '<dialog class="chart-dialog" aria-label="'+title+'"></dialog>';
  }

  function bindRoutes(map) {
    const note=el('detail').querySelector('#balance-reading'), initial=note.textContent;
    const dialog=el('detail').querySelector('dialog'), panel=map.parentElement;
    const expand=panel.querySelector('#balance-expand');
    function expandIcon(open) {
      expand.title=t(open?'chart_close':'chart_expand');
      expand.setAttribute('aria-label',expand.title);
      expand.querySelector('path').setAttribute('d',open?'M5 5l14 14M19 5L5 19':'M3 9V3h6M15 3h6v6M3 15v6h6M15 21h6v-6');
    }
    expandIcon(false);
    expand.onclick=()=>{
      if(dialog.open) { dialog.close(); return; }
      dialog.append(panel);
      expandIcon(true);
      dialog.showModal();
    };
    dialog.onclose=()=>{
      dialog.before(panel);
      expandIcon(false);
      expand.focus({preventScroll:true});
    };
    const paths=[...map.querySelectorAll('[data-ends]')];
    let pinned=null;
    function select(item) {
      const key=item?.dataset.node, readings=[];
      for(const path of paths) {
        const active=path===item || path.dataset.ends.split(' ').includes(key);
        path.classList.toggle('faded',!!item && !active);
        if(active) readings.push(path.dataset.reading);
      }
      note.textContent=readings.join(' · ') || initial;
    }
    const target=e=>e.target.closest('[data-node],[data-ends]');
    map.onpointerover=e=>{if(!pinned && e.pointerType==='mouse') select(target(e));};
    map.onpointerleave=()=>select(pinned);
    map.onclick=e=>{const node=target(e); pinned=node===pinned?null:node; select(pinned);};
    map.onkeydown=e=>{if(e.key==='Escape') {pinned=null; select(null);}};
  }

  function balanceHTML(r,colors,routes,daily) {
    if(routes && fields.every(k=>complete(r,k) && !estimated(r,k)) && fields.some(k=>r[k]>0))
      return routedBalance(r,routes,daily);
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
    el('detail').innerHTML=balanceHTML(r,colors,data.routes,data.first===data.last);
    const map=el('detail').querySelector('.balance-map');
    if(map) return bindRoutes(map);
    const streams=el('detail').querySelector('.streams');
    const highlight=key=>streams.querySelectorAll('[data-port]').forEach(node=>{
      node.classList.toggle('faded',!!key && node.dataset.port!==key);
    });
    streams.onpointerover=e=>highlight(e.target.closest('[data-port]')?.dataset.port);
    streams.onpointerleave=()=>highlight(null);
  }

  function render() {
    controls(!request);
    if (!data || request) return;
    const theme=getComputedStyle(document.documentElement);
    colors=view==='charts'?ocean:palette(key=>theme.getPropertyValue('--'+key).trim());
    const r=data.totals, old=data.previous, unit=t('unit_kwh');
    const running=data.last===data.today;
    const priorLast=clock(data.prior_until)==='00:00' && data.prior_until.slice(17,19)==='00' ?
      dateAt(data.prior_until,-1) : data.prior_until.slice(0,10);
    const until=running?' · '+tr('до ','until ')+clock(data.until):'';
    const missing=fields.some(k=>!complete(r,k));
    const step=view==='charts' && data.first===data.last ? (!combined && data.chart_rows?.length ?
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
      const diff=data.comparable?change(r,old,k):null;
      const delta=diff!=null && Math.abs(diff)<.05 ? 0 : diff;
      const below=!complete(r,k)?tr('Замеры ','Coverage ')+fmt(coverage(r,k)/3600,2)+' / '+fmt(r.seconds/3600,2)+' '+t('hours_unit'):
        delta==null?tr('Было ','Previously ')+value(old,k):((delta>0?'+':'')+fmt(delta,1)+'%');
      return '<div style="--tone:'+colors[k]+'"><span>'+direction(k)+name(k)+'</span><b>'+value(r,k)+'</b> <small>'+unit+'</small><br><small>'+below+'</small></div>';
    }).join('');
    el('views').insertAdjacentHTML('beforeend','<small>'+tr('Сравнение с периодом ','Compared with ')+
      range(data.back,priorLast)+(running && data.comparable?' · '+clock(data.prior_until):'')+'</small>');
    const net=r.import-r.export;
    const loadMark=estimated(r,'home')?'≈ ':!complete(r,'home') && r.home!=null?'* ':'';
    el('summary').innerHTML='<span>'+tr('Средняя нагрузка','Average load')+' <b>'+loadMark+fmt(data.average)+' '+t('unit_kw')+'</b></span>'+
      '<span>'+tr('Макс. за полный час','Highest hourly mean')+' <b>'+(data.peak?loadMark+fmt(data.peak.kw)+' '+t('unit_kw')+
        ' · '+day(data.peak.start)+' '+clock(data.peak.start):'—')+'</b></span>'+
      '<span>'+tr('Из сети минус отдача','Net import')+' <b>'+(complete(r,'import') && complete(r,'export')?fmt(net)+' '+unit:'—')+'</b></span>';
    const split = data.backup_split;
    if (split) el('summary').insertAdjacentHTML('beforeend',
      '<span>'+tr('За полные часы','Complete hours')+' ('+Number(split.hours)+') · UPS <b>≈ '+fmt(split.backup)+' '+unit+'</b> · '+
      tr('Вне UPS','Outside UPS')+' <b>≈ '+fmt(split.non_backup)+' '+unit+'</b></span>');
    el('help').textContent=tr('Как рассчитаны показатели','How totals are calculated');
    el('method').innerHTML=tr(
      'За сегодня используем суточные счётчики Deye. Для других периодов берём изменения накопительных счётчиков. Если показания недоступны, рассчитываем энергию по мощности отдельно для каждого направления. Пятиминутный график показывает расчёт по мощности, поэтому сумма точек может отличаться от показаний счётчика.',
      'Today uses daily Deye counters. Other periods use changes in lifetime counters. Missing readings are calculated from power for each direction. Five-minute charts use power readings and can differ from meter totals.')+
      (data.routes ? '<br>'+tr(
        'Распределение энергии по направлениям оценочное. За каждый час отдачу в сеть сначала относим к солнцу. На заряд АКБ относим избыток солнца после отдачи и нагрузки, остальное — к сети в пределах импорта. Разницу распределяем пропорционально оставшимся источникам. Нетто АКБ — разность заряда и разряда.',
        'Flow allocations are estimates. Each hour, exports are assigned to solar first. Solar left after exports and load goes to charging, then grid imports cover the remainder where available. The discrepancy is split proportionally among remaining sources. Net battery energy is the difference between charge and discharge.') : '')+
      '<br>'+tr('По счётчикам / всего с данными, ч','Metered / total coverage, h')+'<br>'+
      fields.map(k=>name(k)+' '+fmt(metered(k)/3600,2)+' / '+fmt(coverage(r,k)/3600,2)).join(' · ');
    el('body').hidden=false;
    el('chart').hidden=view!=='charts';
    el('markers').hidden=true;
    el('detail').hidden=view==='charts';
    el('overview').hidden=view!=='charts';
    if(view==='charts') {
      showShares(r,data.routes);
      el('legend').hidden=!combined;
      el('heading').textContent=combined ? (data.first===data.last ? tr('По часам','Hourly') :
        tr('По дням','Daily'))+' · '+unit : tr('Подробные графики','Detailed charts');
      plot(!combined && data.chart_rows?.length ? data.chart_rows : data.rows);
    } else balance(r);
  }

  async function load(force=false) {
    if(!force && (request || (data && Date.now()-updated<60000))) return;
    request?.abort();
    const current=request=new AbortController();
    const selection={period,anchor,end};
    controls();
    const body=el('body');
    if(!data) el('status').textContent=tr('Загружаем историю и сравнение…','Loading history and comparison…');
    // Keep the last complete view in the layout.
    // Background refreshes should not interrupt interaction.
    body.inert=!!data && force;
    body.setAttribute('aria-busy', 'true');
    body.dataset.loading=tr('Обновляем…','Updating…');
    try {
      const query=new URLSearchParams({period,date:anchor,end});
      const response=await fetch('api/energy?'+query,{signal:current.signal,cache:'no-store'});
      if(!response.ok) throw new Error(response.status);
      const result=await response.json();
      if(current!==request) return;
      data=result;
      displayed=selection;
      updated=Date.now();
      request=null;
      render();
    } catch(error) {
      if(current.signal.aborted) return;
      request=null;
      if(data) {
        ({period,anchor,end}=displayed);
        controls();
        el('status').textContent=tr('Не удалось обновить. Показаны данные за ','Update failed. Showing ')+range(data.first,data.last);
      } else {
        el('status').textContent=tr('Не удалось загрузить статистику. Проверьте даты и подключение.','Unable to load statistics. Check the dates and connection.');
        el('dates').innerHTML='';
      }
      updated=0;
    } finally {
      if(!current.signal.aborted) {
        body.inert=false;
        body.setAttribute('aria-busy','false');
      }
    }
  }

  function refresh() {
    if(el('detail').querySelector('dialog[open]')) return;
    if(period==='custom' && el('from') && (el('from').value!==anchor || el('to').value!==end)) return;
    if(!request && (!data || data.last===data.today) && !el('dates').contains(document.activeElement)) load();
  }
  return {palette,ocean,value,sharesHTML,balanceHTML,load,refresh,render,labels,tickStep,change,series,exportMarkers};
})();
