'use client'

// packages/dashboard/src/app/water/flood-map/page.tsx
// AquaVision Flood Arrival Map - map left + sidebar right layout.
import { Suspense, useEffect } from 'react'
import { useSearchParams } from 'next/navigation'
import { Map } from 'lucide-react'
import { AppShell } from '@/components/shell/app-shell'
import { PageHeader } from '@/components/ui/page-header'
import { Badge } from '@/components/ui/badge'
import { Spinner, ErrorState } from '@/components/ui/state'
import { FloodArrivalMapDynamic } from '@/features/water/flood-arrival-map-dynamic'
import { FloodMapSidebar } from '@/features/water/flood-map-sidebar'
import { useFloodMapState } from '@/features/water/use-flood-map-state'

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
    setSelectedDistrict, newestObservedAt,
    scenarioBusy, scenarioMessage, runScenarioFault,
    streamStatus,
  } = useFloodMapState()

  useEffect(() => {
    const a = Number(search.get('asset') || 0)
    if (a) setSelectedAsset(a)
  }, [search, setSelectedAsset])

  return (
    <AppShell>
      <div className="space-y-4">
        <PageHeader
          title="Flood Arrival Map"
          description="Live gauge readings with modelled downstream travel times. District zones are approximate planning boundaries filled from flood classifications."
          icon={<Map className="h-6 w-6" />}
          updatedAt={newestObservedAt}
          action={
            <div className="flex items-center gap-2">
              {selectedAsset && (
                <button
                  onClick={() => setSelectedAsset(null)}
                  className="flex items-center gap-1 rounded-lg bg-brand-soft px-3 py-1.5 text-xs text-brand hover:bg-brand-soft transition-colors"
                >
                  Back to Overview
                </button>
              )}
              {regionAlerts.length > 0 && (
                <Badge tone="red">{regionAlerts.length} region alerts</Badge>
              )}
              {degraded.length > 0 && (
                <Badge tone="amber">Partial data · {degraded.join(', ')}</Badge>
              )}
              <Badge tone="sky">{displaySegments.length} segments</Badge>
              <Badge tone={streamStatus === 'live' ? 'emerald' : 'slate'}>
                {streamStatus === 'live' ? 'Live push' : streamStatus === 'polling' ? 'Polling 30s' : 'Connecting'}
              </Badge>
            </div>
          }
        />

        <div className="relative">
          <div className="flex gap-0 rounded-2xl border border-line overflow-hidden" style={{ height: 'calc(100vh - 220px)', minHeight: '600px' }}>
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
            <div className="w-[280px] flex-shrink-0 hidden lg:block">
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
            className="lg:hidden fixed bottom-6 right-6 z-[1001] flex items-center gap-2 rounded-full border border-line-strong bg-surface px-4 py-3 text-xs font-medium text-ink shadow-xl backdrop-blur hover:bg-surface-alt transition-colors"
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
