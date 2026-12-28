'use client'

import { useEffect, useRef, useState, Suspense } from 'react'
import Link from 'next/link'
import { useSearchParams, useRouter } from 'next/navigation'
import { Radio } from 'lucide-react'
import { AppShell } from '@/components/shell/app-shell'
import { PageHeader } from '@/components/ui/page-header'
import { Card, CardHeader, CardBody } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Spinner, ErrorState, EmptyState } from '@/components/ui/state'
import { waterApi } from '@/features/water/api'
import { DayBar, shownFlow, stationState, useOtReplay } from '@/features/water/ot-replay'
import { useAuth } from '@/context/AuthContext'
import { PERMISSIONS } from '@/lib/permissions'
import { fmtNumber } from '@/lib/format'

export default function SoftOtPage() {
  return (
    <Suspense fallback={null}>
      <SoftOtContent />
    </Suspense>
  )
}

const STEPS = [
  ['Pick a day', 'Every station shows what IRSA or FFD reported that day.'],
  ['Try a what-if', 'Open a station. Close its gate, add flood water, or cut its signal.'],
  ['See the effect', 'Move the simulator on, then open the Flood Map to see the districts below.'],
]

const flow = (v: number | null) => (v == null ? '—' : fmtNumber(v, 0))

function SoftOtContent() {
  const router = useRouter()
  const focusAsset = Number(useSearchParams().get('asset') || 0)
  const { hasPermission } = useAuth()
  const canCommand = hasPermission(PERMISSIONS.AQUAVISION_ACKNOWLEDGE_ALERT)
  const [devices, setDevices] = useState<Record<number, { id: number; name: string }>>({})
  const replay = useOtReplay((id) => devices[id]?.name ?? 'a station')
  const { view, error, refresh } = replay
  const asked = useRef(false)

  // Names and links never change while the page is open, so one load is enough.
  useEffect(() => {
    if (asked.current) return
    asked.current = true
    const load = (left: number) => {
      waterApi
        .getOtDevices()
        .then((list) => setDevices(Object.fromEntries(list.map((d) => [d.asset_id, { id: d.id, name: d.asset_name }]))))
        .catch(() => left > 0 && setTimeout(() => load(left - 1), 4000))
    }
    load(3)
  }, [])

  return (
    <AppShell>
      <div className="space-y-6">
        <PageHeader
          title="Soft OT: dam and barrage simulator"
          simulation
          description="Practise with a software copy of the control equipment at 11 stations. Nothing here can move a real gate or change an official reading."
          icon={<Radio className="h-6 w-6" />}
        />

        <ol className="grid gap-4 sm:grid-cols-3">
          {STEPS.map(([title, text], i) => (
            <li key={title} className="flex gap-3">
              <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-brand-soft text-sm font-semibold text-brand">
                {i + 1}
              </span>
              <div>
                <p className="text-sm font-semibold text-ink">{title}</p>
                <p className="text-sm text-ink-muted">{text}</p>
              </div>
            </li>
          ))}
        </ol>

        {error ? (
          <ErrorState message={error} onRetry={() => refresh().catch(() => {})} />
        ) : !view ? (
          <Spinner label="Loading the simulator" />
        ) : (
          <>
            <DayBar replay={replay} canCommand={canCommand} />
            <Card>
              <CardHeader title="Stations" subtitle="Open a station to try a what-if. Flows are in cusecs." />
              <CardBody className="p-0">
                {view.assets.length === 0 ? (
                  <EmptyState title="No stations" message="The simulator has no stations loaded." />
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-sm">
                      <thead>
                        <tr className="border-b border-line text-left text-caption text-ink-subtle">
                          <th className="px-4 py-3 font-medium">Station</th>
                          <th className="px-4 py-3 text-right font-medium">Water level</th>
                          <th className="px-4 py-3 text-right font-medium">Water in</th>
                          <th className="px-4 py-3 text-right font-medium">Water released</th>
                          <th className="px-4 py-3 text-right font-medium">Gate open</th>
                          <th className="px-4 py-3 font-medium">Signal</th>
                          <th className="px-4 py-3 font-medium">Showing</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-line">
                        {view.assets.map((s) => {
                          const v = shownFlow(s)
                          const state = stationState(s)
                          const device = devices[s.asset_id]
                          const href = device ? `/water/ot/${device.id}` : null
                          return (
                            <tr
                              key={s.asset_id}
                              onClick={() => href && router.push(href)}
                              className={`${href ? 'cursor-pointer' : ''} hover:bg-surface-alt ${focusAsset === s.asset_id ? 'bg-brand-soft' : ''}`}
                            >
                              <td className="px-4 py-3">
                                {href ? (
                                  <Link href={href} onClick={(e) => e.stopPropagation()} className="font-semibold text-brand hover:underline">
                                    {device.name}
                                  </Link>
                                ) : (
                                  <span className="font-semibold text-ink">{s.device_code}</span>
                                )}
                                <span className="block text-caption text-ink-subtle">
                                  {s.kind === 'PLC' ? 'Gate control (PLC)' : 'Measuring only (RTU)'}
                                </span>
                              </td>
                              <td className="px-4 py-3 text-right tabular-nums text-ink">
                                {v.level == null ? '—' : `${fmtNumber(v.level, 1)} ft`}
                              </td>
                              <td className="px-4 py-3 text-right tabular-nums text-ink">{flow(v.inflow)}</td>
                              <td className="px-4 py-3 text-right tabular-nums text-ink">{flow(v.outflow)}</td>
                              <td className="px-4 py-3 text-right tabular-nums text-ink">
                                {v.gate == null ? '—' : `${fmtNumber(v.gate, 0)}%`}
                              </td>
                              <td className="px-4 py-3">
                                <Badge tone={s.comms_ok ? 'ok' : 'crit'}>{s.comms_ok ? 'Connected' : 'Lost'}</Badge>
                              </td>
                              <td className="px-4 py-3">
                                <Badge tone={state.tone}>{state.label}</Badge>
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
            <p className="max-w-[80ch] text-sm text-ink-muted">
              <strong className="font-semibold text-ink">Signal</strong> is the link between a station and the control room
              (comms). When it is lost, the last reading stays on screen and should not be trusted. A dash means the report
              does not give that number.
            </p>
          </>
        )}
      </div>
    </AppShell>
  )
}
