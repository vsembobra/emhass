// Use the bundled chart renderer to verify axis extents when users toggle layers.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const echarts = require('../../addon_emhass_shadow/app/vendor/echarts.min.js');
const html = fs.readFileSync(path.join(__dirname, '../../addon_emhass_shadow/app/panel.html'), 'utf8');
const source = html.slice(html.indexOf('const EC ='), html.indexOf('function renderDayCharts('));
const context = {echarts, HIDDEN:{}, I18N:{ru:{},en:{}}, t:key=>key, esc:String, resizeCharts(){}, window:{addEventListener(){}}};
const ui = fs.readFileSync(path.join(__dirname, '../../addon_emhass_shadow/app/panel_ui.js'), 'utf8');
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
  const card = {}, comparison = {};
  let option;
  const scope = {displayNumber:String,document:{getElementById:id=>id==='energy-card'?card:comparison}, chartOf:()=>({setOption:value=>{option=value;}}),
    axisX:context.axisX, axisY:context.axisY, t:key=>key, EC:{}, TOOLTIP:{}};
  vm.runInNewContext(ui.slice(ui.indexOf('function renderEnergy('), ui.indexOf('function setAnswer(')), scope);
  scope.renderEnergy(null);
  assert.equal(card.hidden, true);
  scope.renderEnergy({hours:[
    {label:'02',past:true,actual_kw:0.5,soc_pct:70,day_forecast:{p50:1.2},forecast:{p50:1.8}},
    {label:'02',current:true,actual_kw:0.25,live_kw:2,forecast:{p10:1,p50:3,p90:5},soc_plan_pct:65,floor_plan_pct:30},
  ]});
  assert.equal(card.hidden, false);
  assert.deepEqual([...option.series[2].data], [0.5,2]);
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
  vm.runInNewContext(ui.slice(ui.indexOf('function surplusWindow('), ui.indexOf('const copyFor')), scope);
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
  vm.runInNewContext(ui.slice(ui.indexOf('function batteryRuns('), ui.indexOf('let planSpan')),scope);
  const runs=scope.batteryRuns([.8,.7,.6,.6,.75]);
  assert.deepEqual(Array.from(runs,r=>[r.start,r.end,r.kind]),[[0,2,-1],[2,3,0],[3,4,1]]);
});
