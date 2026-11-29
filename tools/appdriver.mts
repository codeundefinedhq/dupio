// Starting the app with a DevTools port and evaluating in its page, for the tools that
// drive it (test_ui.mts, heavy_scan.mts, screenshots.mts).
import { spawn, spawnSync } from "node:child_process"
import fs from "node:fs"
import { createRequire } from "node:module"
import path from "node:path"

export const ROOT = path.join(import.meta.dirname, "..")
export const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

export interface StartOptions {
  port: number
  cache: string // DEDUPE_CACHE: never the owner's real cache
  build?: boolean // the packaged app in dist/ instead of the dev app
  hidden?: boolean // DEDUPE_HIDDEN: no window on screen (test suites only)
}

export function start({ port, cache, build = false, hidden = false }: StartOptions) {
  const dist = path.join(ROOT, "dist", `Dupio-${process.platform}-${process.arch}`)
  const packaged = {
    darwin: path.join(dist, "Dupio.app", "Contents", "MacOS", "Dupio"),
    win32: path.join(dist, "Dupio.exe"),
  }[process.platform as "darwin" | "win32"]
  const exe: string = build ? (packaged ?? path.join(dist, "Dupio")) : createRequire(import.meta.url)("electron")
  if (!fs.existsSync(exe)) throw new Error(`${exe} is missing${build ? ": run npm run build first" : ""}`)
  const args = (build ? [] : ["."]).concat(`--remote-debugging-port=${port}`)
  const env: NodeJS.ProcessEnv = { ...process.env, DEDUPE_CACHE: cache }
  if (hidden) env.DEDUPE_HIDDEN = "1"
  // the packaged app must not lean on what is installed: it gets a bare PATH
  if (build && process.platform !== "win32") env.PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
  return spawn(exe, args, { cwd: ROOT, env, stdio: "ignore", detached: process.platform !== "win32" })
}

/** The page's DevTools socket and an evaluate function that resolves to the value, or "ERR <message>". */
export async function connect(port: number) {
  let url = ""
  for (let i = 0; i < 100 && !url; i++) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()
      url = list.find((t: { type: string }) => t.type === "page")?.webSocketDebuggerUrl ?? ""
    } catch {} // not listening yet
    if (!url) await sleep(100)
  }
  if (!url) throw new Error(`the app did not open its DevTools port ${port}`)
  const ws = new WebSocket(url)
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
  const ev = async (expression: string): Promise<any> => {
    const x = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true })
    return x?.exceptionDetails ? "ERR " + (x.exceptionDetails.exception?.description || "").split("\n")[0] : x?.result?.value
  }
  // wait until the page's script has run
  for (let i = 0; i < 50 && (await ev("typeof scan")) !== "function"; i++) await sleep(100)
  return { ws, send, ev }
}

export function stop(app: ReturnType<typeof start>) {
  try {
    if (app.pid && process.platform === "win32") spawnSync("taskkill", ["/pid", String(app.pid), "/T", "/F"])
    // SIGKILL: asked politely, the app on Linux arm64 took 3 minutes to leave CI
    else if (app.pid) process.kill(-app.pid, "SIGKILL")
  } catch {} // already gone
}
