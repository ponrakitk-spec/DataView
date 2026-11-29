// Read real cards through the packaged Windows app. Results contain private data.
// node desktop/benchmark-ocr.mjs DATASET EXE OUTPUT [development|validation]
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { createRequire } from "node:module";
import { mkdtemp, readFile, rename, writeFile, rm } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";

const { chromium } = createRequire(new URL("../web/package.json", import.meta.url))("playwright-core");
const [dataset, executable, output, split] = process.argv.slice(2);
assert.ok(dataset && executable && output, "Expected DATASET EXE OUTPUT [development|validation]");
assert.ok(!split || ["development", "validation"].includes(split), "Unknown dataset split");
const cases = JSON.parse(await readFile(path.join(dataset, "cases.json"), "utf8"))
  .filter(sample => !split || sample.split === split);
assert.ok(cases.length, "The selected dataset is empty");
try {
  await readFile(output);
  throw new Error("Results already exist. Choose a new output path.");
} catch (error) {
  if (error.code !== "ENOENT") throw error;
}
const probe = createServer();
await new Promise(resolve => probe.listen(0, "127.0.0.1", resolve));
const port = probe.address().port;
await new Promise(resolve => probe.close(resolve));
const sandbox = await mkdtemp(path.join(tmpdir(), "dataview-ocr-benchmark-"));
const child = spawn(path.resolve(executable), ["--debug-port", String(port)], {
  windowsHide: true, stdio: "ignore", env: { ...process.env, LOCALAPPDATA: sandbox },
});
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
    route.request().url().startsWith(origin + "/") ? route.continue() : route.abort());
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
    console.log(sample.id + " completed in " + result.ms + " ms");
  }
  console.log("Completed " + results.length + " local samples.");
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
