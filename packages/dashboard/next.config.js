const { execSync } = require('child_process')
const { PHASE_PRODUCTION_BUILD } = require('next/constants')
const { apiUrl, appEnv } = require('./api-url')

function commit() {
  const sha = process.env.VERCEL_GIT_COMMIT_SHA || process.env.GITHUB_SHA || process.env.GIT_SHA
  if (sha) return sha.slice(0, 7)
  try {
    return execSync('git rev-parse --short=7 HEAD', { stdio: ['ignore', 'pipe', 'ignore'] }).toString().trim()
  } catch {
    return 'unknown' // a Docker build has no .git; pass GIT_SHA
  }
}

module.exports = (phase) => {
  if (phase === PHASE_PRODUCTION_BUILD) apiUrl() // throws on a missing or wrong address

  /** @type {import('next').NextConfig} */
  return {
    reactStrictMode: true,
    // Static export to out/ - the Dockerfile serves that directory via nginx.
    // Without this, next build only writes .next/ and any stale out/ folder
    // copied into the image keeps being served.
    output: 'export',
    images: {
      unoptimized: true,
    },
    trailingSlash: true,
    env: {
      APP_VERSION: `v${require('./package.json').version} (${commit()})`,
      APP_ENV: phase === PHASE_PRODUCTION_BUILD ? appEnv() : 'development',
    },
  }
}
