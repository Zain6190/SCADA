'use client'

import { useCallback, useEffect, useState, Suspense } from 'react'
import Link from 'next/link'
import { useSearchParams, useRouter } from 'next/navigation'
import { Radio, AlertTriangle, Play, RotateCcw, CheckCircle2 } from 'lucide-react'
import { AppShell } from '@/components/shell/app-shell'
import { PageHeader } from '@/components/ui/page-header'
import { Card, CardHeader, CardBody } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { KpiCard } from '@/components/ui/kpi'
import { Badge } from '@/components/ui/badge'
import { Spinner, ErrorState, EmptyState } from '@/components/ui/state'
import { waterApi } from '@/features/water/api'
import { useAuth } from '@/context/AuthContext'
import { PERMISSIONS } from '@/lib/permissions'
import { fmtNumber } from '@/lib/format'
import { REFRESH_INTERVAL } from '@/lib/config'

const AMBER = 'bg-warn-soft text-warn'

const FAULT_REASONS = ['comms_down', 'comms_loss_hold_last_output', 'actuator_jam', 'sensor_stuck']

function deviceStatus(d: any): 'OK' | 'INTERLOCK' | 'FAULT' {
  const reasons: string[] = d.live?.interlock_reasons || []
  if (!reasons.length) return 'OK'
  return reasons.some((r: string) => FAULT_REASONS.includes(r)) ? 'FAULT' : 'INTERLOCK'
}

const NOTICE_TONE = {
  ok: 'border-ok/25 bg-ok-soft text-ok',
  warn: 'border-warn/25 bg-warn-soft text-warn',
  error: 'border-crit/25 bg-crit-soft text-crit',
} as const

function apiError(e: any): string {
  const status = e?.response?.status
  if (status === 401) return 'your session has expired, sign in again.'
  if (status === 403) return 'your role is not allowed to command the Soft OT runtime.'
  const detail = e?.response?.data?.detail
  if (typeof detail === 'string') return detail
  return e?.message || 'unknown error'
}

// One line telling the operator what the tick actually did.
function describeTick(r: any): string {
  const n = r?.ticks != null ? `Tick ${r.ticks}` : 'Tick'
  const day = r?.cursor ? ` · official day ${r.cursor}` : ''
  const accepted = r?.publish?.accepted ?? 0
  const scenarios: number[] = r?.coverage?.scenario_assets ?? []
  const scen = scenarios.length ? ` · ${scenarios.length} asset(s) in scenario` : ''
  if (r?.holding_latest && !r?.advanced) {
    return `${n}${day} · holding the latest official day, so track readings are unchanged${scen}. Use “Restart replay” to step through the official days again.`
  }
  const already = r?.publish?.rejected ?? 0
  const readings =
    accepted > 0
      ? `${accepted} new reading${accepted === 1 ? '' : 's'} published`
      : already > 0
        ? 'readings for this day were already recorded'
        : 'no readings for this day'
  return `${n}${day} · ${readings}${scen}.`
}

// Comfortably longer than the ~14s these endpoints take, so a cycle always
// settles before the next one is scheduled.
const POLL_INTERVAL_MS = REFRESH_INTERVAL

export default function SoftOtPage() {
  return (
    <Suspense fallback={null}>
      <SoftOtContent />
    </Suspense>
  )
}

function SoftOtContent() {
  const search = useSearchParams()
  const router = useRouter()
  const { hasPermission } = useAuth()
  const canCommand = hasPermission(PERMISSIONS.AQUAVISION_ACKNOWLEDGE_ALERT)
  const focusAsset = Number(search.get('asset') || 0)
  const [status, setStatus] = useState<any>(null)
  const [devices, setDevices] = useState<any[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [ticking, setTicking] = useState(false)
  const [rewinding, setRewinding] = useState(false)
  const [notice, setNotice] = useState<{ tone: 'ok' | 'warn' | 'error'; text: string } | null>(null)
  const busy = ticking || rewinding

  // These two endpoints take 10-14s against the remote database. setInterval
  // started a new pair before the previous one returned, so requests piled
  // up, drained the connection pool and slowed every other page.
  const load = useCallback(async () => {
    try {
      const [s, d] = await Promise.all([waterApi.getOtStatus(), waterApi.getOtDevices()])
      setStatus(s)
      setDevices(d)
      setError(null)
    } catch (e: any) {
      setError(e?.message || 'Failed to load Soft OT')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    let running = false
    let timer: ReturnType<typeof setTimeout>

    // Each cycle waits for the previous load to settle before scheduling the
    // next, so two never overlap however slow the endpoints are.
    //
    // `force` covers the first load and the return from a hidden tab: the
    // page must fetch once even when it starts in the background, otherwise
    // it sits on its loading state until someone focuses it.
    const cycle = async (force = false) => {
      if (cancelled || running) return
      if (force || document.visibilityState === 'visible') {
        running = true
        try {
          await load()
        } finally {
          running = false
        }
      }
      if (!cancelled) timer = setTimeout(() => cycle(), POLL_INTERVAL_MS)
    }

    const onVisibility = () => {
      if (document.visibilityState !== 'visible') return
      clearTimeout(timer)
      cycle(true)
    }

    cycle(true)
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      cancelled = true
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [load])

  const runTick = async () => {
    if (busy) return
    setTicking(true)
    setNotice(null)
    try {
      const r = await waterApi.runOtTick()
      setNotice({ tone: r?.holding_latest && !r?.advanced ? 'warn' : 'ok', text: describeTick(r) })
      await load()
    } catch (e: any) {
      setNotice({ tone: 'error', text: `Tick failed: ${apiError(e)}` })
    } finally {
      setTicking(false)
    }
  }

  const rewind = async () => {
    if (busy) return
    setRewinding(true)
    setNotice(null)
    try {
      const r = await waterApi.rewindOtReplay()
      setNotice({
        tone: 'ok',
        text: `Replay restarted at ${r?.cursor ?? 'the first official day'}. Each tick now steps forward one official day.`,
      })
      await load()
    } catch (e: any) {
      setNotice({ tone: 'error', text: `Restart failed: ${apiError(e)}` })
    } finally {
      setRewinding(false)
    }
  }

  const holdingLatest = Boolean(status?.coverage?.holding_latest)

  return (
    <AppShell>
      <div className="space-y-6">
        <PageHeader
          title="Soft PLC / RTU Runtime"
          simulation
          description="Software PLC/RTU twin. Track mode replays the official IRSA and FFD day. A setpoint switches that asset to scenario and never commands a real dam."
          icon={<Radio className="h-6 w-6" />}
          accent={AMBER}
          badge={<Badge tone="amber">No hardware</Badge>}
          action={
            canCommand ? (
              <div className="flex items-center gap-2">
                {holdingLatest && (
                  <Button variant="ghost" size="sm" onClick={rewind} loading={rewinding} disabled={ticking}>
                    {!rewinding && <RotateCcw className="h-3.5 w-3.5" />}
                    Restart replay
                  </Button>
                )}
                <Button variant="secondary" size="sm" onClick={runTick} loading={ticking} disabled={rewinding}>
                  {!ticking && <Play className="h-3.5 w-3.5" />}
                  {ticking ? 'Running tick…' : 'Run tick'}
                </Button>
              </div>
            ) : undefined
          }
        />

        {notice && (
          <div
            role="status"
            className={`flex items-start gap-2 rounded-lg border px-4 py-3 text-sm ${NOTICE_TONE[notice.tone]}`}
          >
            {notice.tone === 'error' ? (
              <AlertTriangle className="h-4 w-4 mt-0.5 shrink-0" />
            ) : (
              <CheckCircle2 className="h-4 w-4 mt-0.5 shrink-0" />
            )}
            <span className="flex-1">{notice.text}</span>
            <button
              type="button"
              onClick={() => setNotice(null)}
              className="text-caption underline opacity-80 hover:opacity-100"
            >
              Dismiss
            </button>
          </div>
        )}

        <div className="flex items-start gap-2 rounded-lg border border-warn/25 bg-warn-soft px-4 py-3 text-sm text-warn">
          <AlertTriangle className="h-4 w-4 mt-0.5 shrink-0" />
          Track readings are an official replay at priority 4. Scenario readings stay on SOFT_OT. IRSA and FFD rows are never overwritten.
        </div>

        {status?.anchor_banner || status?.anchor?.banner ? (
          <div className="rounded-lg border border-info/25 bg-info-soft px-4 py-3 text-sm text-info">
            {status.anchor_banner || status.anchor?.banner}
            {status?.coverage?.days ? (
              <span className="mt-1 block text-caption text-info/80">
                {status.coverage.days} official days loaded
                {status.coverage.first ? `, ${status.coverage.first}` : ''}
                {status.coverage.last ? ` to ${status.coverage.last}` : ''}.
                Cursor {status.coverage.cursor || '—'}.
                {status.coverage.holding_latest ? ' Holding the latest day.' : ' Replaying the series.'}
              </span>
            ) : null}
          </div>
        ) : null}

        {loading ? (
          <Spinner label="Loading Soft OT devices" />
        ) : error ? (
          <ErrorState message={error} onRetry={load} />
        ) : (
          <>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
              <KpiCard label="Devices" value={status?.devices ?? 0} icon={Radio} accent="bg-brand-soft text-brand" />
              <KpiCard label="Soft RTUs" value={status?.rtu ?? 0} detail="15 min store-and-forward" icon={Radio} accent="bg-ok-soft text-ok" />
              <KpiCard label="Soft PLCs" value={status?.plc ?? 0} detail="scan + gate interlocks" icon={Radio} accent="bg-brand-soft text-brand" />
              <KpiCard label="Official days" value={status?.coverage?.days ?? 0} detail={status?.coverage?.last ? `latest ${status.coverage.last}` : 'series not loaded'} icon={Radio} />
            </div>

            <Card>
              <CardHeader title="Field devices" subtitle="Click a device to open the Virtual HMI" />
              <CardBody className="p-0">
                {devices.length === 0 ? (
                  <EmptyState title="No OT devices" message="Apply migration 015 and restart the API so the catalog can seed." />
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-sm">
                      <thead>
                        <tr className="border-b border-line text-micro uppercase text-ink-subtle">
                          <th className="px-4 py-3 text-left">Device</th>
                          <th className="px-4 py-3 text-left">Kind</th>
                          <th className="px-4 py-3 text-left">Asset</th>
                          <th className="px-4 py-3 text-left">Level</th>
                          <th className="px-4 py-3 text-left">Discharge</th>
                          <th className="px-4 py-3 text-left">Outflow</th>
                          <th className="px-4 py-3 text-left">Gate</th>
                          <th className="px-4 py-3 text-left">Mode</th>
                          <th className="px-4 py-3 text-left">Status</th>
                          <th className="px-4 py-3 text-left">Comms</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-line">
                        {devices.map((d) => {
                          const status = deviceStatus(d)
                          return (
                            <tr
                              key={d.id}
                              onClick={() => router.push(`/water/ot/${d.id}`)}
                              className={`cursor-pointer hover:bg-surface-alt ${focusAsset === d.asset_id ? 'bg-brand-soft' : ''}`}
                            >
                              <td className="px-4 py-3">
                                <span className="font-mono text-brand">{d.device_code}</span>
                              </td>
                              <td className="px-4 py-3">
                                <Badge tone={d.kind === 'PLC' ? 'violet' : 'emerald'}>{d.kind}</Badge>
                              </td>
                              <td className="px-4 py-3 text-ink">{d.asset_name}</td>
                              <td className="px-4 py-3 font-mono tabular-nums text-ink-muted">
                                {d.live?.ai?.level_ft != null ? `${fmtNumber(d.live.ai.level_ft)} ft` : '—'}
                              </td>
                              <td className="px-4 py-3 font-mono tabular-nums text-ink-muted">
                                {d.live?.ai?.discharge_cusecs != null ? fmtNumber(d.live.ai.discharge_cusecs) : '—'}
                              </td>
                              <td className="px-4 py-3 font-mono tabular-nums text-ink-muted">
                                {d.live?.ai?.outflow_cusecs != null
                                  ? `${fmtNumber(d.live.ai.outflow_cusecs)} cusecs`
                                  : '—'}
                              </td>
                              <td className="px-4 py-3 font-mono tabular-nums text-ink-muted">
                                {d.kind === 'PLC' && d.live?.gate_pos_pct != null
                                  ? `${fmtNumber(d.live.gate_pos_pct)}%`
                                  : '—'}
                              </td>
                              <td className="px-4 py-3">
                                <Badge tone={d.mode === 'SCENARIO' || d.live?.mode === 'SCENARIO' ? 'amber' : 'sky'}>
                                  {d.mode || d.live?.mode || 'TRACK'}
                                </Badge>
                              </td>
                              <td className="px-4 py-3">
                                <Badge tone={status === 'OK' ? 'emerald' : status === 'INTERLOCK' ? 'amber' : 'red'}>
                                  {status}
                                </Badge>
                              </td>
                              <td className="px-4 py-3">
                                <Badge tone={d.comms_ok ? 'emerald' : 'red'}>{d.comms_ok ? 'OK' : 'DOWN'}</Badge>
                              </td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </CardBody>
            </Card>
          </>
        )}
      </div>
    </AppShell>
  )
}
