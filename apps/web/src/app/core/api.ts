import { Injectable, signal } from '@angular/core';
import type { Dto } from './models';
import type { RequestTiming } from './request-clock';

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    readonly retryAfter = 0,
  ) {
    super(code.replaceAll('_', ' '));
  }
}
export type Reply<T> = { value: T; etag: string | null; rtt: number; timing: RequestTiming };

@Injectable({ providedIn: 'root' })
export class Api {
  readonly session = signal<Dto<'UserSession'> | null>(null);
  readonly expired = signal(false);
  readonly signInMessage = signal('');
  private sessionGeneration = 0;
  private csrf: string | null = null;
  private pendingKeys = new Map<string, string>();

  async request<T>(
    path: string,
    options: {
      method?: string;
      body?: unknown;
      etag?: string;
      key?: string;
      signal?: AbortSignal;
    } = {},
  ): Promise<Reply<T>> {
    // Contract-provided links stay same-origin and cannot receive cookies elsewhere.
    if (!path.startsWith('/api/v1/') || path.startsWith('//') || path.includes('\\'))
      throw new Error('Invalid API path');
    const method = options.method ?? 'GET';
    const sessionGeneration = this.sessionGeneration;
    const headers: Record<string, string> = { Accept: 'application/json' };
    let fingerprint: string | null = null;
    if (options.body !== undefined) headers['Content-Type'] = 'application/json';
    if (options.etag) headers['If-Match'] = options.etag;
    if (method !== 'GET' && /\/api\/v1\/(auth|admin|operator)\//.test(path)) {
      if (!this.csrf) await this.refreshCsrf();
      if (sessionGeneration !== this.sessionGeneration) throw new ApiError(401, 'session_changed');
      headers['X-CSRF-TOKEN'] = this.csrf!;
      if (!path.startsWith('/api/v1/auth/')) {
        fingerprint = JSON.stringify([method, path, options.etag, options.body]);
        const key = options.key ?? this.pendingKeys.get(fingerprint) ?? crypto.randomUUID();
        this.pendingKeys.set(fingerprint, key);
        headers['Idempotency-Key'] = key;
      }
    }
    const wallStart = Date.now(),
      monoStart = performance.now();
    const response = await fetch(path, {
      method,
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      credentials: 'same-origin',
      cache: 'no-store',
      signal: options.signal,
    });
    if (!response.ok) {
      if (fingerprint) this.pendingKeys.delete(fingerprint);
      const problem = (await response.json().catch(() => ({}))) as Partial<Dto<'ProblemDetails'>>;
      if (
        response.status === 401 &&
        !path.endsWith('/login') &&
        sessionGeneration === this.sessionGeneration
      ) {
        if (this.session() || /^\/api\/v1\/(operator|admin)\//.test(path)) this.expired.set(true);
        this.session.set(null);
        this.csrf = null;
      }
      throw new ApiError(
        response.status,
        problem.code ?? 'connection_failed',
        Number(response.headers.get('Retry-After') ?? 0),
      );
    }
    if (fingerprint) this.pendingKeys.delete(fingerprint);
    const value = (await response.json()) as T;
    const timing = { wallStart, monoStart, wallEnd: Date.now(), monoEnd: performance.now() };
    return {
      value,
      etag: response.headers.get('ETag'),
      rtt: Math.max(timing.wallEnd - wallStart, timing.monoEnd - monoStart),
      timing,
    };
  }
  requireSignIn(message: string) {
    this.sessionGeneration++;
    this.session.set(null);
    this.csrf = null;
    this.pendingKeys.clear();
    this.signInMessage.set(message);
  }
  async refreshCsrf() {
    const generation = this.sessionGeneration;
    const token = (await this.request<Dto<'CsrfToken'>>('/api/v1/auth/csrf')).value.token;
    if (generation === this.sessionGeneration) this.csrf = token;
  }
  async restoreSession() {
    const generation = this.sessionGeneration;
    try {
      const reply = await this.request<Dto<'UserSession'>>('/api/v1/auth/me');
      if (generation === this.sessionGeneration) this.session.set(reply.value);
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 401)) throw error;
    }
  }
  async login(body: Dto<'LoginRequest'>) {
    this.sessionGeneration++;
    this.session.set(
      (await this.request<Dto<'UserSession'>>('/api/v1/auth/login', { method: 'POST', body }))
        .value,
    );
    this.expired.set(false);
    this.signInMessage.set('');
    this.csrf = null;
    await this.refreshCsrf();
  }
  async logout() {
    await this.request('/api/v1/auth/logout', { method: 'POST' });
    this.sessionGeneration++;
    this.session.set(null);
    this.csrf = null;
    this.pendingKeys.clear();
    await this.refreshCsrf();
  }
}

export const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : 'The service could not be reached. Please try again.';
