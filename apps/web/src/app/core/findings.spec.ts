import { TestBed } from '@angular/core/testing';
import { provideRouter, Router, ActivatedRoute } from '@angular/router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { signal } from '@angular/core';
import { Api } from './api';
import { Availability } from './availability';
import { Workspace } from '../operator/workspace';
import { Driver } from '../driver/driver';
import { ParkingPlan } from '../maps/parking-plan';
import { Security } from '../auth/security';
import type { Dto, SpatialMap, Parking } from './models';
const flush = async () => {
  for (let i = 0; i < 30; i++) await Promise.resolve();
};
const reply = (value: unknown) => ({
  value,
  etag: null,
  rtt: 0,
  timing: {
    wallStart: Date.now(),
    monoStart: performance.now(),
    wallEnd: Date.now(),
    monoEnd: performance.now(),
  },
});
function workspace(request = vi.fn(async (_path: string) => reply([]))) {
  TestBed.configureTestingModule({ providers: [{ provide: Api, useValue: { request } }] });
  return { w: TestBed.runInInjectionContext(() => new Workspace()), request };
}
afterEach(() => {
  TestBed.resetTestingModule();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
describe('IR-M6 findings regression', () => {
  for (const audience of ['live', 'demonstration'])
    it('IR01 suspend in pending GET: ' + audience, async () => {
      let wall = 1700000000000;
      vi.spyOn(Date, 'now').mockImplementation(() => wall);
      vi.spyOn(performance, 'now').mockReturnValue(1000);
      const until = new Date(wall + 5000).toISOString();
      const snapshot = {
        parking_id: 'p',
        audience,
        map: null,
        configuration_revision: 1,
        map_url: null,
        stream: { epoch: 'e', sequence: '1', cursor: 'c' },
        server_time: new Date(wall).toISOString(),
        slots: [
          {
            parking_id: 'p',
            slot_id: 's',
            state: audience === 'live' ? 'free' : 'unknown',
            qualified: audience === 'live',
            valid_until: until,
            remaining_ttl_ms: 5000,
            estimate:
              audience === 'live'
                ? null
                : {
                    state: 'free',
                    status: 'confirmed',
                    trust_mode: 'demonstration',
                    valid_until: until,
                    remaining_ttl_ms: 5000,
                  },
          },
        ],
      };
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => {
          wall += 6000;
          return new Response(JSON.stringify(snapshot), { status: 200 });
        }),
      );
      vi.stubGlobal(
        'EventSource',
        class {
          addEventListener() {}
          close() {}
        },
      );
      TestBed.configureTestingModule({ providers: [Api, Availability] });
      const a = TestBed.inject(Availability);
      a.select('p');
      await flush();
      expect([...a.views().values()].some((v) => v.eligible)).toBe(false);
      a.ngOnDestroy();
    });
  it('IR02 offline invalidates cards and delayed replies', async () => {
    let resolve!: (v: unknown) => void;
    const request = vi.fn((path: string) =>
      path.includes('/availability')
        ? new Promise((r) => (resolve = r))
        : Promise.resolve(reply({ items: [], next_cursor: null })),
    );
    const a = {
      snapshot: signal(null),
      views: signal(new Map()),
      map: signal(null),
      select: vi.fn(),
    };
    TestBed.configureTestingModule({
      providers: [
        { provide: Api, useValue: { request } },
        { provide: Availability, useValue: a },
        provideRouter([]),
        { provide: ActivatedRoute, useValue: { snapshot: { paramMap: new Map() } } },
      ],
    });
    const d = TestBed.runInInjectionContext(() => new Driver());
    await flush();
    d.parkings.set([{ id: 'p' } as Parking]);
    d.selected.set({ id: 'p', coverage: { total_slots: 1 } } as Parking);
    const loading = Reflect.get(d, 'loadCards').call(d);
    window.dispatchEvent(new Event('offline'));
    resolve(
      reply({
        parking_id: 'p',
        server_time: new Date().toISOString(),
        stream: { sequence: '1' },
        slots: [
          {
            slot_id: 's',
            qualified: true,
            state: 'free',
            remaining_ttl_ms: 20000,
            valid_until: new Date(Date.now() + 20000).toISOString(),
          },
        ],
      }),
    );
    await loading;
    Reflect.get(d, 'clockTick').call(d);
    expect(d.counts().size).toBe(0);
    expect(d.unknown()).toBe(1);
    d.ngOnDestroy();
  });
  it('IR01 routes reject an uncertain request clock without accepting a travel plan', async () => {
    const request = vi.fn(async (path: string) =>
      path.includes('/routing/routes')
        ? {
            ...reply({
              status: 'route',
              internal: { status: 'route' },
              server_time: new Date().toISOString(),
              valid_until: new Date(Date.now() + 20000).toISOString(),
              revalidation_token: 'original',
            }),
            timing: {
              wallStart: Date.now() - 6000,
              wallEnd: Date.now(),
              monoStart: performance.now(),
              monoEnd: performance.now(),
            },
          }
        : reply({ items: [], next_cursor: null }),
    );
    const a = {
      snapshot: signal(null),
      views: signal(new Map()),
      map: signal(null),
      select: vi.fn(),
    };
    TestBed.configureTestingModule({
      providers: [
        { provide: Api, useValue: { request } },
        { provide: Availability, useValue: a },
        provideRouter([]),
        { provide: ActivatedRoute, useValue: { snapshot: { paramMap: new Map() } } },
      ],
    });
    const d = TestBed.runInInjectionContext(() => new Driver());
    await flush();
    d.selected.set({ id: 'p' } as Parking);
    d.latitude = '43.73';
    d.longitude = '7.42';
    await d.plan();
    expect(d.routePlan()).toBeNull();
    expect(d.routeStatus()).toContain('Request clock interrupted');
    d.ngOnDestroy();
  });
  it('IR03 unsaved package edits invalidate confirmation and block approval', async () => {
    const { w, request } = workspace();
    await flush();
    w.parking.set({ id: 'p' } as Dto<'OperatorParking'>);
    w.source.set('{}');
    w.settings.set('{}');
    w.draft.set({
      id: 'd',
      source_utf8: '{}',
      settings_utf8: '{}',
      runtime_package: { sha256: 'old' },
      approval: null,
    } as Dto<'DraftDto'>);
    w.package = {
      agent_id: 'saved',
      source_profile_sha256: 'a'.repeat(64),
      mode: 'paced',
      source_class: 'demonstration',
      cameras: [],
      slots: [],
    };
    w.confirmed = true;
    w.comment = 'Reviewed';
    w.package = { ...w.package, agent_id: 'unsaved' };
    expect(w.confirmed).toBe(false);
    w.confirmed = true;
    w.approve();
    await flush();
    expect(request.mock.calls.some((c) => c[0].endsWith('/approve'))).toBe(false);
    w.ngOnDestroy();
  });
  it('IR04 switch clears command; command error retains deployments', async () => {
    const request = vi.fn(async (path: string) => {
      if (path.endsWith('/deployments'))
        return reply([{ id: 'deployment-B', catalog_status: 'active' }]);
      if (path.includes('/commands/')) throw Error('not found');
      if (path.endsWith('/parkings') || path.endsWith('/drafts') || path.endsWith('/cameras'))
        return reply([]);
      return reply({ id: 'B' });
    });
    const { w } = workspace(request);
    await flush();
    w.command = { id: 'A', status: 'pending' } as Dto<'CommandDto'>;
    await w.select('B');
    expect(w.command).toBeNull();
    w.command = { id: 'B', status: 'pending' } as Dto<'CommandDto'>;
    await w.refreshRuntime();
    expect(w.deployments()[0]?.id).toBe('deployment-B');
    w.ngOnDestroy();
  });
  it('IR07 actual viewport follows revision, occupancy preserves zoom', () => {
    const f = TestBed.createComponent(ParkingPlan);
    const map = {
      parking_id: 'p',
      map: { id: 'm', revision: 1 },
      areas: [],
      frames: [],
      features: [],
      slots: [],
    } as unknown as SpatialMap;
    f.componentRef.setInput('map', map);
    f.detectChanges();
    f.componentInstance.zoom(0.75);
    const zoom = f.componentInstance.viewBox();
    f.componentRef.setInput('views', new Map());
    f.detectChanges();
    expect(f.componentInstance.viewBox()).toBe(zoom);
    f.componentRef.setInput('map', { ...map, map: { id: 'm', revision: 2 } });
    f.detectChanges();
    expect(f.componentInstance.viewport()).toBeNull();
  });
  it('IR09 password response clears session and redirects', async () => {
    TestBed.configureTestingModule({ providers: [Api, provideRouter([])] });
    const api = TestBed.inject(Api),
      router = TestBed.inject(Router);
    api.session.set({ username: 'user', role: 'operator' } as Dto<'UserSession'>);
    vi.spyOn(api, 'request').mockResolvedValue(
      reply({ status: 'password_changed_sign_in_required' }),
    );
    const navigate = vi.spyOn(router, 'navigate').mockResolvedValue(true);
    const s = TestBed.runInInjectionContext(() => new Security());
    s.changePassword();
    await flush();
    expect(api.session()).toBeNull();
    expect(navigate).toHaveBeenCalledWith(['/login']);
  });
});
