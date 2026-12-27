// packages/dashboard/src/lib/pakistan-map.ts
// Shared Pakistan framing for every Leaflet map in the dashboard.
//
// The flood map used to open on the station cluster with no pan/zoom limits,
// so a drag or scroll could lose Pakistan entirely (ocean, other countries,
// repeated world copies). These constants lock every map to Pakistan:
// the initial/overview view fits the country, panning stops at a padded
// national extent, and zoom stays between "whole country" and "district
// detail". District polygons and stations all sit well inside these bounds
// (corridor districts span roughly lat 24.9-34.5, lng 68.1-74.9).

export type LatLngTuple = [number, number]
export type LatLngBoundsTuple = [LatLngTuple, LatLngTuple]

/** Tight national extent used for the initial / reset / overview fit. */
export const PAKISTAN_BOUNDS: LatLngBoundsTuple = [
  [23.5, 60.9], // south-west (Arabian Sea coast, Balochistan)
  [37.1, 77.9], // north-east (Gilgit-Baltistan / AJK)
]

/**
 * Hard pan limit: national extent plus ~1.5 degrees of breathing room so
 * border districts are never glued to the panel edge at high zoom, while
 * the user still cannot pan away to another country or open ocean.
 */
export const PAKISTAN_MAX_BOUNDS: LatLngBoundsTuple = [
  [22.0, 59.4],
  [38.2, 79.4],
]

export const PAKISTAN_CENTER: LatLngTuple = [30.4, 69.4]

/** Zoomed fully out the whole country still fits a typical panel. */
export const PAKISTAN_MIN_ZOOM = 5

/** District/station detail; deeper zoom only magnifies coarse polygons. */
export const PAKISTAN_MAX_ZOOM = 12

/** Padding (px) kept around Pakistan on fit/reset so labels are not clipped. */
export const PAKISTAN_FIT_PADDING: [number, number] = [16, 16]

export function isWithinPakistan(lat: number, lng: number): boolean {
  const [[south, west], [north, east]] = PAKISTAN_BOUNDS
  return lat >= south && lat <= north && lng >= west && lng <= east
}
