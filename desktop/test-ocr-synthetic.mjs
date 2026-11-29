// Step 2 contract: generated, invented data only; never use private card datasets.
// Node 24: node --test desktop/test-ocr-synthetic.mjs
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, realpathSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import test, { after } from "node:test";

const generator = fileURLToPath(new URL("./generate-ocr-synthetic.mjs", import.meta.url));
const seed = 20261129;
const variants = ["clear", "small", "skew", "faint", "blur", "compressed"];
const categories = ["title", "tone", "noise", "multiline_address", "abbreviation", "thai_digits", "stop_date", "rejection"];
const folder = mkdtempSync(path.join(tmpdir(), "dataview-generated-synthetic-test-"));
const outputs = ["first", "repeat", "new-seed"].map(name => path.join(folder, name));
let loaded;
const sha = bytes => createHash("sha256").update(bytes).digest("hex");
const json = filename => JSON.parse(readFileSync(filename, "utf8"));

function generate(output, value) {
  return spawnSync(process.execPath, [generator, output, "--seed", String(value)], {
    encoding: "utf8", timeout: 120000, windowsHide: true,
  });
}

function datasets() {
  if (loaded) return loaded;
  assert.ok(existsSync(generator), "Builder must implement the synthetic generator first");
  loaded = outputs.map((output, index) => {
    const result = generate(output, seed + (index === 2 ? 1 : 0));
    assert.ifError(result.error);
    assert.equal(result.status, 0, result.stderr);
    return { output, cases: json(path.join(output, "cases.json")),
      boxes: json(path.join(output, "boxes.json")),
      text: json(path.join(output, "text-cases.json")),
      metadata: json(path.join(output, "dataset.json")) };
  });
  return loaded;
}

function imageFile(dataset, item) {
  assert.ok(path.isAbsolute(item.name), "Existing benchmark runners require an absolute image path");
  const resolved = realpathSync(item.name);
  const relative = path.relative(realpathSync(dataset.output), resolved);
  assert.ok(relative && !relative.startsWith("..") && !path.isAbsolute(relative), "Every image must stay in the generated output");
  assert.ok(statSync(resolved).isFile());
  return resolved;
}

function normalizedCases(dataset) {
  return dataset.cases.map(item => ({ ...item, name: path.relative(dataset.output, item.name) }));
}

function assignment(dataset) {
  return Object.fromEntries(dataset.cases.map(item => [item.templateId, item.split]));
}

after(() => {
  assert.equal(path.dirname(folder), tmpdir());
  assert.ok(path.basename(folder).startsWith("dataview-generated-synthetic-test-"));
  rmSync(folder, { recursive: true, force: true });
});

test("generator makes exactly 120 uniquely identified images", () => {
  const [dataset] = datasets();
  assert.equal(dataset.cases.length, 120);
  assert.equal(new Set(dataset.cases.map(item => item.id)).size, 120);
  assert.equal(new Set(dataset.cases.map(item => imageFile(dataset, item))).size, 120);
});

test("each of 20 templates has all six required conditions", () => {
  const [dataset] = datasets();
  const templates = new Set(dataset.cases.map(item => item.templateId));
  assert.equal(templates.size, 20);
  for (const template of templates) {
    assert.deepEqual(dataset.cases.filter(item => item.templateId === template).map(item => item.variant).sort(), [...variants].sort());
  }
});

test("splits contain 12/4/4 whole templates and no template crosses splits", () => {
  const [dataset] = datasets();
  for (const [split, total] of [["development", 12], ["validation", 4], ["holdout", 4]]) {
    const selected = dataset.cases.filter(item => item.split === split);
    assert.equal(selected.length, total * 6);
    assert.equal(new Set(selected.map(item => item.templateId)).size, total);
  }
  for (const template of new Set(dataset.cases.map(item => item.templateId))) {
    assert.equal(new Set(dataset.cases.filter(item => item.templateId === template).map(item => item.split)).size, 1);
  }
});

test("same seed and environment reproduce assignments, references and image bytes", () => {
  const [first, repeat] = datasets();
  assert.deepEqual(normalizedCases(first), normalizedCases(repeat));
  assert.deepEqual(first.boxes, repeat.boxes);
  assert.deepEqual(first.text, repeat.text);
  for (let index = 0; index < first.cases.length; index++) {
    assert.equal(sha(readFileSync(imageFile(first, first.cases[index]))), sha(readFileSync(imageFile(repeat, repeat.cases[index]))));
  }
});

test("seed controls the template split assignment", () => {
  const [first, , changed] = datasets();
  assert.notDeepEqual(assignment(first), assignment(changed));
});

test("image hashes and PNG/JPEG file signatures agree with the manifest", () => {
  const [dataset] = datasets();
  for (const item of dataset.cases) {
    const bytes = readFileSync(imageFile(dataset, item));
    assert.equal(sha(bytes), item.imageSha256);
    assert.ok(Number.isInteger(item.width) && item.width > 0 && Number.isInteger(item.height) && item.height > 0);
    assert.ok(bytes.subarray(0, 8).equals(Buffer.from([137,80,78,71,13,10,26,10])) || bytes.subarray(0, 2).equals(Buffer.from([255,216])));
  }
});

test("degradations change the image and compressed variants use JPEG", () => {
  const [dataset] = datasets();
  for (const template of new Set(dataset.cases.map(item => item.templateId))) {
    const images = dataset.cases.filter(item => item.templateId === template);
    assert.equal(new Set(images.map(item => item.imageSha256)).size, 6);
    const clear = images.find(item => item.variant === "clear");
    const small = images.find(item => item.variant === "small");
    assert.ok(small.width < clear.width && small.height < clear.height);
    const compressed = images.find(item => item.variant === "compressed");
    assert.ok(readFileSync(imageFile(dataset, compressed)).subarray(0, 2).equals(Buffer.from([255,216])));
  }
});

test("references are reviewed synthetic text with dummy rather than real IDs", () => {
  const [dataset] = datasets();
  for (const item of dataset.cases) {
    assert.equal(item.synthetic, true);
    assert.equal(item.cardReviewed, true);
    assert.equal(item.origin, "invented");
    for (const field of ["name", "address", "taxId"]) assert.ok(typeof item.cardExpected[field] === "string" && item.cardExpected[field].trim());
    assert.match(item.cardExpected.taxId, /^0\d{12}$/);
    assert.match(item.cardExpected.name, /สมมติ|ทดสอบ|สังเคราะห์/);
    assert.match(item.cardExpected.address, /สมมติ|ทดสอบ|สังเคราะห์|ตัวอย่าง/);
  }
});

test("metadata pins seed, renderer and font for repeatability and labels test data", () => {
  const [dataset] = datasets();
  assert.equal(dataset.metadata.seed, seed);
  assert.equal(dataset.metadata.synthetic, true);
  assert.equal(dataset.metadata.watermark, "ข้อมูลทดสอบ");
  assert.ok(typeof dataset.metadata.renderer === "string" && dataset.metadata.renderer.length > 0);
  assert.match(dataset.metadata.fontSha256, /^[a-f0-9]{64}$/);
});

test("generated name/address boxes cover exactly the generated images and stay within bounds", () => {
  const [dataset] = datasets();
  assert.equal(dataset.boxes.length, 120);
  assert.equal(new Set(dataset.boxes.map(item => item.id)).size, 120);
  for (const box of dataset.boxes) {
    const item = dataset.cases.find(item => item.id === box.id);
    assert.ok(item);
    assert.equal(box.reviewed, true);
    assert.equal(box.imageSha256, item.imageSha256);
    for (const field of ["name", "address"]) {
      const rectangle = box.boxes[field];
      assert.equal(rectangle.length, 4);
      assert.ok(rectangle.every(Number.isFinite));
      const [left, top, right, bottom] = rectangle;
      assert.ok(left >= 0 && top >= 0 && right > left && bottom > top && right <= item.width && bottom <= item.height);
    }
  }
});

test("48 text fixtures cover all eight categories including warned negative cases", () => {
  const [dataset] = datasets();
  assert.equal(dataset.text.length, 48);
  assert.equal(new Set(dataset.text.map(item => item.id)).size, 48);
  for (const category of categories) assert.equal(dataset.text.filter(item => item.category === category).length, 6);
  for (const item of dataset.text) {
    assert.equal(item.synthetic, true);
    assert.equal(item.origin, "invented");
    assert.ok(["name", "address", "taxId"].includes(item.field));
    assert.equal(typeof item.input, "string");
    assert.equal(typeof item.expected.value, "string");
    assert.equal(typeof item.expected.review, "boolean");
    if (item.category === "rejection") assert.equal(item.expected.review, true);
  }
  assert.ok(dataset.text.filter(item => item.category === "rejection" && item.expected.value === "").length >= 2);
});

test("existing output cannot be overwritten by another generation", () => {
  const [dataset] = datasets();
  const filename = path.join(dataset.output, "cases.json");
  const before = readFileSync(filename);
  const result = generate(dataset.output, seed + 2);
  assert.ifError(result.error);
  assert.notEqual(result.status, 0);
  assert.deepEqual(readFileSync(filename), before);
  assert.equal(sha(readFileSync(imageFile(dataset, dataset.cases[0]))), dataset.cases[0].imageSha256);
});
