// The one place that decides which API a build may talk to. Used by
// next.config.js (every production build) and by the prebuild check.
//
// The URL is baked into the static files, so a wrong one cannot be fixed after
// the build. Better to stop here than to publish a dashboard that quietly
// calls the visitor's own computer.

const LOCAL_HOST = /^(localhost|127\.|0\.0\.0\.0|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[::1\])|^[^.]+$/

function apiUrl(env = process.env) {
  const raw = (env.NEXT_PUBLIC_API_BASE_URL || '').trim().replace(/\/+$/, '')
  // Only a build for this computer may use localhost, and it has to say so.
  const local = env.NEXT_PUBLIC_APP_ENV === 'local' && !env.VERCEL
  if (!raw) throw new Error('NEXT_PUBLIC_API_BASE_URL is not set. Set it to the public https address of the API.')
  let url
  try {
    url = new URL(raw)
  } catch {
    throw new Error(`NEXT_PUBLIC_API_BASE_URL is not a valid address: "${raw}"`)
  }
  if (!['http:', 'https:'].includes(url.protocol)) {
    throw new Error(`NEXT_PUBLIC_API_BASE_URL must start with https://, got "${raw}"`)
  }
  if (!local && LOCAL_HOST.test(url.host.replace(/:\d+$/, ''))) {
    throw new Error(
      `NEXT_PUBLIC_API_BASE_URL is "${raw}", which only works on this computer. ` +
        'For a local build set NEXT_PUBLIC_APP_ENV=local.'
    )
  }
  if (!local && url.protocol !== 'https:') {
    throw new Error(`NEXT_PUBLIC_API_BASE_URL must use https outside a local build, got "${raw}"`)
  }
  return raw
}

function appEnv(env = process.env) {
  return env.NEXT_PUBLIC_APP_ENV || env.VERCEL_ENV || 'self-hosted'
}

module.exports = { apiUrl, appEnv }
