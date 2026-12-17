'use client'

import { useEffect, useState, useMemo, useCallback, useRef } from 'react'
import {
  MapContainer,
  TileLayer,
  Polyline,
  Polygon,
  CircleMarker,
  Tooltip,
  useMap,
  Popup,
  Marker,
} from 'react-leaflet'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import '@/app/water/flood-map/flood-map.css'
import { LIGHT_GRAY_TILES, LIGHT_GRAY_ATTRIBUTION, GRAY_TILES_MAX_ZOOM } from '@/lib/map-tiles'

import { RIVER_GEOMETRY, SEGMENT_RIVER } from './rivers'
import type { AssetReading, FloodTerritoryFeature, ArrivalSegment, AlertMarker, DistrictForecastFeature } from './use-flood-map-state'

function token(name: string, fallback: string): string {
  if (typeof document === 'undefined') return fallback
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return value ? `rgb(${value.split(/\s+/).join(',')})` : fallback
}

const TERRITORY_STYLE: Record<string, { fill: string; opacity: number }> = {
  NONE: { fill: token('--ink-subtle', '#64748b'), opacity: 0.12 },
  LOW: { fill: token('--sev-normal', '#3b82f6'), opacity: 0.28 },
  MODERATE: { fill: token('--sev-moderate', '#f59e0b'), opacity: 0.42 },
  HIGH: { fill: token('--sev-warning', '#f97316'), opacity: 0.52 },
  EXTREME: { fill: token('--sev-severe', '#ef4444'), opacity: 0.58 },
  CRITICAL: { fill: token('--sev-critical', '#ef4444'), opacity: 0.58 },
}

function ringsForGeometry(geometry: { type?: string; coordinates?: any } | undefined): [number, number][][] {
  if (!geometry?.coordinates) return []
  const coords = geometry.coordinates
  if (geometry.type === 'Polygon') {
    const rings = coords as any[]
    const normalized = Array.isArray(rings[0]?.[0]) ? rings : [rings]
    return normalized.map((ring: any) =>
      ring.map((pt: any) => [pt[1], pt[0]] as [number, number])
    )
  }
  if (geometry.type === 'MultiPolygon') {
    return (coords as any[]).flatMap((poly: any) =>
      poly.map((ring: any) => ring.map((pt: any) => [pt[1], pt[0]] as [number, number]))
    )
  }
  return []
}

const INSIDE_STYLE: Record<string, { color: string; label: string }> = {
  town: { color: '#fbbf24', label: 'Town' },
  bridge: { color: '#fb923c', label: 'Bridge' },
  hospital: { color: '#f87171', label: 'Hospital' },
  asset: { color: '#38bdf8', label: 'Asset' },
}

function isThreatened(severity: string | undefined, alert: boolean | undefined): boolean {
  const level = (severity || 'NONE').toUpperCase()
  return Boolean(alert) || ['MODERATE', 'HIGH', 'EXTREME', 'CRITICAL'].includes(level)
}

function formatPeople(count: number): string {
  if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(1)}M`
  if (count >= 1_000) return `${Math.round(count / 1_000)}k`
  return count.toLocaleString()
}

const TRAVEL_TIMES = [
  { min: 0, max: 6, color: '#ef4444', label: '0-6h (Critical)' },
  { min: 6, max: 12, color: '#f97316', label: '6-12h (Urgent)' },
  { min: 12, max: 24, color: '#eab308', label: '12-24h (Warning)' },
  { min: 24, max: 48, color: '#22c55e', label: '24-48h (Watch)' },
  { min: 48, max: Infinity, color: '#3b82f6', label: '48h+ (Advisory)' },
]

function formatAge(hours: number): string {
  return hours < 48 ? `${Math.round(hours)}h` : `${(hours / 24).toFixed(1)}d`
}

function freshness(ageHours: number | null): { color: string; label: string } {
  if (ageHours == null) return { color: 'rgb(var(--ink-subtle))', label: 'No official reading' }
  if (ageHours <= 24) return { color: 'rgb(var(--ok))', label: `observed ${formatAge(ageHours)} ago` }
  if (ageHours <= 48) return { color: 'rgb(var(--warn))', label: `aging · observed ${formatAge(ageHours)} ago` }
  return { color: 'rgb(var(--crit))', label: `STALE · observed ${formatAge(ageHours)} ago` }
}

interface FfdMarker {
  id: number
  station_name: string
  river_name: string | null
  flood_status: string
  discharge_cusecs: number | null
  gauge_level_ft: number | null
  observed_at: string
  latitude: number | null
  longitude: number | null
  asset_id: number | null
}

interface FloodArrivalMapProps {
  segments?: ArrivalSegment[]
  selectedAssetId?: number | null
  onAssetClick?: (assetId: number | null) => void
  height?: number | string
  assets?: AssetReading[]
  ffdWarnings?: AlertMarker[]
  floodClassifications?: Record<number, { probability: number; severity: string; recommendation: string }>
  ffdMarkers?: FfdMarker[]
  showRivers?: boolean
  showLabels?: boolean
  showWarnings?: boolean
  showRainfall?: boolean
  showTerritories?: boolean
  territories?: FloodTerritoryFeature[]
  showForecast?: boolean
  districtForecasts?: DistrictForecastFeature[]
  selectedDistrict?: string | null
  onDistrictClick?: (district: string | null) => void
  arrivalNow?: number
}

function getTravelTimeColor(hours: number): string {
  for (const t of TRAVEL_TIMES) {
    if (hours >= t.min && hours < t.max) return t.color
  }
  return token('--ink-subtle', '#6b7280')
}

function getAssetStatusColor(asset?: AssetReading): string {
  if (!asset || asset.unit !== 'ft' || asset.value == null) return token('--ink-subtle', '#6b7280')
  const { warningFt, dangerFt, criticalFt, value } = asset
  if (warningFt == null && dangerFt == null && criticalFt == null) return token('--ink-subtle', '#6b7280')
  if (criticalFt != null && value >= criticalFt) return token('--sev-critical', '#ef4444')
  if (dangerFt != null && value >= dangerFt) return token('--sev-severe', '#f97316')
  if (warningFt != null && value >= warningFt) return token('--sev-warning', '#eab308')
  return token('--sev-normal', '#22c55e')
}

function getPulseClass(hours: number): string {
  if (hours <= 6) return 'flood-pulse-critical'
  if (hours > 24) return 'flood-pulse-slow'
  return 'flood-pulse'
}

function FocusDistrict({
  district,
  territories,
}: {
  district: string
  territories: FloodTerritoryFeature[]
}) {
  const map = useMap()
  const ready = territories.some((feature) => feature.properties.district === district)
  useEffect(() => {
    if (!ready) return
    const feature = territories.find((item) => item.properties.district === district)
    const positions = ringsForGeometry(feature?.geometry).flat()
    if (!positions.length) return
    map.fitBounds(positions, { padding: [48, 48], maxZoom: 8 })
  }, [district, ready, map])
  return null
}

function midPt(a: [number, number], b: [number, number]): [number, number] {
  return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]
}

function formatClock(ms: number | null): string {
  if (ms == null) return '—'
  return new Date(ms).toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function hoursUntil(ms: number, now: number): string {
  const h = (ms - now) / 3_600_000
  if (h < 1) return `${Math.max(1, Math.round(h * 60))}m`
  return `${h.toFixed(1)}h`
}

function makeArrowIcon(from: [number, number], to: [number, number]): L.DivIcon {
  const dx = to[1] - from[1]
  const dy = to[0] - from[0]
  const angle = (Math.atan2(dy, dx) * 180) / Math.PI
  const svg = `<svg width="20" height="20" viewBox="0 0 20 20" xmlns="http://www.w3.org/2000/svg"><path d="M3 10 L15 10 M11 6 L15 10 L11 14" stroke="${token('--ink-subtle', '#94a3b8')}" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round" transform="rotate(${angle} 10 10)"/></svg>`
  return L.divIcon({
    html: svg,
    className: 'river-arrow',
    iconSize: [20, 20],
    iconAnchor: [10, 10],
  })
}

// Label placement per asset so neighbouring labels never stack on top of each
// other (the northern cluster Tarbela / Kabul / Mangla / Kalabagh / Chashma sits
// within ~1° of each other). Unknown assets fall back to the right.
type LabelDir = 'left' | 'right' | 'top' | 'bottom'
const LABEL_PLACEMENT: Record<number, { direction: LabelDir; offset: [number, number] }> = {
  1: { direction: 'top', offset: [0, -10] },     // Tarbela
  2: { direction: 'right', offset: [10, -4] },   // Mangla
  3: { direction: 'left', offset: [-10, 8] },    // Chashma
  4: { direction: 'left', offset: [-10, -6] },   // Kalabagh
  5: { direction: 'right', offset: [10, 0] },    // Taunsa
  6: { direction: 'left', offset: [-10, 0] },    // Guddu
  7: { direction: 'right', offset: [10, 0] },    // Sukkur
  8: { direction: 'right', offset: [10, 0] },    // Kotri
  9: { direction: 'left', offset: [-10, 0] },    // Kabul @ Nowshera
  10: { direction: 'right', offset: [10, 4] },   // Chenab @ Marala
  11: { direction: 'right', offset: [10, 0] },   // Panjnad
}

function shortAssetName(name: string): string {
  return name.replace(/\s+(Reservoir|Barrage)$/i, '').replace(/\s*\(Indus\)$/i, '')
}

function probabilityColor(severity?: string): string {
  if (severity === 'HIGH') return 'rgb(var(--sev-critical))'
  if (severity === 'MEDIUM') return 'rgb(var(--sev-severe))'
  return 'rgb(var(--sev-normal))'
}

function FitBounds({
  assets,
  districtKey,
  selectedAssetId,
  segments,
}: {
  assets: AssetReading[]
  districtKey: string | null
  selectedAssetId?: number | null
  segments: ArrivalSegment[]
}) {
  const map = useMap()
  const lastFit = useRef<string | null>(null)
  useEffect(() => {
    // Selected station: frame its whole downstream route once the impact
    // segments arrive. Overview: frame every station. District: FocusDistrict.
    const routeIds = selectedAssetId
      ? Array.from(new Set([selectedAssetId, ...segments.flatMap((s) => [s.from_id, s.to_id])]))
      : []
    const key = districtKey
      ? `district:${districtKey}`
      : selectedAssetId
        ? `asset:${selectedAssetId}:${routeIds.join(',')}`
        : '__overview__'
    if (lastFit.current === key) return
    lastFit.current = key
    if (districtKey) return
    const pool = selectedAssetId ? assets.filter((a) => routeIds.includes(a.id)) : assets
    const positions = pool
      .map((a) => (a.lat != null && a.lng != null ? ([a.lat, a.lng] as [number, number]) : null))
      .filter((c): c is [number, number] => c != null)
    if (selectedAssetId && positions.length === 1) {
      map.setView(positions[0], Math.max(map.getZoom(), 7))
      return
    }
    if (!positions.length) {
      map.fitBounds([[24, 63], [37, 78]])
      return
    }
    const lats = positions.map((c) => c[0])
    const lngs = positions.map((c) => c[1])
    map.fitBounds(
      [[Math.min(...lats), Math.min(...lngs)], [Math.max(...lats), Math.max(...lngs)]],
      { padding: [40, 40] }
    )
  }, [districtKey, selectedAssetId, segments, assets, map])
  return null
}

function FloodPulsePolyline({
  positions,
  travelTime,
  arrived = false,
  tooltipContent,
}: {
  positions: [number, number][]
  travelTime: number
  arrived?: boolean
  tooltipContent?: React.ReactNode
}) {
  const color = getTravelTimeColor(travelTime)
  const pulseClass = arrived ? '' : getPulseClass(travelTime)
  const polylineRef = useCallback(
    (el: L.Polyline | null) => {
      if (el) {
        const pathEl = el.getElement?.()
        if (pathEl) {
          pathEl.classList.remove('flood-pulse', 'flood-pulse-critical', 'flood-pulse-slow')
          if (pulseClass) pathEl.classList.add(pulseClass)
        }
      }
    },
    [pulseClass]
  )

  return (
    <Polyline
      ref={polylineRef}
      positions={positions}
      pathOptions={{
        color,
        weight: arrived ? 6 : 5,
        opacity: 0.9,
        dashArray: !arrived && travelTime > 24 ? '10, 8' : undefined,
        className: pulseClass,
      }}
    >
      {tooltipContent}
    </Polyline>
  )
}

function AlertPulseRing({ center, color }: { center: [number, number]; color: string }) {
  return (
    <>
      <CircleMarker
        center={center}
        radius={18}
        pathOptions={{ color, weight: 1, fillColor: color, fillOpacity: 0.15, className: 'alert-pulse-ring' }}
      />
      <CircleMarker
        center={center}
        radius={12}
        pathOptions={{ color, weight: 1.5, fillColor: color, fillOpacity: 0.25, className: 'alert-pulse-ring' }}
      />
    </>
  )
}

export function FloodArrivalMap({
  segments = [],
  selectedAssetId,
  onAssetClick,
  height = '100%',
  assets = [],
  ffdWarnings,
  floodClassifications,
  ffdMarkers,
  showRivers = true,
  showLabels = true,
  showWarnings = true,
  showRainfall = false,
  showTerritories = true,
  territories = [],
  showForecast = false,
  districtForecasts = [],
  selectedDistrict = null,
  onDistrictClick,
  arrivalNow = Date.now(),
}: FloodArrivalMapProps) {
  const [mounted, setMounted] = useState(false)
  useEffect(() => setMounted(true), [])

  const assetsById = useMemo(() => {
    const map: Record<number, AssetReading> = {}
    for (const asset of assets) map[asset.id] = asset
    return map
  }, [assets])

  const visibleSegments = segments

  const alertAssetIds = useMemo(() => {
    const ids = new Set<number>()
    for (const asset of assets) {
      if (asset.unit !== 'ft' || asset.value == null) continue
      const breached =
        (asset.criticalFt != null && asset.value >= asset.criticalFt) ||
        (asset.dangerFt != null && asset.value >= asset.dangerFt) ||
        (asset.warningFt != null && asset.value >= asset.warningFt)
      if (breached) ids.add(asset.id)
    }
    return ids
  }, [assets])

  const otTerritories = useMemo(
    () => territories.filter((feature) => Boolean(feature.properties.ot_source)),
    [territories],
  )
  const scenarioDistricts = useMemo(
    () => otTerritories.filter((feature) => feature.properties.ot_source === 'SOFT_OT_SCENARIO').length,
    [otTerritories],
  )

  if (!mounted) return <div style={{ height }} className="rounded-2xl bg-surface" />

  return (
    <div className="relative overflow-hidden rounded-2xl" style={{ height }}>
      {/* Clear selection button inside map - top left */}
      {selectedAssetId && onAssetClick && (
        <div className="absolute top-4 right-4 z-[1000]">
          <button
            onClick={() => onAssetClick(null)}
            className="flex items-center gap-1.5 rounded-lg border border-brand/25 bg-surface px-3 py-2 text-[11px] font-medium text-brand backdrop-blur hover:bg-surface-alt hover:text-brand transition-colors shadow-lg"
          >
            <svg className="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M19 12H5M12 19l-7-7 7-7"/></svg>
            Back to Overview
          </button>
        </div>
      )}

      {/* Bottom-right overlay: data-source chip + one-row travel-time key. The
          south-east corner (Rajasthan) holds no assets, so no station is hidden. */}
      <div className="pointer-events-none absolute bottom-7 right-3 z-[1000] flex flex-col items-end gap-1.5">
        {otTerritories.length > 0 && (
          <div
            className={`rounded-full border px-3 py-0.5 text-xs font-semibold shadow ${
              scenarioDistricts > 0 ? 'border-warn/40 bg-warn-soft text-warn' : 'border-info/30 bg-info-soft text-info'
            }`}
          >
            {scenarioDistricts > 0
              ? `Soft OT scenario · ${scenarioDistricts}/${otTerritories.length} districts`
              : 'Official IRSA / FFD data'}
          </div>
        )}
        <div className="flex items-center gap-2 rounded-lg border border-line bg-surface/95 px-2.5 py-1 shadow">
          <span className="text-xs font-semibold text-ink-muted">Arrives</span>
          {[
            ['#ef4444', '<6h'], ['#f97316', '<12h'], ['#eab308', '<24h'], ['#22c55e', '<48h'], ['#3b82f6', '48h+'],
          ].map(([color, label]) => (
            <span key={label} className="flex items-center gap-1 text-xs text-ink-muted">
              <span className="block h-2 w-2 rounded-full" style={{ backgroundColor: color }} />
              {label}
            </span>
          ))}
        </div>
      </div>

      {/* Empty state - no assets from the official feed */}
      {assets.length === 0 && (
        <div className="absolute inset-0 z-[999] flex items-center justify-center bg-canvas/60 backdrop-blur-[2px]">
          <div className="mx-6 max-w-sm rounded-xl border border-line bg-surface/95 px-6 py-5 text-center shadow-2xl">
            <p className="m-0 text-sm font-semibold text-ink">No monitoring assets available</p>
            <p className="mt-1.5 m-0 text-xs text-ink-subtle">
              The official station feed returned no assets. Arrival times stay hidden until readings are back.
            </p>
          </div>
        </div>
      )}

      <MapContainer
        center={[30.5, 70.5]}
        zoom={6}
        scrollWheelZoom={true}
        style={{ height: '100%', width: '100%', background: 'rgb(var(--canvas))' }}
      >
        <TileLayer
          attribution={LIGHT_GRAY_ATTRIBUTION}
          url={LIGHT_GRAY_TILES}
          maxZoom={GRAY_TILES_MAX_ZOOM}
        />

        {showTerritories && territories.map((feature) => {
          const rings = ringsForGeometry(feature.geometry)
          const props = feature.properties
          if (!rings.length || !props || !isThreatened(props.flood_severity, props.alert)) return null
          const severity = (props.flood_severity || 'NONE').toUpperCase()
          const style = TERRITORY_STYLE[severity] || TERRITORY_STYLE.MODERATE
          const selected = selectedDistrict === props.district
          const inside = props.inside || []
          return rings.map((ring, ringIndex) => (
            <Polygon
              key={`territory-${props.district}-${ringIndex}`}
              positions={ring}
              pathOptions={{
                color: selected ? token('--brand', '#7dd3fc') : style.fill,
                weight: selected ? 3.5 : 2.5,
                fillColor: style.fill,
                fillOpacity: selected ? Math.min(style.opacity + 0.12, 0.72) : style.opacity,
                className: 'territory-alert',
              }}
              eventHandlers={{
                click: () => onDistrictClick?.(props.district),
              }}
            >
              <Tooltip>
                <div className="p-1">
                  <p className="text-sm font-semibold text-ink m-0">{props.district} zone</p>
                  <p className="text-xs text-ink-muted m-0">
                    {severity} · {Math.round((props.flood_probability || 0) * 100)}% · {formatPeople(props.population_exposed || 0)} people
                  </p>
                  <p className="text-xs text-ink-muted m-0">{inside.length} places inside</p>
                  {props.ot_source === 'SOFT_OT_SCENARIO' && (
                    <p className="text-xs font-semibold text-warn m-0">
                      Scenario · Soft OT twin{props.ot_device_code ? ` · ${props.ot_device_code}` : ''}
                    </p>
                  )}
                </div>
              </Tooltip>
              <Popup>
                <div className="space-y-1 min-w-[180px]">
                  <p className="text-xs font-bold m-0">{props.district}</p>
                  <p className="text-[10px] text-ink-subtle m-0">{props.province} · threatened area</p>
                  <p className="text-[10px] m-0">
                    Prediction: <span className="font-semibold">{severity}</span>
                    {' '}({Math.round((props.flood_probability || 0) * 100)}%)
                  </p>
                  <p className="text-[10px] m-0">Population: <span className="font-semibold">{(props.population_exposed || 0).toLocaleString()}</span></p>
                  <p className="text-[10px] m-0">Bridges: <span className="font-semibold">{props.bridges}</span> · Hospitals: <span className="font-semibold">{props.hospitals}</span></p>
                  {inside.length > 0 && (
                    <p className="text-[10px] m-0">Inside: {inside.map((place) => place.name).slice(0, 6).join(', ')}{inside.length > 6 ? '…' : ''}</p>
                  )}
                  {props.ot_source === 'SOFT_OT_SCENARIO' && (
                    <p className="text-[10px] font-semibold text-warn m-0">
                      Painted from Soft OT scenario{props.ot_device_code ? ` · ${props.ot_device_code}` : ''}
                    </p>
                  )}
                  {props.recommendation && <p className="text-[10px] m-0">{props.recommendation}</p>}
                  <p className="text-[10px] text-ink-subtle m-0">Source: {props.source_asset_name}</p>
                  {props.data_age_hours != null && (
                    <p
                      className={`text-[10px] m-0 font-semibold ${
                        props.data_age_hours <= 24 ? 'text-ok' : props.data_age_hours <= 48 ? 'text-warn' : 'text-crit'
                      }`}
                    >
                      Reading observed {formatAge(props.data_age_hours)} ago
                    </p>
                  )}
                </div>
              </Popup>
            </Polygon>
          ))
        })}

        {showTerritories && territories.flatMap((feature) => {
          const props = feature.properties
          if (!props || !isThreatened(props.flood_severity, props.alert)) return []
          return (props.inside || []).map((place) => {
            const style = INSIDE_STYLE[place.kind] || INSIDE_STYLE.town
            return (
              <CircleMarker
                key={`inside-${props.district}-${place.kind}-${place.name}`}
                center={[place.lat, place.lng]}
                radius={place.kind === 'town' || place.kind === 'asset' ? 7 : 5}
                pathOptions={{ color: style.color, fillColor: style.color, fillOpacity: 0.9, weight: 1.5 }}
              >
                <Tooltip>
                  <span className="text-xs">{style.label}: {place.name}<br />{props.district} danger zone</span>
                </Tooltip>
              </CircleMarker>
            )
          })
        })}

        {showTerritories && selectedDistrict && (
          <FocusDistrict district={selectedDistrict} territories={territories} />
        )}

        {showForecast && districtForecasts.map((feature) => {
          const rings = ringsForGeometry(feature.geometry)
          const props = feature.properties
          if (!rings.length || !props) return null
          const severity = (props.max_flood_severity || 'NONE').toUpperCase()
          const style = TERRITORY_STYLE[severity] || TERRITORY_STYLE.MODERATE
          return rings.map((ring, ringIndex) => (
            <Polygon
              key={`forecast-${props.region_id}-${ringIndex}`}
              positions={ring}
              pathOptions={{
                color: props.alert ? token('--sev-warning', '#f97316') : token('--brand', '#7dd3fc'),
                weight: 1.5,
                dashArray: '4 4',
                fillColor: style.fill,
                fillOpacity: style.opacity,
              }}
            >
              <Tooltip direction="top">
                <div className="p-1">
                  <p className="text-sm font-semibold text-ink m-0">{props.name} forecast</p>
                  <p className="text-xs text-ink-muted m-0">
                    {severity}
                    {props.max_flood_probability != null && ` · ${Math.round(props.max_flood_probability * 100)}%`}
                    {' · worst across 7/14/30 days'}
                  </p>
                  <p className="text-xs text-ink-muted m-0">
                    {props.asset_count} asset{props.asset_count === 1 ? '' : 's'} reporting
                  </p>
                </div>
              </Tooltip>
              <Popup>
                <div className="space-y-1 min-w-[220px]">
                  <p className="text-xs font-bold m-0">{props.name}</p>
                  <p className="text-[10px] text-ink-subtle m-0">
                    {props.province ? `${props.province} · ` : ''}{props.region_type} · {props.asset_count} asset{props.asset_count === 1 ? '' : 's'}
                  </p>
                  {props.horizons.map((h) => (
                    <p key={h.horizon_days} className="text-[10px] m-0">
                      {h.horizon_days}d · flood{' '}
                      {h.flood_probability != null ? `${Math.round(h.flood_probability * 100)}%` : '—'}
                      {' '}({h.flood_severity ?? '—'}) · highflow{' '}
                      {h.highflow_probability != null ? `${Math.round(h.highflow_probability * 100)}%` : '—'}
                      {h.flood_asset_name ? ` · worst: ${h.flood_asset_name}` : ''}
                    </p>
                  ))}
                  <p className="text-[10px] text-ink-subtle m-0">Stored model forecasts · ML outlook</p>
                </div>
              </Popup>
            </Polygon>
          ))
        })}

        {showRivers && RIVER_GEOMETRY.map((river) => (
          <Polyline
            key={`river-${river.name}`}
            positions={river.paths}
            pathOptions={{
              color: river.color,
              weight: river.weight,
              opacity: 0.7,
            }}
          >
            <Tooltip>
              <span className="text-xs font-medium">{river.name} River</span>
            </Tooltip>
          </Polyline>
        ))}

        {/* Confluence connectors */}
        {showRivers && (
          <>
            {/* Jhelum → Trimmu (confluence with Chenab) */}
            <Polyline
              positions={[[32.00, 71.55], [31.80, 71.40], [31.60, 71.30], [31.40, 71.20], [31.30, 72.10]]}
              pathOptions={{ color: '#34d399', weight: 2, opacity: 0.4, dashArray: '4, 6' }}
            >
              <Tooltip><span className="text-[10px]">Jhelum → Trimmu Confluence</span></Tooltip>
            </Polyline>
            {/* Chenab → Trimmu */}
            <Polyline
              positions={[[31.50, 72.15], [31.45, 72.12], [31.40, 72.10], [31.30, 72.10]]}
              pathOptions={{ color: '#a78bfa', weight: 2, opacity: 0.4, dashArray: '4, 6' }}
            >
              <Tooltip><span className="text-[10px]">Chenab → Trimmu Confluence</span></Tooltip>
            </Polyline>
            {/* Panjnad → Indus (near Panjnad Headworks) */}
            <Polyline
              positions={[[28.400, 69.700], [28.35, 69.60], [28.30, 69.50], [28.430, 68.940]]}
              pathOptions={{ color: '#f472b6', weight: 2, opacity: 0.4, dashArray: '4, 6' }}
            >
              <Tooltip><span className="text-[10px]">Panjnad → Indus Confluence</span></Tooltip>
            </Polyline>
            {/* Kabul → Indus (near Attock) */}
            <Polyline
              positions={[[33.55, 72.55], [33.50, 72.60], [33.45, 72.65], [33.40, 72.25]]}
              pathOptions={{ color: '#f59e0b', weight: 2, opacity: 0.4, dashArray: '4, 6' }}
            >
              <Tooltip><span className="text-[10px]">Kabul → Indus Confluence</span></Tooltip>
            </Polyline>
          </>
        )}

        {visibleSegments.map((seg, i) => {
          const fromAsset = assetsById[seg.from_id]
          const toAsset = assetsById[seg.to_id]
          const from = fromAsset && fromAsset.lat != null && fromAsset.lng != null
            ? ([fromAsset.lat, fromAsset.lng] as [number, number]) : null
          const to = toAsset && toAsset.lat != null && toAsset.lng != null
            ? ([toAsset.lat, toAsset.lng] as [number, number]) : null
          const travel = seg.travel_time_hours
          if (!from || !to || travel == null) return null
          const riverName = SEGMENT_RIVER[`${seg.from_id}-${seg.to_id}`] || seg.river
          const hasBand = seg.travel_time_hours_min != null && seg.travel_time_hours_max != null
          return (
            <FloodPulsePolyline
              key={`segment-${seg.from_id}-${seg.to_id}-${i}`}
              positions={[from, to]}
              travelTime={travel}
              arrived={seg.arrived}
              tooltipContent={
                <Tooltip>
                  <div className="space-y-0.5">
                    <p className="text-[11px] font-semibold">{fromAsset?.name ?? '—'} → {toAsset?.name ?? '—'}</p>
                    {riverName && <p className="text-[10px] text-ink-subtle">{riverName} River</p>}
                    <p className="text-[10px]">
                      Travel: <span className="font-semibold">{travel.toFixed(1)}h</span>{' '}
                      {hasBand ? (
                        <span className="text-ink-subtle">
                          (min {seg.travel_time_hours_min!.toFixed(1)}h · max {seg.travel_time_hours_max!.toFixed(1)}h)
                        </span>
                      ) : (
                        <span className="text-ink-subtle">(model estimate)</span>
                      )}
                    </p>
                    <p className="text-[10px]">
                      {seg.arrived ? (
                        <>
                          Arrived:{' '}
                          <span className="font-semibold">{formatClock(seg.arrivalMs)}</span>
                        </>
                      ) : seg.arrivalMs != null ? (
                        <>
                          Arrives:{' '}
                          <span className="font-semibold">{formatClock(seg.arrivalMs)}</span>{' '}
                          <span className="text-ink-subtle">
                            (in {hoursUntil(seg.arrivalMs, arrivalNow)}
                            {seg.arrivalEstimated ? ', estimated from now' : ''})
                          </span>
                        </>
                      ) : (
                        <span className="text-ink-subtle">Arrival unknown</span>
                      )}
                    </p>
                    {seg.confidence && (
                      <p className="text-[10px] uppercase tracking-wide text-ink-muted">
                        Confidence: <span className="font-semibold text-ink">{seg.confidence}</span>
                      </p>
                    )}
                    <p className="text-[10px]">Distance: <span className="font-semibold">{seg.distance_km != null ? `${seg.distance_km} km` : '—'}</span></p>
                    <p className="text-[10px]">Pop: <span className="font-semibold text-warn">{(seg.population_exposed / 1000000).toFixed(1)}M</span></p>
                  </div>
                </Tooltip>
              }
            />
          )
        })}

        {visibleSegments.map((seg, i) => {
          const fromAsset = assetsById[seg.from_id]
          const toAsset = assetsById[seg.to_id]
          const from = fromAsset && fromAsset.lat != null && fromAsset.lng != null
            ? ([fromAsset.lat, fromAsset.lng] as [number, number]) : null
          const to = toAsset && toAsset.lat != null && toAsset.lng != null
            ? ([toAsset.lat, toAsset.lng] as [number, number]) : null
          if (!from || !to) return null
          return (
            <Marker
              key={`arrow-${seg.from_id}-${seg.to_id}-${i}`}
              position={midPt(from, to)}
              icon={makeArrowIcon(from, to)}
            />
          )
        })}

        {assets.map((asset) => {
          if (asset.lat == null || asset.lng == null) return null
          const id = asset.id
          const name = asset.name
          const type = asset.assetType
          const coords: [number, number] = [asset.lat, asset.lng]
          const isSelected = id === selectedAssetId
          const hasAlert = alertAssetIds.has(id)
          const statusColor = getAssetStatusColor(asset)
          const classification = floodClassifications?.[id]
          const ffdMarker = ffdMarkers?.find(m => m.asset_id === id)
          const fresh = freshness(asset.ageHours)
          const valueLabel = asset.unit === 'ft' ? 'Level' : 'Discharge'

          let radius = 7
          if (type === 'Dam') radius = 9
          else if (type === 'Barrage') radius = 8

          if (isSelected) radius += 3

          return (
            <CircleMarker
              key={`asset-${id}`}
              center={coords}
              radius={radius}
              pathOptions={{
                color: isSelected ? token('--brand', '#38bdf8') : statusColor,
                weight: isSelected ? 3 : 2,
                fillColor: isSelected ? token('--brand', '#38bdf8') : statusColor,
                fillOpacity: isSelected ? 0.9 : 0.7,
              }}
              eventHandlers={{
                click: () => {
                  if (onAssetClick) onAssetClick(id)
                },
              }}
            >
              {hasAlert && !isSelected && <AlertPulseRing center={coords} color={statusColor} />}

              {showLabels && (
                <Tooltip
                  permanent
                  direction={LABEL_PLACEMENT[id]?.direction ?? 'right'}
                  offset={LABEL_PLACEMENT[id]?.offset ?? [10, 0]}
                  className={`asset-label-tooltip${isSelected ? ' asset-label-selected' : ''}`}
                  interactive={false}
                >
                  <span className="asset-label-row" title={name}>
                    <span className="asset-label-dot" style={{ backgroundColor: fresh.color }} />
                    <span className="asset-label-name">{shortAssetName(name)}</span>
                    {classification && (
                      <span className="asset-label-prob" style={{ color: probabilityColor(classification.severity) }}>
                        {(classification.probability * 100).toFixed(0)}%
                      </span>
                    )}
                  </span>
                </Tooltip>
              )}

              <Popup autoPan={false}>
                <div className="space-y-1.5 min-w-[180px]">
                  <div>
                    <p className="text-sm font-bold m-0">{name}</p>
                    {type && <p className="text-[10px] text-ink-muted m-0">{type}</p>}
                  </div>
                  {asset.value != null && asset.unit && (
                    <p className="text-[11px] m-0">{valueLabel}: <span className="font-semibold">{asset.value.toLocaleString()} {asset.unit}</span></p>
                  )}
                  <p className="text-[10px] m-0" style={{ color: fresh.color }}>
                    Observed {fresh.label}{asset.source ? ` · ${asset.source}` : ''}
                  </p>
                  {ffdMarker && (
                    <div className="text-[10px] space-y-0.5">
                      <p className="m-0">FFD: <span className="font-semibold">{ffdMarker.flood_status}</span></p>
                      {ffdMarker.discharge_cusecs != null && <p className="m-0">Discharge: {ffdMarker.discharge_cusecs.toLocaleString()} cusecs</p>}
                      {ffdMarker.gauge_level_ft != null && <p className="m-0">Level: {ffdMarker.gauge_level_ft} ft</p>}
                    </div>
                  )}
                  {classification && (
                    <p className="text-[11px] m-0 font-semibold" style={{ color: probabilityColor(classification.severity) }}>
                      Flood Probability: {(classification.probability * 100).toFixed(0)}% ({classification.severity})
                    </p>
                  )}
                  <button
                    onClick={(e) => { e.stopPropagation(); if (onAssetClick) onAssetClick(id) }}
                    className="w-full mt-1 rounded bg-brand px-2 py-1 text-[10px] font-medium text-brand-on hover:bg-brand-hover cursor-pointer"
                  >
                    Calculate Impact
                  </button>
                </div>
              </Popup>
            </CircleMarker>
          )
        })}

        {showWarnings && ffdWarnings?.map((w) => {
          const severityColor = w.severity === 'Critical' ? token('--sev-critical', '#ef4444') : w.severity === 'Danger' ? token('--sev-severe', '#f97316') : token('--sev-warning', '#eab308')
          return (
            <CircleMarker
              key={`warn-${w.id}`}
              center={[w.lat, w.lng]}
              radius={10}
              pathOptions={{
                color: severityColor,
                weight: 2,
                fillColor: severityColor,
                fillOpacity: 0.2,
              }}
            >
              <Popup>
                <div className="space-y-1 min-w-[160px]">
                  <p className="text-xs font-bold m-0">{w.station}</p>
                  {w.river && <p className="text-[10px] text-ink-muted m-0">{w.river}</p>}
                  {w.discharge_cusecs != null && (
                    <p className="text-[10px] m-0">Trigger value: <span className="font-semibold">{w.discharge_cusecs.toLocaleString()}</span></p>
                  )}
                  {w.level_ft != null && (
                    <p className="text-[10px] m-0">Trigger value: <span className="font-semibold">{w.level_ft} ft</span></p>
                  )}
                  <p className="text-[10px] m-0">Status: <span className="font-semibold" style={{ color: severityColor }}>{w.severity}</span></p>
                </div>
              </Popup>
            </CircleMarker>
          )
        })}

        {showRainfall && ffdMarkers?.map((marker) => {
          if (marker.latitude == null || marker.longitude == null) return null
          const statusColor = marker.flood_status === 'HIGH' ? token('--sev-critical', '#ef4444')
            : marker.flood_status === 'MEDIUM' ? token('--sev-severe', '#f97316')
            : marker.flood_status === 'ABOVE_NORMAL' ? token('--sev-warning', '#eab308')
            : token('--sev-normal', '#22c55e')
          const radius = marker.flood_status === 'HIGH' ? 10
            : marker.flood_status === 'MEDIUM' ? 8
            : 6
          return (
            <CircleMarker
              key={`ffd-station-${marker.id}`}
              center={[marker.latitude, marker.longitude]}
              radius={radius}
              pathOptions={{
                color: statusColor,
                weight: 2,
                fillColor: statusColor,
                fillOpacity: 0.6,
              }}
            >
              <Popup>
                <div className="space-y-1 min-w-[160px]">
                  <p className="text-xs font-bold m-0">{marker.station_name}</p>
                  <p className="text-[10px] text-ink-muted m-0">{marker.river_name}</p>
                  {marker.discharge_cusecs != null && <p className="text-[10px] m-0">Discharge: <span className="font-semibold">{marker.discharge_cusecs.toLocaleString()} cusecs</span></p>}
                  {marker.gauge_level_ft != null && <p className="text-[10px] m-0">Level: <span className="font-semibold">{marker.gauge_level_ft} ft</span></p>}
                  <p className="text-[10px] m-0">Status: <span className="font-semibold" style={{ color: statusColor }}>{marker.flood_status}</span></p>
                </div>
              </Popup>
            </CircleMarker>
          )
        })}

        <FitBounds
          assets={assets}
          districtKey={selectedDistrict}
          selectedAssetId={selectedAssetId}
          segments={visibleSegments}
        />
      </MapContainer>
    </div>
  )
}
