// Reject unsafe comparison plans before image/browser access. All boundaries are mocked.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import test from "node:test";

const runner = fileURLToPath(new URL("./ocr-engine-tesseract.mjs", import.meta.url));
const preloader = String.raw`
import * as fs from "node:fs/promises";
import * as http from "node:http";
import * as module from "node:module";
import { writeFileSync } from "node:fs";
const config = JSON.parse(process.env.DATAVIEW_GUARD_TEST);
const state = { imageReads: 0, browserLaunches: 0, directoriesCreated: 0, outputsWritten: 0 };
const page = { context: () => ({ route: async () => {} }), goto: async () => {}, evaluate: async () => {} };
const replacements = {
  "node:fs/promises": { ...fs,
    readFile: async filename => {
      if (String(filename).endsWith("plan.json")) return JSON.stringify(config.plan);
      if (String(filename).includes("SYNTHETIC-PRIVATE-PATH")) state.imageReads++;
      throw new Error("Synthetic input is unavailable");
    },
    mkdir: async () => { state.directoriesCreated++; },
    writeFile: async () => { state.outputsWritten++; },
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
