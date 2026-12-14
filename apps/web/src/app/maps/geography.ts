import {
  Component,
  ElementRef,
  OnDestroy,
  afterNextRender,
  effect,
  input,
  output,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import type * as Leaflet from 'leaflet';
import type { Dto, Parking, SlotView } from '../core/models';

@Component({
  selector: 'pv-geography',
  template: `<div #canvas class="geo-canvas" aria-label="Geographic parking map"></div>
    @if (error()) {
      <p class="notice geo-notice">
        {{ error() }} Parking details and local plans remain available.
      </p>
    }
    @if (!located().length) {
      <div class="geo-empty">
        <span class="empty-symbol">↗</span>
        <h3>Every parking has its own place</h3>
        <p>
          These parking plans have no published GPS location.<br />Explore their local plans from
          the list.
        </p>
      </div>
    }
    <div class="geo-caption">
      {{ located().length }} parking locations ·
      <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer"
        >© OpenStreetMap contributors</a
      >
    </div>`,
  styles: `
    :host {
      display: block;
      position: relative;
      min-height: 440px;
    }
    .geo-canvas {
      height: 520px;
      background: #e6ece2;
    }
    .geo-empty {
      position: absolute;
      inset: 0 0 auto;
      height: 520px;
      display: grid;
      align-content: center;
      justify-items: center;
      text-align: center;
      padding: 32px;
      background: linear-gradient(120deg, #edf2e8e8, #edf2e8f5);
      pointer-events: none;
    }
    .geo-empty h3 {
      font-size: 24px;
      margin: 18px 0 4px;
      max-width: 300px;
    }
    .geo-empty p {
      font-size: 14px;
      line-height: 1.8;
    }
    .geo-caption {
      position: relative;
      background: #ffffffed;
      padding: 8px 14px;
      z-index: 500;
      font-size: 10px;
    }
    .geo-caption a {
      color: inherit;
    }
    .geo-notice {
      position: relative;
      margin: 0;
      border-radius: 0;
      padding: 12px 16px;
    }
    @media (max-width: 700px) {
      .geo-canvas,
      .geo-empty {
        height: 380px;
      }
      :host {
        min-height: 380px;
      }
    }
  `,
})
export class Geography implements OnDestroy {
  readonly parkings = input<Parking[]>([]);
  readonly counts = input(new Map<string, number>());
  readonly origin = input<Dto<'Location'> | null>(null);
  readonly road = input<(number | string)[][]>([]);
  readonly parkingSelected = output<string>();
  readonly error = signal('');
  private readonly canvas = viewChild.required<ElementRef<HTMLElement>>('canvas');
  private lib?: typeof Leaflet;
  private map?: Leaflet.Map;
  private layer?: Leaflet.LayerGroup;
  private markers = new Map<string, Leaflet.Marker>();
  private observer?: ResizeObserver;
  private disposed = false;
  located() {
    return this.parkings().filter((p) => p.location !== null);
  }
  constructor() {
    effect(() => {
      this.parkings();
      this.origin();
      this.road();
      untracked(() => this.draw());
    });
    effect(() => {
      const counts = this.counts();
      untracked(() => {
        for (const parking of this.located()) {
          const label = document.createElement('span');
          label.textContent =
            parking.name +
            ' · ' +
            (counts.has(parking.id)
              ? counts.get(parking.id) + ' verified free'
              : 'availability unknown');
          this.markers.get(parking.id)?.setTooltipContent(label);
        }
      });
    });
    afterNextRender(async () => {
      try {
        const L = await import('leaflet/dist/leaflet-src.esm.js');
        if (this.disposed) return;
        this.lib = L;
        const map = L.map(this.canvas().nativeElement, {
          attributionControl: true,
          scrollWheelZoom: false,
        }).setView([0, 0], 2);
        this.map = map;
        L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
          maxZoom: 19,
          attribution:
            '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
        })
          .on('tileerror', () => this.error.set('The background map is unavailable.'))
          .addTo(map);
        this.layer = L.layerGroup().addTo(map);
        this.observer = new ResizeObserver(() => map.invalidateSize());
        this.observer.observe(this.canvas().nativeElement);
        this.draw();
      } catch {
        this.error.set('The geographic map could not be loaded.');
      }
    });
  }
  private draw() {
    const L = this.lib,
      map = this.map,
      layer = this.layer;
    if (!L || !map || !layer) return;
    layer.clearLayers();
    this.markers.clear();
    const bounds: Leaflet.LatLngTuple[] = [];
    for (const parking of this.located()) {
      const p: Leaflet.LatLngTuple = [
        Number(parking.location!.latitude),
        Number(parking.location!.longitude),
      ];
      bounds.push(p);
      const marker = L.marker(p, {
        icon: L.divIcon({
          className: 'parking-marker',
          html: '<span>P</span>',
          iconSize: [40, 44],
          iconAnchor: [20, 42],
        }),
        title: parking.name,
        alt: parking.name,
        keyboard: true,
      });
      const label = document.createElement('span');
      label.textContent =
        parking.name +
        ' · ' +
        (this.counts().has(parking.id)
          ? this.counts().get(parking.id) + ' verified free'
          : 'availability unknown');
      marker.bindTooltip(label);
      marker.on('click', () => this.parkingSelected.emit(parking.id));
      marker.addTo(layer);
      this.markers.set(parking.id, marker);
    }
    const origin = this.origin();
    if (origin) {
      const p: Leaflet.LatLngTuple = [Number(origin.latitude), Number(origin.longitude)];
      bounds.push(p);
      L.circleMarker(p, {
        radius: 8,
        color: '#fff',
        weight: 3,
        fillColor: '#3579be',
        fillOpacity: 1,
      })
        .bindTooltip('Your chosen starting point')
        .addTo(layer);
    }
    if (this.road().length) {
      const road = this.road().map((p) => [Number(p[1]), Number(p[0])] as Leaflet.LatLngTuple);
      L.polyline(road, { color: '#176344', weight: 5 }).addTo(layer);
      bounds.push(...road);
    }
    if (bounds.length) map.fitBounds(bounds, { padding: [55, 55], maxZoom: 16 });
  }
  ngOnDestroy() {
    this.disposed = true;
    this.observer?.disconnect();
    this.map?.remove();
  }
}
