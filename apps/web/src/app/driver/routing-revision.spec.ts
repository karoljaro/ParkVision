import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { ActivatedRoute, provideRouter } from '@angular/router';
import { signal } from '@angular/core';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Api } from '../core/api';
import { Availability } from '../core/availability';
import { Driver } from './driver';
import { ParkingPlan } from '../maps/parking-plan';
import type { Dto, Parking, Snapshot, SpatialMap } from '../core/models';
const reply = (value: unknown) => ({ value, etag: null, rtt: 0 });
function map(revision = 1, parking = 'p'): SpatialMap {
  return {
    parking_id: parking,
    audience: 'demonstration',
    map: { id: 'm', revision },
    areas: [{ id: 'a', frame_id: 'f', name: 'Area' }],
    frames: [{ id: 'f', axes: 'x_right_y_up', kind: 'metric', units: 'metre' }],
    slots: [{ id: 's', parking_id: parking, label: 's' }],
    features: [
      {
        id: 'slot',
        kind: 'slot',
        shape: 'Polygon',
        area_id: 'a',
        slot_id: 's',
        coordinates: [
          [0, 0],
          [2, 0],
          [2, 2],
          [0, 2],
        ],
        provenance: { status: 'inferred', extrapolated: false },
      },
    ],
  } as SpatialMap;
}
function snapshot(revision = 1, config = revision, parking = 'p'): Snapshot {
  return {
    parking_id: parking,
    audience: 'demonstration',
    map: { id: 'm', revision },
    configuration_revision: config,
    stream: { epoch: 'e', sequence: '1', cursor: 'c' },
    slots: [],
  } as unknown as Snapshot;
}
function cap(
  revision = 1,
  config = revision,
  graph = true,
  parking = 'p',
): Dto<'RoutingCapabilities'> {
  return {
    parking_id: parking,
    pins: {
      map_id: 'm',
      map_revision: revision,
      configuration_revision: config,
      map_sha256: 'source',
      settings_sha256: 'settings',
    },
    map_url: '/api/v1/map',
    status: graph ? 'available' : 'road_only',
    entrances: [
      {
        feature_id: 'entry',
        node_id: graph ? 'entry' : null,
        enabled: true,
        road_location: { longitude: 7.42, latitude: 43.73 },
        bearing: 0,
        bearing_range: 180,
        approach: 'unrestricted',
        snap_radius_m: 30,
      },
    ],
    closed_edges: [],
    graph_sha256: graph ? 'graph' : null,
    graph: graph
      ? {
          weight_units: 'metre',
          nodes: [
            { id: 'entry', area_id: 'a', point: [0, 0], kind: 'entrance', slot_id: null },
            { id: 'slot', area_id: 'a', point: [1, 1], kind: 'slot_access', slot_id: 's' },
          ],
          edges: [{ id: 'edge', from: 'entry', to: 'slot', cost: 1, status: 'inferred' }],
        }
      : null,
  } as Dto<'RoutingCapabilities'>;
}
async function setup(initial = cap()) {
  let current = initial;
  const availability = {
    snapshot: signal<Snapshot | null>(null),
    map: signal<SpatialMap | null>(null),
    views: signal(new Map()),
    status: signal('Connected'),
    transport: signal('connected'),
    audience: signal('demonstration'),
    select: vi.fn((id: string) => {
      availability.snapshot.set(snapshot(1, 1, id));
      availability.map.set(map(1, id));
    }),
  };
  const request = vi.fn(
    async (
      path: string,
      _options?: unknown,
    ): Promise<{ value: unknown; etag: null; rtt: number }> =>
      reply(path.endsWith('/routing') ? current : { items: [], next_cursor: null }),
  );
  TestBed.configureTestingModule({
    providers: [
      { provide: Api, useValue: { request } },
      provideRouter([]),
      { provide: ActivatedRoute, useValue: { snapshot: { paramMap: new Map() } } },
    ],
  });
  TestBed.overrideComponent(Driver, {
    set: { providers: [{ provide: Availability, useValue: availability }] },
  });
  const fixture = TestBed.createComponent(Driver),
    driver = fixture.componentInstance;
  const settle = async () => {
    fixture.detectChanges();
    for (let i = 0; i < 20; i++) await Promise.resolve();
    fixture.detectChanges();
    await fixture.whenStable();
  };
  await settle();
  driver.parkings.set(
    ['p', 'q'].map(
      (id) => ({ id, name: id, coverage: { total_slots: 1 }, quality: 'demonstration' }) as Parking,
    ),
  );
  await driver.choose('p', false);
  driver.selectSlot('s');
  await settle();
  return {
    driver,
    fixture,
    availability,
    request,
    settle,
    setCap: (value: Dto<'RoutingCapabilities'>) => (current = value),
    plan: () =>
      fixture.debugElement.query(By.directive(ParkingPlan)).componentInstance as ParkingPlan,
    button: () =>
      fixture.nativeElement.querySelector('button[aria-label="Get directions"]') as HTMLButtonElement | null,
  };
}
afterEach(() => {
  TestBed.resetTestingModule();
  vi.restoreAllMocks();
});
describe('IR-M6-R01 routing follows configuration pins', () => {
  it('withdraws old topology while loading and permits road-only after graph removal without reselection', async () => {
    const s = await setup();
    expect(s.plan().graphLines()).toHaveLength(1);
    expect(s.button()?.disabled).toBe(false);
    let release!: (v: ReturnType<typeof reply>) => void;
    s.request.mockImplementationOnce(() => new Promise((r) => (release = r)));
    s.availability.snapshot.set(snapshot(2));
    s.availability.map.set(map(2));
    await s.settle();
    expect(s.plan().graphLines()).toHaveLength(0);
    expect(s.driver.capabilities()).toBeNull();
    expect(s.button()).toBeNull();
    release(reply(cap(2, 2, false)));
    await s.settle();
    expect(s.driver.slot()).toBe('s');
    expect(s.button()?.disabled).toBe(false);
    expect(s.plan().graphLines()).toHaveLength(0);
  });
  it('adds a graph on revision change and keeps road access independent of UNKNOWN spaces', async () => {
    const s = await setup(cap(1, 1, false));
    expect(s.button()?.disabled).toBe(false);
    s.setCap(cap(2));
    s.availability.snapshot.set(snapshot(2));
    s.availability.map.set(map(2));
    await s.settle();
    expect(s.plan().graphLines()).toHaveLength(1);
    expect(s.button()?.disabled).toBe(false);
  });
  it('refreshes closures on configuration-only changes; occupancy does not fetch again or reset zoom', async () => {
    const s = await setup();
    s.plan().zoom(0.75);
    const zoom = s.plan().viewBox();
    const next = cap(1, 2);
    next.closed_edges = ['edge'];
    s.setCap(next);
    s.availability.snapshot.set(snapshot(1, 2));
    await s.settle();
    expect(s.plan().graphLines()[0].closed).toBe(true);
    expect(s.plan().viewBox()).toBe(zoom);
    const calls = s.request.mock.calls.length;
    s.availability.snapshot.set({
      ...snapshot(1, 2),
      stream: { epoch: 'e', sequence: '2', cursor: 'next' },
    });
    s.availability.views.set(new Map());
    await s.settle();
    expect(s.request.mock.calls.length).toBe(calls);
    expect(s.plan().viewBox()).toBe(zoom);
  });
  it('aborts and ignores a late reply from an older revision', async () => {
    const s = await setup();
    let release!: (v: ReturnType<typeof reply>) => void;
    s.request.mockImplementationOnce(() => new Promise((r) => (release = r)));
    s.availability.snapshot.set(snapshot(2));
    s.availability.map.set(map(2));
    await s.settle();
    const options = s.request.mock.calls.at(-1)![1] as { signal: AbortSignal };
    s.setCap(cap(3));
    s.availability.snapshot.set(snapshot(3));
    s.availability.map.set(map(3));
    await s.settle();
    release(reply(cap(2)));
    await s.settle();
    expect(options.signal.aborted).toBe(true);
    expect(s.driver.capabilities()?.pins.map_revision).toBe(3);
  });
  it('cannot apply a previous parking response after selection changes', async () => {
    const s = await setup();
    let release!: (v: ReturnType<typeof reply>) => void;
    s.request.mockImplementationOnce(() => new Promise((r) => (release = r)));
    s.availability.snapshot.set(snapshot(2));
    s.availability.map.set(map(2));
    await s.settle();
    s.setCap(cap(1, 1, false, 'q'));
    await s.driver.choose('q', false);
    await s.settle();
    release(reply(cap(2)));
    await s.settle();
    expect(s.driver.capabilities()?.parking_id).toBe('q');
  });
  for (const failure of ['wrong pins', 'network failure'])
    it('clears stale capabilities on ' + failure, async () => {
      const s = await setup();
      if (failure === 'wrong pins') s.setCap(cap(3));
      else s.request.mockRejectedValueOnce(Error('unavailable'));
      s.availability.snapshot.set(snapshot(2));
      s.availability.map.set(map(2));
      await s.settle();
      expect(s.driver.capabilities()).toBeNull();
      expect(s.plan().graphLines()).toHaveLength(0);
      expect(s.button()).toBeNull();
    });
  it('renderer rejects mismatching parking, map and configuration pins', () => {
    const f = TestBed.createComponent(ParkingPlan);
    f.componentRef.setInput('map', map(2));
    f.componentRef.setInput('configurationRevision', 2);
    for (const topology of [cap(1), cap(2, 1), cap(2, 2, true, 'q')]) {
      f.componentRef.setInput('topology', topology);
      f.detectChanges();
      expect(f.componentInstance.graphLines()).toHaveLength(0);
    }
  });
});
