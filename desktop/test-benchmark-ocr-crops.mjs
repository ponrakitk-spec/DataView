// Step 1.6 acceptance tests: invented records and mocked OS/browser boundaries.
// Run with Node 24: node --test desktop/test-benchmark-ocr-crops.mjs
// No EXE, browser, image, PDF, private dataset or real OCR is opened.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import test from "node:test";

const runner = fileURLToPath(new URL("./benchmark-ocr-crops.mjs", import.meta.url));
const fakeDataset = "SYNTHETIC-DATASET-ONLY";
const fakeBoxes = "SYNTHETIC-BOXES-ONLY.json";
const fakeOutput = "SYNTHETIC-RESULTS-ONLY.json";
const cases = ["development", "validation", "holdout"].map((split, index) => ({
  id: `SYNTHETIC-PRIVATE-ID-${index}`,
  split,
  name: `SYNTHETIC-PRIVATE-PATH-${index}.png`,
  expected: { name: "SYNTHETIC-PRIVATE-NAME", address: "SYNTHETIC-PRIVATE-ADDRESS", taxId: "0000000000000" },
}));
const privateTokens = [...cases.flatMap(item => [item.id, item.name]),
  ...Object.values(cases[0].expected), fakeDataset, fakeBoxes, fakeOutput, "SYNTHETIC-PRIVATE-ERROR"];

// This preloader replaces only the runner's external boundaries. The real CLI,
// argument parsing, filtering, processing loop and console output still execute.
const loader = String.raw`
import * as fs from "node:fs/promises";
import * as childProcess from "node:child_process";
import * as http from "node:http";
import * as module from "node:module";
import { writeFileSync } from "node:fs";
import { createHash } from "node:crypto";
const config = JSON.parse(process.env.DATAVIEW_SYNTHETIC_TEST);
const state = { reads: [], launches: 0, results: null };
const bytes = Buffer.from("invented image bytes; deliberately not an image");
config.cases = config.cases.map(item => ({ ...item,
  imageSha256: createHash("sha256").update(bytes).digest("hex") }));
const annotations = config.boxes ?? config.cases.map(item => ({ id: item.id, reviewed: true,
  imageSha256: item.imageSha256, boxes: { name: [0,0,30,10], address: [0,10,30,20] } }));
const files = new Map();
const missing = () => Object.assign(new Error("SYNTHETIC-PRIVATE-ERROR"), { code: "ENOENT" });
const page = {
  url: () => "http://127.0.0.1/index.html",
  context: () => ({ route: async () => {} }),
  on: (event, callback) => {
    if (event === "pageerror" && config.failure === "pageerror") callback(new Error("SYNTHETIC-PRIVATE-ERROR"));
  },
  goto: async () => {},
  evaluate: async (_callback, argument) => {
    if (!argument?.field) return;
    if (config.failure === "evaluate") throw new Error("SYNTHETIC-PRIVATE-ERROR");
    return { value: "SYNTHETIC-PRIVATE-NAME", rawValue: "SYNTHETIC-PRIVATE-ERROR", confidence: 80 };
  },
};
const chromium = { launch: async () => {
  state.launches++;
  return { newPage: async () => page, close: async () => {} };
} };
const replacements = {
  "node:fs/promises": { ...fs,
    readFile: async filename => {
      filename = String(filename);
      if (filename.endsWith("cases.json")) return config.failure === "json" ? "SYNTHETIC-PRIVATE-ERROR invalid JSON" : JSON.stringify(config.cases);
      if (filename === config.boxFile) return JSON.stringify(annotations);
      if (filename === "web/src/lib/withholding-ocr.ts") return "// synthetic parser source";
      const item = config.cases.find(item => item.name === filename);
      if (item) {
        state.reads.push(item.id);
        if (config.failure === "read") throw missing();
        return bytes;
      }
      if (files.has(filename)) return files.get(filename);
      throw missing();
    },
    writeFile: async (filename, content) => { files.set(String(filename), content); },
    rename: async (from, to) => {
      files.set(String(to), files.get(String(from))); files.delete(String(from));
      if (String(to) === config.output) state.results = JSON.parse(files.get(String(to)));
    },
    mkdtemp: async () => "SYNTHETIC-SANDBOX-ONLY",
    rm: async () => {},
  },
  "node:child_process": { ...childProcess, spawn: () => {
    state.launches++; return { exitCode: 0, pid: 999999, on: () => {} };
  } },
  "node:http": { ...http, createServer: () => ({
    listen: (_port, _host, callback) => callback(), address: () => ({ port: 12345 }), close: callback => callback?.(),
  }) },
  "node:module": { ...module, createRequire: () => name => {
    if (name === "playwright-core") return { chromium };
    if (name === "typescript") return { ScriptTarget: { ES2022: 9 }, ModuleKind: { ES2022: 7 },
      transpileModule: () => ({ outputText: "// synthetic transpilation" }) };
    throw new Error("Unexpected dependency in synthetic test");
  } },
};
globalThis.fetch = async () => ({ ok: true });
globalThis.__dataviewSyntheticModules = replacements;
module.registerHooks({
  resolve(specifier, context, nextResolve) {
    if (Object.hasOwn(replacements, specifier)) return { url: "dataview-synthetic:" + specifier, shortCircuit: true };
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (!url.startsWith("dataview-synthetic:")) return nextLoad(url, context);
    const key = url.slice("dataview-synthetic:".length);
    const names = Object.keys(replacements[key]).filter(name => name !== "default" && /^[A-Za-z_$][\w$]*$/.test(name));
    const source = "const values = globalThis.__dataviewSyntheticModules[" + JSON.stringify(key) + "];\n" +
      names.map(name => "export const " + name + " = values." + name + ";").join("\n") + "\nexport default values;";
    return { format: "module", source, shortCircuit: true };
  },
});
process.on("exit", () => writeFileSync(config.trace, JSON.stringify(state)));
`;

function run(args = [], options = {}) {
  const folder = mkdtempSync(path.join(tmpdir(), "dataview-synthetic-runner-test-"));
  try {
    const preloader = path.join(folder, "mock-boundaries.mjs");
    const trace = path.join(folder, "trace.json");
    writeFileSync(preloader, loader);
    const config = { cases: options.cases ?? cases, failure: options.failure, boxes: options.boxes, boxFile: fakeBoxes, output: fakeOutput, trace };
    const result = spawnSync(process.execPath, ["--import", pathToFileURL(preloader).href, runner,
      fakeDataset, fakeBoxes, fakeOutput, ...args], {
      encoding: "utf8", timeout: 8000, env: { ...process.env, DATAVIEW_SYNTHETIC_TEST: JSON.stringify(config) },
    });
    assert.ifError(result.error);
    assert.equal(result.signal, null, "Runner must terminate normally");
    assert.ok(existsSync(trace), "Synthetic boundary setup failed: " + result.stderr);
    return { ...result, state: JSON.parse(readFileSync(trace, "utf8")) };
  } finally {
    // folder was created here beneath the system temporary directory.
    assert.equal(path.dirname(folder), tmpdir());
    assert.ok(path.basename(folder).startsWith("dataview-synthetic-runner-test-"));
    rmSync(folder, { recursive: true, force: true });
  }
}

function assertPrivateOutput(result) {
  for (const token of privateTokens) {
    assert.ok(!(result.stdout + result.stderr).includes(token), "Console output exposed synthetic per-record data");
  }
}

function assertSelection(result, indices) {
  assert.equal(result.status, 0, result.stderr);
  const wanted = indices.map(index => cases[index].id);
  assert.deepEqual(result.state.reads, wanted, "Only the selected images may be read");
  assert.deepEqual(result.state.results.map(item => item.id), wanted, "Only selected records may be saved");
  assertPrivateOutput(result);
}

function assertRejected(result) {
  assert.notEqual(result.status, 0, "Invalid selection must fail");
  assert.deepEqual(result.state.reads, [], "Reject invalid selection before reading any image");
  assert.equal(result.state.launches, 0, "Reject invalid selection before launching the browser");
  assert.equal(result.state.results, null);
  assertPrivateOutput(result);
}

test("default preserves development-only diagnostics, never holdout", () => {
  assertSelection(run(), [0]);
});
test("explicit --split development reads only development", () => {
  assertSelection(run(["--split", "development"]), [0]);
});
test("explicit --split validation reads only validation", () => {
  assertSelection(run(["--split", "validation"]), [1]);
});
test("holdout is read only with explicit --split holdout", () => {
  assertSelection(run(["--split", "holdout"]), [2]);
});
test("bare positional holdout cannot unlock the final exam", () => {
  assertRejected(run(["holdout"]));
});
test("unknown flag or split cannot fall back to all records", () => {
  for (const args of [["--splti", "holdout"], ["--split", "typo"], ["--split"]]) assertRejected(run(args));
});
test("conflicting split flags are rejected", () => {
  assertRejected(run(["--split", "development", "--split", "holdout"]));
});
test("a default selection containing only holdout fails before launch", () => {
  assertRejected(run([], { cases: [cases[2]] }));
});
test("unknown manifest split is rejected before launch", () => {
  assertRejected(run([], { cases: [{ ...cases[0], split: "typo" }] }));
});
test("success prints an aggregate summary and no per-record progress", () => {
  const result = run();
  assert.equal(result.status, 0, result.stderr);
  assertPrivateOutput(result);
  assert.ok(result.stdout.trim().length > 0, "Print a useful aggregate summary");
  assert.equal(result.stderr, "");
});
test("failure diagnostics never echo OCR text, image paths or raw errors", () => {
  for (const failure of ["read", "pageerror", "evaluate"]) {
    const result = run([], { failure });
    assert.notEqual(result.status, 0, "A failed run must not report success");
    assert.equal(result.state.launches, 1, "The simulated OCR failure must actually be reached");
    assert.deepEqual(result.state.reads, [cases[0].id]);
    assertPrivateOutput(result);
  }
});
test("malformed manifest fails without quoting its contents", () => {
  assertRejected(run([], { failure: "json" }));
});

for (const [label, boxes] of [
  ["missing annotations", []],
  ["duplicate annotations", [{id: cases[0].id}, {id: cases[0].id}]],
  ["unreviewed annotations", [{id: cases[0].id, reviewed: false}]],
  ["unknown annotation ID", [{id: "SYNTHETIC-UNKNOWN-ID"}]],
]) {
  test(label + " fail before launch or image reads", () => {
    assertRejected(run([], { boxes }));
  });
}
