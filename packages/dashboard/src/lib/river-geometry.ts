// packages/dashboard/src/lib/river-geometry.ts
// River Corridor geometry + station status for the flood map.
//
// The chosen design ("River Corridor") makes the Indus the hero line with
// Kabul / Jhelum / Chenab / Panjnad as lighter tributaries and one labelled
// node per station. Paths below are APPROXIMATE geographic polylines through
// the station coordinates the API reports (Tarbela 34.086,72.716 · Kabul @
// Nowshera 34.010,71.580 · Mangla 33.215,73.640 · Chenab @ Marala
// 32.480,74.560 · Kalabagh 32.960,71.490 · Chashma 32.485,71.480 · Taunsa
// 30.805,70.880 · Panjnad 28.400,69.700 · Guddu 28.430,68.940 · Sukkur
// 27.690,68.410 · Kotri 25.370,68.350); tributaries end at their real
// confluences (Kabul→Indus near Attock, Jhelum→Chenab at Trimmu,
// Chenab/Panjnad→Indus above Guddu). The page copy labels them approximate.
// Station flows/status always come from the API — nothing here is a reading.

export type LatLng = [number, number]

export interface CorridorRiver {
  name: string
  /** 'main' = Indus hero line; 'tributary' = lighter feeder. */
  kind: 'main' | 'tributary'
  path: LatLng[]
}

// Indus: Tarbela → Kalabagh → Chashma → Taunsa → Guddu → Sukkur → Kotri → sea
const INDUS_PATH: LatLng[] = [
  [34.086, 72.716], // Tarbela
  [33.95, 72.68],
  [33.8, 72.55],
  [33.62, 72.34], // Kabul joins near Attock
  [33.4, 72.25],
  [33.2, 72.1],
  [33.0, 71.8],
  [32.96, 71.49], // Kalabagh
  [32.8, 71.45],
  [32.65, 71.42],
  [32.485, 71.48], // Chashma
  [32.3, 71.4],
  [32.1, 71.3],
  [31.9, 71.2],
  [31.7, 71.1],
  [31.5, 71.0],
  [31.3, 70.95],
  [31.1, 70.9],
  [30.805, 70.88], // Taunsa
  [30.6, 70.8],
  [30.4, 70.7],
  [30.2, 70.55],
  [30.0, 70.4],
  [29.8, 70.2],
  [29.6, 70.0],
  [29.4, 69.85],
  [29.2, 69.7],
  [29.0, 69.55],
  [28.8, 69.4],
  [28.6, 69.2],
  [28.52, 69.08], // Panjnad joins above Guddu
  [28.43, 68.94], // Guddu
  [28.3, 68.85],
  [28.1, 68.75],
  [27.9, 68.65],
  [27.69, 68.41], // Sukkur
  [27.5, 68.38],
  [27.3, 68.36],
  [27.1, 68.35],
  [26.9, 68.34],
  [26.7, 68.34],
  [26.5, 68.34],
  [26.3, 68.34],
  [26.1, 68.34],
  [25.9, 68.34],
  [25.7, 68.34],
  [25.5, 68.34],
  [25.37, 68.35], // Kotri
  [25.0, 68.3],
  [24.6, 68.05],
  [24.25, 67.75], // Indus delta
]

// Kabul: border → Nowshera → Indus near Attock
const KABUL_PATH: LatLng[] = [
  [34.45, 70.95],
  [34.35, 71.15],
  [34.25, 71.32],
  [34.15, 71.45],
  [34.01, 71.58], // Kabul @ Nowshera
  [33.95, 71.68],
  [33.88, 71.8],
  [33.8, 71.92],
  [33.72, 72.08],
  [33.66, 72.22],
  [33.62, 72.34], // joins the Indus
]

// Jhelum: Mangla → Trimmu, where it joins the Chenab
const JHELUM_PATH: LatLng[] = [
  [33.215, 73.64], // Mangla
  [33.05, 73.68],
  [32.93, 73.73], // Jhelum city
  [32.75, 73.55],
  [32.55, 73.25],
  [32.35, 72.95],
  [32.15, 72.68],
  [31.95, 72.45],
  [31.72, 72.3],
  [31.55, 72.2],
  [31.42, 72.12], // Trimmu confluence
]

// Chenab: Marala → Trimmu
const CHENAB_PATH: LatLng[] = [
  [32.48, 74.56], // Chenab @ Marala
  [32.35, 74.3],
  [32.18, 74.0],
  [32.02, 73.72],
  [31.88, 73.45],
  [31.76, 73.15],
  [31.66, 72.85],
  [31.58, 72.55],
  [31.5, 72.32],
  [31.42, 72.12], // Trimmu confluence
]

// Panjnad: Trimmu (Chenab below the Jhelum confluence) → Panjnad → Indus
const PANJNAD_PATH: LatLng[] = [
  [31.42, 72.12],
  [31.15, 71.9],
  [30.88, 71.62],
  [30.6, 71.38],
  [30.32, 71.12],
  [30.05, 70.92],
  [29.78, 70.72],
  [29.5, 70.5],
  [29.22, 70.28],
  [28.95, 70.05],
  [28.68, 69.85],
  [28.4, 69.7], // Panjnad
  [28.42, 69.38],
  [28.52, 69.08], // joins the Indus above Guddu
]

export const CORRIDOR_RIVERS: CorridorRiver[] = [
  { name: 'Indus', kind: 'main', path: INDUS_PATH },
  { name: 'Kabul', kind: 'tributary', path: KABUL_PATH },
  { name: 'Jhelum', kind: 'tributary', path: JHELUM_PATH },
  { name: 'Chenab', kind: 'tributary', path: CHENAB_PATH },
  { name: 'Panjnad', kind: 'tributary', path: PANJNAD_PATH },
]

// ─── Station label placement ────────────────────────────────────────────────
// Fixed side per station so the northern cluster never stacks labels at
// the whole-Pakistan overview (zoom ~5.5, where neighbouring stations sit
// only ~30–90px apart): Kabul @ Nowshera points west, Tarbela north (east
// would run under Mangla, ~0.9° away), Mangla east, Kalabagh and Chashma
// both west into empty Balochistan (east would run Chashma's label into
// Chenab @ Marala's marker at the same latitude), Chenab @ Marala east,
// Guddu west / Panjnad east (same latitude, ~0.8° apart). Small pixel
// offsets (stationLabelOffset) stagger near neighbours vertically. The
// outflow line under the name is only shown at/above FLOW_LABEL_MIN_ZOOM
// (or for the selected station); below it labels are name-only and
// rendered compact, which keeps every name readable at overview zoom.
// Unknown stations fall back to the east side with no offset.
export type StationLabelSide = 'left' | 'right' | 'top' | 'bottom'

export const FLOW_LABEL_MIN_ZOOM = 6.5

const LABEL_SIDE_BY_ID: Record<number, StationLabelSide> = {
  1: 'top', // Tarbela
  2: 'right', // Mangla
  3: 'left', // Chashma
  4: 'left', // Kalabagh
  5: 'right', // Taunsa
  6: 'left', // Guddu
  7: 'right', // Sukkur
  8: 'right', // Kotri
  9: 'left', // Kabul @ Nowshera
  10: 'right', // Chenab @ Marala
  11: 'right', // Panjnad
}

const LABEL_SIDE_BY_NAME: Array<[string, StationLabelSide]> = [
  ['tarbela', 'top'],
  ['mangla', 'right'],
  ['chashma', 'left'],
  ['kalabagh', 'left'],
  ['taunsa', 'right'],
  ['guddu', 'left'],
  ['sukkur', 'right'],
  ['kotri', 'right'],
  ['nowshera', 'left'],
  ['kabul', 'left'],
  ['marala', 'right'],
  ['chenab', 'right'],
  ['panjnad', 'right'],
]

export function stationLabelSide(id: number, name: string): StationLabelSide {
  const byId = LABEL_SIDE_BY_ID[id]
  if (byId) return byId
  const lower = name.toLowerCase()
  for (const [needle, side] of LABEL_SIDE_BY_NAME) {
    if (lower.includes(needle)) return side
  }
  return 'right'
}

// Pixel stagger applied on top of the side placement, so labels whose
// stations sit at nearly the same latitude/longitude clear each other
// instead of touching: Kabul/Kalabagh/Chashma fan out down the west side,
// Mangla lifts clear of Chenab @ Marala, Panjnad lifts clear of Sukkur.
export interface StationLabelOffset {
  x: number
  y: number
}

const LABEL_OFFSET_BY_ID: Record<number, StationLabelOffset> = {
  2: { x: 0, y: -4 }, // Mangla
  3: { x: 0, y: 7 }, // Chashma
  4: { x: 0, y: -7 }, // Kalabagh
  7: { x: 0, y: 4 }, // Sukkur
  9: { x: 0, y: -3 }, // Kabul @ Nowshera
  10: { x: 0, y: 4 }, // Chenab @ Marala
  11: { x: 0, y: -4 }, // Panjnad
}

const LABEL_OFFSET_BY_NAME: Array<[string, StationLabelOffset]> = [
  ['mangla', { x: 0, y: -4 }],
  ['chashma', { x: 0, y: 7 }],
  ['kalabagh', { x: 0, y: -7 }],
  ['sukkur', { x: 0, y: 4 }],
  ['nowshera', { x: 0, y: -3 }],
  ['kabul', { x: 0, y: -3 }],
  ['marala', { x: 0, y: 4 }],
  ['chenab', { x: 0, y: 4 }],
  ['panjnad', { x: 0, y: -4 }],
]

export function stationLabelOffset(id: number, name: string): StationLabelOffset {
  const byId = LABEL_OFFSET_BY_ID[id]
  if (byId) return byId
  const lower = name.toLowerCase()
  for (const [needle, offset] of LABEL_OFFSET_BY_NAME) {
    if (lower.includes(needle)) return offset
  }
  return { x: 0, y: 0 }
}

// ─── Station status ─────────────────────────────────────────────────────────
// One derivation shared by the map nodes and the KPI row so both always
// agree. Official level thresholds win; when a station reports discharge
// only, the stored flood classification (severity) is the fallback; a
// station with neither is honestly "no-reading", never painted normal.
export type StationStatusLevel = 'normal' | 'watch' | 'warning' | 'critical' | 'no-reading'

export const STATION_STATUS_LABEL: Record<StationStatusLevel, string> = {
  normal: 'Normal',
  watch: 'Watch',
  warning: 'Warning',
  critical: 'Critical',
  'no-reading': 'Not rated',
}

/** Worst-first rank for system-status rollups ('no-reading' ranks below normal). */
export const STATION_STATUS_RANK: Record<StationStatusLevel, number> = {
  'no-reading': 0,
  normal: 1,
  watch: 2,
  warning: 3,
  critical: 4,
}

export interface StationReadingLike {
  levelFt: number | null
  warningFt: number | null
  dangerFt: number | null
  criticalFt: number | null
  dischargeCusecs: number | null
  outflowCusecs?: number | null
  inflowCusecs?: number | null
  value: number | null
}

/** Why a station or district has its severity: a crossed limit, or the high-flow model's chance. */
export function floodReason(c: { probability?: number | null; basis?: string | null; recommendation?: string | null }): string {
  if (c.basis === 'limit') return c.recommendation || 'Within its limits'
  if (c.probability == null) return 'Not rated'
  const pct = c.probability * 100
  return `High-flow chance ${pct > 0 && pct < 1 ? 'under 1' : Math.round(pct)}%`
}

/** The station's official flow: outflow, else river discharge, else inflow. */
export function stationFlow(asset: StationReadingLike): { label: string; cusecs: number } | null {
  if (asset.outflowCusecs != null) return { label: 'Outflow', cusecs: asset.outflowCusecs }
  if (asset.dischargeCusecs != null) return { label: 'Discharge', cusecs: asset.dischargeCusecs }
  if (asset.inflowCusecs != null) return { label: 'Inflow', cusecs: asset.inflowCusecs }
  return null
}

export function stationStatus(
  asset: StationReadingLike,
  classification?: { severity: string } | null,
): StationStatusLevel {
  if (asset.levelFt == null && !stationFlow(asset)) return 'no-reading'

  if (
    asset.levelFt != null &&
    (asset.warningFt != null || asset.dangerFt != null || asset.criticalFt != null)
  ) {
    if (asset.criticalFt != null && asset.levelFt >= asset.criticalFt) return 'critical'
    if (asset.dangerFt != null && asset.levelFt >= asset.dangerFt) return 'warning'
    if (asset.warningFt != null && asset.levelFt >= asset.warningFt) return 'watch'
    return 'normal'
  }

  const severity = (classification?.severity || '').toUpperCase()
  if (severity === 'CRITICAL') return 'critical'
  if (severity === 'HIGH' || severity === 'EXTREME') return 'warning'
  if (severity === 'MEDIUM' || severity === 'MODERATE') return 'watch'
  if (severity === 'LOW' || severity === 'NONE') return 'normal'
  // A reading exists but nothing to judge it against — grey, not "normal".
  return 'no-reading'
}

export function shortStationName(name: string): string {
  return name.replace(/\s+(Reservoir|Barrage)$/i, '').replace(/\s*\(Indus\)$/i, '')
}
