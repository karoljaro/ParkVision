import { Component, OnDestroy, computed, effect, inject, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router } from '@angular/router';
import { Api, errorMessage } from '../core/api';
import { Availability } from '../core/availability';
import { Freshness } from '../core/freshness';
import { requestAge } from '../core/request-clock';
import {
  Dto,
  Parking,
  RoutePlan,
  idToken,
  parkingPath,
  routingMatchesSnapshot,
} from '../core/models';
import { ParkingPlan } from '../maps/parking-plan';
import { Geography } from '../maps/geography';

@Component({
  selector: 'pv-driver',
  imports: [FormsModule, ParkingPlan, Geography],
  providers: [Availability],
  templateUrl: './driver.html',
  styleUrl: './driver.scss',
})
export class Driver implements OnDestroy {
  readonly api = inject(Api);
  readonly availability = inject(Availability);
  private router = inject(Router);
  private route = inject(ActivatedRoute);
  readonly parkings = signal<Parking[]>([]);
  readonly selected = signal<Parking | null>(null);
  readonly search = signal('');
  readonly filter = signal('all');
  readonly loading = signal(true);
  readonly error = signal('');
  readonly mode = signal<'plan' | 'geography'>('plan');
  readonly geographicLoaded = signal(false);
  readonly slot = signal<string | null>(null);
  private readonly loadedCapabilities = signal<Dto<'RoutingCapabilities'> | null>(null);
  readonly capabilities = computed(() => {
    const snapshot = this.availability.snapshot();
    const loaded = this.loadedCapabilities();
    return snapshot?.parking_id === this.selected()?.id && routingMatchesSnapshot(loaded, snapshot)
      ? loaded
      : null;
  });
  readonly routingStatus = signal('Routing is waiting for synchronized availability.');
  private readonly routingContextKey = computed(() => {
    const snapshot = this.availability.snapshot();
    return snapshot?.parking_id === this.selected()?.id &&
      snapshot?.map &&
      snapshot.configuration_revision !== null
      ? JSON.stringify([
          snapshot.parking_id,
          snapshot.map.id,
          String(snapshot.map.revision),
          String(snapshot.configuration_revision),
        ])
      : '';
  });
  private routingGeneration = 0;
  private routingAbort?: AbortController;
  private routingRetry?: ReturnType<typeof setTimeout>;
  readonly routePlan = signal<RoutePlan | null>(null);
  readonly routeStatus = signal('');
  readonly planning = signal(false);
  readonly origin = signal<Dto<'Location'> | null>(null);
  readonly locating = signal(false);
  readonly locationMessage = signal('');
  readonly counts = signal(new Map<string, number>());
  readonly browseParkings = signal(false);
  latitude: string | number = '';
  longitude: string | number = '';
  allowDemonstration = false;
  private cards = new Map<string, Freshness>();
  private destroyed = false;
  private routeGeneration = 0;
  private routeDeadline = 0;
  private cardsLoading = false;
  private cardsGeneration = 0;
  private cardsAbort?: AbortController;
  private connected = navigator.onLine;
  private cardsSynced = 0;
  private routeClock = { wall: 0, mono: 0 };
  private lastRevalidation = 0;
  private checking = false;
  private tick = setInterval(() => this.clockTick(), 250);
  private invalidateCards() {
    this.cardsGeneration++;
    this.cardsAbort?.abort();
    this.cardsLoading = false;
    this.cards.clear();
    this.counts.set(new Map());
  }
  private visibility = () => {
    this.invalidateCards();
    this.clearRoute('Refresh the travel plan after returning.');
    if (!document.hidden) void this.loadCards();
  };
  private offline = () => {
    this.connected = false;
    this.invalidateCards();
    this.clearRoute('Offline · plan again after reconnecting.');
  };
  private online = () => {
    this.connected = navigator.onLine;
    void this.loadCards();
  };
  private pagehide = () => {
    this.invalidateCards();
    this.clearRoute('Travel plan paused.');
  };
  readonly filtered = computed(() =>
    this.parkings().filter(
      (p) =>
        (p.name + ' ' + (p.address ?? ''))
          .toLocaleLowerCase()
          .includes(this.search().toLocaleLowerCase()) &&
        (this.filter() === 'all' ||
          (this.filter() === 'geographic' && p.location !== null) ||
          (this.filter() === 'available' && (this.counts().get(p.id) ?? 0) > 0)),
    ),
  );
  readonly currentViews = computed(() => [...this.availability.views().values()]);
  readonly free = computed(() => this.currentViews().filter((s) => s.state === 'free').length);
  readonly estimates = computed(
    () => this.currentViews().filter((s) => s.state === 'estimate-free').length,
  );
  readonly occupied = computed(
    () => this.currentViews().filter((s) => s.state === 'occupied').length,
  );
  readonly unknown = computed(() => {
    const views = this.currentViews();
    const total =
      this.availability.map()?.slots.length ?? this.selected()?.coverage?.total_slots ?? 0;
    return (
      Math.max(0, Number(total) - views.length) +
      views.filter((s) => s.state === 'unknown' || s.state === 'stale').length
    );
  });
  readonly selectedView = computed(() =>
    this.slot() ? (this.availability.views().get(this.slot()!) ?? null) : null,
  );
  readonly slotLabel = computed(
    () => this.availability.map()?.slots.find((s) => s.id === this.slot())?.label ?? this.slot(),
  );

  constructor() {
    document.addEventListener('visibilitychange', this.visibility);
    window.addEventListener('offline', this.offline);
    window.addEventListener('online', this.online);
    window.addEventListener('pagehide', this.pagehide);
    window.addEventListener('pageshow', this.online);
    effect(() => {
      const key = this.routingContextKey();
      untracked(() => {
        void this.refreshRouting(key);
      });
    });
    effect(() => {
      const snap = this.availability.snapshot(),
        plan = this.routePlan(),
        views = this.availability.views();
      if (!plan) return;
      if (
        !snap ||
        snap.parking_id !== plan.parking_id ||
        snap.map?.id !== plan.pins.map_id ||
        String(snap.map?.revision) !== String(plan.pins.map_revision) ||
        String(snap.configuration_revision) !== String(plan.pins.configuration_revision)
      ) {
        this.clearRoute('The map or connection changed. Plan your journey again.');
        return;
      }
      if (plan.internal.slot_id && !views.get(plan.internal.slot_id)?.eligible) {
        this.clearRoute('Your target is no longer available. Choose a new place.');
        return;
      }
      // Revalidation uses the original token and can never extend its deadline.
      if (performance.now() - this.lastRevalidation > 5000) void this.revalidate();
    });
    void this.load();
  }
  async load() {
    this.loading.set(true);
    this.error.set('');
    try {
      const items: Parking[] = [];
      let cursor: string | null = null;
      do {
        const page: Dto<'ParkingPage'> = (
          await this.api.request<Dto<'ParkingPage'>>(
            '/api/v1/parkings?limit=100' + (cursor ? '&cursor=' + encodeURIComponent(cursor) : ''),
          )
        ).value;
        items.push(...page.items);
        cursor = page.next_cursor;
      } while (cursor && !this.destroyed);
      if (this.destroyed) return;
      this.parkings.set(items);
      const wanted = this.route.snapshot.paramMap.get('parking');
      const selected = items.find((p) => idToken(p.id) === wanted) ?? items[0];
      if (selected) void this.choose(selected.id, false);
      void this.loadCards();
    } catch (error) {
      this.error.set(errorMessage(error));
    } finally {
      this.loading.set(false);
    }
  }
  private async loadCards() {
    if (this.cardsLoading || !this.connected || !navigator.onLine || document.hidden) return;
    const generation = this.cardsGeneration;
    const abort = (this.cardsAbort = new AbortController());
    this.cardsLoading = true;
    this.cardsSynced = performance.now();
    try {
      for (let i = 0; i < this.parkings().length; i += 3) {
        if (
          this.destroyed ||
          document.hidden ||
          !this.connected ||
          generation !== this.cardsGeneration
        )
          return;
        await Promise.all(
          this.parkings()
            .slice(i, i + 3)
            .map(async (p) => {
              try {
                const r = await this.api.request<Dto<'AvailabilitySnapshot'>>(
                  parkingPath(p.id) + '/availability',
                  { signal: abort.signal },
                );
                if (
                  this.destroyed ||
                  document.hidden ||
                  !this.connected ||
                  generation !== this.cardsGeneration
                )
                  return;
                const clock = new Freshness();
                if (r.value.parking_id !== p.id) throw new Error('Availability scope mismatch');
                clock.sync(r.value, r.timing);
                this.cards.set(p.id, clock);
              } catch {
                if (generation === this.cardsGeneration) this.cards.delete(p.id);
              }
            }),
        );
      }
    } finally {
      if (generation === this.cardsGeneration) this.cardsLoading = false;
    }
  }
  async choose(id: string, navigate = true) {
    const parking = this.parkings().find((p) => p.id === id);
    if (!parking) return;
    this.selected.set(parking);
    this.slot.set(null);
    this.clearRoute('');
    this.availability.select(id);
    this.mode.set('plan');
    requestAnimationFrame(() => {
      const card = document.querySelector<HTMLElement>('.parking-card.selected');
      const container = card?.parentElement;
      if (card && container && container.scrollWidth > container.clientWidth)
        container.scrollLeft = card.offsetLeft - container.offsetLeft;
    });
    if (navigate) void this.router.navigate(['/parking', idToken(id)], { replaceUrl: true });
  }
  private async refreshRouting(key: string) {
    const generation = ++this.routingGeneration;
    this.routingAbort?.abort();
    clearTimeout(this.routingRetry);
    this.loadedCapabilities.set(null);
    if (this.routePlan() || this.planning())
      this.clearRoute('Routing configuration changed. Plan your journey again.');
    if (!key || this.destroyed) {
      this.routingStatus.set('Routing is waiting for synchronized availability.');
      return;
    }
    this.routingStatus.set('Checking the current routing configuration…');
    const id = this.selected()!.id;
    const abort = (this.routingAbort = new AbortController());
    try {
      const cap = (
        await this.api.request<Dto<'RoutingCapabilities'>>(parkingPath(id) + '/routing', {
          signal: abort.signal,
        })
      ).value;
      if (
        this.destroyed ||
        generation !== this.routingGeneration ||
        key !== this.routingContextKey()
      )
        return;
      if (!routingMatchesSnapshot(cap, this.availability.snapshot()))
        throw new Error('Routing configuration changed. Waiting for matching data.');
      this.loadedCapabilities.set(cap);
      this.routingStatus.set('');
    } catch (error) {
      if (
        this.destroyed ||
        generation !== this.routingGeneration ||
        key !== this.routingContextKey()
      )
        return;
      this.routingStatus.set('Routing unavailable · ' + errorMessage(error));
      if (!document.hidden && navigator.onLine)
        this.routingRetry = setTimeout(() => {
          if (key === this.routingContextKey()) void this.refreshRouting(key);
        }, 3000);
    }
  }
  selectSlot(id: string) {
    this.slot.set(id);
    this.clearRoute('Target changed. Plan your journey when ready.');
  }
  showGeography() {
    this.geographicLoaded.set(true);
    this.mode.set('geography');
  }
  focusJourney(event: Event) {
    event.preventDefault();
    const form = document.getElementById('journey-form');
    form?.focus();
    form?.scrollIntoView({ block: 'start' });
  }
  async locate() {
    if (!navigator.geolocation) {
      this.locationMessage.set('Geolocation is unavailable. Enter a starting point instead.');
      return;
    }
    this.locating.set(true);
    this.locationMessage.set('');
    navigator.geolocation.getCurrentPosition(
      (position) => {
        this.locating.set(false);
        this.latitude = String(position.coords.latitude);
        this.longitude = String(position.coords.longitude);
        this.setOrigin();
        this.locationMessage.set('Location is used only for this journey.');
      },
      () => {
        this.locating.set(false);
        this.locationMessage.set(
          'Location permission was denied or timed out. You can enter a starting point.',
        );
      },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 0 },
    );
  }
  setOrigin() {
    const latitude = Number(this.latitude),
      longitude = Number(this.longitude);
    if (
      !String(this.latitude).trim() ||
      !String(this.longitude).trim() ||
      !Number.isFinite(latitude) ||
      !Number.isFinite(longitude) ||
      latitude < -90 ||
      latitude > 90 ||
      longitude < -180 ||
      longitude > 180
    ) {
      this.locationMessage.set('Enter valid latitude and longitude.');
      return false;
    }
    this.origin.set({ latitude, longitude });
    this.clearRoute('Starting point changed.');
    return true;
  }
  async plan(automatic = false) {
    if (!this.selected() || this.planning() || !this.connected || !this.setOrigin()) return;
    if (automatic) this.slot.set(null);
    const generation = ++this.routeGeneration,
      id = this.selected()!.id;
    this.planning.set(true);
    this.routeStatus.set('Finding a travel plan…');
    try {
      const { value: plan, timing } = await this.api.request<RoutePlan>(
        parkingPath(id) + '/routing/routes',
        {
          method: 'POST',
          body: {
            origin: this.origin(),
            slot_id: this.slot(),
            allow_demonstration: this.allowDemonstration,
          },
        },
      );
      if (generation !== this.routeGeneration) return;
      this.routeStatus.set(this.planMessage(plan));
      if (plan.valid_until && plan.revalidation_token) {
        const remaining =
          Date.parse(plan.valid_until) - Date.parse(plan.server_time) - requestAge(timing) - 150;
        if (remaining <= 0) {
          this.routeStatus.set('The plan expired in transit. Please try again.');
          return;
        }
        this.routeDeadline = performance.now() + remaining;
        this.routeClock = { wall: Date.now(), mono: performance.now() };
        this.lastRevalidation = performance.now();
        this.routePlan.set(plan);
        if (plan.internal.slot_id) this.slot.set(plan.internal.slot_id);
        await this.revalidate();
      }
    } catch (error) {
      if (generation === this.routeGeneration) this.routeStatus.set(errorMessage(error));
    } finally {
      if (generation === this.routeGeneration) this.planning.set(false);
    }
  }
  private planMessage(plan: RoutePlan) {
    const messages: Record<string, string> = {
      route: 'Your travel plan is ready.',
      entrance_only:
        'Road route to the approved entrance. Internal route: ' +
        plan.internal.status.replaceAll('_', ' ') +
        '.',
      no_approved_entrance: 'No approved road entrance is available for this parking.',
      outside_region: 'Your starting point is outside the available road region.',
      no_route: 'No road route was found.',
      no_snap: 'A road near the starting point or entrance could not be matched.',
      osrm_unavailable: 'Road routing is temporarily unavailable.',
    };
    return messages[plan.status];
  }
  async revalidate() {
    const plan = this.routePlan();
    if (!plan?.revalidation_token || this.checking) return;
    this.checking = true;
    this.lastRevalidation = performance.now();
    try {
      const { value, timing } = await this.api.request<Dto<'RevalidationResponse'>>(
        parkingPath(plan.parking_id) + '/routing/revalidate',
        { method: 'POST', body: { token: plan.revalidation_token } },
      );
      if (this.routePlan() !== plan) return;
      requestAge(timing);
      if (value.status !== 'valid')
        this.clearRoute(
          'Plan changed: ' +
            value.status.replaceAll('_', ' ') +
            '. Choose a new target or plan again.',
        );
    } catch {
      if (this.routePlan() === plan)
        this.clearRoute('The plan could not be revalidated. Please plan again.');
    } finally {
      this.checking = false;
    }
  }
  clearRoute(message: string) {
    this.routeGeneration++;
    this.planning.set(false);
    this.routePlan.set(null);
    this.routeStatus.set(message);
  }
  private clockTick() {
    if (document.hidden || !this.connected || !navigator.onLine) return;
    if (this.parkings().length && performance.now() - this.cardsSynced > 45000)
      void this.loadCards();
    const counts = new Map<string, number>();
    for (const [id, clock] of this.cards) {
      if (clock.sound())
        counts.set(id, [...clock.views().values()].filter((s) => s.state === 'free').length);
    }
    if (this.selected()) {
      counts.delete(this.selected()!.id);
      if (this.availability.snapshot()) counts.set(this.selected()!.id, this.free());
    }
    const previous = this.counts();
    if (
      counts.size !== previous.size ||
      [...counts].some(([id, count]) => previous.get(id) !== count)
    )
      this.counts.set(counts);
    if (
      this.routePlan() &&
      (performance.now() >= this.routeDeadline ||
        Date.now() - this.routeClock.wall >= this.routeDeadline - this.routeClock.mono ||
        performance.now() < this.routeClock.mono ||
        Math.abs(Date.now() - this.routeClock.wall - (performance.now() - this.routeClock.mono)) >
          1500)
    )
      this.clearRoute('This plan expired. Refresh to check the latest target.');
    if (this.routePlan() && performance.now() - this.lastRevalidation > 5000)
      void this.revalidate();
  }
  ngOnDestroy() {
    this.destroyed = true;
    this.routeGeneration++;
    this.routingGeneration++;
    this.routingAbort?.abort();
    clearTimeout(this.routingRetry);
    clearInterval(this.tick);
    document.removeEventListener('visibilitychange', this.visibility);
    window.removeEventListener('offline', this.offline);
    window.removeEventListener('online', this.online);
    window.removeEventListener('pagehide', this.pagehide);
    window.removeEventListener('pageshow', this.online);
    this.invalidateCards();
    this.origin.set(null);
  }
}
