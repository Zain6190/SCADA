'use client'

import { Activity, Droplets, Info, MapPin, Waves } from 'lucide-react'
import { AppShell } from '@/components/shell/app-shell'
import { PageHeader } from '@/components/ui/page-header'
import { Badge } from '@/components/ui/badge'
import { KpiCard } from '@/components/ui/kpi'
import { EmptyState, ErrorState, Spinner } from '@/components/ui/state'
import { useSurfaceWater } from '@/features/water/hooks'
import {
  CoverageNotesCard,
  DistrictTable,
  ProvinceRankingCard,
  SurfaceWaterTrendCard,
  WaiDroughtContextCard,
} from '@/features/water/surface-water-panels'
import { fmtDate, fmtNumber, fmtPct } from '@/lib/format'

const AQUA = 'bg-brand-soft text-brand'
const DRY = 'bg-warn-soft text-warn'

export default function SurfaceWaterPage() {
  const query = useSurfaceWater()
  const data = query.data

  const previousArea =
    data?.provinces.reduce((sum, row) => sum + (row.prev_water_area_km2 ?? 0), 0) ?? null
  const area = data?.surface_water_area_km2
  const change = data?.surface_water_change_pct
  const partial = data?.partial_week
  const empty = !query.isLoading && !query.isError && (!data || data.coverage.surface_rows === 0)

  return (
    <AppShell>
      <div className="space-y-6">
        <PageHeader
          title="Surface Water & Drought"
          sources={['surface_water', 'wai']}
          description="Weekly satellite surface-water extent for Pakistan, paired with the latest WAI drought context. The national extent uses province rows only."
          badge={<Badge tone="brand">WAI context</Badge>}
          icon={<Waves className="h-6 w-6" />}
          action={<Badge tone="neutral">Sentinel-2 · weekly</Badge>}
        />

        {query.isLoading && <Spinner label="Loading surface-water observations" />}

        {query.isError && (
          <ErrorState
            title="Surface-water data unavailable"
            message={query.error instanceof Error ? query.error.message : 'The endpoint did not return a reading.'}
            onRetry={() => query.refetch()}
          />
        )}

        {empty && (
          <EmptyState
            title="No surface-water snapshots yet"
            message="The weekly table is empty. Run the harmonized surface-water ingest, then reload this view."
          />
        )}

        {data && data.coverage.surface_rows > 0 && (
          <>
            <section className="space-y-2.5">
              <h2 className="text-micro font-semibold uppercase text-ink-subtle">
                {partial ? 'Latest complete reading' : 'Latest reading'}
              </h2>
              {partial && (
                <div className="flex gap-2 rounded border border-warn/40 bg-warn-soft/40 px-3 py-2.5 text-caption leading-5 text-ink-muted">
                  <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn" />
                  <p>
                    <span className="font-semibold text-ink">Current week is partial.</span>{' '}
                    {fmtDate(partial.week_start_date)} has {partial.observed_days} of{' '}
                    {partial.total_days} days of imagery ({fmtNumber(partial.water_area_km2)} km²).
                    It is excluded from the headline and week-over-week comparison, which use the
                    latest complete week ending {fmtDate(data.latest_week)}.
                  </p>
                </div>
              )}
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                <KpiCard
                  label="Surface-water extent"
                  value={
                    <>
                      {fmtNumber(area)}
                      <span className="text-sm text-ink-subtle"> km²</span>
                    </>
                  }
                  detail={
                    data.previous_week
                      ? `vs ${fmtNumber(previousArea)} km² on ${fmtDate(data.previous_week)}`
                      : 'No prior week in the table'
                  }
                  icon={Droplets}
                  accent={AQUA}
                  trend={
                    change == null
                      ? undefined
                      : { value: `${fmtPct(change)} week over week`, positive: change >= 0 }
                  }
                />
                <KpiCard
                  label="Prior observed extent"
                  value={
                    <>
                      {fmtNumber(previousArea)}
                      <span className="text-sm text-ink-subtle"> km²</span>
                    </>
                  }
                  detail="Province-only baseline used for the weekly change"
                  icon={Waves}
                  accent="bg-surface-alt text-ink-muted"
                />
                <KpiCard
                  label="Mean WAI"
                  value={
                    <>
                      {fmtNumber(data.wai_context.avg_wai)}
                      <span className="text-sm text-ink-subtle"> / 100</span>
                    </>
                  }
                  detail={`${data.wai_context.regions} regions · WAI week ${fmtDate(data.wai_context.week_start_date)}`}
                  icon={Activity}
                  accent={DRY}
                />
                <KpiCard
                  label="Regions covered"
                  value={data.coverage.surface_regions}
                  detail={`${data.coverage.province_count} provinces · ${data.coverage.district_count} districts · ${data.coverage.weeks} weeks`}
                  icon={MapPin}
                  accent={AQUA}
                />
              </div>
            </section>

            <div className="grid gap-4 xl:grid-cols-[minmax(0,1.55fr)_minmax(320px,1fr)]">
              <SurfaceWaterTrendCard
                series={data.series}
                latestWeek={data.latest_week}
                previousWeek={data.previous_week}
                partialWeek={partial}
              />
              <WaiDroughtContextCard context={data.wai_context} />
            </div>

            <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)]">
              <ProvinceRankingCard
                provinces={data.provinces}
                total={data.surface_water_area_km2}
                week={data.latest_week}
              />
              <DistrictTable districts={data.districts} />
            </div>

            <CoverageNotesCard coverage={data.coverage} context={data.wai_context} series={data.series} />
          </>
        )}
      </div>
    </AppShell>
  )
}
