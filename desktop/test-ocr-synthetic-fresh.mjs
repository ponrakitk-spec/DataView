// Fresh invented vocabulary only; no personal data and no OCR/model calls.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import test, { before, after } from "node:test";

const generator = fileURLToPath(new URL("./generate-ocr-synthetic.mjs", import.meta.url));
const seed = 20261130;
const folder = mkdtempSync(path.join(tmpdir(), "dataview-fresh-synthetic-test-"));
const sha = bytes => createHash("sha256").update(bytes).digest("hex");
const json = filename => JSON.parse(readFileSync(filename, "utf8"));
const canonical = text => text.normalize("NFKC").replace(/\s+/g, "");
const conditions = ["clear", "small", "skew", "faint", "blur", "compressed"];
let fresh, repeat, legacy, changedSeed;

function generate(output, value, corpus) {
  return spawnSync(process.execPath, [generator, output, "--seed", String(value), ...(corpus ? ["--corpus", corpus] : [])],
    { encoding: "utf8", timeout: 120000, windowsHide: true });
}

function make(name, value, corpus) {
  const output = path.join(folder, name);
  const result = generate(output, value, corpus);
  assert.ifError(result.error);
  assert.equal(result.status, 0, result.stderr);
  return { output, cases: json(path.join(output, "cases.json")), boxes: json(path.join(output, "boxes.json")),
    metadata: json(path.join(output, "dataset.json")) };
}

before(() => {
  fresh = make("fresh", seed, "fresh-v2");
  repeat = make("repeat", seed, "fresh-v2");
  legacy = make("legacy", seed);
  changedSeed = make("changed-seed", seed + 1, "fresh-v2");
});

after(() => {
  assert.equal(path.dirname(folder), tmpdir());
  assert.ok(path.basename(folder).startsWith("dataview-fresh-synthetic-test-"));
  rmSync(folder, { recursive: true, force: true });
});

test("fresh corpus has 20 whole templates, six conditions each, split 12/4/4", () => {
  assert.equal(fresh.cases.length, 120);
  assert.equal(new Set(fresh.cases.map(c => c.id)).size, 120);
  const templates = new Set(fresh.cases.map(c => c.templateId));
  assert.equal(templates.size, 20);
  for (const template of templates) {
    const cases = fresh.cases.filter(c => c.templateId === template);
    assert.deepEqual(cases.map(c => c.variant).sort(), [...conditions].sort());
    assert.equal(new Set(cases.map(c => c.split)).size, 1);
  }
  for (const [split, count] of [["development", 72], ["validation", 24], ["holdout", 24]]) {
    assert.equal(fresh.cases.filter(c => c.split === split).length, count);
  }
});

test("fresh given names and surnames do not reuse legacy image vocabulary", () => {
  const old = legacy.cases.map(c => c.cardExpected.name.split(/\s+/));
  const oldGiven = new Set(old.map(parts => canonical(parts[0])));
  const oldFamily = new Set(old.map(parts => canonical(parts.slice(1).join(" "))));
  for (const item of fresh.cases) {
    const [given, ...family] = item.cardExpected.name.split(/\s+/);
    assert.ok(!oldGiven.has(canonical(given)), "Use a new given-name word, not just a new pair");
    assert.ok(!oldFamily.has(canonical(family.join(" "))), "Use a new surname word");
    assert.ok(family.length);
  }
  assert.equal(new Set(fresh.cases.map(c => c.cardExpected.name.split(/\s+/)[0])).size, 20);
});

test("addresses use new road words and IDs cannot collide with the legacy corpus", () => {
  const road = item => item.cardExpected.address.match(/ถนน[ก-๙]+/)?.[0];
  const oldRoads = new Set(legacy.cases.map(road));
  const oldAddresses = new Set(legacy.cases.map(c => canonical(c.cardExpected.address)));
  const oldIds = new Set(legacy.cases.map(c => c.id));
  const oldTemplates = new Set(legacy.cases.map(c => c.templateId));
  for (const item of fresh.cases) {
    assert.ok(road(item) && !oldRoads.has(road(item)));
    assert.ok(!oldAddresses.has(canonical(item.cardExpected.address)));
    assert.ok(!oldIds.has(item.id));
    assert.ok(!oldTemplates.has(item.templateId));
  }
});

test("fresh corpus is repeatable with the same seed, renderer and font", () => {
  const relativeCases = dataset => dataset.cases.map(c => ({ ...c, name: path.relative(dataset.output, c.name) }));
  assert.deepEqual(relativeCases(fresh), relativeCases(repeat));
  assert.deepEqual(fresh.boxes, repeat.boxes);
  assert.deepEqual(fresh.metadata, repeat.metadata);
  for (let index = 0; index < fresh.cases.length; index++) {
    assert.equal(sha(readFileSync(fresh.cases[index].name)), sha(readFileSync(repeat.cases[index].name)));
  }
});

test("seed changes assignments but not the declared fresh vocabulary", () => {
  const words = dataset => [...new Set(dataset.cases.map(c => c.cardExpected.name))].sort();
  const assignments = dataset => Object.fromEntries(dataset.cases.map(c => [c.templateId, c.split]));
  assert.deepEqual(words(fresh), words(changedSeed));
  assert.notDeepEqual(assignments(fresh), assignments(changedSeed));
});

test("metadata identifies the fresh corpus and preserves invented-data rules", () => {
  assert.equal(fresh.metadata.corpusId, "fresh-v2");
  assert.match(fresh.metadata.corpusSha256, /^[a-f0-9]{64}$/);
  assert.equal(fresh.metadata.synthetic, true);
  assert.equal(fresh.metadata.watermark, "ข้อมูลทดสอบ");
  assert.equal(fresh.metadata.seed, seed);
  assert.deepEqual(fresh.metadata.layout, legacy.metadata.layout);
  assert.deepEqual(fresh.metadata.variants, legacy.metadata.variants);
  assert.deepEqual(fresh.metadata.fonts, legacy.metadata.fonts);
  for (const item of fresh.cases) {
    assert.equal(item.synthetic, true);
    assert.equal(item.origin, "invented");
    assert.equal(item.cardReviewed, true);
    assert.match(item.cardExpected.taxId, /^0\d{12}$/);
    assert.ok(!/^(?:นาย|นางสาว|นาง)\s/.test(item.cardExpected.name));
    assert.equal(sha(readFileSync(item.name)), item.imageSha256);
  }
});

test("all fresh reference boxes are tied to an image and stay within it", () => {
  assert.equal(fresh.boxes.length, 120);
  for (const reference of fresh.boxes) {
    const item = fresh.cases.find(c => c.id === reference.id);
    assert.ok(item);
    assert.equal(reference.reviewed, true);
    assert.equal(reference.imageSha256, item.imageSha256);
    for (const field of ["name", "address"]) {
      const [left, top, right, bottom] = reference.boxes[field];
      assert.ok(left >= 0 && top >= 0 && right > left && bottom > top && right <= item.width && bottom <= item.height);
    }
  }
});

test("an unknown corpus is rejected without creating output", () => {
  const output = path.join(folder, "unknown");
  const result = generate(output, seed, "does-not-exist");
  assert.ifError(result.error);
  assert.notEqual(result.status, 0);
  assert.equal(existsSync(output), false);
});

test("the fresh generator cannot overwrite an existing dataset", () => {
  const file = path.join(fresh.output, "cases.json");
  const before = readFileSync(file);
  const result = generate(fresh.output, seed + 2, "fresh-v2");
  assert.ifError(result.error);
  assert.notEqual(result.status, 0);
  assert.deepEqual(readFileSync(file), before);
});
