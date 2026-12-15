import { test, expect, type Page } from '@playwright/test';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
const work = process.env['PARKVISION_M6_WORK']!;
const priv = JSON.parse(readFileSync(join(work, 'private.json'), 'utf8'));
const token = (id: string) => '~' + Buffer.from(id).toString('base64url');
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
      const response = await fetch(url, {
        method,
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-TOKEN': csrf,
          'Idempotency-Key': crypto.randomUUID(),
          ...(etag ? { 'If-Match': etag } : {}),
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      if (!response.ok) throw Error(method + ' ' + url + ' ' + response.status);
      return response.json();
    },
    { method, url, body, etag },
  );
}
test('IR-M6-R01 refreshes removed/added graph and closures on the open page', async ({
  page,
  browser,
}, info) => {
  test.setTimeout(150000);
  const admin = await browser.newPage({ ignoreHTTPSErrors: true, baseURL: priv.origin });
  try {
    await admin.goto('/login');
    await admin.getByLabel('Username', { exact: true }).fill('admin');
    await admin.getByLabel('Password', { exact: true }).fill(priv.admin_password);
    await admin.getByRole('button', { name: 'Sign in', exact: true }).click();
    await admin.getByLabel('Operator parking').waitFor();
    const id = 'routing-fix-' + crypto.randomUUID().slice(0, 8),
      base = '/api/v1/operator/parkings/' + token(id);
    const map = JSON.parse(readFileSync(join(work, 'road-map.json'), 'utf8')),
      settings = JSON.parse(readFileSync(join(work, 'road-settings.json'), 'utf8'));
    map.id = id + '-map';
    map.parkings[0] = { id, name: 'Synthetic routing revision regression' };
    for (const group of ['areas', 'slots', 'cameras'])
      for (const row of map[group] ?? []) row.parking_id = id;
    settings.parkings[0].parking_id = id;
    settings.routing.graph.map_id = map.id;
    const graph = structuredClone(settings.routing.graph),
      entrances = structuredClone(settings.routing.entrances);
    await call(admin, 'POST', '/api/v1/admin/parkings', {
      id,
      name: 'Synthetic routing revision regression',
      time_zone: 'Europe/Monaco',
      address: 'Explicit synthetic fixture; no field approval',
      location: { longitude: 7.424, latitude: 43.737 },
      audience: 'demonstration',
    });
    const activate = async () => {
      const p = await call(admin, 'GET', base);
      let d = await call(
        admin,
        'POST',
        base + '/drafts',
        { source_utf8: JSON.stringify(map), settings_utf8: JSON.stringify(settings) },
        p.etag,
      );
      d = await call(
        admin,
        'POST',
        base + '/drafts/' + d.id + '/approve',
        {
          sha256: d.sha256,
          comment: 'Synthetic targeted routing revision regression only; no field qualification.',
        },
        d.etag,
      );
      await call(
        admin,
        'POST',
        base + '/deployments',
        { draft_id: d.id, sha256: d.sha256 },
        p.etag,
      );
    };
    await activate();
    let hold = false,
      captured = 0;
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    const requests: string[] = [];
    page.on('request', (r) => {
      if (r.url().endsWith(token(id) + '/routing')) requests.push(r.url());
    });
    await page.route('**/api/v1/parkings/' + token(id) + '/routing', async (route) => {
      const response = await route.fetch();
      if (hold) {
        captured++;
        await gate;
      }
      await route.fulfill({ response }).catch(() => {});
    });
    await page.goto('/parking/' + token(id));
    await expect(page.locator('.graph-edge')).toHaveCount(graph.edges.length);
    await page.locator('pv-parking-plan g.slot').click();
    await expect(page.getByRole('button', { name: 'Get directions', exact: true })).toBeEnabled();
    const initial = {
      map: await page.locator('.plan-foot').innerText(),
      edges: await page.locator('.graph-edge').count(),
    };
    hold = true;
    map.revision = Number(map.revision) + 1;
    settings.routing.graph = null;
    for (const entrance of settings.routing.entrances) entrance.node_id = null;
    await activate();
    await expect(page.locator('.plan-foot')).toContainText('Map ' + map.revision);
    await expect.poll(() => captured).toBeGreaterThan(0);
    await expect(page.locator('.graph-edge')).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Get directions', exact: true })).toHaveCount(0);
    hold = false;
    release();
    await expect(page.getByRole('button', { name: 'Get directions', exact: true })).toBeEnabled();
    await expect(page.locator('pv-parking-plan g.selected')).toHaveCount(1);
    const roadOnly = await call(admin, 'GET', '/api/v1/parkings/' + token(id) + '/routing');
    expect(roadOnly.graph).toBeNull();
    await page.getByText('Or enter a starting point', { exact: true }).click();
    await page.getByLabel('Latitude', { exact: true }).fill('43.7367');
    await page.getByLabel('Longitude', { exact: true }).fill('7.4219');
    const response = page.waitForResponse(
      (r) => r.url().endsWith('/routing/routes') && r.request().method() === 'POST',
    );
    await page.getByRole('button', { name: 'Get directions', exact: true }).click();
    const route = await (await response).json();
    expect(route.status).toBe('entrance_only');
    expect(route.internal.status).toBe('not_requested');
    await page.locator('#journey-form').scrollIntoViewIfNeeded();
    await page.screenshot({
      path: join(work, 'evidence', 'routing-removed-' + info.project.name + '.png'),
    });
    await page.getByRole('button',{name:/Parking plan/}).first().click();
    // The existing immutable map/config contract requires a new map revision
    // for each settings change, even when coordinates themselves stay the same.
    map.revision = Number(map.revision) + 1;
    graph.map_revision = map.revision;
    settings.routing.graph = graph;
    settings.routing.entrances = entrances;
    await activate();
    await expect(page.locator('.graph-edge')).toHaveCount(graph.edges.length);
    await expect(page.getByRole('button', { name: 'Get directions', exact: true })).toBeEnabled();
    const fit = await page.locator('svg.parking-svg').getAttribute('viewBox');
    await page.getByRole('button', { name: 'Zoom in plan' }).click();
    settings.routing.closed_edges = [graph.edges[0].id];
    map.revision = Number(map.revision) + 1;
    graph.map_revision = map.revision;
    await activate();
    await expect(page.locator('.graph-edge.closed')).toHaveCount(1);
    expect(await page.locator('svg.parking-svg').getAttribute('viewBox')).toBe(fit);
    const final = await call(admin, 'GET', '/api/v1/parkings/' + token(id) + '/routing');
    expect(final.closed_edges).toEqual(settings.routing.closed_edges);
    await expect(page.locator('pv-parking-plan g.selected')).toHaveCount(1);
    await page.locator('pv-parking-plan').scrollIntoViewIfNeeded();
    await page.screenshot({
      path: join(work, 'evidence', 'routing-closures-' + info.project.name + '.png'),
    });
    writeFileSync(
      join(work, 'evidence', 'routing-after-' + info.project.name + '.json'),
      JSON.stringify(
        {
          classification: 'real API/SSE/OSRM with synthetic geometry and explicit test approval',
          initial,
          roadOnlyPins: roadOnly.pins,
          roadStatus: route.status,
          internalStatus: route.internal.status,
          finalPins: final.pins,
          closedEdges: final.closed_edges,
          newRevisionFitted: true,
          routingRequests: requests.length,
        },
        null,
        2,
      ),
    );
  } finally {
    await admin.close();
  }
});
