// Read real cards through the packaged Windows app. Results contain private data.
// node desktop/benchmark-ocr.mjs DATASET EXE OUTPUT [--split development|validation|holdout]
// The default reads development and validation. Holdout needs --split holdout.
// The console shows totals only: no record IDs, paths, OCR text or raw errors.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { createRequire } from "node:module";
import { mkdtemp, readFile, rename, writeFile, rm } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";

const SPLITS = ["development", "validation", "holdout"];

// Only messages written in this file are safe to show.
class Rejected extends Error {}
const check = (condition, message) => { if (!condition) throw new Rejected(message); };

function parseArguments(args) {
  const positional = [];
  const flags = [];
  for (let index = 0; index < args.length; index++) {
    if (args[index] === "--split") flags.push(args[++index]);
    else {
      check(!args[index].startsWith("-"), "Unknown option");
      positional.push(args[index]);
    }
  }
  const [dataset, executable, output, legacy, ...extra] = positional;
  check(dataset && executable && output && !extra.length,
    "Expected DATASET EXE OUTPUT [--split development|validation|holdout]");
  check(flags.length <= 1 && !(flags.length && legacy !== undefined), "Choose one split only");
  check(!flags.length || SPLITS.includes(flags[0]), "Unknown dataset split");
  check(legacy === undefined || ["development", "validation"].includes(legacy),
    "Unknown dataset split. Holdout needs --split holdout");
  const split = flags.length ? flags[0] : legacy;
  return { dataset, executable, output, splits: split ? [split] : ["development", "validation"] };
}

// Filter here, before any image is opened.
async function selectCases(dataset, splits) {
  const cases = JSON.parse(await readFile(path.join(dataset, "cases.json"), "utf8"));
  check(Array.isArray(cases) && cases.every(sample => sample && SPLITS.includes(sample.split) &&
    [sample.id, sample.name, sample.imageSha256].every(value => typeof value === "string" && value)),
    "The dataset manifest is invalid");
  check(new Set(cases.map(sample => sample.id)).size === cases.length, "The dataset manifest is invalid");
  const selected = cases.filter(sample => splits.includes(sample.split));
  check(selected.length, "The selected dataset is empty");
  return selected;
}

async function requireNewOutput(output) {
  try {
    await readFile(output);
  } catch (error) {
    if (error.code === "ENOENT") return;
    throw error;
  }
  throw new Rejected("Results already exist. Choose a new output path.");
}

async function readCards(cases, executable, output) {
  const { chromium } = createRequire(new URL("../web/package.json", import.meta.url))("playwright-core");
  const probe = createServer();
  await new Promise(resolve => probe.listen(0, "127.0.0.1", resolve));
  const port = probe.address().port;
  await new Promise(resolve => probe.close(resolve));
  const sandbox = await mkdtemp(path.join(tmpdir(), "dataview-ocr-benchmark-"));
  const child = spawn(path.resolve(executable), ["--debug-port", String(port)], {
    windowsHide: true, stdio: "ignore", env: { ...process.env, LOCALAPPDATA: sandbox },
  });
  // A launch failure surfaces through the startup deadline instead of a raw stack.
  child.on("error", () => {});
  let browser;
  try {
    const endpoint = "http://127.0.0.1:" + port;
    const deadline = Date.now() + 45_000;
    while (true) {
      try {
        if ((await fetch(endpoint + "/json/version")).ok) break;
      } catch { /* Wait for this test instance to finish starting. */ }
      assert.ok(child.exitCode === null && Date.now() < deadline, "Benchmark instance failed to start");
      await new Promise(resolve => setTimeout(resolve, 250));
    }
    browser = await chromium.connectOverCDP(endpoint);
    let page;
    while (!page && Date.now() < deadline) {
      page = browser.contexts().flatMap(context => context.pages())
        .find(candidate => candidate.url().includes("index.html"));
      if (!page) await new Promise(resolve => setTimeout(resolve, 250));
    }
    assert.ok(page, "The app did not load its UI");
    const origin = new URL(page.url()).origin;
    await page.context().route("**/*", route =>
      (route.request().url().startsWith(origin + "/") ? route.continue() : route.abort()).catch(() => {}));
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.waitForFunction(() => typeof window.__DATAVIEW_READ_CARD__ === "function");
    const results = [];
    for (const sample of cases) {
      const bytes = await readFile(sample.name);
      assert.equal(createHash("sha256").update(bytes).digest("hex"), sample.imageSha256,
        "The sample image changed after the answer manifest was prepared");
      const mime = sample.name.toLowerCase().endsWith(".png") ? "image/png" : "image/jpeg";
      const result = await page.evaluate(async ({ base64, mime }) => {
        const bytes = Uint8Array.from(atob(base64), letter => letter.charCodeAt(0));
        const started = performance.now();
        const scan = await window.__DATAVIEW_READ_CARD__(new File([bytes], "sample", { type: mime }), {});
        return { scan, ms: Math.round(performance.now() - started) };
      }, { base64: bytes.toString("base64"), mime });
      assert.deepEqual(errors, [], "OCR raised a browser error");
      results.push({ id: sample.id, ...result });
      await writeFile(output + ".tmp", JSON.stringify(results), "utf8");
      await rename(output + ".tmp", output);
    }
    return results;
  } finally {
    if (browser) await browser.close().catch(() => {});
    if (child.exitCode === null) {
      await new Promise(resolve => {
        const stop = spawn("taskkill", ["/PID", String(child.pid), "/T", "/F"], {
          windowsHide: true, stdio: "ignore",
        });
        stop.on("close", resolve);
        stop.on("error", resolve);
      });
    }
    if (path.dirname(sandbox) === tmpdir() && path.basename(sandbox).startsWith("dataview-ocr-benchmark-")) {
      await rm(sandbox, { recursive: true, force: true, maxRetries: 10, retryDelay: 250 });
    }
  }
}

try {
  const { dataset, executable, output, splits } = parseArguments(process.argv.slice(2));
  const cases = await selectCases(dataset, splits);
  await requireNewOutput(output);
  const results = await readCards(cases, executable, output);
  const total = results.reduce((sum, result) => sum + result.ms, 0);
  console.log("Completed " + results.length + "/" + cases.length + " samples (" + splits.join(", ") + ").");
  console.log("OCR time: total " + total + " ms, average " + Math.round(total / results.length) + " ms.");
  console.log("Accuracy is not measured here. Use ocr_benchmark report.");
} catch (error) {
  console.error(error instanceof Rejected ? "error: " + error.message
    : "error: Benchmark failed. Details are hidden to protect private data.");
  process.exitCode = 1;
}
