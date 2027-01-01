// Only the coordinator binds Playwright CLI. No Chrome debugging port or shell.
const { chromium } = require('playwright')
const { execFile } = require('node:child_process')
const { promisify } = require('node:util')
const fs = require('node:fs/promises')
const readline = require('node:readline')
const { randomUUID, randomInt } = require('node:crypto')
const exec = promisify(execFile)
const network = require('./desktop-network.cjs').policy(process.env.ORIGINS || '')
const { allowed } = network
const session = 'desk-' + randomUUID()

// Bind only for one read operation. A failed detach must stop this worker before
// the controller can grant input to a human. No user text enters CLI arguments.
async function cliRead(browser, action) {
  const file = action === 'snapshot' ? 'state.yml' : 'screen.png'
  const cli = async (...args) => {
    const { stdout } = await exec('playwright-cli', ['-s=' + session, ...args], { timeout: 5000 })
    if (stdout.includes('### Error')) throw Error()
  }
  await browser.bind(session, { workspaceDir: process.cwd() })
  try {
    await cli('attach', session)
    try {
      await cli(action, '--filename=' + file)
      return await fs.readFile(file)
    } finally {
      try {
        await cli('detach')
      } catch {
        process.exit(1)
      }
    }
  } finally {
    // A failed unbind leaves the CLI connection state unknown.
    try {
      await browser.unbind()
    } catch {
      process.exit(1)
    }
    await fs.rm(file, { force: true })
    await fs.rm('.playwright-cli', { recursive: true, force: true })
  }
}

async function main() {
  const proxy = await network.listen()
  const browser = await chromium.launch({
    channel: 'chrome',
    headless: false,
    // Docker 默认策略限制 Chrome 创建命名空间。仅在隔离测试容器中使用。
    chromiumSandbox: false,
    proxy: { server: `http://127.0.0.1:${proxy.address().port}`, bypass: '<-loopback>' },
    args: [
      '--disable-quic', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
      '--window-position=0,0', '--window-size=' + process.env.SIZE,
    ],
  })
  const context = await browser.newContext({
    viewport: null,
    acceptDownloads: false,
    serviceWorkers: 'block',
  })
  context.setDefaultTimeout(12000)
  await context.route('**/*', (route) =>
    allowed(route.request().url()) ? route.continue() : route.abort(),
  )
  await context.routeWebSocket('**/*', (socket) => socket.close())

  const tabs = new Map()
  let tabSerial = 0
  // Old tool outputs can remain in chat history after the task ends.
  let snapshotSerial = randomInt(10000000, 99999999)
  let revision = 0
  let snapshot
  let generation
  let runId
  let needsReview = false
  function invalidate() {
    revision++
    snapshot = undefined
  }
  const input = readline.createInterface({ input: process.stdin })
  browser.on('disconnected', () => input.close())
  context.on('page', (page) => {
    const id = 'tab-' + ++tabSerial
    tabs.set(id, page)
    invalidate()
    page.on('close', () => {
      tabs.delete(id)
      invalidate()
      // Closing the last window manually must also release Playwright and its proxy.
      if (!tabs.size) input.close()
    })
    page.on('framenavigated', invalidate)
  })
  // Openbox may initially leave keyboard focus on Chrome UI. Only focus the new blank page.
  const initial = await context.newPage()
  await initial.bringToFront()
  await initial.evaluate(() => window.focus())

  // Playwright emulates focus even for background tabs. Clear that override
  // before reading the actual desktop focus, especially after a human handoff.
  async function focused() {
    const pages = [...tabs.values()]
    const visible = await Promise.all(
      pages.map(async (page) => {
        const cdp = await context.newCDPSession(page)
        try {
          await cdp.send('Emulation.setFocusEmulationEnabled', { enabled: false })
        } finally {
          await cdp.detach()
        }
        return page.evaluate(() => document.hasFocus() && !document.hidden)
      }),
    )
    return visible.filter(Boolean).length === 1 ? pages[visible.indexOf(true)] : null
  }

  async function list(active) {
    return Promise.all(
      [...tabs].map(async ([id, page]) => ({
        id,
        active: page === active,
        title: allowed(page.url()) ? (await page.title()).slice(0, 180) : null,
      })),
    )
  }

  async function inspect(page) {
    return page.evaluate(() => ({
      path: location.pathname,
      text: document.body.innerText.slice(0, 4000),
      controls: [...document.querySelectorAll('button,a,input,textarea,select')]
        .slice(0, 60)
        .map((el) => [el.tagName, el.id, el.getAttribute('name'), el.innerText?.slice(0, 80)]),
    }))
  }

  async function perform({ action, target, value, epoch, run, readOnly }) {
    if (runId !== run) {
      runId = run
      invalidate()
    }
    if (generation === undefined) generation = epoch
    if (generation !== epoch) {
      generation = epoch
      invalidate()
      needsReview = true
    }
    let page = await focused()
    if (action === 'tab-list') return { tabs: await list(page) }
    if (action === 'tab-select') {
      const chosen = tabs.get(target)
      if (!chosen || !allowed(chosen.url())) return { error: 'Unknown or unavailable tab' }
      invalidate()
      await chosen.bringToFront()
      page = await focused()
      if (page !== chosen) return { error: 'Tab selection not confirmed' }
    }
    if (!page) {
      needsReview = true
      invalidate()
      return {
        error: 'No unique focused page. Request assistance or explicitly select a tab.',
        tabs: await list(null),
      }
    }
    if (
      needsReview &&
      !['inspect', 'snapshot', 'tab-select'].includes(action) &&
      !(action === 'open' && !allowed(page.url()))
    )
      return { error: 'Inspect the active page after handoff before continuing.' }
    if (action === 'open') {
      if (!allowed(target)) return { error: 'Origin not allowed' }
      invalidate()
      await page.goto(target, { waitUntil: 'domcontentloaded' })
    }
    if (!allowed(page.url())) return { error: 'Page unavailable' }
    if (action === 'snapshot' || action === 'screenshot') {
      invalidate()
      const version = revision
      // While a human has control, avoid attaching the CLI even for one tab.
      // CLI may select a different tab when several are open. Pin the SDK
      // operation directly to the focused Page in that case.
      const result =
        !readOnly && tabs.size === 1
          ? await cliRead(browser, action)
          : action === 'snapshot'
            ? await page.ariaSnapshot({ mode: 'ai' })
            : await page.screenshot()
      if (page !== (await focused()) || version !== revision)
        return { error: 'Page changed during capture' }
      if (action === 'screenshot') return { png: result.toString('base64') }
      const prefix = 's' + ++snapshotSerial + ':'
      const tree = result.toString().slice(0, 12000)
      const refs = new Map()
      const text = tree.replace(/\[ref=([\w-]+)\]/g, (_, ref) => {
        refs.set(prefix + ref, ref)
        return '[ref=' + prefix + ref + ']'
      })
      snapshot = { page, refs }
      needsReview = false
      return { snapshot: text }
    }
    if (action === 'click' || action === 'fill') {
      const ref = snapshot?.page === page && snapshot.refs.get(target)
      if (!ref && /^(?:s\d+:|e\d+$|aria-ref=)/.test(target))
        return { error: 'Stale reference. Request a fresh snapshot.' }
      const locator = page.locator(ref ? 'aria-ref=' + ref : 'css=' + target)
      invalidate()
      if (action === 'click') await locator.click()
      else await locator.fill(value)
    } else if (action === 'press') {
      if (
        !/^(Enter|Tab|Escape|Backspace|Delete|Space|Arrow(Up|Down|Left|Right)|Home|End|PageUp|PageDown)$/.test(
          target,
        )
      )
        return { error: 'Unsupported key' }
      invalidate()
      await page.keyboard.press(target)
    } else if (!['open', 'inspect', 'tab-select'].includes(action))
      return { error: 'Unsupported action' }
    const active = await focused()
    if (!allowed(page.url()) || page !== active) {
      needsReview = true
      return {
        notice: 'Action executed, active page changed. Inspect before continuing.',
        tabs: await list(active),
      }
    }
    const result = await inspect(page)
    if (needsReview) result.review = 'Recheck the business result before continuing.'
    needsReview = false
    return result
  }

  console.log('ready')
  for await (const line of input) {
    try {
      console.log(JSON.stringify(await perform(JSON.parse(line))))
    } catch {
      invalidate()
      needsReview = true
      console.log(
        JSON.stringify({ error: 'Page or action unavailable. Inspect before continuing.' }),
      )
    }
  }
  process.stdin.destroy()
  await browser.close()
  proxy.close()
}
main().catch(() => process.exit(1))
