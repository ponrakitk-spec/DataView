// crop-only-v1 acceptance: invented geometry only, no images, OCR or saved answers.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import test from "node:test";

const require = createRequire(new URL("../web/package.json", import.meta.url));
const ts = require("typescript");
const source = await readFile(new URL("./src/card-crop.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 },
}).outputText;
const { planCardCrop } = await import("data:text/javascript;base64," + Buffer.from(compiled).toString("base64"));
const size = (width, height) => ({ width, height });
const box = (x, y, width, height) => ({ x, y, width, height });
const point = (x, y) => ({ x, y });
const input = (changes = {}) => ({ image: size(2000, 1200), preview: size(1000, 600),
  region: box(103, 97, 405, 255), corners: null, ...changes });
const outer = [point(53, 83), point(855, 83), point(855, 577), point(53, 577)];
const inner = [point(500, 350), point(100, 100), point(500, 100), point(100, 350)];
const near = (actual, expected, label = "coordinate") => {
  assert.ok(Number.isFinite(actual) && Math.abs(actual - expected) <= 1e-8, `${label}: ${actual} != ${expected}`);
};
function nearBox(actual, expected) {
  for (const key of ["x", "y", "width", "height"]) near(actual[key], expected[key], key);
}
function expectCrop(actual, reason, previewBounds, sourceBounds, canvas) {
  assert.equal(actual.kind, "crop");
  assert.equal(actual.reason, reason);
  assert.deepEqual(actual.previewBounds, previewBounds);
  nearBox(actual.sourceBounds, sourceBounds);
  assert.deepEqual(actual.canvas, canvas);
  return actual;
}
function contains(bounds, p) {
  assert.ok(p.x >= bounds.x - 1e-8 && p.y >= bounds.y - 1e-8);
  assert.ok(p.x <= bounds.x + bounds.width + 1e-8 && p.y <= bounds.y + bounds.height + 1e-8);
}
function freeze(value) {
  if (value && typeof value === "object") {
    Object.values(value).forEach(freeze);
    Object.freeze(value);
  }
  return value;
}
function* permutations(values) {
  if (!values.length) { yield []; return; }
  for (let i = 0; i < values.length; i++) {
    for (const tail of permutations(values.filter((_, j) => j !== i))) yield [values[i], ...tail];
  }
}

test("the geometry helper has no imports or re-exports requiring another module", () => {
  const parsed = ts.createSourceFile("card-crop.ts", source, ts.ScriptTarget.Latest, true);
  assert.equal(parsed.statements.some(node => ts.isImportDeclaration(node) || ts.isImportEqualsDeclaration(node)
    || (ts.isExportDeclaration(node) && node.moduleSpecifier)), false);
  assert.equal(typeof planCardCrop, "function");
});

test("corners outside the old crop enlarge it without enabling rectification", () => {
  const actual = expectCrop(planCardCrop(input({ corners: outer })), "corners-union",
    box(0, 33, 936, 567), box(0, 66, 1872, 1134), size(1200, 727));
  assert.equal(actual.rectifyCorners, null);
  outer.forEach(p => contains(actual.previewBounds, p));
});

test("without corners the landscape fallback keeps the complete image", () => {
  const actual = expectCrop(planCardCrop(input()), "full-no-corners",
    box(0, 0, 1000, 600), box(0, 0, 2000, 1200), size(1200, 720));
  assert.equal(actual.rectifyCorners, null);
});

test("corners touching image boundaries stay inside the crop but do not newly rectify", () => {
  const actual = expectCrop(planCardCrop(input({ region: box(3, 5, 405, 255),
    corners: [point(0, 0), point(803, 0), point(803, 501), point(0, 501)] })), "corners-union",
  box(0, 0, 884, 552), box(0, 0, 1768, 1104), size(1200, 749));
  assert.equal(actual.rectifyCorners, null);
});

test("source coordinates scale independently on the two axes", () => {
  const actual = expectCrop(planCardCrop(input({ image: size(3000, 1000), corners: outer })), "corners-union",
    box(0, 33, 936, 567), box(0, 55, 2808, 945), size(1200, 727));
  assert.equal(actual.rectifyCorners, null);
  expectCrop(planCardCrop(input({ image: size(3000, 1000) })), "full-no-corners",
    box(0, 0, 1000, 600), box(0, 0, 3000, 1000), size(1200, 720));
});

test("portrait fallback preserves portrait orientation and the complete source", () => {
  const actual = expectCrop(planCardCrop(input({ preview: size(510, 850), image: size(1200, 2000),
    region: box(101, 103, 255, 405) })), "full-no-corners",
  box(0, 0, 510, 850), box(0, 0, 1200, 2000), size(720, 1200));
  assert.equal(actual.rectifyCorners, null);
});

test("orientation mismatch retains the old crop instead of using the full portrait photo", () => {
  const actual = expectCrop(planCardCrop(input({ preview: size(510, 850), image: size(1200, 2000),
    region: box(51, 303, 405, 255) })), "legacy-orientation-mismatch",
  box(10, 277, 487, 307), box(1200 / 51, 110800 / 170, 194800 / 170, 122800 / 170), size(1200, 756));
  assert.equal(actual.rectifyCorners, null);
});

test("partially off-image regions clamp to a positive old crop on mismatch", () => {
  const actual = expectCrop(planCardCrop(input({ preview: size(510, 850), image: size(1200, 2000),
    region: box(-50, -40, 205, 125) })), "legacy-orientation-mismatch",
  box(0, 0, 176, 98), box(0, 0, 70400 / 170, 39200 / 170), size(1200, 668));
  assert.equal(actual.rectifyCorners, null);
});

test("the absent-region result is explicit and does not invent a crop", () => {
  assert.deepEqual(planCardCrop(input({ region: null, corners: outer })), { kind: "none", reason: "no-region" });
});

test("invalid image or preview dimensions are rejected before the region", () => {
  for (const target of ["image", "preview"]) {
    for (const axis of ["width", "height"]) {
      for (const value of [0, -1, 10.5, NaN, Infinity, -Infinity]) {
        const given = input({ region: null });
        given[target][axis] = value;
        assert.deepEqual(planCardCrop(given), { kind: "none", reason: "invalid-size" });
      }
    }
  }
});

test("invalid and zero-overlap regions are rejected rather than treated as missing corners", () => {
  const invalid = [box(0, 0, 0, 60), box(0, 0, 60, -1), box(NaN, 0, 60, 60),
    box(0, Infinity, 60, 60), box(0, 0, Infinity, 60), box(0, 0, 60, NaN),
    box(2000, 2000, 100, 60), box(-100, 100, 100, 60), box(10, -60, 100, 60),
    box(1000, 0, 1, 1), box(0, 600, 1, 1)];
  for (const region of invalid) {
    assert.deepEqual(planCardCrop(input({ region, corners: outer })), { kind: "none", reason: "invalid-region" });
  }
});

test("invalid corner sets take the full-image fallback and cannot enable rectification", () => {
  const invalid = [[], inner.slice(0, 3), [...inner, point(200, 200)],
    [point(NaN, 100), ...inner.slice(1)], [point(100, Infinity), ...inner.slice(1)],
    [point(100, 100), point(100, 100), point(500, 350), point(100, 350)],
    [point(100, 100), point(300, 100), point(500, 100), point(300, 350)],
    [point(100, 100), point(500, 100), point(300, 200), point(300, 400)],
    [point(-1, 100), ...inner.slice(1)], [point(1001, 100), ...inner.slice(1)],
    [point(100, 601), ...inner.slice(1)]];
  for (const corners of invalid) {
    const actual = expectCrop(planCardCrop(input({ corners })), "full-invalid-corners",
      box(0, 0, 1000, 600), box(0, 0, 2000, 1200), size(1200, 720));
    assert.equal(actual.rectifyCorners, null);
  }
});

test("invalid corners still respect the orientation-mismatch exception", () => {
  const actual = expectCrop(planCardCrop(input({ preview: size(510, 850), image: size(1200, 2000),
    region: box(51, 303, 405, 255), corners: [point(0, 0)] })), "legacy-orientation-mismatch",
  box(10, 277, 487, 307), box(1200 / 51, 110800 / 170, 194800 / 170, 122800 / 170), size(1200, 756));
  assert.equal(actual.rectifyCorners, null);
});

test("legacy rectification retains old bounds, scales and input corner order", () => {
  const actual = expectCrop(planCardCrop(input({ corners: inner })), "legacy-rectify",
    box(62, 71, 487, 307), box(124, 142, 974, 614), size(1200, 756));
  assert.equal(actual.rectifyCorners.length, 4);
  const expected = [point(525600 / 487, 210924 / 307), point(45600 / 487, 21924 / 307),
    point(525600 / 487, 21924 / 307), point(45600 / 487, 210924 / 307)];
  actual.rectifyCorners.forEach((p, i) => { near(p.x, expected[i].x); near(p.y, expected[i].y); });
});

test("corner validation never changes the order supplied to the existing rectifier", () => {
  const original = planCardCrop(input({ corners: inner }));
  for (const corners of permutations(inner)) {
    const actual = planCardCrop(input({ corners }));
    assert.equal(actual.reason, "legacy-rectify");
    assert.deepEqual(actual.previewBounds, original.previewBounds);
    assert.deepEqual(actual.canvas, original.canvas);
    assert.deepEqual(actual.rectifyCorners, corners.map(p => original.rectifyCorners[inner.indexOf(p)]));
  }
  const outside = planCardCrop(input({ corners: outer }));
  for (const corners of permutations(outer)) assert.deepEqual(planCardCrop(input({ corners })), outside);
});

test("touching the old crop boundary cannot turn the strict rectification gate on", () => {
  const actual = expectCrop(planCardCrop(input({
    corners: [point(62, 100), point(500, 100), point(500, 353), point(100, 353)],
  })), "corners-union", box(18, 71, 531, 308), box(36, 142, 1062, 616), size(1200, 696));
  assert.equal(actual.rectifyCorners, null);
  // Exercise all four strict boundaries, including the old right=549 and bottom=378.
  for (const corners of [
    [point(100, 71), point(500, 71), point(500, 350), point(100, 350)],
    [point(100, 100), point(549, 100), point(549, 350), point(100, 350)],
    [point(100, 100), point(500, 100), point(500, 378), point(100, 378)],
  ]) {
    const result = planCardCrop(input({ corners }));
    assert.equal(result.reason, "corners-union");
    assert.equal(result.rectifyCorners, null);
  }
});

test("legacy rectification also retains independent source-axis scales", () => {
  const normal = planCardCrop(input({ corners: inner }));
  const actual = expectCrop(planCardCrop(input({ image: size(3000, 1000), corners: inner })), "legacy-rectify",
    box(62, 71, 487, 307), box(186, 355 / 3, 1461, 1535 / 3), size(1200, 756));
  assert.deepEqual(actual.rectifyCorners, normal.rectifyCorners);
});

test("inputs can be deeply frozen and outputs do not alias the supplied corner points", () => {
  const given = freeze(input({ corners: structuredClone(inner) }));
  const before = structuredClone(given);
  const result = planCardCrop(given);
  assert.deepEqual(given, before);
  result.rectifyCorners[0].x = -1;
  result.previewBounds.x = -1;
  assert.deepEqual(given, before);
  assert.equal(planCardCrop(given).reason, "legacy-rectify");
});

test("invented cards remain fully included when corners supply the boundary", () => {
  // Systematic positions, including the photo edges; no fixture IDs or saved layout boxes.
  for (const x of [0, 5, 180, 610]) for (const y of [0, 7, 220, 420]) {
    const card = [point(x, y), point(x + 350, y), point(x + 350, y + 170), point(x, y + 170)];
    const given = input({ region: box(x + 30, y + 20, 200, 100), corners: card });
    const actual = planCardCrop(given);
    assert.equal(actual.kind, "crop");
    card.forEach(p => contains(actual.previewBounds, p));
    const b = actual.previewBounds;
    assert.ok(Object.values(b).every(Number.isInteger) && b.width > 0 && b.height > 0);
    contains(box(0, 0, 1000, 600), point(b.x, b.y));
    contains(box(0, 0, 1000, 600), point(b.x + b.width, b.y + b.height));
    contains(box(0, 0, 2000, 1200), point(actual.sourceBounds.x + actual.sourceBounds.width,
      actual.sourceBounds.y + actual.sourceBounds.height));
    assert.equal(Math.max(actual.canvas.width, actual.canvas.height), 1200);
    assert.ok(Math.min(actual.canvas.width, actual.canvas.height) >= 1);
  }
});

test("an extremely thin positive crop never creates a zero-sized canvas", () => {
  const actual = planCardCrop(input({ preview: size(10000, 10), image: size(20000, 20),
    region: box(5000, 1, 0.1, 2) }));
  assert.equal(actual.reason, "legacy-orientation-mismatch");
  assert.deepEqual(actual.previewBounds, box(4999, 0, 2, 4));
  assert.deepEqual(actual.canvas, size(600, 1200));
  const tiny = planCardCrop(input({ preview: size(10000, 2), image: size(20000, 4),
    region: box(0, 0, 0.1, 1.1), corners: [point(0, 0), point(10000, 0), point(10000, 1), point(0, 1)] }));
  assert.equal(tiny.reason, "corners-union");
  assert.deepEqual(tiny.canvas, size(1200, 1));
  assert.equal(tiny.rectifyCorners, null);
});
