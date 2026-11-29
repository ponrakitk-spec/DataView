// Declared experiment contracts using invented attempts, not images or recorded OCR outcomes.
import assert from "node:assert/strict";
import test from "node:test";
import { loadParser } from "./ocr-name-value-trial.mjs";
import { chooseName } from "./ocr-name-engine-vote.mjs";

const parser = await loadParser();
const A = "กิ่งแก้ว สมมติ";
const B = "ตัวอย่าง ทดสอบ";
const attempt = (profile, name, confidence) => ({ profile, confidence,
  fields: { name, address: "99 ถนนสมมติ", taxId: "0000000000000" } });
const candidate = (name, confidence) => ({ name, confidence });

test("many Tesseract profiles count as one engine when a candidate competes", () => {
  const baseline = [attempt("original", A, 92), attempt("contrast", A, 93), attempt("nameLine", A, 92)];
  assert.equal(chooseName(baseline, candidate(B, 98), parser), B);
});

test("agreement from the other engine provides one additional vote", () => {
  const baseline = [attempt("original", A, 90), attempt("contrast", B, 95)];
  assert.equal(chooseName(baseline, candidate(A, 88), parser), A);
});

test("agreement cannot count more than the two source engines", () => {
  const baseline = [attempt("original", A, 80), attempt("contrast", A, 80), attempt("nameLine", A, 80),
    attempt("right", B, 95)];
  assert.equal(chooseName(baseline, candidate(A, 80), parser), B);
});

test("equal scores retain the earlier baseline attempt", () => {
  assert.equal(chooseName([attempt("original", A, 90)], candidate(B, 90), parser), A);
});

test("no candidate keeps the original production combination", () => {
  const baseline = [attempt("original", A, 92), attempt("contrast", A, 93), attempt("nameLine", A, 92),
    attempt("right", B, 99)];
  assert.equal(parser.combineCardAttempts(baseline, {}).fields.name, A);
  for (const c of [null, candidate("", 99), candidate("  ", 99)]) {
    assert.equal(chooseName(baseline, c, parser), A);
  }
});

test("a candidate can supply a name when no baseline name exists", () => {
  assert.equal(chooseName([], candidate(A, 91), parser), A);
});

test("whitespace is ignored when engines agree, matching production NFC comparison", () => {
  const baseline = [attempt("original", "กิ่งแก้ว  สมมติ", 90), attempt("contrast", B, 95)];
  assert.equal(chooseName(baseline, candidate(A, 88), parser), "กิ่งแก้ว  สมมติ");
});

test("NFKC-only equivalence must not create cross-engine agreement", () => {
  const baseline = [attempt("original", "กำ สมมติ", 90), attempt("contrast", B, 95)];
  assert.equal(chooseName(baseline, candidate("ก\u0e4dา สมมติ", 90), parser), B);
});

test("neither attempts nor the candidate is mutated", () => {
  const baseline = [attempt("original", A, 90)];
  const c = candidate(B, 95);
  const before = structuredClone({ baseline, c });
  chooseName(baseline, c, parser);
  assert.deepEqual({ baseline, c }, before);
});

for (const title of ["นาย", "นางสาว", "นาง"]) {
  test(`the selected name omits ${title} and retains Thai marks`, () => {
    assert.equal(chooseName([], candidate(`${title} ${A}`, 91), parser), A);
  });
}

test("invalid candidate confidence is rejected rather than silently ranked", () => {
  for (const confidence of [NaN, Infinity, -1, 101]) {
    assert.throws(() => chooseName([attempt("original", A, 90)], candidate(B, confidence), parser));
  }
});
