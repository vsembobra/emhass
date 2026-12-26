// Use the bundled chart renderer to verify axis extents when users toggle layers.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const echarts = require('../../addon_emhass_shadow/app/vendor/echarts.min.js');
const read = file=>fs.readFileSync(path.join(__dirname,'../../addon_emhass_shadow/frontend/src',file),'utf8');
const html = read('forecastCharts.js');
const shared = read('chart.js');
const source = shared.slice(shared.indexOf('const EC ='), shared.indexOf('export { EC')) +
  html.slice(html.indexOf('let HATCH'),html.indexOf('export { dayOption'));
const context = {themeColor:require('./shadow-theme.cjs'),echarts, HIDDEN:{}, I18N:{ru:{},en:{}}, t:key=>key, esc:String, resizeCharts(){}, window:{addEventListener(){}}};
const ui = read('runtime.js');
const plan = read('planCards.js');
vm.runInNewContext(ui.slice(ui.indexOf('function dayChartGrid('), ui.indexOf('function resizeCharts(')), context);
vm.runInNewContext(source, context);

test('hiding the uncertainty corridor keeps the forecast inside the power axis', () => {
  const day = {hours:Array.from({length:24}, (_, i)=>({
    label:String(i).padStart(2, '0'), day_forecast:{p10:1, p50:3, p90:5},
    actual_kw:0.5, soc_pct:60, soc_plan_pct:70, floor_plan_pct:35,
    load_actual_kw:0.8, load_forecast_kw:1,
  }))};
  const chart = echarts.init(null, null, {renderer:'svg', ssr:true, width:1200, height:700});
  try {
    chart.setOption(context.dayOption(day, 0, false));
    chart.dispatchAction({type:'legendUnSelect', name:'ser_band'});
    const powerAxis = chart.getModel().getComponent('yAxis', 0).axis;
    assert.ok(powerAxis.scale.getExtent()[1] >= 3,
      'Forecast P50 must contribute to the axis extent even when the corridor is hidden');
  } finally { chart.dispose(); }
});

test('overview separates measured power, forecast range and planned SOC across a repeated hour', () => {
  const card = {}, comparison = {}, totals = {};
  let option;
  const scope = {displayNumber:String,PanelState:require('../../addon_emhass_shadow/frontend/src/panel_state.cjs'),
    document:{getElementById:id=>id==='energy-card'?card:id==='energy-totals'?totals:comparison}, chartOf:()=>({setOption:value=>{option=value;}}),
    axisX:context.axisX, axisY:context.axisY, t:key=>key, EC:{}, TOOLTIP:{}};
  vm.runInNewContext(ui.slice(ui.indexOf('function renderEnergy('), ui.indexOf('function setAnswer(')), scope);
  scope.renderEnergy(null);
  assert.equal(card.hidden, true);
  // A 1 Wh standby reading rounds to zero. The whole-day forecast is available at night.
  scope.renderEnergy({now_utc:'2026-12-22T22:48:00Z',actual_kwh:0,forecast_kwh:20.3,hours:[
    {label:'00',past:true,actual_kw:0.001,day_forecast:{p50:0}},
    {label:'01',current:true,start_utc:'2026-12-22T22:00:00Z',forecast:{p50:0}},
    {label:'10',forecast:{p50:20.3}},
  ]});
  assert.equal(comparison.hidden,true);
  assert.match(totals.innerHTML,/energy_produced.*>0</);
  assert.match(totals.innerHTML,/energy_day_forecast.*>20.3</);
  assert.match(totals.innerHTML,/energy_remaining.*>20.3</);
  scope.renderEnergy({actual_kwh:0.75,forecast_kwh:4.2,now_utc:'2026-10-25T01:30:00Z',hours:[
    {label:'02',past:true,actual_kw:0.5,soc_pct:70,day_forecast:{p50:1.2},forecast:{p50:1.8}},
    {label:'02',current:true,start_utc:'2026-10-25T01:00:00Z',actual_kw:0.25,live_kw:2,forecast:{p10:1,p50:3,p90:5},soc_plan_pct:65,floor_plan_pct:30},
  ]});
  assert.equal(card.hidden, false);
  assert.deepEqual([...option.series[2].data], [0.5,2]);
  assert.equal(comparison.hidden,false);
  assert.match(totals.innerHTML,/energy_produced.*>0.75</);
  assert.match(totals.innerHTML,/energy_day_forecast.*>4.2</);
  assert.match(totals.innerHTML,/energy_remaining.*>1.5</);
  assert.match(comparison.innerHTML,/energy_actual 0.5 unit_kwh/);
  assert.match(comparison.innerHTML,/energy_expected 1.2 unit_kwh/);
  assert.deepEqual([...option.series[3].data], [1.2,3]);
  assert.equal(option.series[0].data[1]+option.series[1].data[1],5);
  assert.equal(option.series[5].yAxisIndex,1);
  assert.equal(option.series[5].data[1],65);
  assert.equal(option.series[6].data[1],30);
  scope.renderEnergy({hours:[{current:true,actual_kw:0.25}]});
  assert.equal(option.series[2].data[0],null);
  assert.equal(comparison.hidden,true);
  scope.renderEnergy({hours:[{current:true,actual_kw:0.25}]},{solar:0,soc:83});
  assert.equal(option.series[2].data[0],0);
  assert.equal(option.series[4].data[0],83);
});

test('phone chart keeps power, SOC and time labels apart after rotation or opening layers', () => {
  for (const [height, narrow, expanded] of [[390,true,false],[200,false,true],[620,true,true]]) {
    const [power, soc] = context.dayChartGrid(height, narrow, expanded);
    assert.ok(power.height > 0 && soc.height > 0);
    assert.equal(power.left, soc.left);
    assert.equal(power.right, soc.right);
    assert.ok(power.top + power.height < soc.top);
    assert.ok(soc.top + soc.height <= height - 30);
  }
});

test('solar surplus skips the partial hour, outages and missing load', () => {
  const scope = {};
  vm.runInNewContext(html.slice(html.indexOf('function surplusWindow('), html.indexOf('function renderSunStory')), scope);
  const hours = [8,9,10,11,12,13,14].map(i=>({
    start_utc:new Date(i*3600000).toISOString(), forecast:{p50:3},load_forecast_kw:1,
  }));
  hours[0].current=true;
  hours[2].outage=true;
  hours[5].load_forecast_kw=null;
  const win=scope.surplusWindow(hours);
  assert.equal(win.start,11*3600000);
  assert.equal(win.end,13*3600000);
  assert.equal(win.energy,4);
  assert.equal(scope.surplusWindow(hours.slice(0,1)),null);
});

test('battery schedule groups contiguous changes from the initial reading', () => {
  const scope = {};
  vm.runInNewContext(plan.slice(plan.indexOf('function batteryRuns('), plan.indexOf('let planSpan')),scope);
  const runs=scope.batteryRuns([.8,.7,.6,.6,.75]);
  assert.deepEqual(Array.from(runs,r=>[r.start,r.end,r.kind]),[[0,2,-1],[2,3,0],[3,4,1]]);
});

test('live readings update only the current hour, leaving energy and forecasts intact', () => {
  const scope = {};
  vm.runInNewContext(ui.slice(ui.indexOf('function updateCurrentReadings('), ui.indexOf('function translate(')), scope);
  const current = {current:true,actual_kw:.3,forecast:{p50:2}};
  const day = {hours:[{past:true,actual_kw:1},current,{forecast:{p50:3}}]};
  const power = {solar:1.2,home:.4,grid:0,soc:58};
  assert.equal(scope.updateCurrentReadings(day,power),true);
  assert.equal(scope.updateCurrentReadings(day,power),false);
  assert.equal(current.actual_kw,.3);
  assert.equal(current.live_kw,1.2);
  assert.equal(current.load_actual_kw,.4);
  assert.equal(current.grid_actual_kw,0);
  assert.equal(current.soc_pct,58);
  assert.equal(current.forecast.p50,2);
  assert.equal(day.hours[0].live_kw,undefined);
  assert.equal(day.hours[2].live_kw,undefined);
  const option=context.dayOption(day,0.5,false);
  const actual=option.series.find(s=>s.name==='ser_actual');
  assert.equal(actual.data[1][2],1.2);
});

test('live overview only patches changed lines and restores the reported values on signal loss',()=>{
  const updates=[];
  const scope={chartOf:id=>{
    assert.equal(id,'energy-chart');
    return {setOption:option=>updates.push(JSON.parse(JSON.stringify(option)))};
  }};
  vm.runInNewContext(ui.slice(ui.indexOf('function updateEnergyReadings('),ui.indexOf('function renderEnergy(')),scope);
  const day={hours:[{past:true,actual_kw:1.5,soc_pct:69},{current:true,live_kw:2,soc_pct:70},{}]};
  scope.updateEnergyReadings(day,{solar:2,soc:70},{});
  scope.updateEnergyReadings(day,{solar:0,soc:70},{solar:2,soc:70});
  scope.updateEnergyReadings(day,{solar:0,soc:71},{solar:0,soc:70});
  scope.updateEnergyReadings(day,{},{solar:0,soc:71});
  assert.deepEqual(updates,[
    {series:[{id:'solar',data:[1.5,0,null]}]},
    {series:[{id:'soc',data:[69,71,null]}]},
    {series:[{id:'solar',data:[1.5,2,null]},{id:'soc',data:[69,70,null]}]},
  ]);
});
