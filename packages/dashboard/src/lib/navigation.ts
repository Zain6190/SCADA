// packages/dashboard/src/lib/navigation.ts
import {
  LayoutDashboard,
  Droplets,
  Waves,
  Sprout,
  Satellite,
  MapIcon,
  Activity,
  LineChart,
  Bell,
  MapPin,
  FileText,
  Cpu,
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
  group?: string
}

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
    title: 'Command',
    accent: 'text-ink-subtle',
    items: [{ label: 'Command Center', href: '/portal', icon: LayoutDashboard, section: 'command' }],
  },
  {
    id: 'aqua',
    title: 'AquaVision · Water',
    accent: 'text-brand',
    items: [
      { label: 'Command Center', href: '/water/command-center', icon: LayoutDashboard, section: 'aqua', group: 'Operational' },
      { label: 'Operations', href: '/water/operator', icon: Workflow, section: 'aqua', group: 'Operational' },
      { label: 'Assets', href: '/water/operator/assets', icon: Workflow, section: 'aqua', group: 'Operational' },
      { label: 'Alerts', href: '/water/operator/alerts', icon: Bell, section: 'aqua', group: 'Operational' },
      { label: 'My Tasks', href: '/water/operator/tasks', icon: ClipboardList, section: 'aqua', group: 'Operational' },
      { label: 'Stress Alerts', href: '/water/stress-alerts', icon: AlertTriangle, section: 'aqua', group: 'Operational' },
      { label: 'Sensors', href: '/water/sensors', icon: Radio, section: 'aqua', group: 'Operational' },
      { label: 'Soft OT (PLC/RTU)', href: '/water/ot', icon: Radio, section: 'aqua', group: 'Operational' },
      { label: 'Overview', href: '/water', icon: Droplets, section: 'aqua', group: 'Analysis' },
      { label: 'Analyst', href: '/water/analyst', icon: LineChart, section: 'aqua', group: 'Analysis' },
      { label: 'Indicators', href: '/water/indicators', icon: Activity, section: 'aqua', group: 'Analysis' },
      { label: 'Surface Water & Drought', href: '/water/surface-water', icon: Waves, section: 'aqua', group: 'Analysis' },
      { label: 'Regions', href: '/water/regions', icon: MapPin, section: 'aqua', group: 'Analysis' },
      { label: 'Predictions', href: '/water/predictions', icon: LineChart, section: 'aqua', group: 'Analysis' },
      { label: 'Anomalies', href: '/water/anomalies', icon: ShieldAlert, section: 'aqua', group: 'Analysis' },
      { label: 'FFD Bulletins', href: '/water/ffd', icon: FileText, section: 'aqua', group: 'Analysis' },
      { label: 'Live Map', href: '/water/map', icon: MapIcon, section: 'aqua', group: 'Maps' },
      { label: 'Flood Map', href: '/water/flood-map', icon: MapIcon, section: 'aqua', group: 'Maps' },
    ],
  },
  {
    id: 'crop',
    title: 'Crop Yield · Agriculture',
    accent: 'text-ok',
    items: [
      { label: 'Overview', href: '/crop', icon: Sprout, section: 'crop' },
      { label: 'Historical Yield', href: '/crop/historical', icon: BarChart3, section: 'crop' },
      { label: 'Regional Forecast', href: '/crop/regions', icon: MapIcon, section: 'crop' },
    ],
  },
  {
    id: 'geo',
    title: 'GeoVision · Remote Sensing',
    accent: 'text-ink-muted',
    items: [
      { label: 'Overview', href: '/geo', icon: Satellite, section: 'geo' },
      { label: 'NDVI Analysis', href: '/geo/ndvi', icon: Activity, section: 'geo' },
      { label: 'Regional Index', href: '/geo/regions', icon: MapIcon, section: 'geo' },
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
      { label: 'Dashboard', href: '/admin', icon: Settings, section: 'admin' },
      { label: 'Pipelines', href: '/admin/pipelines', icon: Workflow, section: 'admin' },
      { label: 'Alerts', href: '/admin/alerts', icon: Bell, section: 'admin' },
      { label: 'Assets', href: '/admin/assets', icon: Gauge, section: 'admin' },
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
 * opening /water/* shows ONLY the aqua section; /geo/* shows only geo, etc.
 */
export function sectionsForPortal(pathname: string): NavSection[] {
  const module = moduleForPath(pathname)
  return NAV_SECTIONS.filter((section) => section.id === module)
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
 * "Operations" as well as "Assets". The most specific match is the real
 * location, so the longest matching href wins — and a page with no nav entry
 * of its own still highlights its closest parent.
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
  return NAV_SECTIONS.find((section) =>
    section.items.some((item) => pathIsActive(pathname, item.href))
  )
}

export function findActiveItem(pathname: string): NavItem | undefined {
  for (const section of NAV_SECTIONS) {
    for (const item of section.items) {
      if (pathIsActive(pathname, item.href)) return item
    }
  }
  return undefined
}