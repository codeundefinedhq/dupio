// npm test: every check at once, one line each, the output of any that fails.
//   --full   fingerprint the clip test sets from scratch too (tools/verify_clips.py --full)
//   --quick  only what differs between systems: the damage check and the UI test
//   --no-clips  leave out the clip check (CI, when the scanner is as last released)
//   --build  also run the UI test on the packaged app in dist/ (npm run build first)
import { spawn } from "node:child_process"
import path from "node:path"

const ROOT = path.join(import.meta.dirname, "..")
const PYTHON = process.platform === "win32" ? "python" : "python3"
const full = process.argv.includes("--full"),
  quick = process.argv.includes("--quick"),
  noClips = process.argv.includes("--no-clips"),
  build = process.argv.includes("--build")

function run(cmd: string, args: string[]): Promise<{ ok: boolean; out: string; secs: number }> {
  const t0 = Date.now()
  return new Promise((resolve) => {
    // npm is a .cmd file on Windows, which only a shell runs
    const p = spawn(cmd, args, { cwd: ROOT, shell: process.platform === "win32" && cmd === "npm" })
    let out = ""
    p.stdout.on("data", (d) => (out += d))
    p.stderr.on("data", (d) => (out += d))
    p.on("close", (code) => resolve({ ok: code === 0, out, secs: (Date.now() - t0) / 1000 }))
    p.on("error", (e) => resolve({ ok: false, out: String(e), secs: (Date.now() - t0) / 1000 }))
  })
}

const t0 = Date.now()
// the UI tests run the compiled app: compile first, then everything side by side
const compiled = await run("npm", ["run", "--silent", "compile"])
if (!compiled.ok) {
  console.log("FAIL compile\n" + compiled.out)
  process.exit(1)
}
const checks: [string, Promise<{ ok: boolean; out: string; secs: number }>][] = [
  ["unit (tests/)", run(PYTHON, ["-m", "unittest", "discover", "-s", "tests"])],
  ["damage check (samples/)", run(PYTHON, ["tools/verify_samples.py"])],
  ["ui (dev app, hidden)", run("node", ["tools/test_ui.mts"])],
]
if (!quick && !noClips) checks.unshift(["clips (scratch/clipset*)", run(PYTHON, ["tools/verify_clips.py", ...(full ? ["--full"] : [])])])
if (!quick) checks.unshift(["types (pyright, tsc)", run("npm", ["run", "--silent", "typecheck"])])

let failed = 0
for (const [name, p] of checks) {
  const r = await p
  failed += r.ok ? 0 : 1
  const last = r.out.trim().split("\n").at(-1) ?? ""
  console.log(`${r.ok ? "ok  " : "FAIL"} ${name.padEnd(26)} ${r.secs.toFixed(1).padStart(5)} s  ${r.ok ? last : ""}`)
  if (!r.ok) console.log(r.out.trim().replace(/^/gm, "     "))
}
// the packaged app after the dev one: both use the DevTools port of the UI test
if (build) {
  const r = await run("node", ["tools/test_ui.mts", "--build"])
  failed += r.ok ? 0 : 1
  console.log(`${r.ok ? "ok  " : "FAIL"} ${"ui (packaged app, hidden)".padEnd(26)} ${r.secs.toFixed(1).padStart(5)} s  ${r.ok ? r.out.trim() : ""}`)
  if (!r.ok) console.log(r.out.trim().replace(/^/gm, "     "))
}
console.log(`\n${failed ? failed + " failed" : "all passed"} in ${((Date.now() - t0) / 1000).toFixed(1)} s`)
process.exit(failed ? 1 : 0)
