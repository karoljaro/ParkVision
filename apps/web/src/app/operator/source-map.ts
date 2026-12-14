import type { Feature, SpatialMap } from '../core/models';

// Only an editor view of the existing Engine schema, never an alternate persistence model.
export interface SourceMap {
  schema_version: number;
  kind: string;
  id: string;
  revision: number;
  parkings: { id: string; name: string }[];
  frames: SpatialMap['frames'];
  areas: {
    id: string;
    parking_id: string;
    frame_id: string;
    name: string;
    level?: string | null;
  }[];
  slots: SpatialMap['slots'];
  features: (Omit<Feature, 'parking_id'> & { [key: string]: unknown })[];
  [key: string]: unknown;
}
export function sourcePreview(text: string, parking: string): SpatialMap | null {
  try {
    const source = JSON.parse(text) as SourceMap;
    if (
      source.kind !== 'parkvision_spatial_map' ||
      !Array.isArray(source.features) ||
      !Array.isArray(source.areas) ||
      !Array.isArray(source.frames)
    )
      return null;
    if (
      source.features.some(
        (f) =>
          !Array.isArray(f.coordinates) ||
          !f.coordinates.length ||
          f.coordinates.some(
            (p) =>
              !Array.isArray(p) || p.length !== 2 || p.some((n) => !Number.isFinite(Number(n))),
          ),
      )
    )
      return null;
    return {
      schema_version: 1,
      kind: 'parkvision_public_spatial_map',
      source_schema_version: 1,
      representation_version: 1,
      map: { id: source.id, revision: source.revision },
      source_sha256: '',
      parking_id: parking,
      audience: 'demonstration',
      frames: source.frames,
      areas: source.areas
        .filter((a) => a.parking_id === parking)
        .map((a) => ({ ...a, level_id: a.level ?? null, sector_id: null })),
      slots: source.slots.filter((s) => s.parking_id === parking),
      features: source.features
        .filter((f) => source.areas.some((a) => a.id === f.area_id && a.parking_id === parking))
        .map((f) => ({ ...f, parking_id: parking })),
      representation_sha256: '',
    };
  } catch {
    return null;
  }
}
