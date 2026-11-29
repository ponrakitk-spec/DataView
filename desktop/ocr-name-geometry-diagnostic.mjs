// Diagnosis only: record how the unchanged OCR pipeline arrives at its name region.
// node desktop/ocr-name-geometry-diagnostic.mjs WORK OUTPUT
// WORK/plan.json is a verified plan from "ocr_name_auto_trial.py plan" (synthetic development only).
// Observation taps are added in memory while building into OUTPUT/ui. They only read values and
// attach the original-to-canvas matrix to each canvas; no geometry or OCR call changes.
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
const D = "(globalThis as any).__diag";

// [file, exact source text, text to add, add before or after]
const TAPS = [
  ["card-frame.ts", "crop.getContext(\"2d\")!.drawImage(image, x * xScale, y * yScale, width * xScale, height * yScale, 0, 0, crop.width, crop.height);",
    `${D}.crop(crop, image, { region, corners: !!corners, x, y, width, height, xScale, yScale, previewWidth: preview.width, previewHeight: preview.height });`, "after"],
  ["card-frame.ts", "cv.imshow(output, corrected);", `${D}.rectified(output, image, Array.from(transform.data64F));`, "after"],
  ["card-ocr.ts", "context.drawImage(image, -width / 2, -height / 2, width, height);",
    `${D}.turned(canvas, image, context.getTransform(), width, height, profile);`, "after"],
  ["card-ocr.ts", "const layout = numLayout ?? await findLayout(frames, preliminary.fields.taxId);",
    `${D}.chosen(!!numLayout, !!layout);`, "after"],
  ["card-text.ts", "return { hint: hints[0], englishName };",
    `${D}.candidate({ idRow: !!idRow, englishRow: !!englishName, hints: hints.length, anchor: !!hints[0]?.anchor, possibleLabel: !!hints[0]?.possibleLabel, positioned: !!hints[0]?.positioned, parsed: !!hints[0]?.name });`, "before"],
  ["card-text.ts", "const rows = thaiRows.length ? thaiRows : rowsOf(layout, canvas);",
    `${D}.layout(canvas, thaiLayout, layout, thaiRows.length, rowsOf(layout, canvas).length);`, "after"],
  ["card-text.ts", "const lineHeight = name ? name.row.box.y1 - name.row.box.y0 : undefined;",
    `${D}.box(name ? "row" : "band", box);`, "after"],
  ["card-text.ts", "context.drawImage(canvas, rectangle.left, rectangle.top, rectangle.width, rectangle.height, 8, 8, sample.width - 16, sample.height - 16);",
    `${D}.region(rectangle, sample);`, "after"],
];

// Installed in the page before the application runs. Matrices map original image pixels to canvas pixels.
function observer() {
  const identity = [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
  const multiply = (a, b) => a.map(row => b[0].map((_, column) => row.reduce((sum, value, k) => sum + value * b[k][column], 0)));
  const note = (canvas, source, matrix, step) => {
    canvas.__matrix = multiply(matrix, source.__matrix ?? identity);
    canvas.__chain = [...(source.__chain ?? []), step];
  };
  const describe = canvas => ({ matrix: canvas.__matrix ?? null, chain: canvas.__chain ?? null, width: canvas.width, height: canvas.height });
  const lineCount = page => page.blocks?.reduce((sum, block) => sum + block.paragraphs.reduce((n, p) => n + p.lines.length, 0), 0) ?? 0;
  window.__diag = {
    reset() { this.data = { frames: [] }; this.layoutCanvas = null; },
    crop(crop, image, info) {
      const { x, y, width, height, xScale, yScale } = info;
      note(crop, image, [[crop.width / (width * xScale), 0, -x * crop.width / width],
        [0, crop.height / (height * yScale), -y * crop.height / height], [0, 0, 1]], "crop");
      this.data.locate = info;
      this.data.frames.push(describe(crop));
    },
    rectified(output, image, m) {
      note(output, image, [m.slice(0, 3), m.slice(3, 6), m.slice(6, 9)], "rectify");
      this.data.frames.push(describe(output));
    },
    turned(canvas, image, t, width, height, profile) {
      note(canvas, image, multiply([[t.a, t.c, t.e], [t.b, t.d, t.f], [0, 0, 1]],
        [[width / image.width, 0, -width / 2], [0, height / image.height, -height / 2], [0, 0, 1]]), profile);
    },
    chosen(fromNumberSearch, found) { this.data.chosen = { fromNumberSearch, found }; },
    candidate(flags) { this.data.candidate = flags; },
    layout(canvas, thai, bilingual, thaiRows, bilingualRows) {
      this.layoutCanvas = canvas;
      this.data.layout = { ...describe(canvas), thaiRotate: thai.rotateRadians ?? null, bilingualRotate: bilingual.rotateRadians ?? null,
        thaiLines: lineCount(thai), bilingualLines: lineCount(bilingual), thaiRows, bilingualRows };
    },
    box(kind, box) { this.data.name = { kind, box }; },
    region(rectangle, sample) {
      if (this.data.region) return; // The first region of a scan is the primary name crop.
      this.data.region = rectangle;
      this.sample = sample;
    },
  };
}

async function buildInstrumented(outDir) {
  const { build } = await import("vite");
  const hashes = {};
  const applied = new Set();
  await build({
    root: desktop, configFile: path.join(desktop, "vite.config.mjs"), logLevel: "error",
    build: { outDir, emptyOutDir: true },
    plugins: [{
      name: "name-geometry-taps", enforce: "pre",
      transform(code, id) {
        const file = path.basename(id);
        if (!id.replaceAll("\\", "/").includes("/desktop/src/") || !TAPS.some(tap => tap[0] === file)) return;
        let tapped = code.replaceAll("\r\n", "\n");
        for (const [target, find, add, where] of TAPS) {
          if (target !== file) continue;
          if (tapped.split(find).length !== 2) throw new Error("A tap point was not found exactly once");
          tapped = tapped.replace(find, () => where === "after" ? find + "\n" + add : add + "\n" + find);
          applied.add(find);
        }
        hashes["instrumented " + file] = sha(tapped);
        return tapped;
      },
    }],
  });
  if (applied.size !== TAPS.length) throw new Error("The taps were not applied");
  for (const file of ["desktop/src/card-text.ts", "desktop/src/card-ocr.ts", "desktop/src/card-frame.ts",
    "web/src/lib/withholding-ocr.ts", "desktop/ui-dist/ocr/tha.traineddata.gz",
    "desktop/ui-dist/ocr/eng.traineddata.gz", "desktop/ui-dist/ocr/opencv.js"]) {
    hashes[file] = sha(await readFile(path.join(repository, file)));
  }
  return hashes;
}

async function run(work, output) {
  const planBytes = await readFile(path.join(work, "plan.json"));
  const checked = spawnSync(path.join(repository, ".venv-desktop/Scripts/python.exe"),
    ["-B", "-X", "utf8", "-m", "desktop.ocr_name_auto_trial", "verify"],
    { cwd: repository, input: planBytes, windowsHide: true, maxBuffer: 16 * 1024 * 1024 });
  if (checked.status !== 0) throw new Error("The plan is not verifiable");
  const entries = JSON.parse(checked.stdout.toString("utf8"));
  await mkdir(output); // Refuses to mix runs.
  await mkdir(path.join(output, "layouts"));
  const ui = path.resolve(output, "ui");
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
  try {
    const page = await browser.newPage();
    await page.addInitScript(observer);
    await page.context().route("**/*", route =>
      (route.request().url().startsWith(origin + "/") ? route.continue() : route.abort()).catch(() => {}));
    await page.goto(origin + "/index.html");
    await page.waitForFunction(() => typeof window.__DATAVIEW_READ_CARD__ === "function");
    const rows = [];
    for (const entry of entries) {
      const bytes = await readFile(entry.image);
      if (sha(bytes) !== entry.imageSha256) throw new Error("A source image changed");
      const mime = entry.image.toLowerCase().endsWith(".png") ? "image/png" : "image/jpeg";
      const result = await page.evaluate(async ({ base64, mime }) => {
        const source = Uint8Array.from(atob(base64), letter => letter.charCodeAt(0));
        window.__diag.reset();
        window.__diag.sample = null;
        const scan = await window.__DATAVIEW_READ_CARD__(new File([source], "sample", { type: mime }), {});
        const png = canvas => canvas?.toDataURL("image/png").split(",")[1] ?? null;
        return { fields: scan.fields, data: window.__diag.data, layout: png(window.__diag.layoutCanvas), crop: png(window.__diag.sample) };
      }, { base64: bytes.toString("base64"), mime });
      if (result.layout) {
        await writeFile(path.join(output, "layouts", entry.id + ".png"), Buffer.from(result.layout, "base64"), { flag: "wx" });
      }
      rows.push({ id: entry.id, fields: result.fields, ...result.data,
        cropSha256: result.crop ? sha(Buffer.from(result.crop, "base64")) : null });
    }
    await writeFile(path.join(output, "capture.json"), JSON.stringify({ synthetic: true, edge: browser.version(),
      planSha256: sha(planBytes), sourceSha256, rows }), { flag: "wx" });
    console.log(`Recorded ${rows.length} development scans.`);
  } finally {
    await browser.close();
    server.close();
  }
}

const [work, output, ...extra] = process.argv.slice(2);
try {
  if (!work || !output || extra.length) throw new Error();
  await run(work, output);
} catch {
  console.error("error: The diagnostic failed. Details are hidden; check the plan and use a new output folder.");
  process.exitCode = 1;
}
