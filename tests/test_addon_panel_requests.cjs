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
    document:{getElementById:()=>tab}, AbortController, setTimeout:noop, clearTimeout:noop,
    fetch:async url => {
      requests.push(url);
      const data = {'api/status':{running:false}, 'api/ui_prefs':{hidden:{day:['soc']}}};
      return {ok:true, json:async () => data[url] || null};
    },
    LANG:'en', langRead:()=>null, chartDay:0, dayRequest:0, lastReport:null, panelOnline:true,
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

function overview() {
  const timers = new Map(), events = {}, calls = [];
  const noop = () => {};
  const listen = (name, fn) => { events[name] = fn; };
  const page = {
    document:{hidden:false, getElementById:()=>({hidden:true}), addEventListener:listen},
    window:{addEventListener:listen}, AbortController, console:{error:noop},
    setTimeout(fn, delay) { const id = {}; timers.set(id, {fn,delay}); return id; },
    clearTimeout: id => timers.delete(id),
    fetch:async (url, opts) => {
      calls.push(url);
      if (url === 'api/status' && page.statusReply) return page.statusReply(opts);
      if (url === 'api/latest' && page.latestReply) return page.latestReply(opts);
      return {ok:true, json:async()=>url==='api/status' ? {running:false} : null};
    },
    panelOnline:true, panelLoaded:false, panelAccess:0, panelError:'', lastSetup:{groups:[]}, setupError:false,
    chartDay:0, dayRequest:0, lastReport:null, lastStatus:{}, lastDayData:null,
    renderDayCharts:noop, renderOverview:noop, renderStatus:noop, renderTilt:noop,
    renderPvSources:noop, renderJournal:noop, refreshPower:noop, render:noop,
  };
  runInNewContext(section('let HIDDEN =', 'function renderStatus('), page);
  return {page,calls,events,timers,async fire(ms) {
    const [id,timer] = [...timers].find(([,t]) => t.delay===ms) || [];
    assert(timer, 'missing timer '+ms);
    timers.delete(id);
    await timer.fn();
  }};
}

test('one failed refresh retries quickly, repeated failures keep the snapshot until recovery', async () => {
  const {page,fire,timers,calls} = overview();
  await page.load();
  const good = page.lastStatus;
  page.statusReply = async () => { throw new Error('network'); };
  await page.load();
  assert.equal(page.panelOnline,true);
  await fire(2000);
  assert.equal(page.panelOnline,false);
  assert.equal(page.lastStatus,good);
  page.statusReply = null;
  await fire(5000);
  assert.equal(page.panelOnline,true);
  assert.notEqual(page.lastStatus,good);
  assert.equal(timers.size,1);
  assert.equal(calls.filter(url=>url==='api/status').length,4);
});

test('a late failure cannot invalidate a newer refresh', async () => {
  const {page,timers} = overview();
  let reject;
  page.statusReply = () => new Promise((_,fail)=>{reject=fail;});
  const old = page.load();
  page.statusReply = null;
  await page.load();
  reject(new Error('old request failed'));
  await old;
  assert.equal(page.panelOnline,true);
  assert.equal(timers.size,1);
});

test('timeout aborts a stalled request and a successful retry clears the failure', async () => {
  const {page,fire} = overview();
  page.statusReply = ({signal}) => new Promise((_,reject) =>
    signal.addEventListener('abort',()=>reject(new Error('timeout'))));
  const pending = page.load();
  await fire(15000);
  await pending;
  page.statusReply = null;
  await fire(2000);
  assert.equal(page.panelOnline,true);
  assert.equal(page.lastStatus.running,false);
});

test('access errors and upstream errors preserve the report, only a real empty station clears it', async () => {
  const {page} = overview();
  const saved = page.lastReport = {issue_utc:'yesterday'};
  for (const status of [401,403,502]) {
    page.latestReply = async()=>({ok:false,status,json:async()=>({error:'denied'})});
    await page.load();
    assert.equal(page.lastReport,saved);
    assert.equal(page.panelAccess,status===502 ? 0 : status);
  }
  page.latestReply = async()=>({ok:false,status:404,json:async()=>({error:'no reports yet'})});
  await page.load();
  assert.equal(page.lastReport,null);
  assert.equal(page.panelOnline,true);
  assert.equal(page.panelAccess,0);
});

test('resume and network recovery immediately reload the panel without background polling', async () => {
  const {page,events,timers,calls} = overview();
  runInNewContext(section('function watchPanel()', 'initEntityPicker();\n\n// Extra unit')+'watchPanel();',page);
  await page.load();
  page.document.hidden = true;
  await events.visibilitychange();
  await events.online();
  assert.equal(timers.size,0);
  page.document.hidden = false;
  await events.visibilitychange();
  await events.online();
  await events.pageshow({persisted:false});
  await events.pageshow({persisted:true});
  assert.equal(calls.filter(url=>url==='api/status').length,4);
  assert.equal(timers.size,1);
});

function learningPage(data={}, retrain={}) {
  const elements = {};
  const context = {
    document:{getElementById:id=>elements[id] ??= {}}, LANG:'ru',
    lastStatus:{retrain,audit_rows:0}, copyFor:ru=>ru, displayNumber:n=>n==null?'—':String(n),
  };
  runInNewContext(section('const I18N =', 'const UNITS_EN') +
    section('function t(key, vars)', 'function applyStatic()') +
    section('function esc(v)', 'function renderPlanAdvice('),context);
  context.renderLearning({data});
  return name=>elements['learn-'+name].innerHTML;
}

test('learning owns maintenance while planned loads and grid charging belong to Plan',()=>{
  const history=section('<section id="view-history"','<section id="view-learning"');
  const plan=section('<section id="view-optimization"','<section id="view-history"');
  const learning=section('<section id="view-learning"','<section id="view-settings"');
  assert.match(history,/id="stats"/);
  assert.doesNotMatch(history,/id="(learn[^"]*|flexwrap|gcwrap|retrain|backfill|diagnostics)"/);
  for(const id of ['flexwrap','gcwrap']) assert.ok(plan.includes('id="'+id+'"'));
  for(const id of ['learn-solar','learn-load','learn-tuning','learn-battery','retrain','backfill','diagnostics'])
    assert.ok(learning.includes('id="'+id+'"'));
});

test('older reports do not imply training, and disabling retraining leaves a working forecast active',()=>{
  const empty=learningPage();
  for(const key of ['schedule','solar','load','battery','tuning']) {
    assert.doesNotMatch(empty(key),/undefined|NaN|Invalid Date|learn-badge active/);
  }
  const page=learningPage({load_method:'model',hardware:{autotune:false}}, {enabled:false});
  assert.match(page('state'),/learn-badge off/);
  assert.match(page('load'),/learn-badge active/);
  assert.match(page('tuning'),/Только рекомендации/);
  assert.doesNotMatch(page('schedule'),/learn-track/);
});

test('comparison candidates have no invented weights or contribution to the plan',()=>{
  const report={pv_method:'model',pv_sources:{sources:{ecmwf:18}},
    self_learning:{pv_solcast:{status:'on',weight:.4,gain:.1,available:false}}};
  const page=learningPage(report);
  assert.match(page('solar'),/для сравнения/);
  assert.match(page('solar'),/Нет свежей оценки Solcast/);
  assert.doesNotMatch(page('solar'),/40%|50%/);
  report.pv_sources.v3={near:{hybrid:{weight:.2,active:2}},ahead:{cold:6}};
  const active=learningPage(report);
  assert.match(active('solar'),/20% в смеси с V3/);
  assert.match(active('solar'),/50% в смеси с P50/);
});

test('calibration progress and individual training failures remain distinct and escaped',()=>{
  const page=learningPage({load_method:'fallback',self_learning:{load:{pairs:12,min_pairs:48}},
    self_learning_error:'<bad>',hardware:{autotune:true,applied:['<change>']}},
    {enabled:true,models:{pv:{status:'failed'},load:{status:'kept'}}});
  assert.match(page('solar'),/learn-badge issue/);
  assert.match(page('load'),/learn-badge collecting/);
  assert.match(page('load'),/<progress max="48" value="12"/);
  assert.match(page('issues'),/&lt;bad&gt;/);
  assert.match(page('tuning'),/&lt;change&gt;/);
});
