import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api, errorMessage } from '../core/api';
import { Dto, idToken } from '../core/models';

@Component({
  selector: 'pv-admin',
  imports: [FormsModule],
  templateUrl: './admin.html',
  styles: `
    .admin-layout {
      display: grid;
      grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr);
      gap: 24px;
    }
    .user-row {
      width: 100%;
      border: 0;
      border-bottom: 1px solid var(--line);
      display: flex;
      align-items: center;
      justify-content: space-between;
      text-align: left;
      background: transparent;
      padding: 18px 4px;
      gap: 16px;
    }
    .user-row.selected {
      background: #edf2e8;
    }
    .user-row strong {
      display: block;
      font-size: 14px;
    }
    .user-row small {
      color: var(--muted);
      font-size: 11px;
      display: block;
      margin-top: 5px;
    }
    .grant-row {
      display: flex;
      align-items: center;
      gap: 10px;
      justify-content: space-between;
      padding: 15px 0;
      border-bottom: 1px solid var(--line);
      font-size: 12px;
    }
    .grant-flags {
      display: flex;
      flex-wrap: wrap;
      gap: 14px;
      margin: 18px 0;
    }
    .grant-flags .check {
      font-size: 11px;
    }
    .admin-tabs {
      margin-bottom: 26px;
    }
    .selected-user {
      border-color: #b9cbb5;
    }
    .user-actions {
      display: flex;
      gap: 16px;
      flex-wrap: wrap;
      margin: 20px 0;
    }
    .create-user {
      margin-top: 24px;
    }
    @media (max-width: 900px) {
      .admin-layout {
        grid-template-columns: minmax(0, 1fr);
      }
    }
  `,
})
export class Admin {
  private api = inject(Api);
  readonly tab = signal('people');
  readonly users = signal<Dto<'UserDto'>[]>([]);
  readonly selected = signal<Dto<'UserDto'> | null>(null);
  readonly grants = signal<Dto<'GrantDto'>[]>([]);
  readonly parkings = signal<Dto<'OperatorParking'>[]>([]);
  readonly audit = signal<Dto<'AuditDto'>[]>([]);
  readonly nextAudit = signal<string | number | null>(null);
  readonly busy = signal(false);
  readonly message = signal('');
  readonly failure = signal(false);
  username = '';
  password = '';
  administrator = false;
  enabled = true;
  roleAdmin = false;
  resetPassword = '';
  grantParking = '';
  grant: Dto<'GrantRequest'> = { configure: false, approve: false, operate: false, history: false };
  parkingId = '';
  parkingName = '';
  parkingZone = 'UTC';
  parkingAudience = 'demonstration';
  parkingAddress = '';
  constructor() {
    void this.run(async () => {
      await this.load();
    });
  }
  async run(action: () => Promise<void>) {
    if (this.busy()) return;
    this.busy.set(true);
    this.failure.set(false);
    this.message.set('');
    try {
      await action();
    } catch (e) {
      this.failure.set(true);
      this.message.set(errorMessage(e));
    } finally {
      this.busy.set(false);
      this.password = '';
      this.resetPassword = '';
    }
  }
  async load() {
    const [users, parkings] = await Promise.all([
      this.api.request<Dto<'UserDto'>[]>('/api/v1/admin/users'),
      this.api.request<Dto<'OperatorParking'>[]>('/api/v1/operator/parkings'),
    ]);
    this.users.set(users.value);
    this.parkings.set(parkings.value);
  }
  async select(id: string) {
    const [user, grants] = await Promise.all([
      this.api.request<Dto<'UserDto'>>('/api/v1/admin/users/' + encodeURIComponent(id)),
      this.api.request<Dto<'GrantDto'>[]>(
        '/api/v1/admin/users/' + encodeURIComponent(id) + '/grants',
      ),
    ]);
    this.selected.set(user.value);
    this.grants.set(grants.value);
    this.enabled = user.value.enabled;
    this.roleAdmin = user.value.role === 'administrator';
  }
  createUser() {
    void this.run(async () => {
      const user = (
        await this.api.request<Dto<'UserDto'>>('/api/v1/admin/users', {
          method: 'POST',
          body: {
            username: this.username,
            password: this.password,
            administrator: this.administrator,
          },
        })
      ).value;
      this.username = '';
      this.administrator = false;
      await this.load();
      await this.select(user.id);
      this.message.set('Account created. Assign parking access below.');
    });
  }
  saveAccess() {
    void this.run(async () => {
      const user = this.selected()!;
      await this.api.request('/api/v1/admin/users/' + encodeURIComponent(user.id) + '/access', {
        method: 'PUT',
        etag: user.etag,
        body: { enabled: this.enabled, administrator: this.roleAdmin },
      });
      await this.load();
      await this.select(user.id);
      this.message.set('Account access updated. Existing sessions are invalidated.');
    });
  }
  reset() {
    void this.run(async () => {
      const user = this.selected()!;
      await this.api.request('/api/v1/admin/users/' + encodeURIComponent(user.id) + '/password', {
        method: 'POST',
        etag: user.etag,
        body: { new_password: this.resetPassword },
      });
      await this.select(user.id);
      this.message.set('Password reset. Existing sessions are invalidated.');
    });
  }
  saveGrant() {
    void this.run(async () => {
      const user = this.selected()!;
      await this.api.request(
        '/api/v1/admin/users/' +
          encodeURIComponent(user.id) +
          '/grants/' +
          idToken(this.grantParking),
        { method: 'PUT', etag: user.etag, body: this.grant },
      );
      await this.select(user.id);
      this.message.set('Parking assignment saved.');
    });
  }
  editGrant(g: Dto<'GrantDto'>) {
    this.grantParking = g.parking_id;
    this.grant = {
      configure: g.configure,
      approve: g.approve,
      operate: g.operate,
      history: g.history,
    };
  }
  revoke(id: string) {
    void this.run(async () => {
      const user = this.selected()!;
      await this.api.request(
        '/api/v1/admin/users/' + encodeURIComponent(user.id) + '/grants/' + idToken(id),
        { method: 'DELETE', etag: user.etag },
      );
      await this.select(user.id);
      this.message.set('Parking assignment removed.');
    });
  }
  createParking() {
    void this.run(async () => {
      await this.api.request('/api/v1/admin/parkings', {
        method: 'POST',
        body: {
          id: this.parkingId,
          name: this.parkingName,
          time_zone: this.parkingZone,
          audience: this.parkingAudience,
          address: this.parkingAddress || null,
          location: null,
        },
      });
      this.parkingId = '';
      this.parkingName = '';
      this.parkingAddress = '';
      await this.load();
      this.message.set(
        'Private parking created. Configure and publish it in the operations workspace.',
      );
    });
  }
  history(more = false) {
    void this.run(async () => {
      const page = (
        await this.api.request<Dto<'AuditPage'>>(
          '/api/v1/admin/audit?limit=50' +
            (more && this.nextAudit() ? '&after=' + this.nextAudit() : ''),
        )
      ).value;
      this.audit.set(more ? [...this.audit(), ...page.items] : page.items);
      this.nextAudit.set(page.next_after);
    });
  }
}
