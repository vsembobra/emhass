const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const code = fs.readFileSync(require.resolve('../../addon_emhass_shadow/app/panel_energy.js'), 'utf8');
const context = {copyFor:ru=>ru, locale:()=> 'ru-RU', t:k=>k, displayNumber:(v,d)=>String(Number(v.toFixed(d))), esc:String};
vm.runInNewContext(code+';this.stats=EnergyStats;',context);
const stats=context.stats;

test('a signed export bar never changes the positive energy in CSV or replaces a gap with zero',()=>{
  const rows=[{start:'2026-06-17',import:2,export:1.5,grid_s:86400,seconds:86400},
    {start:'2026-06-18',import:0,export:0,grid_s:86400,seconds:86400},
    {start:'2026-06-19',import:null,export:null,grid_s:0,seconds:86400}];
  assert.deepEqual(Array.from(stats.series(rows,'export')),[-1.5,0,null]);
  assert.match(stats.csv(rows),/2026-06-17;2,00;1,50;/);
  assert.match(stats.csv(rows),/2026-06-18;0,00;0,00;/);
  assert.match(stats.csv(rows),/2026-06-19;;;/);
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
test('grid imports are red and exports green across the statistics views',()=>{
  const colors=stats.palette(key=>({'grid-in':'red','grid-out':'green',sun:'gold',night:'lilac',consumption:'blue'})[key]);
  assert.equal(colors.import,'red');
  assert.equal(colors.export,'green');
  assert.equal(colors.home,'blue');
  assert.equal(colors.solar,'gold');
  assert.equal(colors.discharge,'lilac');
  assert.equal(colors.charge,'lilac');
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
  assert.match(stats.csv([{start:'2026-06-17',export:0.003}]),/;;0,0030;/);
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
