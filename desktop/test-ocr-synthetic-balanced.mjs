// Text-defined coverage for fresh-v3; no OCR scores are used to select words or splits.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import test, { before, after } from "node:test";

const generator = fileURLToPath(new URL("./generate-ocr-synthetic.mjs", import.meta.url));
const v2Source = fileURLToPath(new URL("./ocr-synthetic-corpus-fresh.mjs", import.meta.url));
const sha = bytes => createHash("sha256").update(bytes).digest("hex");
const json = file => JSON.parse(readFileSync(file, "utf8"));
const root = mkdtempSync(path.join(tmpdir(), "dataview-balanced-synthetic-test-"));
const seed = 20261130;
let first, repeat, changed, v2;

function generate(name, value, corpus = "fresh-v3") {
  const output = path.join(root, name);
  const result = spawnSync(process.execPath, [generator, output, "--seed", String(value), "--corpus", corpus],
    { encoding: "utf8", timeout: 120000, windowsHide: true });
  assert.ifError(result.error);
  assert.equal(result.status, 0, result.stderr);
  return { output, cases: json(path.join(output, "cases.json")), metadata: json(path.join(output, "dataset.json")),
    boxes: json(path.join(output, "boxes.json")) };
}

before(() => {
  first = generate("first", seed);
  repeat = generate("repeat", seed);
  changed = generate("changed", seed + 1);
  v2 = generate("v2", seed, "fresh-v2");
});

after(() => {
  assert.equal(path.dirname(root), tmpdir());
  assert.ok(path.basename(root).startsWith("dataview-balanced-synthetic-test-"));
  rmSync(root, { recursive: true, force: true });
});

test("fresh-v3 retains 20 whole templates and 120 distinctly named synthetic images", () => {
  assert.equal(first.cases.length, 120);
  assert.equal(new Set(first.cases.map(c => c.id)).size, 120);
  assert.equal(new Set(first.cases.map(c => c.templateId)).size, 20);
  const oldIds = new Set(v2.cases.map(c => c.id));
  for (const template of new Set(first.cases.map(c => c.templateId))) {
    const cases = first.cases.filter(c => c.templateId === template);
    assert.equal(cases.length, 6);
    assert.equal(new Set(cases.map(c => c.split)).size, 1);
  }
  for (const c of first.cases) {
    assert.ok(!oldIds.has(c.id));
    assert.equal(c.synthetic, true);
    assert.equal(c.origin, "invented");
    assert.equal(c.cardReviewed, true);
    assert.ok(!/^(?:นาย|นางสาว|นาง)\s/.test(c.cardExpected.name));
  }
});

test("each split covers tone marks and all required vowel/mark groups at both seeds", () => {
  const required = { upperVowel: /[\u0e31\u0e34-\u0e37\u0e47\u0e4d]/,
    lowerVowel: /[\u0e38-\u0e3a]/, saraAm: /\u0e33/, thanthakhat: /\u0e4c/ };
  for (const dataset of [first, changed]) {
    for (const [split, templates, tones] of [["development", 12, 6], ["validation", 4, 2], ["holdout", 4, 2]]) {
      const selected = dataset.cases.filter(c => c.split === split);
      const names = [...new Map(selected.map(c => [c.templateId, c.cardExpected.name.normalize("NFC")])).values()];
      assert.equal(selected.length, templates * 6);
      assert.equal(names.length, templates);
      assert.ok(names.filter(name => /[\u0e48-\u0e4b]/.test(name)).length >= tones, `${split}: tone coverage`);
      for (const [kind, pattern] of Object.entries(required)) {
        assert.ok(names.some(name => pattern.test(name)), `${split}: missing ${kind}`);
      }
    }
  }
});

test("same seed reproduces every image, reference and assignment", () => {
  const relative = d => d.cases.map(c => ({ ...c, name: path.relative(d.output, c.name) }));
  assert.deepEqual(relative(first), relative(repeat));
  assert.deepEqual(first.metadata, repeat.metadata);
  assert.deepEqual(first.boxes, repeat.boxes);
  for (let i = 0; i < first.cases.length; i++) {
    assert.equal(sha(readFileSync(first.cases[i].name)), sha(readFileSync(repeat.cases[i].name)));
  }
});

test("the v2 word definition and image conditions remain unchanged", () => {
  assert.equal(sha(readFileSync(v2Source).toString("utf8").replaceAll("\r\n", "\n")),
    "70fae8bd257c247e869ab462dfcd0dbd50a0b8a48d97aa2bbce8a2ffcdea075e");
  assert.equal(first.metadata.corpusId, "fresh-v3");
  assert.match(first.metadata.corpusSha256, /^[a-f0-9]{64}$/);
  assert.notEqual(first.metadata.corpusSha256, v2.metadata.corpusSha256);
  for (const key of ["layout", "variants", "fonts"]) assert.deepEqual(first.metadata[key], v2.metadata[key]);
});

test("fresh-v3 generation refuses to overwrite the prepared data", () => {
  const manifest = path.join(first.output, "cases.json");
  const before = readFileSync(manifest);
  const result = spawnSync(process.execPath, [generator, first.output, "--seed", String(seed + 2), "--corpus", "fresh-v3"],
    { encoding: "utf8", timeout: 120000, windowsHide: true });
  assert.notEqual(result.status, 0);
  assert.deepEqual(readFileSync(manifest), before);
});
