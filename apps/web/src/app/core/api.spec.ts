import { TestBed } from '@angular/core/testing';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Api } from './api';
afterEach(() => {
  TestBed.resetTestingModule();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
describe('IR09 password sign-out boundary', () => {
  it('clears session, CSRF, pending mutation keys and ignores an in-flight CSRF refresh', async () => {
    const api = TestBed.inject(Api);
    Reflect.set(api, 'csrf', 'old');
    Reflect.get(api, 'pendingKeys').set('mutation', 'old');
    let release!: (r: Response) => void;
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise((r) => (release = r))),
    );
    const pending = api.refreshCsrf();
    api.requireSignIn('Password changed. Sign in again.');
    release(new Response(JSON.stringify({ token: 'late-old-token' }), { status: 200 }));
    await pending;
    expect(api.session()).toBeNull();
    expect(Reflect.get(api, 'csrf')).toBeNull();
    expect(Reflect.get(api, 'pendingKeys').size).toBe(0);
    expect(api.signInMessage()).toContain('Password changed');
  });
});
