import { Injectable, inject, signal, OnDestroy } from '@angular/core';
import { Api, errorMessage } from './api';
import { Freshness } from './freshness';
import { parkingPath, type SlotView, type Snapshot, type SpatialMap } from './models';

@Injectable()
export class Availability implements OnDestroy {
  private api = inject(Api);
  private clock = new Freshness();
  readonly snapshot = signal<Snapshot | null>(null);
  readonly map = signal<SpatialMap | null>(null);
  readonly views = signal(new Map<string, SlotView>());
  readonly status = signal('Choose a parking');
  readonly transport = signal<'paused' | 'connecting' | 'connected'>('paused');
  readonly audience = signal<Snapshot['audience'] | null>(null);
  private parking = '';
  private source?: EventSource;
  private generation = 0;
  private abort?: AbortController;
  private retry?: ReturnType<typeof setTimeout>;
  private lastMessage = 0;
  private synced = 0;
  private tick = setInterval(() => this.check(), 250);
  private visibility = () => {
    this.invalidate('Refreshing after background');
    if (!document.hidden) void this.sync();
  };
  private offline = () => this.invalidate('Offline · availability paused');
  private online = () => {
    void this.sync();
  };
  private pagehide = () => this.invalidate('Availability paused');

  constructor() {
    document.addEventListener('visibilitychange', this.visibility);
    window.addEventListener('offline', this.offline);
    window.addEventListener('online', this.online);
    window.addEventListener('pagehide', this.pagehide);
    window.addEventListener('pageshow', this.online);
  }
  select(id: string) {
    this.parking = id;
    this.audience.set(null);
    this.map.set(null);
    this.snapshot.set(null);
    this.invalidate('Connecting');
    void this.sync();
  }
  private invalidate(message: string) {
    this.generation++;
    this.abort?.abort();
    this.source?.close();
    this.source = undefined;
    clearTimeout(this.retry);
    this.retry = undefined;
    this.clock.clear();
    this.views.set(new Map());
    this.snapshot.set(null);
    this.status.set(message);
    this.transport.set('paused');
  }
  private check() {
    if (!this.parking || document.hidden) return;
    if (
      this.clock.snapshot &&
      (!this.clock.sound() ||
        performance.now() - this.lastMessage > 25_000 ||
        performance.now() - this.synced > 55_000)
    ) {
      this.invalidate('Reconnecting · checking freshness');
      void this.sync();
      return;
    }
    const next = this.clock.views(),
      previous = this.views();
    if (
      next.size !== previous.size ||
      [...next].some(([id, view]) => previous.get(id)?.state !== view.state)
    )
      this.views.set(next);
  }
  private recover(message: string, delay = 1200) {
    this.invalidate(message);
    if (!document.hidden && navigator.onLine)
      this.retry = setTimeout(() => {
        void this.sync();
      }, delay);
  }
  async sync() {
    if (!this.parking || document.hidden || !navigator.onLine) return;
    this.invalidate('Synchronizing');
    const generation = this.generation,
      parking = this.parking;
    this.abort = new AbortController();
    const signal = this.abort.signal;
    try {
      const { value: snapshot, timing } = await this.api.request<Snapshot>(
        parkingPath(parking) + '/availability',
        { signal },
      );
      if (generation !== this.generation) return;
      if (snapshot.parking_id !== parking) throw new Error('Availability scope mismatch');
      this.clock.sync(snapshot, timing);
      let map = this.map();
      if (
        snapshot.map_url &&
        (!map ||
          map.map.id !== snapshot.map?.id ||
          String(map.map.revision) !== String(snapshot.map?.revision))
      ) {
        map = (await this.api.request<SpatialMap>(snapshot.map_url, { signal })).value;
      }
      if (generation !== this.generation) return;
      if (
        map &&
        (map.parking_id !== parking ||
          map.audience !== snapshot.audience ||
          map.map.id !== snapshot.map?.id ||
          String(map.map.revision) !== String(snapshot.map?.revision))
      )
        throw new Error('Map revision mismatch');
      if (!this.clock.sound()) throw new Error('Clock synchronization expired');
      this.map.set(map);
      this.snapshot.set(snapshot);
      this.audience.set(snapshot.audience);
      this.views.set(this.clock.views());
      this.synced = performance.now();
      this.lastMessage = performance.now();
      this.status.set('Snapshot checked · connecting updates');
      this.transport.set('connecting');
      const source = new EventSource(
        parkingPath(parking) +
          '/availability/stream?after=' +
          encodeURIComponent(snapshot.stream.cursor),
      );
      this.source = source;
      source.onopen = () => {
        if (generation === this.generation) {
          this.transport.set('connected');
          this.status.set('Updates connected');
        }
      };
      source.addEventListener('snapshot', (event) => {
        if (generation !== this.generation) return;
        try {
          const next = JSON.parse((event as MessageEvent<string>).data) as Snapshot;
          if ((event as MessageEvent).lastEventId !== next.stream.cursor) {
            this.recover('Stream cursor changed');
            return;
          }
          const result = this.clock.event(next);
          if (result === 'reset') {
            this.recover('Map or stream changed');
            return;
          }
          this.lastMessage = performance.now();
          if (result === 'applied') {
            this.snapshot.set(next);
            this.views.set(this.clock.views());
          }
        } catch {
          this.recover('Refreshing interrupted updates');
        }
      });
      source.addEventListener('heartbeat', () => {
        if (generation === this.generation) {
          if (!this.clock.sound()) this.recover('Checking clock');
          else this.lastMessage = performance.now();
        }
      });
      for (const kind of ['reset', 'map_changed'])
        source.addEventListener(kind, () => {
          if (generation === this.generation) this.recover('Refreshing map and availability', 100);
        });
      source.onerror = () => {
        if (generation === this.generation)
          this.recover('Connection interrupted · availability paused');
      };
    } catch (error) {
      if (
        generation === this.generation &&
        !(error instanceof DOMException && error.name === 'AbortError')
      )
        this.recover(errorMessage(error), 3000);
    }
  }
  ngOnDestroy() {
    this.parking = '';
    this.invalidate('Closed');
    clearInterval(this.tick);
    document.removeEventListener('visibilitychange', this.visibility);
    window.removeEventListener('offline', this.offline);
    window.removeEventListener('online', this.online);
    window.removeEventListener('pagehide', this.pagehide);
    window.removeEventListener('pageshow', this.online);
  }
}
