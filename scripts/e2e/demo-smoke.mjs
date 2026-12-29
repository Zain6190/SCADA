// End-to-end smoke test of the defence demo path, in a real headless browser.
//
// No npm dependencies: Node >= 22 (built-in fetch/WebSocket) drives an installed
// Chrome or Edge over the DevTools protocol. Logs in through the real login form,
// then visits each demo page and FAILS (exit 1) if a page:
//   - bounces to /login or shows the wrong heading
//   - gets an API 5xx / 401 / 403, or throws an uncaught JS exception
//   - shows an error banner ("Something went wrong", "Could not load", ...)
//   - misses its page-specific content (map canvas, forecast rows, ...)
//
//   node scripts/e2e/demo-smoke.mjs            (or .\scripts\ibcp.ps1 ui)
// Env: UI_URL (http://localhost:3000), E2E_USER / E2E_PASS (admin / admin123),
//      E2E_TIMEOUT ms per page (45000), E2E_OUT screenshot dir (e2e-results),
//      BROWSER path to chrome/msedge.
import { spawn } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const UI = (process.env.UI_URL || 'http://localhost:3000').replace(/\/$/, '')
const USER = process.env.E2E_USER || 'admin'
const PASS = process.env.E2E_PASS || 'admin123'
const PAGE_TIMEOUT = +(process.env.E2E_TIMEOUT || 45000)
const OUT = process.env.E2E_OUT || 'e2e-results'

// The demo path, in presentation order.
const STEPS = [
  { route: '/water', heading: 'AquaVision Overview' },
  { route: '/water/command-center', heading: 'Command Center' },
  { route: '/water/flood-map', heading: 'Flood Arrival Map', selector: '.leaflet-container' },
  { route: '/water/analyst', heading: 'Station detail', text: /3-day/ },
  { route: '/water/operator', heading: 'Water Operations Console' },
  { route: '/water/operator/alerts', heading: 'Operational Alerts', text: /open alert|No open alerts/i },
  { route: '/water/predictions', heading: 'Predictions' },
  { route: '/water/anomalies', heading: 'Unusual readings' },
  { route: '/water/ot', heading: 'Soft OT: dam and barrage simulator' },
  { route: '/system/users', heading: 'Portal Access', text: /admin/i },
  { route: '/admin/pipelines', heading: 'Pipeline Status' },
]
const ERROR_BANNER = /something went wrong|could not load|failed to load|application error/i

const BROWSERS = [
  process.env.BROWSER,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  '/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser',
].filter(Boolean)
const browserPath = BROWSERS.find((p) => existsSync(p))
if (!browserPath) { console.error('No Chrome/Edge found; set BROWSER=<path>'); process.exit(2) }

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const port = 9300 + Math.floor(Math.random() * 500)
mkdirSync(OUT, { recursive: true })
const browser = spawn(browserPath, ['--headless=new', `--remote-debugging-port=${port}`,
  `--user-data-dir=${mkdtempSync(join(tmpdir(), 'e2e-'))}`, '--window-size=1440,900',
  '--disable-gpu', '--no-first-run', 'about:blank'], { stdio: 'ignore' })
const quit = (code) => { try { browser.kill() } catch {} process.exit(code) }

let target
for (let i = 0; i < 60 && !target; i++) {
  await sleep(250)
  try { target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === 'page') } catch {}
}
if (!target) { console.error('Browser did not start'); quit(2) }

const ws = new WebSocket(target.webSocketDebuggerUrl)
await new Promise((r) => ws.addEventListener('open', r))
let seq = 0
const pending = new Map()
let problems = []
ws.addEventListener('message', (e) => {
  const m = JSON.parse(e.data)
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return }
  const p = m.params
  if (m.method === 'Network.responseReceived' && p.type !== 'Document') {
    const { status, url } = p.response
    const path = url.replace(/^https?:\/\/[^/]+/, '')
    if (status >= 500 || status === 401 || status === 403) problems.push(`API ${status} ${path}`)
  }
  if (m.method === 'Runtime.exceptionThrown') {
    problems.push(`JS exception: ${(p.exceptionDetails.exception?.description ?? p.exceptionDetails.text).split('\n')[0]}`)
  }
})
const send = (method, params = {}) => new Promise((resolve) => {
  const id = ++seq; pending.set(id, resolve); ws.send(JSON.stringify({ id, method, params }))
})
const evalJs = async (expression) =>
  (await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })).result?.result?.value
const screenshot = async (name) => {
  const shot = await send('Page.captureScreenshot', { format: 'png' })
  if (shot.result?.data) writeFileSync(join(OUT, `${name}.png`), Buffer.from(shot.result.data, 'base64'))
}

await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false })
await send('Page.enable'); await send('Network.enable'); await send('Runtime.enable')

// ── Login through the real form ────────────────────────────────────────────
const t0 = Date.now()
let loggedIn = false
for (let attempt = 0; attempt < 3 && !loggedIn; attempt++) {
  await send('Page.navigate', { url: `${UI}/login/` })
  for (let i = 0; i < 30; i++) { await sleep(1000); if (await evalJs("!!document.getElementById('password')")) break }
  await sleep(1000)
  await evalJs(`(() => {
    const set = (el, v) => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, v); el.dispatchEvent(new Event('input', { bubbles: true })) }
    set(document.getElementById('username'), ${JSON.stringify(USER)})
    set(document.getElementById('password'), ${JSON.stringify(PASS)})
    document.querySelector('button[type=submit]').click() })()`)
  for (let i = 0; i < 45; i++) {
    await sleep(1000)
    if (await evalJs("!!sessionStorage.getItem('access_token') && !location.pathname.startsWith('/login')")) { loggedIn = true; break }
  }
}
const results = [{ step: 'login', ok: loggedIn, secs: (Date.now() - t0) / 1000, notes: loggedIn ? [] : ['login did not complete'] }]
if (!loggedIn) await screenshot('login')

// ── Demo pages ─────────────────────────────────────────────────────────────
for (const step of loggedIn ? STEPS : []) {
  problems = []
  const started = Date.now()
  await send('Page.navigate', { url: `${UI}${step.route}/` })
  let state = null
  while (Date.now() - started < PAGE_TIMEOUT) {
    await sleep(1000)
    state = await evalJs(`JSON.stringify({
      path: location.pathname,
      h1: document.querySelector('h1')?.textContent?.trim() ?? '',
      spinners: document.querySelectorAll('.animate-spin').length,
      body: document.body?.innerText ?? '',
      hasSelector: ${step.selector ? `!!document.querySelector(${JSON.stringify(step.selector)})` : 'true'},
    })`).then((s) => (s ? JSON.parse(s) : null))
    const settled = state && state.h1.includes(step.heading) && state.spinners === 0 && state.hasSelector &&
      (!step.text || step.text.test(state.body))
    if (settled || state?.path.startsWith('/login')) break
  }
  await sleep(1500) // let trailing requests land
  const notes = [...new Set(problems)]
  if (!state) notes.push('page did not respond')
  else {
    if (state.path.startsWith('/login')) notes.push('redirected to login')
    if (!state.h1.includes(step.heading)) notes.push(`heading "${state.h1}" (expected "${step.heading}")`)
    if (!state.hasSelector) notes.push(`missing ${step.selector}`)
    if (step.text && !step.text.test(state.body)) notes.push(`missing text ${step.text}`)
    const banner = state.body.split('\n').find((line) => ERROR_BANNER.test(line))
    if (banner) notes.push(`error shown: "${banner.trim().slice(0, 100)}"`)
    if (state.spinners > 0) notes.push(`still loading after ${PAGE_TIMEOUT / 1000}s`)
  }
  const ok = notes.length === 0
  results.push({ step: step.route, ok, secs: (Date.now() - started) / 1000, notes })
  await screenshot(step.route.replace(/\//g, '_').replace(/^_/, ''))
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${step.route.padEnd(26)} ${((Date.now() - started) / 1000).toFixed(1).padStart(5)}s  ${notes.join('; ')}`)
}

ws.close()
const failed = results.filter((r) => !r.ok)
writeFileSync(join(OUT, 'report.json'), JSON.stringify(results, null, 2))
console.log(`\n${results.length - failed.length}/${results.length} steps passed. Screenshots: ${OUT}`)
if (!loggedIn) console.log('FAIL  login: ' + results[0].notes.join('; '))
quit(failed.length ? 1 : 0)
