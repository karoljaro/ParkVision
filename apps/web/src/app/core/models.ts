import type { components } from '../../../../../contracts/generated/public-v1';

export type Dto<K extends keyof components['schemas']> = components['schemas'][K];
export type Parking = Dto<'ParkingDto'>;
export type SpatialMap = Dto<'PublicMap'>;
export type Feature = Dto<'PublicFeature'>;
export type Snapshot = Dto<'AvailabilitySnapshot'>;
export type Slot = Dto<'AvailabilitySlot'>;
export type RoutePlan = Dto<'RouteResponse'>;
export type SlotView = {
  state: 'free' | 'occupied' | 'unknown' | 'stale' | 'estimate-free' | 'estimate-occupied' | 'held';
  label: string;
  symbol: string;
  eligible: boolean;
};

/** ADR015: encode the complete scalar UTF-8 identifier, never split composite IDs. */
export function idToken(id: string): string {
  return (
    '~' +
    btoa(Array.from(new TextEncoder().encode(id), (b) => String.fromCharCode(b)).join(''))
      .replaceAll('+', '-')
      .replaceAll('/', '_')
      .replace(/=+$/, '')
  );
}
export const parkingPath = (id: string) => `/api/v1/parkings/${idToken(id)}`;
export const operatorPath = (id: string) => `/api/v1/operator/parkings/${idToken(id)}`;

/** A topology is usable only with the snapshot's exact parking/map/configuration. */
export function routingMatchesSnapshot(
  routing: Pick<Dto<'RoutingCapabilities'>, 'parking_id' | 'pins'> | null,
  snapshot: Pick<Snapshot, 'parking_id' | 'map' | 'configuration_revision'> | null,
): boolean {
  return (
    !!routing &&
    !!snapshot?.map &&
    snapshot.configuration_revision !== null &&
    routing.parking_id === snapshot.parking_id &&
    routing.pins.map_id === snapshot.map.id &&
    String(routing.pins.map_revision) === String(snapshot.map.revision) &&
    String(routing.pins.configuration_revision) === String(snapshot.configuration_revision)
  );
}
