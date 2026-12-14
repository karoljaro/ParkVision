import { Component, effect, inject, input, signal } from '@angular/core';
import { Api } from '../core/api';
import { Availability } from '../core/availability';
import { Dto, idToken, operatorPath } from '../core/models';
import { Drive } from '../drive/drive';
import { ParkingPlan } from '../maps/parking-plan';
@Component({
  selector: 'pv-views',
  imports: [Drive, ParkingPlan],
  providers: [Availability],
  template: ` <div class="panel padded">
    <h2>Parking views</h2>
    @for (l of links(); track l.path) {
      <p>
        {{ l.name }} · {{ l.start }}
        <a [href]="l.path" target="_blank" rel="noopener">{{ origin }}{{ l.path }}</a>
        <button class="quiet" type="button" (click)="copy(l.path)">
          {{ copied() === l.path ? 'Copied' : 'Copy link' }}
        </button>
      </p>
    }
    <div class="button-row">
      <button type="button" class="quiet" (click)="mode.set('plan')">Slot geometry</button>
      @for (l of links(); track l.path) {
        <button class="quiet" type="button" (click)="mode.set(l.path)">
          Navigation · {{ l.name }}
        </button>
      }
      @if (operate()) {
        @for (c of cameras(); track c.camera_id) {
          <button class="quiet" type="button" (click)="mode.set('camera:' + c.camera_id)">
            Camera · {{ c.camera_id }}
          </button>
        }
      }
    </div>
    @if (mode() === 'plan') {
      @if (feed.map(); as map) {
        <pv-parking-plan [map]="map" [views]="feed.views()" />
      }
    } @else if (mode().startsWith('/drive/')) {
      <pv-drive [token]="mode().slice(7)" />
    } @else if (operate()) {
      @if (frame(); as f) {
        <p>
          Last frame · {{ f.camera_id }} · {{ f.captured_at }} · PTS {{ f.pts }} s · #{{
            f.sequence
          }}
        </p>
        <img
          style="width:100%;max-width:960px"
          alt="Camera frame with vehicle detections and monitored spaces"
          [src]="'data:image/jpeg;base64,' + f.jpeg"
        />
        <p>Blue · vehicles / Green · free / Red · occupied / Amber · uncertain</p>
        <details>
          <summary>Frame identity</summary>
          Run {{ f.run_id }} · Map {{ f.map_sha256 }} · Configuration {{ f.configuration_sha256 }} ·
          Source image {{ f.image_sha256 }}
        </details>
      } @else {
        <p>No current frame available</p>
      }
    }
  </div>`,
})
export class Views {
  readonly parking = input.required<string>();
  readonly operate = input.required<boolean>();
  readonly cameras = input.required<Dto<'CameraDto'>[]>();
  readonly mode = signal('plan');
  readonly links = signal<Dto<'ActiveLink'>[]>([]);
  readonly frame = signal<Dto<'OperatorFrame'> | null>(null);
  readonly feed = inject(Availability);
  readonly origin = location.origin;
  readonly copied = signal('');
  private api = inject(Api);
  async copy(path: string) {
    await navigator.clipboard.writeText(this.origin + path);
    this.copied.set(path);
  }
  constructor() {
    effect((clean) => {
      const id = this.parking(),
        a = new AbortController();
      this.links.set([]);
      this.mode.set('plan');
      this.feed.select(id);
      void this.api
        .request<Dto<'ActiveLink'>[]>(operatorPath(id) + '/links', { signal: a.signal })
        .then((r) => {
          if (!a.signal.aborted) this.links.set(r.value);
        })
        .catch(() => {});
      clean(() => a.abort());
    });
    effect((clean) => {
      const id = this.parking(),
        mode = this.mode();
      this.frame.set(null);
      if (!mode.startsWith('camera:') || !this.operate()) return;
      const a = new AbortController();
      let busy = false,
        timer: ReturnType<typeof setTimeout>;
      const load = async () => {
        if (busy || document.hidden) return;
        busy = true;
        try {
          const { value } = await this.api.request<Dto<'OperatorFrame'>>(
            operatorPath(id) + '/frames/' + idToken(mode.slice(7)),
            { signal: a.signal },
          );
          if (!a.signal.aborted && value.parking_id === id && value.camera_id === mode.slice(7)) {
            this.frame.set(value);
            clearTimeout(timer);
            timer = setTimeout(() => this.frame.set(null), 3500);
          }
        } catch {
          if (!a.signal.aborted) this.frame.set(null);
        } finally {
          busy = false;
        }
      };
      void load();
      const poll = setInterval(load, 1600);
      clean(() => {
        a.abort();
        clearTimeout(timer);
        clearInterval(poll);
      });
    });
  }
}
