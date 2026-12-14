import { Component, computed, effect, input, output, signal, untracked } from '@angular/core';
import { routingMatchesSnapshot } from '../core/models';
import type { Dto, Feature, SlotView, SpatialMap } from '../core/models';

@Component({
  selector: 'pv-parking-plan',
  template: `
    <div class="plan-toolbar">
      <label
        >Area & level
        <select
          [value]="area()?.id ?? ''"
          (change)="areaId.set($any($event.target).value); reset()"
        >
          @for (a of map().areas; track a.id) {
            <option [value]="a.id">
              {{ a.name }}{{ a.level_id ? ' · Level ' + a.level_id : '' }}
            </option>
          }
        </select></label
      >
      <span class="muted">{{ frame()?.kind }} · {{ frame()?.units }}</span>
      <div class="button-group">
        <button class="icon-button" type="button" aria-label="Zoom in plan" (click)="zoom(0.75)">
          +</button
        ><button class="icon-button" type="button" aria-label="Zoom out plan" (click)="zoom(1.3)">
          −</button
        ><button class="quiet" type="button" (click)="reset()">Fit plan</button>
      </div>
    </div>
    @if (features().length) {
      <svg
        class="parking-svg"
        [attr.viewBox]="viewBox()"
        role="group"
        aria-label="Interactive parking plan"
        (pointerdown)="panStart($event)"
        (pointerup)="panEnd($event)"
        (pointercancel)="drag = null"
      >
        <defs>
          <marker
            id="plan-direction"
            markerWidth="7"
            markerHeight="7"
            refX="6"
            refY="3.5"
            orient="auto"
          >
            <path d="M0,0 L7,3.5 L0,7 Z" fill="#647c90" />
          </marker>
          <pattern id="plan-dots" width="20" height="20" patternUnits="userSpaceOnUse">
            <circle cx="1" cy="1" r=".6" fill="#b9c9bc" />
          </pattern>
        </defs>
        <rect
          [attr.x]="bounds().x - bounds().w"
          [attr.y]="bounds().y - bounds().h"
          [attr.width]="bounds().w * 3"
          [attr.height]="bounds().h * 3"
          fill="url(#plan-dots)"
          opacity=".55"
        />
        @for (f of features(); track f.id) {
          <g
            [attr.class]="featureClass(f)"
            [attr.role]="f.slot_id || editable() ? 'button' : 'img'"
            [attr.tabindex]="f.slot_id || editable() ? 0 : null"
            [attr.aria-label]="featureLabel(f)"
            [attr.aria-pressed]="f.slot_id ? selected() === f.slot_id : null"
            (click)="choose(f)"
            (keydown.enter)="choose(f)"
            (keydown.space)="$event.preventDefault(); choose(f)"
          >
            <title>{{ featureLabel(f) }}</title>
            @switch (f.shape) {
              @case ('Polygon') {
                <polygon [attr.points]="points(f.coordinates)" vector-effect="non-scaling-stroke" />
              }
              @case ('LineString') {
                <polyline
                  [attr.points]="points(f.coordinates)"
                  fill="none"
                  vector-effect="non-scaling-stroke"
                />
              }
              @case ('Point') {
                <circle
                  [attr.cx]="center(f)[0]"
                  [attr.cy]="center(f)[1]"
                  [attr.r]="fontSize() * 0.65"
                  vector-effect="non-scaling-stroke"
                />
              }
            }
            @if (
              f.slot_id || f.kind === 'entrance' || f.kind === 'exit' || f.kind === 'connection'
            ) {
              <text
                [attr.x]="center(f)[0]"
                [attr.y]="center(f)[1]"
                [attr.font-size]="labelFont(f)"
                text-anchor="middle"
                dominant-baseline="central"
                pointer-events="none"
              >
                {{
                  f.slot_id
                    ? visualLabels().get(f.slot_id)
                    : f.kind === 'entrance'
                      ? '↗'
                      : f.kind === 'exit'
                        ? '↙'
                        : '↔'
                }}
              </text>
              @if (f.slot_id) {
                <text
                  [attr.x]="center(f)[0]"
                  [attr.y]="center(f)[1] + labelFont(f) * 1.1"
                  [attr.font-size]="labelFont(f) * 0.8"
                  text-anchor="middle"
                  pointer-events="none"
                >
                  {{ state(f.slot_id).symbol }}
                </text>
              }
            }
          </g>
        }
        @for (edge of graphLines(); track edge.id) {
          <polyline
            [attr.points]="edge.points"
            marker-end="url(#plan-direction)"
            [attr.class]="edge.closed ? 'graph-edge closed' : 'graph-edge'"
            fill="none"
            vector-effect="non-scaling-stroke"
          >
            <title>{{ edge.id }}{{ edge.closed ? ' · closed' : ' · directed' }}</title>
          </polyline>
        }
        @for (line of routeLines(); track $index) {
          <polyline
            [attr.points]="line"
            class="route-line"
            fill="none"
            vector-effect="non-scaling-stroke"
          />
        }
      </svg>
    } @else {
      <div class="empty-state">
        <span class="empty-symbol">P</span>
        <h3>No geometry in this area yet</h3>
        <p>Choose another area or check the parking details.</p>
      </div>
    }
    <div class="plan-foot">
      <span>Map {{ map().map.revision }} · {{ features().length }} spatial elements</span
      ><span
        >Local coordinates ·
        {{
          frame()?.axes === 'x_right_y_down' ? 'image orientation' : 'north / up as supplied'
        }}</span
      >
    </div>
    @if (crossings().length) {
      <p class="notice">
        Explicit connections between areas: {{ crossings().join(', ') }}. Each area is shown in its
        own coordinate frame.
      </p>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .plan-toolbar,
    .plan-foot {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
      padding: 16px 20px;
    }
    .plan-toolbar label {
      display: flex;
      align-items: center;
      gap: 12px;
      font-size: 12px;
      font-weight: 600;
    }
    .plan-toolbar select {
      max-width: 230px;
    }
    .plan-foot {
      font-size: 11px;
      color: var(--muted);
      border-top: 1px solid var(--line);
    }
    .parking-svg {
      width: 100%;
      height: 440px;
      background: #edf2ec;
      touch-action: pan-y;
      user-select: none;
      display: block;
    }
    .parking-svg g {
      stroke: #82978c;
      stroke-width: 1;
      fill: #dce5dc;
    }
    .parking-svg g[role='button'] {
      cursor: pointer;
    }
    .parking-svg g[role='button']:focus {
      outline: none;
      stroke: #0c4e3b;
      stroke-width: 4;
      filter: drop-shadow(0 0 3px #fff);
    }
    .parking-svg text {
      stroke: none;
      fill: #284239;
      font-weight: 700;
      font-family: inherit;
      paint-order: stroke;
      stroke: #ffffffc9;
      stroke-width: 1.5px;
      vector-effect: non-scaling-stroke;
    }
    .parking-svg .slot {
      fill: #e2e8e4;
      stroke: #a4b4aa;
    }
    .parking-svg .free {
      fill: #bde6cf;
      stroke: #237252;
    }
    .parking-svg .occupied {
      fill: #edccc2;
      stroke: #af6252;
    }
    .parking-svg .stale {
      fill: #efdfb9;
      stroke: #a77b32;
      stroke-dasharray: 4 3;
    }
    .parking-svg .unknown {
      fill: #e2e8e4;
      stroke-dasharray: 2 2;
    }
    .parking-svg .estimate-free {
      fill: #d0def5;
      stroke: #597ba7;
      stroke-dasharray: 4 3;
    }
    .parking-svg .estimate-occupied,
    .parking-svg .held {
      fill: #e2d7ee;
      stroke: #8d6fa9;
      stroke-dasharray: 4 3;
    }
    .parking-svg .selected {
      stroke: #133f30;
      stroke-width: 4;
    }
    .parking-svg .boundary {
      fill: none;
      stroke: #748a74;
      stroke-width: 2;
    }
    .parking-svg .driveable {
      fill: #d7dfd4;
      stroke: none;
    }
    .parking-svg .lane {
      fill: none;
      stroke: #849584;
      stroke-width: 2;
    }
    .parking-svg .obstacle {
      fill: #9da99c;
      stroke: #657365;
    }
    .parking-svg .entrance,
    .parking-svg .exit,
    .parking-svg .connection {
      fill: #e7ecd2;
      stroke: #697a42;
    }
    .graph-edge {
      stroke: #8799ae;
      stroke-width: 2;
      stroke-dasharray: 5 5;
      pointer-events: none;
    }
    .graph-edge.closed {
      stroke: #a73333;
      stroke-dasharray: 2 3;
    }
    .route-line {
      stroke: #176344;
      stroke-width: 6;
      stroke-linecap: round;
      stroke-linejoin: round;
      pointer-events: none;
      filter: drop-shadow(0 2px 2px #fff);
    }
    @media (max-width: 700px) {
      .parking-svg {
        height: 340px;
      }
      .plan-toolbar {
        padding: 12px;
      }
      .plan-foot {
        font-size: 10px;
      }
    }
  `,
})
export class ParkingPlan {
  readonly map = input.required<SpatialMap>();
  readonly views = input(new Map<string, SlotView>());
  readonly selected = input<string | null>(null);
  readonly editable = input(false);
  readonly route = input<Dto<'RoutePoint'>[]>([]);
  readonly topology = input<Dto<'RoutingCapabilities'> | null>(null);
  readonly configurationRevision = input<number | string | null>(null);
  private readonly matchingTopology = computed(() =>
    routingMatchesSnapshot(this.topology(), {
      parking_id: this.map().parking_id,
      map: this.map().map,
      configuration_revision: this.configurationRevision(),
    })
      ? this.topology()
      : null,
  );
  readonly graphPreview = input<Dto<'PublicRouteGraph'> | null>(null);
  readonly closedEdges = input<string[]>([]);
  readonly slotSelected = output<string>();
  readonly featureSelected = output<Feature>();
  readonly areaId = signal('');
  readonly viewport = signal<{ x: number; y: number; w: number; h: number } | null>(null);
  readonly area = computed(
    () => this.map().areas.find((a) => a.id === this.areaId()) ?? this.map().areas[0],
  );
  readonly frame = computed(() => this.map().frames.find((f) => f.id === this.area()?.frame_id));
  readonly features = computed(() =>
    this.map()
      .features.filter((f) => f.area_id === this.area()?.id)
      .sort((a, b) => Number(a.kind === 'slot') - Number(b.kind === 'slot')),
  );
  readonly bounds = computed(() => {
    const points = this.features().flatMap((f) => f.coordinates.map((p) => this.xy(p)));
    const xs = points.map((p) => p[0]),
      ys = points.map((p) => p[1]);
    const x = xs.length ? Math.min(...xs) : 0,
      y = ys.length ? Math.min(...ys) : 0;
    const maxX = xs.length ? Math.max(...xs) : 1,
      maxY = ys.length ? Math.max(...ys) : 1;
    const pad = Math.max(maxX - x, maxY - y, 1) * 0.1;
    return { x: x - pad, y: y - pad, w: maxX - x + 2 * pad, h: maxY - y + 2 * pad };
  });
  private readonly viewportIdentity = computed(() =>
    JSON.stringify([
      this.map().parking_id,
      this.map().map.id,
      this.map().map.revision,
      this.area()?.id,
      this.frame(),
    ]),
  );
  constructor() {
    effect(() => {
      this.viewportIdentity();
      untracked(() => {
        this.reset();
        this.drag = null;
      });
    });
  }
  readonly visualLabels = computed(() => {
    const slots = [...this.map().slots].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
    const candidates = slots.map((s) => {
      const label = s.label || s.id;
      return /^[\p{L}\p{N}_-]{1,8}$/u.test(label) ? label : (s.id.match(/(\d+)$/)?.[1] ?? '');
    });
    // Use source labels/suffixes only if all are unambiguous. Otherwise use a
    // stable, visibly distinct plan index; full source identities remain accessible.
    const unique = candidates.every(Boolean) && new Set(candidates).size === slots.length;
    return new Map(
      slots.map((slot, i) => [
        slot.id,
        unique ? candidates[i] : '#' + String(i + 1).padStart(2, '0'),
      ]),
    );
  });
  labelFont(feature: Feature) {
    if (!feature.slot_id) return this.fontSize();
    const points = feature.coordinates.map((p) => this.xy(p));
    const width = Math.max(...points.map((p) => p[0])) - Math.min(...points.map((p) => p[0]));
    const height = Math.max(...points.map((p) => p[1])) - Math.min(...points.map((p) => p[1]));
    const label = this.visualLabels().get(feature.slot_id) ?? '';
    return Math.max(
      0.001,
      Math.min(this.fontSize() * 1.5, width / (Math.max(label.length, 1) * 0.7 + 1), height / 2.8),
    );
  }
  readonly viewBox = computed(() => {
    const b = this.viewport() ?? this.bounds();
    return `${b.x} ${b.y} ${b.w} ${b.h}`;
  });
  readonly fontSize = computed(() => Math.max(this.bounds().w, this.bounds().h) / 40);
  readonly graphLines = computed(() => {
    const cap = this.matchingTopology(),
      graph = cap?.graph ?? this.graphPreview();
    if(graph?.weight_units==="relative" && this.frame()?.kind==="image")return [];
    return (graph?.edges ?? []).flatMap((edge) => {
      const a = graph!.nodes.find((n) => n.id === edge.from),
        b = graph!.nodes.find((n) => n.id === edge.to);
      return a && b && a.area_id === this.area()?.id && b.area_id === a.area_id
        ? [
            {
              id: edge.id,
              points: this.points([a.point, b.point]),
              closed: (cap?.closed_edges ?? this.closedEdges()).includes(edge.id),
            },
          ]
        : [];
    });
  });
  readonly crossings = computed(() => {
    const graph = this.matchingTopology()?.graph ?? this.graphPreview();
    return (graph?.edges ?? [])
      .filter(
        (e) =>
          graph!.nodes.find((n) => n.id === e.from)?.area_id !==
          graph!.nodes.find((n) => n.id === e.to)?.area_id,
      )
      .map((e) => e.id);
  });
  readonly routeLines = computed(() => {
    const points = this.route();
    const lines: string[] = [];
    for (let i = 1; i < points.length; i++) {
      const a = points[i - 1],
        b = points[i];
      if (
        a.area_id === this.area()?.id &&
        b.area_id === a.area_id &&
        a.frame_id === b.frame_id &&
        a.level_id === b.level_id
      )
        lines.push(this.points([a.point, b.point]));
    }
    return lines;
  });
  drag: { x: number; y: number } | null = null;
  xy(point: (number | string)[]) {
    return [
      Number(point[0]),
      Number(point[1]) * (this.frame()?.axes === 'x_right_y_down' ? 1 : -1),
    ];
  }
  points(points: (number | string)[][]) {
    return points.map((p) => this.xy(p).join(',')).join(' ');
  }
  center(feature: Feature) {
    const points = feature.coordinates.map((p) => this.xy(p));
    return [
      points.reduce((s, p) => s + p[0], 0) / points.length,
      points.reduce((s, p) => s + p[1], 0) / points.length,
    ];
  }
  state(id: string): SlotView {
    return (
      this.views().get(id) ?? { state: 'unknown', label: 'Unknown', symbol: '?', eligible: false }
    );
  }
  slotLabel(id: string) {
    return this.map().slots.find((s) => s.id === id)?.label ?? id;
  }
  featureClass(f: Feature) {
    return `${f.kind} ${f.slot_id ? this.state(f.slot_id).state : ''} ${f.slot_id && this.selected() === f.slot_id ? 'selected' : ''}`;
  }
  featureLabel(f: Feature) {
    return f.slot_id
      ? `${this.slotLabel(f.slot_id)} · ID ${f.slot_id} · ${this.state(f.slot_id).label}`
      : `${f.kind} · ${f.provenance.status}`;
  }
  choose(f: Feature) {
    if (this.drag) return;
    if (f.slot_id) this.slotSelected.emit(f.slot_id);
    if (this.editable()) this.featureSelected.emit(f);
  }
  zoom(factor: number) {
    const b = this.viewport() ?? this.bounds();
    this.viewport.set({
      x: b.x + (b.w * (1 - factor)) / 2,
      y: b.y + (b.h * (1 - factor)) / 2,
      w: b.w * factor,
      h: b.h * factor,
    });
  }
  reset() {
    this.viewport.set(null);
  }
  panStart(event: PointerEvent) {
    if (event.target instanceof SVGSVGElement || event.target instanceof SVGRectElement)
      this.drag = { x: event.clientX, y: event.clientY };
  }
  panEnd(event: PointerEvent) {
    if (!this.drag) return;
    const svg = event.currentTarget as SVGSVGElement,
      rect = svg.getBoundingClientRect(),
      b = this.viewport() ?? this.bounds();
    this.viewport.set({
      ...b,
      x: b.x - ((event.clientX - this.drag.x) * b.w) / rect.width,
      y: b.y - ((event.clientY - this.drag.y) * b.h) / rect.height,
    });
    this.drag = null;
  }
}
