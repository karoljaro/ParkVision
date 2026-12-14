import { test, expect, type Page } from '@playwright/test';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
const work = process.env['PARKVISION_M6_WORK']!;
const priv = JSON.parse(readFileSync(join(work, 'private.json'), 'utf8'));
const token = (id: string) => '~' + Buffer.from(id).toString('base64url');
async function login(page: Page) {
  test.setTimeout(150000);
  await page.goto('/login');
  for (let attempt = 0; attempt < 2; attempt++) {
    await page.getByLabel('Username', { exact: true }).fill('admin');
    await page.getByLabel('Password', { exact: true }).fill(priv.admin_password);
    const response = page.waitForResponse(
      (r) => r.url().endsWith('/api/v1/auth/login') && r.request().method() === 'POST',
    );
    await page.getByRole('button', { name: 'Sign in', exact: true }).click();
    const result = await response;
    if (result.status() !== 429) break;
    // Respect the actual Identity rate limit when several test profiles sign in.
    const seconds = Number(result.headers()['retry-after'] ?? 60);
    await page.waitForTimeout(Math.min(Math.max(seconds, 1), 60) * 1000 + 200);
  }
  await page.getByLabel('Operator parking').waitFor();
}
async function call(
  page: Page,
  method: string,
  url: string,
  body?: unknown,
  etag?: string,
): Promise<any> {
  return page.evaluate(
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
      if (!r.ok) throw Error(method + ' ' + url + ' ' + r.status);
      return r.json();
    },
    { method, url, body, etag },
  );
}
async function shot(page: Page, name: string, project: string) {
  await page.screenshot({ path: join(work, 'evidence', name + '-' + project + '.png') });
}
const overflow = async (page: Page) =>
  page.evaluate(() => ({
    width: document.documentElement.clientWidth,
    scroll: document.documentElement.scrollWidth,
  }));
function noOverlap(
  a: { x: number; y: number; width: number; height: number },
  b: { x: number; y: number; width: number; height: number },
) {
  return (
    a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y
  );
}

test('IR05 preserves parking URL and operator context through keyboard skip', async ({
  page,
}, info) => {
  await page.goto('/parking/' + token('collingwood-hurontario'));
  await page.locator('pv-parking-plan polygon').first().waitFor();
  const before = page.url();
  await page.locator('.skip-link').focus();
  await page.keyboard.press('Enter');
  expect(page.url()).toBe(before);
  await expect(page.locator('#main')).toBeFocused();
  await expect(page.locator('.detail-heading h2')).toHaveText('Collingwood Hurontario');
  await login(page);
  await page.getByLabel('Operator parking').selectOption('m6-road-fixture');
  await page.getByRole('button', { name: 'Runtime & diagnostics', exact: true }).click();
  await page.locator('.skip-link').focus();
  await page.keyboard.press('Enter');
  expect(page.url()).toMatch(/\/operator$/);
  await expect(page.locator('#main')).toBeFocused();
  await expect(page.getByLabel('Operator parking')).toHaveValue('m6-road-fixture');
  await expect(page.getByRole('heading', { name: 'Runtime, without guesswork' })).toBeVisible();
  await shot(page, 'skip-context', info.project.name);
});
test('IR06 attribution and fallback avoid controls; actual OSM tiles load', async ({
  page,
}, info) => {
  await page.goto('/parking/' + token('m6-road-fixture'));
  await page.getByRole('button', { name: '◎ Area map', exact: true }).click();
  await expect
    .poll(
      () =>
        page
          .locator('img.leaflet-tile')
          .evaluateAll(
            (es) =>
              es.filter(
                (e) => (e as HTMLImageElement).complete && (e as HTMLImageElement).naturalWidth > 0,
              ).length,
          ),
      { timeout: 20000 },
    )
    .toBeGreaterThan(0);
  const caption = (await page.locator('.geo-caption').boundingBox())!,
    attribution = (await page.locator('.leaflet-control-attribution').boundingBox())!;
  expect(noOverlap(caption, attribution)).toBe(true);
  await expect(page.locator('.leaflet-control-attribution')).toContainText('Leaflet');
  await expect(page.locator('.leaflet-control-attribution')).toContainText('OpenStreetMap');
  await page.locator('pv-geography').scrollIntoViewIfNeeded();
  await shot(page, 'geography-loaded', info.project.name);
  await page.route('https://tile.openstreetmap.org/**', (r) => r.abort());
  await page.locator('.leaflet-control-zoom-in').click();
  await page.locator('.geo-notice').waitFor();
  const notice = (await page.locator('.geo-notice').boundingBox())!,
    zoom = (await page.locator('.leaflet-control-zoom').boundingBox())!;
  expect(noOverlap(notice, zoom)).toBe(true);
  expect(
    await page.locator('.leaflet-control-zoom-in').evaluate((e) => {
      const r = e.getBoundingClientRect();
      return e.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
    }),
  ).toBe(true);
  await shot(page, 'geography-fallback', info.project.name);
});
test('IR08 full valid 128-character username fits mobile; UX04 tabs remain accessible', async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await login(page);
  const username = ('m6fix-' + crypto.randomUUID() + 'X'.repeat(128)).slice(0, 128);
  await call(page, 'POST', '/api/v1/admin/users', {
    username,
    password: 'Synthetic-Fix-Long42!',
    administrator: false,
  });
  await page.goto('/admin');
  const user = page
    .getByRole('button')
    .filter({ has: page.locator('strong', { hasText: username }) });
  await user.click();
  await expect(page.getByRole('heading', { name: username, exact: true })).toBeVisible();
  const size = await overflow(page);
  expect(size.scroll).toBeLessThanOrEqual(size.width + 1);
  await shot(page, 'long-username', info.project.name);
  await page.goto('/operator');
  await page.getByLabel('Operator parking').waitFor();
  for (const name of [
    'Overview',
    'Geometry & configuration',
    'Runtime & diagnostics',
    'Configuration history',
  ]) {
    const tab = page.getByRole('button', { name, exact: true });
    await tab.click();
    const box = (await tab.boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(391);
    await expect(tab).toHaveAttribute('aria-current', 'page');
  }
  await shot(page, 'operator-tabs-mobile', info.project.name);
});
test('UX01/02 ClearPix visual aliases are unique; original names and selected destination remain available', async ({
  page,
}, info) => {
  await page.goto('/parking/' + token('clearpix-school-pilot'));
  await page.locator('pv-parking-plan polygon').first().waitFor();
  const slots = page.locator('pv-parking-plan g.slot');
  const labels = await slots.locator('text:first-of-type').allTextContents();
  expect(new Set(labels.map((x) => x.trim())).size).toBe(labels.length);
  for (const label of labels) expect(label.trim().length).toBeLessThanOrEqual(8);
  const names = await slots.evaluateAll((es) => es.map((e) => e.getAttribute('aria-label')));
  expect(names.every((x) => x?.includes('ID clearpix'))).toBe(true);
  await page.locator('pv-parking-plan').scrollIntoViewIfNeeded();
  await shot(page, 'clearpix-labels', info.project.name);
  await page.getByRole('button', { name: 'Zoom in plan' }).click();
  await shot(page, 'clearpix-zoom', info.project.name);
  if (info.project.name === 'mobile') {
    await page.getByLabel('Selected parking', { exact: true }).selectOption('m6-road-fixture');
    await expect(page.locator('.detail-heading h2')).toContainText('Monaco route lab');
    await expect(page.getByLabel('Selected parking', { exact: true })).toHaveValue(
      'm6-road-fixture',
    );
    await page.getByRole('link', { name: 'Starting point & journey' }).click();
    await expect(page.locator('#journey-form')).toBeFocused();
    expect(page.url()).toContain('/parking/' + token('m6-road-fixture'));
    await shot(page, 'mobile-arrival', info.project.name);
  }
});
test('IR03 approval binds exact saved package; unsaved form changes cannot be approved', async ({
  page,
}, info) => {
  test.skip(
    info.project.name !== 'chromium',
    'One mutating exact-package workflow; responsive panels are covered separately.',
  );
  await login(page);
  const base = '/api/v1/operator/parkings/' + token('m6-runtime-browser');
  const parking = await call(page, 'GET', base);
  const source = JSON.parse(readFileSync(join(work, 'runtime/map-2.json'), 'utf8'));
  source.id = 'fix-package-' + crypto.randomUUID();
  let d = await call(
    page,
    'POST',
    base + '/drafts',
    {
      source_utf8: JSON.stringify(source),
      settings_utf8: readFileSync(join(work, 'runtime/settings.json'), 'utf8'),
    },
    parking.etag,
  );
  const pkg = JSON.parse(readFileSync(join(work, 'runtime/package.json'), 'utf8'));
  d = await call(page, 'PUT', base + '/drafts/' + d.id + '/runtime-package', pkg, d.etag);
  await page.getByLabel('Operator parking').selectOption('m6-runtime-browser');
  await page.getByRole('button', { name: 'Geometry & configuration', exact: true }).click();
  await page
    .locator('.draft-item')
    .filter({ hasText: d.id.slice(0, 8) })
    .click();
  await expect(page.getByLabel('Agent ID', { exact: true })).toHaveValue(pkg.agent_id);
  await page
    .getByLabel('Approval comment')
    .fill('Synthetic exact-package regression, no field approval.');
  await page.getByLabel('I reviewed this saved geometry').check();
  await page.getByLabel('Agent ID', { exact: true }).fill('unsaved-other-agent');
  await expect(page.getByLabel('I reviewed this saved geometry')).not.toBeChecked();
  await expect(
    page.getByRole('button', { name: 'Approve this version', exact: true }),
  ).toBeDisabled();
  await expect(page.getByText('Unsaved runtime package changes.', { exact: false })).toBeVisible();
  await page.getByLabel('Agent ID', { exact: true }).scrollIntoViewIfNeeded();
  await shot(page, 'package-unsaved-blocked', info.project.name);
  await page.getByRole('button', { name: 'Discard package edits', exact: true }).click();
  await expect(page.getByLabel('Agent ID', { exact: true })).toHaveValue(pkg.agent_id);
  await page.getByLabel('I reviewed this saved geometry').check();
  await page.getByRole('button', { name: 'Approve this version', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('Approval recorded');
  const stored = await call(page, 'GET', base + '/drafts/' + d.id + '/runtime-package');
  expect(stored.package).toEqual(pkg);
  expect(stored.summary.sha256).toBe(d.runtime_package.sha256);
  await expect(page.getByLabel('Agent ID', { exact: true })).toHaveValue(pkg.agent_id);
  await expect(page.getByLabel('Camera configuration JSON')).toHaveValue(
    pkg.cameras[0].configuration_utf8,
  );
  await page.reload();
  await page.getByLabel('Operator parking').selectOption('m6-runtime-browser');
  await page.getByRole('button', { name: 'Geometry & configuration', exact: true }).click();
  await page
    .locator('.draft-item')
    .filter({ hasText: d.id.slice(0, 8) })
    .click();
  await expect(page.getByLabel('Agent ID', { exact: true })).toHaveValue(pkg.agent_id);
  await page.getByLabel('Agent ID', { exact: true }).scrollIntoViewIfNeeded();
  await shot(page, 'package-approved-exact', info.project.name);
});
test('IR04 failed command polling preserves deployments and parking switch clears pending command', async ({
  page,
}, info) => {
  test.skip(
    info.project.name !== 'chromium',
    'One real Agent command with an explicit read-network fault.',
  );
  await login(page);
  await page.getByLabel('Operator parking').selectOption('m6-runtime-browser');
  await page.getByRole('button', { name: 'Runtime & diagnostics', exact: true }).click();
  await expect(page.locator('.runtime-state')).toBeVisible();
  const before = (await page.locator('.runtime-state h3').textContent())!.trim();
  const paths: string[] = [];
  page.on('request', (r) => {
    if (r.url().includes('/commands/')) paths.push(r.url());
  });
  await page.route('**/commands/*', (route) => route.abort('failed'));
  await page.getByRole('button', { name: 'stop Engine', exact: true }).click();
  await expect(page.getByText('Command result unavailable', { exact: false })).toBeVisible();
  await expect(page.locator('.runtime-state h3')).toHaveText(before);
  await expect(page.locator('p[role=status]').filter({ hasText: /Command / })).toContainText(
    'pending',
  );
  await page.getByLabel('Operator parking').selectOption('m6-road-fixture');
  await expect(page.locator('.runtime-state')).toBeVisible();
  const next = (await page.locator('.runtime-state h3').textContent())!.trim();
  await page.waitForTimeout(3300);
  await expect(page.locator('p[role=status]').filter({ hasText: /Command / })).toHaveCount(0);
  await expect(page.locator('.runtime-state h3')).toHaveText(next);
  expect(paths.some((p) => p.includes(token('m6-road-fixture') + '/commands/'))).toBe(false);
  writeFileSync(
    join(work, 'evidence', 'command-parking-scope.json'),
    JSON.stringify(
      {
        classification: 'real command; explicit network abort of command GET only',
        before,
        next,
        paths,
      },
      null,
      2,
    ),
  );
  await shot(page, 'command-scope', info.project.name);
});
test('UX08 road-only plan remains available for an unknown selected space without an internal graph', async ({
  page,
}, info) => {
  test.skip(info.project.name !== 'chromium', 'One real OSRM entrance-only workflow.');
  await login(page);
  const id = 'fix-road-only-' + crypto.randomUUID().slice(0, 8),
    name = 'Synthetic road-only regression';
  await call(page, 'POST', '/api/v1/admin/parkings', {
    id,
    name,
    time_zone: 'Europe/Monaco',
    address: 'Explicit synthetic fixture',
    location: { longitude: 7.424, latitude: 43.737 },
    audience: 'demonstration',
  });
  const map = JSON.parse(readFileSync(join(work, 'road-map.json'), 'utf8')),
    settings = JSON.parse(readFileSync(join(work, 'road-settings.json'), 'utf8'));
  map.id = id + '-map';
  map.parkings[0] = { id, name };
  for (const group of ['areas', 'slots', 'cameras'])
    for (const row of map[group] ?? []) row.parking_id = id;
  settings.parkings[0].parking_id = id;
  settings.routing.graph = null;
  settings.routing.closed_edges = [];
  for (const entrance of settings.routing.entrances) entrance.node_id = null;
  const base = '/api/v1/operator/parkings/' + token(id),
    p = await call(page, 'GET', base);
  let d = await call(
    page,
    'POST',
    base + '/drafts',
    { source_utf8: JSON.stringify(map), settings_utf8: JSON.stringify(settings) },
    p.etag,
  );
  d = await call(
    page,
    'POST',
    base + '/drafts/' + d.id + '/approve',
    { sha256: d.sha256, comment: 'Synthetic road-only regression; no field approval.' },
    d.etag,
  );
  await call(page, 'POST', base + '/deployments', { draft_id: d.id, sha256: d.sha256 }, p.etag);
  await page.goto('/parking/' + token(id));
  await expect(page.locator('.connection-status')).toContainText('Updates connected', {
    timeout: 20000,
  });
  await page.locator('pv-parking-plan g.slot').click();
  await page.getByText('Or enter a starting point', { exact: true }).click();
  await page.getByLabel('Latitude', { exact: true }).fill('43.7367');
  await page.getByLabel('Longitude', { exact: true }).fill('7.4219');
  await expect(page.getByRole('button', { name: 'Plan journey', exact: true })).toBeEnabled();
  await page.getByRole('button', { name: 'Plan journey', exact: true }).click();
  await expect(page.locator('.route-result')).toContainText('Road route to the approved entrance');
  await expect(page.locator('.route-result')).toContainText('unavailable geometry');
  await expect(page.locator('pv-parking-plan .route-line')).toHaveCount(0);
  await page.locator('.route-result').scrollIntoViewIfNeeded();
  await shot(page, 'road-only-plan', info.project.name);
});
