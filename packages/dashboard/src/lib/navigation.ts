// packages/dashboard/src/lib/navigation.ts
//
// Nav diet (FE simplification): one home (Water Overview), 8 primary Water
// items, everything else behind a collapsed "More" group. Crop/GeoVision are
// out of the nav entirely (their routes still work by direct URL and stay in
// MODULE_SEGMENT so access checks keep scoping them); the portal launcher is
// demoted to "Modules" and the operator command center lives in More.
// Every label is unique across sections — no more Overview ×4 / Alerts ×3.
import {
  LayoutDashboard,
  Droplets,
  Waves,
  MapIcon,
  Activity,
  LineChart,
  Bell,
  MapPin,
  FileText,
  ScrollText,
  ShieldCheck,
  ShieldAlert,
  BarChart3,
  Gauge,
  Workflow,
  Users,
  AlertTriangle,
  Settings,
  Radio,
  ClipboardList,
  Database,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'

export interface NavItem {
  label: string
  href: string
  icon: LucideIcon
  section: NavSectionId
  /** Water only: 'primary' renders flat, 'more' renders in the collapsed group. */
  group?: 'primary' | 'more'
}

/**
 * 'crop' and 'geo' remain valid section ids for RBAC/access scoping of their
 * (nav-less) routes; they simply have no NAV_SECTIONS entry any more.
 */
export type NavSectionId = 'command' | 'aqua' | 'crop' | 'geo' | 'system' | 'admin'

export interface NavSection {
  id: NavSectionId
  title: string
  accent: string
  items: NavItem[]
}

export const NAV_SECTIONS: NavSection[] = [
  {
    id: 'command',
    title: 'Modules',
    accent: 'text-ink-subtle',
    items: [{ label: 'Modules', href: '/portal', icon: LayoutDashboard, section: 'command' }],
  },
  {
    id: 'aqua',
    title: 'AquaVision · Water',
    accent: 'text-brand',
    items: [
      // Primary 8 — the daily workspace, in task order. Overview is home.
      { label: 'Overview', href: '/water', icon: Droplets, section: 'aqua', group: 'primary' },
      { label: 'Flood Map', href: '/water/flood-map', icon: MapIcon, section: 'aqua', group: 'primary' },
      { label: 'Predictions', href: '/water/predictions', icon: LineChart, section: 'aqua', group: 'primary' },
      { label: 'Alerts', href: '/water/operator/alerts', icon: Bell, section: 'aqua', group: 'primary' },
      { label: 'Soft OT (PLC/RTU)', href: '/water/ot', icon: Radio, section: 'aqua', group: 'primary' },
      { label: 'Indicators', href: '/water/indicators', icon: Activity, section: 'aqua', group: 'primary' },
      { label: 'Regions', href: '/water/regions', icon: MapPin, section: 'aqua', group: 'primary' },
      { label: 'FFD Bulletins', href: '/water/ffd', icon: FileText, section: 'aqua', group: 'primary' },
      // More — operator/analysis routes, kept working, collapsed by default.
      { label: 'Operator Command Center', href: '/water/command-center', icon: LayoutDashboard, section: 'aqua', group: 'more' },
      { label: 'Operations', href: '/water/operator', icon: Workflow, section: 'aqua', group: 'more' },
      { label: 'Operator Assets', href: '/water/operator/assets', icon: Workflow, section: 'aqua', group: 'more' },
      { label: 'My Tasks', href: '/water/operator/tasks', icon: ClipboardList, section: 'aqua', group: 'more' },
      { label: 'Stress Alerts', href: '/water/stress-alerts', icon: AlertTriangle, section: 'aqua', group: 'more' },
      { label: 'Sensors', href: '/water/sensors', icon: Radio, section: 'aqua', group: 'more' },
      { label: 'Station detail', href: '/water/analyst', icon: LineChart, section: 'aqua', group: 'more' },
      { label: 'Surface Water & Drought', href: '/water/surface-water', icon: Waves, section: 'aqua', group: 'more' },
      { label: 'Unusual readings', href: '/water/anomalies', icon: ShieldAlert, section: 'aqua', group: 'more' },
    ],
  },
  {
    id: 'system',
    title: 'System & Reports',
    accent: 'text-warn',
    items: [
      { label: 'Reports', href: '/reports', icon: Gauge, section: 'system' },
      { label: 'System Health', href: '/system', icon: ScrollText, section: 'system' },
      { label: 'Audit Log', href: '/system/audit', icon: Activity, section: 'system' },
      { label: 'My Team', href: '/system/team', icon: Users, section: 'system' },
      { label: 'Portal Access', href: '/system/users', icon: ShieldCheck, section: 'system' },
      { label: 'Access Requests', href: '/system/access-requests', icon: ShieldCheck, section: 'system' },
    ],
  },
  {
    id: 'admin',
    title: 'Admin',
    accent: 'text-warn',
    items: [
      { label: 'Admin Dashboard', href: '/admin', icon: Settings, section: 'admin' },
      { label: 'Pipelines', href: '/admin/pipelines', icon: Workflow, section: 'admin' },
      { label: 'Admin Alerts', href: '/admin/alerts', icon: Bell, section: 'admin' },
      { label: 'Admin Assets', href: '/admin/assets', icon: Gauge, section: 'admin' },
      { label: 'ML Validation', href: '/admin/validation', icon: BarChart3, section: 'admin' },
      { label: 'Model Registry', href: '/admin/registry', icon: Database, section: 'admin' },
      { label: 'Downstream Impact', href: '/admin/impact', icon: MapPin, section: 'admin' },
    ],
  },
]

export const SECTION_ACCENT: Record<NavSectionId, string> = {
  command: 'text-ink-subtle',
  aqua: 'text-brand',
  crop: 'text-ok',
  geo: 'text-ink-muted',
  system: 'text-warn',
  admin: 'text-warn',
}

/** Root path segments that scope a page to its module/portal. */
const MODULE_SEGMENT: Record<string, NavSectionId> = {
  portal: 'command',
  water: 'aqua',
  crop: 'crop',
  geo: 'geo',
  reports: 'system',
  system: 'system',
  admin: 'admin',
}

/** The module/a portal a given path belongs to (or 'command' for the launcher). */
export function moduleForPath(pathname: string): NavSectionId {
  // '/' is the public landing page; the launcher lives at '/portal'.
  if (pathname === '/' || pathname === '') return 'command'
  const first = (pathname.split('/')[1] || '').toLowerCase()
  return MODULE_SEGMENT[first] ?? 'command'
}

/**
 * The sections shown in a portal's sidebar. Isolate the current module:
 * opening /water/* shows ONLY the aqua section; /system/* only system, etc.
 * Nav-less modules (crop/geo, reached by direct URL) fall back to the
 * Modules section so the sidebar is never a dead end.
 */
export function sectionsForPortal(pathname: string): NavSection[] {
  const module = moduleForPath(pathname)
  const sections = NAV_SECTIONS.filter((section) => section.id === module)
  return sections.length ? sections : NAV_SECTIONS.filter((section) => section.id === 'command')
}

export function pathIsActive(pathname: string, href: string): boolean {
  if (href === '/') return pathname === '/'
  return pathname === href || pathname.startsWith(href + '/')
}

/**
 * The single nav item that should read as current.
 *
 * Matching on prefix alone lights up every ancestor: /water/analyst matched
 * both "Overview" (/water) and "Analyst", and /water/operator/assets matched
 * "Operations" as well as "Operator Assets". The most specific match is the
 * real location, so the longest matching href wins — and a page with no nav
 * entry of its own still highlights its closest parent.
 */
export function activeNavHref(pathname: string): string | undefined {
  let best: string | undefined
  for (const section of NAV_SECTIONS) {
    for (const item of section.items) {
      if (!pathIsActive(pathname, item.href)) continue
      if (best === undefined || item.href.length > best.length) best = item.href
    }
  }
  return best
}

export function findSectionForPath(pathname: string): NavSection | undefined {
  if (pathname === '/portal') return NAV_SECTIONS[0]
  const href = activeNavHref(pathname)
  if (!href) return undefined
  return NAV_SECTIONS.find((section) => section.items.some((item) => item.href === href))
}

export function findActiveItem(pathname: string): NavItem | undefined {
  const href = activeNavHref(pathname)
  if (!href) return undefined
  for (const section of NAV_SECTIONS) {
    const item = section.items.find((candidate) => candidate.href === href)
    if (item) return item
  }
  return undefined
}
