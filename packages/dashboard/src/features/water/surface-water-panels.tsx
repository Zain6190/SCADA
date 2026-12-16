'use client'

import { useMemo } from 'react'
import {
  Area,
  AreaChart,
  CartesianGrid,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip as RTooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { Database, Droplets, Gauge, Info, MapPin, TrendingDown, TrendingUp } from 'lucide-react'
import { Badge, SeverityBadge } from '@/components/ui/badge'
import { Card, CardBody, CardHeader } from '@/components/ui/card'
import { fmtDate, fmtNumber, fmtPct } from '@/lib/format'
import { SEVERITY_STYLES, type SeverityLevel } from '@/lib/severity'
import type {
  SurfaceWaterCoverage,
  SurfaceWaterPartialWeek,
  SurfaceWaterPoint,
  SurfaceWaterRegionRow,
  SurfaceWaterWaiContext,
} from '@/features/water/types'

const AXIS = 'rgb(var(--chart-axis))'
const GRID = 'rgb(var(--chart-grid))'
const TOOLTIP_STYLE = {
  contentStyle: {
    background: 'rgb(var(--chart-tooltip-bg))',
    border: '1px solid rgb(var(--chart-tooltip-border))',
    borderRadius: 8,
    fontSize: 12,
    color: 'rgb(var(--chart-tooltip-fg))',
  },
  labelStyle: { color: 'rgb(var(--chart-tooltip-fg))' },
}

function shortDate(value: string): string {
  return new Date(`${value}T00:00:00Z`).toLocaleDateString('en-GB', {
    day: '2-digit',
    month: 'short',
  })
}

function compactArea(value: number): string {
  if (Math.abs(value) >= 1000) return `${Math.round(value / 1000)}k`
  return fmtNumber(value, 0)
}

function changeTone(value?: number | null): string {
  if (value == null) return 'text-ink-subtle'
  return value < 0 ? 'text-crit' : 'text-ok'
}

function Change({ value, className = '' }: { value?: number | null; className?: string }) {
  if (value == null) return <span className="text-ink-subtle">-</span>
  const Icon = value < 0 ? TrendingDown : TrendingUp
  return (
    <span className={`inline-flex items-center justify-end gap-1 font-mono tabular-nums ${changeTone(value)} ${className}`}>
      <Icon className="h-3.5 w-3.5" />
      {fmtPct(value)}
    </span>
  )
}

function gaps(series: SurfaceWaterPoint[]): string[] {
  const result: string[] = []
  for (let i = 1; i < series.length; i += 1) {
    const prev = new Date(`${series[i - 1].week_start_date}T00:00:00Z`).getTime()
    const cur = new Date(`${series[i].week_start_date}T00:00:00Z`).getTime()
    if (cur - prev > 8 * 24 * 60 * 60 * 1000) {
      result.push(`${fmtDate(series[i - 1].week_start_date)} to ${fmtDate(series[i].week_start_date)}`)
    }
  }
  return result
}

export function SurfaceWaterTrendCard({
  series,
  latestWeek,
  previousWeek,
  partialWeek,
}: {
  series: SurfaceWaterPoint[]
  latestWeek?: string | null
  previousWeek?: string | null
  partialWeek?: SurfaceWaterPartialWeek | null
}) {
  const data = useMemo(
    () =>
      series.map((point) => ({
        week: point.week_start_date,
        area: point.water_area_km2,
        change: point.change_pct,
        cloud: point.avg_cloud_pct,
      })),
    [series],
  )
  const missing = gaps(series)

  return (
    <Card>
      <CardHeader
        title="National surface-water extent"
        subtitle="Province-only aggregate, weekly satellite observation"
        icon={<Droplets className="h-4.5 w-4.5" />}
        action={<Badge tone="brand">{series.length} weeks</Badge>}
      />
      <CardBody className="space-y-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <div>
            <p className="text-micro font-semibold uppercase text-ink-subtle">Latest reading</p>
            <p className="mt-1 text-sm text-ink-muted">
              {fmtDate(latestWeek)}
              {previousWeek ? ` · prior ${fmtDate(previousWeek)}` : ''}
            </p>
          </div>
          <div className="flex items-center gap-2 text-caption text-ink-subtle">
            <span className="h-2 w-2 rounded-full bg-brand" aria-hidden />
            Surface water
          </div>
        </div>

        <div className="h-[270px] w-full">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
              <defs>
                <linearGradient id="surface-water-fill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="#24675C" stopOpacity={0.32} />
                  <stop offset="95%" stopColor="#24675C" stopOpacity={0.02} />
                </linearGradient>
              </defs>
              <CartesianGrid strokeDasharray="3 3" stroke={GRID} vertical={false} />
              <XAxis
                dataKey="week"
                tick={{ fontSize: 12, fill: AXIS }}
                tickFormatter={shortDate}
                tickLine={false}
                axisLine={{ stroke: GRID }}
                minTickGap={24}
              />
              <YAxis
                tick={{ fontSize: 12, fill: AXIS }}
                tickFormatter={compactArea}
                tickLine={false}
                axisLine={false}
                width={44}
              />
              <RTooltip
                {...TOOLTIP_STYLE}
                labelFormatter={(label) => `Week of ${fmtDate(String(label))}`}
                formatter={(value, name) => [
                  name === 'area' ? `${fmtNumber(Number(value))} km²` : `${fmtNumber(Number(value))}%`,
                  name === 'area' ? 'Surface water' : 'Week change',
                ]}
              />
              {latestWeek && (
                <ReferenceLine
                  x={latestWeek}
                  stroke="rgb(var(--brand))"
                  strokeDasharray="4 4"
                  strokeOpacity={0.55}
                />
              )}
              {partialWeek && (
                <ReferenceLine
                  x={partialWeek.week_start_date}
                  stroke="rgb(var(--warn))"
                  strokeDasharray="3 3"
                  strokeOpacity={0.7}
                />
              )}
              <Area
                type="monotone"
                dataKey="area"
                stroke="#24675C"
                strokeWidth={2}
                fill="url(#surface-water-fill)"
                dot={false}
                activeDot={{ r: 4, fill: '#24675C', stroke: 'rgb(var(--surface))', strokeWidth: 2 }}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-3 text-caption text-ink-subtle">
          <span>
            {series.length} snapshots · {fmtDate(series[0]?.week_start_date)} to {fmtDate(series[series.length - 1]?.week_start_date)}
          </span>
          <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
            {partialWeek && (
              <span className="text-warn">
                Partial {fmtDate(partialWeek.week_start_date)}: {partialWeek.observed_days}/{partialWeek.total_days} days
              </span>
            )}
            {missing.length > 0 ? (
              <span className="text-warn">Gap: {missing.join(' · ')}</span>
            ) : (
              <span className="text-ok">Continuous weekly coverage</span>
            )}
          </span>
        </div>
      </CardBody>
    </Card>
  )
}

const WAI_SEGMENTS: Array<{ key: keyof SurfaceWaterWaiContext; level: SeverityLevel; label: string }> = [
  { key: 'critical', level: 'Critical', label: 'Critical' },
  { key: 'severe', level: 'Severe', label: 'Severe' },
  { key: 'stressed', level: 'Stressed', label: 'Stressed' },
  { key: 'moderate', level: 'Moderate', label: 'Moderate' },
  { key: 'normal', level: 'Normal', label: 'Normal' },
]

export function WaiDroughtContextCard({ context }: { context: SurfaceWaterWaiContext }) {
  const segments = WAI_SEGMENTS.map((segment) => ({
    ...segment,
    count: Number(context[segment.key] ?? 0),
  }))
  const total = segments.reduce((sum, segment) => sum + segment.count, 0)

  return (
    <Card>
      <CardHeader
        title="Drought context"
        subtitle="Water Availability Index, latest classified week"
        icon={<Gauge className="h-4.5 w-4.5" />}
        action={<Badge tone="neutral">WAI</Badge>}
      />
      <CardBody className="space-y-5">
        <div className="flex items-end justify-between gap-3">
          <div>
            <p className="text-micro font-semibold uppercase text-ink-subtle">Mean WAI</p>
            <div className="mt-1 flex items-baseline gap-1.5">
              <span className="font-mono text-[2.5rem] font-semibold leading-none tracking-[-0.04em] text-ink tabular-nums">
                {context.avg_wai == null ? '-' : fmtNumber(context.avg_wai)}
              </span>
              <span className="text-sm text-ink-subtle">/ 100</span>
            </div>
            <p className="mt-1.5 text-caption text-ink-subtle">
              {context.regions} classified regions · {fmtDate(context.week_start_date)}
            </p>
          </div>
          <div className="text-right">
            <p className="font-mono text-2xl font-semibold text-ink tabular-nums">{total}</p>
            <p className="text-caption text-ink-subtle">regions</p>
          </div>
        </div>

        <div>
          <div className="flex h-3 overflow-hidden rounded-full bg-surface-sunken">
            {segments.map((segment) =>
              segment.count > 0 ? (
                <div
                  key={segment.key}
                  style={{
                    width: `${(segment.count / Math.max(total, 1)) * 100}%`,
                    background: SEVERITY_STYLES[segment.level].fill,
                  }}
                  title={`${segment.label}: ${segment.count}`}
                />
              ) : null,
            )}
          </div>
          <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2">
            {segments.map((segment) => (
              <div key={segment.key} className="flex items-center justify-between gap-2 text-caption">
                <span className="flex items-center gap-1.5 text-ink-muted">
                  <span
                    className="h-1.5 w-1.5 rounded-full"
                    style={{ background: SEVERITY_STYLES[segment.level].fill }}
                    aria-hidden
                  />
                  {segment.label}
                </span>
                <span className="font-mono font-semibold text-ink tabular-nums">{segment.count}</span>
              </div>
            ))}
          </div>
        </div>

        <div className="rounded border border-line bg-surface-alt/60 px-3 py-2.5 text-caption leading-5 text-ink-muted">
          <span className="font-semibold text-ink">How to read this:</span> WAI classifies
          water availability for the latest indicator week. Surface-water extent above is the
          physical observation; WAI is the drought context.
        </div>

        <div className="space-y-1 border-t border-line pt-3 text-caption text-ink-subtle">
          <p className="truncate">{context.source_version ?? 'Source version unavailable'}</p>
          <p className="truncate">{context.model_version ?? 'Model version unavailable'}</p>
        </div>
      </CardBody>
    </Card>
  )
}

export function ProvinceRankingCard({
  provinces,
  total,
  week,
}: {
  provinces: SurfaceWaterRegionRow[]
  total?: number | null
  week?: string | null
}) {
  const maxArea = Math.max(...provinces.map((row) => row.water_area_km2 ?? 0), 1)

  return (
    <Card>
      <CardHeader
        title="Province breakdown"
        subtitle={`${provinces.length} province rows · ${fmtDate(week)}`}
        icon={<MapPin className="h-4.5 w-4.5" />}
        action={<Badge tone="brand">{fmtNumber(total)} km²</Badge>}
      />
      <div className="flex items-center justify-between gap-3 border-b border-line px-4 py-2 text-[10px] font-semibold uppercase tracking-[0.08em] text-ink-subtle">
        <span>Province</span>
        <span className="flex items-center gap-6">
          <span>Area km²</span>
          <span className="w-[4.5rem] text-right">WoW</span>
        </span>
      </div>
      <div className="divide-y divide-line">
        {provinces.map((row, index) => (
          <div key={row.region_id} className="px-4 py-3">
            <div className="flex items-start justify-between gap-3">
              <div className="flex min-w-0 items-start gap-2.5">
                <span className="mt-0.5 font-mono text-caption font-semibold text-ink-subtle tabular-nums">
                  {String(index + 1).padStart(2, '0')}
                </span>
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="truncate text-sm font-semibold text-ink">{row.region_name}</p>
                    {row.severity && <SeverityBadge severity={row.severity} className="px-2 py-0.5" />}
                  </div>
                  <p className="mt-0.5 text-caption text-ink-subtle">
                    {row.water_area_km2 == null
                      ? 'Area unavailable'
                      : `${fmtNumber(((row.water_area_km2 ?? 0) / Math.max(total ?? 0, 1)) * 100)}% of national`}
                    {row.wai_score != null ? ` · WAI ${fmtNumber(row.wai_score)}` : ''}
                  </p>
                </div>
              </div>
              <div className="flex shrink-0 items-start gap-6">
                <span className="w-[5.5rem] text-right font-mono text-sm font-semibold text-ink tabular-nums">
                  {fmtNumber(row.water_area_km2)}
                </span>
                <span className="w-[4.5rem] text-right text-caption">
                  <Change value={row.change_pct} />
                </span>
              </div>
            </div>
            <div className="mt-2 h-1 overflow-hidden rounded-full bg-surface-sunken">
              <div
                className="h-full rounded-full bg-brand"
                style={{ width: `${Math.max(((row.water_area_km2 ?? 0) / maxArea) * 100, 1)}%` }}
              />
            </div>
          </div>
        ))}
      </div>
    </Card>
  )
}

export function DistrictTable({ districts }: { districts: SurfaceWaterRegionRow[] }) {
  return (
    <Card>
      <CardHeader
        title="District detail"
        subtitle="Comparison rows only; excluded from the national total"
        icon={<MapPin className="h-4.5 w-4.5" />}
        action={<Badge tone="neutral">{districts.length} districts</Badge>}
      />
      <div className="max-h-[430px] overflow-auto">
        <table className="w-full min-w-[540px] border-collapse text-sm">
          <thead className="sticky top-0 z-10 bg-surface-alt text-[10px] font-semibold uppercase tracking-[0.08em] text-ink-subtle">
            <tr>
              <th className="px-4 py-2.5 text-left">District</th>
              <th className="px-3 py-2.5 text-left">Province</th>
              <th className="px-3 py-2.5 text-right">Area km²</th>
              <th className="px-3 py-2.5 text-right">WoW</th>
              <th className="px-4 py-2.5 text-right">WAI</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {districts.map((row) => (
              <tr key={row.region_id} className="hover:bg-surface-alt/55">
                <td className="px-4 py-2.5 font-medium text-ink">{row.region_name}</td>
                <td className="px-3 py-2.5 text-caption text-ink-subtle">{row.parent_region_name ?? '-'}</td>
                <td className="px-3 py-2.5 text-right font-mono text-ink tabular-nums">
                  {fmtNumber(row.water_area_km2)}
                </td>
                <td className="px-3 py-2.5 text-right text-caption">
                  <Change value={row.change_pct} />
                </td>
                <td className="px-4 py-2.5 text-right">
                  <div className="flex items-center justify-end gap-2">
                    <span className="font-mono text-ink tabular-nums">{fmtNumber(row.wai_score)}</span>
                    {row.severity && <SeverityBadge severity={row.severity} showDot={false} className="px-2 py-0.5" />}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  )
}

export function CoverageNotesCard({
  coverage,
  context,
  series,
}: {
  coverage: SurfaceWaterCoverage
  context: SurfaceWaterWaiContext
  series: SurfaceWaterPoint[]
}) {
  const missing = gaps(series)
  const stats = [
    { label: 'Rows', value: coverage.surface_rows },
    { label: 'Regions', value: coverage.surface_regions },
    { label: 'Weeks', value: coverage.weeks },
    { label: 'Provinces', value: coverage.province_count },
    { label: 'Districts', value: coverage.district_count },
  ]

  return (
    <Card>
      <CardHeader
        title="Coverage & provenance"
        subtitle="What this view includes, and what it does not"
        icon={<Database className="h-4.5 w-4.5" />}
        action={
          <Badge tone={coverage.is_partial_week ? 'warn' : coverage.data_status === 'processed' ? 'ok' : 'warn'}>
            {coverage.is_partial_week ? 'partial current week' : coverage.data_status ?? 'unknown'}
          </Badge>
        }
      />
      <CardBody className="space-y-4">
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          {stats.map((stat) => (
            <div key={stat.label} className="rounded border border-line bg-surface-alt/50 px-3 py-2.5">
              <p className="text-[10px] font-semibold uppercase tracking-[0.08em] text-ink-subtle">{stat.label}</p>
              <p className="mt-1 font-mono text-xl font-semibold text-ink tabular-nums">{stat.value}</p>
            </div>
          ))}
        </div>

        <div className="grid gap-2 text-caption leading-5 text-ink-muted md:grid-cols-3">
          <div className="flex gap-2 rounded border border-line px-3 py-2.5">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-brand" />
            <p>
              <span className="font-semibold text-ink">National total:</span> province rows only.
              District rows are not added again.
            </p>
          </div>
          <div className="flex gap-2 rounded border border-line px-3 py-2.5">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn" />
            <p>
              <span className="font-semibold text-ink">SPI deferred:</span> partial coverage
              (7 of 21 regions) is not used as a headline drought signal.
            </p>
          </div>
          <div className="flex gap-2 rounded border border-line px-3 py-2.5">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-subtle" />
            <p>
              <span className="font-semibold text-ink">Window:</span>{' '}
              {fmtDate(coverage.first_week)} to {fmtDate(coverage.last_week)}
              {coverage.is_partial_week && coverage.last_complete_week
                ? `; latest complete ${fmtDate(coverage.last_complete_week)} is used for the headline.`
                : missing.length > 0
                  ? `; missing ${missing[0]}.`
                  : '.'}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-3 text-caption text-ink-subtle">
          <span className="truncate">{coverage.source_version ?? 'Surface source unavailable'}</span>
          <span className="truncate">{context.source_version ?? 'WAI source unavailable'} · {context.model_version ?? 'model unavailable'}</span>
        </div>
      </CardBody>
    </Card>
  )
}
