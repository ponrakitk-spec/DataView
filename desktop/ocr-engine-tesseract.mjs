// Engine comparison only: make the shared crops, then read them with the app's Tesseract.js assets.
// node desktop/ocr-engine-tesseract.mjs WORK OUTPUT.json
// WORK/plan.json comes from "ocr_engine_compare.py plan". The same Python check verifies it against
// its source dataset before any image, browser or output is touched.
// Needs Node 24, Microsoft Edge, .venv-desktop and a built desktop/ui-dist.
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { createRequire } from "node:module";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";

process.on("uncaughtException", () => {
  console.error("error: The comparison failed or the plan is not verifiable. Create a new plan.");
  process.exit(1);
});
const [work, output] = process.argv.slice(2);
if (!work || !output) throw new Error();
const desktop = path.dirname(fileURLToPath(import.meta.url));
const root = path.join(desktop, "ui-dist");
const { chromium } = createRequire(new URL("../web/package.json", import.meta.url))("playwright-core");
const planText = await readFile(path.join(work, "plan.json"), "utf8");
const repository = path.dirname(desktop);
const checked = spawnSync(path.join(repository, ".venv-desktop/Scripts/python.exe"),
  ["-B", "-X", "utf8", "-m", "desktop.ocr_engine_compare", "verify"],
  { cwd: repository, input: planText, encoding: "utf8", windowsHide: true, maxBuffer: 16 * 1024 * 1024 });
if (checked.status !== 0) throw new Error();
const entries = JSON.parse(checked.stdout);
const crops = {};
await mkdir(path.join(work, "crops")); // Refuses to mix runs.

const server = createServer(async (request, response) => {
  try {
    const url = new URL(request.url, "http://localhost");
    if (url.pathname === "/") {
      response.setHeader("Content-Type", "text/html");
      response.end('<!doctype html><meta charset="utf-8">');
      return;
    }
    const filename = url.pathname === "/tesseract.js"
      ? path.join(desktop, "node_modules/tesseract.js/dist/tesseract.esm.min.js")
      : path.resolve(root, "." + url.pathname);
    if (url.pathname !== "/tesseract.js" && !filename.startsWith(root + path.sep)) throw new Error();
    response.setHeader("Content-Type", filename.endsWith(".js") ? "text/javascript" : "application/octet-stream");
    response.end(await readFile(filename));
  } catch {
    response.writeHead(404);
    response.end();
  }
});
await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
const origin = "http://127.0.0.1:" + server.address().port;
const browser = await chromium.launch({ channel: "msedge", headless: true });
try {
  const page = await browser.newPage();
  await page.context().route("**/*", route =>
    route.request().url().startsWith(origin + "/") ? route.continue() : route.abort());
  await page.goto(origin);

  // The same crop, resize (up to 2x, width 1550) and 8px white padding for every engine.
  for (const entry of entries) {
    const bytes = await readFile(entry.image);
    if (createHash("sha256").update(bytes).digest("hex") !== entry.imageSha256) throw new Error("Source image changed");
    for (const [field, rectangle] of Object.entries(entry.boxes)) {
      const data = await page.evaluate(async ({ base64, rectangle }) => {
        const source = Uint8Array.from(atob(base64), letter => letter.charCodeAt(0));
        const image = await createImageBitmap(new Blob([source]));
        const [left, top, right, bottom] = rectangle;
        const scale = Math.min(2, 1550 / (right - left));
        const canvas = document.createElement("canvas");
        canvas.width = Math.round((right - left) * scale) + 16;
        canvas.height = Math.round((bottom - top) * scale) + 16;
        const context = canvas.getContext("2d");
        context.fillStyle = "white";
        context.fillRect(0, 0, canvas.width, canvas.height);
        context.drawImage(image, left, top, right - left, bottom - top, 8, 8, canvas.width - 16, canvas.height - 16);
        image.close();
        return canvas.toDataURL("image/png").split(",")[1];
      }, { base64: bytes.toString("base64"), rectangle });
      const crop = Buffer.from(data, "base64");
      crops[`${entry.id}-${field}.png`] = createHash("sha256").update(crop).digest("hex");
      await writeFile(path.join(work, "crops", `${entry.id}-${field}.png`), crop, { flag: "wx" });
    }
  }
  // Lets the other engines confirm they read exactly these crops of this plan.
  await writeFile(path.join(work, "crops.json"), JSON.stringify({
    planSha256: createHash("sha256").update(planText).digest("hex"),
    files: crops,
  }), { flag: "wx" });

  const coldInitMs = await page.evaluate(async () => {
    const started = performance.now();
    const { default: Tesseract } = await import("/tesseract.js");
    const assets = new URL("/ocr/", location.href);
    const worker = await Tesseract.createWorker(["tha"], Tesseract.OEM.LSTM_ONLY, {
      workerPath: new URL("worker.min.js", assets).href,
      corePath: assets.href,
      langPath: assets.href.replace(/\/$/, ""),
      workerBlobURL: false, cacheMethod: "none",
    });
    window.readField = async (base64, field) => {
      const bytes = Uint8Array.from(atob(base64), letter => letter.charCodeAt(0));
      await worker.setParameters({
        tessedit_pageseg_mode: field === "name" ? Tesseract.PSM.SINGLE_LINE : Tesseract.PSM.SINGLE_BLOCK,
        tessedit_char_whitelist: "",
      });
      const { data } = await worker.recognize(new Blob([bytes], { type: "image/png" }), { rotateAuto: true });
      return data.text.trim();
    };
    return Math.round(performance.now() - started);
  });

  const rows = [];
  for (const entry of entries) {
    const images = {};
    const started = performance.now();
    for (const field of Object.keys(entry.boxes)) {
      images[field] = (await readFile(path.join(work, "crops", `${entry.id}-${field}.png`))).toString("base64");
    }
    let row;
    try {
      const fields = {};
      for (const [field, base64] of Object.entries(images)) {
        fields[field] = await page.evaluate(({ base64, field }) => window.readField(base64, field), { base64, field });
      }
      row = { id: entry.id, fields };
    } catch (error) {
      row = { id: entry.id, error: error.name };
    }
    rows.push({ ...row, ms: Math.round((performance.now() - started) * 10) / 10 });
  }
  await writeFile(output, JSON.stringify({ engine: "tesseract.js", threads: 1, coldInitMs,
    peakWorkingSetBytes: null, edge: browser.version(), rows }), { flag: "wx" });
  console.log(`Read ${rows.length} images; ${rows.filter(row => row.error).length} errors.`);
} finally {
  await browser.close();
  server.close();
}
