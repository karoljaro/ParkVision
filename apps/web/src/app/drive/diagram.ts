import { Component, computed, input } from '@angular/core';
import { Dto, SpatialMap, SlotView } from '../core/models';
export function slotName(id: string | null | undefined, map: SpatialMap | null) {
  const i = map?.slots.findIndex((s) => s.id === id) ?? -1;
  const name = map?.slots[i]?.label ?? '';
  return /^[A-Z]{0,2}[- ]?\d{1,4}$/i.test(name) ? name : 'P' + (i + 1).toString().padStart(2, '0');
}
@Component({
  selector: 'pv-diagram',
  template: `
    @for (group of groups(); track group.id) {
      @if (groups().length > 1) {
        <h3>{{ group.title }}</h3>
      }
      <svg [attr.viewBox]="group.box" role="img" aria-label="Parking route from the entrance">
        @for (shape of group.features; track $index) {
          <polyline
            [attr.points]="shape.points"
            [attr.fill]="shape.fill"
            stroke="#bccbc1"
            stroke-width="1"
          />
        }
        @for (e of group.edges; track e.id) {
          <path
            [attr.d]="e.d"
            [attr.stroke]="e.closed ? '#c16b57' : '#dce4dd'"
            [attr.stroke-width]="e.closed ? 3 : 26"
            [attr.stroke-dasharray]="e.closed ? '4 4' : null"
          />
        }
        @for (e of group.edges; track e.id) {
          @if (e.active) {
            <path [attr.d]="e.d" stroke="#12664d" stroke-width="10" />
          }
        }
        @for (e of group.edges; track e.id) {
          @if (!e.closed) {
            <polygon
              points="-4,-5 4,0 -4,5"
              [attr.transform]="e.arrow"
              [attr.fill]="e.active ? 'white' : '#869a8e'"
            />
          }
        }
        @for (n of group.nodes; track n.id) {
          <g [attr.transform]="n.transform">
            @if (n.slot) {
              <rect
                x="-32"
                y="-22"
                width="64"
                height="44"
                rx="8"
                [attr.fill]="n.target ? '#12664d' : n.free ? '#ccedd6' : '#fff'"
                [attr.stroke]="n.target ? '#12664d' : '#bbccc1'"
              />
              <text y="6" [attr.fill]="n.target ? 'white' : '#324f43'">{{ n.slot }}</text>
            }
            @if (n.start) {
              <circle r="13" fill="#2056b3" stroke="white" stroke-width="4" />
              <text y="32" fill="#2056b3">Start</text>
            }
            @if (n.transfer) {
              <circle r="7" fill="#12664d" />
              <text y="25">Transfer</text>
            }
          </g>
        }
      </svg>
    }
    <div>Blue · start &nbsp; / &nbsp; Green · route &nbsp; / &nbsp; Schematic</div>
  `,
  styles: `
    svg {
      display: block;
      width: 100%;
      height: clamp(310px, 56svh, 590px);
      background:
        radial-gradient(#dbe4db 1px, transparent 1px) 0 0/16px 16px,
        #f2f6ef;
      margin: 18px auto 10px;
      border-radius: 20px;
    }
    path {
      fill: none;
      stroke-linecap: round;
    }
    text {
      text-anchor: middle;
      font: bold 16px system-ui;
    }
    div {
      text-align: center;
      font-size: 13px;
      color: #405b50;
    }
  `,
})
export class Diagram {
  readonly info = input.required<Dto<'DriveInfo'>>();
  readonly map = input.required<SpatialMap>();
  readonly route = input.required<Dto<'InternalPlan'> | null>();
  readonly views = input.required<Map<string, SlotView>>();
  readonly groups = computed(() => {
    const { graph, link, closed_edges } = this.info(),
      map = this.map(),
      route = this.route();
    const areas = [
      ...new Set([
        ...(route?.points ?? []).map((p) => p.area_id),
        ...graph.nodes.map((n) => n.area_id),
      ]),
    ];
    return areas.map((id, i) => {
      const area = map.areas.find((a) => a.id === id),
        frame = map.frames.find((f) => f.id === area?.frame_id);
      const invert = frame?.axes !== 'x_right_y_down';
      const points = graph.nodes.filter((n) => n.area_id === id);
      const real = !!frame && frame.kind !== 'image';
      const features = real
        ? map.features.filter((f) => f.area_id === id && f.shape !== 'Point')
        : [];
      const all = [...points.map((n) => n.point), ...features.flatMap((f) => f.coordinates)];
      const xs = all.map((p) => Number(p[0])),
        ys = all.map((p) => Number(p[1]));
      const x = Math.min(...xs),
        y = Math.min(...ys),
        w = Math.max(...xs) - x,
        h = Math.max(...ys) - y;
      const scale = Math.min(w ? 560 / w : Infinity, h ? 440 / h : Infinity);
      const k = Number.isFinite(scale) ? scale : 1;
      const xy = (p: (string | number)[]) => [
        (Number(p[0]) - x) * k,
        (invert ? y + h - Number(p[1]) : Number(p[1]) - y) * k,
      ];
      const nodes = points.map((n) => {
        const [a, b] = xy(n.point);
        return {
          id: n.id,
          x: a,
          y: b,
          transform: 'translate(' + a + ' ' + b + ')',
          start: n.id === link.start,
          slot: n.slot_id ? slotName(n.slot_id, map) : '',
          target: !!n.slot_id && route?.slot_id === n.slot_id,
          free: this.views().get(n.slot_id ?? '')?.eligible,
          transfer: n.kind === 'connection' && route?.points.some((p) => p.node_id === n.id),
        };
      });
      const edges = graph.edges.flatMap((e) => {
        const a = nodes.find((n) => n.id === e.from),
          b = nodes.find((n) => n.id === e.to);
        if (!a || !b || e.status !== 'operator_approved') return [];
        return [
          {
            id: e.id,
            closed: closed_edges.includes(e.id),
            active: route?.edges.includes(e.id),
            d: 'M' + a.x + ' ' + a.y + ' L' + b.x + ' ' + b.y,
            arrow:
              'translate(' +
              (a.x + b.x) / 2 +
              ' ' +
              (a.y + b.y) / 2 +
              ') rotate(' +
              (Math.atan2(b.y - a.y, b.x - a.x) * 180) / Math.PI +
              ')',
          },
        ];
      });
      return {
        id,
        title: area?.level_id ? 'Level ' + area.level_id : 'Area ' + (i + 1),
        nodes,
        edges,
        box: '-65 -42 ' + (w * k + 130) + ' ' + (h * k + 96),
        features: features.map((f) => ({
          points: f.coordinates.map((p) => xy(p).join(',')).join(' '),
          fill: f.kind === 'obstacle' ? '#d9b2a1' : f.shape === 'Polygon' ? '#e7eee8' : 'none',
        })),
      };
    });
  });
}
