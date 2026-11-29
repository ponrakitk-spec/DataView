// Reject unsafe comparison plans before image/browser access. All boundaries are mocked.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import test from "node:test";

const runner = fileURLToPath(new URL("./ocr-engine-tesseract.mjs", import.meta.url));
const repository = fileURLToPath(new URL("../", import.meta.url));
const preloader = String.raw`
import * as fs from "node:fs/promises";
import * as http from "node:http";
import * as module from "node:module";
import { writeFileSync } from "node:fs";
const config = JSON.parse(process.env.DATAVIEW_GUARD_TEST);
const state = { imageReads: 0, browserLaunches: 0, directoriesCreated: 0, outputsWritten: 0 };
const page = { context: () => ({ route: async () => {} }), goto: async () => {},
  evaluate: async (_callback, argument) => argument?.rectangle ? config.imageBase64 : argument?.field ? "invented" : 0 };
const replacements = {
  "node:fs/promises": { ...fs,
    readFile: async filename => {
      if (String(filename).endsWith("plan.json")) return config.planText ?? JSON.stringify(config.plan);
      if (String(filename).includes("SYNTHETIC-PRIVATE-PATH")) {
        state.imageReads++;
        if (config.imageBase64) return Buffer.from(config.imageBase64, "base64");
      }
      if (config.imageBase64 && String(filename).includes("crops")) return Buffer.from(config.imageBase64, "base64");
      throw new Error("Synthetic input is unavailable");
    },
    mkdir: async () => { state.directoriesCreated++; },
    writeFile: async (filename, content) => {
      state.outputsWritten++;
      if (String(filename).endsWith("output.json")) state.succeededRows = JSON.parse(content).rows.length;
    },
  },
  "node:http": { ...http, createServer: () => ({
    listen: (_port, _host, callback) => callback(), address: () => ({ port: 12345 }), close: () => {},
  }) },
  "node:module": { ...module, createRequire: () => name => {
    if (name !== "playwright-core") throw new Error("Unexpected synthetic dependency");
    return { chromium: { launch: async () => {
      state.browserLaunches++;
      return { newPage: async () => page, close: async () => {}, version: () => "synthetic" };
    } } };
  } },
};
globalThis.__comparisonGuardModules = replacements;
module.registerHooks({
  resolve(specifier, context, next) {
    return Object.hasOwn(replacements, specifier)
      ? { url: "comparison-guard:" + specifier, shortCircuit: true } : next(specifier, context);
  },
  load(url, context, next) {
    if (!url.startsWith("comparison-guard:")) return next(url, context);
    const key = url.slice("comparison-guard:".length);
    const names = Object.keys(replacements[key]).filter(name => name !== "default" && /^[A-Za-z_$][\w$]*$/.test(name));
    return { format: "module", shortCircuit: true, source:
      "const values=globalThis.__comparisonGuardModules[" + JSON.stringify(key) + "];\n" +
      names.map(name => "export const " + name + "=values." + name + ";").join("\n") + "\nexport default values;" };
  },
});
process.on("exit", () => writeFileSync(config.trace, JSON.stringify(state)));
`;

for (const [label, plan] of [
  ["unmarked records", [{ id: "SYNTHETIC-PRIVATE-ID", image: "SYNTHETIC-PRIVATE-PATH.png", imageSha256: "00", boxes: {} }]],
  ["holdout records", [{ id: "SYNTHETIC-PRIVATE-ID", image: "SYNTHETIC-PRIVATE-PATH.png", split: "holdout", synthetic: false }]],
  ["empty plan", []],
]) {
  test(`Tesseract comparison rejects ${label} before side effects`, () => {
    const folder = mkdtempSync(path.join(tmpdir(), "dataview-guard-test-"));
    try {
      const loader = path.join(folder, "mock.mjs");
      const trace = path.join(folder, "trace.json");
      writeFileSync(loader, preloader);
      const result = spawnSync(process.execPath, ["--import", pathToFileURL(loader).href, runner, folder, path.join(folder, "output.json")], {
        encoding: "utf8", timeout: 8000,
        env: { ...process.env, DATAVIEW_GUARD_TEST: JSON.stringify({ plan, trace }) },
      });
      assert.ifError(result.error);
      assert.notEqual(result.status, 0, "Invalid plans must fail");
      const state = JSON.parse(readFileSync(trace, "utf8"));
      assert.deepEqual(state, { imageReads: 0, browserLaunches: 0, directoriesCreated: 0, outputsWritten: 0 });
      assert.equal(result.stdout, "", "Never print success for a rejected plan");
      assert.ok(!(result.stdout + result.stderr).includes("SYNTHETIC-PRIVATE-ID"));
      assert.ok(!(result.stdout + result.stderr).includes("SYNTHETIC-PRIVATE-PATH"));
    } finally {
      assert.equal(path.dirname(folder), tmpdir());
      assert.ok(path.basename(folder).startsWith("dataview-guard-test-"));
      rmSync(folder, { recursive: true, force: true });
    }
  });
}

test("a generated development plan passes the real Python verifier and reaches the mocked reader", () => {
  const folder = mkdtempSync(path.join(tmpdir(), "dataview-guard-test-"));
  try {
    const dataset = path.join(folder, "dataset");
    const work = path.join(folder, "work");
    mkdirSync(dataset);
    const imageBase64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j0X8AAAAASUVORK5CYII=";
    const bytes = Buffer.from(imageBase64, "base64");
    const fingerprint = createHash("sha256").update(bytes).digest("hex");
    const source = path.join(dataset, "SYNTHETIC-PRIVATE-PATH.png");
    const id = "SYNTHETIC-PRIVATE-ID";
    writeFileSync(source, bytes);
    const item = { id, split: "development", synthetic: true, origin: "invented", cardReviewed: true,
      name: source, imageSha256: fingerprint, width: 1, height: 1,
      cardExpected: { name: "สมมติ ทดสอบ", address: "99 ถนนสมมติ", taxId: "0000000000000" } };
    for (const [filename, content] of [
      ["dataset.json", { synthetic: true }], ["cases.json", [item]],
      ["boxes.json", [{ id, reviewed: true, imageSha256: fingerprint, boxes: { name: [0,0,1,1], address: [0,0,1,1] } }]],
    ]) writeFileSync(path.join(dataset, filename), JSON.stringify(content));
    const planned = spawnSync(path.join(repository, ".venv-desktop", "Scripts", "python.exe"),
      ["-B", "-X", "utf8", "-m", "desktop.ocr_engine_compare", "plan", dataset, work],
      { cwd: repository, encoding: "utf8", timeout: 8000, windowsHide: true });
    assert.ifError(planned.error);
    assert.equal(planned.status, 0, planned.stderr);
    const loader = path.join(folder, "mock.mjs");
    const trace = path.join(folder, "trace.json");
    writeFileSync(loader, preloader);
    const planText = readFileSync(path.join(work, "plan.json"), "utf8");
    const result = spawnSync(process.execPath, ["--import", pathToFileURL(loader).href, runner, work, path.join(folder, "output.json")], {
      cwd: repository, encoding: "utf8", timeout: 8000, windowsHide: true,
      env: { ...process.env, DATAVIEW_GUARD_TEST: JSON.stringify({ planText, imageBase64, trace }) },
    });
    assert.ifError(result.error);
    assert.equal(result.status, 0, result.stderr);
    const state = JSON.parse(readFileSync(trace, "utf8"));
    assert.equal(state.imageReads, 1);
    assert.equal(state.browserLaunches, 1);
    assert.equal(state.succeededRows, 1);
    assert.ok(state.outputsWritten >= 4, "Write two crops, their ledger and a result");
    assert.ok(!result.stdout.includes(id) && !result.stderr.includes(source));
  } finally {
    assert.equal(path.dirname(folder), tmpdir());
    assert.ok(path.basename(folder).startsWith("dataview-guard-test-"));
    rmSync(folder, { recursive: true, force: true });
  }
});
