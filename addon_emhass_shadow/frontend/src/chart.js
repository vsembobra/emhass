import {themeColor} from './theme'
import {localTime} from './overviewCards'
import {HIDDEN, savePrefs} from './runtime'
import {I18N} from './messages'

const clockAt = ms => localTime(new Date(ms).toISOString());
const chartFade = color => new echarts.graphic.LinearGradient(0,0,0,1,
  [{offset:0,color:color+'66'},{offset:1,color:color+'04'}]);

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

export { EC, TOOLTIP, axisX, axisY, chartFade, chartOf, clockAt, legendStyle };
