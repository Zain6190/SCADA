// Unusual readings: stations against their own last 30 days, and rainfall by
// region against normal.
'use client'

import { useState } from 'react'
import { ShieldAlert } from 'lucide-react'
import { AppShell } from '@/components/shell/app-shell'
import { PageHeader } from '@/components/ui/page-header'
import { RestrictedState } from '@/components/ui/state'
import { useAuth } from '@/context/AuthContext'
import { canSeeAnalysis } from '@/lib/permissions'
import { StationsTab } from './stations-tab'
import { RainfallTab } from './rainfall-tab'

const TABS = [
  ['stations', 'Dams and rivers'],
  ['rainfall', 'Rainfall by region'],
] as const

export default function UnusualReadingsPage() {
  const { user } = useAuth()
  const [tab, setTab] = useState<(typeof TABS)[number][0]>('stations')

  return (
    <AppShell>
      <div className="space-y-6">
        <PageHeader
          title="Unusual readings"
          sources={tab === 'stations' ? ['irsa', 'ffd'] : ['wai']}
          description="Shows where today's water is clearly different from usual. Unusual does not mean dangerous: it means look at this one first."
          icon={<ShieldAlert className="h-6 w-6" />}
        />
        {!canSeeAnalysis(user?.permissions) ? (
          <RestrictedState
            title="Analyst access required"
            message="This page is for Analyst roles and above. Ask an administrator to upgrade your access."
          />
        ) : (
          <>
            <div className="flex w-fit rounded-lg border border-line bg-surface p-1">
              {TABS.map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  aria-pressed={tab === key}
                  onClick={() => setTab(key)}
                  className={`rounded-md px-4 py-1.5 text-sm font-medium transition-colors ${
                    tab === key ? 'bg-brand-soft text-brand' : 'text-ink-muted hover:text-ink'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
            {tab === 'stations' ? <StationsTab /> : <RainfallTab />}
          </>
        )}
      </div>
    </AppShell>
  )
}
