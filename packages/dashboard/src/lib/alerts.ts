// Statuses that mean nobody has to act any more (same list as the server).
const CLOSED = new Set(['RESOLVED', 'AUTO_RESOLVED', 'FALSE_OR_INVALID_DATA'])

export function isOpenAlert(alert: { status?: string | null }): boolean {
  return !CLOSED.has((alert.status ?? '').toUpperCase())
}
