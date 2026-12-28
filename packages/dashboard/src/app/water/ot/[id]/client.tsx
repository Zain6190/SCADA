'use client'

import { useCallback, useEffect, useState } from 'react'
import { useParams } from 'next/navigation'
import Link from 'next/link'
import { ArrowLeft, Map, Radio, RotateCcw } from 'lucide-react'
import { AppShell } from '@/components/shell/app-shell'
import { PageHeader } from '@/components/ui/page-header'
import { Card, CardHeader, CardBody } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Spinner, ErrorState } from '@/components/ui/state'
import { waterApi } from '@/features/water/api'
import { DayBar, apiError, shownFlow, stationState, useOtReplay } from '@/features/water/ot-replay'
import { useAuth } from '@/context/AuthContext'
import { PERMISSIONS } from '@/lib/permissions'
import { fmtNumber, fmtDateTime } from '@/lib/format'
import { API_BASE_URL as API_BASE } from '@/lib/config'

const PROBLEMS = [
  { id: 'inflow_surge', label: 'Add flood water', text: '80,000 cusecs more arrives here. Press twice for more.', done: 'Flood water added.' },
  { id: 'comms_down', label: 'Cut the signal', text: 'The control room loses contact and keeps the last reading.', done: 'Signal cut. The control room no longer hears this station.' },
  { id: 'sensor_stuck', label: 'Freeze the sensor', text: 'The sensor repeats one value, so its reading is marked doubtful.', done: 'Sensor frozen.' },
  { id: 'actuator_jam', label: 'Jam the gate', text: 'The gate stops moving whatever is asked of it.', done: 'Gate jammed.', plcOnly: true },
]

async function countDistricts(assetId: number) {
  try {
    const res = await fetch(`${API_BASE}/water/flood-map/territory`)
    if (!res.ok) return null
    const { features } = await res.json()
    if (!Array.isArray(features)) return null
    const linked = features.filter((f: any) => f.properties?.source_asset_id === assetId)
    return { linked: linked.length, using: linked.filter((f: any) => f.properties?.ot_source === 'SOFT_OT_SCENARIO').length }
  } catch {
    return null
  }
}

export function OtDeviceClient() {
  const id = Number(useParams().id)
  const { hasPermission } = useAuth()
  const canCommand = hasPermission(PERMISSIONS.AQUAVISION_ACKNOWLEDGE_ALERT)
  const [device, setDevice] = useState<any>(null)
  const [deviceError, setDeviceError] = useState<string | null>(null)
  const [districts, setDistricts] = useState<{ linked: number; using: number } | null>(null)
  const [gate, setGate] = useState<number | null>(null)

  const loadDevice = useCallback(() => {
    if (!id) return
    waterApi
      .getOtDevice(id)
      .then((d) => {
        setDevice(d)
        setDeviceError(null)
        countDistricts(d.asset_id).then(setDistricts)
      })
      .catch((e) => setDeviceError(`This station did not load: ${apiError(e)}`))
  }, [id])
  useEffect(loadDevice, [loadDevice])

  const replay = useOtReplay(() => device?.asset_name ?? 'this station', loadDevice)
  const { view, error, busy, run } = replay
  const s = view?.assets.find((a) => a.asset_id === device?.asset_id)

  if (!s) {
    const problem = deviceError || error
    return (
      <AppShell>
        {problem ? (
          <ErrorState message={problem} onRetry={() => { loadDevice(); replay.refresh().catch(() => {}) }} />
        ) : (
          <Spinner label="Loading the station" />
        )}
      </AppShell>
    )
  }

  const name = device.asset_name
  const state = stationState(s)
  const v = shownFlow(s)
  const o = s.official
  const officialOut = o?.outflow_cusecs ?? o?.discharge_cusecs ?? null
  const changed = state.label !== 'Official'
  const target = gate ?? Math.round(s.ot.gate_cmd_pct ?? 0)
  const next = view!.coverage.holding_latest ? '“Next 15 minutes”' : '“Next day”'

  const rows: [string, number | null, number | null, string, number][] = [
    ['Water level', o?.level_ft ?? null, v.level, ' ft', 1],
    ['Water in', o?.inflow_cusecs ?? null, v.inflow, ' cusecs', 0],
    ['Water released', officialOut, v.outflow, ' cusecs', 0],
    ...(s.kind === 'PLC' ? [['Gate open', o?.gate_pct_derived ?? null, v.gate, '%', 0] as [string, number | null, number | null, string, number]] : []),
  ]
  const calc = s.calc

  return (
    <AppShell>
      <div className="space-y-6">
        <Link href="/water/ot" className="inline-flex items-center gap-1.5 text-sm text-brand hover:underline">
          <ArrowLeft className="h-4 w-4" aria-hidden /> All stations
        </Link>
        <PageHeader
          title={name}
          simulation
          description={
            s.kind === 'PLC'
              ? `${s.device_code} measures the water here and controls the gate (PLC).`
              : `${s.device_code} only measures the water here. It has no gate to control (RTU).`
          }
          icon={<Radio className="h-6 w-6" />}
          badge={
            <>
              <Badge tone={state.tone}>{state.label}</Badge>
              <Badge tone={s.comms_ok ? 'ok' : 'crit'}>{s.comms_ok ? 'Signal connected' : 'Signal lost'}</Badge>
            </>
          }
        />

        <DayBar replay={replay} canCommand={canCommand} />

        <div className="grid gap-6 lg:grid-cols-3">
          <div className="space-y-6 lg:col-span-2">
            <Card>
              <CardHeader
                title="Official report and simulator"
                subtitle={changed ? 'This station is running your what-if.' : 'The simulator is following the official report.'}
              />
              <CardBody className="overflow-x-auto p-0">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-line text-caption text-ink-subtle">
                      <th className="px-4 py-2.5 text-left font-medium" />
                      <th className="px-4 py-2.5 text-right font-medium">Official ({o?.source_authority ?? 'no report'})</th>
                      <th className="px-4 py-2.5 text-right font-medium">Simulator</th>
                      <th className="px-4 py-2.5 text-right font-medium">Difference</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line tabular-nums">
                    {rows.map(([label, official, sim, unit, digits]) => {
                      const diff = official == null || sim == null ? null : sim - official
                      const same = diff != null && Math.abs(diff) < (digits ? 0.05 : 0.5)
                      return (
                        <tr key={label}>
                          <th scope="row" className="px-4 py-3 text-left font-medium text-ink">{label}</th>
                          <td className="px-4 py-3 text-right text-ink-muted">{official == null ? '—' : fmtNumber(official, digits) + unit}</td>
                          <td className="px-4 py-3 text-right font-semibold text-ink">{sim == null ? '—' : fmtNumber(sim, digits) + unit}</td>
                          <td className={`px-4 py-3 text-right ${diff == null || same ? 'text-ink-subtle' : 'font-semibold text-warn'}`}>
                            {diff == null ? '—' : same ? 'Same' : `${diff > 0 ? '+' : '−'}${fmtNumber(Math.abs(diff), digits)}${unit}`}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </CardBody>
            </Card>

            <Card>
              <CardHeader title="Effect downstream" />
              <CardBody className="flex flex-wrap items-center justify-between gap-4">
                <p className="max-w-[56ch] text-sm text-ink-muted">
                  {districts?.linked === 0
                    ? 'No district on the Flood Map is linked to this station, so a what-if here does not change the map.'
                    : !changed
                    ? 'No what-if is running here, so the Flood Map shows official readings for the districts below.'
                    : districts == null
                      ? 'Open the Flood Map to see which districts this what-if reaches.'
                      : `${districts.using} district${districts.using === 1 ? '' : 's'} on the Flood Map now use${districts.using === 1 ? 's' : ''} this what-if.`}
                </p>
                <Link
                  href={`/water/flood-map?asset=${s.asset_id}`}
                  className="inline-flex h-9 items-center gap-2 rounded border border-line-strong bg-surface px-3.5 text-sm font-semibold text-ink hover:bg-surface-alt"
                >
                  <Map className="h-4 w-4" aria-hidden /> Open the Flood Map
                </Link>
              </CardBody>
            </Card>
          </div>

          <Card className="self-start">
            <CardHeader title="Try a what-if" subtitle={`Change something, then press ${next}.`} />
            <CardBody className="space-y-5">
              {!canCommand ? (
                <p className="text-sm text-ink-muted">Your role can watch the simulator but not control it.</p>
              ) : (
                <>
                  {s.kind === 'PLC' && (
                    <div>
                      <label htmlFor="gate" className="flex justify-between text-sm font-medium text-ink">
                        Gate opening <span className="tabular-nums">{target}%</span>
                      </label>
                      <input
                        id="gate" type="range" min={0} max={100} value={target} disabled={!!busy}
                        onChange={(e) => setGate(Number(e.target.value))}
                        className="mt-2 w-full accent-brand"
                      />
                      <Button
                        className="mt-2 w-full" disabled={!!busy || gate == null} loading={busy === 'gate'}
                        onClick={() => run('gate', () => waterApi.otSetpoint(s.asset_id, target), `Gate asked to go to ${target}%. Press ${next} to move it.`).then(() => setGate(null))}
                      >
                        Set gate to {target}%
                      </Button>
                      <p className="mt-2 text-caption text-ink-subtle">
                        A big gate moves slowly: at most 7.5% each time you press {next}.
                      </p>
                    </div>
                  )}
                  <ul className="space-y-3">
                    {PROBLEMS.filter((p) => s.kind === 'PLC' || !p.plcOnly).map((p) => (
                      <li key={p.id}>
                        <Button
                          className="w-full" disabled={!!busy} loading={busy === p.id}
                          onClick={() => run(p.id, () => waterApi.otFault(s.asset_id, p.id), `${p.done} Press ${next} to run it.`)}
                        >
                          {p.label}
                        </Button>
                        <p className="mt-1 text-caption text-ink-subtle">{p.text}</p>
                      </li>
                    ))}
                  </ul>
                  <Button
                    variant="primary" className="w-full" disabled={!!busy || !changed} loading={busy === 'reset-one'}
                    onClick={() => { setGate(null); run('reset-one', () => waterApi.resetOt(s.asset_id), `${name} follows the official report again.`) }}
                  >
                    {busy !== 'reset-one' && <RotateCcw className="h-4 w-4" aria-hidden />} Back to official
                  </Button>
                </>
              )}
            </CardBody>
          </Card>
        </div>

        <details className="rounded-lg border border-line bg-surface shadow-card">
          <summary className="cursor-pointer px-4 py-3 text-sm font-semibold text-ink">
            Technical details: calculation, tags and command log
          </summary>
          <div className="space-y-6 border-t border-line p-4">
            {calc && (
              <div className="space-y-1 font-mono text-caption text-ink-muted">
                <p>
                  head_factor = min(1.5, ({fmtNumber(calc.level_ft, 1)} − {calc.dead_level_ft}) / ({calc.normal_level_ft} − {calc.dead_level_ft})) = {calc.head_factor}
                </p>
                <p>
                  rated = {fmtNumber(calc.max_outflow_cusecs, 0)} × {fmtNumber(calc.gate_pos_pct, 1)}% × {calc.head_factor} = {fmtNumber(calc.rated_cusecs, 0)} cusecs
                </p>
                {calc.available_cusecs != null && (
                  <p>
                    passable today = {fmtNumber(calc.inflow_cusecs, 0)} inflow − {fmtNumber(calc.canal_offtake_cusecs, 0)} canal{calc.stored_cusecs > 0 && ` + ${fmtNumber(calc.stored_cusecs, 0)} stored`} = {fmtNumber(calc.available_cusecs, 0)} cusecs
                  </p>
                )}
                <p className="text-ink">
                  outflow = {calc.barrage_capped ? 'min(rated, passable today)' : 'rated'} = {fmtNumber(calc.model_outflow_cusecs, 0)} cusecs
                </p>
              </div>
            )}
            <div className="grid gap-6 lg:grid-cols-2">
              <div className="overflow-x-auto">
                <h4 className="mb-2 text-sm font-semibold text-ink">Tags, as of the last saved step</h4>
                <table className="w-full text-caption">
                  <tbody className="divide-y divide-line">
                    {(device.tags || []).map((t: any) => (
                      <tr key={t.name}>
                        <td className="py-1.5 pr-3 font-mono text-ink">{t.name}</td>
                        <td className="py-1.5 text-right font-mono text-ink-muted">
                          {t.value == null ? '—' : fmtNumber(t.value)} {t.unit || ''}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="overflow-x-auto">
                <h4 className="mb-2 text-sm font-semibold text-ink">Command log</h4>
                <table className="w-full text-caption">
                  <tbody className="divide-y divide-line">
                    {(device.commands || []).map((c: any) => (
                      <tr key={c.id}>
                        <td className="py-1.5 pr-3 text-ink-muted">{fmtDateTime(c.created_at)}</td>
                        <td className="py-1.5 pr-3 text-ink">{c.action}</td>
                        <td className="py-1.5 font-mono text-ink">{c.tag_name}{c.value != null ? ` = ${c.value}` : ''}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </details>
      </div>
    </AppShell>
  )
}
