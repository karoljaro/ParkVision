import type { Slot, SlotView, Snapshot } from './models';
import { requestAge, type RequestTiming } from './request-clock';

const UNKNOWN: SlotView = { state: 'unknown', label: 'Unknown', symbol: '?', eligible: false };
/** Safety state is independent of the renderer. Heartbeats never touch this clock. */
export class Freshness {
  snapshot: Snapshot | null = null;
  private wall = 0;
  private mono = 0;
  private serverUpper = 0;
  private received = 0;
  private deadlines = new Map<string, number>();
  private estimateDeadlines = new Map<string, number>();

  clear() {
    this.snapshot = null;
    this.deadlines.clear();
    this.estimateDeadlines.clear();
  }
  sync(snapshot: Snapshot, timing: RequestTiming, wall = Date.now(), mono = performance.now()) {
    this.clear();
    const server = Date.parse(snapshot.server_time);
    const age = requestAge(timing, wall, mono);
    if (
      !Number.isFinite(server) ||
      !Number.isFinite(age) ||
      !/^\d+$/.test(snapshot.stream.sequence)
    )
      throw new Error('Invalid availability clock');
    this.wall = wall;
    this.mono = mono;
    this.received = mono;
    this.serverUpper = server + age + 150;
    this.apply(snapshot, mono, wall);
  }
  sound(wall = Date.now(), mono = performance.now()): boolean {
    if (!this.snapshot) return false;
    if (
      mono < this.mono ||
      mono - this.mono > 60_000 ||
      Math.abs(wall - this.wall - (mono - this.mono)) > 1500
    ) {
      this.clear();
      return false;
    }
    return true;
  }
  private upper(mono: number, wall: number) {
    return this.serverUpper + Math.max(mono - this.mono, wall - this.wall);
  }
  private apply(snapshot: Snapshot, mono: number, wall: number) {
    this.snapshot = snapshot;
    this.received = mono;
    this.deadlines.clear();
    this.estimateDeadlines.clear();
    for (const row of snapshot.slots) {
      this.deadlines.set(
        row.slot_id,
        mono +
          Math.max(
            0,
            Math.min(
              Number(row.remaining_ttl_ms) - 150,
              Date.parse(row.valid_until ?? '') - this.upper(mono, wall),
            ),
          ),
      );
      if (row.estimate)
        this.estimateDeadlines.set(
          row.slot_id,
          mono +
            Math.max(
              0,
              Math.min(
                Number(row.estimate.remaining_ttl_ms) - 150,
                Date.parse(row.estimate.valid_until) - this.upper(mono, wall),
              ),
            ),
        );
    }
  }
  event(
    snapshot: Snapshot,
    wall = Date.now(),
    mono = performance.now(),
  ): 'applied' | 'duplicate' | 'reset' {
    if (!this.sound(wall, mono) || !this.snapshot) return 'reset';
    const current = this.snapshot;
    if (
      snapshot.parking_id !== current.parking_id ||
      snapshot.audience !== current.audience ||
      snapshot.stream.epoch !== current.stream.epoch ||
      snapshot.map?.id !== current.map?.id ||
      String(snapshot.map?.revision) !== String(current.map?.revision) ||
      String(snapshot.configuration_revision) !== String(current.configuration_revision) ||
      !/^\d+$/.test(snapshot.stream.sequence)
    )
      return 'reset';
    const next = BigInt(snapshot.stream.sequence),
      previous = BigInt(current.stream.sequence);
    if (next <= previous) return 'duplicate';
    if (next !== previous + 1n) return 'reset';
    this.apply(snapshot, mono, wall);
    return 'applied';
  }
  view(row?: Slot, wall = Date.now(), mono = performance.now()): SlotView {
    if (!this.sound(wall, mono) || !row) return UNKNOWN;
    if (
      row.qualified &&
      (row.state === 'free' || row.state === 'occupied') &&
      mono < (this.deadlines.get(row.slot_id) ?? 0) &&
      Date.parse(row.valid_until ?? '') > this.upper(mono, wall)
    ) {
      return row.state === 'free'
        ? { state: 'free', label: 'Free · verified', symbol: '✓', eligible: true }
        : { state: 'occupied', label: 'Occupied', symbol: '×', eligible: false };
    }
    if (
      row.estimate &&
      mono < (this.estimateDeadlines.get(row.slot_id) ?? 0) &&
      Date.parse(row.estimate.valid_until) > this.upper(mono, wall)
    ) {
      if (row.estimate.status === 'held')
        return {
          state: 'held',
          label: 'Held estimate · demonstration',
          symbol: 'Ⅱ',
          eligible: false,
        };
      return {
        state: row.estimate.state === 'free' ? 'estimate-free' : 'estimate-occupied',
        label:
          row.estimate.state === 'free'
            ? 'Estimated free · demonstration'
            : 'Estimated occupied · demonstration',
        symbol: '~',
        eligible: row.estimate.state === 'free',
      };
    }
    return row.state === 'stale' || row.qualified || row.estimate
      ? { state: 'stale', label: 'Stale · expired', symbol: '◷', eligible: false }
      : UNKNOWN;
  }
  views(wall = Date.now(), mono = performance.now()): Map<string, SlotView> {
    const rows = this.snapshot?.slots ?? [];
    return new Map(rows.map((row) => [row.slot_id, this.view(row, wall, mono)]));
  }
}
