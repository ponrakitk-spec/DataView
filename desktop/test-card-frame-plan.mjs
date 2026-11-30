// Rollback guard: locateCard uses the pre-trial crop path, with invented detector outputs.
// No image bytes, browser, OpenCV execution, OCR, datasets or reference answers.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import test from "node:test";

const require = createRequire(new URL("../web/package.json", import.meta.url));
const ts = require("typescript");
const compile = source => ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 },
}).outputText;
const moduleUrl = source => "data:text/javascript;base64," + Buffer.from(source).toString("base64");
const frameSource = compile(await readFile(new URL("./src/card-frame.ts", import.meta.url), "utf8"));
assert.equal(/from ["']\.\/card-crop["']/.test(frameSource), false,
  "The failed crop-only trial must not be wired into the app");
const instrumented = frameSource + `
// Replace external detection and the pixel warp only; keep the real locateCard function.
openCv = async () => globalThis.__CARD_CROP_WIRING__.cv;
imageMat = () => new globalThis.__CARD_CROP_WIRING__.cv.Mat();
textRegion = () => globalThis.__CARD_CROP_WIRING__.region;
cardCorners = () => globalThis.__CARD_CROP_WIRING__.corners;
rectify = (_cv, crop, points) => {
  const f = globalThis.__CARD_CROP_WIRING__;
  f.rectifiedCalls.push({crop, points});
  return f.rectified;
};
`;
const { locateCard } = await import(moduleUrl(instrumented));
const p = (x, y) => ({ x, y });
const box = (x, y, width, height) => ({ x, y, width, height });
const near = (a, b) => assert.ok(Number.isFinite(a) && Math.abs(a - b) < 1e-8, `${a} != ${b}`);

async function run(corners, region = box(80, 60, 300, 180)) {
  let deleted = 0;
  const made = [];
  const fixture = { corners, region, rectified: { width: 1200, height: 750, tag: "rectified" }, rectifiedCalls: [],
    cv: { Mat: class { delete() { deleted++; } }, Size: class {}, COLOR_RGBA2GRAY: 0,
      cvtColor() {}, GaussianBlur() {}, Canny() {} } };
  const savedDocument = globalThis.document;
  const savedFixture = globalThis.__CARD_CROP_WIRING__;
  globalThis.__CARD_CROP_WIRING__ = fixture;
  globalThis.document = { createElement(tag) {
    assert.equal(tag, "canvas");
    const canvas = { width: 0, height: 0, draws: [] };
    canvas.getContext = () => ({ drawImage(...args) { canvas.draws.push(args); } });
    made.push(canvas);
    return canvas;
  } };
  const image = { width: 1000, height: 600 };
  try {
    const frames = await locateCard(image);
    assert.equal(deleted, 3, "Detector matrices must be released before returning");
    return { image, frames, made, fixture };
  } finally {
    if (savedDocument === undefined) delete globalThis.document;
    else globalThis.document = savedDocument;
    if (savedFixture === undefined) delete globalThis.__CARD_CROP_WIRING__;
    else globalThis.__CARD_CROP_WIRING__ = savedFixture;
  }
}

test("rollback keeps the pre-trial crop when no corner evidence is available", async () => {
  const { image, frames, made, fixture } = await run(null);
  assert.equal(made.length, 2); // preview and actual crop
  assert.equal(made[0].width, 850);
  assert.equal(made[0].height, 510);
  assert.deepEqual(frames, [made[1]]);
  assert.equal(fixture.rectifiedCalls.length, 0);
  const [source, x, y, w, h, dx, dy, dw, dh] = made[1].draws[0];
  assert.equal(source, image);
  [x, y, w, h].forEach((v, i) => near(v, [1000 / 17, 840 / 17, 7200 / 17, 4320 / 17][i]));
  assert.deepEqual([dx, dy, dw, dh], [0, 0, 1200, 720]);
});

test("rollback keeps outside corners from widening the old crop or enabling rectification", async () => {
  const { image, frames, made, fixture } = await run([p(40, 70), p(699, 70), p(699, 449), p(40, 449)]);
  assert.deepEqual(frames, [made[1]]);
  assert.equal(fixture.rectifiedCalls.length, 0);
  const [source, x, y, w, h, dx, dy, dw, dh] = made[1].draws[0];
  assert.equal(source, image);
  [x, y, w, h].forEach((v, i) => near(v, [1000 / 17, 840 / 17, 7200 / 17, 4320 / 17][i]));
  assert.deepEqual([dx, dy, dw, dh], [0, 0, 1200, 720]);
});

test("locateCard preserves the old rectified-first order and passes original scaled corners", async () => {
  const corners = [p(350, 220), p(100, 80), p(350, 80), p(100, 220)];
  const { image, frames, made, fixture } = await run(corners);
  assert.deepEqual(frames, [fixture.rectified, made[1]]);
  assert.equal(fixture.rectifiedCalls.length, 1);
  assert.equal(fixture.rectifiedCalls[0].crop, made[1]);
  const [source, x, y, w, h, dx, dy, dw, dh] = made[1].draws[0];
  assert.equal(source, image);
  [x, y, w, h].forEach((v, i) => near(v, [1000 / 17, 840 / 17, 7200 / 17, 4320 / 17][i]));
  assert.deepEqual([dx, dy, dw, dh], [0, 0, 1200, 720]);
  const expected = [[1000, 1780 / 3], [500 / 3, 380 / 3], [1000, 380 / 3], [500 / 3, 1780 / 3]];
  fixture.rectifiedCalls[0].points.forEach((value, i) => {
    near(value.x, expected[i][0]);
    near(value.y, expected[i][1]);
  });
});

test("locateCard returns no frames when the detector supplies no region", async () => {
  const { frames, made, fixture } = await run(null, null);
  assert.deepEqual(frames, []);
  assert.equal(made.length, 1);
  assert.equal(fixture.rectifiedCalls.length, 0);
});
