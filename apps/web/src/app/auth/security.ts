import { Component, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { FormsModule } from '@angular/forms';
import { Api, errorMessage } from '../core/api';
import type { Dto } from '../core/models';

@Component({
  selector: 'pv-security',
  imports: [FormsModule],
  template: `
    <header class="section-heading">
      <div>
        <p class="eyebrow">Your account</p>
        <h1>Security & sign-in</h1>
        <p class="muted">{{ api.session()?.username }} · {{ api.session()?.role }}</p>
      </div>
    </header>
    @if (message()) {
      <p class="notice" role="status">{{ message() }}</p>
    }
    <div class="two-columns">
      <section class="panel padded">
        <h2>Authenticator</h2>
        <p class="muted">Add a six-digit TOTP code to your sign-in. Keep the setup key private.</p>
        <p role="status">
          {{
            !securityLoaded()
              ? 'Checking authenticator status…'
              : api.session()?.mfa_enabled
                ? 'Authenticator enabled · two-factor sign-in is active.'
                : 'Authenticator not enabled.'
          }}
        </p>
        @if (securityLoaded() && api.session()?.mfa_enabled === false) {
          <form (ngSubmit)="setup()">
            <label
              >Current password<input
                name="mfa-password"
                type="password"
                [(ngModel)]="mfaPassword"
                autocomplete="current-password"
                required /></label
            ><button class="primary" [disabled]="busy()">Set up authenticator</button>
          </form>
        }
        @if (setupKey(); as key) {
          <div class="notice">
            <p>Enter this setup key in your authenticator app:</p>
            <code class="secret-key">{{ key.shared_key }}</code>
            <p class="small">Account: {{ api.session()?.username }} · issuer: ParkVision</p>
          </div>
          <form (ngSubmit)="enable()">
            <label
              >Authenticator code<input
                name="totp"
                [(ngModel)]="code"
                inputmode="numeric"
                pattern="[0-9]{6}"
                maxlength="6"
                autocomplete="one-time-code"
                required /></label
            ><button class="primary" [disabled]="busy()">Enable two-factor sign-in</button
            ><button type="button" class="quiet" (click)="setupKey.set(null)">Hide key</button>
          </form>
        }
      </section>
      <section class="panel padded">
        <h2>Change password</h2>
        <p class="muted">
          Use at least 12 characters with upper and lower case, a number and a symbol.
        </p>
        <form (ngSubmit)="changePassword()">
          <label
            >Current password<input
              name="current-password"
              type="password"
              [(ngModel)]="current"
              autocomplete="current-password"
              required /></label
          ><label
            >New password<input
              name="new-password"
              type="password"
              [(ngModel)]="next"
              autocomplete="new-password"
              minlength="12"
              maxlength="256"
              required /></label
          ><button class="primary" [disabled]="busy()">Change password</button>
        </form>
      </section>
    </div>
  `,
  styles: `
    .secret-key {
      display: block;
      overflow-wrap: anywhere;
      letter-spacing: 3px;
      font-size: 18px;
    }
    .panel form label {
      margin: 20px 0;
    }
  `,
})
export class Security {
  readonly api = inject(Api);
  private router = inject(Router);
  readonly securityLoaded = signal(false);
  constructor() {
    void this.api
      .restoreSession()
      .then(() => {
        this.securityLoaded.set(typeof this.api.session()?.mfa_enabled === 'boolean');
      })
      .catch((e) => this.message.set(errorMessage(e)));
  }
  readonly message = signal('');
  readonly busy = signal(false);
  readonly setupKey = signal<Dto<'MfaSetupDto'> | null>(null);
  mfaPassword = '';
  code = '';
  current = '';
  next = '';
  async run(action: () => Promise<void>) {
    if (this.busy()) return;
    this.busy.set(true);
    this.message.set('');
    try {
      await action();
    } catch (e) {
      this.message.set(errorMessage(e));
    } finally {
      this.busy.set(false);
      this.mfaPassword = '';
      this.current = '';
      this.next = '';
      this.code = '';
    }
  }
  setup() {
    void this.run(async () => {
      this.setupKey.set(
        (
          await this.api.request<Dto<'MfaSetupDto'>>('/api/v1/auth/mfa/setup', {
            method: 'POST',
            body: { password: this.mfaPassword },
          })
        ).value,
      );
    });
  }
  enable() {
    void this.run(async () => {
      await this.api.request('/api/v1/auth/mfa/enable', {
        method: 'POST',
        body: { code: this.code },
      });
      this.setupKey.set(null);
      await this.api.restoreSession();
      this.securityLoaded.set(typeof this.api.session()?.mfa_enabled === 'boolean');
      this.message.set('Authenticator enabled. Use its code on your next sign-in.');
    });
  }
  changePassword() {
    void this.run(async () => {
      const { value } = await this.api.request<Dto<'SessionStatus'>>('/api/v1/auth/password', {
        method: 'POST',
        body: { current_password: this.current, new_password: this.next },
      });
      if (value.status === 'password_changed_sign_in_required') {
        this.setupKey.set(null);
        this.api.requireSignIn(
          'Password changed. Sign in again with your new password and authenticator code if enabled.',
        );
        await this.router.navigate(['/login']);
      } else
        throw new Error('Unexpected password response. Refresh your session before continuing.');
    });
  }
}
