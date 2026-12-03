# Spatial mapping v1

Engine 0.2 exports a static parking map independently of Occupancy. Existing `ParkingConfiguration` v1, camera projections and qualified runtime remain compatible. The new map contract is `schema_version: 1`, `kind: parkvision_spatial_map`. `parkvision.spatial.model.validate_map`, `load_map` and `save_map` implement its strict validator and round trip. Export creates a new file and refuses to replace an existing revision.

## Identities and coordinates

| Record | Fields and meaning |
| --- | --- |
| Map | `id`, `revision`, `parkings`, `frames`, `areas`, `slots`, `features`, `cameras`. Revision belongs to geometry, never to an occupancy frame. |
| Parking | `id`, `name`. Several independent parkings may coexist without being reconstructed as one physical site. |
| Coordinate frame | `id`, `kind`, `units`, `axes`, `reference`. `image/pixel`, `schematic/local_unit`, `metric/metre`, `geographic/degree` are distinct. Image axes are right/down; local planes explicitly select right/down or right/up. Geographic axes are longitude/latitude and require `EPSG:4326`. |
| Area | `id`, `parking_id`, `frame_id`, `name`, nullable `level`. An area may be a sector, floor, extension or independent part. Areas need not share a coordinate frame. |
| Physical slot registry | `parking_id`, `id`, nullable `label`. A physical slot can exist without a map polygon or camera projection in the selected export. Absence of coverage never means free. |
| Feature | `id`, `area_id`, `kind`, `shape`, `coordinates`, nullable `slot_id`, nullable `orientation_deg`, `provenance`. Kinds include slot, boundary, driveable surface, lane, entrance, exit, obstacle and connection. Shapes are simple Polygon, LineString or Point. Polygon rings omit the repeated closing vertex. |
| Camera | `parking_id`, `camera_id`, `area_ids`, `image_size`, configuration revision/SHA256, normalized `projections`, per-area `transforms`. Cameras and slots are scoped by parking. Several cameras can project the same physical slot. Area coverage is explicit even without a transform. |
| Provenance | `status` (`detected`, `inferred`, `operator_approved`), `method`, `source`, nullable `confidence`, nullable `approval_ref`, `extrapolated`. Approval references are required only for an externally approved feature. The builder always creates inferred proposals and never creates approval metadata. |

Join dynamic Occupancy by **`(parking_id, slot_id)`**, not feature order or camera ROI number. The automatic map builder derives stable feature IDs from this pair; geometry edits preserve them. Initial LSD proposal labels are provisional: the operator assigns persistent physical identities during review. A given physical slot has at most one map polygon and may have many camera projections.

`orientation_deg` is a principal undirected axis in `[0,180)`, measured in the declared coordinate axes. It is an inferred shape descriptor, not the direction of entry or traffic. Symmetric shapes have `null` orientation. Slot dimensions and rotations are retained individually; there is no equal-size assumption.

Local JSON is the primary export. `to_geojson` refuses local, pixel and schematic coordinates. It only emits WGS84 geometry already supplied with an explicit geographic frame, closes and orients polygon rings, and rejects unsplit antimeridian crossings. The engine does not derive geographic registration or a physical scale from an ordinary camera image.

## Transform and operator workflow

1. Reuse an approved configuration or a separate LabelMe draft from `geometry_setup propose` / `propose-sequence`. Existing LSD, grouping, line fitting, marking pairing, L/T/X topology and slot assembly remain the proposal pipeline. Paint, road edges, occlusions and unresolved candidates still need review.
2. Select a coordinate frame and camera/area relationship. Without external information, export image space or a clearly labelled schematic. A planar homography can rectify a ground plane; it cannot measure unseen geometry, remove vehicle-height parallax or correct arbitrary nonplanar ground/lens distortion.
3. Supply at least four distributed ground FIT correspondences. For validation, reserve at least three spatially distinct noncollinear CHECK points on independently identified physical references. Numerical distinctness alone cannot establish physical independence. Metric coordinates additionally require measured references; geographic coordinates require a separate valid georeference. Do not copy FIT points into CHECK.
4. Inspect FIT/CHECK inverse reprojection error in camera pixels, map-coordinate residuals, support coverage, extrapolation and the source comparison. `GroundTransform.passes_checks(limit)` is a numerical diagnostic, not camera qualification, operator approval or a physical accuracy certificate. A four-corner schematic has no independent accuracy evidence even when its FIT error is nearly zero.
5. Review the map and store a new geometry revision. Add boundaries, roads, entrances and inaccessible areas only with supporting evidence or explicit operator configuration. The runtime never rebuilds this map per frame.

Control file keys are exactly `camera_id`, `configuration_sha256`, `frame`, `fit_image`, `fit_map`, `check_image`, `check_map`. Image coordinates use full-frame pixel centres. Target points use the frame units/axes. The file pins the selected camera and the configuration/annotation hash. Example target frame: `{"id":"row-local","kind":"schematic","units":"local_unit","axes":"x_right_y_down","reference":"arbitrary schematic scale"}`. Empty CHECK arrays are allowed for a proposal and do not pass validation.

```bash
parkvision-spatial-map --annotation draft.json --reference reference.png \
  --control-points controls.json --map-id parking-map --area-id visible-row \
  --output-dir new-map-proposal

# Approved configuration input; --control-points is optional for image-space export.
parkvision-spatial-map --configuration parking-r1.json --camera-id camera-east \
  --map-id parking-map --area-id east --output-dir new-image-map
```

Output includes `map.json`, `map.svg`, `diagnostics.json` and, with a reference image and transform, `comparison.png`. The PNG is a diagnostic perspective comparison. Elevated objects in a warped image are not reconstructed ground geometry. The SVG renders each area separately, including its coordinate kind and units. Neither output is a frontend application.

## Experimental routing

`parkvision.spatial.routing` accepts a separate graph pinned by `map_id` and `map_revision`. Nodes declare an area, local point and kind (`junction`, `entrance`, `exit`, `slot_access`, `connection`); access nodes bind a physical slot. Each edge explicitly declares source/target, positive cost, provenance status and source reference. Edges are directed. A reverse edge is a separate declaration. Weight units are relative, metres or seconds; cross-area/floor costs must be supplied explicitly, never calculated between unrelated local coordinates.

`shortest_route(graph, map, start, parking_id, slot_id)` excludes unapproved edges. `allow_proposed=True` enables a clearly marked experimental demonstration. No roads, connections or slot access points are synthesized from gaps between ROI. This module does not validate driveable clearance, vehicle turning radius, traffic regulations or current availability, and is not a navigation service.

## Multiple cameras and execution

`CameraGeometry` is an immutable sequence carrying parking, camera, configuration hash/revision, image size and actual projection contents. Pixel polygons and areas are prepared once. ROI4 crop/mask plans use a bounded CPU cache of 128 entries, keyed by this identity, dimensions, polygon and recipe. Changing geometry, camera, configuration, revision, resolution or recipe invalidates the plan. Legacy callers without configuration context use actual projection contents as a conservative cache identity. RGB pixels and inference outputs are never cached across frames.

`ModelPool` shares local weights and serializes inference per model instance. This is a simple execution boundary for future GPU scheduling; it does not batch different cameras or provide process supervision. Temporal state remains per session. The qualified CLI still requires complete projection coverage in its selected camera; this release does not relax that gate.

`AvailabilityRegistry` demonstrates aggregation of typed qualified temporal states. An explicit authority assigns at most one camera per physical slot. Unmapped/unseen slots remain unknown. There is no automatic overlap fusion or failover. Each camera explicitly registers its configuration and session identity; restart/invalidation removes only that camera's contribution, and late results from its old session are rejected. Read-time validity uses the minimum temporal/view expiry and never promotes held or demonstration estimates. Partial bundles withdraw omitted contributions. `controlled_replay` identifies synthetic clock tests separately from host-UTC operation. The registry is owned by one coordinator and is not an external publication API.

The engine keeps the accepted detector, classifiers, trust levels, rule D, Camera Integrity and temporal thresholds. Detector, ROI, tracking and view checks remain coupled to existing observation semantics. Separate cadence decisions require new quality evidence: skipping a detector or view check must not reuse expired evidence. Qualified Occupancy already runs without diagnostic rendering; the recorded demonstration keeps its synchronized image/sample contract and durable publication.


## Review corrections in 0.2.1

`AvailabilityRegistry.observe` requires a keyword-only nonnegative integer `bundle_sequence`. The single coordinator assigns it monotonically per registered camera session **before dispatching work**, including empty bundles and revocations. Do not assign it on receipt. All camera bundles describe the complete current contribution of that camera. Duplicate or older dispatch ordinals are rejected atomically; receipt timestamps may be equal but may not go backwards.

The registry also retains per-slot source-observation sequence/update watermarks after omission. A newer receipt or bundle ordinal cannot overwrite newer temporal evidence with an older source observation. Omission, nonconfirmed/unqualified state or loss of view validity prevents the same confirmation from restoring availability: a genuinely newer source observation is required. Invalid bundles change neither contributions nor watermarks. Invalidation removes that camera's contribution; restart must explicitly register a distinct session identity. Map/configuration changes still require a matching new registry. Memory for watermarks is limited by the configured cameras and physical slots, not the number of frames. This is a deliberate correction to the preliminary 0.2.0 internal registry API; there is no fallback that derives ordering from arrival time. Existing publication schema v1 is unchanged.

Both supported inference methods, `SharedModels.predict` and `predict_frame`, use the same execution lock, including exception paths. Model metadata remains accessible through the wrapper.

For a slot with a known map polygon, `slot_access.area_id` must equal that polygon's area. Cross-area/floor travel must reach an access node in the correct area through explicitly configured directed edges. A slot without a polygon may retain a configured access point; the engine does not invent its physical area or a transfer relation.

Standalone GeoJSON includes `map_id` and `map_revision` at collection level and, for every feature, resolved `parking_id`, `map_id` and `map_revision` alongside its existing properties/provenance. A consumer can join a physical slot by `(parking_id, slot_id)` without an external area lookup. Antimeridian checks include the closing segment only for Polygon rings, never for an open LineString.

### F01-R1 correction in 0.2.2

Before replacing a camera contribution, observe checks the previous view deadline. Reaching that exclusive deadline requires a newer source observation before availability can return, even if snapshot was never polled during the gap. A rejected bundle commits neither the withdrawal transition nor receipt/dispatch cursors. The next valid bundle independently checks the retained prior deadline. Renewal before expiry without a gap remains allowed within the unchanged Occupancy TTL.
