import assert from "node:assert/strict";
import test from "node:test";
import textPolicyV2 from "./fixtures/ocr-text-policy-v2.json";
import { cardFeedback, combineCardAttempts, extractAddressBlock, extractNameLine, parseCard, readTaxIdLine, type CardAttempt } from "../src/lib/withholding-ocr";

for (const title of ["นาย", "นางสาว", "นาง"]) {
  test(`name extraction and final selection omit the leading title ${title}`, () => {
    const expected = "สมมติ ทดสอบดี";
    assert.equal(extractNameLine(`ชื่อตัวและชื่อสกุล ${title} ${expected}`, false), expected);
    assert.equal(extractNameLine(`${title}${expected}`, true), expected);
    const fields = { name: `${title} ${expected}`, address: "", taxId: "" };
    assert.equal(combineCardAttempts([{ profile: "original", confidence: 90, fields }], {}).fields.name, expected);
  });
}

test("title removal preserves a title-like word inside the name", () => {
  assert.equal(extractNameLine("สมมติ นายทดสอบ", true), "สมมติ นายทดสอบ");
});

test("OCR favors the card-number label and a matching check digit", () => {
  const parsed = parseCard([
    "1123456789010", "เลขประจำตัวประชาชน", "O O123 45678 90 9",
    "ชื่อตัวและชื่อสกุล นาย สมมติ ทดสอบ", "ที่อยู่ 99 ถนนทดสอบ",
    "เขตทดสอบ กรุงเทพมหานคร 10200 วันออกบัตร",
  ].join("\n"));
  assert.deepEqual(parsed, {
    name: "นาย สมมติ ทดสอบ", taxId: "0012345678909",
    address: "99 ถนนทดสอบ เขตทดสอบ กรุงเทพมหานคร 10200",
  });
});

test("review feedback contains only technique, field and match, and changes later selection", () => {
  const confirmed = { name: "สมมติ ทดสอบ", taxId: "0012345678909", address: "ที่อยู่สมมติ" };
  const attempts: CardAttempt[] = [
    { profile: "original", confidence: 82, fields: { ...confirmed, name: "นาย ชื่อสะกดผิด" } },
    { profile: "contrast", confidence: 80, fields: confirmed },
  ];
  assert.equal(combineCardAttempts(attempts, {}).fields.name, "ชื่อสะกดผิด");
  const learned = combineCardAttempts(attempts, { original: { name: [0, 9] }, contrast: { name: [9, 9] } });
  assert.equal(learned.fields.name, confirmed.name);
  const records = cardFeedback(learned, confirmed);
  assert.ok(records.some(([mode, field, match]) => mode === "contrast" && field === "name" && match));
  assert.ok(records.every(record => typeof record[2] === "boolean"));
});

test("OCR recovers the address when the label is read as stray letters", () => {
  assert.equal(parseCard("at 99 ถนนทดสอบ เขตทดสอบ\nกรุงเทพมหานคร 10200\nวันออกบัตร").address,
    "99 ถนนทดสอบ เขตทดสอบ กรุงเทพมหานคร 10200");
});

test("number-line recognition accepts only one checksum-valid 13-digit result", () => {
  assert.equal(readTaxIdLine("๐ ๐๑๒๓ ๔๕๖๗๘ ๙๐ ๙"), "0012345678909");
  assert.equal(readTaxIdLine("0012345\n678909"), "");
  assert.equal(readTaxIdLine("0012345678909\n0012345678917"), "");
  assert.equal(readTaxIdLine("70012345678909"), "");
});

test("a framed number conflicting with a valid whole-photo number always needs review", () => {
  const attempts: CardAttempt[] = [
    { profile: "original", confidence: 99, fields: { name: "ชื่อสมมติ", address: "ที่อยู่สมมติ", taxId: "0012345678909" } },
    { profile: "numberLine", confidence: 65, field: "taxId", fields: { name: "", address: "", taxId: "0012345678917" } },
  ];
  const scan = combineCardAttempts(attempts, {});
  assert.ok(scan.review.includes("taxId"));
  assert.ok(!scan.review.includes("name"));
  const feedback = cardFeedback(scan, attempts[0].fields);
  assert.deepEqual(feedback.filter(([profile]) => profile === "numberLine"), [["numberLine", "taxId", false]]);
});

test("a lone cropped number remains a suggestion until independently read", () => {
  const photo = { profile: "original", confidence: 90, fields: { name: "", address: "", taxId: "" } } as const;
  const crop = { profile: "card", confidence: 92, field: "taxId", fields: { name: "", address: "", taxId: "0012345678909" } } as const;
  const number = { ...crop, profile: "numberLine" } as const;
  assert.ok(combineCardAttempts([photo, crop], {}).review.includes("taxId"));
  assert.ok(!combineCardAttempts([photo, crop, number], {}).review.includes("taxId"));
});

test("recover printed Thai name only from a supplied name region or label", () => {
  assert.equal(extractNameLine("ชื่อตัวและชื่อสกุล นางสาว สมมติ ทดสอบ", false), "สมมติ ทดสอบ");
  assert.equal(extractNameLine("สมมติ ทดสอบ", true), "สมมติ ทดสอบ");
  assert.equal(extractNameLine("สมมติ ทดสอบ", false), "");
  assert.equal(extractNameLine("วันออกบัตร มิถุนายน", true), "");
});

for (const [raw, expected, located] of [
  ["| สมมติ ทดสอบดี", "สมมติ ทดสอบดี", true],
  ["สมมติ ทดสอบดี _", "สมมติ ทดสอบดี", true],
  ["ชื่อตัวและชื่อสกุล นาย สมมติ ใจทดสอบ |", "สมมติ ใจทดสอบ", false],
  ["= ตัวอย่าง สังเคราะห์ ~", "ตัวอย่าง สังเคราะห์", true],
  ["[ น้ำฝน สมมติรัตน์ ]", "น้ำฝน สมมติรัตน์", true],
] as const) {
  test(`recover a supported name from punctuation at its edges: ${raw}`, () => {
    assert.equal(extractNameLine(raw, located), expected);
  });
}

test("edge punctuation cleanup preserves the name evidence and internal characters", () => {
  for (const raw of ["| สมมติ ทดสอบดี", "[ น้ำฝน สมมติรัตน์ ]"]) {
    assert.equal(extractNameLine(raw, false), "");
  }
  for (const raw of ["สมมติ | ทดสอบดี", "สมมติ_ทดสอบดี", "[ วันออกบัตร มิถุนายน ]", "[ ]"]) {
    assert.equal(extractNameLine(raw, true), "");
  }
  for (const raw of ["น้ำฝน สมมติรัตน์", "สมมติ ทดสอบ-ดี", "สมมติ ทดสอบ'ดี"]) {
    assert.equal(extractNameLine(raw, true), raw);
  }
});

for (const raw of [
  "สมมติ ทดสอบดี 1", "สมมติ ทดสอบดี1", "สมมติ1 ทดสอบดี",
  "สมมติ ทดสอบดี ๑", "สมมติ ทดสอบดี๑", "สมมติ๑ ทดสอบดี",
]) {
  test(`reject a name reading containing a digit instead of deleting it: ${raw}`, () => {
    assert.equal(extractNameLine(raw, true), "");
    assert.equal(extractNameLine(`ชื่อตัวและชื่อสกุล นาย ${raw}`, false), "");
    assert.equal(parseCard(`ชื่อตัวและชื่อสกุล นาย ${raw}`).name, "");
  });
}

test("synthetic text policy v2 accepts or rejects all 48 readings and requests review", () => {
  assert.equal(textPolicyV2.policyId, "ocr-text-policy-v2-reject-name-digits");
  assert.equal(textPolicyV2.cases.length, 48);
  assert.equal(new Set(textPolicyV2.cases.map(item => item.id)).size, 48);
  for (const item of textPolicyV2.cases) {
    assert.ok(item.synthetic && item.origin === "invented", item.id);
    assert.ok(["name", "address", "taxId"].includes(item.field), item.id);
    const field = item.field as "name" | "address" | "taxId";
    const value = field === "name" ? extractNameLine(item.input, item.located === true)
      : field === "address" ? extractAddressBlock(item.input) : readTaxIdLine(item.input);
    assert.equal(value, item.expected.value, item.id);
    const profile = field === "name" ? "nameLine" : field === "address" ? "addressBlock" : "numberLine";
    const scan = combineCardAttempts([{ profile, field, confidence: 90,
      fields: { name: "", address: "", taxId: "", [field]: value } }], {});
    assert.equal(scan.review.includes(field), item.expected.review, item.id);
  }
});

test("read the address across lines and stop at the issue date", () => {
  assert.equal(extractAddressBlock("ที่อยู่ ๙๙/๑ ถนนทดสอบ\nแขวงตัวอย่าง เขตทดสอบ กรุงเทพมหานคร วันออกบัตร\nมิถุนายน"),
    "99/1 ถนนทดสอบ แขวงตัวอย่าง เขตทดสอบ กรุงเทพมหานคร");
  assert.equal(extractAddressBlock("วันที่ออกบัตร ๑๒ มิถุนายน\nภาพไม่ชัด"), "");
});

for (const [layout, addressText, expected] of [
  ["same first line", "ที่อยู่ 15 หมู่ 2 ตำบลสมมติ อำเภอทดสอบ วันบัตรหมดอายุ 3 มี.ค. 2575",
    "15 หมู่ 2 ตำบลสมมติ อำเภอทดสอบ"],
  ["same continuation line", "ที่อยู่ 4/4 ม.6 ต.ตัวอย่าง\nอ.ทดสอบ จ.สมมติ วันบัตรหมดอายุ 3 มี.ค. 2575",
    "4/4 ม.6 ต.ตัวอย่าง อ.ทดสอบ จ.สมมติ"],
  ["separate line", "ที่อยู่ 4/4 ม.6 ต.ตัวอย่าง\nอ.ทดสอบ จ.สมมติ\nวันบัตรหมดอายุ 3 มี.ค. 2575",
    "4/4 ม.6 ต.ตัวอย่าง อ.ทดสอบ จ.สมมติ"],
  ["spaces in the date label", "ที่อยู่ 15 หมู่ 2 ตำบลสมมติ อำเภอทดสอบ วัน บัตร หมดอายุ 3 มี.ค. 2575",
    "15 หมู่ 2 ตำบลสมมติ อำเภอทดสอบ"],
] as const) {
  test(`expiry label leaves no trailing day word in the address: ${layout}`, () => {
    const raw = ["เลขประจำตัวประชาชน 0012345678909", "ชื่อตัวและชื่อสกุล นาย สมมติ ทดสอบ", addressText].join("\n");
    assert.equal(extractAddressBlock(raw), expected);
    assert.deepEqual(parseCard(raw), {
      name: "นาย สมมติ ทดสอบ", taxId: "0012345678909", address: expected,
    });
  });
}

test("stopping at the expiry label preserves day-like text within an address", () => {
  const expected = "15 ถนนตะวันใหม่ ตำบลสมมติ อำเภอทดสอบ";
  for (const suffix of ["", "\nบัตรหมดอายุ 3 มี.ค. 2575", "\nวันออกบัตร 1 ม.ค. 2569"]) {
    const raw = `ที่อยู่ ${expected}${suffix}`;
    assert.equal(extractAddressBlock(raw), expected);
    assert.equal(parseCard(raw).address, expected);
  }
});

test("prefer a similarly confident card-region address and still request review", () => {
  const photo: CardAttempt = {
    profile: "original", confidence: 84, fields: { name: "", taxId: "", address: "99 แขวงทดสอบ เขตสมมติ กรุงเทพ" },
  };
  const crop: CardAttempt = {
    profile: "addressBlock", field: "address", confidence: 78,
    fields: { ...photo.fields, address: "99 แขวงสมมติ เขตทดสอบ กรุงเทพ" },
  };
  const scan = combineCardAttempts([photo, crop], {});
  assert.equal(scan.fields.address, crop.fields.address);
  assert.ok(scan.review.includes("address"));
});

const addressAttempt = (profile: CardAttempt["profile"], confidence: number, address: string): CardAttempt => ({
  profile, confidence, ...(profile === "addressBlock" ? { field: "address" as const } : {}),
  fields: { name: profile === "original" ? "นาย สมมติ ทดสอบ" : "",
    taxId: profile === "original" ? "0012345678909" : "", address },
});

for (const [whole, cropped] of [
  ["99 หมู่ 1 ตำบลสมมติ", "99 หมู่ 1"],
  ["99 ม.1 ต.สมมติ อ.ทดสอบ", "99 ม.1 ต.สมมติ"],
] as const) {
  test(`a cropped address with fewer locality levels gets no extra preference: ${cropped}`, () => {
    const attempts = [addressAttempt("original", 90, whole), addressAttempt("addressBlock", 89, cropped)];
    const saved = structuredClone(attempts);
    const scan = combineCardAttempts(attempts, {});
    assert.deepEqual(scan.fields, { name: "สมมติ ทดสอบ", taxId: "0012345678909", address: whole });
    assert.ok(scan.review.includes("address"));
    assert.deepEqual(attempts, saved);
  });
}

test("compare cropped address detail with every whole-photo reading", () => {
  const original = addressAttempt("original", 90, "99 หมู่ 1 ถนนสมมติ");
  const contrast = addressAttempt("contrast", 88, "99 หมู่ 1 ถนนสมมติ ตำบลทดสอบ");
  const crop = addressAttempt("addressBlock", 86, "99 หมู่ 1");
  assert.equal(combineCardAttempts([original, contrast, crop], {}).fields.address, contrast.fields.address);
  assert.equal(combineCardAttempts([contrast, original, crop], {}).fields.address, contrast.fields.address);
});

test("keep cropped-address preference when its locality detail is greater", () => {
  const photo = addressAttempt("original", 84, "99 หมู่ 1 ตำบลสมมติ");
  const crop = addressAttempt("addressBlock", 78, "99 หมู่ 1 ตำบลสมมติ อำเภอทดสอบ");
  assert.equal(combineCardAttempts([photo, crop], {}).fields.address, crop.fields.address);
});

test("a cropped address without a whole-photo reference remains available for review", () => {
  const photo = addressAttempt("original", 90, "");
  const crop = addressAttempt("addressBlock", 89, "99 หมู่ 1");
  const scan = combineCardAttempts([photo, crop], {});
  assert.equal(scan.fields.address, crop.fields.address);
  assert.ok(scan.review.includes("address"));
});

test("withholding a cropped-address bonus does not reject a high-confidence reading", () => {
  const photo = addressAttempt("original", 60, "99 หมู่ 1 ตำบลสมมติ");
  const crop = addressAttempt("addressBlock", 99, "99 หมู่ 1");
  const scan = combineCardAttempts([photo, crop], {});
  assert.equal(scan.fields.address, crop.fields.address);
  assert.ok(scan.review.includes("address"));
});

test("equal whole-photo address scores still keep the earlier reading", () => {
  const original = addressAttempt("original", 90, "99 หมู่ 1 ตำบลสมมติ");
  const contrast = addressAttempt("contrast", 90, "99 หมู่ 1 ตำบลทดสอบ");
  assert.equal(combineCardAttempts([original, contrast], {}).fields.address, original.fields.address);
  assert.equal(combineCardAttempts([contrast, original], {}).fields.address, contrast.fields.address);
});
