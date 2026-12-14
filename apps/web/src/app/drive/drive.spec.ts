import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { afterEach, expect, it, vi } from 'vitest';
import { Api } from '../core/api';
import { Availability } from '../core/availability';
import { Drive } from './drive';
import { slotName } from './diagram';
import { SpatialMap } from '../core/models';

afterEach(() => {
  TestBed.resetTestingModule();
  vi.useRealTimers();
});

it('does not use descriptive camera labels for navigation', () => {
  const map = {
    slots: [
      { id: 'one', label: 'Blue SUV' },
      { id: 'two', label: 'R08' },
    ],
  } as SpatialMap;
  expect(slotName('one', map)).toBe('P01');
  expect(slotName('two', map)).toBe('R08');
});

it.each(['expiry', 'offline', 'revision', 'occupied'])(
  'withdraws an automatic recommendation on %s',
  async (reason) => {
    vi.useFakeTimers();
    const snapshot = signal({
      parking_id: 'p',
      configuration_revision: 1,
      map: { id: 'm', revision: 1 },
    });
    const feed = {
      select: vi.fn(),
      snapshot,
      map: signal(null),
      transport: signal('connected'),
      views: signal(new Map([['s', { eligible: true }]])),
      audience: signal('live'),
    };
    const request = vi
      .fn()
      .mockResolvedValueOnce({
        value: {
          info: {
            parking_id: 'p',
            pins: { configuration_revision: 1, map_id: 'm', map_revision: 1 },
            link: { name: 'A' },
            graph: { nodes: [] },
          },
          plan: { status: 'route', slot_id: 's', points: [] },
          server_time: new Date().toISOString(),
          valid_until: new Date(Date.now() + 1000).toISOString(),
        },
        timing: {
          wallStart: Date.now(),
          wallEnd: Date.now(),
          monoStart: performance.now(),
          monoEnd: performance.now(),
        },
      })
      .mockImplementation(() => new Promise(() => {}));
    TestBed.configureTestingModule({
      providers: [{ provide: Api, useValue: { request } }],
    }).overrideComponent(Drive, {
      set: { providers: [{ provide: Availability, useValue: feed }] },
    });
    const f = TestBed.createComponent(Drive);
    f.componentRef.setInput('token', '~cA.1.test-gate');
    f.detectChanges();
    await vi.advanceTimersByTimeAsync(150);
    expect(f.componentInstance.route()?.slot_id).toBe('s');
    if (reason === 'offline') feed.transport.set('paused');
    if (reason === 'revision') snapshot.set({ ...snapshot(), configuration_revision: 2 });
    if (reason === 'occupied') feed.views.set(new Map([['s', { eligible: false }]]));
    await vi.advanceTimersByTimeAsync(1100);
    expect(f.componentInstance.route()).toBeNull();
    f.destroy();
  },
);
