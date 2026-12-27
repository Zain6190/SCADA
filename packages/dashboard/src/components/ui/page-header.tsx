// packages/dashboard/src/components/ui/page-header.tsx
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { DataFreshness } from '@/components/ui/data-freshness'
import type { SourceKey } from '@/features/water/types'

export function PageHeader({
  title,
  description,
  badge,
  icon,
  action,
  sources,
  simulation,
  updatedAt,
  accent = 'bg-brand-soft text-brand',
  className,
}: {
  title: string
  description?: ReactNode
  badge?: ReactNode
  icon?: ReactNode
  action?: ReactNode
  /** Real sources behind this page; each shows its own age. */
  sources?: SourceKey[]
  /** The page shows invented or simulated numbers. */
  simulation?: boolean
  /** For records such as reports or the audit log, not for measured data. */
  updatedAt?: string | Date | null
  accent?: string
  className?: string
}) {
  return (
    <div
      className={cn(
        // A rule under the header separates it from the data below on every
        // page, so pages stop adding their own divider.
        'flex flex-col gap-3 border-b border-line pb-5 sm:flex-row sm:items-start sm:justify-between',
        className
      )}
    >
      <div className="flex items-start gap-3">
        {icon && (
          <div className={cn('hidden h-10 w-10 shrink-0 items-center justify-center rounded sm:flex', accent)}>
            {icon}
          </div>
        )}
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-h2 font-semibold tracking-[-0.025em] text-ink sm:text-h1">{title}</h1>
            {badge}
          </div>
          {description && <p className="mt-1 max-w-[80ch] text-sm text-ink-muted">{description}</p>}
          <DataFreshness className="mt-2" sources={sources} simulation={simulation} updatedAt={updatedAt} />
        </div>
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  )
}
