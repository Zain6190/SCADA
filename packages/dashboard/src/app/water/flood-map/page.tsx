'use client'

// packages/dashboard/src/app/water/flood-map/page.tsx
// AquaVision Flood Arrival Map - map left + sidebar right layout.
import { Suspense, useEffect, useMemo } from 'react'
import { useSearchParams } from 'next/navigation'
import { Map } from 'lucide-react'
import { AppShell } from '@/components/shell/app-shell'
import { PageHeader } from '@/components/ui/page-header'
import { Badge } from '@/components/ui/badge'
import { KpiCard } from '@/components/ui/kpi'
import { Spinner, ErrorState } from '@/components/ui/state'
import { FloodArrivalMapDynamic } from '@/features/water/flood-arrival-map-dynamic'
import { FloodMapSidebar } from '@/features/water/flood-map-sidebar'
import { useFloodMapState } from '@/features/water/use-flood-map-state'
import {
  stationStatus,
  shortStationName,
  STATION_STATUS_LABEL,
  STATION_STATUS_RANK,
  type StationStatusLevel,
} from '@/lib/river-geometry'

export default function FloodMapPage() {
  return (
    <Suspense fallback={null}>
      <FloodMapContent />
    </Suspense>
  )
}

function FloodMapContent() {
  const search = useSearchParams()
  const {
    loading, calculating, error, degraded, impactReason,
    selectedAsset, setSelectedAsset,
    mobileSidebarOpen, setMobileSidebarOpen,
    layers, toggleLayer,
    timeSlider, setTimeSlider,
    displaySegments, totals, visibleSegments, arrivalNow, impactSummary,
    assets, ffdWarnings, floodClassifications,
    ffdMarkers,
    territories, regionAlerts, districtForecasts, selectedDistrict, selectedTerritory, alertedPopulation,
    setSelectedDistrict,
    scenarioBusy, scenarioMessage, runScenarioFault,
    streamStatus,
  } = useFloodMapState()

  useEffect(() => {
    const a = Number(search.get('asset') || 0)
    if (a) setSelectedAsset(a)
  }, [search, setSelectedAsset])

  // River Corridor KPI row — every value derived from the station readings
  // already fetched for the map (same stationStatus() as the map nodes).
  // A KPI whose source value is absent is omitted, never estimated.
  const kpis = useMemo(() => {
    if (assets.length === 0) return null
    const levels = assets.map((asset) => ({
      asset,
      level: stationStatus(asset, floodClassifications[asset.id]),
    }))
    const reporting = assets.filter(
      (asset) => asset.value != null || asset.dischargeCusecs != null || asset.outflowCusecs != null,
    )
    const atWatchOrAbove = levels.filter(
      ({ level }) => STATION_STATUS_RANK[level] >= STATION_STATUS_RANK.watch,
    )
    const worst: StationStatusLevel = levels.reduce<StationStatusLevel>(
      (acc, { level }) => (STATION_STATUS_RANK[level] > STATION_STATUS_RANK[acc] ? level : acc),
      'no-reading',
    )
    const worstNames = levels
      .filter(({ level }) => level === worst && STATION_STATUS_RANK[level] >= STATION_STATUS_RANK.watch)
      .map(({ asset }) => shortStationName(asset.name))
    const observedTimes = assets
      .map((asset) => (asset.observedAt ? new Date(asset.observedAt).getTime() : NaN))
      .filter((ms) => !Number.isNaN(ms))
    const latestObserved = observedTimes.length > 0 ? Math.max(...observedTimes) : null
    const ageHours = latestObserved != null ? (arrivalNow - latestObserved) / 3_600_000 : null
    const ageLabel =
      ageHours == null
        ? null
        : ageHours <= 24
          ? `observed ${Math.max(0, Math.round(ageHours))}h ago`
          : ageHours <= 48
            ? `aging · observed ${Math.round(ageHours)}h ago`
            : `STALE · observed ${(ageHours / 24).toFixed(1)}d ago`
    return {
      systemStatus: STATION_STATUS_LABEL[worst],
      systemSeverity:
        worst === 'critical' ? 'Critical' : worst === 'warning' ? 'Warning' : worst === 'watch' ? 'Stressed' : null,
      systemDetail:
        worstNames.length > 0
          ? worstNames.slice(0, 2).join(', ') + (worstNames.length > 2 ? ` +${worstNames.length - 2} more` : '')
          : levels.every(({ level }) => level === 'normal')
            ? 'All stations within safe range'
            : `${reporting.length} of ${assets.length} stations have a reading`,
      reporting: reporting.length,
      total: assets.length,
      reportingDetail:
        reporting.length === assets.length
          ? 'Every station has an official reading'
          : `${assets.length - reporting.length} without a reading`,
      watchCount: atWatchOrAbove.length,
      watchDetail:
        atWatchOrAbove.length === 0
          ? 'No station at watch or above'
          : atWatchOrAbove
              .map(({ asset }) => shortStationName(asset.name))
              .slice(0, 2)
              .join(', ') + (atWatchOrAbove.length > 2 ? ` +${atWatchOrAbove.length - 2} more` : ''),
      latestObserved,
      ageLabel,
    }
  }, [assets, floodClassifications, arrivalNow])

  return (
    <AppShell>
      <div className="space-y-4">
        <PageHeader
          title="Flood Arrival Map"
          sources={['irsa', 'ffd']}
          description="The Indus corridor station by station — official outflow at every barrage and gauge. Click a station for downstream arrival, or a district for exposure. River lines are approximate."
          icon={<Map className="h-6 w-6" />}
          action={
            <div className="flex items-center gap-2">
              {regionAlerts.length > 0 && (
                <Badge tone="red">{regionAlerts.length} region alerts</Badge>
              )}
              {degraded.length > 0 && (
                <Badge tone="amber">Partial data · {degraded.join(', ')}</Badge>
              )}
              <Badge tone="sky">{displaySegments.length} segments</Badge>
              <Badge tone={streamStatus === 'live' ? 'emerald' : 'slate'}>
                {streamStatus === 'live' ? 'Auto-refresh on' : streamStatus === 'polling' ? 'Polling 5 min' : 'Connecting'}
              </Badge>
            </div>
          }
        />

        {kpis && (
          <div
            className={`grid grid-cols-2 gap-3 ${kpis.latestObserved != null ? 'xl:grid-cols-4' : 'xl:grid-cols-3'}`}
          >
            <KpiCard
              label="System status"
              value={kpis.systemStatus}
              detail={kpis.systemDetail}
              severity={kpis.systemSeverity}
            />
            <KpiCard
              label="Stations reporting"
              value={
                <>
                  {kpis.reporting} <span className="text-ink-subtle">/ {kpis.total}</span>
                </>
              }
              detail={kpis.reportingDetail}
            />
            <KpiCard
              label="Watch or above"
              value={kpis.watchCount}
              detail={kpis.watchDetail}
              severity={kpis.watchCount > 0 ? 'Stressed' : null}
            />
            {kpis.latestObserved != null && (
              <KpiCard
                label="Data as of"
                value={new Date(kpis.latestObserved).toLocaleDateString(undefined, {
                  day: 'numeric',
                  month: 'short',
                })}
                detail={`${new Date(kpis.latestObserved).toLocaleTimeString(undefined, {
                  hour: '2-digit',
                  minute: '2-digit',
                })}${kpis.ageLabel ? ` · ${kpis.ageLabel}` : ''}`}
              />
            )}
          </div>
        )}

        <div className="relative">
          <div className="flex gap-0 rounded-2xl border border-line overflow-hidden" style={{ height: 'calc(100vh - 470px)', minHeight: '520px' }}>
            <div className="flex-1 relative">
              {loading ? (
                <div className="flex h-full items-center justify-center bg-canvas">
                  <Spinner label="Loading flood map" />
                </div>
              ) : error ? (
                <div className="flex h-full items-center justify-center bg-canvas">
                  <ErrorState message={error} />
                </div>
              ) : (
                <FloodArrivalMapDynamic
                  segments={visibleSegments}
                  selectedAssetId={selectedAsset}
                  onAssetClick={setSelectedAsset}
                  assets={assets}
                  ffdWarnings={ffdWarnings}
                  floodClassifications={floodClassifications}
                  ffdMarkers={ffdMarkers}
                  showRivers={layers.showRivers}
                  showLabels={layers.showLabels}
                  showWarnings={layers.showWarnings}
                  showRainfall={layers.showRainfall}
                  showTerritories={layers.showTerritories}
                  showForecast={layers.showForecast}
                  territories={territories}
                  districtForecasts={districtForecasts}
                  selectedDistrict={selectedDistrict}
                  onDistrictClick={setSelectedDistrict}
                  arrivalNow={arrivalNow}
                />
              )}
            </div>

            {/* Desktop sidebar */}
            <div className="w-[300px] flex-shrink-0 hidden lg:block">
              <FloodMapSidebar
                timeSlider={timeSlider}
                onTimeSliderChange={setTimeSlider}
                showRivers={layers.showRivers}
                showLabels={layers.showLabels}
                showWarnings={layers.showWarnings}
                showRainfall={layers.showRainfall}
                showTerritories={layers.showTerritories}
                showForecast={layers.showForecast}
                onToggleLayer={toggleLayer}
                regionAlerts={regionAlerts}
                alertedPopulation={alertedPopulation}
                selectedDistrict={selectedDistrict}
                selectedTerritory={selectedTerritory}
                onSelectDistrict={setSelectedDistrict}
                totalPopulation={totals.population}
                totalBridges={totals.bridges}
                totalHospitals={totals.hospitals}
                visibleSegments={visibleSegments.length}
                totalSegments={displaySegments.length}
                selectedAssetId={selectedAsset}
                impactSummary={impactSummary}
                impactReason={impactReason}
                calculating={calculating}
                onClearSelection={() => setSelectedAsset(null)}
                assets={assets}
                territories={territories}
                arrivalSegments={visibleSegments}
                arrivalNow={arrivalNow}
                scenarioBusy={scenarioBusy}
                scenarioMessage={scenarioMessage}
                onRunScenario={runScenarioFault}
              />
            </div>
          </div>

          {/* Mobile sidebar toggle */}
          <button
            onClick={() => setMobileSidebarOpen(!mobileSidebarOpen)}
            className="lg:hidden fixed bottom-6 right-6 z-[1001] flex items-center gap-2 rounded-full border border-line-strong bg-surface px-4 py-3 text-[13px] font-medium text-ink shadow-xl backdrop-blur hover:bg-surface-alt transition-colors"
          >
            <svg className="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M4 6h16M4 12h16M4 18h16"/></svg>
            Controls
          </button>

          {/* Mobile sidebar overlay */}
          {mobileSidebarOpen && (
            <div className="lg:hidden fixed inset-0 z-[1000]">
              <div className="absolute inset-0 bg-black/50" onClick={() => setMobileSidebarOpen(false)} />
              <div className="absolute right-0 top-0 bottom-0 w-[300px]">
                <FloodMapSidebar
                  timeSlider={timeSlider}
                  onTimeSliderChange={setTimeSlider}
                  showRivers={layers.showRivers}
                  showLabels={layers.showLabels}
                  showWarnings={layers.showWarnings}
                  showRainfall={layers.showRainfall}
                  showTerritories={layers.showTerritories}
                  showForecast={layers.showForecast}
                  onToggleLayer={toggleLayer}
                  regionAlerts={regionAlerts}
                  alertedPopulation={alertedPopulation}
                  selectedDistrict={selectedDistrict}
                  selectedTerritory={selectedTerritory}
                  onSelectDistrict={(district) => {
                    setSelectedDistrict(district)
                    if (district) setMobileSidebarOpen(false)
                  }}
                  totalPopulation={totals.population}
                  totalBridges={totals.bridges}
                  totalHospitals={totals.hospitals}
                  visibleSegments={visibleSegments.length}
                  totalSegments={displaySegments.length}
                  selectedAssetId={selectedAsset}
                  impactSummary={impactSummary}
                  impactReason={impactReason}
                  calculating={calculating}
                  onClearSelection={() => { setSelectedAsset(null); setMobileSidebarOpen(false) }}
                  assets={assets}
                  territories={territories}
                  arrivalSegments={visibleSegments}
                  arrivalNow={arrivalNow}
                  scenarioBusy={scenarioBusy}
                  scenarioMessage={scenarioMessage}
                  onRunScenario={runScenarioFault}
                />
              </div>
            </div>
          )}
        </div>
      </div>
    </AppShell>
  )
}
