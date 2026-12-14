import { test, expect, type Page } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { execFileSync } from 'node:child_process';
import { createHmac } from 'node:crypto';

const work = process.env['PARKVISION_M6_WORK']!;
const fixture = JSON.parse(readFileSync(join(work, 'private.json'), 'utf8')) as Record<
  string,
  string
>;
const root = resolve(import.meta.dirname, '../../..');
const token = (id: string) => '~' + Buffer.from(id).toString('base64url');
function state(value: string, seconds = 120) {
  execFileSync(
    'python3',
    [
      join(process.env['PARKVISION_M6_HELPERS'] ?? join(root, 'tools/frontend'), 'm6_state.py'),
      '--work',
      work,
      '--state',
      value,
      '--seconds',
      String(seconds),
    ],
    { stdio: 'pipe' },
  );
}
async function login(page: Page, user = 'admin') {
  await page.goto('/login');
  await page.getByLabel('Username', { exact: true }).fill(user);
  await page
    .getByLabel('Password', { exact: true })
    .fill(fixture[user === 'admin' ? 'admin_password' : user + '_password']);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Your parking, in focus.' })).toBeVisible();
}
async function screenshot(page: Page, name: string, project: string) {
  await page.screenshot({
    path: join(work, 'evidence', name + '-' + project + '.png'),
    fullPage: true,
  });
}
function totp(key: string) {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  let bits = '';
  for (const char of key.toUpperCase().replace(/\s/g, ''))
    bits += alphabet.indexOf(char).toString(2).padStart(5, '0');
  const bytes = Buffer.from((bits.match(/.{8}/g) ?? []).map((b) => parseInt(b, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)));
  const h = createHmac('sha1', bytes).update(counter).digest(),
    offset = h[h.length - 1] & 15;
  return String((h.readUInt32BE(offset) & 0x7fffffff) % 1000000).padStart(6, '0');
}

test('recorded maps, search, keyboard selection, responsive layout and accessibility', async ({
  page,
}, info) => {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.goto('/parking/' + token('collingwood-hurontario'));
  await expect(page.getByRole('group', { name: 'Interactive parking plan' })).toBeVisible();
  await expect(page.locator('pv-parking-plan polygon')).toHaveCount(6);
  await expect(page.getByRole('heading', { name: 'Collingwood Hurontario' })).toBeVisible();
  const slot = page.locator('pv-parking-plan g[role=button]').first();
  await slot.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: /Space R/ })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Plan journey', exact: true })).toBeDisabled();
  await screenshot(page, 'driver-local-plan', info.project.name);
  const a11y = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  writeFileSync(
    join(work, 'evidence', 'accessibility-driver-' + info.project.name + '.json'),
    JSON.stringify(a11y.violations, null, 2),
  );
  expect(a11y.violations).toEqual([]);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1,
    ),
  ).toBe(true);
  await page.getByLabel('Search parking', { exact: true }).fill('not-a-parking');
  await expect(page.getByRole('heading', { name: 'No matching parking' })).toBeVisible();
  await page.getByRole('button', { name: 'Clear search' }).click();
  await expect(page.locator('.parking-card').first()).toBeVisible();
  expect(errors).toEqual([]);
});

test('geography uses backend coordinates, displays attribution and survives unavailable tiles', async ({
  page,
}, info) => {
  if (info.project.name === 'mobile')
    await page.route('https://tile.openstreetmap.org/**', (r) => r.abort());
  await page.goto('/parking/' + token('m6-road-fixture'));
  await expect(page.getByRole('group', { name: 'Interactive parking plan' })).toBeVisible();
  await page.getByRole('button', { name: '◎ Area map' }).click();
  await expect(
    page.getByTitle('Monaco route lab · synthetic fixture', { exact: true }),
  ).toBeVisible();
  await expect(page.locator('.leaflet-control-attribution')).toContainText('OpenStreetMap');
  await screenshot(page, 'geography', info.project.name);
  await page.route('https://tile.openstreetmap.org/**', (r) => r.abort());
  await page.locator('.leaflet-control-zoom-in').click();
  await expect(
    page.getByText('The background map is unavailable.', { exact: false }),
  ).toBeVisible();
  await page.getByRole('button', { name: '⌗ Parking plan' }).click();
  await expect(page.getByRole('group', { name: 'Interactive parking plan' })).toBeVisible();
});

test('real SSE, demonstration status, internal/road routing, target change and expiry', async ({
  page,
  context,
}, info) => {
  state('free');
  await page.goto('/parking/' + token('m6-road-fixture'));
  await expect(page.locator('pv-parking-plan g.estimate-free')).toHaveCount(1);
  await page.getByText('Or enter a starting point', { exact: true }).click();
  await page.getByLabel('Latitude', { exact: true }).fill('43.7367');
  await page.getByLabel('Longitude', { exact: true }).fill('7.4219');
  await page.getByLabel('Include confirmed demonstration estimates').check();
  await page.getByRole('button', { name: 'Plan journey', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Your travel plan is ready.' })).toBeVisible({
    timeout: 20000,
  });
  await expect(page.locator('.route-result')).toContainText('Target s');
  await expect(page.locator('pv-parking-plan .route-line')).toHaveCount(1);
  await screenshot(page, 'route-plan', info.project.name);
  state('occupied');
  await expect(page.locator('pv-parking-plan g.estimate-occupied')).toHaveCount(1);
  await expect(page.locator('.route-result')).toContainText('Your target is no longer available');
  await expect(page.locator('pv-parking-plan .route-line')).toHaveCount(0);
  state('held');
  await expect(page.locator('pv-parking-plan g.held')).toHaveCount(1);
  state('free', 3);
  await expect(page.locator('pv-parking-plan g.estimate-free')).toHaveCount(1);
  await expect(page.locator('pv-parking-plan g.estimate-free')).toHaveCount(0, { timeout: 10000 });
  state('free');
  await expect(page.locator('pv-parking-plan g.estimate-free')).toHaveCount(1);
  await context.setOffline(true);
  await expect(page.locator('pv-parking-plan g.estimate-free')).toHaveCount(0);
  await context.setOffline(false);
  await expect(page.locator('pv-parking-plan g.estimate-free')).toHaveCount(1, { timeout: 15000 });
  if (info.project.name === 'chromium') {
    state('free', 3);
    await expect(page.locator('pv-parking-plan g.estimate-free')).toHaveCount(1);
    const cdp = await context.newCDPSession(page);
    await cdp.send('Page.setWebLifecycleState', { state: 'frozen' });
    await new Promise((r) => setTimeout(r, 4000));
    await cdp.send('Page.setWebLifecycleState', { state: 'active' });
    await expect(page.locator('pv-parking-plan g.estimate-free')).toHaveCount(0);
    await cdp.detach();
  }
  await page.getByRole('button', { name: 'Use my current location', exact: false }).click();
  await expect(
    page.getByText(/Location permission was denied or timed out|Geolocation is unavailable/),
  ).toBeVisible({ timeout: 15000 });
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0]);
});

test('real cookie login, parking permissions, server-side scope and logout', async ({
  page,
  context,
}, info) => {
  await login(page, 'reader');
  await expect(page.getByRole('option', { name: 'Collingwood Hurontario' })).toHaveCount(1);
  await expect(page.getByRole('button', { name: 'Save parking details' })).toBeDisabled();
  const denied = await page.request.get(
    '/api/v1/operator/parkings/' + token('clearpix-school-pilot') + '/deployments',
  );
  expect(denied.status()).toBe(404);
  const visible = await page.request.get(
    '/api/v1/operator/parkings/' + token('collingwood-hurontario') + '/deployments',
  );
  expect(visible.status()).toBe(200);
  expect(await visible.json()).toEqual([]);
  const cookies = await context.cookies();
  expect(
    cookies.some(
      (c) =>
        c.name === '__Host-ParkVision.Session' && c.secure && c.httpOnly && c.sameSite === 'Strict',
    ),
  ).toBe(true);
  await screenshot(page, 'operator-readonly', info.project.name);
  if (info.project.name === 'mobile') await page.getByLabel('Open navigation').click();
  await page
    .getByRole('button', { name: 'Sign out', exact: true })
    .filter({ visible: true })
    .click();
  await expect(page.getByRole('heading', { name: 'Welcome back' })).toBeVisible();
  expect((await page.request.get('/api/v1/auth/me')).status()).toBe(401);
});

test('operator imports, edits, packages, approves and activates a real Engine revision', async ({
  page,
}, info) => {
  test.skip(
    info.project.name !== 'chromium',
    'One real CPU Engine workflow; other projects cover responsive read/security flows.',
  );
  test.setTimeout(180000);
  await login(page);
  await page.getByLabel('Operator parking').selectOption('m6-runtime-browser');
  await page.getByRole('button', { name: 'Geometry & configuration' }).click();
  const map = JSON.parse(readFileSync(join(work, 'runtime/map-2.json'), 'utf8'));
  map.id = 'm6-browser-' + crypto.randomUUID().slice(0, 8);
  writeFileSync(join(work, 'evidence/browser-runtime-map.json'), JSON.stringify(map));
  await page.getByLabel('Import SpatialMap').setInputFiles({
    name: 'synthetic-runtime-map.json',
    mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(map)),
  });
  await expect(page.getByRole('status')).toContainText('Document imported');
  await page.getByLabel('Import settings').setInputFiles(join(work, 'runtime/settings.json'));
  await expect(page.getByRole('status')).toContainText('Document imported');
  await expect(page.getByRole('group', { name: 'Interactive parking plan' })).toBeVisible();
  await page.locator('pv-parking-plan g[role=button]').first().click();
  await page.getByLabel('Orientation (degrees)').fill('0');
  await page.getByRole('button', { name: 'Apply geometry edit' }).click();
  await page.getByRole('button', { name: 'Validate draft', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('Valid draft');
  await page.getByRole('button', { name: 'Create draft', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('Draft saved');
  await page.getByLabel('Agent ID', { exact: true }).fill('m6-agent');
  await page.getByLabel('Original source profile SHA256').fill(fixture['runtime_profile_sha256']);
  await page.getByRole('button', { name: 'Add camera configuration' }).click();
  await page.getByLabel('Camera ID', { exact: true }).fill(fixture['runtime_camera_id']);
  await page.getByLabel('Configuration kind').selectOption('labelme');
  await page
    .getByLabel('Configuration file', { exact: true })
    .setInputFiles(join(work, 'runtime/configuration-2.json'));
  const authorities = page.getByLabel(/^Authority for /);
  for (let i = 0; i < (await authorities.count()); i++)
    await authorities.nth(i).selectOption(fixture['runtime_camera_id']);
  await page.getByRole('button', { name: 'Prepare runtime package', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('Runtime package prepared');
  await screenshot(page, 'operator-geometry', info.project.name);
  await page
    .getByLabel('Approval comment')
    .fill(
      'Synthetic M6 browser verification of imported geometry and exact runtime package. No field approval.',
    );
  await page.getByLabel('I reviewed this saved geometry').check();
  await page.getByRole('button', { name: 'Approve this version' }).click();
  await expect(page.getByRole('status')).toContainText('Approval recorded');
  await page.getByRole('button', { name: 'Activate approved revision' }).click();
  await expect(page.locator('.runtime-state h3')).toHaveText('active', { timeout: 100000 });
  await expect(page.locator('.pins')).toContainText('Durable commit');
  await expect(page.locator('.pins')).not.toContainText('No matching runtime observation yet');
  await screenshot(page, 'operator-runtime', info.project.name);
  const audit = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21aa'])
    .analyze();
  writeFileSync(
    join(work, 'evidence/accessibility-operator.json'),
    JSON.stringify(audit.violations, null, 2),
  );
  expect(audit.violations).toEqual([]);
  await page.reload();
  await page.getByLabel('Operator parking').selectOption('m6-runtime-browser');
  await page.getByRole('button', { name: 'Runtime & diagnostics' }).click();
  await expect(page.locator('.runtime-state h3')).toHaveText('active');
  await page.getByRole('button', { name: 'stop Engine', exact: true }).click();
  await expect(page.locator('.runtime-state h3')).toHaveText('inactive', { timeout: 15000 });
  await page.getByRole('button', { name: 'start Engine', exact: true }).click();
  await expect(page.locator('.runtime-state h3')).toHaveText('active', { timeout: 100000 });
  await page.getByRole('button', { name: 'Retry reconciliation', exact: true }).click();
  await expect(page.locator('.notice[role=status]')).toContainText('A new reconciliation attempt');
  await expect(page.locator('.runtime-state h3')).toHaveText('active', { timeout: 100000 });
  await page.getByRole('button', { name: 'Configuration history', exact: true }).click();
  await expect(page.locator('table')).toContainText('configuration observed');
  await page.getByRole('button', { name: 'Runtime & diagnostics' }).click();
  await page.getByRole('button', { name: 'stop Engine', exact: true }).click();
  await expect(page.locator('.runtime-state h3')).toHaveText('inactive');
});

test('administrator account/grant workflow, TOTP enrollment and password change', async ({
  page,
}, info) => {
  test.skip(
    info.project.name !== 'chromium',
    'One real identity workflow; other projects verify sign-in and scoped reads.',
  );
  const username = 'm6-person-' + crypto.randomUUID().slice(0, 8),
    password = 'Synthetic-M6-Account42!';
  await login(page);
  await page.goto('/admin');
  await page.getByLabel('Username', { exact: true }).fill(username);
  await page.getByLabel('Initial password').fill(password);
  await page.getByRole('button', { name: 'Create account', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('Account created');
  await page.getByLabel('Assigned parking').selectOption('collingwood-hurontario');
  await page.getByLabel('Configure', { exact: true }).check();
  await page.getByLabel('History', { exact: true }).check();
  await page.getByRole('button', { name: 'Save assignment', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('Parking assignment saved');
  await screenshot(page, 'administration', info.project.name);
  const a11y = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  writeFileSync(
    join(work, 'evidence/accessibility-admin.json'),
    JSON.stringify(a11y.violations, null, 2),
  );
  expect(a11y.violations).toEqual([]);
  await page.getByRole('button', { name: 'Remove assignment', exact: true }).click();
  await expect(page.getByRole('status')).toContainText('Parking assignment removed');
  await page.goto('/login');
  await page.getByLabel('Username', { exact: true }).fill(username);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Your parking, in focus.' })).toBeVisible();
  await page.goto('/security');
  await page.getByLabel('Current password', { exact: true }).first().fill(password);
  await page.getByRole('button', { name: 'Set up authenticator', exact: true }).click();
  await expect(page.locator('.secret-key')).toBeVisible();
  const key = (await page.locator('.secret-key').innerText()).trim();
  await page.getByLabel('Authenticator code', { exact: true }).fill(totp(key));
  await page.getByRole('button', { name: 'Enable two-factor sign-in', exact: true }).click();
  await expect(page.locator('.notice[role=status]')).toContainText('Authenticator enabled');
  await expect(page.locator('.secret-key')).toHaveCount(0);
  await page.reload();
  await expect(
    page.getByText('Authenticator enabled · two-factor sign-in is active.'),
  ).toBeVisible();
  await expect(page.getByRole('button', { name: 'Set up authenticator', exact: true })).toHaveCount(
    0,
  );
  await screenshot(page, 'account-security', info.project.name);
  await page.goto('/login');
  await page.getByLabel('Username', { exact: true }).fill(username);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('authenticator code');
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByLabel('Authenticator code', { exact: false }).fill(totp(key));
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Your parking, in focus.' })).toBeVisible();
  await page.goto('/security');
  await page
    .locator('form')
    .filter({ has: page.getByRole('button', { name: 'Change password', exact: true }) })
    .getByLabel('Current password', { exact: true })
    .fill(password);
  await page.getByLabel('New password', { exact: true }).fill('Synthetic-M6-Changed42!');
  await page.getByRole('button', { name: 'Change password', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Welcome back' })).toBeVisible();
  await expect(page.getByRole('status')).toContainText('Password changed');
  expect((await page.request.get('/api/v1/auth/me')).status()).toBe(401);
  await expect(page.getByRole('link', { name: 'Operations', exact: false })).toHaveCount(0);
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0]);
});
