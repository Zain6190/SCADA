'use client'

import { useState, useEffect, useMemo } from 'react'
import Link from 'next/link'
import { ChevronDown, ChevronUp, X, Layers, Activity, Gauge, FlaskConical, Loader2, Clock } from 'lucide-react'
import { floodReason } from '@/lib/river-geometry'
import type { AssetReading, ArrivalSegment, FloodTerritoryFeature, LayerState, RegionAlert, ScenarioMessage } from './use-flood-map-state'

const TRAVEL_TIMES = [
  { color: '#ef4444', label: '0-6h', tag: 'Critical' },
  { color: '#f97316', label: '6-12h', tag: 'Urgent' },
  { color: '#eab308', label: '12-24h', tag: 'Warning' },
  { color: '#22c55e', label: '24-48h', tag: 'Watch' },
  { color: '#3b82f6', label: '48h+', tag: 'Advisory' },
]

// Matches the River Corridor map lines: Indus hero, tributaries lighter.
const RIVER_COLORS: Record<string, string> = {
  Indus: '#1f7aa5', Kabul: '#7fb6cf', Jhelum: '#7fb6cf', Chenab: '#7fb6cf', Panjnad: '#7fb6cf',
}

const STATUS_LEVELS = [
  { color: 'rgb(var(--sev-critical))', label: 'Critical', desc: 'At/above critical level' },
  { color: 'rgb(var(--sev-severe))', label: 'Warning', desc: 'At/above danger level' },
  { color: 'rgb(var(--sev-warning))', label: 'Watch', desc: 'At/above warning level' },
  { color: 'rgb(var(--sev-normal))', label: 'Normal', desc: 'Within safe range' },
  { color: 'rgb(var(--ink-subtle))', label: 'No reading', desc: 'No official observation' },
]

const FRESHNESS = [
  { color: 'rgb(var(--ok))', label: '≤ 24h', desc: 'Fresh reading' },
  { color: 'rgb(var(--warn))', label: '24-48h', desc: 'Aging data' },
  { color: 'rgb(var(--crit))', label: '> 48h', desc: 'Stale — verify' },
  { color: 'rgb(var(--ink-subtle))', label: 'No data', desc: 'No reading yet' },
]

const FLOOD_PROB = [
  { color: 'rgb(var(--sev-critical))', label: '>50%', tag: 'Critical' },
  { color: 'rgb(var(--sev-warning))', label: '20-50%', tag: 'Elevated' },
  { color: 'rgb(var(--sev-normal))', label: '<20%', tag: 'Low' },
]

const TERRITORY_SEVERITY = [
  { color: 'rgb(var(--ink-subtle))', label: 'None' },
  { color: 'rgb(var(--sev-normal))', label: 'Low' },
  { color: 'rgb(var(--sev-moderate))', label: 'Moderate' },
  { color: 'rgb(var(--sev-warning))', label: 'High' },
  { color: 'rgb(var(--sev-severe))', label: 'Extreme' },
]

const SEVERITY_COLOR: Record<string, string> = {
  NONE: 'rgb(var(--ink-subtle))',
  LOW: 'rgb(var(--sev-normal))',
  MODERATE: 'rgb(var(--sev-moderate))',
  HIGH: 'rgb(var(--sev-warning))',
  EXTREME: 'rgb(var(--sev-severe))',
  CRITICAL: 'rgb(var(--sev-critical))',
}

function formatPeople(count: number): string {
  if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(1)}M`
  if (count >= 1_000) return `${Math.round(count / 1_000)}k`
  return count.toLocaleString()
}

function formatTravel(hours: number | null | undefined): string {
  return hours == null ? '—' : `${hours.toFixed(1)}h`
}

function formatArrival(iso: string | null | undefined): { text: string; known: boolean } {
  if (!iso) return { text: '—', known: false }
  const parsed = new Date(iso)
  if (Number.isNaN(parsed.getTime())) return { text: '—', known: false }
  return {
    text: parsed.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }),
    known: true,
  }
}

function formatClockMs(ms: number): string {
  return new Date(ms).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
}

function dayGroupLabel(ms: number, now: number): string {
  const d = new Date(ms)
  const today = new Date(now)
  const tomorrow = new Date(now + 86_400_000)
  const datePart = d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
  if (d.toDateString() === today.toDateString()) return `Today · ${datePart}`
  if (d.toDateString() === tomorrow.toDateString()) return `Tomorrow · ${datePart}`
  return d.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' })
}

interface SidebarProps {
  timeSlider: number
  onTimeSliderChange: (v: number) => void
  showRivers: boolean
  showLabels: boolean
  showWarnings: boolean
  showRainfall: boolean
  showTerritories: boolean
  showForecast: boolean
  onToggleLayer: (layer: keyof LayerState) => void
  regionAlerts: RegionAlert[]
  alertedPopulation: number
  selectedDistrict?: string | null
  selectedTerritory?: FloodTerritoryFeature | null
  onSelectDistrict?: (district: string | null) => void
  totalPopulation: number
  totalBridges: number
  totalHospitals: number
  visibleSegments: number
  totalSegments: number
  selectedAssetId?: number | null
  impactSummary?: any
  impactReason?: 'no-flow' | 'failed' | null
  calculating?: boolean
  onClearSelection?: () => void
  assets?: AssetReading[]
  territories?: FloodTerritoryFeature[]
  arrivalSegments?: ArrivalSegment[]
  arrivalNow?: number
  scenarioBusy?: boolean
  scenarioMessage?: ScenarioMessage | null
  onRunScenario?: (assetId: number, kind: 'inflow_surge' | 'clear') => void
}

function Section({ title, icon, children, defaultOpen = true }: { title: string; icon: React.ReactNode; children: React.ReactNode; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className="border-b border-line last:border-b-0">
      <button
        onClick={() => setOpen(!open)}
        className="flex w-full items-center justify-between px-4 py-2.5 text-[13px] uppercase tracking-wider text-ink-muted hover:text-ink transition-colors"
      >
        <span className="flex items-center gap-2 font-medium">{icon}{title}</span>
        {open ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
      </button>
      {open && <div className="px-4 pb-3">{children}</div>}
    </div>
  )
}

export function FloodMapSidebar({
  timeSlider, onTimeSliderChange,
  showRivers, showLabels, showWarnings, showRainfall, showTerritories, showForecast,
  onToggleLayer,
  regionAlerts, alertedPopulation, selectedDistrict, selectedTerritory, onSelectDistrict,
  totalPopulation, totalBridges, totalHospitals, visibleSegments, totalSegments,
  selectedAssetId, impactSummary, impactReason, calculating, onClearSelection,
  assets = [], territories = [], arrivalSegments = [], arrivalNow = Date.now(),
  scenarioBusy = false, scenarioMessage = null, onRunScenario,
}: SidebarProps) {
  const layers: { key: keyof LayerState; label: string; state: boolean }[] = [
    { key: 'showTerritories', label: 'District Zones', state: showTerritories },
    { key: 'showForecast', label: 'District Forecast', state: showForecast },
    { key: 'showRivers', label: 'River Geometry', state: showRivers },
    { key: 'showLabels', label: 'Asset Labels', state: showLabels },
    { key: 'showWarnings', label: 'FFD Alerts', state: showWarnings },
    { key: 'showRainfall', label: 'FFD Stations', state: showRainfall },
  ]

  const scenarioTargets = useMemo(() => {
    const byId = new Map<number, string>()
    for (const feature of territories) {
      const { source_asset_id: id, source_asset_name: name } = feature.properties
      if (id) byId.set(id, name || `Asset ${id}`)
    }
    if (byId.size === 0) {
      for (const asset of assets) byId.set(asset.id, asset.name)
    }
    return Array.from(byId.entries())
      .map(([id, name]) => ({ id, name }))
      .sort((a, b) => a.id - b.id)
  }, [territories, assets])

  const [scenarioAssetId, setScenarioAssetId] = useState<number | null>(null)

  useEffect(() => {
    const source = selectedTerritory?.properties.source_asset_id
    if (source) setScenarioAssetId(source)
  }, [selectedTerritory?.properties.source_asset_id])

  useEffect(() => {
    if (scenarioAssetId == null && scenarioTargets.length > 0) {
      setScenarioAssetId(scenarioTargets[0].id)
    }
  }, [scenarioTargets, scenarioAssetId])

  const assetsById = useMemo(() => {
    const map: Record<number, AssetReading> = {}
    for (const asset of assets) map[asset.id] = asset
    return map
  }, [assets])

  const timelineGroups = useMemo(() => {
    const sorted = arrivalSegments
      .filter(s => s.arrivalMs != null)
      .sort((a, b) => (a.arrivalMs ?? 0) - (b.arrivalMs ?? 0))
    const groups: { label: string; items: ArrivalSegment[] }[] = []
    for (const seg of sorted) {
      const label = dayGroupLabel(seg.arrivalMs!, arrivalNow)
      const last = groups[groups.length - 1]
      if (last && last.label === label) last.items.push(seg)
      else groups.push({ label, items: [seg] })
    }
    return groups
  }, [arrivalSegments, arrivalNow])

  const activeScenario = useMemo(
    () => territories.filter((f) => f.properties.ot_source === 'SOFT_OT_SCENARIO'),
    [territories],
  )
  const activeDevices = useMemo(() => {
    const codes = new Set<string>()
    for (const f of activeScenario) {
      if (f.properties.ot_device_code) codes.add(f.properties.ot_device_code)
    }
    return Array.from(codes)
  }, [activeScenario])

  return (
    <div className="flood-sidebar flex flex-col h-full bg-canvas border-l border-line overflow-hidden">
      <div className="flex items-center justify-between px-4 py-3 border-b border-line bg-surface">
        <h3 className="text-[13px] font-semibold text-ink flex items-center gap-2">
          <svg className="h-3.5 w-3.5 text-brand" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/></svg>
          Map Controls
        </h3>
      </div>

      <div className="flex-1 overflow-y-auto custom-scrollbar">

        <Section title="At a glance" icon={<svg className="h-3 w-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M9 21V9"/></svg>} defaultOpen={true}>
          <div className="space-y-1.5">
            <div className="flex justify-between">
              <span className="text-[13px] text-ink-muted">People in river districts</span>
              <span className="text-[13px] font-semibold text-warn">{(totalPopulation / 1000000).toFixed(1)}M</span>
            </div>
            <div className="flex justify-between">
              <span className="text-[13px] text-ink-muted">People in warned districts</span>
              <span className="text-[13px] font-semibold text-critical">{formatPeople(alertedPopulation)}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-[13px] text-ink-muted">Bridges</span>
              <span className="text-[13px] font-semibold text-ink">{totalBridges}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-[13px] text-ink-muted">Hospitals</span>
              <span className="text-[13px] font-semibold text-ink">{totalHospitals}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-[13px] text-ink-muted">Segments Visible</span>
              <span className="text-[13px] font-semibold text-brand">{visibleSegments} / {totalSegments}</span>
            </div>
          </div>
        </Section>

        {selectedAssetId && (
          <Section title="Impact Analysis" icon={<Activity className="h-3 w-3" />} defaultOpen={true}>
            {calculating ? (
              <p className="text-[13px] text-ink-muted animate-pulse">Calculating downstream impact… (about 15 s — routing the flow through every downstream reach)</p>
            ) : impactSummary ? (
              <div className="space-y-2">
                <div className="rounded-lg bg-brand-soft border border-brand/25 px-3 py-2">
                  <p className="text-[13px] uppercase tracking-wider text-ink-subtle mb-1">Source</p>
                  <p className="text-[13px] font-semibold text-ink">{impactSummary.source_asset}</p>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <div className="rounded-lg bg-surface border border-line px-3 py-2">
                    <p className="text-[13px] uppercase tracking-wider text-ink-subtle">Flow</p>
                    <p className="text-[13px] font-semibold text-brand">{impactSummary.release_flow_cusecs?.toLocaleString()} cusecs</p>
                  </div>
                  <div className="rounded-lg bg-surface border border-line px-3 py-2">
                    <p className="text-[13px] uppercase tracking-wider text-ink-subtle">Travel</p>
                    <p className="text-[13px] font-semibold text-brand">{formatTravel(impactSummary.total_travel_hours)}</p>
                  </div>
                </div>
                <div className="rounded-lg bg-surface border border-line px-3 py-2">
                  <p className="text-[13px] uppercase tracking-wider text-ink-subtle mb-1">Population Exposed</p>
                  <p className="text-lg font-bold text-warn">{(impactSummary.total_population_exposed / 1000000).toFixed(1)}M</p>
                </div>
                <div className="grid grid-cols-3 gap-2">
                  <div className="rounded-lg bg-surface border border-line px-2 py-1.5 text-center">
                    <p className="text-[13px] text-ink-subtle">Bridges</p>
                    <p className="text-[13px] font-semibold text-ink">{impactSummary.total_bridges}</p>
                  </div>
                  <div className="rounded-lg bg-surface border border-line px-2 py-1.5 text-center">
                    <p className="text-[13px] text-ink-subtle">Hospitals</p>
                    <p className="text-[13px] font-semibold text-ink">{impactSummary.total_hospitals}</p>
                  </div>
                  <div className="rounded-lg bg-surface border border-line px-2 py-1.5 text-center">
                    <p className="text-[13px] text-ink-subtle">Segments</p>
                    <p className="text-[13px] font-semibold text-ink">{impactSummary.segments?.length}</p>
                  </div>
                </div>
                <div className="rounded-lg bg-surface border border-line px-3 py-2">
                  <p className="text-[13px] uppercase tracking-wider text-ink-subtle">Furthest Asset</p>
                  <p className="text-[13px] font-semibold text-brand">{impactSummary.furthest_asset}</p>
                  <p className="text-[13px] text-ink-muted">
                    {(() => {
                      const arrival = formatArrival(impactSummary.furthest_arrival)
                      return arrival.known
                        ? `Arrives ${arrival.text}`
                        : 'Arrival unknown — travel model incomplete for this chain'
                    })()}
                  </p>
                </div>
              </div>
            ) : (
              <div className="space-y-1">
                <p className="text-[13px] text-ink-subtle">No impact data</p>
                {impactReason === 'no-flow' && (
                  <p className="text-[13px] text-ink-subtle">No current flow reading for this asset, so downstream impact cannot be calculated.</p>
                )}
                {impactReason === 'failed' && (
                  <p className="text-[13px] text-crit">Impact calculation failed — no result to show.</p>
                )}
              </div>
            )}
          </Section>
        )}

        {selectedTerritory && (
          <Section title="Region impact" icon={<Activity className="h-3 w-3" />} defaultOpen={true}>
            <div className="space-y-2">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <p className="text-[13px] font-semibold text-ink">{selectedTerritory.properties.district}</p>
                  <p className="text-[13px] text-ink-subtle">{selectedTerritory.properties.province}</p>
                </div>
                {onSelectDistrict && (
                  <button
                    type="button"
                    onClick={() => onSelectDistrict(null)}
                    className="text-[13px] text-ink-subtle hover:text-ink"
                  >
                    Clear
                  </button>
                )}
              </div>
              <div className="rounded-lg bg-surface border border-line px-3 py-2">
                <p className="text-[13px] uppercase tracking-wider text-ink-subtle">Status</p>
                <p className="text-[13px] font-semibold" style={{ color: SEVERITY_COLOR[selectedTerritory.properties.flood_severity] || '#e5e7eb' }}>
                  {selectedTerritory.properties.flood_severity}
                  {selectedTerritory.properties.flood_basis !== 'limit' && ` · ${floodReason({ probability: selectedTerritory.properties.flood_probability })}`}
                </p>
              </div>
              <div className="rounded-lg bg-surface border border-line px-3 py-2">
                <p className="text-[13px] uppercase tracking-wider text-ink-subtle mb-1">People living here (2023 census)</p>
                <p className="text-lg font-bold text-warn">{(selectedTerritory.properties.population_exposed || 0).toLocaleString()}</p>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div className="rounded-lg bg-surface border border-line px-2 py-1.5 text-center">
                  <p className="text-[13px] text-ink-subtle">Bridges</p>
                  <p className="text-[13px] font-semibold text-ink">{selectedTerritory.properties.bridges}</p>
                </div>
                <div className="rounded-lg bg-surface border border-line px-2 py-1.5 text-center">
                  <p className="text-[13px] text-ink-subtle">Hospitals</p>
                  <p className="text-[13px] font-semibold text-ink">{selectedTerritory.properties.hospitals}</p>
                </div>
              </div>
              {selectedTerritory.properties.recommendation && (
                <p className="text-[13px] text-ink-muted">{selectedTerritory.properties.recommendation}</p>
              )}
              <p className="text-[13px] text-ink-subtle">
                Source: {selectedTerritory.properties.source_asset_name}
                {selectedTerritory.properties.ot_source === 'SOFT_OT_SCENARIO' ? ' · scenario discharge' : ''}
              </p>
              {selectedTerritory.properties.source_asset_id ? (
                <Link
                  href={
                    selectedTerritory.properties.ot_device_id
                      ? `/water/ot/${selectedTerritory.properties.ot_device_id}`
                      : `/water/ot?asset=${selectedTerritory.properties.source_asset_id}`
                  }
                  className="text-[13px] text-brand hover:underline"
                >
                  Open {selectedTerritory.properties.ot_device_code || 'Soft OT'} HMI for this district
                </Link>
              ) : null}
              {(selectedTerritory.properties.inside || []).length > 0 && (
                <div className="space-y-1 pt-1">
                  <p className="text-[13px] uppercase tracking-wider text-ink-subtle">Inside this zone</p>
                  {selectedTerritory.properties.inside!.map((place) => (
                    <div key={`${place.kind}-${place.name}`} className="flex items-center justify-between gap-2">
                      <span className="text-[13px] text-ink truncate">{place.name}</span>
                      <span className="text-[13px] uppercase text-ink-subtle">{place.kind}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </Section>
        )}

        <Section title="Region alerts" icon={<svg className="h-3 w-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><path d="M12 9v4M12 17h.01"/></svg>} defaultOpen={true}>
          <div className="mb-2 flex flex-wrap gap-x-2 gap-y-1">
            {TERRITORY_SEVERITY.map((item) => (
              <span key={item.label} className="flex items-center gap-1 text-[13px] text-ink-subtle">
                <span className="h-2 w-2 rounded-sm" style={{ backgroundColor: item.color }} />
                {item.label}
              </span>
            ))}
          </div>
          <p className="text-[13px] text-ink-subtle mb-2">Zones are approximate planning boundaries, not official flood extents. Shown faintly so the river corridor and stations dominate.</p>
          {regionAlerts.length === 0 ? (
            <p className="text-[13px] text-ink-subtle">No danger zones. A district is marked when its upstream station crosses its warning limit, or the model sees a high chance of high flow.</p>
          ) : (
            <div className="space-y-1.5">
              {regionAlerts.map((alert) => {
                const active = selectedDistrict === alert.district
                const color = SEVERITY_COLOR[alert.severity] || '#f59e0b'
                return (
                  <button
                    key={alert.district}
                    type="button"
                    onClick={() => onSelectDistrict?.(alert.district)}
                    className={`w-full rounded-lg border px-2.5 py-2 text-left transition-colors ${active ? 'border-brand/50 bg-brand-soft' : 'border-line bg-surface hover:border-line-strong'}`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[13px] font-semibold text-ink">{alert.district}</span>
                      <span className="text-[13px] font-medium" style={{ color }}>{alert.severity}</span>
                    </div>
                    <p className="text-[13px] text-warn mt-0.5">{formatPeople(alert.population_exposed)} people</p>
                    <p className="text-[13px] text-ink-subtle truncate">
                      {alert.inside_count ?? alert.inside?.length ?? 0} places inside · {alert.bridges} bridges · {alert.hospitals} hospitals
                    </p>
                  </button>
                )
              })}
            </div>
          )}
        </Section>

        <Section title="Arrival Timeline" icon={<Clock className="h-3 w-3" />} defaultOpen={true}>
          {arrivalSegments.length === 0 ? (
            <p className="text-[13px] text-ink-subtle">
              {totalSegments === 0
                ? 'No travel segments available.'
                : `Nothing arrives within the next ${timeSlider}h — widen the arrival horizon.`}
            </p>
          ) : (
            <div className="space-y-2">
              {timelineGroups.map((group) => (
                <div key={group.label}>
                  <p className="text-[13px] uppercase tracking-wider text-ink-subtle mb-1">{group.label}</p>
                  <ul className="space-y-1">
                    {group.items.map((seg) => {
                      const fromName = assetsById[seg.from_id]?.name ?? `Asset ${seg.from_id}`
                      const toName = assetsById[seg.to_id]?.name ?? `Asset ${seg.to_id}`
                      const remaining = seg.arrivalMs != null ? (seg.arrivalMs - arrivalNow) / 3_600_000 : null
                      return (
                        <li
                          key={`${seg.from_id}-${seg.to_id}`}
                          className={`flex items-start justify-between gap-2 rounded-lg border border-line bg-surface px-2 py-1.5 ${seg.arrived ? 'opacity-60' : ''}`}
                        >
                          <div className="min-w-0">
                            <p className="text-[13px] font-medium text-ink truncate">{fromName} → {toName}</p>
                            <p className="text-[13px] text-ink-subtle truncate">
                              {seg.river ? `${seg.river} · ` : ''}{formatPeople(seg.population_exposed)} exposed
                            </p>
                          </div>
                          <div className="flex-shrink-0 text-right">
                            <p className="text-[13px] font-mono font-semibold text-brand">
                              {seg.arrivalEstimated ? '~' : ''}{formatClockMs(seg.arrivalMs!)}
                            </p>
                            <p className={`text-[13px] ${seg.arrived ? 'text-ok' : 'text-ink-subtle'}`}>
                              {seg.arrived
                                ? 'Arrived'
                                : remaining != null
                                  ? `in ${remaining < 1 ? `${Math.max(1, Math.round(remaining * 60))}m` : `${remaining.toFixed(1)}h`}`
                                  : '—'}
                            </p>
                          </div>
                        </li>
                      )
                    })}
                  </ul>
                </div>
              ))}
            </div>
          )}
        </Section>

        <Section title="Arrival Horizon" icon={<svg className="h-3 w-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>} defaultOpen={true}>
          <div>
            <div className="flex items-center justify-between mb-1">
              <span className="text-[13px] text-ink-subtle">Show arrivals up to</span>
              <span className="text-[13px] font-semibold text-brand">{timeSlider}h</span>
            </div>
            <input
              type="range"
              min={0}
              max={72}
              value={timeSlider}
              onChange={(e) => onTimeSliderChange(Number(e.target.value))}
              className="flood-slider w-full"
            />
            <div className="flex justify-between text-[13px] text-ink-subtle mt-1">
              <span>0h</span><span>12h</span><span>24h</span><span>48h</span><span>72h</span>
            </div>
          </div>
        </Section>

        <Section title="Layers" icon={<Layers className="h-3 w-3" />} defaultOpen={true}>
          <div className="space-y-1">
            {layers.map((l) => (
              <label key={l.key} className="flex items-center gap-2.5 py-1 cursor-pointer group">
                <input
                  type="checkbox"
                  checked={l.state}
                  onChange={() => onToggleLayer(l.key)}
                  className="h-3.5 w-3.5 rounded border-line-strong bg-surface-alt text-brand focus:ring-brand/25"
                />
                <span className="text-[13px] text-ink-muted group-hover:text-ink transition-colors">{l.label}</span>
              </label>
            ))}
          </div>
        </Section>
        <Section title="Scenario" icon={<FlaskConical className="h-3 w-3" />} defaultOpen={true}>
          <div className="space-y-2">
            {activeScenario.length > 0 ? (
              <div className="rounded-lg border border-warn/25 bg-warn-soft px-2.5 py-2">
                <p className="text-[13px] font-semibold text-warn">
                  {activeScenario.length} district{activeScenario.length === 1 ? '' : 's'} on Soft OT scenario
                </p>
                {activeDevices.length > 0 && (
                  <p className="text-[13px] text-ink-muted">{activeDevices.join(' · ')}</p>
                )}
              </div>
            ) : (
              <p className="text-[13px] text-ink-subtle">All districts using official gauge data.</p>
            )}

            <label className="block">
              <span className="text-[13px] uppercase tracking-wider text-ink-subtle">Target asset</span>
              <select
                value={scenarioAssetId ?? ''}
                onChange={(e) => setScenarioAssetId(Number(e.target.value))}
                disabled={scenarioBusy || scenarioTargets.length === 0}
                className="mt-1 w-full rounded-lg border border-line bg-surface px-2 py-1.5 text-[13px] text-ink focus:border-brand/50 focus:outline-none disabled:opacity-50"
              >
                {scenarioTargets.length === 0 && <option value="">No assets loaded</option>}
                {scenarioTargets.map((t) => (
                  <option key={t.id} value={t.id}>{t.name}</option>
                ))}
              </select>
            </label>

            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => scenarioAssetId != null && onRunScenario?.(scenarioAssetId, 'inflow_surge')}
                disabled={scenarioBusy || scenarioAssetId == null || !onRunScenario}
                className="flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-warn/25 bg-warn-soft px-2 py-1.5 text-[13px] font-medium text-warn hover:border-warn/50 transition-colors disabled:opacity-40"
              >
                {scenarioBusy ? <Loader2 className="h-3 w-3 animate-spin" /> : <FlaskConical className="h-3 w-3" />}
                Inject surge
              </button>
              <button
                type="button"
                onClick={() => scenarioAssetId != null && onRunScenario?.(scenarioAssetId, 'clear')}
                disabled={scenarioBusy || scenarioAssetId == null || !onRunScenario}
                className="flex-1 rounded-lg border border-line bg-surface px-2 py-1.5 text-[13px] font-medium text-ink-muted hover:border-line-strong hover:text-ink transition-colors disabled:opacity-40"
              >
                Clear
              </button>
            </div>

            {scenarioMessage && (
              <p className={`text-[13px] ${scenarioMessage.tone === 'err' ? 'text-crit' : 'text-brand'}`}>
                {scenarioMessage.text}
              </p>
            )}

            <p className="text-[13px] text-ink-subtle">
              Simulation — repaints district zones only; never writes official observations.
            </p>
          </div>
        </Section>
        <p className="px-4 pt-3 pb-1 text-[13px] font-semibold uppercase tracking-[0.12em] text-ink-subtle">Legend</p>

        <Section title="Travel Time" icon={<Activity className="h-3 w-3" />} defaultOpen={false}>
          <div className="space-y-1.5">
            {TRAVEL_TIMES.map((t) => (
              <div key={t.label} className="flex items-center gap-2">
                <div className="w-6 h-2 rounded-full flex-shrink-0" style={{ backgroundColor: t.color }} />
                <span className="text-[13px] text-ink-muted flex-1">{t.label}</span>
                <span className="text-[13px] text-ink-subtle bg-surface-alt rounded px-1.5 py-0.5">{t.tag}</span>
              </div>
            ))}
          </div>
        </Section>

        <Section title="Status Severity" icon={<Gauge className="h-3 w-3" />} defaultOpen={false}>
          <div className="space-y-1.5">
            {STATUS_LEVELS.map((s) => (
              <div key={s.label} className="flex items-center gap-2">
                <div className="w-2.5 h-2.5 rounded-full flex-shrink-0" style={{ backgroundColor: s.color }} />
                <div className="flex-1 min-w-0">
                  <span className="text-[13px] text-ink-muted">{s.label}</span>
                  <p className="text-[13px] text-ink-subtle truncate">{s.desc}</p>
                </div>
              </div>
            ))}
          </div>
        </Section>

        <Section title="Data Freshness" icon={<svg className="h-3 w-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>} defaultOpen={false}>
          <div className="space-y-1.5">
            {FRESHNESS.map((f) => (
              <div key={f.label} className="flex items-center gap-2">
                <div className="w-2.5 h-2.5 rounded-full flex-shrink-0" style={{ backgroundColor: f.color }} />
                <div className="flex-1 min-w-0">
                  <span className="text-[13px] text-ink-muted">{f.label}</span>
                  <p className="text-[13px] text-ink-subtle truncate">{f.desc}</p>
                </div>
              </div>
            ))}
          </div>
          <p className="text-[13px] text-ink-subtle mt-2">Age of the latest official gauge observation per asset.</p>
        </Section>

        <Section title="High-flow chance" icon={<svg className="h-3 w-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M12 2v20M2 12h20"/></svg>} defaultOpen={false}>
          <div className="space-y-1.5">
            {FLOOD_PROB.map((f) => (
              <div key={f.label} className="flex items-center gap-2">
                <div className="w-2.5 h-2.5 rounded-full flex-shrink-0" style={{ backgroundColor: f.color }} />
                <span className="text-[13px] text-ink-muted flex-1">{f.label}</span>
                <span className="text-[13px] text-ink-subtle bg-surface-alt rounded px-1.5 py-0.5">{f.tag}</span>
              </div>
            ))}
          </div>
          <p className="text-[13px] text-ink-subtle mt-2">Chance that flow reaches the station’s highest 10% in the next 7 days. It is not the chance of a flood.</p>
        </Section>

        <Section title="Rivers" icon={<svg className="h-3 w-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M2 6c.6.5 1.2 1 2.5 1C7 7 7 5 9.5 5c2.6 0 2.4 2 5 2 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1"/></svg>} defaultOpen={false}>
          <div className="space-y-1.5">
            {Object.entries(RIVER_COLORS).map(([name, color]) => (
              <div key={name} className="flex items-center gap-2">
                <div className="w-6 h-1 rounded-full flex-shrink-0" style={{ backgroundColor: color }} />
                <span className="text-[13px] text-ink-muted">{name}</span>
              </div>
            ))}
          </div>
        </Section>

        <Section title="Asset Types" icon={<svg className="h-3 w-3" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><circle cx="12" cy="10" r="3"/><path d="M12 21.7C17.3 17 20 13 20 10a8 8 0 1 0-16 0c0 3 2.7 7 8 11.7z"/></svg>} defaultOpen={false}>
          <div className="space-y-1.5">
            {[{ color: '#94a3b8', label: 'Dam' }, { color: '#f59e0b', label: 'Barrage' }, { color: '#a78bfa', label: 'Headworks' }].map((a) => (
              <div key={a.label} className="flex items-center gap-2">
                <div className="w-2.5 h-2.5 rounded-full flex-shrink-0" style={{ backgroundColor: a.color }} />
                <span className="text-[13px] text-ink-muted">{a.label}</span>
              </div>
            ))}
          </div>
        </Section>
      </div>
    </div>
  )
}
