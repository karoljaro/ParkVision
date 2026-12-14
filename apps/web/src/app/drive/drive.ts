import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { Api, ApiError } from '../core/api';
import { Availability } from '../core/availability';
import { Dto, routingMatchesSnapshot } from '../core/models';
import { requestAge, RequestTiming } from '../core/request-clock';
import { Diagram, slotName } from './diagram';

type Result = Dto<'DriveResult'>;
@Component({
  selector: 'pv-drive',
  providers: [Availability],
  imports: [Diagram],
  templateUrl: './drive.html',
  styleUrl: './drive.scss',
})
export class Drive {
  readonly token = input.required<string>();
  readonly feed = inject(Availability);
  private api = inject(Api);
  readonly info = signal<Result['info'] | null>(null);
  readonly issue = signal('');
  readonly lost = signal('');
  private ticket = signal<{ value: Result; timing: RequestTiming } | null>(null);
  private tick = signal(0);
  readonly connected = computed(() => this.feed.transport() === 'connected');
  readonly remaining = computed(() => {
    this.tick();
    const t = this.ticket();
    if (!t?.value.valid_until) return 0;
    try {
      return (
        Date.parse(t.value.valid_until) - Date.parse(t.value.server_time) - requestAge(t.timing)
      );
    } catch {
      return 0;
    }
  });
  readonly route = computed(() => {
    const t = this.ticket()?.value,
      id = t?.plan.slot_id;
    if (
      !id ||
      !this.connected() ||
      !(this.remaining() > 0) ||
      !routingMatchesSnapshot(t.info, this.feed.snapshot()) ||
      !this.feed.views().get(id)?.eligible
    )
      return null;
    return t.plan;
  });
  readonly label = computed(() => slotName(this.route()?.slot_id, this.feed.map()));
  readonly level = computed(() => this.route()?.points.at(-1)?.level_id);
  readonly status = computed(() => {
    if (this.issue()) return this.issue();
    if (!this.info()) return 'Finding a space…';
    if (!this.connected())
      return this.feed.transport() === 'connecting'
        ? 'Checking spaces…'
        : 'Connection interrupted · reconnecting…';
    if (this.lost()) return this.lost();
    if (this.route()) return 'Space ' + this.label();
    const views = [...this.feed.views().values()];
    if (this.feed.audience() === 'demonstration' && !this.info()?.link.demonstration)
      return 'Waiting for verified availability';
    if (views.some((x) => x.eligible))
      return this.ticket()?.value.plan.status === 'no_route' ||
        !this.info()?.graph.nodes.some(
          (n) => n.slot_id && this.feed.views().get(n.slot_id)?.eligible,
        )
        ? 'No open route to a free space'
        : 'Finding a space…';
    return views.length &&
      views.every((x) => x.state === 'occupied' || x.state === 'estimate-occupied')
      ? 'No spaces available'
      : 'Waiting for fresh availability';
  });
  constructor() {
    effect((onCleanup) => {
      const token = this.token();
      const match = /^(~[A-Za-z0-9_-]+)\.([1-9]\d{0,8})\.([a-zA-Z0-9_-]{8,64})$/.exec(token);
      this.info.set(null);
      this.ticket.set(null);
      this.lost.set('');
      this.issue.set('');
      if (!match) {
        this.issue.set('Invalid link · check the entrance sign');
        return;
      }
      const url = '/api/v1/parkings/' + match[1] + '/routing/drive/' + match[2] + '/' + match[3];
      const abort = new AbortController();
      let busy = false,
        next = 0,
        target = '',
        stop = false;
      const check = async () => {
        this.tick.update((n) => n + 1);
        if (stop || document.hidden) return;
        const s = this.feed.snapshot(),
          info = this.info();
        if (info && s && !routingMatchesSnapshot(info, s)) {
          stop = true;
          this.info.set(null);
          this.ticket.set(null);
          this.issue.set('Link expired · check the entrance sign');
          return;
        }
        if (this.lost()) return;
        if (!target && this.route()?.slot_id) target = this.route()!.slot_id!;
        if (target && (!this.connected() || !this.feed.views().get(target)?.eligible)) {
          target = '';
          this.issue.set('');
          this.ticket.set(null);
          this.lost.set(
            this.connected()
              ? 'Space no longer available'
              : 'Check the route again from the entrance',
          );
          return;
        }
        if (
          info &&
          !this.issue() &&
          (!this.connected() || ![...this.feed.views().values()].some((v) => v.eligible))
        )
          return;
        if (busy || performance.now() < next || this.remaining() > 1100) return;
        busy = true;
        try {
          const { value, timing } = await this.api.request<Result>(
            url + (target ? '?keep=' + encodeURIComponent(target) : ''),
            { signal: abort.signal },
          );
          if (abort.signal.aborted || stop || this.lost()) return;
          this.issue.set('');
          if (!info) this.feed.select(value.info.parking_id);
          this.info.set(value.info);
          if (
            target &&
            value.plan.status !== 'routing_unavailable' &&
            target !== value.plan.slot_id
          ) {
            this.lost.set(
              this.connected()
                ? 'Space no longer available'
                : 'Check the route again from the entrance',
            );
            target = '';
            this.ticket.set(null);
            return;
          }
          if (value.plan.status === 'routing_unavailable')
            this.issue.set('Route unavailable · retrying…');
          this.ticket.set({ value, timing });
          if (
            this.connected() &&
            value.plan.slot_id &&
            this.feed.views().get(value.plan.slot_id)?.eligible
          )
            target = value.plan.slot_id;
        } catch (e) {
          if (abort.signal.aborted) return;
          this.ticket.set(null);
          stop = e instanceof ApiError && [400, 404].includes(e.status);
          if (stop) this.info.set(null);
          this.issue.set(
            stop
              ? 'Invalid or expired link · check the entrance sign'
              : 'Route interrupted · retrying…',
          );
        } finally {
          busy = false;
          next = performance.now() + (target ? 600 : 1800);
        }
      };
      const timer = setInterval(() => void check(), 100);
      untracked(() => void check());
      onCleanup(() => {
        clearInterval(timer);
        abort.abort();
      });
    });
  }
}
