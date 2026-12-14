/** One bounded, real-browser mobile profile; never a source/Engine benchmark. */
import { chromium, devices } from '@playwright/test';
import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';
const work = process.env['PARKVISION_M6_WORK'];
if (!work) throw new Error('External PARKVISION_M6_WORK required');
const browser = await chromium.launch();
try {
  const context = await browser.newContext({ ...devices['iPhone 13'], ignoreHTTPSErrors: true });
  const page = await context.newPage();
  await page.addInitScript(() => {
    window.__profileTasks = [];
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) window.__profileTasks.push(entry.duration);
    }).observe({ type: 'longtask', buffered: true });
  });
  const cdp = await context.newCDPSession(page);
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 });
  await cdp.send('Network.enable');
  await cdp.send('Network.emulateNetworkConditions', {
    offline: false,
    latency: 150,
    downloadThroughput: 200000,
    uploadThroughput: 100000,
  });
  const began = performance.now();
  await page.goto(
    (process.env['PARKVISION_E2E_URL'] ?? 'https://localhost:54446') +
      '/parking/~Y29sbGluZ3dvb2QtaHVyb250YXJpbw',
  );
  await page.locator('.parking-card').first().waitFor();
  const listReady = performance.now() - began;
  await page.getByRole('group', { name: 'Interactive parking plan' }).waitFor();
  const planReady = performance.now() - began;
  const interactions = [];
  for (let i = 0; i < 10; i++) {
    const slot = page.locator('pv-parking-plan g[role=button]').nth(i % 2);
    await slot.focus();
    const start = await page.evaluate(() => performance.now());
    await page.keyboard.press('Enter');
    await page.waitForFunction(
      (index) =>
        document
          .querySelectorAll('pv-parking-plan g[role=button]')
          [index]?.getAttribute('aria-pressed') === 'true',
      i % 2,
    );
    interactions.push((await page.evaluate(() => performance.now())) - start);
  }
  const details = await page.evaluate(() => ({
    viewport_css_px: document.documentElement.clientWidth,
    document_width: document.documentElement.scrollWidth,
    slot_count: document.querySelectorAll('pv-parking-plan g[role=button]').length,
    long_tasks_ms: window.__profileTasks,
    script_transfer_bytes: performance
      .getEntriesByType('resource')
      .filter((e) => e.initiatorType === 'script')
      .reduce((n, e) => n + e.transferSize, 0),
  }));
  const ordered = [...interactions].sort((a, b) => a - b);
  const result = {
    classification:
      'bounded academic browser profile; actual six-slot Collingwood map; not a 2000-slot capacity test or physical device result',
    cpu_slowdown: 4,
    network: {
      latency_ms: 150,
      download_bytes_per_second: 200000,
      upload_bytes_per_second: 100000,
    },
    list_ready_ms: listReady,
    plan_ready_ms: planReady,
    keyboard_selection_ms: interactions,
    keyboard_selection_p95_ms: ordered[Math.ceil(ordered.length * 0.95) - 1],
    ...details,
  };
  await writeFile(join(work, 'evidence/browser-profile.json'), JSON.stringify(result, null, 2));
  console.log(JSON.stringify(result));
} finally {
  await browser.close();
}
