// Experiment only: capture the name crop the unchanged OCR pipeline chooses by itself.
// node desktop/ocr-name-auto-trial.mjs capture WORK
// node desktop/ocr-name-auto-trial.mjs parse WORK PREDICTIONS.json PARSED.json
// WORK/plan.json comes from "ocr_name_auto_trial.py plan" and holds no answers or boxes.
// "capture" builds the desktop UI into WORK/ui with two observation taps added to card-text.ts
// in memory. No source file, geometry, parameter, fallback or Tesseract call changes.
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { createRequire } from "node:module";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";

const desktop = path.dirname(fileURLToPath(import.meta.url));
const repository = path.dirname(desktop);
const web = createRequire(new URL("../web/package.json", import.meta.url));
const sha = value => createHash("sha256").update(value).digest("hex");

const TAPS = [
  // Which crop kind the name uses, and the production "located" rule for it.
  ["const { hint: name, englishName } = nameCandidate(rows, canvas);",
    "const { hint: name, englishName } = nameCandidate(rows, canvas);\n    (globalThis as any).__trial.nameRow = " +
    "{ kind: name ? \"row\" : \"band\", located: !!name?.positioned || !!name?.anchor };"],
  // Keep the canvas handed to Tesseract. The first one in a scan is the primary name crop.
  ["await worker.setParameters({ tessedit_pageseg_mode: mode, tessedit_char_whitelist: \"\" });\n  return",
    "(globalThis as any).__trial.regions.push({ sample, rectangle });\n  " +
    "await worker.setParameters({ tessedit_pageseg_mode: mode, tessedit_char_whitelist: \"\" });\n  return"],
];

async function buildInstrumented(outDir) {
  const { build } = await import("vite");
  const hashes = {};
  await build({
    root: desktop, configFile: path.join(desktop, "vite.config.mjs"), logLevel: "error",
    build: { outDir, emptyOutDir: true },
    plugins: [{
      name: "name-trial-taps", enforce: "pre",
      transform(code, id) {
        if (!id.replaceAll("\\", "/").endsWith("/desktop/src/card-text.ts")) return;
        let tapped = code.replaceAll("\r\n", "\n");
        for (const [find, replace] of TAPS) {
          if (tapped.split(find).length !== 2) throw new Error("A tap point was not found exactly once");
          tapped = tapped.replace(find, replace);
        }
        hashes.instrumentedCardText = sha(tapped);
        return tapped;
      },
    }],
  });
  if (!hashes.instrumentedCardText) throw new Error("The taps were not applied");
  for (const file of ["desktop/src/card-text.ts", "desktop/src/card-ocr.ts", "desktop/src/card-frame.ts",
    "web/src/lib/withholding-ocr.ts", "desktop/ui-dist/ocr/tha.traineddata.gz",
    "desktop/ui-dist/ocr/eng.traineddata.gz", "desktop/ui-dist/ocr/opencv.js"]) {
    hashes[file] = sha(await readFile(path.join(repository, file)));
  }
  return hashes;
}

async function capture(work) {
  const planBytes = await readFile(path.join(work, "plan.json"));
  const checked = spawnSync(path.join(repository, ".venv-desktop/Scripts/python.exe"),
    ["-B", "-X", "utf8", "-m", "desktop.ocr_name_auto_trial", "verify"],
    { cwd: repository, input: planBytes, windowsHide: true, maxBuffer: 16 * 1024 * 1024 });
  if (checked.status !== 0) throw new Error("The plan is not verifiable");
  const entries = JSON.parse(checked.stdout.toString("utf8"));
  await mkdir(path.join(work, "crops")); // Refuses to mix runs.
  const ui = path.resolve(work, "ui");
  const sourceSha256 = await buildInstrumented(ui);
  const assets = path.join(desktop, "ui-dist");

  const types = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css" };
  const server = createServer(async (request, response) => {
    try {
      const pathname = decodeURIComponent(new URL(request.url, "http://localhost").pathname);
      const root = pathname.startsWith("/ocr/") ? assets : ui;
      const filename = path.resolve(root, "." + (pathname === "/" ? "/index.html" : pathname));
      if (!filename.startsWith(root + path.sep)) throw new Error();
      const body = await readFile(filename);
      response.setHeader("Content-Type", types[path.extname(filename)] ?? "application/octet-stream");
      response.end(body);
    } catch {
      response.writeHead(404);
      response.end();
    }
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const origin = "http://127.0.0.1:" + server.address().port;
  const browser = await web("playwright-core").chromium.launch({ channel: "msedge", headless: true });
  const rows = [];
  const files = {};
  try {
    const page = await browser.newPage();
    await page.context().route("**/*", route =>
      (route.request().url().startsWith(origin + "/") ? route.continue() : route.abort()).catch(() => {}));
    await page.goto(origin + "/index.html");
    await page.waitForFunction(() => typeof window.__DATAVIEW_READ_CARD__ === "function");
    for (const entry of entries) {
      const bytes = await readFile(entry.image);
      if (sha(bytes) !== entry.imageSha256) throw new Error("A source image changed");
      const mime = entry.image.toLowerCase().endsWith(".png") ? "image/png" : "image/jpeg";
      const result = await page.evaluate(async ({ base64, mime }) => {
        const source = Uint8Array.from(atob(base64), letter => letter.charCodeAt(0));
        globalThis.__trial = { regions: [], nameRow: null };
        const started = performance.now();
        const scan = await window.__DATAVIEW_READ_CARD__(new File([source], "sample", { type: mime }), {});
        const ms = Math.round(performance.now() - started);
        const first = globalThis.__trial.regions[0];
        return { scan, ms, nameRow: globalThis.__trial.nameRow,
          crop: first ? { data: first.sample.toDataURL("image/png").split(",")[1], rectangle: first.rectangle } : null };
      }, { base64: bytes.toString("base64"), mime });
      let crop = null;
      if (result.crop) {
        const data = Buffer.from(result.crop.data, "base64");
        const file = entry.id + ".png";
        await writeFile(path.join(work, "crops", file), data, { flag: "wx" });
        files[file] = sha(data);
        crop = { file, rectangle: result.crop.rectangle };
      }
      rows.push({ id: entry.id, scan: result.scan, ms: result.ms, nameRow: result.nameRow, crop });
    }
    const record = Buffer.from(JSON.stringify({ synthetic: true, origin: "automatic", edge: browser.version(),
      sourceSha256, rows }));
    await writeFile(path.join(work, "capture.json"), record, { flag: "wx" });
    await writeFile(path.join(work, "crops.json"), JSON.stringify({ origin: "automatic", planSha256: sha(planBytes),
      captureSha256: sha(record), files }), { flag: "wx" });
  } finally {
    await browser.close();
    server.close();
  }
  console.log(`Captured ${rows.length} scans and ${Object.keys(files).length} automatic name crops.`);
}

// Apply the application's own name filter to the raw PaddleOCR text.
async function parse(work, predictions, output) {
  const ts = web("typescript");
  const source = await readFile(path.join(repository, "web/src/lib/withholding-ocr.ts"), "utf8");
  const compiled = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 },
  }).outputText;
  const parser = await import("data:text/javascript;base64," + Buffer.from(compiled).toString("base64"));
  const captured = JSON.parse(await readFile(path.join(work, "capture.json"), "utf8"));
  const bytes = await readFile(predictions);
  const read = new Map(JSON.parse(bytes.toString("utf8")).rows.map(row => [row.id, row]));
  const names = Object.fromEntries(captured.rows.map(item => {
    const raw = read.get(item.id)?.raw ?? "";
    // Same rule as the application's last choice for a name crop.
    const name = raw.split("\n")
      .map(line => parser.withoutCardTitle(parser.extractNameLine(line, item.nameRow?.located === true)))
      .find(Boolean) ?? "";
    return [item.id, name];
  }));
  await writeFile(output, JSON.stringify({ predictionsSha256: sha(bytes), names }), { flag: "wx" });
  console.log(`Parsed ${Object.values(names).filter(Boolean).length} usable names of ${captured.rows.length}.`);
}

const [command, work, ...rest] = process.argv.slice(2);
try {
  if (command === "capture" && work && !rest.length) await capture(work);
  else if (command === "parse" && work && rest.length === 2) await parse(work, ...rest);
  else throw new Error("Expected: capture WORK, or parse WORK PREDICTIONS PARSED");
} catch {
  console.error("error: The trial step failed. Details are hidden; check the plan and use a new work folder.");
  process.exitCode = 1;
}
