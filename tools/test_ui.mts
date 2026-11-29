// UI test: starts the app in a hidden window, scans a few sample copies, drives the
// page through a fixed set of actions and compares the state after each one with
// tools/ui.expected.txt. Usage: node tools/test_ui.mts [--build] [--update]
//   --build   test the packaged app in dist/ instead of the dev app
//   --update  write the current states as the new expected file (after a deliberate UI change)
import { spawn, spawnSync } from "node:child_process"
import fs from "node:fs"
import { createRequire } from "node:module"
import path from "node:path"

const ROOT = path.join(import.meta.dirname, "..")
const FIX = path.join(ROOT, "scratch", "test-ui")
const EMPTY = FIX + "-empty"
const EXPECTED = path.join(import.meta.dirname, "ui.expected.txt")
const PORT = 9339 // not the dev app's 9333, so a test never drives a window someone is using
const SAMPLES = [
  "Docs/list.txt",
  "Docs/list copy.txt",
  "Downloads/list (2).txt",
  "Camera/bars.jpg",
  "Downloads/bars (1).jpg",
  "Family Album/beach with mom.jpg",
  "Camera/beach mirrored.jpg",
  "Downloads/beach small.png",
]
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

function fixture() {
  fs.rmSync(FIX, { recursive: true, force: true })
  fs.mkdirSync(FIX, { recursive: true })
  fs.mkdirSync(EMPTY, { recursive: true })
  for (const s of SAMPLES) {
    const from = path.join(ROOT, "samples", s)
    if (!fs.existsSync(from)) throw new Error(`${from} is missing: run npm run samples first`)
    fs.copyFileSync(from, path.join(FIX, path.basename(s)))
  }
}

function start(build: boolean) {
  const dist = path.join(ROOT, "dist", `Dupio-${process.platform}-${process.arch}`)
  const packaged = {
    darwin: path.join(dist, "Dupio.app", "Contents", "MacOS", "Dupio"),
    win32: path.join(dist, "Dupio.exe"),
  }[process.platform as "darwin" | "win32"]
  const exe: string = build ? (packaged ?? path.join(dist, "Dupio")) : createRequire(import.meta.url)("electron")
  if (!fs.existsSync(exe)) throw new Error(`${exe} is missing${build ? ": run npm run build first" : ""}`)
  const args = (build ? [] : ["."]).concat(`--remote-debugging-port=${PORT}`)
  const env: NodeJS.ProcessEnv = { ...process.env, DEDUPE_HIDDEN: "1", DEDUPE_CACHE: path.join(ROOT, "scratch", "cache-test", "videos.marshal") }
  // the packaged app must not lean on what is installed: it gets a bare PATH
  if (build && process.platform !== "win32") env.PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
  return spawn(exe, args, { cwd: ROOT, env, stdio: "ignore", detached: process.platform !== "win32" })
}

async function connect() {
  for (let i = 0; i < 100; i++) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()
      const page = list.find((t: { type: string }) => t.type === "page")
      if (page) return page.webSocketDebuggerUrl
    } catch {} // not listening yet
    await sleep(100)
  }
  throw new Error(`the app did not open its DevTools port ${PORT}`)
}

async function drive(wsUrl: string) {
  const ws = new WebSocket(wsUrl)
  let id = 0
  const wait: Record<number, (d: any) => void> = {}
  ws.onmessage = (m) => {
    const d = JSON.parse(String(m.data))
    if (wait[d.id]) wait[d.id](d)
  }
  await new Promise((r) => (ws.onopen = r))
  const ev = (e: string) =>
    new Promise<unknown>((r) => {
      wait[++id] = (d) => {
        const x = d.result
        r(x.exceptionDetails ? "ERR " + (x.exceptionDetails.exception?.description || "").split("\n")[0] : x.result?.value)
      }
      ws.send(JSON.stringify({ id, method: "Runtime.evaluate", params: { expression: e, awaitPromise: true, returnByValue: true } }))
    })
  // wait until the page's script has run
  for (let i = 0; i < 50 && (await ev("typeof scan")) !== "function"; i++) await sleep(100)
  const state = `JSON.stringify({
    groups: report && report.groups.map((g, gi) => [...Array(nFiles(g)).keys()].map((fi) => +!!ticks.get(key(gi, fi))).join("") + (isFolded(gi) ? "F" : "") + (!groupOff(gi) && !keepsOne(gi) ? "W" : "")),
    order: [...document.querySelectorAll("#out .g")].map((s) => s.dataset.g).join(","),
    tiles: [...document.querySelectorAll(".f")].map((t) => (t.classList.contains("trash") ? "T" : t.classList.contains("keep") ? "K" : "-")).join(""),
    titles: [...document.querySelectorAll(".g h3")].map((h) => h.textContent.replace(/\\s+/g, " ").trim()),
    info: [...document.querySelectorAll(".f .info")].map((i) => i.textContent.replace(/\\s+/g, " ").trim()),
    badges: [...document.querySelectorAll(".f .badge")].map((b) => b.textContent.trim()).join(","),
    acts: document.querySelector(".f .acts")?.textContent.replace(/\\s+/g, " ").trim() ?? "",
    empty: document.querySelector("#out .empty")?.textContent || "",
    sum: $("results").hidden ? "" : $("sum").textContent, del: $("del").textContent + ($("del").disabled ? " (off)" : ""),
    sort: $("sort").value, sure: $("sure").value, fold: $("foldall").textContent,
    toast: $("toast").hidden ? "" : $("toast").textContent })`
  const out: string[] = []
  const step = async (name: string, js: string, ms = 250) => {
    const r = js ? await ev(js) : ""
    await sleep(ms)
    out.push("## " + name + (r && r !== true ? "  -> " + r : ""), String(await ev(state)))
  }
  const fix = JSON.stringify(FIX)
  const reload = async (js: string) => {
    await ev("location.reload()")
    await sleep(300)
    for (let i = 0; i < 50 && (await ev("typeof show")) !== "function"; i++) await sleep(100)
    await ev(js)
    await sleep(250)
  }
  await step("scan", `$("root").value=${fix}; (async()=>{await scan(); return true})()`, 600)
  if (!(await ev("report && report.groups.length"))) throw new Error(`the scan found nothing. The app's log:\n${await ev(`$("log").textContent`)}`)
  await step("click tile 0:1", `document.querySelector('.f[data-g="0"][data-f="1"] .meta').click()`)
  await step("group 1 Trash all", `document.querySelector('.g[data-g="1"] [data-ga="all"]').click()`)
  await step("group 1 Skip", `document.querySelector('.g[data-g="1"] [data-ga="none"]').click()`)
  await step("group 1 Auto", `document.querySelector('.g[data-g="1"] [data-ga="auto"]').click()`)
  await step("Only this on 1:2", `document.querySelector('.f[data-g="1"][data-f="2"] [data-a="only"]').click()`)
  await step(
    "space on tile 0:0",
    `(()=>{const t=document.querySelector('.f[data-g="0"][data-f="0"]'); t.focus(); t.dispatchEvent(new KeyboardEvent("keydown",{key:" ",bubbles:true}))})()`,
  )
  for (const s of ["name", "biggest", "count", "bytes", "conf"]) await step("sort " + s, `document.querySelector('#sortseg [data-s="${s}"]').click()`)
  await step("fold group 0 by its header", `document.querySelector('.g[data-g="0"] h3').click()`)
  await step("collapse all", `$("foldall").click()`)
  await step("expand all", `$("foldall").click()`)
  await step("tick all", `$("tickall").click()`)
  await step("untick all", `$("untick").click()`)
  await step("auto-tick", `$("autotick").click()`)
  await step("auto-tick match 99", `$("sure").value=99; $("sure").dispatchEvent(new Event("change"))`)
  await step("zoom 160", `$("zoom").value=160; $("zoom").dispatchEvent(new Event("input")); $("zoom").dispatchEvent(new Event("change"))`)
  await step(
    "group 0 Trash all, then fold group 1",
    `document.querySelector('.g[data-g="0"] [data-ga="all"]').click(); document.querySelector('.g[data-g="1"] h3').click()`,
  )
  await step("Trash refused at the confirm", `(()=>{window.confirm=()=>false; $("del").click()})()`, 900)
  // what was chosen is saved into the report; reload the page and load that file
  const rp = path.join(FIX, "dedupe-report.json")
  // no report means the scanner failed: say what it said, not only that a file is missing
  if (!fs.existsSync(rp)) throw new Error(`the scan saved no report. The app's log:\n${await ev(`$("log").textContent`)}`)
  const saved = JSON.parse(fs.readFileSync(rp, "utf8"))
  out.push(
    "## saved choices",
    JSON.stringify({
      folds: saved.folds,
      ui: { sort: saved.ui.sort, sure: saved.ui.sure },
      ticked: Object.values(saved.ticks).filter(Boolean).length,
    }),
  )
  await reload(`(()=>{const r=${JSON.stringify(saved)}; applySettings(r.ui); missing=new Set(); show(r, "")})()`)
  await step("loaded saved results", "")
  // the copy kept in group 2 went missing since: that group keeps one copy again
  const s2 = structuredClone(saved),
    g2 = s2.groups[2],
    keeper = [g2.keep].flat()
  keeper.forEach((p) => (s2.ticks[p] = false))
  g2.remove.forEach((r: { path?: string } | string) => (s2.ticks[typeof r === "string" ? r : (r.path ?? "")] = true))
  await reload(`(()=>{const r=${JSON.stringify(s2)}; applySettings(r.ui); missing=new Set(${JSON.stringify(keeper)}); show(r, "")})()`)
  await step("loaded, keeper of group 2 missing", "")
  const bad = structuredClone(saved)
  bad.folds = { all: "yes", flip: [99, -1, "x", 1.5] }
  await reload(`(()=>{const r=${JSON.stringify(bad)}; applySettings(r.ui); missing=new Set(); show(r, "")})()`)
  await step("loaded with a broken folds field", "")
  await step("scan a missing folder", `$("root").value="/nope/missing"; (async()=>{await scan(); return true})()`, 400)
  // the last step's message would still show, or not, depending on how fast this one is
  await step(
    "scan an empty folder",
    `$("toast").hidden=true; $("root").value=${JSON.stringify(EMPTY)}; (async()=>{await scan(); return true})()`,
    600,
  )
  ws.close()
  return out.map((l) => l.split(ROOT).join("<repo>"))
}

;(async () => {
  const update = process.argv.includes("--update"),
    build = process.argv.includes("--build")
  const t0 = Date.now()
  fixture()
  const app = start(build)
  let got: string[]
  try {
    got = await drive(await connect())
  } finally {
    try {
      if (app.pid && process.platform === "win32") spawnSync("taskkill", ["/pid", String(app.pid), "/T", "/F"])
      // SIGKILL: asked politely, the app on Linux arm64 took 3 minutes to leave CI
      else if (app.pid) process.kill(-app.pid, "SIGKILL")
    } catch {} // already gone
  }
  if (update) {
    fs.writeFileSync(EXPECTED, got.join("\n") + "\n")
    console.log(`ui: wrote ${got.length / 2} steps to ${path.relative(ROOT, EXPECTED)}`)
    return
  }
  let want = fs.readFileSync(EXPECTED, "utf8").trimEnd().split("\n")
  // the expected file holds the macOS words and the sizes this ffmpeg writes: CI
  // machines encode other bytes, so there sizes are not compared
  const same = (l: string) => l.replace(/Recycle Bin/g, "Trash").replace(process.env.CI ? /\d+(\.\d+)? ([KMG]i?B|B)\b/g : /(?!)/g, "N")
  want = want.map(same)
  got = got.map(same)
  const bad: string[] = []
  for (let i = 0; i < Math.max(want.length, got.length); i += 2)
    if (want[i] !== got[i] || want[i + 1] !== got[i + 1]) bad.push(`${want[i] || got[i]}\n  want ${want[i + 1]}\n  got  ${got[i + 1]}`)
  const secs = ((Date.now() - t0) / 1000).toFixed(1)
  if (bad.length) {
    console.log(`ui: ${bad.length} of ${want.length / 2} steps differ (${secs} s)\n` + bad.join("\n"))
    process.exit(1)
  }
  console.log(`ui: all ${want.length / 2} steps as expected${build ? " (packaged app)" : ""} (${secs} s)`)
})().catch((e: Error) => {
  console.log("ui: " + e.message)
  process.exit(1)
})
