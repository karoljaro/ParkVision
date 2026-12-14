import { Component, effect, inject, signal } from '@angular/core';
import { RouterOutlet, RouterLink, RouterLinkActive, Router } from '@angular/router';
import { Api, errorMessage } from './core/api';

@Component({
  imports: [RouterOutlet, RouterLink, RouterLinkActive],
  selector: 'app-root',
  styleUrl: './app.scss',
  template: `
    @if (router.url.startsWith("/drive/")) { <router-outlet /> } @else {
    <a class="skip-link" href="#main" (click)="skipToContent($event)">Skip to content</a>
    <div class="app-frame">
      <aside class="app-sidebar">
        <a class="brand" routerLink="/" aria-label="ParkVision home"
          ><span class="brand-mark">P<span>·</span></span
          ><span>parkvision<small>A clearer way to arrive</small></span></a
        >
        <p class="nav-label">YOUR JOURNEY</p>
        <nav aria-label="Main navigation">
          <a
            routerLink="/"
            [routerLinkActiveOptions]="{ exact: true }"
            routerLinkActive="active"
            (click)="menu.set(false)"
            ><span>⌗</span> Find parking <i>↗</i></a
          >
          @if (api.session()) {
            <p class="nav-label">WORKSPACE</p>
            <a routerLink="/operator" routerLinkActive="active" (click)="menu.set(false)"
              ><span>▤</span> Operations</a
            >
            @if (api.session()?.role === 'administrator') {
              <a routerLink="/admin" routerLinkActive="active" (click)="menu.set(false)"
                ><span>♧</span> Administration</a
              >
            }
            <a routerLink="/security" routerLinkActive="active" (click)="menu.set(false)"
              ><span>◎</span> Account security</a
            >
          }
        </nav>
        <div class="sidebar-bottom">
          <div class="sidebar-note">
            <span>Less circling.<br />More arriving.</span>
            <p>Thoughtful parking,<br />one space at a time.</p>
            <i aria-hidden="true">↗</i>
          </div>
          @if (api.session()) {
            <div class="session-name">
              <b>{{ api.session()?.username }}</b
              ><small>{{ api.session()?.role }}</small
              ><button class="text-button" (click)="logout()">Sign out</button>
            </div>
          } @else {
            <a class="operator-link" routerLink="/login">Operator sign-in <span>↗</span></a>
          }
          <span class="sidebar-version">PARKVISION / 0.4</span>
        </div>
      </aside>
      <div class="app-body">
        <header class="topbar">
          <a class="mobile-brand" routerLink="/">P<span>·</span> parkvision</a
          ><span class="topbar-context">PARKING, WITH PERSPECTIVE</span>
          <div class="topbar-links">
            <a routerLink="/">Explore parking</a
            ><a [routerLink]="api.session() ? '/operator' : '/login'"
              >{{ api.session() ? 'Workspace' : 'Operator access' }} ↗</a
            >
          </div>
          <details class="mobile-menu">
            <summary aria-label="Open navigation">☰</summary>
            <nav aria-label="Mobile navigation">
              <a routerLink="/">Find parking</a>
              @if (api.session()) {
                <a routerLink="/operator">Operations</a>
                @if (api.session()?.role === 'administrator') {
                  <a routerLink="/admin">Administration</a>
                }
                <a routerLink="/security">Account security</a
                ><button type="button" class="quiet" (click)="logout()">Sign out</button>
              } @else {
                <a routerLink="/login">Operator sign-in</a>
              }
            </nav>
          </details>
        </header>
        <main id="main" tabindex="-1">
          @if (error()) {
            <p class="notice error" role="alert">{{ error() }}</p>
          }
          <router-outlet />
        </main>
        <footer class="app-footer">
          <span>ParkVision · Made for a clearer arrival.</span
          ><span>Academic demonstrator · availability is not a reservation.</span>
        </footer>
      </div>
    </div>
    }
  `,
})
export class App {
  readonly api = inject(Api);
  readonly router = inject(Router);
  readonly error = signal('');
  readonly menu = signal(false);
  constructor() {
    void this.api.restoreSession().catch(() => {});
    effect(() => {
      if (this.api.expired()) void this.router.navigate(['/login']);
    });
  }
  skipToContent(event: Event) {
    event.preventDefault();
    const main = document.getElementById('main');
    main?.focus();
    main?.scrollIntoView({ block: 'start' });
  }
  async logout() {
    try {
      await this.api.logout();
      void this.router.navigate(['/login']);
    } catch (e) {
      this.error.set(errorMessage(e));
    }
  }
}
