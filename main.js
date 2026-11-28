const { app, BrowserWindow, ipcMain, dialog, shell, clipboard } = require("electron")
const crypto = require("crypto")
const { spawn, spawnSync } = require("child_process")
const fs = require("fs")
const path = require("path")

const DEDUPE = process.env.DEDUPE_PY || path.join(__dirname, "dedupe.py")
// an app opened from Finder gets a bare PATH, where python3 is macOS's own old
// 3.9 (slower, and without the packages installed for the user's Python): put
// where the user's python3 and ffmpeg live first
process.env.PATH = ["/Library/Frameworks/Python.framework/Versions/Current/bin", "/opt/homebrew/bin", "/usr/local/bin", process.env.PATH].join(":")
const PLAN_FILE = "dedupe-plan.json"
/** @type {Electron.BrowserWindow} set when the app is ready, before any IPC */
let win
/** @type {import("child_process").ChildProcess | null} */
let proc = null
/** @type {{ root: string, report: Report } | null} */
let scanned = null

/**
 * @param {string[]} args
 * @param {(line: string) => void} onLog
 * @returns {Promise<{ code: number | null, signal: NodeJS.Signals | null, out: string, cancelled: boolean, last: string }>}
 */
function run(args, onLog, nice = 0) {
  return new Promise((resolve) => {
    let out = "",
      buf = "",
      last = ""
    // detached: its own process group, so Cancel reaches the worker processes
    // and their ffmpeg runs too, not only the scanner itself
    const child = spawn("python3", ["-u", DEDUPE, ...args], {
      detached: true,
      stdio: ["ignore", "pipe", "pipe"],
      env: { ...process.env, DEDUPE_PROGRESS: "1" },
    })
    proc = child
    // gentle mode: lower priority; the worker processes it starts inherit it
    // no pid (python3 did not start): setPriority would lower the app itself
    if (nice && child.pid)
      try {
        require("os").setPriority(child.pid, nice)
      } catch {}
    child.stdout.on("data", (d) => (out += d))
    child.stderr.on("data", (d) => {
      // progress uses \r; split on both so the log stays readable
      buf += d.toString()
      const parts = buf.split(/\r|\n/)
      buf = parts.pop() ?? ""
      parts.filter(Boolean).forEach((l) => {
        if (!l.startsWith("@progress")) last = l
        onLog(l)
      })
    })
    child.on("error", (e) => {
      onLog("cannot start python3: " + e.message)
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

// '@progress<TAB>phase<TAB>n<TAB>total<TAB>path' lines drive the progress bar. A
// scan can print thousands of lines a second, so the window gets the latest
// progress and the new log lines at most every 80 ms, not one message per line.
/** @type {Progress | null} */
let lastProgress = null
/** @type {string[]} */
let logBatch = []
/** @type {NodeJS.Timeout | null} */
let flushT = null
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
}
/** @param {string} l */
const log = (l) => {
  if (l.startsWith("@progress\t")) {
    const [, phase, n, total, file] = l.split("\t")
    lastProgress = { phase, n: +n, total: +total, file }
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
/** @param {Report} report @returns {SimilarGroup[]} */
const similar = (report) => report.groups.filter((g) => g.kind === "similar")
/** @type {{ needs: (report: Report) => boolean, run: (report: Report) => void }[]} */
const MIGRATIONS = [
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
    // shared footage: older scans never looked for it, so no group is a pair of that kind
    needs: (report) => similar(report).some((g) => g.overlap == null || g.remove.some((r) => r.shared === undefined)),
    run: (report) =>
      similar(report).forEach((g) => {
        g.overlap ??= false
        g.remove.forEach((r) => (r.shared ??= null))
      }),
  },
]
/** @param {Report} report */
const pending = (report) => MIGRATIONS.filter((m) => m.needs(report))
/** @param {string} file @param {unknown} data */
function writeJson(file, data) {
  const tmp = file + ".tmp" // renamed into place: never a half-written file
  fs.writeFileSync(tmp, JSON.stringify(data, null, 2) + "\n")
  fs.renameSync(tmp, file)
}

ipcMain.handle("saved", async (_e, /** @type {string} */ root) => {
  const rp = path.join(root, "dedupe-report.json"),
    pp = path.join(root, PLAN_FILE)
  if (!fs.existsSync(rp) || !fs.existsSync(pp)) return { none: true }
  const when = fs.statSync(rp).mtime.toLocaleString()
  /** @type {Report} */
  let report
  try {
    report = JSON.parse(fs.readFileSync(rp, "utf8"))
  } catch (e) {
    return { error: "cannot read saved results: " + /** @type {Error} */ (e).message }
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
          message: "These saved results are from an older version of Dedupe",
          detail: `From ${when}.\n\nUpdate and load: bring them up to this version (your ticks and settings stay), save them, and show them.\nStart fresh: ignore them and use the default settings; nothing is scanned until you press Scan.`,
        }
      : {
          type: "question",
          buttons: ["Load saved results", "Start fresh", "Cancel"],
          defaultId: 0,
          cancelId: 2,
          message: "This folder has saved results",
          detail: `From ${when}.\n\nLoad saved results: show that scan's groups, ticks and settings.\nStart fresh: ignore them and use the default settings; nothing is scanned until you press Scan.`,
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
    // files deleted or moved since the scan: their groups are shown but disabled
    const paths = new Set()
    for (const g of report.groups) {
      for (const p of [g.keep].flat()) paths.add(p)
      for (const r of g.remove) paths.add(typeof r === "string" ? r : r.path)
    }
    const missing = [...paths].filter((p) => !fs.existsSync(path.resolve(root, p)))
    scanned = { root, report }
    return { report, missing }
  } catch (e) {
    return { error: "cannot read saved results: " + /** @type {Error} */ (e).message }
  }
})

// what the user chose, saved into dedupe-report.json: ticks as {path: ticked},
// folded groups, and the view settings over those the scan was run with
ipcMain.handle("saveChoices", (_e, /** @type {Choices} */ { ticks, view, folds }) => {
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

// Thumbnails from Quick Look (qlmanage): covers videos, HEIC, PDFs, text, anything
// Finder can preview. Cached by path+size+mtime; at most 4 run at once.
const THUMBS = path.join(app.getPath("temp"), "dedupe-thumbs")
let running = 0
/** @type {(() => void)[]} */
const waiting = []
/** @returns {Promise<void>} */
function slot() {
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
ipcMain.handle("thumb", async (_e, p) => {
  let st
  try {
    st = fs.statSync(p)
  } catch {
    return null
  }
  const key = crypto.createHash("sha1").update(`${p}|${st.size}|${st.mtimeMs}`).digest("hex")
  const out = path.join(THUMBS, key + ".png")
  if (fs.existsSync(out)) return out
  await slot()
  try {
    const dir = fs.mkdtempSync(path.join(require("os").tmpdir(), "ql-"))
    await /** @type {Promise<void>} */ (
      new Promise((r) => {
        const q = spawn("qlmanage", ["-t", "-s", "360", "-o", dir, p], { stdio: "ignore" })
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
    )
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
// a second click does nothing; if it hasn't exited after a while, SIGKILL.
// The cache is written to a temp file and renamed, so a kill can't corrupt it.
let stopping = false
/** @type {NodeJS.Timeout | null} */
let killT = null
function stop() {
  if (!proc || stopping) return
  stopping = true
  const pid = proc.pid
  /** @param {NodeJS.Signals} sig */
  const group = (sig) => {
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

ipcMain.handle("scan", async (_e, /** @type {string} */ root, /** @type {string[]} */ flags, /** @type {UiSettings} */ settings) => {
  if (proc) return { error: "already running" }
  if (!fs.existsSync(DEDUPE)) return { error: "dedupe.py not found at " + DEDUPE }
  if (!root || !fs.statSync(root, { throwIfNoEntry: false })?.isDirectory()) return { error: "not a folder: " + root }
  scanned = null
  // "--gentle" is the app's own flag: a quarter of the cores, 2 file readers, low priority
  const gentle = flags.includes("--gentle")
  flags = flags.filter((f) => f !== "--gentle")
  if (gentle) flags.push("--jobs", String(Math.max(2, Math.floor(require("os").cpus().length / 4))), "--io-threads", "2")
  const r = await run([root, "-l", ...flags], log, gentle ? 10 : 0)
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
    return { error: "bad JSON from dedupe.py: " + /** @type {Error} */ (e).message }
  }
})

ipcMain.handle("delete", async (_e, /** @type {Record<number, Split>} */ choice) => {
  if (proc) return { error: "already running" }
  if (!scanned) return { error: "scan first" }
  const planPath = path.join(path.resolve(scanned.root), PLAN_FILE)
  // edited in Python: the plan's nanosecond mtimes don't survive JS numbers
  const ed = spawnSync("python3", [path.join(__dirname, "edit_plan.py"), planPath, String(scanned.report.groups.length)], {
    input: JSON.stringify(choice),
    encoding: "utf8",
  })
  if (ed.status !== 0) return { error: (ed.stderr || "cannot edit plan").trim() }
  if (ed.stdout.trim() === "0") return { error: "nothing ticked" }

  const r = await run(["--delete", planPath], log)
  scanned = null // files moved: the report is stale
  return r.code ? { error: "delete exited " + r.code } : { ok: true }
})

app.whenReady().then(() => {
  win = new BrowserWindow({
    width: 1200,
    height: 850,
    title: "dedupe",
    webPreferences: { preload: path.join(__dirname, "preload.js") },
  })
  win.loadFile("index.html")
})
// quitting mid-thumbnail used to leave qlmanage running for hours
const thumbJobs = new Set()
app.on("window-all-closed", () => {
  stop()
  thumbJobs.forEach((q) => q.kill())
  app.quit()
})
