// The file a release offers for this system, from the packaged app in dist/:
// a disk image (macOS), a setup program (Windows) or a Debian package (Linux).
import { execFileSync } from "node:child_process"
import fs from "node:fs"
import path from "node:path"

const ROOT = path.join(import.meta.dirname, "..")
const DIST = path.join(ROOT, "dist")

const run = (cmd: string, args: string[]) => execFileSync(cmd, args, { cwd: ROOT, stdio: "inherit" })

function dmg(app: string): string {
  const out = path.join(DIST, `Dupio-mac-${process.arch === "arm64" ? "apple-silicon" : "intel"}.dmg`)
  const stage = path.join(DIST, "dmg")
  fs.rmSync(stage, { recursive: true, force: true })
  fs.mkdirSync(stage)
  run("ditto", [path.join(app, "Dupio.app"), path.join(stage, "Dupio.app")])
  fs.symlinkSync("/Applications", path.join(stage, "Applications"))
  run("hdiutil", ["create", "-volname", "Dupio", "-srcfolder", stage, "-ov", "-format", "UDZO", out])
  fs.rmSync(stage, { recursive: true, force: true })
  return out
}

function setup(app: string, version: string): string {
  const iscc = path.join(process.env["ProgramFiles(x86)"] ?? "C:\\Program Files (x86)", "Inno Setup 6", "ISCC.exe")
  if (!fs.existsSync(iscc)) throw new Error("Inno Setup 6 is needed: winget install JRSoftware.InnoSetup")
  run(iscc, ["/Qp", `/DVersion=${version}`, `/DSource=${app}`, `/O${DIST}`, path.join(ROOT, "tools", "installer.iss")])
  return path.join(DIST, "Dupio-windows-setup.exe")
}

function deb(app: string, version: string): string {
  const arch = process.arch === "arm64" ? "arm64" : "amd64"
  const out = path.join(DIST, `Dupio-linux-${arch}.deb`)
  const stage = path.join(DIST, "deb")
  fs.rmSync(stage, { recursive: true, force: true })
  const at = (p: string) => path.join(stage, p)
  for (const d of ["DEBIAN", "opt", "usr/bin", "usr/share/applications", "usr/share/pixmaps"]) fs.mkdirSync(at(d), { recursive: true })
  run("cp", ["-a", app, at("opt/Dupio")])
  // the packager's folders are private to the builder: the installed app is everyone's
  run("chmod", ["-R", "a+rX,go-w", stage])
  fs.symlinkSync("/opt/Dupio/Dupio", at("usr/bin/dupio"))
  fs.copyFileSync(path.join(ROOT, "assets", "icon.png"), at("usr/share/pixmaps/dupio.png"))
  fs.writeFileSync(
    at("usr/share/applications/dupio.desktop"),
    "[Desktop Entry]\nType=Application\nName=Dupio\nComment=Find duplicate photos, videos and files\nExec=/opt/Dupio/Dupio %U\nIcon=dupio\nCategories=Utility;\n",
  )
  // gio (libglib2.0-bin) is what moves files to the Trash
  fs.writeFileSync(
    at("DEBIAN/control"),
    `Package: dupio\nVersion: ${version}\nArchitecture: ${arch}\nMaintainer: codeundefined <noreply@github.com>\nSection: utils\nPriority: optional\nDepends: libglib2.0-bin, libgtk-3-0t64 | libgtk-3-0, libnss3, libgbm1, libasound2t64 | libasound2\nHomepage: https://github.com/codeundefinedhq/dupio\nDescription: Find duplicate photos, videos and files\n Includes its own Python, numpy and ffmpeg.\n`,
  )
  // Electron's sandbox helper must be setuid root, or Ubuntu 24.04 refuses to start it
  fs.writeFileSync(at("DEBIAN/postinst"), "#!/bin/sh\nset -e\nchmod 4755 /opt/Dupio/chrome-sandbox\n", { mode: 0o755 })
  run("dpkg-deb", ["--root-owner-group", "--build", stage, out])
  fs.rmSync(stage, { recursive: true, force: true })
  return out
}

export function installer(app: string) {
  const { version } = JSON.parse(fs.readFileSync(path.join(ROOT, "package.json"), "utf8"))
  const out = process.platform === "darwin" ? dmg(app) : process.platform === "win32" ? setup(app, version) : deb(app, version)
  console.log("installer: " + path.relative(ROOT, out))
}
