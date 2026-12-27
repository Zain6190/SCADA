'use client'
// Predicted vs actual: every stored forecast beside the official reading of its
// target day, and beside "no change" (persistence), the forecast to beat.

import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { BarChart3, ClipboardCheck } from 'lucide-react'
import {
  CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'
import { Badge, type BadgeTone } from '@/components/ui/badge'
import { Card, CardBody, CardHeader } from '@/components/ui/card'
import { EmptyState, ErrorState, Spinner } from '@/components/ui/state'
import { waterApi } from '@/features/water/api'
import type { ForecastSeries, VerificationSummary, VerifiedForecast } from '@/features/water/types'
import { fmtDate, fmtNumber } from '@/lib/format'

const HORIZONS = [3, 7, 14]
const DAY_MS = 86_400_000
const COLOR = { actual: '#1D6FB8', predicted: '#C2570C' }

const SERIES: Record<ForecastSeries, { label: string; note: string }> = {
  dashboard: {
    label: 'Shown on the dashboard',
    note: 'The forecast shown to users, stored once a day in a record that cannot be edited.',
  },
  xgboost: {
    label: 'XGBoost log',
    note: 'First XGBoost run of each day since September. For barrages this model learned GloFAS river discharge, while the actual is the IRSA flow.',
  },
}

const VERDICT: Record<VerificationSummary['verdict'], { label: string; tone: BadgeTone }> = {
  BETTER: { label: 'Better than no change', tone: 'ok' },
  SAME: { label: 'Same as no change', tone: 'neutral' },
  WORSE: { label: 'Worse than no change', tone: 'crit' },
  TOO_FEW: { label: 'Too few to judge', tone: 'neutral' },
}

const STATUS: Record<VerifiedForecast['status'], string> = {
  SCORED: 'Checked',
  PENDING: 'Target day not reached',
  AWAITING_READING: 'No official reading for that day',
}

const METHOD: Record<string, string> = {
  persistence: 'No change',
  physics_routing: 'Upstream routing',
  xgboost: 'XGBoost',
}

const cusecs = (v: number | null) => (v == null ? '—' : fmtNumber(v, 0))
const selectClass = 'rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-sm text-ink'

export default function VerificationTab() {
  const [series, setSeries] = useState<ForecastSeries>('dashboard')
  const [horizon, setHorizon] = useState(3)
  const [picked, setPicked] = useState<number | null>(null)
  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ['v2-verification', series],
    queryFn: () => waterApi.getVerification(series),
    staleTime: 5 * 60_000,
  })

  const summary = (data?.summary ?? []).filter((s) => s.horizon === horizon)
  const assetId = picked ?? summary[0]?.asset_id
  const asset = summary.find((s) => s.asset_id === assetId)
  const forecasts = (data?.forecasts ?? []).filter((f) => f.horizon === horizon && f.asset_id === assetId)
  const total = (key: 'scored' | 'pending' | 'awaiting') => summary.reduce((n, s) => n + s[key], 0)
  const firstDue = (data?.forecasts ?? [])
    .filter((f) => f.horizon === horizon && f.status !== 'SCORED')
    .map((f) => f.target_date)
    .sort()[0]

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <select aria-label="Forecast series" className={selectClass} value={series}
          onChange={(e) => setSeries(e.target.value as ForecastSeries)}>
          {Object.entries(SERIES).map(([key, s]) => <option key={key} value={key}>{s.label}</option>)}
        </select>
        <select aria-label="Days ahead" className={selectClass} value={horizon}
          onChange={(e) => setHorizon(Number(e.target.value))}>
          {HORIZONS.map((h) => <option key={h} value={h}>{h} days ahead</option>)}
        </select>
        {asset && (
          <select aria-label="Asset" className={selectClass} value={assetId}
            onChange={(e) => setPicked(Number(e.target.value))}>
            {summary.map((s) => <option key={s.asset_id} value={s.asset_id}>{s.asset_name}</option>)}
          </select>
        )}
      </div>
      <p className="text-sm text-ink-muted">{SERIES[series].note}</p>

      {isPending ? <Spinner label="Loading forecasts" />
        : isError ? <ErrorState onRetry={() => refetch()} />
        : !asset ? (
          <EmptyState title="No forecast stored yet"
            message="The scheduler stores the first forecasts on its next run. Results appear once the target day has passed." />
        ) : (
          <>
            <Card>
              <CardHeader
                title="Forecast error by asset"
                subtitle={`${total('scored')} checked · ${total('pending')} target day not reached · ${total('awaiting')} without an official reading`}
                icon={<ClipboardCheck className="h-5 w-5" />}
              />
              <CardBody>
                {total('scored') === 0 && firstDue && (
                  <p className="mb-3 text-sm text-ink-muted">
                    Nothing to check yet. The first target day is {fmtDate(firstDue)}.
                  </p>
                )}
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="border-b border-line text-left text-ink-subtle">
                        <th className="py-2 pr-4 font-medium">Asset</th>
                        <th className="py-2 pr-4 text-right font-medium">Checked</th>
                        <th className="py-2 pr-4 text-right font-medium">Average error (cusecs)</th>
                        <th className="py-2 pr-4 text-right font-medium">Error of &ldquo;no change&rdquo;</th>
                        <th className="py-2 font-medium">Result</th>
                      </tr>
                    </thead>
                    <tbody>
                      {summary.map((s) => (
                        <tr key={s.asset_id} className="border-b border-line last:border-0">
                          <td className="py-2 pr-4 text-ink">{s.asset_name}</td>
                          <td className="py-2 pr-4 text-right font-mono tabular-nums">{s.scored}</td>
                          <td className="py-2 pr-4 text-right font-mono tabular-nums">{cusecs(s.mae_cusecs)}</td>
                          <td className="py-2 pr-4 text-right font-mono tabular-nums">{cusecs(s.baseline_mae_cusecs)}</td>
                          <td className="py-2"><Badge tone={VERDICT[s.verdict].tone}>{VERDICT[s.verdict].label}</Badge></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <p className="mt-3 text-xs text-ink-subtle">
                  &ldquo;No change&rdquo; repeats the last reading before the forecast. A forecast is judged
                  after {data.min_for_verdict} checked days.
                </p>
              </CardBody>
            </Card>

            <Card>
              <CardHeader
                title={`${asset.asset_name}: predicted vs actual`}
                subtitle={`cusecs, ${horizon} days ahead, by target day`}
                icon={<BarChart3 className="h-5 w-5" />}
              />
              <CardBody>
                {forecasts.some((f) => f.status === 'SCORED') && <VerificationChart forecasts={forecasts} />}
                <ForecastTable forecasts={forecasts} />
              </CardBody>
            </Card>
          </>
        )}
    </div>
  )
}

function VerificationChart({ forecasts }: { forecasts: VerifiedForecast[] }) {
  // A real time axis, and an empty row in every gap of over a week, so the lines
  // do not run across weeks without forecasts.
  const rows: { day: number; actual: number | null; predicted: number | null }[] = []
  for (const f of forecasts) {
    const day = Date.parse(f.target_date)
    const previous = rows[rows.length - 1]
    if (previous && day - previous.day > 7 * DAY_MS) {
      rows.push({ day: previous.day + DAY_MS, actual: null, predicted: null })
    }
    rows.push({ day, actual: f.actual, predicted: f.predicted })
  }
  return (
    <div className="mb-4 h-72 w-full">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={rows} margin={{ top: 8, right: 16, bottom: 4, left: 0 }}>
          <CartesianGrid vertical={false} stroke="rgb(var(--chart-grid))" />
          <XAxis dataKey="day" type="number" scale="time" domain={['dataMin', 'dataMax']} minTickGap={32}
            tickFormatter={(d) => fmtDate(new Date(d).toISOString())} tick={{ fontSize: 12, fill: 'rgb(var(--chart-axis))' }} />
          <YAxis width={64} tickFormatter={(v) => fmtNumber(v, 0)} tick={{ fontSize: 12, fill: 'rgb(var(--chart-axis))' }} />
          <Tooltip labelFormatter={(d) => fmtDate(new Date(Number(d)).toISOString())}
            formatter={(v: number, name: string) => [`${fmtNumber(v, 0)} cusecs`, name]} />
          <Legend wrapperStyle={{ fontSize: 12 }} formatter={(name) => <span className="text-ink">{name}</span>} />
          <Line dataKey="actual" name="Actual" stroke={COLOR.actual} strokeWidth={2} dot={{ r: 4 }} isAnimationActive={false} />
          <Line dataKey="predicted" name="Predicted" stroke={COLOR.predicted} strokeWidth={2} strokeDasharray="6 3"
            dot={{ r: 4, strokeDasharray: '0' }} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
}

function ForecastTable({ forecasts }: { forecasts: VerifiedForecast[] }) {
  return (
    <div className="max-h-96 overflow-auto">
      <table className="w-full text-sm">
        <thead className="sticky top-0 bg-surface">
          <tr className="border-b border-line text-left text-ink-subtle">
            <th className="py-2 pr-4 font-medium">Predicted on</th>
            <th className="py-2 pr-4 font-medium">For</th>
            <th className="py-2 pr-4 font-medium">Method</th>
            <th className="py-2 pr-4 text-right font-medium">Predicted</th>
            <th className="py-2 pr-4 text-right font-medium">Actual</th>
            <th className="py-2 pr-4 text-right font-medium">Error</th>
            <th className="py-2 font-medium">Status</th>
          </tr>
        </thead>
        <tbody>
          {[...forecasts].reverse().map((f) => (
            <tr key={f.issued_on} className="border-b border-line last:border-0">
              <td className="py-2 pr-4">{fmtDate(f.issued_on)}</td>
              <td className="py-2 pr-4">{fmtDate(f.target_date)}</td>
              <td className="py-2 pr-4" title={f.model_version}>{METHOD[f.method] ?? f.method}</td>
              <td className="py-2 pr-4 text-right font-mono tabular-nums">{cusecs(f.predicted)}</td>
              <td className="py-2 pr-4 text-right font-mono tabular-nums">{cusecs(f.actual)}</td>
              <td className="py-2 pr-4 text-right font-mono tabular-nums">
                {f.error == null ? '—' : `${f.error > 0 ? '+' : ''}${fmtNumber(f.error, 0)}`}
              </td>
              <td className="py-2 text-ink-muted">{STATUS[f.status]}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
