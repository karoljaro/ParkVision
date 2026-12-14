import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Availability } from './availability';
import { Api } from './api';
import type { Snapshot, SpatialMap } from './models';

class Stream {
  static instances: Stream[] = [];
  readonly listeners = new Map<string, (event: unknown) => void>();
  closed = false;
  onerror: (() => void) | null = null;
  constructor(readonly url: string) {
    Stream.instances.push(this);
  }
  addEventListener(type: string, listener: (event: unknown) => void) {
    this.listeners.set(type, listener);
  }
  close() {
    this.closed = true;
  }
  emit(type: string, value: unknown, cursor = 'opaque') {
    this.listeners.get(type)?.({ data: JSON.stringify(value), lastEventId: cursor });
  }
}
function fixture() {
  const snapshot: Snapshot = {
    schema_version: 1,
    parking_id: 'p',
    audience: 'live',
    map: { id: 'm', revision: 1 },
    configuration_revision: 1,
    map_url: '/api/v1/parkings/~cA/maps/~bQ/revisions/1',
    stream: { epoch: 'e', sequence: '1', cursor: 'opaque' },
    server_time: new Date().toISOString(),
    quality: 'live_qualified',
    coverage: { total_slots: 1, configured_slots: 1, fresh_qualified_slots: 1 },
    counts: { free: 1, occupied: 0, unknown: 0, stale: 0 },
    areas: [],
    levels: [],
    slots: [
      {
        parking_id: 'p',
        slot_id: 's',
        area_id: null,
        level_id: null,
        sector_id: null,
        state: 'free',
        qualified: true,
        effective_at: new Date().toISOString(),
        valid_until: new Date(Date.now() + 5000).toISOString(),
        remaining_ttl_ms: 5000,
        reason: null,
        estimate: null,
      },
    ],
  };
  const map: SpatialMap = {
    schema_version: 1,
    kind: 'parkvision_public_spatial_map',
    source_schema_version: 1,
    representation_version: 1,
    map: snapshot.map!,
    source_sha256: '',
    parking_id: 'p',
    audience: 'live',
    frames: [],
    areas: [],
    slots: [],
    features: [],
    representation_sha256: '',
  };
  return { snapshot, map };
}
async function settled() {
  for (let i = 0; i < 8; i++) await Promise.resolve();
}
describe('REST → matching immutable map → SSE lifecycle', () => {
  let service: Availability;
  let request: ReturnType<typeof vi.fn>;
  let doc: ReturnType<typeof fixture>;
  beforeEach(() => {
    doc = fixture();
    Stream.instances = [];
    vi.stubGlobal('EventSource', Stream);
    request = vi.fn(async (path: string) => ({
      value: path.endsWith('/availability')
        ? structuredClone(doc.snapshot)
        : structuredClone(doc.map),
      rtt: 1,
      timing: {
        wallStart: Date.now(),
        monoStart: performance.now(),
        wallEnd: Date.now(),
        monoEnd: performance.now(),
      },
      etag: null,
    }));
    TestBed.configureTestingModule({
      providers: [Availability, { provide: Api, useValue: { request } }],
    });
    service = TestBed.inject(Availability);
  });
  afterEach(() => {
    service.ngOnDestroy();
    TestBed.resetTestingModule();
    vi.unstubAllGlobals();
  });
  it('subscribes after the snapshot cursor only once the map pin matches', async () => {
    service.select('p');
    await settled();
    expect(request.mock.calls[0][0]).toBe('/api/v1/parkings/~cA/availability');
    expect(Stream.instances[0].url).toContain('after=opaque');
    expect(service.views().get('s')?.state).toBe('free');
  });
  it('never applies another parking or revision to the current plan', async () => {
    doc.map.map = { id: 'foreign', revision: 1 };
    service.select('p');
    await settled();
    expect(service.snapshot()).toBeNull();
    expect(service.views().size).toBe(0);
    expect(Stream.instances).toHaveLength(0);
  });
  it('clears positive evidence immediately on stream failure', async () => {
    service.select('p');
    await settled();
    Stream.instances[0].onerror!();
    expect(service.views().size).toBe(0);
    expect(service.snapshot()).toBeNull();
    expect(Stream.instances[0].closed).toBe(true);
  });
  for (const event of ['reset', 'map_changed'])
    it('clears positives and closes on ' + event, async () => {
      service.select('p');
      await settled();
      Stream.instances[0].emit(event, {});
      expect(service.views().size).toBe(0);
      expect(Stream.instances[0].closed).toBe(true);
    });
  it('does not renew evidence on heartbeat', async () => {
    service.select('p');
    await settled();
    const original = service.snapshot();
    Stream.instances[0].emit('heartbeat', {
      server_time: new Date(Date.now() + 10000).toISOString(),
    });
    expect(service.snapshot()).toBe(original);
  });
  it('rejects mismatching SSE id and payload cursors', async () => {
    service.select('p');
    await settled();
    const next = structuredClone(doc.snapshot);
    next.stream.sequence = '2';
    Stream.instances[0].emit('snapshot', next, 'wrong');
    expect(service.snapshot()).toBeNull();
  });
  it('rejects late replies from a previously selected parking', async () => {
    let resolve!: (value: unknown) => void;
    request.mockImplementationOnce(() => new Promise((r) => (resolve = r)));
    service.select('first');
    service.select('p');
    await settled();
    resolve({ value: { ...doc.snapshot, parking_id: 'first' }, rtt: 1 });
    await settled();
    expect(service.snapshot()?.parking_id).toBe('p');
  });
  it('clears state and disposes resources on offline', async () => {
    service.select('p');
    await settled();
    window.dispatchEvent(new Event('offline'));
    expect(service.views().size).toBe(0);
    expect(Stream.instances[0].closed).toBe(true);
  });
});
