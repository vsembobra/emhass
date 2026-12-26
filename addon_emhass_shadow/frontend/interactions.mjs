import assert from 'node:assert/strict';

// Run against the synthetic site only. compare.mjs intercepts every request.
export async function checkInteractions(page, tab, mocks) {
  const $ = (selector) => page.locator(selector);
  const click = (selector) => $(selector).first().click();
  const resume = () => page.evaluate(() => window.dispatchEvent(new Event('online')));
  await click('[data-expand-chart="daychart0"]');
  await $('#chart-dialog[open] #daychart0 canvas').waitFor();
  await click('#chart-close');
  await $('#view-forecast #daychart0 canvas').waitFor();
  await tab('optimization');
  await click('#plan-details > summary');
  if (mocks['api/latest'].advisory.floor_profile?.length) await $('#floorchart canvas').waitFor();
  if (mocks['api/latest'].advisory.optimizer) await $('#optchart canvas').waitFor();

  await tab('history');
  await click('#stats-views [data-key="balance"]');
  await $('#stats-detail').waitFor();
  await click('#stats-views [data-key="charts"]');
  await click('#stats-mode [data-key="split"]');
  await $('#stats-chart[data-mode="split"] canvas').waitFor();
  await click('#stats-period [data-key="custom"]');
  await $('#stats-from').fill('2026-06-10');
  await $('#stats-to').fill('2026-06-17');
  const req = page.waitForRequest((r) => r.url().includes('api/energy?period=custom'));
  await click('#stats-apply');
  const params = new URL((await req).url()).searchParams;
  assert.equal(params.get('date'), '2026-06-10');
  assert.equal(params.get('end'), '2026-06-17');

  await tab('settings');
  const row = $('.flexload-row').first();
  await row.evaluate((el) => (el.closest('details').open = true));
  const mode = row.locator('[data-field="mode"]');
  assert.equal(await mode.inputValue(), 'observe');
  await mode.selectOption('surplus');
  await row.locator('.auto-note').waitFor();
  await mode.selectOption('observe');
  const power = row.locator('[data-field="power_kw"]');
  await power.fill('8');
  await tab('now');
  await $('#soc-pct').waitFor();
  await tab('settings');
  assert.equal(await power.inputValue(), '8');
  await click('#langbtn');
  await page.waitForSelector('html[lang=en]');
  assert.equal(await power.inputValue(), '8');
  await click('#flexible-load-rows + button');
  assert.equal(await $('.flexload-row').count(), 2);
  await click('.flexload-row:last-child button');
  await click('#cancel-settings');
  assert.equal(await power.inputValue(), '6');
  await click('#langbtn');
  await tab('now');
  await page.waitForFunction(() => document.querySelector('#soc-pct').textContent === '70%');

  await page.route('**/api/status', (r) => r.fulfill({ status: 401, json: {} }));
  await resume();
  await $('#connection-notice').waitFor();
  assert.equal(await $('#soc-pct').textContent(), '70%');
  await page.unroute('**/api/status');
  await page.route('**/api/power_flow', (r) => r.fulfill({ json: { ...mocks['api/power_flow'], soc: 73 } }));
  const report = structuredClone(mocks['api/latest']);
  report.data.self_learning_error = '<bad>';
  report.data.hardware = { autotune: true, applied: ['<change>'] };
  await page.route('**/api/latest', (r) => r.fulfill({ json: report }));
  await resume();
  await $('#connection-notice').waitFor({ state: 'hidden' });
  await page.waitForFunction(() => document.querySelector('#soc-pct').textContent === '73%');
  // Resume with the live transport, then verify that updates patch the same
  // dashboard while power reverses and the non-backup branch disappears.
  await page.evaluate(() => {
    window.EventSource = class extends EventTarget {
      constructor() {
        super();
        window.testSource = this;
      }
      close() {
        this.closed = true;
      }
    };
  });
  await resume();
  await page.evaluate(() => {
    window.testSource.onmessage({
      data: JSON.stringify({ soc: 74, grid: -1.5, home: 0.4, battery: -0.6, solar: 2.5, grid_state: 'on' }),
    });
  });
  await page.waitForFunction(() => document.querySelector('#soc-pct').textContent === '74%');
  assert.equal(await $('#power-split').isVisible(), false);
  assert.equal(await $('.power-node[data-port=grid] b').getAttribute('data-arrow'), '↙ ');
  await tab('learning');
  await $('#learn-issues .notice').first().waitFor();
  assert.equal(await page.evaluate(() => window.testSource.closed), true);
  assert.match(await $('#learn-issues').innerHTML(), /&lt;bad&gt;/);
  assert.match(await $('#learn-tuning').innerHTML(), /&lt;change&gt;/);
  assert.equal(await $('bad,change').count(), 0);
  await $('#tab-learning').press('ArrowLeft');
  await $('#view-history').waitFor();
}
