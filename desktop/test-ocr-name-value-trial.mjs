// Invented segments and production parser only; no images, browser, model or OCR.
import assert from "node:assert/strict";
import test from "node:test";
import { segmentKind, groupLines, chooseCandidate, compete, loadParser } from "./ocr-name-value-trial.mjs";

const parser = await loadParser();
const part = (text, score = .95, box = [0, 0, 100, 20]) => ({ text, score, box });
const value = "กิ่งแก้ว สมมติรุ่งเรือง";

test("label-only, merged and standalone name text are distinguished", () => {
  assert.equal(segmentKind("ชื่อตัวและชื่อสกุล"), "label");
  assert.equal(segmentKind("ชื่อตัวและชื่อสกุล นาย " + value), "merged");
  assert.equal(segmentKind(value), "value");
});

test("boxes are read in line order without mutating the input", () => {
  const input = [part("ขวา", .9, [100, 0, 200, 20]), part("ล่าง", .9, [0, 40, 100, 60]), part("ซ้าย", .9, [0, 0, 90, 20])];
  const copy = structuredClone(input);
  assert.deepEqual(groupLines(input).map(line => line.map(item => item.text)), [["ซ้าย", "ขวา"], ["ล่าง"]]);
  assert.deepEqual(input, copy);
});

test("a separate label enables the name but its confidence is excluded", () => {
  const result = chooseCandidate([part("ชื่อตัวและชื่อสกุล", .1, [0, 0, 90, 20]), part(value, .93, [100, 0, 300, 20])], false, parser);
  assert.equal(result.name, value);
  assert.ok(Math.abs(result.confidence - 93) < 1e-9);
});

test("confidence is the minimum of all used name segments", () => {
  const result = chooseCandidate([part("กิ่งแก้ว", .98, [0, 0, 90, 20]), part("สมมติรุ่งเรือง", .87, [100, 0, 300, 20])], true, parser);
  assert.equal(result.name, value);
  assert.ok(Math.abs(result.confidence - 87) < 1e-9);
});

test("an unlocated band without an anchor cannot supply a name", () => {
  assert.equal(chooseCandidate([part(value)], false, parser), null);
  assert.equal(chooseCandidate([part("ชื่อตัวและชื่อสกุล")], false, parser), null);
});

test("an accepted anchored line takes priority over an earlier unanchored line", () => {
  const result = chooseCandidate([part("ตัวอย่าง สมมติ", .99), part("นาย " + value, .8, [0, 40, 300, 60])], true, parser);
  assert.equal(result.name, value);
  assert.equal(result.confidence, 80);
});

for (const title of ["นาย", "นางสาว", "นาง"]) {
  test(`the candidate omits ${title} while preserving Thai marks`, () => {
    assert.equal(chooseCandidate([part(title + " " + value)], false, parser).name, value);
  });
}

test("another nameLine cannot invent a second agreeing profile or mutate the baseline", () => {
  const attempt = (profile, name, confidence) => ({ profile, confidence, fields: { name, address: "", taxId: "" } });
  const baseline = [attempt("original", value, 90), attempt("nameLine", "ตัวอย่าง สมมติ", 85)];
  const copy = structuredClone(baseline);
  // An incorrect extra agreement bonus of 10 would let the competing name win.
  assert.equal(compete(baseline, { name: "ตัวอย่าง สมมติ", confidence: 85 }, parser), value);
  assert.deepEqual(baseline, copy);
});
