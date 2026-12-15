import {Statistics} from './statistics';
import { Views } from './views';
import { Component, OnDestroy, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Api, ApiError, errorMessage } from '../core/api';
import { readDocument } from '../core/documents';
import { Dto, Feature, operatorPath } from '../core/models';
import { ParkingPlan } from '../maps/parking-plan';
import { sourcePreview, SourceMap } from './source-map';

class ViewChanged extends Error {}
type Tab = 'stats' | 'views' | 'overview' | 'drafts' | 'runtime' | 'history';
@Component({
  selector: 'pv-workspace',
  imports: [FormsModule, ParkingPlan, Views,Statistics],
  templateUrl: './workspace.html',
  styleUrl: './workspace.scss',
})
export class Workspace implements OnDestroy {
  readonly api = inject(Api);
  readonly parkings = signal<Dto<'OperatorParking'>[]>([]);
  readonly parking = signal<Dto<'OperatorParking'> | null>(null);
  readonly permissions = signal<Dto<'GrantDto'> | null>(null);
  readonly drafts = signal<Dto<'DraftSummary'>[]>([]);
  readonly draft = signal<Dto<'DraftDto'> | null>(null);
  readonly deployments = signal<Dto<'DeploymentDto'>[]>([]);
  readonly cameras = signal<Dto<'CameraDto'>[]>([]);
  readonly binding = signal<Dto<'RuntimeBindingDto'> | null>(null);
  readonly audit = signal<Dto<'AuditDto'>[]>([]);
  readonly nextAudit = signal<string | number | null>(null);
  readonly tab = signal<Tab>('overview');
  readonly busy = signal(false);
  readonly message = signal('');
  readonly failure = signal(false);
  readonly source = signal('');
  readonly settings = signal('');
  readonly selectedFeature = signal<Feature | null>(null);
  readonly preview = computed(() =>
    this.parking() ? sourcePreview(this.source(), this.parking()!.id) : null,
  );
  readonly routingPreview = computed(() => {
    try {
      const routing = JSON.parse(this.settings()).routing;
      const graph = routing?.graph as Dto<'PublicRouteGraph'> | null;
      if (
        !graph ||
        !Array.isArray(graph.nodes) ||
        !Array.isArray(graph.edges) ||
        graph.nodes.some(
          (n) =>
            !Array.isArray(n.point) ||
            n.point.length !== 2 ||
            n.point.some((x) => !Number.isFinite(Number(x))),
        ) ||
        graph.edges.some(
          (e) => typeof e.id !== 'string' || typeof e.from !== 'string' || typeof e.to !== 'string',
        )
      )
        return null;
      return {
        graph,
        closedEdges: Array.isArray(routing.closed_edges) ? (routing.closed_edges as string[]) : [],
      };
    } catch {
      return null;
    }
  });
  readonly editable = computed(
    () => this.permissions()?.configure === true && !this.draft()?.approval,
  );
  readonly deployment = computed(
    () => this.deployments().find((d) => d.catalog_status === 'active') ?? null,
  );
  readonly dirty = computed(() =>
    this.draft()
      ? this.source() !== this.draft()!.source_utf8 ||
        this.settings() !== this.draft()!.settings_utf8
      : !!this.source(),
  );
  name = '';
  address = '';
  timeZone = 'UTC';
  published = false;
  latitude: string | number = '';
  longitude: string | number = '';
  comment = '';
  private readonly confirmation = signal(false);
  get confirmed() {
    return this.confirmation();
  }
  set confirmed(value: boolean) {
    this.confirmation.set(value);
  }
  coordinates = '';
  featureKind: Feature['kind'] = 'slot';
  featureShape: Feature['shape'] = 'Polygon';
  featureSlot = '';
  featureOrientation: string | number = '';
  private readonly packageEditor = signal<Dto<'RuntimePackageRequest'>>(this.emptyPackage());
  readonly savedPackage = signal<Dto<'RuntimePackageRequest'> | null>(null);
  readonly packageDirty = computed(() =>
    this.savedPackage()
      ? JSON.stringify(this.packageEditor()) !== JSON.stringify(this.savedPackage())
      : JSON.stringify(this.packageEditor()) !==
        JSON.stringify({
          ...this.emptyPackage(),
          slots: (this.preview()?.slots ?? []).map((s) => ({
            slot_id: s.id,
            authority_camera_id: null,
          })),
        }),
  );
  readonly packageLoading = signal(false);
  readonly pendingRouting = signal(false);
  readonly pendingGeometry = signal(false);
  readonly reviewDirty = computed(
    () =>
      this.dirty() ||
      this.packageDirty() ||
      this.packageLoading() ||
      this.pendingRouting() ||
      this.pendingGeometry(),
  );
  readonly runtimeError = signal('');
  readonly commandError = signal('');
  private draftGeneration = 0;
  private packageVersion = 0;
  get package() {
    return this.packageEditor();
  }
  set package(value: Dto<'RuntimePackageRequest'>) {
    this.packageEditor.set(structuredClone(value));
    this.packageVersion++;
    this.confirmed = false;
  }
  private emptyPackage(): Dto<'RuntimePackageRequest'> {
    return {
      agent_id: '',
      source_profile_sha256: '',
      mode: 'paced',
      source_class: 'demonstration',
      cameras: [],
      slots: [],
    };
  }
  updatePackage<K extends keyof Dto<'RuntimePackageRequest'>>(
    key: K,
    value: Dto<'RuntimePackageRequest'>[K],
  ) {
    this.package = { ...this.package, [key]: value };
  }
  updateCamera<K extends keyof Dto<'RuntimeCameraArtifact'>>(
    index: number,
    key: K,
    value: Dto<'RuntimeCameraArtifact'>[K],
  ) {
    this.package = {
      ...this.package,
      cameras: this.package.cameras.map((c, i) => (i === index ? { ...c, [key]: value } : c)),
    };
  }
  removeCamera(index: number) {
    this.package = { ...this.package, cameras: this.package.cameras.filter((_, i) => i !== index) };
  }
  updateAuthority(index: number, value: string | null) {
    this.package = {
      ...this.package,
      slots: this.package.slots.map((s, i) =>
        i === index ? { ...s, authority_camera_id: value } : s,
      ),
    };
  }
  discardPackage() {
    this.package = this.savedPackage() ?? this.emptyPackage();
    if (!this.savedPackage()) this.buildPackageSlots();
  }
  editSource(value: string) {
    this.confirmed = false;
    this.source.set(value);
    this.buildPackageSlots();
  }
  editSettings(value: string) {
    this.confirmed = false;
    this.settings.set(value);
    this.readRouting();
  }
  routingChanged() {
    this.confirmed = false;
    this.pendingRouting.set(true);
  }
  geometryChanged() {
    this.confirmed = false;
    this.pendingGeometry.set(true);
  }
  private current(generation: number, draftGeneration = this.draftGeneration) {
    return (
      !this.destroyed && generation === this.generation && draftGeneration === this.draftGeneration
    );
  }
  private async request<T>(...args: Parameters<Api['request']>) {
    const generation = this.generation,
      draftGeneration = this.draftGeneration;
    try {
      const reply = await this.api.request<T>(...args);
      if (!this.current(generation, draftGeneration)) throw new ViewChanged();
      return reply;
    } catch (error) {
      if (!this.current(generation, draftGeneration)) throw new ViewChanged();
      throw error;
    }
  }
  driveLinks: Dto<'DriveLink'>[] = [];
  newLink() {
    this.driveLinks.push({
      key: crypto.randomUUID(),
      start: '',
      name: '',
      enabled: true,
      demonstration: false,
    });
    this.routingChanged();
  }
  rotate(link: Dto<'DriveLink'>) {
    link.key = crypto.randomUUID();
    this.routingChanged();
  }
  graphText = '';
  entrancesText = '';
  closedEdges = '';
  legacyAgent = '';
  legacyManifest = '';
  legacyPolicy = '';
  command: Dto<'CommandDto'> | null = null;
  private generation = 0;
  private polling = false;
  private destroyed = false;
  private poll = setInterval(() => {
    if (!document.hidden && !this.busy() && !this.polling && this.parking())
      void this.refreshRuntime();
  }, 3000);
  constructor() {
    void this.run(async () => {
      this.parkings.set(
        (await this.request<Dto<'OperatorParking'>[]>('/api/v1/operator/parkings')).value,
      );
      if (this.parkings()[0]) await this.select(this.parkings()[0].id);
    });
  }
  async run(action: () => Promise<void>) {
    if (this.busy()) return;
    this.busy.set(true);
    this.message.set('');
    this.failure.set(false);
    try {
      await action();
    } catch (e) {
      if (e instanceof ViewChanged) return;
      this.failure.set(true);
      this.message.set(
        e instanceof ApiError && e.status === 412
          ? 'This item changed on the server. Refresh it before trying again.'
          : errorMessage(e),
      );
    } finally {
      this.busy.set(false);
    }
  }
  base() {
    return operatorPath(this.parking()!.id);
  }
  async select(id: string) {
    const generation = ++this.generation;
    this.command = null;
    this.runtimeError.set('');
    this.commandError.set('');
    this.polling = false;
    this.permissions.set(null);
    this.parking.set(null);
    this.drafts.set([]);
    this.deployments.set([]);
    this.audit.set([]);
    this.cameras.set([]);
    this.binding.set(null);
    this.newDraft();
    const base = operatorPath(id);
    const [parking, permissions, drafts, cameras, deployments] = await Promise.all([
      this.request<Dto<'OperatorParking'>>(base),
      this.request<Dto<'GrantDto'>>(base + '/permissions'),
      this.request<Dto<'DraftSummary'>[]>(base + '/drafts'),
      this.request<Dto<'CameraDto'>[]>(base + '/cameras'),
      this.request<Dto<'DeploymentDto'>[]>(base + '/deployments'),
    ]);
    if (generation !== this.generation || this.destroyed) return;
    this.parking.set(parking.value);
    this.permissions.set(permissions.value);
    this.drafts.set(drafts.value);
    this.cameras.set(cameras.value);
    this.deployments.set(deployments.value);
    this.editDetails();
    try {
      const binding = (await this.request<Dto<'RuntimeBindingDto'>>(base + '/runtime-binding'))
        .value;
      if (generation === this.generation) this.binding.set(binding);
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) throw e;
    }
  }
  editDetails() {
    const p = this.parking()!;
    this.name = p.name;
    this.address = p.address ?? '';
    this.timeZone = p.time_zone;
    this.published = p.published;
    this.latitude = String(p.location?.latitude ?? '');
    this.longitude = String(p.location?.longitude ?? '');
  }
  async reloadParking() {
    const p = (await this.request<Dto<'OperatorParking'>>(this.base())).value;
    this.parking.set(p);
    this.parkings.update((items) => items.map((x) => (x.id === p.id ? p : x)));
  }
  saveParking() {
    void this.run(async () => {
      if (!String(this.latitude).trim() !== !String(this.longitude).trim())
        throw new Error('Provide both latitude and longitude, or leave both empty.');
      const location = String(this.latitude).trim()
        ? { latitude: Number(this.latitude), longitude: Number(this.longitude) }
        : null;
      if (
        location &&
        (!Number.isFinite(location.latitude) ||
          !Number.isFinite(location.longitude) ||
          Math.abs(location.latitude) > 90 ||
          Math.abs(location.longitude) > 180)
      )
        throw new Error('Enter valid coordinates.');
      const body: Dto<'ParkingWrite'> = {
        name: this.name,
        address: this.address || null,
        time_zone: this.timeZone,
        published: this.published,
        location,
      };
      this.parking.set(
        (
          await this.request<Dto<'OperatorParking'>>(this.base(), {
            method: 'PATCH',
            body,
            etag: this.parking()!.etag,
          })
        ).value,
      );
      this.message.set('Parking details saved.');
    });
  }
  newDraft() {
    this.draftGeneration++;
    this.packageLoading.set(false);
    this.savedPackage.set(null);
    this.pendingRouting.set(false);
    this.pendingGeometry.set(false);
    this.draft.set(null);
    this.source.set('');
    this.settings.set('');
    this.selectedFeature.set(null);
    this.comment = '';
    this.confirmed = false;
    this.package = {
      agent_id: '',
      source_profile_sha256: '',
      mode: 'paced',
      source_class: 'demonstration',
      cameras: [],
      slots: [],
    };
    this.driveLinks = [];
    this.graphText = '';
    this.entrancesText = '';
    this.closedEdges = '';
  }
  async openDraft(id: string) {
    this.newDraft();
    this.packageLoading.set(true);
    const generation = this.generation,
      draftGeneration = this.draftGeneration,
      base = this.base();
    try {
      const draft = (await this.request<Dto<'DraftDto'>>(base + '/drafts/' + id)).value;
      const details = draft.runtime_package
        ? (
            await this.request<Dto<'RuntimePackageDetails'>>(
              base + '/drafts/' + id + '/runtime-package',
            )
          ).value
        : null;
      if (details && details.summary.sha256 !== draft.runtime_package?.sha256)
        throw new Error('Runtime package commitment mismatch. Reload the draft.');
      this.draft.set(draft);
      this.source.set(draft.source_utf8);
      this.settings.set(draft.settings_utf8);
      this.readRouting();
      this.savedPackage.set(details ? structuredClone(details.package) : null);
      this.package = details?.package ?? this.emptyPackage();
      if (!details) this.buildPackageSlots();
    } finally {
      if (this.current(generation, draftGeneration)) this.packageLoading.set(false);
    }
  }
  async importFile(event: Event, kind: 'source' | 'settings') {
    const file = (event.target as HTMLInputElement).files?.[0];
    if (!file) return;
    void this.run(async () => {
      if (file.size > (kind === 'source' ? 8 * 1024 * 1024 : 64 * 1024))
        throw new Error('The selected document exceeds the API size limit.');
      const generation = this.generation,
        draftGeneration = this.draftGeneration;
      const text = await readDocument(file, kind === 'source' ? 8 * 1024 * 1024 : 64 * 1024);
      if (!this.current(generation, draftGeneration)) throw new ViewChanged();
      this.confirmed = false;
      JSON.parse(text);
      if (kind === 'source') {
        this.source.set(text);
        this.buildPackageSlots();
      } else {
        this.settings.set(text);
        this.readRouting();
      }
      this.message.set('Document imported. Validate and save the draft before approval.');
    });
    (event.target as HTMLInputElement).value = '';
  }
  buildPackageSlots() {
    const map = this.preview();
    if (!map) return;
    this.package = {
      ...this.package,
      slots: map.slots.map((s) => ({
        slot_id: s.id,
        authority_camera_id:
          this.package.slots.find((a) => a.slot_id === s.id)?.authority_camera_id ?? null,
      })),
    };
  }
  readRouting() {
    this.pendingRouting.set(false);
    try {
      const settings = JSON.parse(this.settings()) as {
        routing?: {
          links?: Dto<'DriveLink'>[];
          graph?: unknown;
          entrances?: unknown;
          closed_edges?: string[];
        };
      };
      this.driveLinks = Array.isArray(settings.routing?.links)
        ? settings.routing.links.filter((l) => !!l && typeof l === 'object')
        : [];
      this.graphText = JSON.stringify(settings.routing?.graph ?? null, null, 2);
      this.entrancesText = JSON.stringify(settings.routing?.entrances ?? [], null, 2);
      this.closedEdges = (settings.routing?.closed_edges ?? []).join('\n');
    } catch {
      /* Raw document validation supplies the error. */
    }
  }
  applyRouting() {
    void this.run(async () => {
      const settings = JSON.parse(this.settings()) as Record<string, unknown>;
      settings['routing'] = {
        links: this.driveLinks,
        graph: JSON.parse(this.graphText || 'null'),
        entrances: JSON.parse(this.entrancesText || '[]'),
        closed_edges: this.closedEdges
          .split('\n')
          .map((s) => s.trim())
          .filter(Boolean),
      };
      this.settings.set(JSON.stringify(settings, null, 2));
      this.confirmed = false;
      this.pendingRouting.set(false);
      this.message.set(
        'Routing changes applied to the unsaved settings. Validate and save the draft.',
      );
    });
  }
  chooseFeature(feature: Feature) {
    this.selectedFeature.set(feature);
    this.pendingGeometry.set(false);
    this.coordinates = JSON.stringify(feature.coordinates, null, 2);
    this.featureKind = feature.kind;
    this.featureShape = feature.shape;
    this.featureSlot = feature.slot_id ?? '';
    this.featureOrientation = String(feature.orientation_deg ?? '');
  }
  applyGeometry() {
    void this.run(async () => {
      const feature = this.selectedFeature();
      if (!feature) return;
      const source = JSON.parse(this.source()) as SourceMap;
      const target = source.features.find((f) => f.id === feature.id);
      if (!target) return;
      const coordinates = JSON.parse(this.coordinates) as unknown;
      if (
        !Array.isArray(coordinates) ||
        coordinates.some(
          (p) =>
            !Array.isArray(p) ||
            p.length !== 2 ||
            p.some((n: unknown) => typeof n !== 'number' || !Number.isFinite(n)),
        )
      )
        throw new Error('Coordinates must be finite [x, y] pairs.');
      target.coordinates = coordinates;
      target.kind = this.featureKind;
      target.shape = this.featureShape;
      target.slot_id = this.featureSlot || null;
      target.orientation_deg = String(this.featureOrientation).trim()
        ? Number(this.featureOrientation)
        : null;
      this.source.set(JSON.stringify(source, null, 2));
      this.confirmed = false;
      this.pendingGeometry.set(false);
      this.buildPackageSlots();
      this.message.set('Geometry updated locally. Validate and save this draft.');
    });
  }
  async validate() {
    const result = (
      await this.request<Dto<'ValidationDto'>>(this.base() + '/drafts/validate', {
        method: 'POST',
        body: { source_utf8: this.source(), settings_utf8: this.settings() },
      })
    ).value;
    this.message.set(
      `Valid draft · ${result.slots} slots · ${result.cameras} cameras. ${result.warnings.join(' ')}`,
    );
  }
  saveDraft() {
    void this.run(async () => {
      if (this.pendingRouting() || this.pendingGeometry())
        throw new Error('Apply the pending geometry and routing edits before saving.');
      const draft = this.draft();
      const body: Dto<'DraftWrite'> = {
        source_utf8: this.source(),
        settings_utf8: this.settings(),
      };
      const value = (
        await this.request<Dto<'DraftDto'>>(
          this.base() + '/drafts' + (draft ? '/' + draft.id : ''),
          { method: draft ? 'PUT' : 'POST', body, etag: draft?.etag ?? this.parking()!.etag },
        )
      ).value;
      this.draft.set(value);
      this.savedPackage.set(null);
      this.confirmed = false;
      await this.refreshDrafts();
      this.message.set('Draft saved. Review geometry and runtime package before approval.');
    });
  }
  async refreshDrafts() {
    this.drafts.set((await this.request<Dto<'DraftSummary'>[]>(this.base() + '/drafts')).value);
  }
  addCamera() {
    this.package = {
      ...this.package,
      cameras: [
        ...this.package.cameras,
        {
          camera_id: '',
          configuration_kind: 'approved',
          trust_mode: 'demonstration',
          configuration_utf8: '',
        },
      ],
    };
  }
  async cameraFile(event: Event, index: number) {
    const file = (event.target as HTMLInputElement).files?.[0];
    if (!file) return;
    void this.run(async () => {
      const generation = this.generation,
        draftGeneration = this.draftGeneration,
        version = this.packageVersion;
      const text = await readDocument(file, 8 * 1024 * 1024);
      if (!this.current(generation, draftGeneration)) throw new ViewChanged();
      if (version !== this.packageVersion)
        throw new Error('Package changed while reading the file. Select it again.');
      this.updateCamera(index, 'configuration_utf8', text);
    });
    (event.target as HTMLInputElement).value = '';
  }
  savePackage() {
    void this.run(async () => {
      if (this.dirty() || this.pendingRouting() || this.pendingGeometry())
        throw new Error('Save the geometry and settings before preparing the runtime package.');
      const draft = this.draft()!,
        base = this.base() + '/drafts/' + draft.id + '/runtime-package';
      const body = structuredClone(this.package),
        version = this.packageVersion;
      this.confirmed = false;
      const saved = (
        await this.request<Dto<'DraftDto'>>(base, { method: 'PUT', body, etag: draft.etag })
      ).value;
      const details = (await this.request<Dto<'RuntimePackageDetails'>>(base)).value;
      if (details.summary.sha256 !== saved.runtime_package?.sha256)
        throw new Error('Runtime package commitment mismatch. Reload the draft.');
      this.draft.set(saved);
      this.savedPackage.set(structuredClone(details.package));
      if (version === this.packageVersion) this.package = details.package;
      await this.refreshDrafts();
      this.message.set('Runtime package prepared and bound to this draft version.');
    });
  }
  approve() {
    void this.run(async () => {
      if (!this.confirmed || !this.comment.trim() || this.reviewDirty())
        throw new Error(
          'Save and review the exact draft, then confirm the decision with a comment.',
        );
      const d = this.draft()!;
      this.draft.set(
        (
          await this.request<Dto<'DraftDto'>>(this.base() + '/drafts/' + d.id + '/approve', {
            method: 'POST',
            etag: d.etag,
            body: {
              sha256: d.sha256,
              runtime_package_sha256: d.runtime_package?.sha256 ?? null,
              comment: this.comment,
            },
          })
        ).value,
      );
      await this.openDraft(d.id);
      await this.refreshDrafts();
      this.message.set(
        'Approval recorded for this immutable draft. Activation is a separate action.',
      );
    });
  }
  activate() {
    void this.run(async () => {
      const d = this.draft()!;
      await this.request<Dto<'DeploymentDto'>>(this.base() + '/deployments', {
        method: 'POST',
        etag: this.parking()!.etag,
        body: { draft_id: d.id, sha256: d.sha256 },
      });
      await this.reloadParking();
      await this.refreshRuntime();
      await this.refreshDrafts();
      this.tab.set('runtime');
      this.message.set(
        'Catalog revision activated. Runtime reconciliation is tracked separately below.',
      );
    });
  }
  async refreshRuntime() {
    if (!this.parking() || this.polling) return;
    const generation = this.generation,
      base = this.base();
    this.polling = true;
    try {
      try {
        const deployments = (await this.request<Dto<'DeploymentDto'>[]>(base + '/deployments'))
          .value;
        if (generation !== this.generation) return;
        this.deployments.set(deployments);
        this.runtimeError.set('');
      } catch (error) {
        if (generation === this.generation && !(error instanceof ViewChanged))
          this.runtimeError.set(
            'Runtime status unavailable; last known state shown · ' + errorMessage(error),
          );
        return;
      }
      const pending = this.command;
      if (pending?.status === 'pending') {
        try {
          const command = (
            await this.request<Dto<'CommandDto'>>(
              base + '/commands/' + encodeURIComponent(pending.id),
            )
          ).value;
          if (generation === this.generation && this.command === pending) {
            this.command = command;
            this.commandError.set('');
          }
        } catch (error) {
          if (
            generation === this.generation &&
            this.command === pending &&
            !(error instanceof ViewChanged)
          )
            this.commandError.set('Command result unavailable · ' + errorMessage(error));
        }
      }
    } finally {
      if (generation === this.generation) this.polling = false;
    }
  }
  retry() {
    void this.run(async () => {
      await this.request(this.base() + '/deployments/' + this.deployment()!.id + '/reconcile', {
        method: 'POST',
        etag: this.parking()!.etag,
      });
      await this.refreshRuntime();
      this.message.set('A new reconciliation attempt was requested.');
    });
  }
  sendCommand(kind: 'start' | 'stop' | 'restart') {
    void this.run(async () => {
      const d = this.deployment(),
        binding = this.binding();
      const agent = d?.desired?.agent_id ?? binding?.agent_id,
        manifest = d?.desired?.package_sha256 ?? binding?.manifest_sha256;
      if (!agent || !manifest)
        throw new Error('Prepare an approved runtime package or runtime binding first.');
      this.command = (
        await this.request<Dto<'CommandDto'>>(this.base() + '/commands', {
          method: 'POST',
          etag: this.parking()!.etag,
          body: { kind, agent_id: agent, manifest_sha256: manifest },
        })
      ).value;
      await this.refreshRuntime();
      this.message.set(kind + ' requested. Follow the durable command result.');
    });
  }
  bindRuntime() {
    void this.run(async () => {
      this.binding.set(
        (
          await this.request<Dto<'RuntimeBindingDto'>>(this.base() + '/runtime-binding', {
            method: 'PUT',
            etag: this.parking()!.etag,
            body: {
              agent_id: this.legacyAgent,
              manifest_sha256: this.legacyManifest,
              policy: JSON.parse(this.legacyPolicy),
            },
          })
        ).value,
      );
      this.message.set('Preprovisioned runtime binding recorded.');
    });
  }
  history(more = false) {
    void this.run(async () => {
      const page = (
        await this.request<Dto<'AuditPage'>>(
          this.base() +
            '/history?limit=50' +
            (more && this.nextAudit() ? '&after=' + this.nextAudit() : ''),
        )
      ).value;
      this.audit.set(more ? [...this.audit(), ...page.items] : page.items);
      this.nextAudit.set(page.next_after);
    });
  }
  ngOnDestroy() {
    this.destroyed = true;
    this.generation++;
    clearInterval(this.poll);
    this.source.set('');
    this.settings.set('');
    this.package = this.emptyPackage();
    this.savedPackage.set(null);
  }
}
