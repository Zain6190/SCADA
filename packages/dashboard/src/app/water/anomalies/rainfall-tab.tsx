'use client'

import { useMemo } from 'react'
import Link from 'next/link'
import { Card, CardHeader, CardBody } from '@/components/ui/card'
import { Spinner, ErrorState, EmptyState } from '@/components/ui/state'
import { useWaterIndicators, useWaterRegions } from '@/features/water/hooks'
import { fmtNumber } from '@/lib/format'

const DEFICIT = -30 // the rainfall_deficit_pct alert threshold

const month = (iso: string) =>
  new Date(`${iso}T00:00:00Z`).toLocaleDateString('en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' })

function words(v: number): string {
  if (v <= -99.5) return 'No rain recorded'
  if (Math.abs(v) < 0.5) return 'As usual'
  return `${fmtNumber(Math.abs(v), 0)}% ${v < 0 ? 'less' : 'more'} than normal`
}

export function RainfallTab() {
  const indicators = useWaterIndicators({ limit: 500 })
  const regions = useWaterRegions()

  const latest = useMemo(
    () => (indicators.data ?? []).reduce((max, i) => (i.weekStart > max ? i.weekStart : max), ''),
    [indicators.data]
  )
  const rows = useMemo(() => {
    const names = new Map((regions.data ?? []).map((r) => [r.id, r.name]))
    return (indicators.data ?? [])
      .filter((i) => i.weekStart === latest && i.rainfallAnomaly != null)
      .map((i) => ({ id: i.regionId, name: names.get(i.regionId) ?? `Region ${i.regionId}`, value: i.rainfallAnomaly as number }))
      .sort((a, b) => a.value - b.value)
  }, [indicators.data, regions.data, latest])

  if (indicators.isPending || regions.isPending) return <Spinner label="Loading rainfall" />
  if (indicators.isError || regions.isError)
    return <ErrorState onRetry={() => { indicators.refetch(); regions.refetch() }} />
  if (!rows.length) return <EmptyState title="No rainfall data" message="No region has a rainfall figure for this month yet." />

  const dry = rows.filter((r) => r.value <= DEFICIT).length
  const running = latest.slice(0, 7) === new Date().toISOString().slice(0, 7)
  const scale = Math.max(100, ...rows.map((r) => Math.abs(r.value)))

  return (
    <div className="space-y-6">
      <section className="rounded-lg border border-line bg-surface p-4 shadow-card">
        <p className="text-caption text-ink-subtle">{month(latest)}{running ? ', month not finished' : ''}</p>
        <p className="mt-1 text-h2 font-semibold text-ink">
          {dry === 0 ? 'No region is short of rain' : `${dry} of ${rows.length} regions ${dry === 1 ? 'is' : 'are'} short of rain`}
        </p>
        <p className="mt-1 max-w-[80ch] text-sm text-ink-muted">
          Satellite rainfall (CHIRPS) against each region’s own normal. “Short of rain” means at least {Math.abs(DEFICIT)}% less
          than normal.{running ? ' These figures can still change until the month ends.' : ''}
        </p>
      </section>
      <Card>
        <CardHeader
          title="Rainfall against normal"
          subtitle="Driest first. The line in the middle is normal: bars to the left are drier, to the right wetter."
          action={<Link href="/water/stress-alerts" className="text-sm font-medium text-brand hover:underline">Stress alerts</Link>}
        />
        <CardBody className="p-0">
          <ul className="divide-y divide-line">
            {rows.map((r) => {
              const width = `${(Math.abs(r.value) / scale) * 50}%`
              const short = r.value <= DEFICIT
              return (
                <li key={r.id} className="grid grid-cols-2 items-center gap-x-4 gap-y-1 px-4 py-2.5 text-sm sm:grid-cols-[11rem_1fr_13rem]">
                  <Link href={`/water/regions/${r.id}`} className="font-medium text-ink hover:text-brand hover:underline">{r.name}</Link>
                  <span aria-hidden className="relative order-last col-span-2 h-3 sm:order-none sm:col-span-1">
                    <span className="absolute inset-y-[-4px] left-1/2 w-px bg-line-strong" />
                    <span
                      className={`absolute inset-y-0 ${short ? 'bg-warn' : 'bg-brand/60'} ${r.value < 0 ? 'rounded-l' : 'rounded-r'}`}
                      style={r.value < 0 ? { right: '50%', width } : { left: '50%', width }}
                    />
                  </span>
                  <span className={`text-right tabular-nums ${short ? 'font-semibold text-warn' : 'text-ink-muted'}`}>{words(r.value)}</span>
                </li>
              )
            })}
          </ul>
        </CardBody>
      </Card>
    </div>
  )
}
