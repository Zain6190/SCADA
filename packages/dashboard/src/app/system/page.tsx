// packages/dashboard/src/app/system/page.tsx
// AquaVision System Health - service uptime, alert state.
'use client'

import type { ReactNode } from 'react'
import { Cpu, Server, Bell, BellRing } from 'lucide-react'
import { AppShell } from '@/components/shell/app-shell'
import { PageHeader } from '@/components/ui/page-header'
import { Card, CardHeader, CardBody } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { KpiCard } from '@/components/ui/kpi'
import { Spinner, ErrorState, EmptyState } from '@/components/ui/state'
import { ProgressBar } from '@/components/ui/progress'
import { useWaterOverview, useAlertSummary } from '@/features/water/hooks'
import { fmtNumber } from '@/lib/format'

const AMBER = 'bg-warn-soft text-warn'


export default function SystemHealthPage() {
  const overview = useWaterOverview()
  const alertsQuery = useAlertSummary()

  const serviceOnline = Boolean(overview.data)
  const byStatus = alertsQuery.data?.by_status ?? {}
  const alertTotal = Object.values(byStatus).reduce((sum, n) => sum + n, 0)
  const statusCount = (status: string) => byStatus[status] ?? 0

  return (
    <AppShell>
      <div className="space-y-6">
        <PageHeader
          title="System Health"
          description="Status of the AquaVision backend, databases, and processing pipeline."
          icon={<Cpu className="h-6 w-6" />}
          accent={AMBER}
          badge={
            <Badge tone={serviceOnline ? 'emerald' : 'red'}>
              {serviceOnline ? 'Service online' : 'Unreachable'}
            </Badge>
          }
        />

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <KpiCard
            label="Backend Service"
            value={serviceOnline ? 'Online' : 'Unreachable'}
            detail="AquaVision overview endpoint"
            icon={Server}
            accent={serviceOnline ? 'bg-ok-soft text-ok' : 'bg-crit-soft text-crit'}
          />
          <KpiCard
            label="Regions Monitored"
            value={overview.data?.regions_monitored ?? '—'}
            detail="Active monitoring scope"
            icon={Cpu}
            accent={AMBER}
          />
          <KpiCard
            label="Open Alerts"
            value={alertsQuery.data?.open ?? '—'}
            detail={`${statusCount('NEW')} new · ${statusCount('ESCALATED')} escalated`}
            icon={Bell}
            accent={AMBER}
          />
          <KpiCard
            label="Data Sources"
            value={5}
            detail="IRSA · FFD · Kaggle · Sensor · Synthetic"
            icon={Server}
            accent="bg-brand-soft text-brand"
          />
        </div>

        <div className="grid gap-6 lg:grid-cols-2">
          <Card>
            <CardHeader
              title="Service Status"
              subtitle="Core components of the AquaVision platform"
              icon={<Server className="h-5 w-5" />}
              accent={AMBER}
            />
            <CardBody className="space-y-3">
              <ServiceRow
                name="AquaVision API"
                detail="REST data & analytics service"
                badge={<Badge tone={serviceOnline ? 'emerald' : 'red'}>{serviceOnline ? 'Online' : 'Offline'}</Badge>}
              />
              <ServiceRow
                name="PostGIS Database"
                detail="Spatial + time-series data store"
                badge={
                  <Badge tone={alertTotal ? 'emerald' : 'red'}>
                    {alertTotal ? 'Online' : 'Offline'}
                  </Badge>
                }
              />
              <ServiceRow
                name="ML Pipeline"
                detail="XGBoost flood prediction models"
                badge={<Badge tone="violet">38 models</Badge>}
              />
            </CardBody>
          </Card>

          <Card>
            <CardHeader
              title="Alert Status"
              subtitle="Distribution across the alert lifecycle"
              icon={<BellRing className="h-5 w-5" />}
              accent={AMBER}
              action={<Badge tone="slate">{fmtNumber(alertTotal, 0)} total</Badge>}
            />
            <CardBody className="p-0">
              {alertsQuery.isPending ? (
                <div className="p-8"><Spinner label="Loading alerts" /></div>
              ) : alertsQuery.isError ? (
                <div className="p-8">
                  <ErrorState title="Alert queue unavailable" onRetry={() => alertsQuery.refetch()} />
                </div>
              ) : alertTotal === 0 ? (
                <div className="p-8">
                  <EmptyState title="No alerts tracked" message="The anomaly pipeline has not emitted events." />
                </div>
              ) : (
                <div className="space-y-5 p-5">
                  {(
                    [
                      ['NEW', statusCount('NEW'), 'amber'],
                      ['ACKNOWLEDGED', statusCount('ACKNOWLEDGED'), 'sky'],
                      ['INVESTIGATING', statusCount('INVESTIGATING'), 'violet'],
                      ['ESCALATED', statusCount('ESCALATED'), 'red'],
                      ['RESOLVED', statusCount('RESOLVED') + statusCount('AUTO_RESOLVED'), 'emerald'],
                    ] as const
                  ).map(([label, count, color]) => (
                    <div key={label}>
                      <div className="mb-1.5 flex items-center justify-between text-xs">
                        <span className="text-ink-muted">{label}</span>
                        <span className="font-mono text-ink-muted">{count}</span>
                      </div>
                      <ProgressBar value={count} max={alertTotal} color={color} />
                    </div>
                  ))}
                </div>
              )}
            </CardBody>
          </Card>
        </div>
      </div>
    </AppShell>
  )
}

function ServiceRow({
  name,
  detail,
  badge,
}: {
  name: string
  detail: string
  badge: ReactNode
}) {
  return (
    <div className="flex items-center justify-between gap-4 rounded-xl border border-line bg-canvas p-3">
      <div className="min-w-0">
        <p className="text-sm font-medium text-ink">{name}</p>
        <p className="text-[11px] text-ink-subtle">{detail}</p>
      </div>
      {badge}
    </div>
  )
}
