import { test, expect } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { join } from 'node:path';
import { writeFileSync } from 'node:fs';
const work = process.env['PARKVISION_M6_WORK']!,
  helpers = process.env['PARKVISION_M6_HELPERS']!;
const live = process.env['PARKVISION_M6_AUDIENCE'] === 'live';
const token = (id: string) => '~' + Buffer.from(id).toString('base64url');
const parking = live ? 'ir-live-other' : 'm6-road-fixture';
function state(seconds = 120) {
  execFileSync(
    'python3',
    live
      ? [join(helpers, 'review_live_state.py'), String(seconds)]
      : [
          join(helpers, 'm6_state.py'),
          '--work',
          work,
          '--state',
          'free',
          '--seconds',
          String(seconds),
        ],
    { stdio: 'pipe' },
  );
}
test(
  'IR01 pending GET suspend cannot revive expired ' +
    (live ? 'qualified FREE' : 'demonstration estimate'),
  async ({ page }, info) => {
    test.skip(info.project.name !== 'chromium', 'Controlled clock simulation once per audience.');
    state(3);
    await page.addInitScript(() => {
      performance.now = () => 1000;
    });
    let original: Record<string, any> | undefined;
    let released = false;
    await page.route('**/api/v1/parkings/' + token(parking) + '/availability', async (route) => {
      if (released) {
        await route.continue();
        return;
      }
      const response = await route.fetch();
      const bytes = await response.body();
      const body = JSON.parse(bytes.toString());
      original ??= body;
      await new Promise((r) => setTimeout(r, 5200));
      released = true;
      await route.fulfill({ response, body: bytes });
    });
    let unblock!: () => void;
    const blocked = new Promise<void>((r) => (unblock = r));
    await page.route('**/availability/stream?*', async (route) => {
      await blocked;
      await route.continue().catch(() => {});
    });
    await page.goto('/parking/' + token(parking));
    await expect.poll(() => released, { timeout: 15000 }).toBe(true);
    await page.waitForTimeout(200);
    expect(original?.slots[0][live ? 'valid_until' : 'estimate']).toBeTruthy();
    const deadline = live
      ? original!.slots[0].valid_until
      : original!.slots[0].estimate.valid_until;
    expect(Date.parse(deadline)).toBeLessThan(Date.now());
    await expect(
      page.locator('pv-parking-plan g.free,pv-parking-plan g.estimate-free'),
    ).toHaveCount(0);
    const cards = await page.locator('.parking-card').allTextContents();
    expect(cards.some((c) => /[1-9]\d*\s+verified free/.test(c))).toBe(false);
    await expect(page.locator('.connection-status')).toContainText('Request clock interrupted');
    writeFileSync(
      join(work, 'evidence', 'inflight-' + (live ? 'live' : 'demo') + '.json'),
      JSON.stringify(
        {
          classification:
            'controlled monotonic-excludes-suspend simulation; unmodified real HTTP response',
          original,
          deadline,
          wall: Date.now(),
          cards,
        },
        null,
        2,
      ),
    );
    await page.screenshot({
      path: join(work, 'evidence', 'inflight-' + (live ? 'live' : 'demo') + '.png'),
    });
    unblock();
  },
);
test('IR02 offline clears every surface and ignores delayed card replies', async ({
  page,
  context,
}, info) => {
  test.skip(
    !live || info.project.name !== 'chromium',
    'Two qualified LIVE protocol fixtures required.',
  );
  state();
  await page.goto('/parking/' + token('ir-live-other'));
  await page.locator('pv-parking-plan g.free').waitFor();
  await expect
    .poll(() =>
      page
        .locator('.parking-card')
        .allTextContents()
        .then((c) => c.filter((x) => x.includes('1 verified free')).length),
    )
    .toBe(2);
  await page.getByRole('button', { name: '◎ Area map' }).click();
  await page.locator('.leaflet-marker-icon').first().waitFor();
  await context.setOffline(true);
  await expect
    .poll(() =>
      page
        .locator('.parking-card')
        .allTextContents()
        .then((c) => c.some((x) => x.includes('1 verified free'))),
    )
    .toBe(false);
  await page.waitForTimeout(500);
  await expect(page.locator('pv-parking-plan g.free')).toHaveCount(0);
  await expect(page.locator('.metrics > div').nth(2).locator('strong')).toHaveText('1');
  await page.getByRole('button', { name: 'Verified free', exact: true }).click();
  await expect(page.locator('.parking-card')).toHaveCount(0);
  await page.getByRole('button', { name: 'All parking', exact: true }).click();
  await page.locator('.leaflet-marker-icon').last().hover();
  await expect(page.locator('.leaflet-tooltip')).toContainText('availability unknown');
  await page.screenshot({ path: join(work, 'evidence', 'offline-all-surfaces.png') });
  await context.setOffline(false);
  await expect
    .poll(
      () =>
        page
          .locator('.parking-card')
          .allTextContents()
          .then((c) => c.filter((x) => x.includes('1 verified free')).length),
      { timeout: 15000 },
    )
    .toBe(2);
  // Reload and hold all card/selected replies across another offline generation.
  let release!: () => void;
  const gate = new Promise<void>((r) => (release = r));
  let captured = 0;
  await page.route('**/availability', async (route) => {
    const response = await route.fetch();
    captured++;
    await gate;
    await route.fulfill({ response }).catch(() => {});
  });
  await page.reload();
  await expect.poll(() => captured).toBeGreaterThan(1);
  await context.setOffline(true);
  release();
  await page.waitForTimeout(600);
  expect(
    (await page.locator('.parking-card').allTextContents()).some((c) =>
      c.includes('1 verified free'),
    ),
  ).toBe(false);
});
test('IR07 actual activated geometry revision fits the viewport without manual Fit', async ({
  page,
  browser,
}, info) => {
  test.skip(
    !live || info.project.name !== 'chromium',
    'One real activation in the LIVE protocol fixture.',
  );
  const { readFileSync } = await import('node:fs');
  const priv = JSON.parse(readFileSync(join(work, 'private.json'), 'utf8'));
  const admin = await browser.newPage({ ignoreHTTPSErrors: true, baseURL: priv.origin });
  await admin.goto('/login');
  await admin.getByLabel('Username', { exact: true }).fill('admin');
  await admin.getByLabel('Password', { exact: true }).fill(priv.admin_password);
  await admin.getByRole('button', { name: 'Sign in', exact: true }).click();
  await admin.getByLabel('Operator parking').waitFor();
  const call = async (method: string, url: string, body?: unknown, etag?: string): Promise<any> =>
    admin.evaluate(
      async ({ method, url, body, etag }) => {
        const csrf = (await (await fetch('/api/v1/auth/csrf')).json()).token;
        const r = await fetch(url, {
          method,
          headers: {
            'Content-Type': 'application/json',
            'X-CSRF-TOKEN': csrf,
            'Idempotency-Key': crypto.randomUUID(),
            ...(etag ? { 'If-Match': etag } : {}),
          },
          body: body === undefined ? undefined : JSON.stringify(body),
        });
        if (!r.ok) throw Error(method + ' ' + r.status);
        return r.json();
      },
      { method, url, body, etag },
    );
  const base = '/api/v1/operator/parkings/' + token('ir-live-other');
  await page.goto('/parking/' + token('ir-live-other'));
  await page.locator('pv-parking-plan polygon').waitFor();
  await page.getByRole('button', { name: 'Zoom in plan' }).click();
  const oldViewport = await page.locator('svg.parking-svg').getAttribute('viewBox');
  const parking = await call('GET', base),
    summaries = await call('GET', base + '/drafts'),
    old = await call('GET', base + '/drafts/' + summaries[0].id);
  const map = JSON.parse(old.source_utf8);
  map.revision = Number(map.revision) + 1;
  for (const f of map.features)
    f.coordinates = f.coordinates.map((p: number[]) => [p[0] + 1000, p[1] + 1000]);
  const source = ' \r\n' + JSON.stringify(map, null, 2).replaceAll('\n', '\r\n') + '\r\n ';
  let draft = await call(
    'POST',
    base + '/drafts',
    { source_utf8: source, settings_utf8: old.settings_utf8 },
    parking.etag,
  );
  const exact = await call('GET', base + '/drafts/' + draft.id);
  expect(exact.source_utf8).toBe(source);
  draft = await call(
    'POST',
    base + '/drafts/' + draft.id + '/approve',
    { sha256: draft.sha256, comment: 'Synthetic viewport regression only; no field approval.' },
    draft.etag,
  );
  await call(
    'POST',
    base + '/deployments',
    { draft_id: draft.id, sha256: draft.sha256 },
    parking.etag,
  );
  await expect(page.locator('.plan-foot')).toContainText('Map ' + map.revision);
  const actual = await page.locator('svg.parking-svg').getAttribute('viewBox');
  expect(actual).not.toBe(oldViewport);
  const polygon = (await page.locator('pv-parking-plan polygon').boundingBox())!,
    svg = (await page.locator('svg.parking-svg').boundingBox())!;
  expect(polygon.x).toBeGreaterThanOrEqual(svg.x);
  expect(polygon.x + polygon.width).toBeLessThanOrEqual(svg.x + svg.width);
  expect(polygon.y).toBeGreaterThanOrEqual(svg.y);
  expect(polygon.y + polygon.height).toBeLessThanOrEqual(svg.y + svg.height);
  await page.locator('pv-parking-plan').scrollIntoViewIfNeeded();
  await page.screenshot({ path: join(work, 'evidence', 'revision-fitted-automatically.png') });
  await page.getByRole('button', { name: 'Fit plan', exact: true }).click();
  expect(await page.locator('svg.parking-svg').getAttribute('viewBox')).toBe(actual);
  writeFileSync(
    join(work, 'evidence', 'revision-after.json'),
    JSON.stringify({ oldViewport, actual, polygon, svg, exactBytesPreserved: true }, null, 2),
  );
  await admin.close();
});
