// README screenshots: opens the dev app (headed, port 9333), scans samples/ with clips on,
// and saves light and dark shots into screenshots/. Usage: node tools/screenshots.mts
import { spawn } from "node:child_process"
import fs from "node:fs"
import path from "node:path"

const ROOT = path.join(import.meta.dirname, "..")
const OUT = path.join(ROOT, "screenshots")
const PORT = 9333
const SHOWN = "~/Pictures" // the folder box shows this, not the repo path (it holds a home path)
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

if (!fs.existsSync(path.join(ROOT, "samples", "dedupe-plan.json")) && !fs.existsSync(path.join(ROOT, "samples", "Camera")))
  throw new Error("samples/ is missing: run npm run samples first")

const env = { ...process.env, DEDUPE_CACHE: path.join(ROOT, "scratch", "cache", "videos.marshal") }
const app = spawn(path.join(ROOT, "node_modules", ".bin", "electron"), [".", `--remote-debugging-port=${PORT}`], {
  cwd: ROOT,
  env,
  stdio: "ignore",
  detached: true,
})

async function page() {
  for (let i = 0; i < 100; i++) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()
      const p = list.find((t: { type: string }) => t.type === "page")
      if (p) return p.webSocketDebuggerUrl as string
    } catch {} // not listening yet
    await sleep(100)
  }
  throw new Error(`the app did not open its DevTools port ${PORT}`)
}

const ws = new WebSocket(await page())
let id = 0
const wait: Record<number, (d: any) => void> = {}
ws.onmessage = (m) => {
  const d = JSON.parse(String(m.data))
  wait[d.id]?.(d)
}
await new Promise((r) => (ws.onopen = r))
const send = (method: string, params = {}) =>
  new Promise<any>((r) => {
    wait[++id] = (d) => r(d.result)
    ws.send(JSON.stringify({ id, method, params }))
  })
const ev = async (expression: string) => (await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true }))?.result?.value

for (let i = 0; i < 50 && (await ev("typeof scan")) !== "function"; i++) await sleep(100)
await ev(`$("clips").checked = true; $("clips").dispatchEvent(new Event("change"))`)
await ev(`$("root").value = ${JSON.stringify(path.join(ROOT, "samples"))}; (async () => { await scan(); return true })()`)
await ev(`$("root").value = ${JSON.stringify(SHOWN)}`)
await sleep(3000) // thumbnails come from Quick Look, one by one

async function shot(name: string) {
  for (const scheme of ["light", "dark"]) {
    await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: scheme }] })
    await sleep(400)
    const { data } = await send("Page.captureScreenshot", { format: "png" })
    fs.writeFileSync(path.join(OUT, `${name}-${scheme}.png`), Buffer.from(data, "base64"))
  }
}

fs.mkdirSync(OUT, { recursive: true })
await ev(`$("out").scrollTop = 0`)
await shot("results")
const found = await ev(
  `(() => { const h = [...document.querySelectorAll(".g h3")].find((h) => /Similar videos/.test(h.textContent)); h?.closest(".g").scrollIntoView(); return !!h })()`,
)
if (!found) throw new Error("no Similar videos group in the samples scan")
await sleep(1500)
await shot("videos")
await ev(`$("out").scrollTop = 0; $("optbtn").click()`)
await sleep(300)
await shot("options")
ws.close()
process.kill(-app.pid!)
console.log("saved to", OUT)
