import { TestBed } from '@angular/core/testing';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Api } from '../core/api';
import { Workspace } from './workspace';
import type { Dto } from '../core/models';
const flush = async () => {
  for (let i = 0; i < 30; i++) await Promise.resolve();
};
const pkg = (): Dto<'RuntimePackageRequest'> => ({
  agent_id: 'agent',
  source_profile_sha256: 'a'.repeat(64),
  mode: 'paced',
  source_class: 'demonstration',
  cameras: [
    {
      camera_id: 'camera',
      configuration_kind: 'labelme',
      trust_mode: 'demonstration',
      configuration_utf8: ' {"original":true}\r\n',
    },
  ],
  slots: [{ slot_id: 'slot', authority_camera_id: 'camera' }],
});
const draft = () =>
  ({
    id: 'draft',
    state: 'draft',
    version: 1,
    etag: 'etag',
    source_utf8: '{}',
    settings_utf8: '{}',
    runtime_package: { sha256: 'sha' },
    approval: null,
  }) as Dto<'DraftDto'>;
async function setup() {
  const request = vi.fn(
    async (
      _path: string,
      _options?: unknown,
    ): Promise<{ value: unknown; etag: null; rtt: number }> => ({ value: [], etag: null, rtt: 0 }),
  );
  TestBed.configureTestingModule({ providers: [{ provide: Api, useValue: { request } }] });
  const w = TestBed.runInInjectionContext(() => new Workspace());
  await flush();
  w.parking.set({ id: 'p' } as Dto<'OperatorParking'>);
  w.draft.set(draft());
  w.source.set('{}');
  w.settings.set('{}');
  w.savedPackage.set(pkg());
  w.package = pkg();
  return { w, request };
}
afterEach(() => TestBed.resetTestingModule());
describe('IR03 exact package review and asynchronous context', () => {
  for (const field of [
    'agent',
    'source hash',
    'mode',
    'source class',
    'camera ID',
    'configuration kind',
    'trust mode',
    'exact document',
    'authority',
    'remove camera',
    'add camera',
  ])
    it('tracks ' + field, async () => {
      const { w } = await setup();
      expect(w.reviewDirty()).toBe(false);
      w.confirmed = true;
      switch (field) {
        case 'agent':
          w.updatePackage('agent_id', 'other');
          break;
        case 'source hash':
          w.updatePackage('source_profile_sha256', 'b'.repeat(64));
          break;
        case 'mode':
          w.updatePackage('mode', 'offline');
          break;
        case 'source class':
          w.updatePackage('source_class', 'replay');
          break;
        case 'camera ID':
          w.updateCamera(0, 'camera_id', 'other');
          break;
        case 'configuration kind':
          w.updateCamera(0, 'configuration_kind', 'approved');
          break;
        case 'trust mode':
          w.updateCamera(0, 'trust_mode', 'qualified');
          break;
        case 'exact document':
          w.updateCamera(0, 'configuration_utf8', pkg().cameras[0].configuration_utf8 + ' ');
          break;
        case 'authority':
          w.updateAuthority(0, null);
          break;
        case 'remove camera':
          w.removeCamera(0);
          break;
        default:
          w.addCamera();
      }
      expect(w.confirmed).toBe(false);
      expect(w.packageDirty()).toBe(true);
      expect(w.reviewDirty()).toBe(true);
      w.discardPackage();
      expect(w.package).toEqual(pkg());
      expect(w.reviewDirty()).toBe(false);
      expect(w.confirmed).toBe(false);
      w.ngOnDestroy();
    });
  it('the rendered confirmation checkbox clears when a package field changes', async () => {
    const { w } = await setup();
    w.ngOnDestroy();
    const fixture = TestBed.createComponent(Workspace);
    await flush();
    const view = fixture.componentInstance;
    view.parking.set({ id: 'p', audience: 'demonstration', name: 'p' } as Dto<'OperatorParking'>);
    view.permissions.set({ configure: true, approve: true } as Dto<'GrantDto'>);
    view.draft.set(draft());
    view.source.set('{}');
    view.settings.set('{}');
    view.savedPackage.set(pkg());
    view.package = pkg();
    view.tab.set('drafts');
    fixture.detectChanges();
    await fixture.whenStable();
    const box = fixture.nativeElement.querySelector(
      '.approval-panel input[type=checkbox]',
    ) as HTMLInputElement;
    box.click();
    fixture.detectChanges();
    await fixture.whenStable();
    expect(view.confirmed).toBe(true);
    const input = [...fixture.nativeElement.querySelectorAll('label')]
      .find((e: unknown) => (e as HTMLElement).textContent?.trim() === 'Agent ID')
      ?.querySelector('input') as HTMLInputElement;
    input.value = 'different';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    fixture.detectChanges();
    await fixture.whenStable();
    expect(view.confirmed).toBe(false);
    expect(
      (
        fixture.nativeElement.querySelector(
          '.approval-panel input[type=checkbox]',
        ) as HTMLInputElement
      ).checked,
    ).toBe(false);
    fixture.destroy();
  });
  it('IR04 ignores a delayed command response after parking selection changes', async () => {
    const { w, request } = await setup();
    w.binding.set({
      agent_id: 'agent',
      manifest_sha256: 'a'.repeat(64),
    } as Dto<'RuntimeBindingDto'>);
    let release!: (r: { value: unknown; etag: null; rtt: number }) => void;
    request.mockImplementationOnce(() => new Promise((r) => (release = r)));
    w.sendCommand('stop');
    request.mockImplementation(async (path: string) => ({
      value: path.endsWith('/deployments')
        ? [{ id: 'B', catalog_status: 'active' }]
        : path.endsWith('/drafts') || path.endsWith('/cameras')
          ? []
          : { id: 'B' },
      etag: null,
      rtt: 0,
    }));
    await w.select('B');
    release({ value: { id: 'command-A', status: 'pending' }, etag: null, rtt: 0 });
    await flush();
    expect(w.command).toBeNull();
    expect(w.deployments()[0].id).toBe('B');
    w.ngOnDestroy();
  });
  it('does not publish an old draft/package after switching to a new draft', async () => {
    const { w, request } = await setup();
    let release!: (r: { value: unknown; etag: null; rtt: number }) => void;
    request.mockImplementationOnce(() => new Promise((r) => (release = r)));
    const pending = w.openDraft('old');
    w.newDraft();
    release({ value: draft(), etag: null, rtt: 0 });
    await expect(pending).rejects.toThrow();
    expect(w.draft()).toBeNull();
    expect(w.savedPackage()).toBeNull();
    expect(w.package.agent_id).toBe('');
    w.ngOnDestroy();
  });
  it('opening a package-free draft cannot inherit cameras from the previous draft', async () => {
    const { w, request } = await setup();
    request.mockResolvedValueOnce({
      value: { ...draft(), id: 'empty', runtime_package: null },
      etag: null,
      rtt: 0,
    });
    await w.openDraft('empty');
    expect(w.package.cameras).toEqual([]);
    expect(w.package.agent_id).toBe('');
    expect(w.savedPackage()).toBeNull();
    w.ngOnDestroy();
  });
  it('pending load or unapplied geometry/routing cannot be approved', async () => {
    const { w, request } = await setup();
    w.comment = 'Reviewed';
    for (const flag of [w.packageLoading, w.pendingGeometry, w.pendingRouting]) {
      flag.set(true);
      w.confirmed = true;
      w.approve();
      await flush();
      flag.set(false);
    }
    expect(request.mock.calls.some((c) => c[0].endsWith('/approve'))).toBe(false);
    w.ngOnDestroy();
  });
  it('a delayed package save preserves later edits as dirty', async () => {
    const { w, request } = await setup();
    let release!: (r: { value: unknown; etag: null; rtt: number }) => void;
    request.mockImplementationOnce(() => new Promise((r) => (release = r)));
    request.mockResolvedValueOnce({
      value: { summary: { sha256: 'sha' }, package: pkg() },
      etag: null,
      rtt: 0,
    });
    request.mockResolvedValueOnce({ value: [], etag: null, rtt: 0 });
    w.savePackage();
    w.updatePackage('agent_id', 'later-edit');
    release({ value: draft(), etag: null, rtt: 0 });
    await flush();
    expect(w.savedPackage()).toEqual(pkg());
    expect(w.package.agent_id).toBe('later-edit');
    expect(w.packageDirty()).toBe(true);
    expect(w.confirmed).toBe(false);
    w.ngOnDestroy();
  });
});
