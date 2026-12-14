import { describe, it, expect } from 'vitest';
import { Freshness } from './freshness';
import { idToken, type Snapshot } from './models';

const server = Date.parse('2026-12-13T10:00:00Z');
function snapshot(sequence = '9007199254740993'): Snapshot {
  return {
    schema_version: 1,
    parking_id: 'p',
    audience: 'live',
    map: { id: 'm', revision: 1 },
    configuration_revision: 1,
    map_url: '/api/v1/map',
    stream: { epoch: 'e', sequence, cursor: 'opaque-' + sequence },
    server_time: new Date(server).toISOString(),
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
        effective_at: new Date(server).toISOString(),
        valid_until: new Date(server + 5000).toISOString(),
        remaining_ttl_ms: 5000,
        reason: null,
        estimate: null,
      },
    ],
  };
}
function sync(f: Freshness, s: Snapshot, rtt: number, wall = Date.now(), mono = performance.now()) {
  f.sync(
    s,
    { wallStart: wall - rtt, monoStart: mono - rtt, wallEnd: wall, monoEnd: mono },
    wall,
    mono,
  );
}
function setup() {
  const f = new Freshness(),
    s = snapshot();
  sync(f, s, 100, server + 30000, 1000);
  return { f, s };
}
describe('M3.1 safety clock and snapshot protocol', () => {
  it('uses a bounded server clock despite local clock skew', () => {
    const { f, s } = setup();
    expect(f.view(s.slots[0], server + 30000, 1000).state).toBe('free');
    expect(f.view(s.slots[0], server + 34800, 5800).state).toBe('stale');
  });
  it('subtracts the full GET RTT before showing positives', () => {
    const f = new Freshness(),
      s = snapshot();
    sync(f, s, 6000, server, 1000);
    expect(f.view(s.slots[0], server, 1000).eligible).toBe(false);
  });
  it('does not renew delayed SSE evidence', () => {
    const { f, s } = setup();
    const next = snapshot('9007199254740994');
    expect(f.event(next, server + 34500, 5500)).toBe('applied');
    expect(f.view(next.slots[0], server + 34800, 5800).state).toBe('stale');
  });
  it('detects Linux suspend where monotonic time did not advance', () => {
    const { f, s } = setup();
    expect(f.view(s.slots[0], server + 90000, 1000).state).toBe('unknown');
    expect(f.snapshot).toBeNull();
  });
  it('rejects buffered SSE after a wall clock jump', () => {
    const { f } = setup();
    expect(f.event(snapshot('9007199254740994'), server + 90000, 1000)).toBe('reset');
  });
  it('expires the clock bound and clears the cursor', () => {
    const { f } = setup();
    expect(f.sound(server + 91001, 62001)).toBe(false);
    expect(f.snapshot).toBeNull();
  });
  it('handles sequences beyond Number.MAX_SAFE_INTEGER without precision loss', () => {
    const { f } = setup();
    expect(f.event(snapshot('9007199254740994'), server + 30001, 1001)).toBe('applied');
    expect(f.event(snapshot('9007199254740994'), server + 30002, 1002)).toBe('duplicate');
  });
  it('requires a contiguous sequence even for full replacement replay', () => {
    const { f } = setup();
    expect(f.event(snapshot('9007199254740995'), server + 30001, 1001)).toBe('reset');
  });
  for (const field of ['epoch', 'map', 'configuration', 'parking', 'audience'])
    it('resynchronizes a changed ' + field, () => {
      const { f } = setup(),
        next = snapshot('9007199254740994');
      if (field === 'epoch') next.stream.epoch = 'new';
      if (field === 'map') next.map!.revision = 2;
      if (field === 'configuration') next.configuration_revision = 2;
      if (field === 'parking') next.parking_id = 'other';
      if (field === 'audience') next.audience = 'demonstration';
      expect(f.event(next, server + 30001, 1001)).toBe('reset');
    });
  it('keeps UNKNOWN out of eligible targets', () => {
    const { f, s } = setup();
    s.slots[0].qualified = false;
    s.slots[0].state = 'unknown';
    sync(f, s, 100, server, 1000);
    expect(f.view(s.slots[0], server, 1000).eligible).toBe(false);
  });
  it('keeps confirmed demonstration estimates distinct from qualified FREE', () => {
    const { f, s } = setup();
    s.slots[0].qualified = false;
    s.slots[0].state = 'unknown';
    s.slots[0].estimate = {
      state: 'free',
      status: 'confirmed',
      trust_mode: 'demonstration',
      valid_until: new Date(server + 5000).toISOString(),
      remaining_ttl_ms: 5000,
    };
    sync(f, s, 100, server, 1000);
    expect(f.view(s.slots[0], server, 1000)).toMatchObject({
      state: 'estimate-free',
      eligible: true,
      symbol: '~',
    });
    expect(f.view(s.slots[0], server + 5000, 6000).eligible).toBe(false);
  });
  it('never promotes a held estimate to a route target', () => {
    const { f, s } = setup();
    s.slots[0].qualified = false;
    s.slots[0].estimate = {
      state: 'free',
      status: 'held',
      trust_mode: 'demonstration',
      valid_until: new Date(server + 5000).toISOString(),
      remaining_ttl_ms: 5000,
    };
    sync(f, s, 100, server, 1000);
    expect(f.view(s.slots[0], server, 1000)).toMatchObject({ state: 'held', eligible: false });
  });
  it('rejects invalid server timestamps', () => {
    const f = new Freshness(),
      s = snapshot();
    s.server_time = 'invalid';
    expect(() => sync(f, s, 0)).toThrow();
    expect(f.snapshot).toBeNull();
  });
  it('never extends an absolute deadline using an oversized TTL', () => {
    const { f, s } = setup();
    s.slots[0].remaining_ttl_ms = 1000000;
    sync(f, s, 100, server, 1000);
    expect(f.view(s.slots[0], server + 5000, 6000).eligible).toBe(false);
  });
  it('clears positive evidence explicitly on disconnect', () => {
    const { f, s } = setup();
    f.clear();
    expect(f.view(s.slots[0], server + 30000, 1000).state).toBe('unknown');
  });
  it('encodes complete unicode and slash identifiers without normalizing', () => {
    expect(idToken('A/Ż')).toBe('~QS_Fuw');
    expect(idToken('é')).not.toBe(idToken('e\u0301'));
  });
});
