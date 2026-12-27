// Runs before every `npm run build`. The address must be allowed, and on Vercel
// it must also answer as the AquaVision API: a well-formed but wrong address
// would otherwise publish a dashboard with no data.
const { apiUrl } = require('../api-url')

const TRIES = 4
const WAIT_MS = 5000

async function main() {
  const base = apiUrl()
  if (!process.env.VERCEL || process.env.SKIP_API_CHECK === '1') {
    console.log(`API: ${base}`)
    return
  }
  let reason
  for (let i = 1; i <= TRIES; i++) {
    try {
      const res = await fetch(`${base}/health/live`, { signal: AbortSignal.timeout(15000) })
      const body = await res.json().catch(() => null)
      if (res.ok && body?.status === 'alive') {
        console.log(`API answers: ${base}`)
        return
      }
      reason = `answered ${res.status}, but not as the AquaVision API`
    } catch (error) {
      reason = error.cause?.code || error.name
    }
    if (i < TRIES) await new Promise((resolve) => setTimeout(resolve, WAIT_MS))
  }
  throw new Error(
    `${base}/health/live: ${reason}. Fix NEXT_PUBLIC_API_BASE_URL, or set ` +
      'SKIP_API_CHECK=1 to build while the API is down.'
  )
}

main().catch((error) => {
  console.error(`\nBuild stopped: ${error.message}\n`)
  process.exit(1)
})
