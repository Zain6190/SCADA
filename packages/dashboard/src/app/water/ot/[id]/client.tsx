'use client'

import { useEffect, useState } from 'react'
import { useParams } from 'next/navigation'
import Link from 'next/link'
import { Radio, AlertTriangle, SlidersHorizontal, Map, RotateCcw } from 'lucide-react'
import { AppShell } from '@/components/shell/app-shell'
import { PageHeader } from '@/components/ui/page-header'
import { Card, CardHeader, CardBody } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Spinner, ErrorState } from '@/components/ui/state'
import { waterApi } from '@/features/water/api'
import { useAuth } from '@/context/AuthContext'
import { PERMISSIONS } from '@/lib/permissions'
import { fmtNumber, fmtDateTime } from '@/lib/format'
import { REFRESH_INTERVAL } from '@/lib/config'

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL || 'http://127.0.0.1:8100'

const FAULTS = [
  { id: 'comms_down', label: 'Comms down' },
  { id: 'sensor_stuck', label: 'Sensor stuck' },
  { id: 'actuator_jam', label: 'Actuator jam' },
  { id: 'inflow_surge', label: 'Inflow surge' },
  { id: 'clear', label: 'Clear all faults' },
]

async function fetchTerritoryCounts(assetId: number) {
  try {
    const res = await fetch(`${API_BASE}/water/flood-map/territory`)
    if (!res.ok) return null
    const data = await res.json()
    const features = Array.isArray(data.features) ? data.features : []
    let scenario = 0
    let mine = 0
    for (const f of features) {
      const p = f.properties || {}
      if (p.ot_source === 'SOFT_OT_SCENARIO') {
        scenario += 1
        if (p.source_asset_id === assetId) mine += 1
      }
    }
    return { total: features.length, scenario, mine }
  } catch {
    return null
  }
}

export function OtDeviceClient() {
  const params = useParams()
  const id = Number(params.id)
  const { hasPermission } = useAuth()
  const canCommand = hasPermission(PERMISSIONS.AQUAVISION_ACKNOWLEDGE_ALERT)
  const [device, setDevice] = useState<any>(null)
  const [status, setStatus] = useState<any>(null)
  const [pv, setPv] = useState<any>(null)
  const [districts, setDistricts] = useState<{ total: number; scenario: number; mine: number } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [gate, setGate] = useState(40)
  const [busy, setBusy] = useState(false)
  const [banner, setBanner] = useState<string | null>(null)

  const load = () => {
    Promise.all([
      waterApi.getOtDevice(id),
      waterApi.getOtStatus().catch(() => null),
      waterApi.getOtProcessView().catch(() => null),
    ])
      .then(([d, s, view]) => {
        setDevice(d)
        setStatus(s)
        const row = view?.assets?.find((a: any) => a.asset_id === d.asset_id) || null
        setPv(row)
        if (d.live?.gate_cmd_pct != null) setGate(d.live.gate_cmd_pct)
        setError(null)
        fetchTerritoryCounts(d.asset_id).then(setDistricts)
      })
      .catch((e) => setError(e?.message || 'Failed to load device'))
  }

  useEffect(() => {
    if (!id) return
    load()
    const t = setInterval(() => {
      if (document.visibilityState === 'visible') load()
    }, REFRESH_INTERVAL)
    return () => clearInterval(t)
  }, [id])

  const sendSetpoint = async () => {
    if (!device) return
    setBusy(true)
    try {
      const res = await waterApi.otSetpoint(device.asset_id, gate)
      setBanner(
        `${res.banner || 'Setpoint applied to simulator only'} — asset is now in SCENARIO mode. Simulated outflow will diverge from official.`
      )
      load()
    } catch (e: any) {
      setBanner(e?.response?.data?.detail || e?.message || 'Setpoint failed')
    } finally {
      setBusy(false)
    }
  }

  const sendFault = async (kind: string) => {
    if (!device) return
    setBusy(true)
    try {
      const res = await waterApi.otFault(device.asset_id, kind)
      setBanner(res.banner || `Fault ${kind} injected`)
      load()
    } catch (e: any) {
      setBanner(e?.response?.data?.detail || e?.message || 'Fault failed')
    } finally {
      setBusy(false)
    }
  }

  const clearScenario = async () => {
    if (!device) return
    setBusy(true)
    try {
      await waterApi.anchorOt()
      const res = await waterApi.otFault(device.asset_id, 'clear')
      setBanner(`Scenario cleared — asset re-anchored to the official day. ${res?.banner || ''}`.trim())
      load()
    } catch (e: any) {
      setBanner(e?.response?.data?.detail || e?.message || 'Clear failed')
    } finally {
      setBusy(false)
    }
  }

  const mode = pv?.mode || device?.mode || device?.live?.mode || 'TRACK'
  const reasons: string[] = pv?.interlock_reasons || []
  const commsOk = pv?.comms_ok ?? device?.live?.comms_ok ?? true
  const official = pv?.official || null
  const ot = pv?.ot || device?.live || null
  const calc = pv?.calc || null
  const divergence =
    pv?.official_outflow != null && pv?.scenario_outflow != null && mode === 'SCENARIO'
      ? Number(pv.scenario_outflow) - Number(pv.official_outflow)
      : null

  return (
    <AppShell>
      <div className="space-y-6">
        <PageHeader
          title={device?.device_code || 'OT device'}
          description={device ? `${device.kind} on ${device.asset_name}` : 'Software field device'}
          icon={<Radio className="h-6 w-6" />}
          badge={
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={mode === 'SCENARIO' ? 'amber' : 'sky'}>
                {mode === 'SCENARIO' ? 'SCENARIO · Diverging from official' : 'TRACK · Replaying official day'}
              </Badge>
              <Badge tone={commsOk ? 'emerald' : 'red'}>{commsOk ? 'Comms OK' : 'Comms DOWN'}</Badge>
              <Badge tone={reasons.length ? 'red' : 'emerald'}>
                {reasons.length ? `Interlock: ${reasons[0]}` : 'Interlock OK'}
              </Badge>
              <Link href="/water/ot">
                <Badge tone="slate">All devices</Badge>
              </Link>
            </div>
          }
        />

        <div className="rounded-xl border border-warn/25 bg-warn-soft px-4 py-3 text-sm text-warn flex items-start gap-2">
          <AlertTriangle className="h-4 w-4 mt-0.5 shrink-0" />
          SIMULATION — this does not control real infrastructure. All commands are logged and stay inside the
          simulator.
        </div>
        {(status?.anchor_banner || status?.anchor?.banner) && (
          <div className="rounded-xl border border-info/25 bg-info-soft px-4 py-3 text-sm text-info">
            {status.anchor_banner || status.anchor?.banner}
          </div>
        )}

        {banner && (
          <div className="rounded-xl border border-info/25 bg-info-soft px-4 py-2 text-sm text-info">{banner}</div>
        )}

        {!device && !error ? (
          <Spinner label="Loading device" />
        ) : error ? (
          <ErrorState message={error} onRetry={load} />
        ) : (
          <div className="grid gap-6 lg:grid-cols-3">
            <div className="space-y-6 lg:col-span-2">
              <Card>
                <CardHeader
                  title="Official reading"
                  subtitle={
                    pv?.official_on ? `IRSA / FFD day ${pv.official_on}` : 'Latest official day'
                  }
                />
                <CardBody className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                  <div>
                    <p className="text-[11px] uppercase tracking-wider text-ink-subtle">Level</p>
                    <p className="font-mono text-lg text-ink">
                      {official?.level_ft != null ? `${fmtNumber(official.level_ft, 2)} ft` : '—'}
                    </p>
                  </div>
                  <div>
                    <p className="text-[11px] uppercase tracking-wider text-ink-subtle">Inflow</p>
                    <p className="font-mono text-lg text-ink">
                      {official?.inflow_cusecs != null ? `${fmtNumber(official.inflow_cusecs, 0)} cusecs` : '—'}
                    </p>
                  </div>
                  <div>
                    <p className="text-[11px] uppercase tracking-wider text-ink-subtle">Outflow</p>
                    <p className="font-mono text-lg text-ink">
                      {official?.outflow_cusecs != null ? `${fmtNumber(official.outflow_cusecs, 0)} cusecs` : '—'}
                    </p>
                  </div>
                  <div>
                    <p className="text-[11px] uppercase tracking-wider text-ink-subtle">Official gate</p>
                    <p className="font-mono text-lg text-ink">
                      {official?.gate_pct_derived != null ? `${fmtNumber(official.gate_pct_derived, 1)} %` : '—'}
                    </p>
                  </div>
                  <div className="col-span-2 sm:col-span-4 text-xs text-ink-subtle">
                    Source: {official?.source_authority || '—'} · Day {pv?.official_on || '—'} · official values are
                    never overwritten by the simulator
                  </div>
                </CardBody>
              </Card>

              <Card>
                <CardHeader
                  title="Simulated reading (OT twin)"
                  subtitle={`Last tick ${device.last_scan_at ? fmtDateTime(device.last_scan_at) : '—'}`}
                  accent={mode === 'SCENARIO' ? 'bg-warn-soft text-warn' : 'bg-info-soft text-info'}
                />
                <CardBody className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                  <div>
                    <p className="text-[11px] uppercase tracking-wider text-ink-subtle">Level</p>
                    <p className="font-mono text-lg text-ink">
                      {ot?.level_ft != null ? `${fmtNumber(ot.level_ft, 2)} ft` : '—'}
                    </p>
                  </div>
                  <div>
                    <p className="text-[11px] uppercase tracking-wider text-ink-subtle">Inflow</p>
                    <p className="font-mono text-lg text-ink">
                      {ot?.inflow_cusecs != null ? `${fmtNumber(ot.inflow_cusecs, 0)} cusecs` : '—'}
                    </p>
                  </div>
                  <div>
                    <p className="text-[11px] uppercase tracking-wider text-ink-subtle">Outflow</p>
                    <p className="font-mono text-lg text-ink">
                      {ot?.outflow_cusecs != null ? `${fmtNumber(ot.outflow_cusecs, 0)} cusecs` : '—'}
                    </p>
                  </div>
                  <div>
                    <p className="text-[11px] uppercase tracking-wider text-ink-subtle">Gate</p>
                    <p className="font-mono text-lg text-ink">
                      {ot?.gate_pos_pct != null
                        ? `${fmtNumber(ot.gate_pos_pct, 1)} %${ot.gate_cmd_pct != null ? ` → ${fmtNumber(ot.gate_cmd_pct, 0)}%` : ''}`
                        : device.kind === 'RTU'
                          ? 'telemetry only'
                          : '—'}
                    </p>
                  </div>
                  <div className="col-span-2 sm:col-span-4 text-xs text-ink-subtle">
                    Mode {mode} · published to SOFT_OT at priority 4, IRSA/FFD keep priority 1
                  </div>
                </CardBody>
              </Card>

              <Card>
                <CardHeader
                  title="Scenario impact"
                  subtitle={mode === 'SCENARIO' ? 'This asset is diverging from the official day' : 'Replaying the official day'}
                />
                <CardBody className="space-y-4">
                  <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
                    <div>
                      <p className="text-[11px] uppercase tracking-wider text-ink-subtle">Mode</p>
                      <p className={`font-mono text-lg ${mode === 'SCENARIO' ? 'text-warn' : 'text-info'}`}>{mode}</p>
                    </div>
                    <div>
                      <p className="text-[11px] uppercase tracking-wider text-ink-subtle">Divergence</p>
                      <p className="font-mono text-lg text-ink">
                        {divergence != null
                          ? `${divergence >= 0 ? '+' : ''}${fmtNumber(divergence, 0)} cusecs`
                          : mode === 'SCENARIO'
                            ? '—'
                            : '0 cusecs'}
                      </p>
                    </div>
                    <div>
                      <p className="text-[11px] uppercase tracking-wider text-ink-subtle">Interlocks</p>
                      <p className="text-sm text-ink">
                        {reasons.length ? reasons.join(', ') : 'None active'}
                      </p>
                    </div>
                  </div>

                  {calc && (
                    <div className="rounded-xl border border-line bg-surface-alt p-4 text-xs font-mono text-ink-muted space-y-1">
                      <p className="text-[10px] uppercase tracking-wider font-sans text-ink-subtle">
                        How this output is calculated
                      </p>
                      <p>
                        head_factor = min(1.5, ({fmtNumber(calc.level_ft, 1)} − {calc.dead_level_ft}) / ({calc.normal_level_ft} − {calc.dead_level_ft})) = {calc.head_factor}
                      </p>
                      <p>
                        rated = {fmtNumber(calc.max_outflow_cusecs, 0)} × {fmtNumber(calc.gate_pos_pct, 1)}% × {calc.head_factor} = {fmtNumber(calc.rated_cusecs, 0)} cusecs
                      </p>
                      {calc.available_cusecs != null && (
                        <p>
                          passable today = {fmtNumber(calc.inflow_cusecs, 0)} inflow − {fmtNumber(calc.canal_offtake_cusecs, 0)} canal = {fmtNumber(calc.available_cusecs, 0)} cusecs
                        </p>
                      )}
                      <p className="text-ink">
                        outflow = {calc.barrage_capped ? 'min(rated, passable today)' : 'rated'} = {fmtNumber(calc.model_outflow_cusecs, 0)} cusecs
                        {calc.barrage_capped ? '  ← barrage cap binds' : ''}
                      </p>
                      {mode === 'SCENARIO' && calc.official_outflow_cusecs != null && (
                        <p className={divergence != null && divergence < 0 ? 'text-warn' : 'text-ink'}>
                          divergence = {fmtNumber(calc.model_outflow_cusecs, 0)} − {fmtNumber(calc.official_outflow_cusecs, 0)} official ={' '}
                          {calc.divergence_cusecs >= 0 ? '+' : ''}
                          {fmtNumber(calc.divergence_cusecs, 0)} cusecs
                        </p>
                      )}
                    </div>
                  )}

                  <p className="text-sm text-ink-muted">
                    {mode === 'SCENARIO'
                      ? districts
                        ? `Districts painted from this scenario: ${districts.mine} downstream of ${device.device_code} · ${districts.scenario} of ${districts.total} country-wide.`
                        : 'Scenario is active — open the Flood Map to see painted districts.'
                      : districts
                        ? `Official view: all ${districts.total} districts use official gauge data.`
                        : 'Official view: districts use official gauge data.'}
                  </p>

                  <div className="flex flex-wrap gap-3">
                    <Link
                      href={`/water/flood-map?asset=${device.asset_id}`}
                      className="inline-flex items-center gap-2 rounded-xl border border-info/25 bg-info-soft px-4 py-2 text-sm font-medium text-info hover:border-info/50"
                    >
                      <Map className="h-4 w-4" />
                      View impact on Flood Map
                    </Link>
                    {mode === 'SCENARIO' && canCommand && (
                      <button
                        onClick={clearScenario}
                        disabled={busy}
                        className="inline-flex items-center gap-2 rounded-xl border border-line-strong px-4 py-2 text-sm font-medium text-ink-muted hover:bg-surface-alt hover:text-ink disabled:opacity-50"
                      >
                        <RotateCcw className="h-4 w-4" />
                        Clear scenario &amp; re-anchor to official
                      </button>
                    )}
                  </div>
                </CardBody>
              </Card>

              <Card>
                <CardHeader title="Live tags" subtitle="AO/DO stay in the simulator; AI/DI are published" />
                <CardBody className="p-0">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="border-b border-line text-[11px] uppercase tracking-wider text-ink-subtle">
                        <th className="px-4 py-2 text-left">Tag</th>
                        <th className="px-4 py-2 text-left">Class</th>
                        <th className="px-4 py-2 text-left">Value</th>
                        <th className="px-4 py-2 text-left">To AquaVision</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y line">
                      {(device.tags || []).map((t: any) => (
                        <tr key={t.name}>
                          <td className="px-4 py-2 font-mono text-ink">{t.name}</td>
                          <td className="px-4 py-2">
                            <Badge tone="slate">{t.tag_class}</Badge>
                          </td>
                          <td className="px-4 py-2 font-mono text-ink">
                            {t.value == null ? '—' : fmtNumber(t.value)} {t.unit || ''}
                          </td>
                          <td className="px-4 py-2 text-ink-muted">
                            {t.published_to_aquavision ? 'AI/DI publish' : 'HMI / internal'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </CardBody>
              </Card>
            </div>

            <div className="space-y-6">
              {device.kind === 'PLC' && (
                <Card>
                  <CardHeader
                    title="Scenario controls"
                    subtitle="Gate setpoint 0–100%"
                    icon={<SlidersHorizontal className="h-5 w-5" />}
                    accent="bg-warn-soft text-warn"
                  />
                  <CardBody className="space-y-4">
                    {canCommand ? (
                      <>
                        <div>
                          <div className="flex justify-between text-xs text-ink-muted mb-2">
                            <span>AO.gate_cmd_pct</span>
                            <span className="font-mono text-ink">{gate.toFixed(0)}%</span>
                          </div>
                          <input
                            type="range"
                            min={0}
                            max={100}
                            value={gate}
                            onChange={(e) => setGate(Number(e.target.value))}
                            className="w-full"
                          />
                        </div>
                        <button
                          onClick={sendSetpoint}
                          disabled={busy}
                          className="w-full rounded-xl border border-warn/25 bg-warn-soft px-4 py-2 text-sm font-medium text-warn hover:border-warn/50 disabled:opacity-50"
                        >
                          Apply setpoint
                        </button>
                        <button
                          onClick={() => setGate(official?.gate_pct_derived ?? 40)}
                          disabled={busy}
                          className="w-full rounded-xl border border-line-strong px-4 py-2 text-sm font-medium text-ink-muted hover:bg-surface-alt hover:text-ink disabled:opacity-50"
                        >
                          Reset slider to official gate
                        </button>
                        <p className="text-[11px] leading-4 text-ink-subtle">
                          Changing the gate will switch this asset to SCENARIO mode and simulate downstream impact.
                          Position moves at most 30% per simulated hour (7.5% per tick).
                        </p>
                      </>
                    ) : (
                      <p className="rounded-lg border border-line bg-surface-alt px-3 py-2 text-[11px] leading-4 text-ink-muted">
                        Operator access required to command gates. Ask a supervisor to grant your role alert-handling
                        access.
                      </p>
                    )}
                    <p className="text-[11px] text-ink-subtle">
                      Feedback {device.live?.gate_pos_pct != null ? `${fmtNumber(device.live.gate_pos_pct)}%` : '—'} ·
                      command {device.live?.gate_cmd_pct != null ? `${fmtNumber(device.live.gate_cmd_pct)}%` : '—'}
                    </p>
                  </CardBody>
                </Card>
              )}

              <Card>
                <CardHeader
                  title="Fault injection"
                  subtitle="Use these controls to rehearse emergency releases or fault conditions."
                />
                <CardBody className="flex flex-wrap gap-2">
                  {canCommand ? (
                    FAULTS.filter((f) => device.kind === 'PLC' || f.id !== 'actuator_jam').map((f) => (
                      <button
                        key={f.id}
                        onClick={() => sendFault(f.id)}
                        disabled={busy}
                        className="rounded-lg border border-line-strong px-3 py-1.5 text-xs text-ink-muted hover:bg-surface-alt hover:text-ink disabled:opacity-40"
                      >
                        {f.label}
                      </button>
                    ))
                  ) : (
                    <p className="text-[11px] text-ink-subtle">Operator access required to inject faults.</p>
                  )}
                </CardBody>
              </Card>
            </div>

            <Card className="lg:col-span-3">
              <CardHeader title="HMI audit" subtitle="Setpoints never write water_observations" />
              <CardBody className="p-0">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-line text-[11px] uppercase tracking-wider text-ink-subtle">
                      <th className="px-4 py-2 text-left">When</th>
                      <th className="px-4 py-2 text-left">Action</th>
                      <th className="px-4 py-2 text-left">Tag</th>
                      <th className="px-4 py-2 text-left">Value</th>
                      <th className="px-4 py-2 text-left">Notes</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y line">
                    {(device.commands || []).map((c: any) => (
                      <tr key={c.id}>
                        <td className="px-4 py-2 text-ink-muted">{fmtDateTime(c.created_at)}</td>
                        <td className="px-4 py-2">
                          <Badge tone="slate">{c.action}</Badge>
                        </td>
                        <td className="px-4 py-2 font-mono text-ink">{c.tag_name}</td>
                        <td className="px-4 py-2 font-mono">{c.value ?? '—'}</td>
                        <td className="px-4 py-2 text-ink-subtle">{c.notes}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </CardBody>
            </Card>
          </div>
        )}
      </div>
    </AppShell>
  )
}
