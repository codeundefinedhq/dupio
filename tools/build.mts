// npm run build: packages the app into dist/Dupio-<platform>-<arch>/.
//   npm run build                                     this computer's system and chip
//   npm run build -- --platform=linux --arch=arm64    another (--platform=darwin|linux|win32,
//   npm run build -- --arch=universal                 --arch=x64|arm64|universal; universal is macOS only)
import { spawnSync } from "node:child_process"
import fs from "node:fs"
import { createRequire } from "node:module"
import path from "node:path"

const ROOT = path.join(import.meta.dirname, "..")
const option = (name: string, fallback: string) => process.argv.find((a) => a.startsWith(`--${name}=`))?.split("=")[1] ?? fallback
const platform = option("platform", process.platform),
  arch = option("arch", process.arch)
const out = path.join(ROOT, "dist", `Dupio-${platform}-${arch}`)

// what stays out of the app: everything that is not needed to run it
const IGNORE = [
  "^/dist",
  "^/node_modules", // no runtime packages: everything in package.json builds or tests
  "^/\\.claude",
  "^/samples",
  "^/scratch",
  "^/screenshots",
  "^/\\.github",
  "^/tools",
  "__pycache__",
  "^/docs",
  "^/src/.*\\.ts$",
  "\\.md$",
  "^/tsconfig",
  "^/pyrightconfig",
  "^/\\.releaserc",
]

function run(cmd: string, args: string[], env: NodeJS.ProcessEnv = process.env) {
  const r = spawnSync(cmd, args, { cwd: ROOT, env, stdio: "inherit" })
  if (r.status !== 0) process.exit(r.status ?? 1)
}

fs.rmSync(out, { recursive: true, force: true })
// the packager runs on Electron's own Node, which it is known to work with
const electron: string = createRequire(import.meta.url)("electron")
run(
  electron,
  [
    path.join(ROOT, "node_modules", "@electron", "packager", "bin", "electron-packager.js"),
    ".",
    "Dupio",
    `--platform=${platform}`,
    `--arch=${arch}`,
    "--out=dist",
    "--overwrite",
    "--icon=assets/icon", // the packager picks icon.icns or icon.ico
    ...IGNORE.map((r) => `--ignore=${r}`),
  ],
  { ...process.env, ELECTRON_RUN_AS_NODE: "1", ELECTRON_NO_ASAR: "1" },
)
// the app's interface is English only: Electron's other languages are 40 MB of nothing
function keepEnglish(dir: string) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name)
    if (e.name.endsWith(".lproj") && !/^(en([-_]\w+)?|Base)\.lproj$/.test(e.name)) fs.rmSync(p, { recursive: true })
    else if (path.basename(dir) === "locales" && e.name.endsWith(".pak") && !e.name.startsWith("en")) fs.rmSync(p)
    else if (e.isDirectory()) keepEnglish(p) // Dirent: a framework's symlinks are not followed
  }
}
keepEnglish(out)
// Apple Silicon refuses to start an unsigned app, and packaging changes Electron's
// signature: sign it ad hoc (no developer account; downloads still need "Open Anyway")
if (platform === "darwin" && process.platform === "darwin") run("codesign", ["--force", "--deep", "--sign", "-", path.join(out, "Dupio.app")])
