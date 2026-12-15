import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { Availability } from '../core/availability';
import { Api, errorMessage } from '../core/api';
import { Dto, operatorPath } from '../core/models';
type Bucket = Dto<'HistoryBucket'>;
type Report = Dto<'ParkingReport'>;
export function total(rows: Bucket[]) {
  const sum = (field: keyof Dto<'Durations'>) =>
    rows.reduce((n, r) => n + Number(r.time[field] ?? 0), 0);
  const busy = sum('occupied'),
    free = sum('free'),
    known = busy + free;
  return {
    busy,
    free,
    known,
    gap: sum('gap'),
    configured: sum('configured'),
    rate: known ? (busy * 100) / known : null,
  };
}
export function chart(rows: Bucket[], key: (b: Bucket) => string) {
  const groups = new Map<string, Bucket[]>();
  for (const r of rows) {
    const k = key(r);
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k)!.push(r);
  }
  return Array.from(groups, ([name, data]) => ({ name, ...total(data) }));
}
@Component({
  selector: 'pv-statistics',
  providers: [Availability],
  templateUrl: './statistics.html',
  styleUrl: './statistics.scss',
})
export class Statistics {
  readonly parking = input.required<Dto<'OperatorParking'>>();
  readonly feed = inject(Availability);
  private api = inject(Api);
  readonly data = signal<Report | null>(null);
  readonly error = signal('');
  readonly mode = signal('');
  readonly hours = signal(168);
  readonly reload = signal(0);
  readonly selected = signal('');
  readonly source = computed(
    () => this.mode() || (this.parking().audience === 'demonstration' ? 'inferred' : 'observed'),
  );
  setSource(mode: string) {
    if (mode !== 'synthetic' && this.hours() === 720) this.hours.set(168);
    this.mode.set(mode);
  }
  readonly stats = computed(() => {
    const d = this.data();
    if (!d) return null;
    const hourly = d.buckets.filter((x) => x.kind === 'parking_hour');
    const days = d.buckets.filter((x) => x.kind === 'parking_day');
    const slots = d.buckets.filter((x) => x.kind === 'slot_day');
    const byHour = chart(hourly, (b) => b.local.slice(15, 20)).sort((a, b) =>
      a.name.localeCompare(b.name),
    );
    const ranked = byHour.filter((x) => x.rate !== null).sort((a, b) => b.rate! - a.rate!);
    const byDay = chart(days, (b) => b.local.slice(0, 14));
    const bySlot = chart(slots, (b) => b.slot).sort((a, b) => b.busy - a.busy);
    const slot = this.selected();
    const detail = d.details.filter((r) => r.slot === slot);
    const recent = detail.at(-1);
    const possible = (Date.parse(d.until) - Date.parse(d.from)) * 1000 * d.slots.length;
    const all = total(hourly);
    const archive = d.archived.filter((r) => r.kind === 'slot_day' && r.slot === slot);
    const incomplete =
      total(
        d.archived.filter(
          (r) =>
            r.kind === 'parking_hour' &&
            Date.parse(r.start) >= Date.parse(d.from) &&
            Date.parse(r.end) <= Date.parse(d.until),
        ),
      ).configured > all.configured;
    return {
      all,
      byHour,
      byDay,
      bySlot,
      peak: ranked.length > 1 ? ranked[0] : undefined,
      low: ranked.length > 1 ? ranked.at(-1) : undefined,
      detail,
      recent,
      possible,
      archive,
      incomplete,
      lastChange: detail
        .slice(1)
        .reverse()
        .find((r, i) => {
          const prev = detail[detail.length - 2 - i];
          return prev.end === r.start && prev.state !== r.state;
        }),
      one: total(slots.filter((r) => r.slot === slot)),
    };
  });
  constructor() {
    effect(() => {
      this.feed.select(this.parking().id);
      untracked(() => this.setSource(''));
      this.selected.set('');
    });
    effect((clean) => {
      const id = this.parking().id,
        mode = this.source(),
        hours = this.hours();
      this.reload();
      const abort = new AbortController();
      clean(() => abort.abort());
      this.data.set(null);
      this.error.set('');
      void this.api
        .request<Report>(operatorPath(id) + '/occupancy-history?hours=' + hours + '&mode=' + mode, {
          signal: abort.signal,
        })
        .then(({ value }) => {
          if (abort.signal.aborted || value.parking !== id) return;
          if (!value.slots.includes(this.selected())) this.selected.set(value.slots[0] ?? '');
          this.data.set(value);
        })
        .catch((e) => {
          if (!abort.signal.aborted) this.error.set(errorMessage(e));
        });
    });
  }
  increment = (n: number) => n + 1;
  elapsed = (a: string, b: string) => (Date.parse(b) - Date.parse(a)) * 1000;
  position(t: string) {
    const rows = this.stats()!.detail;
    const start = rows[0].start,
      end = rows[rows.length - 1].end;
    return (this.elapsed(start, t) * 100) / Math.max(1, this.elapsed(start, end));
  }
  pct(x: number | null) {
    return x === null ? 'No data' : x > 0 && x < 0.1 ? '<0.1%' : x.toFixed(1) + '%';
  }
  duration(us: number) {
    const s = us / 1e6;
    return s < 60
      ? s.toFixed(1) + ' s'
      : s < 3600
        ? (s / 60).toFixed(1) + ' min'
        : (s / 3600).toFixed(2) + ' h';
  }
  stamp(t: string) {
    return new Date(t).toLocaleString('en-GB', {
      timeZone: this.data()?.zone,
      timeZoneName: 'shortOffset',
    });
  }
}
