import { chromium } from 'playwright';
import fs from 'node:fs';
import { gzipSync } from 'node:zlib';
import assert from 'node:assert/strict';
const [baseline, source, energy, out, count = '7', mode = 'both'] = process.argv.slice(2);
const station = JSON.parse(fs.readFileSync(source)),
  periods = JSON.parse(fs.readFileSync(energy));
station.issue_utc = new Date().toISOString();
const mocks = {
  'api/entities': { checks: [] },
  'api/options': { groups: [] },
  'api/latest': station,
  'api/history': [],
  'api/daily': { days: [] },
  'api/metrics': { days: [], avg7: {} },
  'api/status': {
    running: false,
    grid_state: 'on',
    grid_observed_utc: station.issue_utc,
    apply_mode: false,
    audit_rows: 2184,
  },
  'api/power_flow': {
    soc: 70,
    battery: 0.003,
    grid: 0.49,
    solar: 0,
    home: 0.44,
    backup: 0.34,
    non_backup: 0.1,
    phases: [0.1, 0, 0],
    grid_state: 'on',
  },
  'api/power_today': { home: 1.5, solar: 0, charge: 2.2, discharge: 0, import: 3.9, export: 0 },
  'api/ui_prefs': { lang: 'ru' },
  'api/array_energy': { status: 'setup' },
};
if (process.env.PANEL_OPTIONS) mocks['api/options'] = JSON.parse(fs.readFileSync(process.env.PANEL_OPTIONS));
if (process.env.PANEL_DAY) mocks['api/day_charts'] = JSON.parse(fs.readFileSync(process.env.PANEL_DAY));
mocks['api/entities'].checks = station.data.entity_checks || [];
const browser = await chromium.launch({ channel: 'chrome', headless: true });
const widths = (process.env.PANEL_WIDTHS || '1280,390').split(',').map(Number);
const results = [],
  assets = new Map();
fs.mkdirSync(out, { recursive: true });
async function run(version, width, first) {
  const dir = version === 'old' ? baseline : '../app';
  const page = await browser.newPage({
    viewport: { width, height: width < 500 ? 844 : 1000 },
    hasTouch: width < 500,
    locale: 'ru-RU',
  });
  page.setDefaultTimeout(4000);
  const errors = [];
  page.on('pageerror', (e) => {
    errors.push(e.message);
    console.error(e.stack);
  });
  page.on('console', (m) => {
    if (m.type() === 'error' && !m.text().startsWith('Failed to load resource'))
      console.log(m.text().slice(0, 350));
  });
  await page.addInitScript(() => {
    window.EventSource = undefined;
  });
  let bytes = 0,
    gzip = 0;
  const requests = [];
  const files = [];
  await page.route('**/*', (route) => {
    const url = new URL(route.request().url());
    const key = url.pathname.slice('/ingress/'.length) || 'panel.html';
    if (/^[\w./-]+\.(js|html|css)$/.test(key) && !key.includes('..')) {
      const file = dir + '/' + key;
      if (!assets.has(file)) {
        const body = fs.readFileSync(file);
        assets.set(file, { body, size: gzipSync(body).length });
      }
      const { body, size } = assets.get(file);
      files.push(key);
      gzip += size;
      bytes += body.length;
      return route.fulfill({
        body,
        contentType:
          { html: 'text/html', css: 'text/css', js: 'application/javascript' }[key.split('.').pop()] +
          ';charset=utf-8',
      });
    }
    requests.push(key);
    const json = key === 'api/energy' ? periods[url.searchParams.get('period')] || periods.week : mocks[key];
    return route.fulfill(json ? { json } : { status: 404, body: '{}' });
  });
  const session = await page.context().newCDPSession(page);
  await session.send('Performance.enable');
  await page.goto('http://localhost/ingress/');
  const frames = () =>
    page.evaluate(
      () =>
        new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(performance.now())))),
    );
  await page.waitForFunction(
    () =>
      document.querySelector('#soc-pct')?.textContent === '70%' &&
      document.querySelector('#loading-now')?.hidden,
  );
  if (process.env.PANEL_DAY) await page.waitForSelector('#energy-chart canvas');

  const start = await frames();
  const boot = { bytes, gzip, nodes: await page.locator('*').count(), requests: requests.length };
  if (version === 'new') {
    assert.equal(files.filter((f) => f.startsWith('assets/') && !f.startsWith('assets/panel-')).length, 0);
    assert.equal(await page.locator('main > [hidden] > *').count(), 0);
    assert.ok(
      !requests.some((key) => ['api/entities', 'api/options', 'api/addon', 'api/energy'].includes(key)),
    );
  }
  const js =
    (await session.send('Performance.getMetrics')).metrics.find((m) => m.name === 'ScriptDuration').value *
    1000;
  const snapshot = async (name) => {
    assert.doesNotMatch(
      await page.locator('#alerts').innerText(),
      /ошибка (панели|интерфейса)|is not defined|is not a function/i,
    );
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    assert.ok(overflow <= 1, name + ' overflow ' + overflow);
    if (first) {
      await page.waitForTimeout(350);
      await page.screenshot({
        path: out + '/' + version + width + name + '.png',
        fullPage: true,
        animations: 'disabled',
      });
    }
  };
  const tab = (key) =>
    page.evaluate((key) => {
      const t = performance.now();
      document.querySelector('#tab-' + key).click();
      return t;
    }, key);
  await snapshot('now');
  const before = await tab('history');
  await page.waitForSelector('#stats-chart canvas');
  const history = (await frames()) - before;
  await snapshot('history');
  const learn = await tab('learning');
  await page.waitForSelector('#learn-solar h3');
  const learning = (await frames()) - learn;
  await snapshot('learning');
  const other = {};
  for (const name of ['optimization', 'settings', 'forecast']) {
    const click = await tab(name);
    await page.waitForSelector('#view-' + name + ':not([hidden]) > :not(.tab-loading)', {
      state: 'attached',
    });
    if (name === 'optimization') await page.waitForSelector('#optimization-content');
    if (name === 'settings' && process.env.PANEL_OPTIONS)
      await page.waitForSelector('#opts .optinput', { state: 'attached' });
    if (name === 'forecast' && process.env.PANEL_DAY) await page.waitForSelector('#daychart0 canvas');
    other[name] = (await frames()) - click;
    await snapshot(name);
  }
  const allBytes = bytes;
  const back = await tab('history');
  await page.waitForSelector('#stats-chart canvas');
  const revisit = (await frames()) - back;
  await tab('forecast');
  if (version === 'new') {
    assert.equal(bytes, allBytes, 'revisiting a tab must reuse the module and styles');
    for (const key of ['api/options', 'api/entities', 'api/energy'])
      assert.equal(requests.filter((r) => r === key).length, 1, key);
  }
  if (first && process.env.PANEL_SMOKE) {
    const { checkInteractions, checkSplit } = await import('./interactions.mjs');
    await checkInteractions(page, tab, mocks);
    await checkSplit(page, tab, mocks);
  }
  assert.deepEqual(errors, []);
  const row = { version, width, ...boot, start, js, history, learning, ...other, revisit, allBytes };
  console.log(JSON.stringify(row));
  results.push(row);
  await page.close();
}
try {
  for (const width of widths)
    for (let i = 0; i < Number(count); i++) {
      for (const v of i % 2 ? ['new', 'old'] : ['old', 'new'])
        if (mode === 'both' || v === mode) await run(v, width, i === 0);
    }
  fs.writeFileSync(out + '/metrics.json', JSON.stringify(results, null, 2));
  for (const width of widths) {
    const summary = {};
    for (const version of ['old', 'new']) {
      const rows = results.filter((row) => row.version === version && row.width === width);
      if (!rows.length) continue;
      const median = (key) => {
        const xs = rows.map((row) => row[key]).sort((a, b) => a - b);
        return ((xs[Math.floor(xs.length / 2)] + xs[Math.floor((xs.length - 1) / 2)]) / 2).toFixed(1);
      };
      summary[version] = Object.fromEntries(
        Object.keys(rows[0])
          .slice(2)
          .map((key) => [key, median(key)]),
      );
    }
    console.log(width, JSON.stringify(summary));
  }
} finally {
  await browser.close();
}
