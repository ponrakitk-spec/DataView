// Diagnose field localization using visually reviewed boxes on development photos.
// node desktop/benchmark-ocr-crops.mjs DATASET BOXES OUTPUT [block|sparse] [region|wide]
// Keep boxes and raw results under build because they reference private card data.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { createRequire } from "node:module";
import { readFile, writeFile, rename } from "node:fs/promises";
import { createServer } from "node:http";
import path from "node:path";

const require = createRequire(new URL("../web/package.json", import.meta.url));
const { chromium } = require("playwright-core");
const ts = require("typescript");
const [dataset, boxFile, output, addressMode = "block", resizeMode = "region"] = process.argv.slice(2);
assert.ok(dataset && boxFile && output, "Expected DATASET BOXES OUTPUT");
assert.ok(["block", "sparse"].includes(addressMode), "Unknown address segmentation mode");
assert.ok(["region", "wide"].includes(resizeMode), "Unknown crop resizing mode");
const samples = JSON.parse(await readFile(path.join(dataset, "cases.json"), "utf8"));
const boxes = JSON.parse(await readFile(boxFile, "utf8"));
const development = samples.filter(sample => sample.split === "development");
assert.equal(boxes.length, development.length, "Annotate every development sample");
assert.equal(new Set(boxes.map(box => box.id)).size, boxes.length, "Duplicate annotations");
try {
  await readFile(output);
  throw new Error("Results already exist. Choose a new output path.");
} catch (error) {
  if (error.code !== "ENOENT") throw error;
}
const root = path.resolve("desktop/ui-dist");
const parser = ts.transpileModule(await readFile("web/src/lib/withholding-ocr.ts", "utf8"), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 },
}).outputText;
const server = createServer(async (request, response) => {
  try {
    const url = new URL(request.url, "http://localhost");
    if (url.pathname === "/") {
      response.setHeader("Content-Type", "text/html");
      response.end('<!doctype html><meta charset="utf-8"><title>Local OCR crop diagnostic</title>');
      return;
    }
    if (url.pathname === "/parser.js") {
      response.setHeader("Content-Type", "text/javascript");
      response.end(parser);
      return;
    }
    const filename = url.pathname === "/tesseract.js"
      ? path.resolve("desktop/node_modules/tesseract.js/dist/tesseract.esm.min.js")
      : path.resolve(root, "." + url.pathname);
    assert.ok(url.pathname === "/tesseract.js" || filename.startsWith(root + path.sep));
    response.setHeader("Content-Type", filename.endsWith(".js") ? "text/javascript" : "application/octet-stream");
    response.end(await readFile(filename));
  } catch {
    response.writeHead(404);
    response.end();
  }
});
let browser;
try {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const origin = "http://127.0.0.1:" + server.address().port;
  browser = await chromium.launch({ channel: "msedge", headless: true });
  const page = await browser.newPage();
  await page.context().route("**/*", route =>
    route.request().url().startsWith(origin + "/") ? route.continue() : route.abort());
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto(origin);
  await page.evaluate(async ({ addressMode, resizeMode }) => {
    const { default: Tesseract } = await import("/tesseract.js");
    const parser = await import("/parser.js");
    const assets = new URL("/ocr/", location.href);
    const worker = await Tesseract.createWorker(["tha"], Tesseract.OEM.LSTM_ONLY, {
      workerPath: new URL("worker.min.js", assets).href,
      corePath: assets.href,
      langPath: assets.href.replace(/\/$/, ""),
      workerBlobURL: false, cacheMethod: "none",
    });
    window.readCrop = async (bytes, rectangle, field) => {
      const image = await createImageBitmap(new Blob([bytes]));
      try {
        const [left, top, right, bottom] = rectangle;
        if (left < 0 || top < 0 || right > image.width || bottom > image.height ||
            right <= left || bottom <= top) throw new Error("Invalid crop coordinates");
        const width = right - left;
        const height = bottom - top;
        const scale = resizeMode === "region" ? Math.min(2, 1550 / width)
          : Math.max(1, Math.min(6, 1200 / width));
        const canvas = document.createElement("canvas");
        canvas.width = Math.round(width * scale) + 16;
        canvas.height = Math.round(height * scale) + 16;
        const context = canvas.getContext("2d");
        context.fillStyle = "white";
        context.fillRect(0, 0, canvas.width, canvas.height);
        context.drawImage(image, left, top, width, height, 8, 8, canvas.width - 16, canvas.height - 16);
        await worker.setParameters({
          tessedit_pageseg_mode: field === "name" ? Tesseract.PSM.SINGLE_LINE
            : addressMode === "sparse" ? Tesseract.PSM.SPARSE_TEXT : Tesseract.PSM.SINGLE_BLOCK,
          tessedit_char_whitelist: "",
        });
        const { data } = await worker.recognize(canvas, { rotateAuto: true });
        const value = field === "name" ? parser.extractNameLine(data.text, true)
          : parser.extractAddressBlock(data.text) || parser.parseCard(data.text).address;
        const rawValue = field === "name" ? parser.withoutCardTitle(data.text.trim())
          : data.text.trim().replace(parser.addressHead, "").trim();
        return { value, rawValue, confidence: data.confidence };
      } finally {
        image.close();
      }
    };
  }, { addressMode, resizeMode });
  const results = [];
  for (const annotation of boxes) {
    const sample = development.find(candidate => candidate.id === annotation.id);
    assert.ok(sample && annotation.reviewed === true, "Expected reviewed development-only annotation");
    assert.equal(annotation.imageSha256, sample.imageSha256, "Annotation belongs to another image");
    const bytes = await readFile(sample.name);
    assert.equal(createHash("sha256").update(bytes).digest("hex"), sample.imageSha256, "Source image changed");
    const started = Date.now();
    const fields = { name: "", address: "", taxId: "" };
    const rawFields = { ...fields };
    const confidence = {};
    for (const field of ["name", "address"]) {
      const crop = await page.evaluate(async ({ base64, rectangle, field }) => {
        const bytes = Uint8Array.from(atob(base64), letter => letter.charCodeAt(0));
        return window.readCrop(bytes, rectangle, field);
      }, { base64: bytes.toString("base64"), rectangle: annotation.boxes[field], field });
      fields[field] = crop.value;
      rawFields[field] = crop.rawValue;
      confidence[field] = crop.confidence;
    }
    assert.deepEqual(errors, [], "OCR raised a browser error");
    results.push({ id: sample.id, scan: { fields, review: ["name", "address"] },
      rawFields, confidence, addressMode, resizeMode, ms: Date.now() - started });
    await writeFile(output + ".tmp", JSON.stringify(results), "utf8");
    await rename(output + ".tmp", output);
    console.log(sample.id + " crop diagnostic completed");
  }
  console.log("Completed " + results.length + " reviewed development samples.");
} finally {
  if (browser) await browser.close();
  server.close();
}
