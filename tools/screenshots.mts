// README screenshots: opens the dev app (headed, port 9333), scans samples/ with clips on,
// and saves light and dark shots into screenshots/. Usage: node tools/screenshots.mts
import fs from "node:fs"
import path from "node:path"
import { connect, ROOT, sleep, start } from "./appdriver.mts"

const OUT = path.join(ROOT, "screenshots")
const PORT = 9333
const SHOWN = "~/Pictures" // the folder box shows this, not the repo path (it holds a home path)

if (!fs.existsSync(path.join(ROOT, "samples", "dedupe-plan.json")) && !fs.existsSync(path.join(ROOT, "samples", "Camera")))
  throw new Error("samples/ is missing: run npm run samples first")

const app = start({ port: PORT, cache: path.join(ROOT, "scratch", "cache", "videos.marshal") })
const { ws, send, ev } = await connect(PORT)
await ev(`$("clips").checked = true; $("clips").dispatchEvent(new Event("change"))`)
await ev(`$("root").value = ${JSON.stringify(path.join(ROOT, "samples"))}; (async () => { await scan(); return true })()`)
await ev(`$("root").value = ${JSON.stringify(SHOWN)}`)
await sleep(3000) // thumbnails come from Quick Look, one by one

async function shot(name: string) {
  for (const scheme of ["light", "dark"]) {
    await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: scheme }] })
    await sleep(400)
    const { data } = await send("Page.captureScreenshot", { format: "png" })
    fs.writeFileSync(path.join(OUT, `${name}-${scheme}.png`), Buffer.from(data, "base64"))
  }
}

fs.mkdirSync(OUT, { recursive: true })
await ev(`$("out").scrollTop = 0`)
await shot("results")
const found = await ev(
  `(() => { const h = [...document.querySelectorAll(".g h3")].find((h) => /Similar videos/.test(h.textContent)); h?.closest(".g").scrollIntoView(); return !!h })()`,
)
if (!found) throw new Error("no Similar videos group in the samples scan")
await sleep(1500)
await shot("videos")
await ev(`$("out").scrollTop = 0; $("optbtn").click()`)
await sleep(300)
await shot("options")
ws.close()
process.kill(-app.pid!)
console.log("saved to", OUT)
