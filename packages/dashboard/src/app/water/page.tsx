// packages/dashboard/src/app/water/page.tsx
// AquaVision Overview - module landing.
'use client'

import { Droplets, Activity, MapPin, LineChart, Bell, Gauge, AlertCircle, AlertTriangle, Database, ShieldCheck, CloudRain, Wind, Warehouse } from 'lucide-react'
import { AppShell } from '@/components/shell/app-shell'
import { PageHeader } from '@/components/ui/page-header'
import { Card, CardHeader, CardBody } from '@/components/ui/card'
import { SeverityBadge, Badge } from '@/components/ui/badge'
import { KpiCard } from '@/components/ui/kpi'
import { Spinner, ErrorState, EmptyState } from '@/components/ui/state'
import {
  useWaterOverview,
  useAlertSummary,
  useSurfaceWater,
  useWaterAlerts,
  useWaterPredictions,
  useWaterMapData,
  useWaterRegions,
  useWaterIndicators,
} from '@/features/water/hooks'
import {
  WaiTrendCard,
  DailyObservationsCard,
  ForecastSeverityBars,
} from '@/features/water/overview-charts'
import { sortBySeverity, regionNameById } from '@/features/water/mappers'
import { isOpenAlert } from '@/lib/alerts'
import { fmtNumber, fmtDate, fmtMonth, fmtPct } from '@/lib/format'
import { WaterMapDynamic } from '@/features/water/water-map-dynamic'
import { useAuth } from '@/context/AuthContext'
import { canSeeAnalysis } from '@/lib/permissions'
import Link from 'next/link'

const AQUA = 'bg-brand-soft text-brand'

export default function WaterOverviewPage() {
  const { user } = useAuth()
  const overview = useWaterOverview()
  const alertsQuery = useWaterAlerts({ open_only: true })
  const predictions = useWaterPredictions()
  const regions = useWaterRegions()
  const mapData = useWaterMapData()
  // One row is enough: it only supplies the source and version labels.
  const indicators = useWaterIndicators({ limit: 1 })
  const alertSummary = useAlertSummary().data
  const surface = useSurfaceWater().data

  const alerts = alertsQuery.data ?? []
  const openAlerts = alerts.filter(isOpenAlert)
  const latest = overview.data?.week_start_date
  const latestRow = indicators.data?.[0]
  const regionCount = overview.data?.regions_monitored
  const period = latest ? `${fmtMonth(latest)}${overview.data?.is_provisional ? ', provisional' : ''}` : 'latest month'
  const analyst = canSeeAnalysis(user?.permissions)

  const scopeIds = user?.region_ids ?? []
  const scopedRegionNames = scopeIds.length
    ? scopeIds
        .map((id) => regionNameById(regions.data ?? [], id))
        .filter(Boolean)
    : null
  const scopeBadge = scopeIds.length
    ? (scopedRegionNames?.length ? scopedRegionNames.join(', ') : `${scopeIds.length} regions`)
    : 'National scope'

  return (
    <AppShell>
      <div className="space-y-6">
        <PageHeader
          title="AquaVision Overview"
          sources={['wai', 'surface_water', 'irsa']}
          description="Monthly water availability index (WAI) from satellite rainfall, evapotranspiration and soil moisture."
          badge={
            overview.data?.national_status ? (
              <SeverityBadge severity={overview.data.national_status} />
            ) : undefined
          }
          icon={<Droplets className="h-6 w-6" />}
          action={<Badge tone="brand">{scopeBadge}</Badge>}
        />

        {/* Two bands: what the basin is doing right now, then the inputs the
            index is derived from. Four and three fill their rows exactly. */}
        <section className="space-y-2.5">
          <h2 className="text-micro font-semibold uppercase text-ink-subtle">Basin status</h2>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <KpiCard
            label="Regions Monitored"
            value={overview.data?.regions_monitored ?? '—'}
            detail={period}
            icon={Gauge}
            accent={AQUA}
          />
          <KpiCard
            label="Mean WAI"
            value={
              overview.data?.avg_wai_score != null ? (
                <>
                  {fmtNumber(overview.data.avg_wai_score)}
                  <span className="text-sm text-ink-subtle"> / 100</span>
                </>
              ) : (
                '—'
              )
            }
            detail={regionCount ? `Mean of ${regionCount} regions · ${period}` : 'National average'}
            icon={Activity}
            accent={AQUA}
          />
          <KpiCard
            label="Critical / Severe"
            value={overview.data?.critical_regions ?? '—'}
            detail={regionCount ? `of ${regionCount} regions · ${period}` : 'Highest-priority regions'}
            icon={AlertCircle}
            accent="bg-crit-soft text-crit"
          />
          <KpiCard
            label="Open Alert Queue"
            value={alertSummary?.open ?? '—'}
            detail={`${alertSummary?.by_status.NEW ?? 0} new · ${alertSummary?.by_status.ESCALATED ?? 0} escalated`}
            icon={Bell}
            accent="bg-warn-soft text-warn"
            onClick={() => (window.location.href = '/water/alerts')}
          />
          </div>
        </section>

        <section className="space-y-2.5">
          <h2 className="text-micro font-semibold uppercase text-ink-subtle">Observed inputs</h2>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
          <KpiCard
            label="Surface water extent"
            value={
              surface?.surface_water_area_km2 != null ? (
                <>
                  {fmtNumber(surface.surface_water_area_km2, 0)}
                  <span className="text-sm text-ink-subtle"> km²</span>
                </>
              ) : (
                '—'
              )
            }
            detail={
              surface?.surface_water_change_pct != null ? (
                <span>
                  National, week of {fmtDate(surface.latest_week)} · {fmtPct(surface.surface_water_change_pct)} vs prior week
                </span>
              ) : (
                'Awaiting satellite surface-water sync'
              )
            }
            icon={Warehouse}
            accent="bg-brand-soft text-brand"
          />
          <KpiCard
            label="Rainfall (30d)"
            value={analyst && overview.data?.avg_rainfall_mm_30day != null ? `${fmtNumber(overview.data.avg_rainfall_mm_30day)} mm` : '—'}
            detail={
              analyst
                ? overview.data?.rainfall_regions ? `Mean of ${overview.data.rainfall_regions} regions · ${overview.data.rainfall_below_normal_regions} below normal` : 'Awaiting finalized CHIRPS/ERA5 (source lag)'
                : (
                  <span className="inline-flex items-center gap-1 text-warn">
                    <ShieldCheck className="h-3 w-3" /> Analyst access required
                  </span>
                )
            }
            icon={CloudRain}
            accent="bg-brand-soft text-brand"
          />
          <KpiCard
            label="ET (8-day)"
            value={analyst && overview.data?.avg_et_mm_8day != null ? `${fmtNumber(overview.data.avg_et_mm_8day)} mm` : '—'}
            detail={
              analyst
                ? overview.data?.et_regions ? `Mean of ${overview.data.et_regions} regions` : 'Awaiting finalized ERA5-Land (source lag)'
                : (
                  <span className="inline-flex items-center gap-1 text-warn">
                    <ShieldCheck className="h-3 w-3" /> Analyst access required
                  </span>
                )
            }
            icon={Wind}
            accent="bg-brand-soft text-brand"
          />
          </div>
        </section>

        {/* Analysis charts: national WAI trend + raw station observations */}
        <section className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <WaiTrendCard />
          <DailyObservationsCard />
        </section>

        {/* Provenance of the latest indicator row. Freshness itself lives in
            the page header, so this strip only appears when there is a row to
            describe — otherwise it rendered as a lone "Live" pill. */}
        {latestRow && (
        <Card>
          <CardBody className="flex flex-wrap items-center gap-x-5 gap-y-2 py-2.5">
            {latestRow.dataSourceVersion && (
              <span className="text-caption text-ink-subtle">
                Source {latestRow.dataSourceVersion}
              </span>
            )}
            {latestRow?.dataProvider && (
              <span className="flex items-center gap-1.5 text-[11px] text-ink-subtle">
                <Database className="h-3 w-3 text-ink-subtle" /> Provider: {latestRow.dataProvider}
              </span>
            )}
            <Badge tone={overview.data?.is_provisional === false ? 'emerald' : 'amber'}>
              {overview.data?.is_provisional === false ? 'Complete month' : 'Provisional month'}
            </Badge>
            {latestRow?.waiModelVersion && (
              <Badge tone="brand">WAI {latestRow.waiModelVersion}</Badge>
            )}
          </CardBody>
        </Card>
        )}

        {/* Forecast + alerts sit above the map so the forward-looking view is
            not below the fold. */}
        <div className="grid gap-6 lg:grid-cols-2">
          <Card>
            <CardHeader
              title="Next-Month Forecast"
              subtitle="Predicted WAI and severity by region"
              icon={<LineChart className="h-5 w-5" />}
              accent={AQUA}
              action={<Link href="/water/predictions"><Badge tone="sky">View all →</Badge></Link>}
            />
            <CardBody>
              {predictions.isPending ? (
                <Spinner />
              ) : predictions.isError ? (
                <ErrorState onRetry={() => predictions.refetch()} />
              ) : predictions.data?.length ? (
                <div className="space-y-3">
                  <div>
                    <p className="mb-1 text-micro font-semibold uppercase text-ink-subtle">Severity distribution</p>
                    <ForecastSeverityBars predictions={predictions.data} />
                  </div>
                  {sortBySeverity(predictions.data.slice(), (p) => p.predictedSeverity)
                    .slice(0, 5)
                    .map((p) => (
                      <div key={p.id} className="flex items-center justify-between rounded-xl border border-line bg-canvas p-3">
                        <div>
                          <p className="text-sm font-medium text-ink">
                            {regionNameById(regions.data ?? [], p.regionId)}
                          </p>
                          <p className="text-[11px] text-ink-subtle">
                            {fmtDate(p.targetWeekStart)} · {p.modelVersion}
                          </p>
                        </div>
                        <div className="text-right">
                          <p className="text-sm font-semibold text-ink">
                            WAI {p.predictedWaiScore ?? '—'}
                          </p>
                          <SeverityBadge severity={p.predictedSeverity} className="mt-1" />
                        </div>
                      </div>
                    ))}
                </div>
              ) : (
                <EmptyState title="No forecast yet" message="Run the prediction pipeline to populate." />
              )}
            </CardBody>
          </Card>

          <Card>
            <CardHeader
              title="Latest Alerts"
              subtitle="Auto-generated early-warning events"
              icon={<AlertTriangle size={18} />}
              accent="bg-warn-soft text-warn"
              action={<Link href="/water/operator/alerts"><Badge tone="amber">Manage →</Badge></Link>}
            />
            <CardBody>
              {alertsQuery.isPending ? (
                <Spinner />
              ) : alertsQuery.isError ? (
                <ErrorState onRetry={() => alertsQuery.refetch()} />
              ) : openAlerts.length ? (
                <div className="space-y-3">
                  {openAlerts.slice(0, 5).map((a) => (
                    <div key={a.id} className="flex items-center justify-between gap-3 rounded-xl border border-line bg-canvas p-3">
                      <div className="min-w-0">
                        <p className="truncate text-sm font-medium text-ink">{a.asset_name ? `${a.asset_name} · ` : ''}{a.alert_type}</p>
                        <p className="text-[11px] text-ink-subtle">
                          {a.created_at ? fmtDate(a.created_at) : '—'}
                        </p>
                      </div>
                      <div className="flex items-center gap-2">
                        <SeverityBadge severity={a.severity} />
                        <Badge tone="slate">{a.status}</Badge>
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <EmptyState title="No open alerts" message="Good news — everything is nominal." />
              )}
            </CardBody>
          </Card>
        </div>

        {/* Map (last: charts and alerts above the fold) */}
        <Card className="overflow-hidden">
          <CardHeader
            title="Water Stress Map"
            subtitle="Latest-month WAI severity by district"
            icon={<MapPin className="h-5 w-5" />}
            accent={AQUA}
            action={
              mapData.data?.length ? <Badge tone="sky">{mapData.data.length} regions</Badge> : undefined
            }
          />
          <CardBody className="p-3">
            {mapData.isPending ? (
              <div className="flex h-[400px] items-center justify-center"><Spinner label="Loading map" /></div>
            ) : mapData.isError ? (
              <ErrorState onRetry={() => mapData.refetch()} message="Could not reach AquaVision service." />
            ) : mapData.data?.length ? (
              <WaterMapDynamic features={mapData.data} height={400} />
            ) : (
              <EmptyState title="No map regions" message="No geometry data for the latest week." />
            )}
          </CardBody>
        </Card>
      </div>
    </AppShell>
  )
}
