// packages/dashboard/src/lib/config.ts
// The only place that reads the API address. A production build without a valid
// one is refused (see api-url.js), so the localhost default is for `next dev`.
export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL ||
  (process.env.NODE_ENV === 'development' ? 'http://127.0.0.1:8100' : '')
).replace(/\/+$/, '')

export const APP_VERSION = process.env.APP_VERSION ?? 'unknown'
export const APP_ENV = process.env.APP_ENV ?? 'unknown'

export const PKT_OFFSET_MS = 5 * 60 * 60 * 1000

// The data changes every 6 hours at most (daily for IRSA), and every refresh
// spends Neon's 5 GB monthly transfer. Actions in the UI still refresh at once.
export const REFRESH_INTERVAL = 5 * 60_000