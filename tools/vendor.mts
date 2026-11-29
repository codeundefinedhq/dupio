// Puts Python, numpy, ffmpeg and ffprobe into a packaged app (<resources>/vendor), from
// the pinned downloads in vendor.json and GPL-3.0.txt beside it. A wrong checksum or a missing piece fails the build.
import { execFileSync } from "node:child_process"
import crypto from "node:crypto"
import fs from "node:fs"
import path from "node:path"

const ROOT = path.join(import.meta.dirname, "..")
const CACHE = path.join(ROOT, "scratch", "vendor-cache")
const WINDOWS = process.platform === "win32"
const EXE = WINDOWS ? ".exe" : ""
// Windows' own tar reads zips; the one in Git Bash takes "C:" for a remote host
const TAR = WINDOWS ? path.join(process.env.SystemRoot ?? "C:\\Windows", "System32", "tar.exe") : "tar"

type Pin = { url: string; sha256: string }
type Target = { python: Pin; numpy: Pin; ffmpeg: Pin[] }
const pins: Record<string, Target> = JSON.parse(fs.readFileSync(path.join(import.meta.dirname, "vendor.json"), "utf8"))

const sha256 = (file: string) => crypto.createHash("sha256").update(fs.readFileSync(file)).digest("hex")

/** the pinned file, downloaded once into its own folder of the cache */
function fetchPin({ url, sha256: want }: Pin): string {
  const file = path.join(CACHE, want.slice(0, 16), decodeURIComponent(url.split("/").at(-1)!))
  if (fs.existsSync(file) && sha256(file) === want) return file
  fs.mkdirSync(path.dirname(file), { recursive: true })
  console.log("downloading " + url)
  execFileSync("curl", ["-fsSL", "--retry", "3", "-o", file, url], { stdio: "inherit" })
  const got = sha256(file)
  if (got !== want) throw new Error(`${url}: checksum is ${got}, vendor.json says ${want}`)
  return file
}

function find(dir: string, name: string): string | undefined {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name)
    if (e.isDirectory()) {
      const found = find(p, name)
      if (found) return found
    } else if (e.name === name) return p
  }
}

export function vendor(resources: string, scanner: string) {
  const key = `${process.platform}-${process.arch}`
  const target: Target | undefined = pins[key]
  if (!target) throw new Error(`no bundled Python and ffmpeg for ${key}: add it to tools/vendor.json`)
  const out = path.join(resources, "vendor")
  const bin = path.join(out, "bin")
  fs.rmSync(out, { recursive: true, force: true })
  fs.mkdirSync(bin, { recursive: true })

  execFileSync(TAR, ["-xf", fetchPin(target.python), "-C", out])
  const python = path.join(out, "python", WINDOWS ? "python.exe" : "bin/python3")
  const env = { ...process.env, PYTHONHOME: "", PYTHONPATH: "", PYTHONNOUSERSITE: "1" }
  const py = (...args: string[]) => execFileSync(python, args, { env, stdio: ["ignore", "inherit", "inherit"] })
  py("-m", "pip", "install", "--quiet", "--no-deps", "--no-index", "--disable-pip-version-check", fetchPin(target.numpy))

  // what a scan never imports
  const lib = path.join(out, "python", WINDOWS ? "Lib" : "lib/python3.13")
  for (const d of ["site-packages/pip", "ensurepip", "idlelib", "tkinter", "turtledemo", "test"])
    fs.rmSync(path.join(lib, d), { recursive: true, force: true })
  // compiled now: the app must not write into itself, and would else compile on every scan
  py("-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash", lib, scanner)

  const unpacked = path.join(CACHE, "unpacked")
  fs.rmSync(unpacked, { recursive: true, force: true })
  fs.mkdirSync(unpacked, { recursive: true })
  for (const pin of target.ffmpeg) execFileSync(TAR, ["-xf", fetchPin(pin), "-C", unpacked])
  for (const tool of ["ffmpeg", "ffprobe"]) {
    const from = find(unpacked, tool + EXE)
    if (!from) throw new Error(`no ${tool} in the downloaded ffmpeg`)
    fs.copyFileSync(from, path.join(bin, tool + EXE))
    fs.chmodSync(path.join(bin, tool + EXE), 0o755)
  }
  fs.rmSync(unpacked, { recursive: true, force: true })

  // without dav1d ffmpeg reads no AV1, and those videos would only match byte for byte
  const decoders = execFileSync(path.join(bin, "ffmpeg" + EXE), ["-v", "error", "-decoders"], { encoding: "utf8" })
  if (!decoders.includes("libdav1d")) throw new Error("this ffmpeg has no AV1 decoder (libdav1d)")
  py("-c", "import numpy; assert numpy.__version__.startswith('2')")

  // kept in the repo: gnu.org being unreachable once stopped a release
  fs.copyFileSync(path.join(import.meta.dirname, "GPL-3.0.txt"), path.join(out, "GPL-3.0.txt"))
  const urls = [target.python, target.numpy, ...target.ffmpeg].map((p) => "- " + p.url).join("\n")
  fs.writeFileSync(
    path.join(out, "THIRD-PARTY.md"),
    `# Bundled with Dupio\n\nPython (PSF licence, in python/), numpy (BSD, in its dist-info) and FFmpeg\n(GPL 3, GPL-3.0.txt; source: https://ffmpeg.org/download.html), unchanged from:\n\n${urls}\n`,
  )
}
