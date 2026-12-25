const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {runInNewContext} = require('node:vm');
const panel = readFileSync(require.resolve('../addon_emhass_shadow/app/panel.html'), 'utf8');

function section(start, end) {
  const from = panel.indexOf(start);
  const to = panel.indexOf(end, from);
  assert(from >= 0 && to > from);
  return panel.slice(from, to);
}

test('overview and saved line preferences do not request the history tab', async () => {
  const requests = [];
  const tab = {hidden:true};
  const noop = () => {};
  const page = {
    document:{getElementById:()=>tab},
    fetch:async url => {
      requests.push(url);
      const data = {'api/status':{}, 'api/ui_prefs':{hidden:{day:['soc']}}};
      return {ok:true, json:async () => data[url] || null};
    },
    LANG:'en', langRead:()=>null, chartDay:0, dayRequest:0, lastReport:null,
    renderDayCharts:noop, renderOverview:noop, renderStatus:noop, renderTilt:noop,
    renderPvSources:noop, renderJournal:noop, lastDayData:null, panelLoaded:false,
  };
  runInNewContext(section('let HIDDEN =', 'function renderStatus('), page);
  await page.load();
  await page.loadPrefs();
  assert.deepEqual(requests, ['api/latest','api/status','api/day_charts?day=0','api/ui_prefs']);
});

test('overlapping requests share a single history refresh and later visits see new data', async () => {
  const requests = [];
  const dates = [];
  const page = {
    fetch:async url => {
      requests.push(url);
      return {ok:true, json:async () => ({days:[{date:requests.length}]})};
    },
    document:{getElementById:()=>({})}, recentDays:[], archiveDays:null,
    renderHistory:()=>{}, renderSavings:()=>{}, renderDaily:days=>dates.push(days[0].date),
  };
  runInNewContext(section('let historyData, historyRequest', 'const pct = v =>'), page);
  await Promise.all([page.loadHistory(), page.loadHistory()]);
  assert.deepEqual(requests, ['api/history','api/metrics','api/daily']);
  await page.loadHistory();
  assert.deepEqual(dates, [3,6]);
});

test('maintenance actions wait for completion and restore the button on a failed poll', async () => {
  for (const [action,endpoint] of [['backfillNow','backfill'],['retrainNow','retrain'],['recalc','run']]) {
    const button = {}, requests = [];
    let refreshes = 0;
    const page = {
      document:{getElementById:()=>button}, t:key=>key, historyRequest:null,
      load:()=>refreshes++, setTimeout:fn=>fn(), console:{error:()=>{}},
      fetch:async (url,options) => {
        assert.equal(button.disabled,true);
        requests.push([url, options?.method || 'GET']);
        if (action === 'recalc' && requests.length === 3) throw new Error('offline');
        return {json:async ()=>({running:requests.length === 2})};
      },
    };
    runInNewContext(section('async function runJob(', 'function render(r)') +
      section('function recalc()', '// When the summary'), page);
    await page[action]();
    assert.deepEqual(requests, [['api/'+endpoint,'POST'],['api/status','GET'],['api/status','GET']]);
    assert.equal(button.disabled,false);
    assert.equal(refreshes,1);
  }
});
