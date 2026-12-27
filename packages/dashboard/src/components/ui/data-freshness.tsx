// packages/dashboard/src/components/ui/data-freshness.tsx
// The only place that may say "Live". The status comes from the server, which
// judges each source by its own bulletin date or satellite month.
'use client'

import { cn } from '@/lib/utils'
import { fmtDateTime, timeAgo } from '@/lib/format'
import { Badge } from '@/components/ui/badge'
import { useFreshness } from '@/features/water/hooks'
import type { FreshnessStatus, SourceKey } from '@/features/water/types'

const STATUS: Record<FreshnessStatus, { tone: 'ok' | 'amber' | 'red' | 'slate'; text: string }> = {
  LIVE: { tone: 'ok', text: 'Live' },
  DELAYED: { tone: 'amber', text: 'Delayed' },
  STALE: { tone: 'red', text: 'STALE' },
  UNKNOWN: { tone: 'slate', text: 'Unknown' },
}

export function DataFreshness({
  sources,
  simulation,
  updatedAt,
  className,
}: {
  sources?: SourceKey[]
  simulation?: boolean
  updatedAt?: string | Date | null
  className?: string
}) {
  if (!simulation && !sources?.length && !updatedAt) return null
  return (
    <div className={cn('flex flex-wrap items-center gap-x-4 gap-y-1.5', className)}>
      {simulation && (
        <span className="flex items-center gap-2">
          <Badge tone="slate">Simulation</Badge>
          <span className="text-caption text-ink-subtle">Not measured data</span>
        </span>
      )}
      {!!sources?.length && <SourceStatuses sources={sources} />}
      {updatedAt && <span className="text-caption text-ink-subtle">Updated {timeAgo(updatedAt)}</span>}
    </div>
  )
}

function SourceStatuses({ sources }: { sources: SourceKey[] }) {
  const { data, isPending } = useFreshness()
  if (!data) {
    return (
      <span className="text-caption text-ink-subtle">
        {isPending ? 'Checking data age…' : 'Data age unknown: the server did not answer'}
      </span>
    )
  }
  return (
    <>
      {data.sources
        .filter((source) => sources.includes(source.key))
        .map((source) => {
          const status = STATUS[source.status] ?? STATUS.UNKNOWN
          return (
            <span key={source.key} className="flex items-center gap-2">
              <Badge tone={status.tone}>
                {source.label} · {status.text}
              </Badge>
              <span className="text-caption text-ink-subtle">
                {source.period}
                {source.last_fetch_at && ` · last fetch ${fmtDateTime(source.last_fetch_at)}`}
              </span>
            </span>
          )
        })}
    </>
  )
}
