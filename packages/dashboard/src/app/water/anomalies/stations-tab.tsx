'use client'

import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip as RTooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { ArrowDown, ArrowUp } from 'lucide-react'
import { Card, CardHeader, CardBody } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Spinner, ErrorState, EmptyState } from '@/components/ui/state'
import { waterApi } from '@/features/water/api'
import type { JudgedReading, ReadingMetric, StationDay, UnusualStation } from '@/features/water/types'
import { fmtNumber } from '@/lib/format'
import { REFRESH_INTERVAL } from '@/lib/config'

const DAYS = 180
const DAY_MS = 86_400_000
const LABEL: Record<ReadingMetric, string> = {
  level_ft: 'Water level',
  inflow_cusecs: 'Water in',
  outflow_cusecs: 'Water released',
}
const LINE = 'rgb(var(--brand))'
const FLAG = 'rgb(var(--crit))'
const GRID = 'rgb(var(--chart-grid))'
const AXIS = 'rgb(var(--chart-axis))'

const labelFor = (s: UnusualStation, m: ReadingMetric) => (s.metrics.length === 1 ? 'River flow' : LABEL[m])
const show = (v: number | null, m: ReadingMetric) => (v == null ? '—' : fmtNumber(v, m === 'level_ft' ? 1 : 0))
const unit = (m: ReadingMetric) => (m === 'level_ft' ? 'ft' : 'cusecs')
const isUnusual = (r?: JudgedReading) => r?.status === 'HIGH' || r?.status === 'LOW'
const at = (day: string) => Date.parse(`${day}T00:00:00Z`)
const fmtDay = (day: string | number, year = true) =>
  new Date(typeof day === 'number' ? day : at(day)).toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
    ...(year ? { year: 'numeric' } : {}),
    timeZone: 'UTC',
  })

/** How far outside the usual range, to put the most unusual first. */
function distance(r: JudgedReading): number {
  if (r.value == null || r.low == null || r.high == null || !isUnusual(r)) return 0
  const edge = r.status === 'HIGH' ? r.high : r.low
  return Math.abs(r.value - edge) / Math.max(edge, 1000)
}

function Verdict({ r }: { r: JudgedReading }) {
  if (r.status === 'HIGH')
    return (
      <Badge tone="crit">
        <ArrowUp className="h-3 w-3" aria-hidden /> Higher than usual
      </Badge>
    )
  if (r.status === 'LOW')
    return (
      <Badge tone="warn">
        <ArrowDown className="h-3 w-3" aria-hidden /> Lower than usual
      </Badge>
    )
  if (r.status !== 'USUAL') return <Badge>Not enough days</Badge>
  const inside = r.value! >= r.low! && r.value! <= r.high!
  return <Badge tone="ok">{inside ? 'Usual' : 'Close to usual'}</Badge>
}

const usual = (r: JudgedReading, m: ReadingMetric) =>
  r.low == null || r.high == null ? '—' : r.low === r.high ? show(r.low, m) : `${show(r.low, m)} to ${show(r.high, m)}`

export function StationsTab() {
  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ['unusual-readings', DAYS],
    queryFn: () => waterApi.getUnusualReadings(DAYS),
    refetchInterval: REFRESH_INTERVAL,
    staleTime: 60_000,
  })
  const [picked, setPicked] = useState<{ asset: number; metric: ReadingMetric } | null>(null)

  /** Each station's most telling reading on its latest day, unusual ones first. */
  const rows = useMemo(() => {
    return (data?.stations ?? [])
      .map((station) => {
        const last = station.days[station.days.length - 1]
        const [metric, reading] = (Object.entries(last.readings) as [ReadingMetric, JudgedReading][])
          .filter(([, r]) => r.value != null)
          .sort((a, b) => distance(b[1]) - distance(a[1]))[0] ?? [station.metrics[0], last.readings[station.metrics[0]]!]
        const others = Object.entries(last.readings).filter(([m, r]) => m !== metric && isUnusual(r)).length
        return { station, last, metric, reading, others }
      })
      .sort((a, b) => distance(b.reading) - distance(a.reading))
  }, [data])

  if (isPending) return <Spinner label="Comparing the stations with their last 30 days" />
  if (isError) return <ErrorState onRetry={() => refetch()} />
  if (!rows.length || !data.latest_day)
    return <EmptyState title="No official readings" message="No IRSA or FFD reading is stored for this period." />

  const unusual = rows.filter((r) => isUnusual(r.reading))
  const asset = picked?.asset ?? rows[0].station.asset_id
  const station = data.stations.find((s) => s.asset_id === asset) ?? rows[0].station
  const metric = picked?.metric ?? rows[0].metric
  const past = station.days
    .flatMap((d) =>
      station.metrics.filter((m) => isUnusual(d.readings[m])).map((m) => ({ day: d.day, metric: m, r: d.readings[m]! }))
    )
    .reverse()

  return (
    <div className="space-y-6">
      <section className="rounded-lg border border-line bg-surface p-4 shadow-card">
        <p className="text-caption text-ink-subtle">Latest official report, {fmtDay(data.latest_day)}</p>
        <p className="mt-1 text-h2 font-semibold text-ink">
          {unusual.length === 0
            ? `All ${rows.length} stations are within their usual range`
            : `${unusual.length} of ${rows.length} stations ${unusual.length === 1 ? 'is' : 'are'} unusual`}
        </p>
        <p className="mt-1 max-w-[80ch] text-sm text-ink-muted">
          “Usual” is the lowest to highest reading of the {data.rule.window_days} days before. A flow counts as unusual when
          it is more than {data.rule.flow_margin_pct}% outside that range (and at least{' '}
          {fmtNumber(data.rule.min_flow_margin_cusecs, 0)} cusecs), a level when it is more than {data.rule.level_margin_ft} ft
          outside. If a change lasts, it becomes the new usual.
        </p>
      </section>

      <Card>
        <CardHeader title="Stations" subtitle="One line each: the reading that stands out most. Click a station to see its graph." />
        <CardBody className="overflow-x-auto p-0">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-line text-left text-caption text-ink-subtle">
                <th className="px-4 py-3 font-medium">Station</th>
                <th className="px-4 py-3 font-medium">Reading</th>
                <th className="px-4 py-3 text-right font-medium">Now</th>
                <th className="px-4 py-3 text-right font-medium">Usual, last 30 days</th>
                <th className="px-4 py-3 font-medium">Result</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {rows.map(({ station: s, last, metric: m, reading: r, others }) => (
                <tr
                  key={s.asset_id}
                  onClick={() => setPicked({ asset: s.asset_id, metric: m })}
                  className={`cursor-pointer hover:bg-surface-alt ${s.asset_id === asset ? 'bg-brand-soft' : ''}`}
                >
                  <td className="px-4 py-3">
                    <button type="button" aria-pressed={s.asset_id === asset} className="text-left font-semibold text-brand hover:underline">
                      {s.asset_name}
                    </button>
                    {last.day !== data.latest_day && (
                      <span className="block text-caption text-ink-subtle">Last report {fmtDay(last.day)}</span>
                    )}
                  </td>
                  <td className="px-4 py-3 text-ink">
                    {labelFor(s, m)}
                    {others > 0 && <span className="block text-caption text-ink-subtle">and {others} more unusual</span>}
                  </td>
                  <td className="px-4 py-3 text-right font-semibold tabular-nums text-ink">
                    {show(r.value, m)} {unit(m)}
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums text-ink-muted">{usual(r, m)}</td>
                  <td className="px-4 py-3">
                    <Verdict r={r} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </CardBody>
      </Card>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader
            title={station.asset_name}
            subtitle={`${labelFor(station, metric)} (${unit(metric)}), official reports`}
            action={
              station.metrics.length > 1 ? (
                <div className="flex flex-wrap rounded-lg border border-line p-0.5">
                  {station.metrics.map((m) => (
                    <button
                      key={m}
                      type="button"
                      aria-pressed={m === metric}
                      onClick={() => setPicked({ asset, metric: m })}
                      className={`rounded-md px-2.5 py-1 text-caption font-medium ${
                        m === metric ? 'bg-brand-soft text-brand' : 'text-ink-muted hover:text-ink'
                      }`}
                    >
                      {LABEL[m]}
                    </button>
                  ))}
                </div>
              ) : undefined
            }
          />
          <CardBody>
            <RangeChart days={station.days} metric={metric} />
          </CardBody>
        </Card>

        <Card className="self-start">
          <CardHeader title="Unusual days here" subtitle={past.length ? `${past.length} since ${fmtDay(station.days[0].day)}` : undefined} />
          <CardBody className="p-0">
            {past.length === 0 ? (
              <p className="p-4 text-sm text-ink-muted">No unusual day in this period.</p>
            ) : (
              <ul className="max-h-80 divide-y divide-line overflow-y-auto" tabIndex={0} aria-label="Unusual days">
                {past.map(({ day, metric: m, r }) => (
                  <li key={day + m} className="px-4 py-2.5 text-sm">
                    <p className="flex justify-between gap-3">
                      <span className="font-medium text-ink">{fmtDay(day)}</span>
                      <span className={`tabular-nums ${r.status === 'HIGH' ? 'text-crit' : 'text-warn'}`}>
                        {show(r.value, m)} {unit(m)}
                      </span>
                    </p>
                    <p className="text-caption text-ink-subtle">
                      {labelFor(station, m)}, {r.status === 'HIGH' ? 'higher' : 'lower'} than the usual {usual(r, m)}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </CardBody>
        </Card>
      </div>
    </div>
  )
}

interface ChartRow {
  t: number
  value: number | null
  range: [number, number] | null
  r: JudgedReading | null
}

/** The reading as a line over a band of what was usual that day. Days without a report stay empty. */
function RangeChart({ days, metric }: { days: StationDay[]; metric: ReadingMetric }) {
  const rows = useMemo(() => {
    const out: ChartRow[] = []
    for (const d of days) {
      const t = at(d.day)
      const prev = out[out.length - 1]
      if (prev && t - prev.t > 4 * DAY_MS) out.push({ t: prev.t + DAY_MS, value: null, range: null, r: null })
      const r = d.readings[metric] ?? null
      out.push({ t, value: r?.value ?? null, range: r?.low != null && r.high != null ? [r.low, r.high] : null, r })
    }
    return out
  }, [days, metric])

  if (!rows.some((r) => r.value != null)) return <EmptyState title="No readings" message="The reports do not give this figure." />

  return (
    <>
      <div className="h-72">
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={rows} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
            <CartesianGrid stroke={GRID} vertical={false} />
            <XAxis
              dataKey="t"
              type="number"
              scale="time"
              domain={['dataMin', 'dataMax']}
              tickFormatter={(t) => fmtDay(t, false)}
              tick={{ fontSize: 12, fill: AXIS }}
              minTickGap={40}
            />
            <YAxis
              domain={metric === 'level_ft' ? ['auto', 'auto'] : [0, 'auto']}
              tickFormatter={(v) => fmtNumber(v, 0)}
              tick={{ fontSize: 12, fill: AXIS }}
              width={64}
            />
            <RTooltip
              content={({ payload }) => {
                const row = payload?.[0]?.payload as ChartRow | undefined
                if (!row?.r) return null
                return (
                  <div className="rounded-lg border border-line bg-surface px-3 py-2 text-caption text-ink-muted shadow-card">
                    <p className="font-medium text-ink">{fmtDay(row.t)}</p>
                    <p className="tabular-nums text-ink">
                      {show(row.value, metric)} {unit(metric)}
                    </p>
                    <p className="tabular-nums">Usual: {usual(row.r, metric)}</p>
                    {isUnusual(row.r) && <p className="text-crit">{row.r.status === 'HIGH' ? 'Higher' : 'Lower'} than usual</p>}
                  </div>
                )
              }}
            />
            <Area dataKey="range" type="stepAfter" stroke="none" fill={LINE} fillOpacity={0.14} isAnimationActive={false} activeDot={false} />
            <Line
              dataKey="value"
              type="linear"
              stroke={LINE}
              strokeWidth={2}
              isAnimationActive={false}
              dot={({ cx, cy, payload, index }: any) =>
                isUnusual(payload.r) && cy != null ? (
                  <circle key={index} cx={cx} cy={cy} r={4.5} fill={FLAG} stroke="rgb(var(--surface))" strokeWidth={2} />
                ) : (
                  <g key={index} />
                )
              }
            />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-caption text-ink-muted">
        <span><span className="mr-1.5 inline-block h-0.5 w-4 bg-brand align-middle" />Reading</span>
        <span><span className="mr-1.5 inline-block h-3 w-4 bg-brand/15 align-middle" />Usual range that day</span>
        <span><span className="mr-1.5 inline-block h-2.5 w-2.5 rounded-full bg-crit align-middle" />Unusual</span>
        <span>A gap means no report</span>
      </div>
    </>
  )
}
