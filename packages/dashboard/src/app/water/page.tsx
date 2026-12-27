// packages/dashboard/src/app/water/page.tsx
// AquaVision Overview — the one home. Four headline numbers, the map, and
// the top alerts; everything deeper lives on its own page (observed inputs
// such as surface-water extent / rainfall / ET belong on Indicators, the
// forecast list on Predictions, trend charts on Analyst/Indicators).
'use client'

import { Droplets, Activity, MapPin, Bell, Gauge, AlertTriangle, CalendarClock } from 'lucide-react'
import { AppShell } from '@/components/shell/app-shell'
import { PageHeader } from '@/components/ui/page-header'
import { Card, CardHeader, CardBody } from '@/components/ui/card'
import { SeverityBadge, Badge } from '@/components/ui/badge'
import { KpiCard } from '@/components/ui/kpi'
import { Spinner, ErrorState, EmptyState } from '@/components/ui/state'
import {
  useWaterOverview,
  useAlertSummary,
  useWaterAlerts,
  useWaterMapData,
  useWaterRegions,
} from '@/features/water/hooks'
import { sortBySeverity, regionNameById } from '@/features/water/mappers'
import { isOpenAlert } from '@/lib/alerts'
import { normalizeSeverity } from '@/lib/severity'
import { fmtNumber, fmtDate, fmtMonth, fmtDateTime } from '@/lib/format'
import { WaterMapDynamic } from '@/features/water/water-map-dynamic'
import { useAuth } from '@/context/AuthContext'
import Link from 'next/link'

const AQUA = 'bg-brand-soft text-brand'

export default function WaterOverviewPage() {
  const { user } = useAuth()
  const overview = useWaterOverview()
  const alertsQuery = useWaterAlerts({ open_only: true })
  const regions = useWaterRegions()
  const mapData = useWaterMapData()
  const alertSummary = useAlertSummary().data

  const openAlerts = (alertsQuery.data ?? []).filter(isOpenAlert)
  const topAlerts = sortBySeverity(openAlerts, (a) => normalizeSeverity(a.severity)).slice(0, 5)
  const latest = overview.data?.week_start_date
  const regionCount = overview.data?.regions_monitored
  const provisional = overview.data?.is_provisional
  const period = latest ? `${fmtMonth(latest)}${provisional ? ', provisional' : ''}` : 'latest month'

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

        {/* Four headline numbers — the whole story at a glance. */}
        <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <KpiCard
            label="System status"
            value={overview.data?.national_status ?? '—'}
            valueClassName="text-[1.75rem]"
            detail={
              overview.data
                ? `${overview.data.critical_regions} critical/severe of ${regionCount ?? '—'} regions · ${period}`
                : period
            }
            icon={Gauge}
            accent={AQUA}
            severity={overview.data?.national_status}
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
            detail={regionCount ? `Mean of ${regionCount} regions · ${period}` : period}
            icon={Activity}
            accent={AQUA}
          />
          <KpiCard
            label="Open alerts"
            value={alertSummary?.open ?? '—'}
            detail={`${alertSummary?.by_status.NEW ?? 0} new · ${alertSummary?.by_status.ESCALATED ?? 0} escalated`}
            icon={Bell}
            accent="bg-warn-soft text-warn"
            onClick={() => (window.location.href = '/water/operator/alerts')}
          />
          <KpiCard
            label="Data as of"
            value={latest ? fmtMonth(latest) : '—'}
            // Text-valued KPI: "December 2026" at the numeric 1.75rem mono
            // size truncates in this card, so step down and allow wrapping
            // rather than ellipsising the month/year.
            valueClassName="text-[1.375rem] whitespace-normal"
            detail={
              <>
                {provisional === false ? 'Complete month' : 'Provisional month'}
                {overview.data?.last_updated_at
                  ? ` · refreshed ${fmtDateTime(overview.data.last_updated_at)}`
                  : ''}
              </>
            }
            icon={CalendarClock}
            accent={AQUA}
          />
        </section>

        {/* Map + top alerts side by side. */}
        <section className="grid gap-6 lg:grid-cols-3">
          <Card className="overflow-hidden lg:col-span-2">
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

          <Card>
            <CardHeader
              title="Top Alerts"
              subtitle="Highest-severity open alerts"
              icon={<AlertTriangle size={18} />}
              accent="bg-warn-soft text-warn"
              action={<Link href="/water/operator/alerts"><Badge tone="amber" className="whitespace-nowrap">Manage →</Badge></Link>}
            />
            <CardBody>
              {alertsQuery.isPending ? (
                <Spinner />
              ) : alertsQuery.isError ? (
                <ErrorState onRetry={() => alertsQuery.refetch()} />
              ) : topAlerts.length ? (
                <div className="space-y-3">
                  {topAlerts.map((a) => (
                    <div key={a.id} className="space-y-2 rounded-xl border border-line bg-canvas p-3">
                      <div className="min-w-0">
                        <p className="truncate text-sm font-medium text-ink">{a.asset_name ? `${a.asset_name} · ` : ''}{a.alert_type}</p>
                        <p className="text-caption text-ink-subtle">
                          {a.created_at ? fmtDate(a.created_at) : '—'}
                        </p>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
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
        </section>
      </div>
    </AppShell>
  )
}
