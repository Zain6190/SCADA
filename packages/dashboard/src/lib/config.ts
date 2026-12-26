// packages/dashboard/src/lib/config.ts
export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  'http://127.0.0.1:8100'

export const PKT_OFFSET_MS = 5 * 60 * 60 * 1000

// The data changes every 6 hours at most (daily for IRSA), and every refresh
// spends Neon's 5 GB monthly transfer. Actions in the UI still refresh at once.
export const REFRESH_INTERVAL = 5 * 60_000