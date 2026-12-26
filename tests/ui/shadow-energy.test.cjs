const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const code = fs.readFileSync(require.resolve('../../addon_emhass_shadow/frontend/src/panel_energy.js'), 'utf8');
const context = {copyFor:ru=>ru, locale:()=> 'ru-RU', t:k=>k, displayNumber:(v,d)=>String(Number(v.toFixed(d))), esc:String};
vm.runInNewContext(code.slice(code.indexOf('const EnergyStats'),code.indexOf('export { EnergyStats'))+';this.stats=EnergyStats;',context);
const stats=context.stats;

test('a signed export bar preserves the original readings and gaps',()=>{
  const rows=[{start:'2026-06-17',import:2,export:1.5,grid_s:86400,seconds:86400},
    {start:'2026-06-18',import:0,export:0,grid_s:86400,seconds:86400},
    {start:'2026-06-19',import:null,export:null,grid_s:0,seconds:86400}];
  assert.deepEqual(Array.from(stats.series(rows,'export')),[-1.5,0,null]);
  assert.deepEqual(rows.map(r=>r.export),[1.5,0,null]);
});
test('different UTC offsets remain distinguishable on the local hourly axis',()=>{
  const rows=['+02:00','+01:00'].map(offset=>({start:'2026-10-25T02:00:00'+offset}));
  const labels=stats.labels(rows);
  assert.notEqual(labels[0],labels[1]);
  assert.ok(labels.every(label=>label.startsWith('02')));
});
test('an incomplete channel cannot produce a comparison percentage',()=>{
  const row={seconds:3600,grid_s:3600,import:1};
  assert.equal(stats.change(row,{...row,import:2},'import'),-50);
  assert.equal(stats.change({...row,grid_s:1800},row,'import'),null);
  assert.equal(stats.change(row,{...row,import:0},'import'),null);
});
test('balance retains the theme colors for grid imports and exports',()=>{
  const colors=stats.palette(key=>({'grid-in':'red','grid-out':'green',sun:'gold',night:'lilac',consumption:'blue'})[key]);
  assert.equal(colors.import,'red');
  assert.equal(colors.export,'green');
  assert.equal(colors.home,'blue');
  assert.equal(colors.solar,'gold');
  assert.equal(colors.discharge,'lilac');
  assert.equal(colors.charge,'lilac');
});

test('Ocean charts mark small nonzero exports without inflating the bars',()=>{
  assert.equal(stats.ocean.import,'#05aeff');
  assert.equal(stats.ocean.export,'#bf89ff');
  const rows=[{import:10,export:0},{export:.01},{export:null},{export:1}];
  assert.deepEqual(Array.from(stats.exportMarkers(rows),m=>Array.from(m.coord)),[[1,-.01]]);
  assert.deepEqual(Array.from(stats.series(rows,'export')),[0,-.01,null,-1]);
});

test('different years cannot collapse to identical labels in a long custom range',()=>{
  const labels=stats.labels([{start:'2025-01-01'},{start:'2026-01-01'}]);
  assert.notEqual(labels[0],labels[1]);
});

test('five-minute chart distinguishes minutes and keeps tiny exports visible in the tooltip',()=>{
  const bins=[{start:'2026-06-17T00:00:00+03:00',export:.003,grid_s:300,seconds:300},
    {start:'2026-06-17T00:05:00+03:00'}];
  assert.deepEqual(Array.from(stats.labels(bins)),['00:00','00:05']);
  assert.equal(stats.value(bins[0],'export'),'0.003');
});

test('day axes use aligned time labels for 288 readings on desktop and mobile',()=>{
  const step=width=>stats.tickStep(288,width);
  assert.equal(step(1100),24);
  assert.equal(step(340),48);
  assert.equal(stats.tickStep(12,340),2);
});

test('partial multiday balance keeps available ribbons but never claims reconciliation',()=>{
  const row={seconds:172800,grid_s:172800,home_s:160000,solar_s:172800,battery_s:0,
    import:8,export:1,home:12,solar:6,discharge:null,charge:null,estimated:['solar']};
  const html=stats.balanceHTML(row,stats.palette(String));
  assert.equal((html.match(/<path /g)||[]).length,4);
  assert.ok(!html.includes('NaN'));
  assert.ok(!html.includes('Разница между входом'));
  assert.ok(html.includes('12'));
});
test('missing export does not mark metered import incomplete',()=>{
  const row={seconds:7200,grid_s:3600,coverage:{import:7200,export:3600},import:2,export:.3};
  assert.equal(stats.value(row,'import'),'2');
  assert.equal(stats.value(row,'export'),'* 0.3');
});

test('a positive subpixel export stays visible on the monthly balance, while zero stays empty',()=>{
  const row={seconds:7200,grid_s:7200,home_s:7200,solar_s:7200,battery_s:7200,
    import:203.4,export:0.7,home:389.1,solar:224.1,charge:259.9,discharge:243};
  const flow=stats.balanceHTML(row,stats.palette(String));
  assert.match(flow,/stroke="grid-out"/);
  assert.match(flow,/0\.7/);
  assert.doesNotMatch(stats.balanceHTML({...row,export:0},stats.palette(String)),/<g data-port="export"/);
});

test('the routed balance keeps the two meter readings, a net battery edge, and tiny exports',()=>{
  const r={seconds:3600,grid_s:3600,home_s:3600,solar_s:3600,battery_s:3600,
    import:2,solar:6,home:5,charge:3,discharge:1,export:.003};
  const routes={import:{home:1,battery:1},solar:{home:3,export:.003,battery:2,gap:.997},battery:{home:1}};
  const html=stats.balanceHTML(r,stats.palette(String),routes,true);
  assert.match(html,/Потоки за сутки/);
  assert.match(html,/th_batt_charge 3 · th_batt_discharge 1/);
  assert.match(html,/data-ends="battery net"/);
  assert.match(html,/data-ends="solar export"[^>]*0\.003[^>]*non-scaling-stroke/);
  assert.match(html,/Маршруты оценены/);
  assert.doesNotMatch(html,/NaN|Infinity|undefined/);
  const partial=stats.balanceHTML({...r,home_s:0},stats.palette(String),routes,true);
  assert.doesNotMatch(partial,/data-ends/);
});

test('battery draws on its earlier balance when discharge is larger than charge',()=>{
  const r={seconds:3600,grid_s:3600,home_s:3600,solar_s:3600,battery_s:3600,
    import:0,solar:0,home:2,charge:0,discharge:2,export:0};
  const flow=stats.balanceHTML(r,{}, {battery:{home:2}},false);
  assert.match(flow,/Потоки за период/);
  assert.match(flow,/data-ends="net battery"/);
  assert.doesNotMatch(flow,/data-ends="battery net"|NaN|Infinity/);
  const gridOnly=stats.balanceHTML({...r,discharge:0,import:2},{},{import:{home:2}},true);
  assert.doesNotMatch(gridOnly,/NaN|Infinity|data-ends="net battery"/);
});

test('period switches keep the last chart mounted and ignore obsolete responses', async () => {
  const elements = {}, pending = [];
  const element = id => elements[id] ??= {
    hidden:true, dataset:{}, setAttribute(k,v){this[k]=String(v);},
    querySelector:()=>({}), insertAdjacentHTML(where,html){this.innerHTML+=html;},
  };
  const scope={...context, AbortController, URLSearchParams,
    buttons(el,items,selected,action){ el.controls={items,selected,action}; },
    mountDates(){},energyTotals:{},energySummary:{},comparison:{},
    document:{getElementById:element,documentElement:{}},
    getComputedStyle:()=>({getPropertyValue:()=> '#ffffff'}),
    fetch:()=>new Promise(resolve=>pending.push(resolve)),
  };
  // No canvas is needed to test the controls and the request lifecycle.
  vm.runInNewContext(code.slice(code.indexOf('const EnergyStats'),code.indexOf('export { EnergyStats'))+';this.stats=EnergyStats;',scope);
  const row={start:'2026-12-01',seconds:3600,estimated:[]};
  const reply=first=>({ok:true,json:async()=>({today:'2026-12-24',first,last:'2026-12-24',
    back:'2026-11-01',until:'2026-12-24T12:00:00Z',prior_until:'2026-11-24T12:00:00Z',
    totals:row,previous:row,rows:[row],zone:'UTC'})});
  const status=element('stats-status'), body=element('stats-body'), views=element('stats-views');
  const begin=scope.stats.load();
  views.controls.action('balance');
  pending.shift()(reply('2026-12-21'));
  await begin;
  const previousStatus=status.textContent, previousControls=views.controls;
  assert.equal(body.hidden,false);
  assert.equal(Object.keys(previousControls.items).length,2);
  assert.match(scope.comparison.value,/Сравнение с периодом/);
  const choose=key=>element('stats-period').controls.action(key);
  choose('month');
  assert.equal(body.hidden,false);
  assert.equal(body.inert,true);
  assert.equal(views.controls,previousControls);
  assert.equal(status.textContent,previousStatus);
  choose('week');
  pending.shift()(reply('2026-12-01'));
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(body.inert,true);
  pending.shift()(reply('2026-12-21'));
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(body.inert,false);
  assert.equal(status.textContent,previousStatus);
  choose('month');
  pending.shift()({ok:false,status:503});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(body.hidden,false);
  assert.equal(body.inert,false);
  assert.match(status.textContent,/Не удалось/);
  assert.equal(element('stats-period').controls.selected,'week');
});

test('combined columns separate all three inputs and outputs without changing readings',()=>{
  for(const key of ['solar','discharge','import','home','charge','export']) {
    const rows=[{[key]:2},{[key]:0},{[key]:null}];
    assert.deepEqual(Array.from(stats.series(rows,key,true)),
      [['home','charge','export'].includes(key)?-2:2,0,null]);
    assert.equal(rows[0][key],2);
  }
  assert.notEqual(stats.ocean.charge,stats.ocean.discharge);
});

test('the rings use the routed shares, excluding grid charging and retaining discrepancies',()=>{
  const totals={seconds:3600,grid_s:3600,home_s:3600,solar_s:3600,battery_s:3600,
    import:2,solar:6,home:5,charge:3,discharge:1,export:.003};
  const routes={import:{home:1,battery:1},solar:{home:3,export:.003,battery:2,gap:.997},battery:{home:1}};
  const html=stats.sharesHTML(totals,routes);
  assert.deepEqual([...html.matchAll(/<strong>(.*?)<\/strong>/g)].map(m=>m[1]),
    ['60%','20%','20%','50%','33.3%','&lt;0.1%','16.6%']);
  assert.match(html,/Разница/);
  assert.match(html,/<b>80%<\/b><small>Солнце и АКБ/);
  assert.match(html,/<b>83\.3%<\/b><small>Дом и АКБ/);
  assert.match(html,/0\.003/);
  assert.equal((html.match(/<button [^>]*data-route="direct"/g)||[]).length,2);
  assert.equal((html.match(/<circle data-route="direct"/g)||[]).length,2);
  assert.doesNotMatch(html,/NaN|Infinity|undefined/);
  for(const result of [stats.sharesHTML(totals,null),stats.sharesHTML({...totals,grid_s:0},routes),
    stats.sharesHTML({...totals,estimated:['solar']},routes)]) assert.doesNotMatch(result,/share-ring/);
});

test('no solar production leaves an empty track and no fabricated percentages',()=>{
  const totals={seconds:3600,grid_s:3600,home_s:3600,solar_s:3600,battery_s:3600,
    import:0,solar:0,home:2,charge:0,discharge:1,export:0};
  const html=stats.sharesHTML(totals,{import:{home:0},solar:{home:0,battery:0,export:0},battery:{home:1},gap:{home:1}});
  assert.match(html,/Не было выработки/);
  assert.match(html,/<button [^>]*data-route="direct"[^>]* disabled/);
  assert.equal((html.match(/stroke="url\(#share-/g)||[]).length,2);
  assert.equal((html.match(/<strong>50%/g)||[]).length,2);
  assert.match(html,/<b>50%<\/b><small>Солнце и АКБ/);
  assert.doesNotMatch(html,/NaN|Infinity|undefined/);
});
