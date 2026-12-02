// typed as inputs so .value, .checked and .dataset check; every id and class is
// fixed in index.html or the HTML built below
const $ = (id: string) => document.getElementById(id) as HTMLInputElement
const $$ = (sel: string, root: ParentNode = document) => [...root.querySelectorAll(sel)] as HTMLInputElement[]
// the nearest match for `sel` from where an event happened
const up = (e: Event, sel: string) => (e.target as Element).closest(sel) as HTMLInputElement | null
type FileInfo = { path: string; size: number; best: boolean; r: Removal | null }
type Est = (n: number, folded: boolean) => number
type Meas = { tile: number; width: number; cols: number; tileH: number; gap: number; head: number; folded: number }
const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" } as Record<string, string>
const esc = (s: unknown) => String(s).replace(/[&<>"]/g, (c) => ESC[c])
// the words each system uses for its file manager and its Trash
const FILES = api.platform === "darwin" ? "Finder" : api.platform === "win32" ? "Explorer" : "Files"
const TRASH = api.platform === "win32" ? "Recycle Bin" : "Trash"
const SEP = api.platform === "win32" ? "\\" : "/"
const folderOf = (root: string) => root.replace(/[\\/]$/, "") + SEP
if (api.platform === "win32") {
  $("del").textContent = `Move to ${TRASH}`
  document.querySelector(".hint")!.textContent = `Files go to the ${TRASH} and can be put back.`
}
// at most 3 digits before the point: 1000 KB shows as 1.0 MB, not 1000.0 KB
const human = (n: number, decimals = 1) => {
  const u = ["B", "KB", "MB", "GB", "TB"]
  let i = 0
  while (n >= 1000 && i < 4) {
    n /= 1024
    i++
  }
  return (i ? n.toFixed(decimals) : n) + " " + u[i]
}
const ICON = (p: string) =>
  /\.(mp4|m4v|mov|mkv|avi|wmv|asf|flv|f4v|webm|mpe?g|3gp|3g2|ts|mts|m2ts|m2t|vob|ogv|mxf)$/i.test(p)
    ? "🎬"
    : /\.(jpe?g|png|gif|bmp|webp|tiff?|heic|heif|avif)$/i.test(p)
      ? "🖼"
      : "📄"
let report: Report | null = null,
  busy = false
let toastT: number | undefined
// the results on screen, for code that only runs while some are shown
const shown = () => {
  if (!report) throw new Error("no results shown")
  return report
}
function toast(msg: string) {
  const t = $("toast")
  t.textContent = msg
  t.hidden = false
  t.hidePopover() // shown again on top: above a dialog opened since
  t.showPopover()
  clearTimeout(toastT)
  toastT = setTimeout(() => (t.hidden = true), 3500)
}

// log lines arrive in batches; keep the last LOG_MAX and redraw once per frame
const LOG_MAX = 2000
let logLines: { at: string; text: string }[] = [],
  logDirty = false
api.onLog((lines) => {
  const at = new Date().toTimeString().slice(0, 8)
  logLines.push(...lines.map((text) => ({ at, text })))
  if (logLines.length > LOG_MAX) logLines = logLines.slice(-LOG_MAX)
  if (!logDirty) {
    logDirty = true
    requestAnimationFrame(drawLog)
  }
})
function drawLog() {
  logDirty = false
  if ($("log").hidden) return
  const el = $("log")
  el.replaceChildren(
    ...logLines.map(({ at, text }) => {
      const line = document.createElement("div")
      if (text.startsWith("Warning:")) line.className = "warn"
      if (text.startsWith("Error:")) line.className = "err"
      line.textContent = `${at}  ${text}\n`
      return line
    }),
  )
  el.scrollTop = el.scrollHeight
}
function clearLog() {
  logLines = []
  $("log").textContent = ""
}
$("logbtn").onclick = () => {
  $("log").hidden = !$("log").hidden
  $("logbtn").classList.toggle("on", !$("log").hidden)
  drawLog()
}
$("types").addEventListener("click", (e) => {
  const b = up(e, "button")
  if (!b || busy) return
  $$("button", $("types")).forEach((x) => x.classList.toggle("on", x === b))
  applyTypes()
})
// options that only apply to videos (or only to images) are greyed out on the other tab
function applyTypes() {
  const t = $$(".on", $("types"))[0].dataset.t ?? ""
  const vid = t.includes("video"),
    img = t.includes("image")
  ;["clips", "minvid", "vd", "deepdamage"].forEach((id) => ($(id).disabled = !vid))
  ;["minimg", "id"].forEach((id) => ($(id).disabled = !img))
  $("minsize").disabled = !$("other").checked
  $("cropclips").disabled = !vid || !$("clips").checked
}
$("other").addEventListener("change", applyTypes)
$("clips").addEventListener("change", applyTypes)
applyTypes()
$("optbtn").onclick = () => {
  $("opts").hidden = !$("opts").hidden
  $("optbtn").classList.toggle("on", !$("opts").hidden)
}

// progress: the latest update is drawn once per frame, however fast lines arrive
let pending: Progress | null = null,
  scanRoot = ""
api.onProgress((p) => {
  if (!pending) requestAnimationFrame(drawProgress)
  pending = p
})
// groups the scanner calls final before it ends, shown while it runs and usable like
// finished results, except the Trash: its plan is only written when the scan ends
let preview: Group[] = []
let previewT = 0
// results on screen that are not a finished scan: no Trash for them (see setIncomplete)
let incomplete: "" | "scanning" | "cancelled" | "failed" = ""
api.onGroups((g) => {
  if (incomplete !== "scanning") return
  preview.push(...g)
  if (!previewT) previewT = requestAnimationFrame(drawPreview)
})
// only the ticks the user changed while scanning, by path: the auto-tick of a preview
// group can differ from the report's (a keeper's damage check lands later)
let touched: Map<string, boolean> = new Map()
function touch(gis: number[]) {
  if (incomplete !== "scanning") return
  for (const gi of gis) {
    const g = shown().groups[gi]
    for (let fi = 0; fi < nFiles(g); fi++) touched.set(fileOf(g, fi).path, !!ticks.get(key(gi, fi)))
  }
}
// new groups only append (gi stays), so folds by group number hold
function drawPreview() {
  previewT = 0
  if (incomplete !== "scanning" || !preview.length) return
  report = { root: scanRoot, files_scanned: 0, groups: preview, reclaimable_bytes: preview.reduce((n, g) => n + g.reclaimable, 0) }
  render(true)
  restoreTicks(Object.fromEntries(touched))
  $("notice").hidden = false
}
const NOTICE = {
  scanning: "Scan in progress: these results may change and more groups may appear as it goes on. Moving to the Trash opens when it finishes.",
  cancelled: "Scan cancelled: these are the groups found before it stopped. Scan again to move files to the Trash.",
  failed: "Scan stopped by an error: these are the groups found before it. Scan again to move files to the Trash.",
}
function setIncomplete(s: typeof incomplete) {
  incomplete = s
  $("notice").hidden = !s || (s === "scanning" && !preview.length)
  if (s) $("noticetext").textContent = NOTICE[s]
  $("noticex").hidden = s === "scanning" // stays up until the scan ends
  updateSum()
}
$("noticex").onclick = () => ($("notice").hidden = true)

function drawProgress() {
  const p = pending
  pending = null
  if (!p || !busy) return
  $("pphase").textContent = p.phase
  const known = p.total > 0
  const pct = known ? Math.min(100, Math.floor((p.n / p.total) * 100)) : 0
  $("pcount").textContent = known ? `${p.n.toLocaleString()} / ${p.total.toLocaleString()} · ${pct}%` : p.n ? `${p.n.toLocaleString()} files` : ""
  $("pfill").classList.toggle("indet", !known)
  $("pfill").style.width = pct + "%"
  $("pstep").textContent = p.steps ? `Step ${p.step} of ${p.steps}` : ""
  const r = folderOf(scanRoot)
  $("pfile").textContent = p.file ? (p.file.startsWith(r) ? p.file.slice(r.length) : p.file) : ""
}

function setBusy(b: boolean) {
  busy = b
  $("prog").hidden = !b
  if (b) {
    $("pphase").textContent = "Starting…"
    $("pcount").textContent = ""
    $("pfile").textContent = ""
    $("pstep").textContent = ""
    $("pfill").style.width = "0"
    $("pfill").classList.add("indet")
  }
  // one button: Scan, or Cancel while a scan, merge or Trash step runs
  $("scan").disabled = false
  $("scan").textContent = b ? "Cancel" : "Scan"
  $("scan").classList.toggle("primary", !b)
  $("pick").disabled = b
  // a scan runs with the options it started with: changing one mid-scan would show
  // settings the results were not made with. inert, not disabled, so each control
  // keeps its own disabled rule (cropped clips needs clips) for after the scan
  for (const el of [$("opts"), $("types"), $("root"), $("other").closest("label")]) {
    if (!el) continue
    el.inert = b
    el.classList.toggle("locked", b)
  }
  updateSum()
}

// the settings a scan used are saved with its results and restored on load
const SETTINGS = ["minvid", "minimg", "minsize", "vd", "id", "sf", "other", "clips", "cropclips", "deepdamage", "perf", "all", "thr", "sure", "sort"]
function getSettings() {
  const o: UiSettings = { types: $$(".on", $("types"))[0].dataset.t ?? "" }
  SETTINGS.forEach((id) => (o[id] = $(id).type === "checkbox" ? $(id).checked : $(id).value))
  return o
}
function applySettings(o: UiSettings | undefined) {
  if (!o) return
  // a setting the saved scan predates was not used by it: its default, not what is on screen
  SETTINGS.forEach((id) => {
    const v = id in o ? o[id] : DEFAULTS[id]
    $(id).type === "checkbox" ? ($(id).checked = !!v) : ($(id).value = String(v))
  })
  const tab = $$(":scope > *", $("types")).find((b) => b.dataset.t === o.types)
  if (tab) $$("button", $("types")).forEach((x) => x.classList.toggle("on", x === tab))
  applyTypes()
}
const DEFAULTS = getSettings() // as the page first loads: for a setting a saved report lacks

// choosing a folder that was scanned before offers its saved results.
// Returns 'new' (never scanned), 'loaded', 'fresh', or nothing (cancelled/failed).
async function chose(root: string) {
  if (!root || busy) return
  const r = await api.saved(root)
  if ("error" in r) {
    toast(r.error)
    return
  }
  if ("none" in r) return "new"
  if ("report" in r) {
    clearLog()
    applySettings(r.report.ui)
    missing = new Set(r.missing || [])
    show(r.report, "Loaded saved results.")
    const gone = shown().groups.filter((g, gi) => groupOff(gi)).length
    toast(
      `Loaded saved results${r.report.ui ? " and their settings" : ""}` +
        (gone ? ` · ${gone} group${gone === 1 ? "" : "s"} already cleaned up or changed` : ""),
    )
    return "loaded"
  } else if ("fresh" in r) {
    startFresh()
    return "fresh"
  }
}
// the saved results are set aside; the settings on screen stay, since they are
// the ones the user just chose for this scan (once they were reset to the defaults)
function startFresh() {
  clearLog()
  setIncomplete("")
  report = null
  ticks = new Map()
  missing = new Set()
  $("out").innerHTML = '<div class="empty">Folder ready. Adjust the options if you like, then press Scan.</div>'
  updateSum()
  toast("Folder ready · your current settings")
}
$("pick").onclick = async () => {
  const p = await api.pick()
  if (p) {
    $("root").value = p
    chose(p)
  }
}
$("root").addEventListener("change", () => chose($("root").value.trim()))

function show(rep: Report | null, msg: string) {
  report = rep
  setIncomplete("")
  // saved folds by group number: the report keeps its group order (see the plan)
  const sf = rep?.folds
  foldAll = sf?.all === true
  folds = new Set((Array.isArray(sf?.flip) ? sf.flip : []).filter((gi) => Number.isInteger(gi) && gi >= 0 && gi < (rep?.groups.length ?? 0)))
  foldLabel()
  if (report) autoZoom(report.groups.reduce((n, g) => n + nFiles(g), 0))
  if (!report) {
    $("out").innerHTML = '<div class="empty">No duplicates found.</div>'
    updateSum()
    return
  }
  ticks = new Map()
  render(true)
  if (report.ticks) restoreTicks(report.ticks)
}

// one click is enough to cancel: the button waits while the scan saves what it has
$("scan").onclick = () => {
  if (!busy) return scan()
  $("scan").disabled = true
  $("scan").textContent = "Stopping…"
  api.cancel()
}
async function scan() {
  let root = $("root").value.trim()
  // no folder yet: Scan asks for one, then scans it (unless its saved results
  // were loaded instead, or the picker / saved-results prompt was cancelled)
  if (!root) {
    const p = await api.pick()
    if (!p) return
    $("root").value = root = p
    const r = await chose(p)
    if (r !== "new" && r !== "fresh") return
  }
  scanRoot = root
  const flags = [
    "--min-size",
    $("minsize").value || "0",
    "--min-video-size",
    $("minvid").value || "0",
    "--min-image-size",
    $("minimg").value || "0",
    "--video-distance",
    $("vd").value,
    "--image-distance",
    $("id").value,
    "--same-folder",
    $("sf").value,
  ]
  const types = $$(".on", $("types"))[0].dataset.t + ($("other").checked ? ",other" : "")
  flags.push("--types", types)
  if ($("clips").checked && !$("clips").disabled) flags.push("--clips")
  if ($("cropclips").checked && !$("cropclips").disabled) flags.push("--cropped-clips")
  if ($("deepdamage").checked && !$("deepdamage").disabled) flags.push("--deep-damage-check")
  if (!$("perf").checked) flags.push("--gentle")
  if ($("all").checked) flags.push("--all")
  clearLog()
  $("out").innerHTML = '<div class="empty">Scanning… duplicates will show here as they are found.</div>'
  report = null
  ticks = new Map()
  setBusy(true)
  missing = new Set()
  preview = []
  touched = new Map()
  foldAll = false
  folds = new Set()
  foldLabel()
  setIncomplete("scanning")
  scanEnded(await api.scan(root, flags, getSettings()))
}
function scanEnded(r: ScanResult) {
  setBusy(false)
  cancelAnimationFrame(previewT)
  drawPreview() // a batch that came in this frame
  if ("cancelled" in r || "error" in r) {
    // what was found stays to look at; main.ts has no plan for it, so no Trash
    setIncomplete(!report ? "" : "cancelled" in r ? "cancelled" : "failed")
    if (!report) $("out").innerHTML = "cancelled" in r ? '<div class="empty">Scan cancelled before any duplicates were found.</div>' : ""
    toast("cancelled" in r ? "Scan cancelled" : r.error)
    return
  }
  // what the user ticked while it ran carries over by path; folds by group number,
  // so only if the batches are the report's first groups in the same order
  const fin = r.report
  const lined = !!fin && preview.length <= fin.groups.length && preview.every((g, gi) => keepOf(g)[0] === keepOf(fin.groups[gi])[0])
  if (fin && touched.size) fin.ticks = Object.fromEntries(touched)
  if (fin && lined && (foldAll || folds.size)) fin.folds = { all: foldAll, flip: [...folds] }
  preview = []
  touched = new Map()
  show(fin, "Scan finished.")
  if (fin && (fin.ticks || fin.folds)) saveChoices()
}

// how sure we are a copy is the same thing: 100% for identical bytes; for similar
// media, picture distance against the current limit, scaled down by poor sound
function conf(g: Group, r: Removal) {
  if (g.kind === "exact") return 1
  const limit = g.media === "image" ? +$("id").value : +$("vd").value
  let c = Math.max(0, 1 - (r.distance || 0) / (limit + 1))
  if (r.sound != null) c *= 0.5 + 0.5 * Math.max(0, r.sound)
  return c
}
const groupConf = (g: Group) => (g.kind === "exact" ? 1 : Math.min(...g.remove.map((r) => conf(g, r))))

const rel = (p: string) => {
  const r = folderOf(shown().root)
  return p.startsWith(r) ? p.slice(r.length) : p
}

// Every file in a group has a Trash box, the suggested best one included.
// The details line of a similar file is "1280x720  h264  0:20  4.1 MiB  1.6 Mb/s"
// (an image: "4000x3000  jpg  2.1 MiB"). Fields that are not the same across a
// group's copies are highlighted on every tile of it; bitrate only when it is the
// one thing that differs.
const FIELDS = {
  6: ["Resolution", "Codec", "Length", "Size", "Bitrate", "Format"],
  3: ["Resolution", "Format", "Size"],
} as Record<number, string[]>
const OBVIOUS = ["Length", "Resolution", "Size", "Format", "Codec", "Bitrate"] // most noticeable difference first
const extOf = (p: string) => (/\.([^./\\]+)$/.exec(p) || [, "?"])[1].toLowerCase()
// a video's line gets its container (mp4, mkv, mov) added, so copies that differ
// only there still show what differs
function parts(info: string | undefined, path: string, video: boolean) {
  const a = (info || "").trim().split(/\s{2,}/)
  if (video && a.length === 5) a.push(extOf(path))
  return a
}
// for when two copies round to the same "1.8 MB": per size, the fewest decimals
// that tell it apart from the group's other sizes; exact bytes only as the last resort
function sizeText(g: SimilarGroup, b: number) {
  const others = sizesOf(g).filter((o) => o !== b)
  for (const d of [1, 2, 3]) if (others.every((o) => human(o, d) !== human(b, d))) return human(b, d)
  return b.toLocaleString() + " bytes"
}
const sizesOf = (g: SimilarGroup) => [g.keep_size, ...g.remove.map((r) => r.size)]
const diffCache: WeakMap<Group, Set<number>> = new WeakMap()
function differs(g: Group): Set<number> {
  const known = diffCache.get(g)
  if (known) return known
  const out: Set<number> = new Set()
  if (g.kind !== "exact") {
    const video = g.media === "video"
    const rows = [parts(g.keep_info, g.keep, video), ...g.remove.map((r) => parts(r.info, r.path, video))]
    const n = rows[0].length
    if (FIELDS[n] && rows.every((r) => r.length === n))
      for (let i = 0; i < n; i++) {
        const vals = rows.map((r) => r[i])
        if (FIELDS[n][i] === "Bitrate")
          continue // judged last, below
        else if (FIELDS[n][i] === "Size") {
          const s = sizesOf(g)
          if (new Set(s).size > 1) out.add(i)
        } else if (new Set(vals).size > 1) out.add(i)
      }
    // bitrate only matters when nothing else tells the copies apart
    const bi = FIELDS[n] ? FIELDS[n].indexOf("Bitrate") : -1
    if (bi >= 0 && !out.size && new Set(rows.map((r) => r[bi])).size > 1) out.add(bi)
  }
  diffCache.set(g, out)
  return out
}
function infoHTML(g: SimilarGroup, info: string, path: string, bytes: number) {
  const p = parts(info, path, g.media === "video"),
    dif = differs(g),
    names = FIELDS[p.length]
  // what differs leads, the most noticeable first; the rest keep their order
  const idx = p.map((v, i) => i)
  if (names) idx.sort((a, b) => +dif.has(b) - +dif.has(a) || (dif.has(a) ? OBVIOUS.indexOf(names[a]) - OBVIOUS.indexOf(names[b]) : a - b))
  return idx
    .map((i) => {
      let v = p[i]
      // the size is drawn from bytes, in the same units as everywhere else in the app
      if (names?.[i] === "Size") v = dif.has(i) ? sizeText(g, bytes) : human(bytes)
      if (!dif.has(i) || !names) return `<span>${esc(v)}</span>` // span: a value never splits over two lines
      return `<span class="dif" title="${names[i]} differs between the copies in this group">${esc(v)}</span>`
    })
    .join(" · ")
}

// Trashing every copy of a group is allowed; the confirm step warns about it.
function tile(gi: number, fi: number) {
  const g = shown().groups[gi],
    f = fileOf(g, fi),
    sim = g.kind === "similar" ? g : null
  const exact = g.kind === "exact",
    r = f.r,
    p = f.path
  const gone = isGone(p),
    off = groupOff(gi)
  const extra: [string, string][] = []
  // [text, tooltip]
  if (r && r.mirrored) extra.push(["mirrored", "A left-right flipped copy"])
  if (r && r.cropped) extra.push(["cropped", "Shows less of the picture than the longer video: its edges were cut off"])
  if (r?.lost?.length)
    extra.push([
      `not ticked: ${r.lost.join(", ")}`,
      `The merged video does not hold all of this part: ${r.lost.join("; ")}. So it is not ticked for you`,
    ])
  const clip = r?.clip_at
    ? `<span class="badge b-dist" title="Where this clip sits inside the longer video, in seconds">clip ${r.clip_at[0].toFixed(0)}–${r.clip_at[1].toFixed(0)}s</span>`
    : ""
  const place = f.best ? sim?.keep_place : r?.place
  const info = g.kind === "exact" ? human(g.size) : r ? r.info : g.keep_info
  const sound = r ? r.sound : null
  const snd = sound == null ? "" : `<span class="badge ${sound < +$("thr").value ? "b-low" : "b-ok"}">sound ${sound.toFixed(2)}</span> `
  // 0.0 says only "same pictures", which the match % already does
  const dist =
    r && !exact && r.distance.toFixed(1) !== "0.0"
      ? `<div class="tags left"><span class="badge b-dist" title="Picture difference from the kept copy: how many of 64 fingerprint bits differ on average">diff ${r.distance.toFixed(1)}</span></div>`
      : ""
  const c = r ? conf(g, r) : null
  const damage = f.best ? sim?.keep_damage : r?.damage
  const unchecked = f.best && sim && !sim.hold && !sim.keep_checked
  const bad = damage
    ? `<span class="badge ${/^not (proven sound|checked)/.test(damage) ? "b-low" : "b-bad"}" title="Not proven sound: “${esc(damage)}”. It may not play to the end or may show glitches">${/^not (proven sound|checked)/.test(damage) ? "Not proven sound" : "Damaged"}</span>`
    : unchecked
      ? '<span class="badge b-low" title="This copy was never checked for damage (an older scan), so nothing here is ticked for you. Scan again to check it">Not checked</span>'
      : ""
  const cb = c == null ? "" : `<div class="tags top"><span class="badge b-conf ${c < 0.7 ? "lo" : ""}">match ${Math.round(c * 100)}%</span></div>`
  return `<div class="f ${gone ? "gone" : ""}" data-path="${esc(p)}" data-g="${gi}" data-f="${fi}" ${gone ? "" : 'tabindex="0"'}>
    <div class="thumb" ${gone ? "" : `data-thumb="${esc(p)}" title="Click to open"`}><span class="ico">${gone ? "Missing" : ICON(p)}</span>
      ${gone ? "" : `<label class="pick"><input type="checkbox" class="rm" data-g="${gi}" data-f="${fi}" ${off ? "disabled" : ""}><span class="pk-keep">✓ Keep</span><span class="pk-trash">🗑 Trash</span></label>`}
      <div class="tags">${gone ? '<span class="badge b-gone">Missing</span>' : ""}${bad}${f.best && !sim?.hold && !damage && !unchecked ? '<span class="badge b-keep" title="The copy we recommend keeping">Recommended</span>' : ""}${f.best && sim?.merged ? '<span class="badge b-ok" title="Made from the other videos in this group. Only this keeps it and ticks them for the Trash">Merged</span>' : ""}${f.best && sim?.hold && !sim.overlap && !sim.merged ? '<span class="badge b-ok" title="The full-length video">Full video</span>' : ""}${r?.sharper ? '<span class="badge b-ok" title="Higher resolution, or a clearly higher bitrate, than the full video: the better copy of this part">Sharper</span>' : ""}${snd}${clip}${place ? `<span class="badge b-dist" title="Where this video sits in the footage the group shares, in seconds from the earliest start">at ${place[0].toFixed(0)}–${place[1].toFixed(0)}s</span>` : ""}</div>${cb}${dist}</div>
    <div class="meta">
      <div class="name" title="${esc(p)}">${esc(rel(p))}</div>
      ${sim ? timeline(sim, f.best ? null : r) : ""}
      <div class="info">${[info ? (g.kind === "exact" ? esc(info) : infoHTML(g, info, p, f.size)) : "", ...extra.map(([t, why]) => `<span title="${esc(why)}">${esc(t)}</span>`)].filter(Boolean).join(" · ")}</div>
    </div>
    <div class="acts">
      ${gone ? "" : `<button data-a="open">Open</button><button data-a="reveal">${FILES}</button>`}<button data-a="copy" title="Copy the full path">Copy</button>
      ${gone || off ? "" : '<button data-a="only" class="only" title="Keep only this file; trash the others in this group">Only this</button>'}

    </div></div>`
}

// Ticks live here, not in the checkboxes, which are redrawn on every re-sort.
let ticks: Map<string, boolean> = new Map()
let order: number[] = []
let missing: Set<string> = new Set()
// folded groups: foldAll is the default (set by Collapse/Expand all), folds holds
// the groups toggled one by one away from it; kept across re-sorts, reset per report
let foldAll = false
let folds: Set<number> = new Set()
const isFolded = (gi: number) => foldAll !== folds.has(gi)
function setFold(sec: HTMLElement, gi: number) {
  const f = isFolded(gi)
  sec.classList.toggle("collapsed", f)
  sec.querySelector(".fold")?.setAttribute("aria-expanded", String(!f))
  if (report) guessStyle(sec, sizeGuess())
}
const keepOf = (g: Group) => [g.keep].flat()
const isGone = (p: string) => missing.has(p)
// dataset values come as strings, loop indexes as numbers: both make the same key
const key = (gi: number | string, fi: number | string) => gi + ":" + fi
// a group's files: the suggested keeper(s) first, then the suggested removals
const nFiles = (g: Group) => keepOf(g).length + g.remove.length
const biggest = (g: Group) => (g.kind === "exact" ? g.size : Math.max(g.keep_size, ...g.remove.map((r) => r.size)))
function fileOf(g: Group, fi: number): FileInfo {
  if (g.kind === "exact") return { path: [...g.keep, ...g.remove][fi], size: g.size, best: fi < g.keep.length, r: null }
  if (fi === 0) return { path: g.keep, size: g.keep_size, best: true, r: null }
  const r = g.remove[fi - 1]
  return { path: r.path, size: r.size, best: false, r }
}
function eachFile(fn: (g: Group, gi: number, fi: number, f: FileInfo) => void) {
  shown().groups.forEach((g, gi) => {
    for (let fi = 0; fi < nFiles(g); fi++) fn(g, gi, fi, fileOf(g, fi))
  })
}
const present = (g: Group, gi: number) => [...Array(nFiles(g)).keys()].filter((fi) => !isGone(fileOf(g, fi).path))
// nothing to clean up when fewer than two copies are still there
const groupOff = (gi: number) => present(shown().groups[gi], gi).length < 2
const usable = (gi: number, fi: number) => !groupOff(gi) && !isGone(fileOf(shown().groups[gi], fi).path)
const keepsOne = (gi: number) => present(shown().groups[gi], gi).some((fi) => !ticks.get(key(gi, fi)))

// the Sort buttons stand in for the hidden select, which the saved settings use
function syncSort() {
  $$("button", $("sortseg")).forEach((b) => b.classList.toggle("on", b.dataset.s === $("sort").value))
}
$("sortseg").addEventListener("click", (e) => {
  const b = up(e, "button")
  if (!b) return
  $("sort").value = b.dataset.s ?? ""
  syncSort()
  if (report) {
    render(false)
    saveChoices()
  }
})
function render(retick: boolean) {
  syncSort()
  if (retick || !ticks.size) autoTick(false)
  const groups = shown().groups
  order = groups.map((g, gi) => gi)
  const by = $("sort").value
  // name sorts by text, the others by number
  const sorts: Record<string, (g: Group) => [any, number]> = {
    conf: (g) => [-groupConf(g), -g.reclaimable],
    bytes: (g) => [-g.reclaimable, 0],
    biggest: (g) => [-biggest(g), -g.reclaimable],
    count: (g) => [-nFiles(g), -g.reclaimable],
    name: (g) => [rel(keepOf(g)[0]).toLowerCase(), 0],
  }
  const keys = order.map((gi) => sorts[by](groups[gi]))
  // groups with fewer than two copies left have nothing to clean up: last, whatever the sort
  const off = order.map(groupOff)
  order.sort((a, b) => {
    const ka = keys[a],
      kb = keys[b]
    return +off[a] - +off[b] || (ka[0] < kb[0] ? -1 : ka[0] > kb[0] ? 1 : ka[1] - kb[1])
  })
  // every group is in the page at once, so the scrollbar is the real length;
  // content-visibility skips laying out groups off screen, and each one's
  // estimated height stands in until it is first drawn
  const est = sizeGuess()
  io.disconnect()
  far.disconnect() // let the old tiles go
  $("out").innerHTML = order.map((gi, pos) => groupHTML(gi, pos, est)).join("")
  syncTiles()
  loadThumbs()
  requestAnimationFrame(calibrate)
  setTimeout(calibrate, 300) // again once the first groups are fully laid out
}
// height of a group before it is drawn (contain-intrinsic-size: the content box,
// so no padding or border): the header plus rows of tiles. A first guess from
// the zoom and window width, then measured from a drawn group (calibrate), so
// the scrollbar barely moves as groups come into view.
let meas: Meas | null = null
function firstGuess(tile: number, width: number): Meas {
  const compact = tile < 210,
    gap = compact ? 8 : 12
  return {
    tile,
    width,
    cols: Math.max(1, Math.floor((width + gap) / (tile + gap))),
    tileH: tile * 0.625 + (compact ? 60 : 105),
    gap,
    head: 34 + (compact ? 8 : 12),
    folded: 34,
  }
}
function sizeGuess(): Est {
  const tile = +$("zoom").value || 240,
    compact = tile < 210,
    gap = compact ? 8 : 12
  const width = Math.max(200, $("out").clientWidth - 36 - 2 * (compact ? 10 : 14) - 2)
  const m = meas && meas.tile === tile && meas.width === width ? meas : firstGuess(tile, width)
  return (n, folded) => {
    const rows = Math.ceil(n / m.cols)
    return folded ? m.folded : m.head + rows * m.tileH + (rows - 1) * m.gap
  }
}
function guessStyle(sec: HTMLElement, est: Est) {
  const g = shown().groups[+(sec.dataset.g ?? 0)]
  sec.style.containIntrinsicSize = `auto ${est(nFiles(g), sec.classList.contains("collapsed")).toFixed(2)}px`
}
// measure one drawn open group (and a folded one, if any), then re-guess all
const hOf = (el: Element) => el.getBoundingClientRect().height // fractional, unlike offsetHeight
const contentH = (el: Element) => {
  const c = getComputedStyle(el)
  return hOf(el) - parseFloat(c.paddingTop) - parseFloat(c.paddingBottom) - parseFloat(c.borderTopWidth) - parseFloat(c.borderBottomWidth)
}
function calibrate() {
  if (!report) return
  const tile = +$("zoom").value || 240
  const width = Math.max(200, $("out").clientWidth - 36 - 2 * (tile < 210 ? 10 : 14) - 2)
  const open = $$("#out .g:not(.collapsed):not(.off)").find((s) => $$(".f", s)[0]?.offsetHeight)
  const shut = $$("#out .g.collapsed:not(.off)").find((s) => s.offsetHeight)
  if (!open && !shut) return
  const prev = meas && meas.tile === tile && meas.width === width ? meas : null
  const m = { ...(prev || firstGuess(tile, width)) }
  if (open) {
    const files = $$(".files", open)[0],
      cs = getComputedStyle(files)
    m.cols = cs.gridTemplateColumns.split(" ").length
    m.tileH = hOf($$(".f", files)[0])
    m.gap = parseFloat(cs.rowGap) || 0
    m.head = contentH(open) - hOf(files)
  }
  if (shut) m.folded = contentH(shut)
  meas = m
  const est = sizeGuess()
  $$("#out .g").forEach((s) => guessStyle(s, est))
  if (holding) keepAnchor()
}

// the video's stretch drawn on a bar as long as the group's shared footage; in a
// merged group the bar is the merged video: full on it, each part's stretch on the parts
function timeline(g: SimilarGroup, r: Removal | null) {
  const span = (x: Removal) => (g.merged ? x.clip_at : x.place)
  const end = Math.max(g.merged ? 0 : (g.keep_place?.[1] ?? 0), ...g.remove.map((x) => span(x)?.[1] ?? 0))
  const place = r ? span(r) : g.merged ? ([0, end] as [number, number]) : g.keep_place
  if (!place || !(end > 0)) return ""
  const pct = (s: number) => ((100 * s) / end).toFixed(1) + "%"
  return `<div class="tl"><i style="--a:${pct(place[0])};--w:${pct(place[1] - place[0])}"></i></div>`
}

function groupHTML(gi: number, pos: number, est: Est | null) {
  const g = shown().groups[gi]
  const exact = g.kind === "exact"
  const title = exact
    ? "Identical files"
    : g.merged
      ? "Merged into one video · its parts are ticked for the Trash"
      : g.overlap
        ? "Videos that share part of their footage · all kept"
        : g.hold
          ? "Sharper clip of a longer video · both kept"
          : g.remove.some((r) => r.clip_at)
            ? "Clips cut from a longer video"
            : `Similar ${g.media}s`
  const off = groupOff(gi)
  const why = "Nothing to clean up: fewer than two of these copies still exist."
  const files = [...Array(nFiles(g)).keys()].map((fi) => tile(gi, fi))
  const fold = isFolded(gi)
  const guess = est ? ` style="contain-intrinsic-size: auto ${Math.round(est(nFiles(g), fold))}px"` : ""
  return `<section class="g ${off ? "off" : ""} ${fold ? "collapsed" : ""}" data-g="${gi}"${guess}>${off ? `<div class="offnote">${why}</div>` : ""}
    <h3><button class="fold" data-ga="fold" aria-expanded="${!fold}" title="Collapse or expand this group">▾</button>#${pos + 1} ${title} <small>· ${nFiles(g)} files · frees up to ${human(g.reclaimable)} · match ${Math.round(groupConf(g) * 100)}%</small>
      <span class="wipetag">Whole group goes to ${TRASH}</span>
      ${off ? "" : `<span class="gacts">${!exact && g.overlap ? `<button data-ga="merge" title="Join these videos into one new video, re-encoded, beside the first. Shows what it will make first">Merge</button>` : ""}<button data-ga="auto" title="Keep the recommended copy, trash the rest">Auto</button><button data-ga="none" title="Trash nothing in this group">Skip</button><button data-ga="all" class="danger" title="Trash every copy in this group">Trash all</button></span>`}</h3>
    <div class="files">${files.join("")}</div></section>`
}

// sure enough to tick without asking: identical bytes always; a similar copy
// only with a match at the "Auto-tick match" level, sound that agrees (when there
// is sound), not mirrored or cropped, and not a sharper clip of a longer video; nothing in
// a group whose kept copy is not proven sound (fail safe: docs/architecture.md)
function sure(g: Group, f: FileInfo) {
  if (g.kind === "exact" || !f.r) return true
  if (g.keep_damage || !g.keep_checked) return false
  // a merged video holds its parts, but not what the merge lost of one (HDR, surround);
  // `lost` missing: merged before it was recorded, so unknown
  if (g.merged) return !!f.r.lost && !f.r.lost.length
  if (g.hold) return false // a keep-both group
  const r = f.r
  return !r.sharper && !r.mirrored && !r.cropped && conf(g, r) * 100 >= +$("sure").value && !(r.sound != null && r.sound < +$("thr").value)
}
// automatic choice for one group: keep the best copy, trash the others we are
// sure of; if the best copy is gone, keep the best one still there
function autoGroup(gi: number) {
  const g = shown().groups[gi]
  for (let fi = 0; fi < nFiles(g); fi++) {
    const f = fileOf(g, fi)
    ticks.set(key(gi, fi), !f.best && usable(gi, fi) && sure(g, f))
  }
  if (!groupOff(gi) && !keepsOne(gi)) ticks.set(key(gi, present(g, gi)[0]), false)
}
function autoTick(sync = true) {
  ticks = new Map()
  shown().groups.forEach((g, gi) => autoGroup(gi))
  if (sync) syncTiles()
}
// "Tick all" ticks every suggested removal; the suggested keeper and every file
// in a keep-both group (a sharper clip, shared footage) stay
function setAll(v: boolean) {
  eachFile((g, gi, fi, f) => ticks.set(key(gi, fi), v && !f.best && !(g.kind === "similar" && g.hold && !g.merged) && usable(gi, fi)))
  shown().groups.forEach((g, gi) => {
    if (!groupOff(gi) && !keepsOne(gi)) ticks.set(key(gi, present(g, gi)[0]), false)
  })
  syncTiles()
  touch(shown().groups.map((g, gi) => gi))
  saveChoices()
}

// what the user chose is saved with the results shortly after each change and put
// back when they are loaded again: ticks by path, folded groups, the view settings
const VIEW = ["sort", "thr", "sure"]
let saveT: number | undefined
function saveChoices() {
  clearTimeout(saveT)
  saveT = setTimeout(() => {
    if (!report || incomplete) return // not saved results: nothing to save into
    api.saveChoices(currentChoices())
  }, 400)
}
function currentChoices(): Choices {
  const ticked: Record<string, boolean> = {}
  const view: UiSettings = {}
  eachFile((g, gi, fi, f) => (ticked[f.path] = !!ticks.get(key(gi, fi))))
  VIEW.forEach((id) => (view[id] = $(id).value))
  return { ticks: ticked, view, folds: { all: foldAll, flip: [...folds] } }
}
function restoreTicks(saved: Record<string, boolean>) {
  eachFile((g, gi, fi, f) => {
    const v = saved[f.path]
    if (v !== undefined) ticks.set(key(gi, fi), v && usable(gi, fi))
  })
  shown().groups.forEach((g, gi) => {
    // a group left with no copy stays so only if every copy was ticked when saved;
    // otherwise the copy kept went missing since, and the group is picked again
    const chosen = [...Array(nFiles(g)).keys()].every((fi) => saved[fileOf(g, fi).path] === true)
    if (!groupOff(gi) && !keepsOne(gi) && !chosen) autoGroup(gi)
  })
  syncTiles()
}

// make the drawn tiles match the model: red = goes to the Trash, green = stays
function syncTiles() {
  // a group with no copy left to keep turns red
  $$(".g[data-g]").forEach((sec) => {
    const gi = +(sec.dataset.g ?? 0)
    sec.classList.toggle("wipe", !groupOff(gi) && !keepsOne(gi))
  })
  $$(".rm").forEach((c) => {
    c.checked = !!ticks.get(key(c.dataset.g ?? "", c.dataset.f ?? ""))
    const t = c.closest(".f") as HTMLElement
    t.classList.toggle("trash", c.checked)
    t.classList.toggle("keep", !c.checked && !t.classList.contains("gone") && !groupOff(+(c.dataset.g ?? 0)))
  })
  updateSum()
}

// thumbnails load as tiles scroll into view
// (one request per file per session: a re-sort or zoom reuses it at once)
const thumbOf: Map<string, Promise<string | null>> = new Map()
function paint(el: HTMLElement, t: string | null) {
  if (!t || !el.isConnected) return
  el.style.backgroundImage = `url("file://${encodeURI(t)}")`
  $$(".ico", el)[0].textContent = ""
}
// made only as tiles come near the screen (newest request first, in main.js),
// and dropped again far off screen so a long list holds few decoded images
const io = new IntersectionObserver(
  (entries) =>
    entries.forEach(async (e) => {
      const el = e.target as HTMLElement,
        p = el.dataset.thumb ?? ""
      if (!e.isIntersecting) return
      if (!thumbOf.has(p)) thumbOf.set(p, api.thumb(p))
      const t = await thumbOf.get(p)
      if (!t)
        io.unobserve(el) // nothing to show for this file
      else paint(el, t)
    }),
  { root: $("out"), rootMargin: "300px" },
)
const far = new IntersectionObserver(
  (entries) =>
    entries.forEach((e) => {
      const el = e.target as HTMLElement
      if (!e.isIntersecting && el.style.backgroundImage) el.style.backgroundImage = ""
    }),
  { root: $("out"), rootMargin: "3000px" },
)
function loadThumbs() {
  $$(".thumb[data-thumb]:not([data-seen])").forEach((t) => {
    t.dataset.seen = "1"
    io.observe(t)
    far.observe(t)
  })
}

function updateSum() {
  $("results").hidden = !report
  $("foot").hidden = !report
  if (!report) {
    $("del").disabled = true
    $("mergeall").hidden = true
    return
  }
  let all = 0,
    n = 0,
    bytes = 0
  eachFile((g, gi, fi, f) => {
    all++
    if (ticks.get(key(gi, fi))) {
      n++
      bytes += f.size
    }
  })
  const groups = report.groups.length
  $("freed").textContent = human(bytes)
  const wiped = report.groups.filter((g, gi) => !groupOff(gi) && !keepsOne(gi)).length
  $("sum").innerHTML =
    `${groups} group${groups === 1 ? "" : "s"} · ${n} of ${all} files ticked` +
    (wiped ? ` · <b class="wipesum" title="Click to go to each one in turn">${wiped} group${wiped === 1 ? "" : "s"} fully trashed</b>` : "")
  $("del").textContent = n ? `Move ${n} file${n === 1 ? "" : "s"} to ${TRASH}` : `Move to ${TRASH}`
  $("del").disabled = busy || !!incomplete || !n
  const m = mergeable().length
  $("mergeall").hidden = !m
  $("mergeall").textContent = `Merge all (${m})`
  $("mergeall").disabled = busy
}

function changed(gi: number) {
  touch([gi])
  const sec = $$(`.g[data-g="${gi}"]`)[0]
  if (sec) $$(".rm", sec).forEach((c) => (c.checked = !!ticks.get(key(gi, c.dataset.f ?? ""))))
  syncTiles()
  saveChoices()
}

$("thr").onchange = $("sure").onchange = () => {
  if (report) {
    touched = new Map() // a re-tick, as after the scan
    render(true)
    saveChoices()
  }
}
$("sort").onchange = () => report && render(false)
$("autotick").onclick = () => {
  if (report) {
    touched = new Map()
    autoTick()
    saveChoices()
  }
}
$("tickall").onclick = () => report && setAll(true)
$("untick").onclick = () => report && setAll(false)
function foldEvery(v: boolean) {
  if (!report) return
  foldAll = v
  folds = new Set()
  // redrawn rather than toggled: groups off screen remember their old height,
  // which would leave the scrollbar the wrong length
  render(false)
  saveChoices()
}
// tile size from the zoom slider; once moved it is remembered, otherwise
// results with more than SMALL_AT files start at the smallest size
const SMALL_AT = 500,
  ZOOM_DEF = 240
let zoomSet: number | null = null
try {
  zoomSet = +(localStorage.getItem("zoom") ?? 0) || null
} catch {}
function setZoom(px: number) {
  $("zoom").value = String(px)
  $("out").style.setProperty("--tile", px + "px")
  $("out").classList.toggle("compact", px < 210)
}
function autoZoom(files: number) {
  setZoom(zoomSet || (files > SMALL_AT ? +$("zoom").min : ZOOM_DEF))
}
$("zoom").oninput = () => {
  zoomSet = +$("zoom").value
  hold()
  setZoom(zoomSet)
  keepAnchor()
  try {
    localStorage.setItem("zoom", String(zoomSet))
  } catch {}
}
// on release, redraw so groups off screen get heights for the new size
$("zoom").onchange = () => {
  if (!report) return
  hold()
  render(false)
  keepAnchor()
}
// The tile (or group) at the middle of the list and how far its top sits from
// the middle, kept by index so it survives a redraw. Taken while scrolling,
// put back after anything that reflows the list (resize, zoom), so the view
// stays where it was instead of drifting.
let anchor: { g: string | undefined; f: string | null; off: number } | null = null
let holding = false,
  holdT = 0,
  anchorFrame = 0
function middleOf(out: HTMLElement) {
  const r = out.getBoundingClientRect()
  return { x: r.left + r.width / 2, y: r.top + r.height / 2 }
}
function takeAnchor() {
  const out = $("out"),
    m = middleOf(out)
  const el = document.elementFromPoint(m.x, m.y)?.closest(".f, .g") as HTMLElement | null | undefined
  anchor =
    el && out.contains(el)
      ? { g: (el.closest(".g") as HTMLElement).dataset.g, f: el.dataset.f ?? null, off: el.getBoundingClientRect().top - m.y }
      : null
}
function keepAnchor() {
  if (!anchor) return
  const out = $("out"),
    sec = $$(`.g[data-g="${anchor.g}"]`, out)[0]
  const el = anchor.f == null ? sec : sec && $$(`.f[data-f="${anchor.f}"]`, sec)[0]
  if (el) out.scrollTop += el.getBoundingClientRect().top - middleOf(out).y - anchor.off
}
// call before a change that reflows the list; calibrate() re-applies the
// anchor while holding, since its new height guesses move everything
function hold() {
  if (!holding && !anchor) takeAnchor()
  if (!holding) {
    // every frame while holding: groups near the view swap their height guess
    // for their real height as they are drawn, which moves the anchor again
    const pin = () => {
      if (!holding) return
      keepAnchor()
      requestAnimationFrame(pin)
    }
    requestAnimationFrame(pin)
  }
  holding = true
  clearTimeout(holdT)
  holdT = setTimeout(() => {
    keepAnchor()
    holding = false
  }, 600) // past render()'s second calibrate at 300 ms
}
$("out").addEventListener("scroll", () => {
  if (holding || anchorFrame) return // our own correction is not a new position
  anchorFrame = requestAnimationFrame(() => {
    anchorFrame = 0
    takeAnchor()
  })
})
let resizeT: number | undefined
addEventListener("resize", () => {
  hold()
  keepAnchor()
  clearTimeout(resizeT)
  resizeT = setTimeout(calibrate, 200)
})
// "N groups fully trashed" in the footer: each click goes to the next such
// group below the middle of the list, back to the first after the last
$("sum").addEventListener("click", (e) => {
  if (!up(e, ".wipesum")) return
  const secs = $$("#out .g.wipe")
  if (!secs.length) return
  const mid = middleOf($("out")).y
  const next = secs.find((s) => s.getBoundingClientRect().top > mid + 1) || secs[0]
  next.scrollIntoView({ block: "center" })
  requestAnimationFrame(() => next.scrollIntoView({ block: "center" })) // its real height is known now
  next.classList.remove("flash")
  void next.offsetWidth
  next.classList.add("flash")
})
// one button: collapses everything, then offers to expand everything again
const foldLabel = () => {
  $("foldall").textContent = foldAll ? "Expand all" : "Collapse all"
}
$("foldall").onclick = () => {
  foldEvery(!foldAll)
  foldLabel()
}
$("out").addEventListener("change", (e) => {
  const c = e.target as HTMLInputElement
  if (!c.classList.contains("rm")) return
  const gi = +(c.dataset.g ?? 0)
  ticks.set(key(gi, c.dataset.f ?? ""), c.checked)
  changed(gi)
})
$("out").addEventListener("keydown", (e) => {
  const t = e.target as HTMLElement
  if (!t.classList?.contains("f")) return
  if (e.key === " ") {
    e.preventDefault()
    const c = $$(".rm", t)[0]
    if (c && !c.disabled) {
      c.checked = !c.checked
      c.dispatchEvent(new Event("change", { bubbles: true }))
    }
  }
  if (e.key === "Enter") api.open(t.dataset.path ?? "")
  if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
    // move between tiles
    const all = $$(".g:not(.collapsed) .f[tabindex]"),
      i = all.indexOf(t as HTMLInputElement)
    all[Math.max(0, Math.min(all.length - 1, i + (e.key === "ArrowRight" ? 1 : -1)))]?.focus()
  }
})
$("out").addEventListener("dblclick", (e) => {
  const t = up(e, ".f")
  if (t && !t.classList.contains("gone") && !up(e, "button, .thumb")) api.open(t.dataset.path ?? "") // the thumbnail opened on the first click
})
$("out").addEventListener("click", (e) => {
  let ga = up(e, "[data-ga]")?.dataset.ga
  // a click on a group's header (not its buttons) folds it too
  if (!ga && up(e, ".g > h3") && !up(e, "button")) ga = "fold"
  if (ga === "fold") {
    const sec = up(e, ".g") as HTMLElement,
      gi = +(sec.dataset.g ?? 0)
    folds.has(gi) ? folds.delete(gi) : folds.add(gi)
    saveChoices()
    return setFold(sec, gi)
  }
  if (ga) {
    const gi = +(up(e, ".g")?.dataset.g ?? 0),
      g = shown().groups[gi]
    if (ga === "merge") return askMerge([gi])
    if (ga === "auto") autoGroup(gi)
    if (ga === "none" || ga === "all") for (let fi = 0; fi < nFiles(g); fi++) ticks.set(key(gi, fi), ga === "all" && usable(gi, fi))
    return changed(gi)
  }
  const a = up(e, "[data-a]")?.dataset.a
  const t = up(e, ".f"),
    p = t?.dataset.path
  // a click on the thumbnail opens the file in its default app; anywhere else on a tile
  // toggles its Trash box; the badge and the buttons keep their own actions
  if (!a && t && !up(e, "button, input")) {
    if (up(e, "label.pick")) return // the label toggles its own box
    if (up(e, ".tags")) return // badges only explain, they do nothing
    if (up(e, ".thumb[data-thumb]")) {
      if (e.detail === 1) api.open(p ?? "")
      return
    }
    const c = $$(".rm", t)[0]
    if (c && !c.disabled) {
      c.checked = !c.checked
      c.dispatchEvent(new Event("change", { bubbles: true }))
    }
    return
  }
  if (!a || !p || !t) return
  if (a === "only") {
    const gi = +(t.dataset.g ?? 0),
      g = shown().groups[gi]
    for (let fi = 0; fi < nFiles(g); fi++) ticks.set(key(gi, fi), fi !== +(t.dataset.f ?? -1) && usable(gi, fi))
    return changed(gi)
  }
  partAction(a, p)
})

// overlap groups that can be merged now: the ones shown whole
const mergeable = () =>
  report && !incomplete ? report.groups.flatMap((g, gi) => (g.kind === "similar" && g.overlap && !groupOff(gi) ? [gi] : [])) : []
$("mergeall").onclick = () => askMerge(mergeable())

const MERGE_OPEN = 2 // more groups than this start folded in the merge dialog: one line each
const mergeDlg = document.getElementById("mergedlg") as HTMLDialogElement
const baseName = (p: string) => p.split(/[\\/]/).pop() ?? p
const dirOf = (p: string) => p.replace(/[\\/][^\\/]*$/, "")
const inside = (p: string, root: string) => p === root || p.startsWith(root.replace(/[\\/]$/, "") + (root.includes("\\") ? "\\" : "/"))
// where a group's merged video goes: a part's folder (the first part's unless chosen)
// or any other; the parts' folders are offered first, since they are where the footage lives
function whereHTML(m: MergePreview) {
  const dir = dirOf(m.out),
    home = dirOf(m.parts[0].path),
    dirs = [...new Set(m.parts.map((p) => dirOf(p.path)))]
  const notes = [
    dirs.length > 1 && `its parts are in ${dirs.length} folders`,
    scanRoot && !inside(dir, scanRoot) && "outside the scanned folder: a new scan of it will not list the merged video",
  ].filter(Boolean)
  const opts = [...new Set([...dirs, dir])].map((d) => `<option value="${esc(d)}"${d === dir ? " selected" : ""}>${esc(d)}</option>`)
  return `<div class="mwhere">Saved in <select data-into="${m.group - 1}" data-home="${esc(home)}" title="${esc(dir)}">${opts.join("")}<option value="">Another folder…</option></select>${notes.map((n) => `<small>${n}</small>`).join("")}</div>`
}
function secs(s: number) {
  const t = Math.round(s)
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`
}
// one group in the merge dialog: the merged video's bar coloured by the part each
// stretch comes from, then every part with its place on that bar
function previewHTML(m: MergePreview, many: boolean, open: boolean) {
  const pct = (s: number) => ((100 * s) / m.length).toFixed(2) + "%"
  const span = (a: number, b: number, cls: string, tip = "") =>
    `<i class="${cls}" style="--a:${pct(a)};--w:${pct(b - a)}"${tip ? ` title="${esc(tip)}"` : ""}></i>`
  const rows = m.parts.map((p, k) => {
    const used = m.used.filter((u) => u.part === k)
    const notes = [
      !used.length && (p.damage ? `damaged, left out (${p.damage})` : "not used: the others hold all of it"),
      p.flipped && "mirrored: flipped back",
      used.length && m.sound && !p.audio && "no sound: silent where used",
      used.length && (p.w !== m.w || p.h !== m.h) && `${p.w}×${p.h}: scaled to fit`,
      used.length && p.hdr && !m.hdr && `HDR (${p.hdr}): converted to SDR`,
    ].filter(Boolean)
    return `<div class="mrow p${k % 6}" data-path="${esc(p.path)}"><button type="button" class="mthumb" data-ma="open" title="Click to open"></button>
      <div class="mtxt"><div class="mname"><b title="${esc(p.path)}">${esc(baseName(p.path))}</b>
        <span class="acts"><button type="button" data-ma="open">Open</button><button type="button" data-ma="reveal">${FILES}</button><button type="button" data-ma="copy" title="Copy the full path">Copy</button></span></div>
        <small>${secs(p.end - p.start)} at ${secs(p.start)}–${secs(p.end)}${notes.map((n) => ` · <em>${n}</em>`).join("")}</small>
        <div class="tl mtl">${span(p.start, p.end, "all")}${used.map((u) => span(u.from, u.to, "u")).join("")}</div></div></div>`
  })
  const bar = m.used.map((u) => span(u.from, u.to, `p${u.part % 6}`, `${baseName(m.parts[u.part].path)}: ${secs(u.from)}–${secs(u.to)}`))
  return `<details class="mg" ${open ? "open" : ""}><summary class="mhead">${many ? `<input type="checkbox" data-mg="${m.group - 1}" checked>` : `<input type="hidden" data-mg="${m.group - 1}">`}
      <b title="${esc(m.out)}">${esc(baseName(m.out))}</b>
      <small>${secs(m.length)} · ${m.w}×${m.h} · ${+m.fps.toFixed(2)} fps${m.hdr ? ` · HDR (${m.hdr})` : m.deep ? " · 10-bit" : ""} · ${m.layout && m.layout !== "stereo" ? `${m.layout} sound` : m.sound ? "sound" : "no sound"}</small></summary>
    ${whereHTML(m)}<div class="tl mres">${bar.join("")}</div>${rows.join("")}</details>`
}
// groups going: every checked box, and the one group of a single merge (no box)
const mergePicked = () =>
  $$("#mbody [data-mg]")
    .filter((el) => (el as HTMLInputElement).type === "hidden" || (el as HTMLInputElement).checked)
    .map((el) => +(el.dataset.mg ?? -1))
function mergeCount() {
  const n = mergePicked().length
  $("mgo").disabled = !n
  $("mgo").textContent = n > 1 ? `Merge ${n} groups` : "Merge"
}
let asking = false,
  mergeAsked: number[] = []
const mergeInto = new Map<number, string>() // a group's chosen folder; absent: beside its first part
const intoOf = (gs: number[]): Into => Object.fromEntries(gs.flatMap((gi) => (mergeInto.has(gi) ? [[gi, mergeInto.get(gi) ?? ""]] : [])))
async function askMerge(gs: number[]) {
  if (busy || asking || !gs.length) return
  mergeAsked = gs
  mergeInto.clear()
  if (!(await drawMergeDialog())) return
  mergeDlg.returnValue = ""
  mergeDlg.showModal()
}
// the preview again after a folder changed: the boxes unticked and the cards opened stay so
async function drawMergeDialog() {
  const gs = mergeAsked,
    unticked = new Set(
      $$("#mbody input[type=checkbox][data-mg]")
        .filter((el) => !el.checked)
        .map((el) => el.dataset.mg),
    ),
    opened = [...document.querySelectorAll<HTMLDetailsElement>("#mbody details.mg")].map(
      (d) => [d.querySelector<HTMLElement>("[data-mg]")?.dataset.mg, d.open] as const,
    )
  asking = true
  let res = await api.mergePreview(gs, intoOf(gs))
  // a folder that cannot take the video: back to the default, the folder list stays to pick again
  const refused = "error" in res ? [] : res.failed.filter((f) => f.folder)
  if (refused.length) {
    for (const f of refused) mergeInto.delete(f.group - 1)
    toast(`Cannot use that folder: ${refused[0].why}`)
    res = await api.mergePreview(gs, intoOf(gs))
  }
  asking = false
  if ("error" in res) {
    toast(res.error)
    return false
  }
  const many = gs.length > 1
  $("mtitle").textContent = many
    ? `Merge ${gs.length} groups, each into one video`
    : `Merge ${res.groups[0]?.parts.length ?? "these"} videos into one`
  $("mbody").innerHTML =
    res.groups.map((m) => previewHTML(m, many, res.groups.length <= MERGE_OPEN)).join("") +
    res.failed.map((f) => `<section class="mg off"><b>Group ${f.group}</b> <small>Cannot merge: ${esc(f.why)}</small></section>`).join("")
  for (const el of $$(".mthumb", $("mbody"))) {
    const p = (el.closest(".mrow") as HTMLElement | null)?.dataset.path ?? ""
    if (!thumbOf.has(p)) thumbOf.set(p, api.thumb(p))
    thumbOf.get(p)?.then((t) => {
      if (t) el.style.backgroundImage = `url("file://${encodeURI(t)}")`
    })
  }
  for (const el of $$("#mbody input[type=checkbox][data-mg]")) if (unticked.has(el.dataset.mg)) el.checked = false
  for (const [g, open] of opened) {
    const d = $("mbody").querySelector(`[data-mg="${g}"]`)?.closest("details")
    if (d) d.open = open
  }
  mergeCount()
  return true
}
$("mbody").onchange = async (e) => {
  const sel = (e.target as Element).closest("select[data-into]") as HTMLSelectElement | null
  if (!sel) return mergeCount()
  const gi = +(sel.dataset.into ?? -1),
    dir = sel.value || (await api.pick())
  if (!dir) {
    sel.value = sel.title // "Another folder…" cancelled: back to the folder it was
    return
  }
  if (dir === sel.dataset.home) mergeInto.delete(gi)
  else mergeInto.set(gi, dir)
  await drawMergeDialog()
}
// a part's row works like a tile: the thumbnail and a double-click open it, and Open, Finder and Copy
function partAction(a: string | undefined, p: string) {
  if (a === "open") api.open(p)
  if (a === "reveal") api.reveal(p)
  if (a === "copy") {
    api.copy(p)
    toast("Copied: " + p)
  }
}
$("mbody").addEventListener("click", (e) => {
  const b = up(e, "[data-ma]")
  if (b?.classList.contains("mthumb") && (e as MouseEvent).detail > 1) return // opened on the first click, as a tile's
  if (b) partAction(b.dataset.ma, up(e, ".mrow")?.dataset.path ?? "")
})
$("mbody").addEventListener("dblclick", (e) => {
  const row = up(e, ".mrow")
  if (row && !up(e, "button")) partAction("open", row.dataset.path ?? "")
})
// the parts go only when the user ticked this box in the dialog; it is remembered
// for the next merge, never on by default
try {
  $("mtrash").checked = localStorage.getItem("mergeTrash") === "1"
} catch (e) {
  console.warn("cannot read the remembered merge setting", e)
}
$("mtrash").onchange = () => {
  try {
    localStorage.setItem("mergeTrash", $("mtrash").checked ? "1" : "0")
  } catch (e) {
    console.warn("cannot remember the merge setting", e)
  }
}
mergeDlg.onclose = () => {
  if (mergeDlg.returnValue === "go") mergeGroups(mergePicked(), $("mtrash").checked)
}
async function mergeGroups(gs: number[], thenTrash: boolean) {
  if (busy) return
  setBusy(true)
  // the saved report is rewritten by the scanner: what is on screen goes into it first
  clearTimeout(saveT)
  await api.saveChoices(currentChoices())
  const res = await api.merge(gs, intoOf(gs))
  setBusy(false)
  if ("error" in res) return toast(res.error)
  if (res.report) {
    missing = new Set(res.missing || [])
    for (const gi of res.merged) folds.delete(gi)
    show(res.report, "")
    for (const gi of res.merged) {
      autoGroup(gi) // the parts the merged video holds all of: ticked for the Trash
      changed(gi)
    }
  }
  const why = res.failed.length ? ` · ${res.failed.length} not merged: ${res.failed[0].why}` : ""
  const n = res.merged.length,
    made = n === 1 && res.report ? keepOf(res.report.groups[res.merged[0]])[0] : ""
  toast(
    (res.cancelled ? "Merging cancelled" : made ? `Merged into ${baseName(made)}, in ${dirOf(made)}` : `Merged ${n} group${n === 1 ? "" : "s"}`) +
      why,
  )
  landOn(res.merged[0])
  // Cancel removes nothing, even the parts of merges that finished before it
  if (thenTrash && n && !res.cancelled) await trashParts(res.merged)
}

// a merged group sorts with the groups that have nothing left to clean up, often far
// down: the list goes to it and marks it for a moment
function landOn(gi: number | undefined) {
  const sec = gi === undefined ? null : (document.querySelector(`.g[data-g="${gi}"]`) as HTMLElement | null)
  if (!sec) return
  sec.scrollIntoView({ block: "center" })
  sec.querySelector<HTMLElement>(".f[tabindex]")?.focus({ preventScroll: true }) // the merged video: Enter opens it
  sec.classList.add("flash")
  setTimeout(() => sec.classList.remove("flash"), 2000)
}

// merged groups: the merged video stays and the parts it holds all of go, through the
// usual Trash step (each part re-checked against the scan); every other group is sent
// whole as kept, since a group left out of the choice keeps the plan's own removals
async function trashParts(gis: number[]) {
  if (busy) return
  const choice: Record<number, Split> = {}
  shown().groups.forEach((g, gi) => {
    const go = gis.includes(gi) && g.kind === "similar" && g.merged
    const c = (choice[gi] = { keep: [] as string[], remove: [] as string[] })
    for (let fi = 0; fi < nFiles(g); fi++) {
      const f = fileOf(g, fi)
      ;(go && !f.best && sure(g, f) ? c.remove : c.keep).push(f.path)
    }
  })
  await trashChoice(choice)
}

$("del").onclick = async () => {
  // send every group's final split: what stays and what goes to the Trash
  let n = 0
  const choice: Record<number, Split> = {}
  shown().groups.forEach((g, gi) => {
    const c = (choice[gi] = { keep: [] as string[], remove: [] as string[] })
    for (let fi = 0; fi < nFiles(g); fi++) {
      const t = !!ticks.get(key(gi, fi))
      ;(t ? c.remove : c.keep).push(fileOf(g, fi).path)
      if (t) n++
    }
  })
  const wiped = shown().groups.filter((g, gi) => !groupOff(gi) && !keepsOne(gi)).length
  if (
    !confirm(
      `Move ${n} files to the ${TRASH}?` +
        (wiped
          ? `\n\n${wiped} group${wiped === 1 ? "" : "s"} will keep no copy at all: every file in ${wiped === 1 ? "it" : "them"} goes to the ${TRASH}.`
          : ""),
    )
  )
    return
  await trashChoice(choice)
}

async function trashChoice(choice: Record<number, Split>) {
  setBusy(true)
  $("del").disabled = true
  // the ticks of files that stay come back from the saved report: save them now
  clearTimeout(saveT)
  await api.saveChoices(currentChoices())
  const res = await api.del(choice)
  setBusy(false)
  if ("report" in res && res.report) {
    missing = new Set(res.missing || [])
    const left = res.report.groups.length
    show(left ? res.report : null, "")
    toast(
      `Moved to the ${TRASH}. ${left ? `${left} group${left === 1 ? "" : "s"} still ${left === 1 ? "has" : "have"} duplicates.` : "No duplicates left."}`,
    )
    return
  }
  report = null
  ticks = new Map()
  $("out").innerHTML = ""
  toast("error" in res ? res.error : `Moved to the ${TRASH}. Scan again to refresh.`)
  updateSum()
}
