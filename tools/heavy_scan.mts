// Heavy scan: the real app (hidden window) scans a folder of real media with the clip
// options on (not the deep damage check: it decodes all of each kept video), from an empty cache and then again warm. Fails when the progress line
// stays still too long, the scan reports an error, or the warm scan finds other
// groups. Run in the background after committing a scanner or app change; a run
// takes 1-2 minutes. Usage: node tools/heavy_scan.mts [folder] [--build]
// The default folder is SET, hard-linked into scratch/heavy-set: every case type
// (samples/) and the kinds of clip whose ffmpeg passes run longest (cropped, by sound).
import fs from "node:fs"
import path from "node:path"
import { connect, ROOT, sleep, start, stop } from "./appdriver.mts"

const PORT = 9340 // not the dev app's 9333 nor the UI test's 9339
// a scan with no new progress for this long looks stuck to the user: once, the
// clip step's ffmpeg passes said nothing for minutes after "Similar videos"
const STILL_LIMIT = 30_000
// the whole cold scan: past this the set has grown too big to run after every commit
const SCAN_LIMIT = 120_000
const CACHE = path.join(ROOT, "scratch", "heavy-cache", "videos.marshal")
// paths under ROOT: a folder takes all its files. Of the off-centre set, one of each
// kind: corner crop, mirrored crop, 9:16, and a same-sound different picture (must not match)
const SET = [
  "samples",
  ...["long", "o1_crop10_corner", "o4_crop10_left_mirrored", "o6_vertical_9x16", "x1_same_sound_other_picture"].map(
    (f) => `scratch/clipset-offcentre/${f}.mp4`,
  ),
]
const HEAVY = path.join(ROOT, "scratch", "heavy-set")
const folder = path.resolve(process.argv.slice(2).find((a) => !a.startsWith("--")) ?? HEAVY)

function heavySet() {
  fs.rmSync(HEAVY, { recursive: true, force: true })
  for (const src of SET) {
    const from = path.join(ROOT, src)
    if (!fs.existsSync(from)) throw new Error(`${src} is missing: run npm run samples and tools/make_clipset.sh first`)
    if (fs.statSync(from).isFile()) {
      const to = path.join(HEAVY, path.basename(path.dirname(src)), path.basename(src))
      fs.mkdirSync(path.dirname(to), { recursive: true })
      fs.linkSync(from, to)
      continue
    }
    for (const f of fs.readdirSync(from, { recursive: true, withFileTypes: true })) {
      if (!f.isFile() || f.name.startsWith("dedupe-")) continue
      const rel = path.relative(from, path.join(f.parentPath, f.name))
      const to = path.join(HEAVY, path.basename(src), rel)
      fs.mkdirSync(path.dirname(to), { recursive: true })
      fs.linkSync(path.join(from, rel), to) // a hard link: no second copy on disk
    }
  }
}
const build = process.argv.includes("--build")

type Run = { secs: number; groups: string; phases: string[]; error: string; still: number; at: string; early: number; earlyAt: number }

async function scanOnce(ev: (e: string) => Promise<any>): Promise<Run> {
  const t0 = Date.now()
  await ev(`window.__heavy = undefined; $("root").value = ${JSON.stringify(folder)};
    scan().then(() => (window.__heavy = "done"), (e) => (window.__heavy = "ERR " + e)); true`)
  const phases: string[] = []
  let last = "",
    since = Date.now(),
    still = 0,
    at = "",
    early = 0, // groups on screen while the scan still ran (the preview)
    earlyAt = 0
  for (;;) {
    await sleep(500)
    const s = await ev(
      `JSON.stringify({ done: window.__heavy, busy, line: $("pphase").textContent + " " + $("pcount").textContent, shown: document.querySelectorAll("#out .g").length, locked: ["opts", "types", "root"].every((k) => $(k).inert), scrolls: getComputedStyle($("out")).pointerEvents !== "none" })`,
    )
    const { done, busy, line, shown, locked, scrolls } = JSON.parse(s)
    if (done || !busy) break
    if (!scrolls) {
      await ev(`$("cancel").click()`)
      return {
        secs: (Date.now() - t0) / 1000,
        groups: "",
        phases,
        error: "the results could not be scrolled during the scan",
        still,
        at: line,
        early,
        earlyAt,
      }
    }
    if (!locked) {
      await ev(`$("cancel").click()`)
      return {
        secs: (Date.now() - t0) / 1000,
        groups: "",
        phases,
        error: "the options could be changed during the scan",
        still,
        at: line,
        early,
        earlyAt,
      }
    }
    if (shown && !early) earlyAt = (Date.now() - t0) / 1000
    early = Math.max(early, shown)
    if (Date.now() - since > still) [still, at] = [Date.now() - since, line]
    if (line !== last) {
      const phase = line.split(/ \d/)[0]
      if (phases.at(-1) !== phase) phases.push(phase)
      last = line
      since = Date.now()
    }
    if (Date.now() - t0 > SCAN_LIMIT) {
      await ev(`$("cancel").click()`)
      return {
        secs: (Date.now() - t0) / 1000,
        groups: "",
        phases,
        error: `the scan ran past ${SCAN_LIMIT / 1000} s: trim the set`,
        still,
        at: line,
        early,
        earlyAt,
      }
    }
    if (line === last && Date.now() - since > STILL_LIMIT) {
      await ev(`$("cancel").click()`)
      return {
        secs: (Date.now() - t0) / 1000,
        groups: "",
        phases,
        error: `progress stood still ${STILL_LIMIT / 1000} s at "${line}"`,
        still,
        at: line,
        early,
        earlyAt,
      }
    }
  }
  const done = await ev("window.__heavy")
  const log: string = (await ev(`$("log").textContent`)) ?? ""
  const error =
    done !== "done"
      ? String(done)
      : /Traceback|Error:|cannot /.test(log)
        ? log
            .split("\n")
            .filter((l) => /Traceback|Error:|cannot /.test(l))
            .join("\n")
        : ""
  const groups = await ev(`JSON.stringify(report ? report.groups.map((g) => [g.kind, [g.keep].flat(), g.remove.map((r) => r.path ?? r)]) : null)`)
  return { secs: (Date.now() - t0) / 1000, groups: String(groups), phases, error, still, at, early, earlyAt }
}

;(async () => {
  if (folder === HEAVY) heavySet()
  if (!fs.existsSync(folder)) throw new Error(`${folder} is missing`)
  fs.rmSync(path.dirname(CACHE), { recursive: true, force: true })
  const app = start({ port: PORT, cache: CACHE, build, hidden: true })
  let ws: WebSocket | undefined
  try {
    const c = await connect(PORT)
    ws = c.ws
    const ev = c.ev
    await ev(
      `for (const k of ["clips", "cropclips", "perf"]) { const e = $(k); if (!e.checked) { e.checked = true; e.dispatchEvent(new Event("change")) } }; true`,
    )
    const cold = await scanOnce(ev)
    console.log(
      `heavy: cold ${cold.secs.toFixed(0)} s, ${cold.phases.length} phases, longest still ${(cold.still / 1000).toFixed(0)} s at "${cold.at}"${cold.error ? ", " + cold.error : ""}`,
    )
    if (cold.error) return void (process.exitCode = 1)
    console.log(`heavy: ${cold.early} groups on screen before the scan ended (first at ${cold.earlyAt.toFixed(0)} s)`)
    if (!cold.early && JSON.parse(cold.groups)?.length) {
      console.log("heavy: no group was shown until the scan ended")
      return void (process.exitCode = 1)
    }
    const warm = await scanOnce(ev)
    console.log(`heavy: warm ${warm.secs.toFixed(0)} s${warm.error ? ", " + warm.error : ""}`)
    const n = (JSON.parse(cold.groups) ?? []).length
    if (warm.error || warm.groups !== cold.groups) {
      console.log(`heavy: ${warm.error || "the warm scan found other groups than the cold one"}`)
      return void (process.exitCode = 1)
    }
    console.log(`heavy: all as expected, ${n} groups in ${path.relative(ROOT, folder) || "."}${build ? " (packaged app)" : ""}`)
  } finally {
    ws?.close()
    stop(app)
  }
})().catch((e: Error) => {
  console.log("heavy: " + e.message)
  process.exit(1)
})
