import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { Api, ApiError, errorMessage } from '../core/api';

@Component({
  selector: 'pv-login',
  imports: [FormsModule],
  template: `
    <div class="auth-layout">
      <section class="auth-story">
        <p class="eyebrow">ParkVision / operations</p>
        <h1>A better view.<br />A clearer decision.</h1>
        <p>
          One place to care for your parking.<br />From the first draft to a running configuration.
        </p>
        <div class="auth-art" aria-hidden="true">
          <span>P</span><i></i><i></i><i></i><i></i><b>CONNECTED BY CLARITY</b>
        </div>
      </section>
      <section class="auth-card">
        <span class="tag">Operator access</span>
        <h2>Welcome back</h2>
        <p class="muted">Sign in to your parking workspace.</p>
        @if (api.signInMessage()) {
          <p class="notice" role="status">{{ api.signInMessage() }}</p>
        }
        <form (ngSubmit)="login()">
          <label
            >Username<input
              name="username"
              [(ngModel)]="username"
              autocomplete="username"
              required
              maxlength="128" /></label
          ><label
            >Password<input
              name="password"
              [(ngModel)]="password"
              type="password"
              autocomplete="current-password"
              required
              maxlength="256" /></label
          ><label
            >Authenticator code <span class="muted">(if enabled)</span
            ><input
              name="code"
              [(ngModel)]="code"
              inputmode="numeric"
              autocomplete="one-time-code"
              pattern="[0-9]{6}"
              maxlength="6"
          /></label>
          @if (error()) {
            <p class="notice error" role="alert">{{ error() }}</p>
          }
          <button type="submit" aria-label="Sign in" class="primary full" [disabled]="busy()">
            {{ busy() ? 'Signing in…' : 'Sign in' }} <span>↗</span>
          </button>
        </form>
        <p class="small muted">Accounts and parking access are managed by your administrator.</p>
      </section>
    </div>
  `,
  styles: `
    .auth-layout {
      max-width: 1020px;
      margin: 50px auto;
      display: grid;
      grid-template-columns: 1.2fr 1fr;
      gap: 70px;
      align-items: center;
    }
    .auth-story h1 {
      font-size: 48px;
      line-height: 1.12;
      letter-spacing: -2px;
      margin: 22px 0;
    }
    .auth-story > p {
      line-height: 1.9;
      color: var(--muted);
    }
    .auth-card {
      padding: 36px;
      border: 1px solid var(--line);
      border-radius: 24px;
      background: var(--surface);
    }
    .auth-card h2 {
      font-size: 29px;
      letter-spacing: -1px;
      margin: 22px 0 8px;
    }
    .auth-card label {
      margin: 22px 0;
    }
    .auth-card .full {
      margin: 26px 0 16px;
    }
    .auth-art {
      position: relative;
      background: #e4ecdf;
      border-radius: 20px;
      margin-top: 30px;
      height: 220px;
      overflow: hidden;
      padding: 32px;
      display: flex;
      gap: 12px;
      align-items: center;
    }
    .auth-art > span {
      font-size: 80px;
      color: #245a3e;
      margin-right: 20px;
    }
    .auth-art i {
      width: 37px;
      height: 70px;
      border: 2px solid #ffffffaa;
      transform: skewY(-12deg);
    }
    .auth-art i:nth-child(3) {
      background: #aecab1;
    }
    .auth-art b {
      position: absolute;
      bottom: 22px;
      left: 34px;
      font-size: 9px;
      letter-spacing: 3px;
      color: #3d6c48;
    }
    @media (max-width: 850px) {
      .auth-layout {
        grid-template-columns: 1fr;
        max-width: 460px;
        margin: 10px auto;
        gap: 28px;
      }
      .auth-story h1 {
        font-size: 32px;
      }
      .auth-story > p,
      .auth-art {
        display: none;
      }
      .auth-card {
        padding: 26px;
      }
    }
  `,
})
export class Login {
  readonly api = inject(Api);
  private router = inject(Router);
  username = '';
  password = '';
  code = '';
  readonly error = signal('');
  readonly busy = signal(false);
  async login() {
    if (this.busy()) return;
    this.busy.set(true);
    this.error.set('');
    try {
      await this.api.login({
        username: this.username,
        password: this.password,
        two_factor_code: this.code || null,
      });
      this.password = '';
      this.code = '';
      void this.router.navigate(['/operator']);
    } catch (error) {
      this.password = '';
      this.error.set(
        error instanceof ApiError && error.code === 'mfa_required'
          ? 'Enter your six-digit authenticator code and password.'
          : errorMessage(error),
      );
    } finally {
      this.busy.set(false);
    }
  }
}
