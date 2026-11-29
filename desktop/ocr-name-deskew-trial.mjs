// Experiment only: read the name again from a deskewed layout canvas. The application is unchanged.
// node desktop/ocr-name-deskew-trial.mjs WORK LAYOUTS OUTPUT
// WORK: verified automatic-name plan and its earlier capture. LAYOUTS: a fresh output of
// ocr-name-geometry-diagnostic.mjs for that plan. The reader sees no reference boxes or answers.
//
// Configuration, fixed before measuring:
//   trigger   Thai layout angle (bilingual when Thai has none) with |angle| > 0.035 radians
//   rotation  once, on an enlarged white canvas; direction proven on generated lines of known angle
//   reading   new bilingual layout, then the unchanged readCardText on the rotated canvas
//   result    its name candidate only; keep the baseline if empty, failed or still above 0.035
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
const LIMIT = 0.035;
const T = "(globalThis as any).__trial";

// Observation taps and one added accessor; no existing statement changes.
const TAPS = {
  "card-text.ts": [
    ["const rows = thaiRows.length ? thaiRows : rowsOf(layout, canvas);",
      `${T}?.layout(thaiLayout.rotateRadians ?? null, layout.rotateRadians ?? null, thaiRows.length, rowsOf(layout, canvas).length);`],
    ["const lineHeight = name ? name.row.box.y1 - name.row.box.y0 : undefined;", `${T}?.kind(name ? "row" : "band");`],
    ["context.drawImage(canvas, rectangle.left, rectangle.top, rectangle.width, rectangle.height, 8, 8, sample.width - 16, sample.height - 16);",
      `${T}?.region(rectangle);`],
  ],
};
const ACCESSOR = "\n(globalThis as any).__tools = async () => ({ readCardText, PSM, " +
  "thai: await (thaiReady ??= startWorker([\"tha\"])), bilingual: await (ready ??= startWorker()) });\n";

async function buildInstrumented(outDir) {
  const { build } = await import("vite");
  const hashes = {};
  await build({
    root: desktop, configFile: path.join(desktop, "vite.config.mjs"), logLevel: "error",
    build: { outDir, emptyOutDir: true },
    plugins: [{
      name: "name-deskew-taps", enforce: "pre",
      transform(code, id) {
        const file = path.basename(id);
        if (!id.replaceAll("\\", "/").includes("/desktop/src/") || !["card-text.ts", "card-ocr.ts"].includes(file)) return;
        let tapped = code.replaceAll("\r\n", "\n");
        for (const [find, add] of TAPS[file] ?? []) {
          if (tapped.split(find).length !== 2) throw new Error("A tap point was not found exactly once");
          tapped = tapped.replace(find, () => find + "\n" + add);
        }
        if (file === "card-ocr.ts") tapped += ACCESSOR;
        hashes["instrumented " + file] = sha(tapped);
        return tapped;
      },
    }],
  });
  if (Object.keys(hashes).length !== 2) throw new Error("The taps were not applied");
  return hashes;
}

// Runs in the page.
function helpers(limit) {
  window.__deskew = {
    rotate(source, angle) {
      const cos = Math.abs(Math.cos(angle)), sin = Math.abs(Math.sin(angle));
      const canvas = document.createElement("canvas");
      canvas.width = Math.ceil(source.width * cos + source.height * sin);
      canvas.height = Math.ceil(source.width * sin + source.height * cos);
      const context = canvas.getContext("2d");
      context.fillStyle = "white";
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.translate(canvas.width / 2, canvas.height / 2);
      context.rotate(angle);
      context.drawImage(source, -source.width / 2, -source.height / 2);
      const t = context.getTransform();
      // Source canvas pixels to rotated canvas pixels, including the final centring offset.
      const matrix = [[t.a, t.c, t.e - t.a * source.width / 2 - t.c * source.height / 2],
        [t.b, t.d, t.f - t.b * source.width / 2 - t.d * source.height / 2], [0, 0, 1]];
      return { canvas, matrix };
    },
    async layoutOf(tools, worker, canvas) {
      await worker.setParameters({ tessedit_pageseg_mode: tools.PSM.SPARSE_TEXT, tessedit_char_whitelist: "" });
      return (await worker.recognize(canvas, { rotateAuto: true }, { text: true, blocks: true })).data;
    },
    // Generated lines of known angle show which way a reported angle must be undone.
    async calibrate() {
      const tools = await window.__tools();
      const page = document.createElement("canvas");
      page.width = 1000;
      page.height = 640;
      const context = page.getContext("2d");
      context.fillStyle = "white";
      context.fillRect(0, 0, page.width, page.height);
      context.fillStyle = "black";
      context.font = "34px sans-serif";
      for (let line = 0; line < 7; line++) context.fillText("ทดสอบมุมเอียง ข้อมูลสังเคราะห์ 0123456789", 80, 100 + line * 75);
      const measurements = [];
      for (const degrees of [-4, -3, 3, 4]) {
        const tilted = this.rotate(page, degrees * Math.PI / 180);
        for (const worker of ["thai", "bilingual"]) {
          const angle = (await this.layoutOf(tools, tools[worker], tilted.canvas)).rotateRadians;
          const sign = -Math.sign(angle) * Math.sign(degrees);
          const corrected = this.rotate(tilted.canvas, sign * angle);
          const after = (await this.layoutOf(tools, tools[worker], corrected.canvas)).rotateRadians ?? 0;
          // Two points on one horizontal line must be level again after both rotations.
          const point = (m, [x, y]) => [m[0][0] * x + m[0][1] * y + m[0][2], m[1][0] * x + m[1][1] * y + m[1][2]];
          const [first, second] = [[100, 300], [900, 300]].map(p => point(corrected.matrix, point(tilted.matrix, p)));
          measurements.push({ degrees, worker, reported: angle, sign, after, levelErrorPixels: Math.abs(first[1] - second[1]) });
        }
      }
      return measurements;
    },
    async read(base64, sign) {
      const tools = await window.__tools();
      const image = await createImageBitmap(await (await fetch("data:image/png;base64," + base64)).blob());
      const source = document.createElement("canvas");
      source.width = image.width;
      source.height = image.height;
      source.getContext("2d").drawImage(image, 0, 0);
      image.close();
      const info = {};
      window.__trial = {
        layout: (thai, bilingual, thaiRows, bilingualRows) => Object.assign(info, { thai, bilingual, thaiRows, bilingualRows }),
        kind: kind => { info.kind = kind; },
        region: rectangle => { info.region ??= rectangle; },
      };
      return { tools, source, info };
    },
    async pass(base64, angle, sign) {
      const started = performance.now();
      const { tools, source, info } = await this.read(base64, sign);
      const rotated = this.rotate(source, sign * angle);
      let attempts = [], error = null;
      try {
        const layout = await this.layoutOf(tools, tools.bilingual, rotated.canvas);
        attempts = await tools.readCardText(rotated.canvas, layout, tools.thai, tools.bilingual);
      } catch (failure) {
        error = failure.name;
      }
      window.__trial = undefined;
      const remaining = Number.isFinite(info.thai) ? info.thai : Number.isFinite(info.bilingual) ? info.bilingual : null;
      const ms = Math.round(performance.now() - started);
      return { error, stillSkewed: remaining !== null && Math.abs(remaining) > limit, ms, matrix: rotated.matrix,
        width: rotated.canvas.width, height: rotated.canvas.height, ...info,
        name: attempts.find(item => item.field === "name")?.fields.name ?? "",
        address: attempts.find(item => item.field === "address")?.fields.address ?? "",
        png: rotated.canvas.toDataURL("image/png").split(",")[1] };
    },
  };
}

function python(args, input) {
  return spawnSync(path.join(repository, ".venv-desktop/Scripts/python.exe"), ["-B", "-X", "utf8", "-m", ...args],
    { cwd: repository, input, windowsHide: true, maxBuffer: 16 * 1024 * 1024 });
}

async function run(work, layouts, output) {
  const planBytes = await readFile(path.join(work, "plan.json"));
  const verified = python(["desktop.ocr_name_auto_trial", "verify"], planBytes);
  // A separate process confirms the layouts belong to these images and the controls still match.
  if (verified.status !== 0 || python(["desktop.ocr_name_deskew_trial", "check", work, layouts]).status !== 0) {
    throw new Error("Inputs are not verifiable");
  }
  const entries = JSON.parse(verified.stdout.toString("utf8"));
  const record = await readFile(path.join(layouts, "capture.json"));
  const layoutRows = new Map(JSON.parse(record).rows.map(row => [row.id, row]));
  const earlier = new Map(JSON.parse(await readFile(path.join(work, "capture.json"), "utf8")).rows.map(row => [row.id, row]));
  await mkdir(output); // Refuses to mix runs.
  await mkdir(path.join(output, "rotated"));
  const ui = path.resolve(output, "ui");
  const instrumented = await buildInstrumented(ui);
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
    await page.addInitScript(helpers, LIMIT);
    await page.context().route("**/*", route => (route.request().url().startsWith(origin + "/") ||
      route.request().url().startsWith("data:") ? route.continue() : route.abort()).catch(() => {}));
    await page.goto(origin + "/index.html");
    await page.waitForFunction(() => typeof window.__DATAVIEW_READ_CARD__ === "function");

    // 1. Baseline with the current source; stop unless every field matches the earlier capture.
    const baseline = new Map();
    for (const entry of entries) {
      const bytes = await readFile(entry.image);
      if (sha(bytes) !== entry.imageSha256) throw new Error("A source image changed");
      const mime = entry.image.toLowerCase().endsWith(".png") ? "image/png" : "image/jpeg";
      const result = await page.evaluate(async ({ base64, mime }) => {
        const source = Uint8Array.from(atob(base64), letter => letter.charCodeAt(0));
        const started = performance.now();
        const scan = await window.__DATAVIEW_READ_CARD__(new File([source], "sample", { type: mime }), {});
        return { fields: scan.fields, ms: Math.round(performance.now() - started) };
      }, { base64: bytes.toString("base64"), mime });
      for (const field of ["name", "address", "taxId"]) {
        if (result.fields[field] !== earlier.get(entry.id).scan.fields[field]) throw new Error("The baseline control differs");
      }
      baseline.set(entry.id, result.ms);
    }

    // 2. Fix the rotation direction on generated lines, and record the configuration before any trial read.
    const calibration = await page.evaluate(() => window.__deskew.calibrate());
    const sign = calibration[0].sign;
    if (![1, -1].includes(sign) || !calibration.every(item => item.sign === sign && Math.abs(item.after) < 0.01 &&
      item.levelErrorPixels < 8)) throw new Error("The rotation direction is not proven");
    const config = { limitRadians: LIMIT, rotationsPerImage: 1, sign, angleSource: "thai, else bilingual",
      result: "name candidate of readCardText on the rotated canvas; baseline when empty, failed or still skewed",
      planSha256: sha(planBytes), layoutsSha256: sha(record), instrumented,
      harnessSha256: sha(await readFile(fileURLToPath(import.meta.url))), calibration };
    await writeFile(path.join(output, "config.json"), JSON.stringify(config, null, 2), { flag: "wx" });

    // 3. One deskewed reading for each image above the limit.
    const rows = [];
    for (const entry of entries) {
      const layout = layoutRows.get(entry.id).layout;
      const angle = Number.isFinite(layout.thaiRotate) ? layout.thaiRotate
        : Number.isFinite(layout.bilingualRotate) ? layout.bilingualRotate : null;
      const row = { id: entry.id, baselineMs: baseline.get(entry.id), angle, triggered: angle !== null && Math.abs(angle) > LIMIT };
      if (row.triggered) {
        const bytes = await readFile(path.join(layouts, "layouts", entry.id + ".png"));
        const { png, ...result } = await page.evaluate(({ base64, angle, sign }) => window.__deskew.pass(base64, angle, sign),
          { base64: bytes.toString("base64"), angle, sign });
        await writeFile(path.join(output, "rotated", entry.id + ".png"), Buffer.from(png, "base64"), { flag: "wx" });
        row.trial = result;
      }
      rows.push(row);
    }
    await writeFile(path.join(output, "trial.json"), JSON.stringify({ synthetic: true, edge: browser.version(),
      configSha256: sha(await readFile(path.join(output, "config.json"))), rows }), { flag: "wx" });
    console.log(`Baseline matched ${rows.length}/${rows.length}; deskewed ${rows.filter(row => row.triggered).length} images once.`);
  } finally {
    await browser.close();
    server.close();
  }
}

const [work, layouts, output, ...extra] = process.argv.slice(2);
try {
  if (!work || !layouts || !output || extra.length) throw new Error();
  await run(work, layouts, output);
} catch {
  console.error("error: The deskew trial failed. Details are hidden; check the inputs and use a new output folder.");
  process.exitCode = 1;
}
