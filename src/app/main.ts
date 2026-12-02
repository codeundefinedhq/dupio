import { spawn, spawnSync, type ChildProcess } from "child_process"
import * as crypto from "crypto"
import { app, BrowserWindow, clipboard, dialog, ipcMain, shell } from "electron"
import * as fs from "fs"
import * as os from "os"
import * as path from "path"

const DEDUPE = process.env.DEDUPE_PY || path.join(__dirname, "..", "src", "scanner", "dedupe.py")
const WINDOWS = process.platform === "win32"
// the built app runs its own Python, numpy and ffmpeg (tools/vendor.mts), never the
// computer's; the app run from source uses the installed ones
const VENDOR = app.isPackaged ? path.join(process.resourcesPath, "vendor") : null
const PYTHON = VENDOR
  ? path.join(VENDOR, "python", WINDOWS ? "python.exe" : "bin/python3")
  : WINDOWS
    ? "python" // the python.org installer adds no python3.exe
    : "python3"
if (VENDOR) {
  process.env.PATH = [path.join(VENDOR, "bin"), process.env.PATH ?? ""].join(path.delimiter)
  delete process.env.PYTHONHOME // the user's settings would point it at another Python
  delete process.env.PYTHONPATH
  process.env.PYTHONNOUSERSITE = "1"
  process.env.PYTHONDONTWRITEBYTECODE = "1" // writing into the app breaks its signature
} else if (process.platform === "darwin") {
  // from Finder the PATH is bare and python3 is macOS's own old 3.9: there, the usual
  // folders go first. A PATH from a terminal already says which ones to use
  const usual = ["/Library/Frameworks/Python.framework/Versions/Current/bin", "/opt/homebrew/bin", "/usr/local/bin"]
  const inherited = (process.env.PATH ?? "").split(":")
  const bare = inherited.every((d) => ["", "/usr/bin", "/bin", "/usr/sbin", "/sbin"].includes(d))
  process.env.PATH = (bare ? [...usual, ...inherited] : [...inherited, ...usual]).join(":")
}
process.env.PYTHONUTF8 = "1" // file names cross the pipes as UTF-8 on every system
const PLAN_FILE = "dedupe-plan.json"
// set when the app is ready, before any IPC
let win: Electron.BrowserWindow
let proc: ChildProcess | null = null
let scanned: { root: string; report: Report } | null = null

function run(
  args: string[],
  onLog: (line: string) => void,
): Promise<{ code: number | null; signal: NodeJS.Signals | null; out: string; cancelled: boolean; last: string }> {
  return new Promise((resolve) => {
    let out = "",
      buf = "",
      last = ""
    // detached: its own process group, so Cancel reaches the worker processes
    // and their ffmpeg runs too. Windows has no groups (and detached opens a console)
    const child = spawn(PYTHON, ["-u", DEDUPE, ...args], {
      detached: !WINDOWS,
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
      env: { ...process.env, DEDUPE_PROGRESS: "1" },
    })
    proc = child
    curStep = { step: 0, steps: 0 }
    child.stdout.on("data", (d) => (out += d))
    child.stderr.on("data", (d) => {
      // progress uses \r; split on both so the log stays readable
      buf += d.toString()
      const parts = buf.split(/\r|\n/)
      buf = parts.pop() ?? ""
      parts.filter(Boolean).forEach((l) => {
        if (!l.startsWith("@")) last = l
        onLog(l)
      })
    })
    child.on("error", (e) => {
      onLog(`cannot start ${PYTHON}: ${e.message}`)
    })
    child.on("close", (code, signal) => {
      if (buf) {
        last = buf
        onLog(buf)
      }
      flush()
      const cancelled = stopping
      if (killT) clearTimeout(killT)
      killT = null
      stopping = false
      proc = null
      // the last thing the scanner said: why it stopped, when it failed
      resolve({ code, signal, out, cancelled, last })
    })
  })
}

// '@progress<TAB>phase<TAB>n<TAB>total<TAB>path' lines drive the progress bar, and
// '@step<TAB>n<TAB>of<TAB>name' the "step n of m" beside it. A
// scan can print thousands of lines a second, so the window gets the latest
// progress and the new log lines at most every 80 ms, not one message per line.
let lastProgress: Progress | null = null
let curStep = { step: 0, steps: 0 }
let logBatch: string[] = []
let groupBatch: Group[] = []
let flushT: NodeJS.Timeout | null = null
function flush() {
  flushT = null
  if (!win || win.isDestroyed()) return
  if (lastProgress) {
    win.webContents.send("progress", lastProgress)
    lastProgress = null
  }
  if (logBatch.length) {
    win.webContents.send("log", logBatch)
    logBatch = []
  }
  if (groupBatch.length) {
    win.webContents.send("groups", groupBatch)
    groupBatch = []
  }
}
const log = (l: string) => {
  if (l.startsWith("@progress\t")) {
    const [, phase, n, total, file] = l.split("\t")
    lastProgress = { phase, n: +n, total: +total, file, ...curStep }
  } else if (l.startsWith("@step\t")) {
    const [, n, of, name] = l.split("\t")
    curStep = { step: +n, steps: +of }
    lastProgress = { phase: name, n: 0, total: 0, file: "", ...curStep }
  } else if (l.startsWith("@groups\t")) {
    // groups final before the scan ends: the page shows them as a preview
    try {
      groupBatch.push(...JSON.parse(l.slice(8)))
    } catch (e) {
      logBatch.push(`preview skipped: ${(e as Error).message}`) // the final report still comes
    }
  } else logBatch.push(l)
  if (!flushT) flushT = setTimeout(flush, 80)
}

ipcMain.handle("pick", async () => {
  const r = await dialog.showOpenDialog(win, { properties: ["openDirectory"] })
  return r.canceled ? null : r.filePaths[0]
})

// A folder scanned before has dedupe-report.json + dedupe-plan.json: offer to load them.
// Returns {report} when loaded, {scan: true} to scan, {} when cancelled or nothing saved.
// Saved reports are brought up to what dedupe.py writes now. Each migration
// says whether a report still lacks what it adds, and adds it; a report that
// needs none loads as it is. Add one here whenever the report gains a field.
const similar = (report: Report): SimilarGroup[] => report.groups.filter((g) => g.kind === "similar")
const MIGRATIONS: { needs: (report: Report) => boolean; run: (report: Report) => void }[] = [
  {
    // the kept copy's size, for sorting by largest file and the freed total
    needs: (report) => similar(report).some((g) => g.keep_size == null),
    run: (report) =>
      similar(report).forEach((g) => {
        try {
          g.keep_size ??= fs.statSync(g.keep).size
        } catch {
          g.keep_size ??= 0
        } // a missing file's group is shown disabled anyway
      }),
  },
  {
    // sharper clips: older scans never listed them, so nothing in them is one
    needs: (report) => similar(report).some((g) => g.hold == null || g.remove.some((r) => r.sharper == null)),
    run: (report) =>
      similar(report).forEach((g) => {
        g.hold ??= false
        g.remove.forEach((r) => (r.sharper ??= false))
      }),
  },
  {
    // damage check: older scans never ran it, so no kept copy is proven sound
    needs: (report) => similar(report).some((g) => g.keep_checked == null || g.remove.some((r) => r.damage === undefined)),
    run: (report) =>
      similar(report).forEach((g) => {
        g.keep_damage ??= null
        g.keep_checked ??= false
        g.remove.forEach((r) => (r.damage ??= null))
      }),
  },
  {
    // cropped clips: older scans never found one, so nothing in them is one
    needs: (report) => similar(report).some((g) => g.remove.some((r) => r.cropped == null)),
    run: (report) => similar(report).forEach((g) => g.remove.forEach((r) => (r.cropped ??= false))),
  },
  {
    // shared footage: older scans never looked for it, and later ones gave each
    // second video only the stretch of the first it held; now every video has
    // its place on one timeline, worked out here from the lengths in the info lines
    needs: (report) =>
      similar(report).some((g) => g.overlap == null || g.merged == null || g.keep_place === undefined || g.remove.some((r) => r.place === undefined)),
    run: (report) =>
      similar(report).forEach((g) => {
        g.overlap ??= false
        g.merged ??= false
        g.keep_place ??= null
        for (const r of g.remove as (Removal & { shared?: [number, number] | null })[]) {
          r.place ??= null
          if (g.overlap && r.shared) Object.assign(g, placeFromShared(g, r, r.shared))
          delete r.shared
        }
      }),
  },
  {
    // what a merge lost of each part (HDR, surround): merges before it was recorded
    // leave it unknown, so none of their parts is ticked for the user
    needs: (report) => similar(report).some((g) => g.merged && g.remove.some((r) => r.lost === undefined)),
    run: (report) =>
      similar(report).forEach((g) => {
        if (g.merged) for (const r of g.remove) r.lost ??= ["merged by an older version, what it lost is unknown"]
      }),
  },
]
// a length in an info line ("640x360  h264  1:00  6.2 MiB  0.9 Mb/s"), in seconds
const lengthOf = (info: string) => {
  const t = info.split(/\s{2,}/).find((x) => /^\d+(:\d\d)+$/.test(x))
  return t ? t.split(":").reduce((s, x) => s * 60 + +x, 0) : null
}
// an old pair: the second video either starts inside the first (shared from a
// point after 0) or ends inside it; the earliest start becomes 0
function placeFromShared(g: SimilarGroup, r: Removal, shared: [number, number]) {
  const dk = lengthOf(g.keep_info),
    dr = lengthOf(r.info)
  if (dk == null || dr == null) return {}
  const at = shared[0] > 0.5 ? shared[0] : shared[1] - dr,
    lo = Math.min(0, at)
  r.place = [at - lo, at - lo + dr]
  return { keep_place: [-lo, dk - lo] }
}
const pending = (report: Report) => MIGRATIONS.filter((m) => m.needs(report))
function writeJson(file: string, data: unknown) {
  const tmp = file + ".tmp" // renamed into place: never a half-written file
  fs.writeFileSync(tmp, JSON.stringify(data, null, 2) + "\n")
  fs.renameSync(tmp, file)
}

// files deleted or moved since the scan: their groups are shown but disabled
function missingFiles(root: string, report: Report) {
  const paths = new Set<string>()
  for (const g of report.groups) {
    for (const p of [g.keep].flat()) paths.add(p)
    for (const r of g.remove) paths.add(typeof r === "string" ? r : r.path)
  }
  return [...paths].filter((p) => !fs.existsSync(path.resolve(root, p)))
}

ipcMain.handle("saved", async (_e, root: string) => {
  const rp = path.join(root, "dedupe-report.json"),
    pp = path.join(root, PLAN_FILE)
  if (!fs.existsSync(rp) || !fs.existsSync(pp)) return { none: true }
  const when = fs.statSync(rp).mtime.toLocaleString()
  let report: Report
  try {
    report = JSON.parse(fs.readFileSync(rp, "utf8"))
  } catch (e) {
    return { error: "cannot read saved results: " + (e as Error).message }
  }
  // an older report is offered as an update: migrated and saved over the old
  // file, never shown in its old form
  const todo = pending(report),
    old = todo.length > 0
  const { response } = await dialog.showMessageBox(
    win,
    old
      ? {
          type: "question",
          buttons: ["Update and load", "Start fresh", "Cancel"],
          defaultId: 0,
          cancelId: 2,
          message: "These saved results are from an older version of Dupio",
          detail: `From ${when}.\n\nUpdate and load: bring them up to this version (your ticks and settings stay), save them, and show them.\nStart fresh: ignore them and keep your current settings; nothing is scanned until you press Scan.`,
        }
      : {
          type: "question",
          buttons: ["Load saved results", "Start fresh", "Cancel"],
          defaultId: 0,
          cancelId: 2,
          message: "This folder has saved results",
          detail: `From ${when}.\n\nLoad saved results: show that scan's groups, ticks and settings.\nStart fresh: ignore them and keep your current settings; nothing is scanned until you press Scan.`,
        },
  )
  // start fresh: the folder only; the saved results and settings are not read
  if (response === 1) {
    scanned = null
    return { fresh: true }
  }
  if (response !== 0) return {}
  try {
    const plan = JSON.parse(fs.readFileSync(pp, "utf8"))
    if (plan.groups.length !== report.groups.length) return { error: "saved report and plan do not match; scan again" }
    if (old) {
      todo.forEach((m) => m.run(report))
      writeJson(rp, report)
    }
    scanned = { root, report }
    return { report, missing: missingFiles(root, report) }
  } catch (e) {
    return { error: "cannot read saved results: " + (e as Error).message }
  }
})

// what the user chose, saved into dedupe-report.json: ticks as {path: ticked},
// folded groups, and the view settings over those the scan was run with
ipcMain.handle("saveChoices", (_e, { ticks, view, folds }: Choices) => {
  if (!scanned) return
  const r = scanned.report
  Object.assign(r, { ticks, folds, ui: { ...r.ui, ...view } })
  try {
    writeJson(path.join(scanned.root, "dedupe-report.json"), r)
  } catch {} // a read-only folder only loses the saved choices
})

ipcMain.handle("reveal", (_e, p) => shell.showItemInFolder(p))
ipcMain.handle("open", (_e, p) => shell.openPath(p))
ipcMain.handle("copy", (_e, t) => clipboard.writeText(t))

// Thumbnails: Quick Look (qlmanage) on macOS, which previews anything Finder can;
// elsewhere ffmpeg, so videos and images only. Cached by path+size+mtime+ctime; 4 at once.
const THUMBS = path.join(app.getPath("temp"), "dedupe-thumbs")
let running = 0
const waiting: (() => void)[] = []
function slot(): Promise<void> {
  return new Promise((r) => {
    if (running < 4) {
      running++
      r()
    } else waiting.push(r)
  })
}
// newest request first: after a re-sort or a scroll, what is on screen now wins
function release() {
  const n = waiting.pop()
  if (n) n()
  else running--
}
/** the command that writes a 360 px PNG of `file` into `dir` */
function thumbCommand(file: string, dir: string): [string, string[]] {
  if (process.platform === "darwin") return ["qlmanage", ["-t", "-s", "360", "-o", dir, file]]
  const scale = "scale=360:360:force_original_aspect_ratio=decrease"
  return ["ffmpeg", ["-v", "error", "-nostdin", "-i", file, "-frames:v", "1", "-vf", scale, path.join(dir, "thumb.png")]]
}

ipcMain.handle("thumb", async (_e, p) => {
  let st
  try {
    st = fs.statSync(p)
  } catch {
    return null
  }
  const key = crypto.createHash("sha1").update(`${p}|${st.size}|${st.mtimeMs}|${st.ctimeMs}`).digest("hex")
  const out = path.join(THUMBS, key + ".png")
  if (fs.existsSync(out)) return out
  await slot()
  try {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ql-"))
    await new Promise<void>((r) => {
      const [cmd, args] = thumbCommand(p, dir)
      const q = spawn(cmd, args, { stdio: "ignore", windowsHide: true })
      thumbJobs.add(q)
      const t = setTimeout(() => q.kill(), 20000)
      q.on("close", () => {
        clearTimeout(t)
        thumbJobs.delete(q)
        r()
      })
      q.on("error", () => {
        clearTimeout(t)
        thumbJobs.delete(q)
        r()
      })
    })
    const made = fs.readdirSync(dir).find((f) => f.endsWith(".png"))
    if (made) {
      fs.mkdirSync(THUMBS, { recursive: true })
      fs.renameSync(path.join(dir, made), out)
    }
    fs.rmSync(dir, { recursive: true, force: true })
    return made ? out : null
  } finally {
    release()
  }
})

// Cancel: SIGINT to the whole group (the scanner saves its cache and exits);
// Windows has no SIGINT to send, so the process tree is ended (the cache keeps
// what was saved during the scan);
// a second click does nothing; if it hasn't exited after a while, SIGKILL.
// The cache is written to a temp file and renamed, so a kill can't corrupt it.
let stopping = false
let killT: NodeJS.Timeout | null = null
function stop() {
  if (!proc || stopping) return
  stopping = true
  const pid = proc.pid
  if (WINDOWS) {
    if (pid) spawnSync("taskkill", ["/pid", String(pid), "/T", "/F"], { windowsHide: true })
    return
  }
  const group = (sig: NodeJS.Signals) => {
    // never -0 or -undefined: kill(0) would signal the app's own group
    if (pid)
      try {
        process.kill(-pid, sig)
      } catch {}
  }
  group("SIGINT")
  killT = setTimeout(() => {
    if (proc) group("SIGKILL")
  }, 15000)
}
ipcMain.handle("cancel", stop)

ipcMain.handle("scan", async (_e, root: string, flags: string[], settings: UiSettings) => {
  if (proc) return { error: "already running" }
  if (!fs.existsSync(DEDUPE)) return { error: "dedupe.py not found at " + DEDUPE }
  if (!root || !fs.statSync(root, { throwIfNoEntry: false })?.isDirectory()) return { error: "not a folder: " + root }
  scanned = null
  const r = await run([root, ...flags], log)
  if (r.cancelled) return { cancelled: true }
  if (r.signal || r.code) return { error: r.code === 1 && r.last ? r.last : `scan stopped (${r.signal || "exit " + r.code})` }
  if (!r.out.trim()) return { report: null } // "no duplicates": no JSON, no plan
  try {
    const report = JSON.parse(r.out)
    // keep the settings this scan used beside its results, so loading the
    // saved results later restores them too
    if (settings) {
      report.ui = settings
      try {
        fs.writeFileSync(path.join(root, "dedupe-report.json"), JSON.stringify(report, null, 2) + "\n")
      } catch {}
    }
    scanned = { root, report }
    return { report }
  } catch (e) {
    return { error: "bad JSON from dedupe.py: " + (e as Error).message }
  }
})

ipcMain.handle("delete", async (_e, choice: Record<number, Split>) => {
  if (proc) return { error: "already running" }
  if (!scanned) return { error: "scan first" }
  const planPath = path.join(path.resolve(scanned.root), PLAN_FILE)
  // edited in Python: the plan's nanosecond mtimes don't survive JS numbers
  const ed = spawnSync(PYTHON, [path.join(__dirname, "..", "src", "scanner", "edit_plan.py"), planPath, String(scanned.report.groups.length)], {
    input: JSON.stringify(choice),
    encoding: "utf8",
    windowsHide: true,
  })
  if (ed.status !== 0) return { error: (ed.stderr || "cannot edit plan").trim() }
  if (ed.stdout.trim() === "0") return { error: "nothing ticked" }

  const r = await run(["--delete", planPath], log)
  const root = scanned.root
  scanned = null
  if (r.code) return { error: r.last || "delete exited " + r.code }
  // the scanner took the trashed files out of the saved report and plan; when it
  // could not, the results on screen are stale and the app asks for a rescan
  try {
    if (!JSON.parse(r.out).results_updated) return { ok: true }
    const report: Report = JSON.parse(fs.readFileSync(path.join(root, "dedupe-report.json"), "utf8"))
    scanned = { root, report }
    return { ok: true, report, missing: missingFiles(root, report) }
  } catch (e) {
    log("cannot read the updated results: " + (e as Error).message)
    return { ok: true }
  }
})

// joins overlap groups into one video each (merge.py); the scanner saves the report
// after every finished merge, so it is read back whatever happened, a Cancel included
const intoArgs = (into: Into) => Object.entries(into).flatMap(([gi, dir]) => ["--into", `${+gi + 1}=${dir}`])
ipcMain.handle("merge", async (_e, groups: number[], into: Into): Promise<MergeResult> => {
  if (proc) return { error: "already running" }
  if (!scanned) return { error: "scan first" }
  const root = scanned.root
  const r = await run(["--merge", path.join(path.resolve(root), PLAN_FILE), "--groups", groups.map((g) => g + 1).join(","), ...intoArgs(into)], log)
  scanned = null
  let res: { merged: { group: number }[]; failed: { group: number; why: string }[] } = { merged: [], failed: [] }
  try {
    if (!r.cancelled && !r.code) res = JSON.parse(r.out)
    const report: Report = JSON.parse(fs.readFileSync(path.join(root, "dedupe-report.json"), "utf8"))
    scanned = { root, report }
    if (r.code && !r.cancelled) return { error: r.last || "merge exited " + r.code }
    return { report, missing: missingFiles(root, report), merged: res.merged.map((m) => m.group - 1), failed: res.failed, cancelled: r.cancelled }
  } catch (e) {
    return { error: "cannot read the results after merging: " + (e as Error).message }
  }
})

ipcMain.handle("mergePreview", async (_e, groups: number[], into: Into) => {
  if (proc) return { error: "already running" }
  if (!scanned) return { error: "scan first" }
  const plan = path.join(path.resolve(scanned.root), PLAN_FILE)
  const r = await run(["--merge", plan, "--preview", "--groups", groups.map((g) => g + 1).join(","), ...intoArgs(into)], log)
  if (r.code) return { error: r.last || "preview exited " + r.code }
  try {
    return JSON.parse(r.out)
  } catch (e) {
    return { error: "cannot read the preview: " + (e as Error).message }
  }
})

app.whenReady().then(() => {
  // DEDUPE_HIDDEN=1: the UI test suite (tools/test_ui.mts) runs without a window on
  // screen; a hidden window must not throttle its timers, or the test waits on them
  const hidden = process.env.DEDUPE_HIDDEN === "1"
  win = new BrowserWindow({
    width: 1200,
    height: 850,
    title: "Dupio",
    icon: path.join(__dirname, "..", "assets", "icon.png"), // Linux window and taskbar
    autoHideMenuBar: true,
    show: !hidden,
    webPreferences: { preload: path.join(__dirname, "preload.js"), backgroundThrottling: !hidden },
  })
  win.loadFile(path.join("src", "app", "index.html"))
  // the built app takes its icon from the bundle; the dev app would show Electron's
  if (!app.isPackaged) app.dock?.setIcon(path.join(__dirname, "..", "assets", "icon.png"))
})
// quitting mid-thumbnail used to leave qlmanage running for hours
const thumbJobs = new Set<ChildProcess>()
app.on("window-all-closed", () => app.quit())
// Cmd+Q and the Quit menu never reach window-all-closed: a scan running then went on
// with no window, its workers for a day. The scanner gets to stop (and save its cache) first
app.on("before-quit", (e) => {
  thumbJobs.forEach((q) => q.kill())
  if (!proc) return
  e.preventDefault()
  proc.once("close", () => app.quit())
  stop()
})
