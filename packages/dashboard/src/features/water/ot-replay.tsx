'use client'

// The Soft OT replay: one hook that owns the simulator state, and the day bar
// both Soft OT pages show. Numbers come from /ot/process-view, which reads the
// simulator's memory and answers at once; saving a step takes a few seconds.
import { useCallback, useEffect, useRef, useState } from 'react'
import { AlertTriangle, CheckCircle2, ChevronLeft, ChevronRight, RotateCcw, SkipForward } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { waterApi } from '@/features/water/api'
import { fmtNumber } from '@/lib/format'
import { REFRESH_INTERVAL } from '@/lib/config'

export interface OtFlow {
  level_ft: number | null
  inflow_cusecs: number | null
  outflow_cusecs: number | null
  discharge_cusecs: number | null
}

export interface OtStation {
  asset_id: number
  device_code: string
  kind: 'PLC' | 'RTU'
  mode: 'TRACK' | 'SCENARIO'
  comms_ok: boolean
  official_on: string | null
  official: (OtFlow & { source_authority?: string; gate_pct_derived?: number | null }) | null
  ot: OtFlow & { gate_pos_pct: number | null; gate_cmd_pct: number | null }
  interlock_reasons: string[]
  calc: any
}

interface OtCoverage {
  days: number
  position: number | null
  cursor: string | null
  first: string | null
  last: string | null
  holding_latest: boolean
}

interface OtView {
  coverage: OtCoverage
  days: string[]
  assets: OtStation[]
}

const PROBLEMS: Record<string, string> = {
  comms_down: 'Signal lost',
  comms_loss_hold_last_output: 'Signal lost, gate held',
  actuator_jam: 'Gate jammed',
  sensor_stuck: 'Sensor frozen',
  command_feedback_divergence: 'Gate still moving',
  downstream_critical_no_further_open: 'Gate held: river below is critical',
  rapid_rise_hold_minimum_opening: 'Gate held open: water rising fast',
}
const FAULTS = ['comms_down', 'comms_loss_hold_last_output', 'actuator_jam', 'sensor_stuck']

/** What state a station is in, in words anyone can read. */
export function stationState(s: OtStation): { label: string; tone: 'ok' | 'warn' | 'crit' } {
  const reason = s.interlock_reasons.find((r) => FAULTS.includes(r)) ?? s.interlock_reasons[0]
  if (reason) return { label: PROBLEMS[reason] ?? reason.replace(/_/g, ' '), tone: FAULTS.includes(reason) ? 'crit' : 'warn' }
  return s.mode === 'SCENARIO' ? { label: 'What-if', tone: 'warn' } : { label: 'Official', tone: 'ok' }
}

/**
 * Numbers to show. A station on the official day shows only what the report
 * gives: the simulator fills the rest with defaults that are not readings.
 */
export function shownFlow(s: OtStation) {
  const official = s.official
  const src = s.mode === 'SCENARIO' ? s.ot : official
  const known = (key: keyof OtFlow) => (official?.[key] == null && s.mode !== 'SCENARIO' ? null : src?.[key] ?? null)
  return {
    level: official?.level_ft == null ? null : src?.level_ft ?? null,
    inflow: official?.inflow_cusecs == null ? null : known('inflow_cusecs'),
    outflow: known('outflow_cusecs') ?? known('discharge_cusecs'),
    gate: s.kind === 'PLC' ? s.ot.gate_pos_pct : null,
    gateTarget: s.kind === 'PLC' ? s.ot.gate_cmd_pct : null,
  }
}

export function fmtDay(day: string | null | undefined): string {
  if (!day) return '—'
  return new Date(`${day}T00:00:00Z`).toLocaleDateString('en-GB', {
    day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC',
  })
}

export function apiError(e: any): string {
  const status = e?.response?.status
  if (status === 401) return 'your session has expired, sign in again.'
  if (status === 403) return 'your role is not allowed to use the simulator controls.'
  const detail = e?.response?.data?.detail
  return typeof detail === 'string' ? detail : e?.message || 'unknown error'
}

function describeMove(before: OtView | null, after: OtView, nameOf: (id: number) => string): string {
  const old = new Map(before?.assets.map((a) => [a.asset_id, shownFlow(a).outflow]))
  const changes = after.assets
    .map((a) => ({ id: a.asset_id, now: shownFlow(a).outflow, was: old.get(a.asset_id) ?? null }))
    .filter((c): c is { id: number; now: number; was: number } => c.now != null && c.was != null && Math.round(c.now) !== Math.round(c.was))
    .sort((a, b) => Math.abs(b.now - b.was) - Math.abs(a.now - a.was))
  const day = fmtDay(after.coverage.cursor)
  const where = before?.coverage.cursor === after.coverage.cursor ? `Still ${day}, 15 minutes later.` : `Now showing ${day}.`
  if (!changes.length) return `${where} No release changed.`
  const top = changes[0]
  return `${where} Water release changed at ${changes.length} station${changes.length === 1 ? '' : 's'}. Biggest: ${nameOf(top.id)}, ${fmtNumber(top.was, 0)} to ${fmtNumber(top.now, 0)} cusecs.`
}

type Notice = { tone: 'ok' | 'error'; text: string }

export function useOtReplay(nameOf: (id: number) => string, onChanged?: () => void) {
  const [view, setView] = useState<OtView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [notice, setNotice] = useState<Notice | null>(null)
  const latest = useRef<OtView | null>(null)
  const names = useRef(nameOf)
  names.current = nameOf
  const changed = useRef(onChanged)
  changed.current = onChanged

  const refresh = useCallback(async () => {
    const v: OtView = await waterApi.getOtProcessView()
    latest.current = v
    setView(v)
    setError(null)
    return v
  }, [])

  useEffect(() => {
    let stopped = false
    let timer: ReturnType<typeof setTimeout>
    const cycle = async () => {
      if (document.visibilityState === 'visible' || !latest.current) {
        try {
          await refresh()
          // Status also picks up official days added since the last look.
          await waterApi.getOtStatus()
          if (!stopped) await refresh()
        } catch (e) {
          if (!stopped && !latest.current) setError(`The simulator did not answer: ${apiError(e)}`)
        }
      }
      if (!stopped) timer = setTimeout(cycle, REFRESH_INTERVAL)
    }
    cycle()
    return () => {
      stopped = true
      clearTimeout(timer)
    }
  }, [refresh])

  /** Run one control. The screen follows the simulator while the step is still being saved. */
  const run = useCallback(
    async (name: string, action: () => Promise<any>, done?: string) => {
      setBusy(name)
      setNotice(null)
      const before = latest.current
      const early = setTimeout(() => {
        refresh().then((v) => !done && setNotice({ tone: 'ok', text: describeMove(before, v, names.current) })).catch(() => {})
      }, 700)
      try {
        await action()
        clearTimeout(early)
        const after = await refresh()
        setNotice({ tone: 'ok', text: done ?? describeMove(before, after, names.current) })
        changed.current?.()
      } catch (e) {
        clearTimeout(early)
        setNotice({ tone: 'error', text: `That did not work: ${apiError(e)} Please try again.` })
        refresh().catch(() => {})
      } finally {
        setBusy(null)
      }
    },
    [refresh]
  )

  return { view, error, busy, notice, setNotice, refresh, run }
}

export type OtReplay = ReturnType<typeof useOtReplay>

/** Which day the simulator stands on, and the buttons that move it. */
export function DayBar({ replay, canCommand }: { replay: OtReplay; canCommand: boolean }) {
  const { view, busy, notice, run } = replay
  const [drag, setDrag] = useState<number | null>(null)
  if (!view) return null
  const { coverage, days, assets } = view
  const index = Math.max(0, (coverage.position ?? 1) - 1)
  const shown = drag ?? index
  const changedStations = assets.filter((a) => stationState(a).label !== 'Official').length
  const goto = (i: number) => {
    setDrag(null)
    if (days[i] && i !== index) run('goto', () => waterApi.gotoOtDay(days[i]))
  }

  return (
    <section aria-label="Simulator day" className="rounded-lg border border-line bg-surface p-4 shadow-card">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-caption text-ink-subtle">Showing the official report of</p>
          <p className="text-h2 font-semibold text-ink">{fmtDay(days[shown])}</p>
          <p className="text-caption text-ink-subtle">
            Day {shown + 1} of {days.length}
            {shown === days.length - 1 ? ', the latest report' : ''}
          </p>
        </div>
        {canCommand && (
          <div className="flex flex-wrap items-center gap-2">
            <Button onClick={() => goto(index - 1)} disabled={!!busy || index === 0}>
              <ChevronLeft className="h-4 w-4" aria-hidden /> Previous day
            </Button>
            {coverage.holding_latest ? (
              <Button
                variant="primary"
                onClick={() => run('step', waterApi.runOtTick)}
                loading={busy === 'step'}
                disabled={!!busy || changedStations === 0}
                title={changedStations === 0 ? 'Change a gate or add a problem at a station first' : undefined}
              >
                {busy === 'step' ? 'Saving…' : 'Next 15 minutes'}
              </Button>
            ) : (
              <Button variant="primary" onClick={() => run('step', waterApi.runOtTick)} loading={busy === 'step'} disabled={!!busy}>
                {busy === 'step' ? 'Saving…' : 'Next day'}
                {busy !== 'step' && <ChevronRight className="h-4 w-4" aria-hidden />}
              </Button>
            )}
            <Button onClick={() => goto(days.length - 1)} disabled={!!busy || coverage.holding_latest}>
              <SkipForward className="h-4 w-4" aria-hidden /> Latest day
            </Button>
          </div>
        )}
      </div>
      {canCommand && days.length > 1 && (
        <input
          type="range"
          aria-label="Choose a day"
          aria-valuetext={fmtDay(days[shown])}
          min={0}
          max={days.length - 1}
          value={shown}
          disabled={!!busy}
          onChange={(e) => setDrag(Number(e.target.value))}
          onPointerUp={() => drag != null && goto(drag)}
          onKeyUp={() => drag != null && goto(drag)}
          onBlur={() => drag != null && goto(drag)}
          className="mt-4 w-full accent-brand"
        />
      )}
      {(changedStations > 0 || notice) && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-line pt-3">
          <p role="status" className={`flex items-start gap-2 text-sm ${notice?.tone === 'error' ? 'text-crit' : 'text-ink'}`}>
            {notice &&
              (notice.tone === 'error' ? (
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
              ) : (
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-ok" aria-hidden />
              ))}
            {notice?.text ??
              `${changedStations} station${changedStations === 1 ? ' is' : 's are'} not following the official report.`}
          </p>
          {canCommand && changedStations > 0 && (
            <Button
              onClick={() => run('reset', () => waterApi.resetOt(), 'All stations follow the official report again.')}
              loading={busy === 'reset'}
              disabled={!!busy}
            >
              {busy !== 'reset' && <RotateCcw className="h-4 w-4" aria-hidden />}
              Reset all to official
            </Button>
          )}
        </div>
      )}
    </section>
  )
}
