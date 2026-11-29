// Production replay on invented attempts/segments only. No images, browser, model or OCR.
import assert from "node:assert/strict";
import test from "node:test";
import { loadParser, chooseCandidate, compete } from "./ocr-name-value-trial.mjs";
import { chooseName } from "./ocr-name-engine-vote.mjs";
import { computeRows } from "./ocr-name-engine-vote-run.mjs";

const parser = await loadParser();
const A = "กิ่งแก้ว สมมติ";
const B = "ตัวอย่าง ทดสอบ";
const attempt = (profile, name, confidence) => ({ profile, confidence, fields: { name, address: "", taxId: "" } });

function fixture() {
  const attempts = [attempt("original", A, 92), attempt("contrast", A, 93), attempt("nameLine", A, 92)];
  const captured = ["SYN-1", "SYN-2"].map(id => ({ id,
    scan: { attempts: structuredClone(attempts), fields: parser.combineCardAttempts(attempts, {}).fields },
    nameRow: { located: true } }));
  const segmented = captured.map(({ id }) => ({ id, segments: [{ box: [0, 0, 300, 30], text: B, score: .98 }] }));
  const decided = captured.map((row, i) => {
    const c = chooseCandidate(segmented[i].segments, true, parser);
    return { id: row.id, candidate: c.name, confidence: c.confidence,
      combined: compete(row.scan.attempts, c, parser), reason: null };
  });
  return { captured, segmented, decided };
}

test("both rules consume exactly the same candidate and baseline attempts without mutation", () => {
  const f = fixture();
  const copy = structuredClone(f);
  const rows = computeRows(f.captured, f.segmented, f.decided, parser);
  assert.equal(rows.length, 2);
  assert.equal(rows[0].profileVote, A);
  assert.equal(rows[0].engineVote, B);
  const c = chooseCandidate(f.segmented[0].segments, true, parser);
  assert.equal(rows[0].engineVote, chooseName(f.captured[0].scan.attempts, c, parser));
  assert.deepEqual(f, copy);
});

test("a missing or extra stage record is rejected", () => {
  const f = fixture();
  assert.throws(() => computeRows(f.captured, f.segmented.slice(1), f.decided, parser));
  assert.throws(() => computeRows(f.captured, [...f.segmented, f.segmented[0]], f.decided, parser));
});

test("out-of-order stages are rejected", () => {
  const f = fixture();
  assert.throws(() => computeRows(f.captured, [...f.segmented].reverse(), f.decided, parser));
});

test("duplicate IDs cannot be accepted just because all stages repeat them", () => {
  const f = fixture();
  for (const stage of Object.values(f)) stage[1].id = stage[0].id;
  assert.throws(() => computeRows(f.captured, f.segmented, f.decided, parser));
});

test("a baseline that differs from production replay is rejected", () => {
  const f = fixture();
  f.captured[0].scan.fields.name = B;
  assert.throws(() => computeRows(f.captured, f.segmented, f.decided, parser));
});

test("a saved candidate or competition result that differs from production is rejected", () => {
  for (const key of ["candidate", "combined"]) {
    const f = fixture();
    f.decided[0][key] = "ข้อความอื่น สมมติ";
    assert.throws(() => computeRows(f.captured, f.segmented, f.decided, parser));
  }
});

test("a Paddle failure keeps the baseline in both rules", () => {
  const f = fixture();
  f.segmented[0] = { id: f.captured[0].id, error: "MockFailure" };
  f.decided[0] = { id: f.captured[0].id, candidate: "", confidence: null, combined: A, reason: "error" };
  const row = computeRows(f.captured, f.segmented, f.decided, parser)[0];
  assert.deepEqual(row, { id: f.captured[0].id, profileVote: A, engineVote: A, error: "error" });
});

test("a saved fallback reason must match the actual failed stage", () => {
  const f = fixture();
  f.segmented[0] = { id: f.captured[0].id, error: "MockFailure" };
  f.decided[0] = { id: f.captured[0].id, candidate: "", confidence: null, combined: A, reason: "noBoxes" };
  assert.throws(() => computeRows(f.captured, f.segmented, f.decided, parser));
});
