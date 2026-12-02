// Use the bundled chart renderer to verify axis extents when users toggle layers.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const echarts = require('../../addon_emhass_shadow/app/vendor/echarts.min.js');
const html = fs.readFileSync(path.join(__dirname, '../../addon_emhass_shadow/app/panel.html'), 'utf8');
const source = html.slice(html.indexOf('const EC ='), html.indexOf('function renderDayCharts('));
const context = {echarts, t:key=>key, esc:String, resizeCharts(){}, window:{addEventListener(){}}};
const ui = fs.readFileSync(path.join(__dirname, '../../addon_emhass_shadow/app/panel_ui.js'), 'utf8');
vm.runInNewContext(ui.slice(ui.indexOf('function dayChartGrid('), ui.indexOf('function resizeCharts(')), context);
vm.runInNewContext(source, context);

test('hiding the uncertainty corridor keeps the forecast inside the power axis', () => {
  const day = {hours:Array.from({length:24}, (_, i)=>({
    label:String(i).padStart(2, '0'), forecast:{p10:1, p50:3, p90:5},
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
