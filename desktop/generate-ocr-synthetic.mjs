// Generate an invented OCR dataset. Takes no images, PDFs or personal data.
// node desktop/generate-ocr-synthetic.mjs OUTPUT --seed 20261129 [--corpus fresh-v2|fresh-v3]
// Without --corpus the original vocabulary is used and the output is unchanged.
// Needs Node 24, web/node_modules (playwright-core), desktop/node_modules (font) and Microsoft Edge.
import { createHash } from "node:crypto";
import { createRequire } from "node:module";
import { existsSync } from "node:fs";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { FRESH_V2 } from "./ocr-synthetic-corpus-fresh.mjs";
import { FRESH_V3 } from "./ocr-synthetic-corpus-balanced.mjs";

const VARIANTS = {
  clear: { type: "image/png" },
  small: { type: "image/png", scale: 0.45 },
  skew: { type: "image/png", minDegrees: 2.5, maxDegrees: 4.5 },
  faint: { type: "image/png", filter: "contrast(0.4) brightness(1.3)" },
  blur: { type: "image/png", filter: "blur(1.6px)" },
  compressed: { type: "image/jpeg", quality: 0.2 },
};
const LAYOUT = {
  canvas: [1200, 820], card: [100, 95, 1000, 630], watermark: "ข้อมูลทดสอบ",
  fontPixels: { header: 28, number: 36, label: 24, value: 32, small: 24 },
  // Baselines and left edges relative to the card.
  header: [40, 52], taxId: [300, 120], name: [60, 205], english: [300, 262], lastName: [300, 308],
  address: [60, 385], addressLineGap: 48, date: [60, 505], footer: [640, 600],
};

// Every person, number and place below is invented.
const GIVEN = ["กิ่งแก้ว", "ธีรวัฒน์", "ปิยะนุช", "ชื่นใจ", "ณัฐพล", "เพ็ญศรี", "ศุภกิจ", "อรุณี", "วีระชัย", "จันทร์เพ็ญ",
  "ภูมิรพี", "สุดารัตน์", "เกรียงไกร", "ดวงฤทัย", "ปรีชา", "มยุรี", "ฐิติพงศ์", "รุ่งนภา", "อัครเดช", "น้ำฝน"];
const FAMILY = ["สมมติวงศ์", "ทดสอบเจริญ", "สังเคราะห์ศรี", "สมมติรุ่งเรือง", "ทดสอบพิทักษ์"];
const TITLES = ["นาย", "นาย", "นางสาว", "นาง"];
const PLACES = ["ร่มเย็น", "บัวหลวง", "ทุ่งกว้าง", "น้ำใส", "ป่าสัก"];

// Built-in vocabularies only; no external files are accepted.
const CORPORA = new Map([FRESH_V2, FRESH_V3].map(corpus => [corpus.id, corpus]));

function freshTemplate(corpus, index) {
  const place = corpus.places[index % corpus.places.length];
  const area = index % 2
    ? `ต.ทดสอบ${place} อ.ตัวอย่าง${place} จ.สังเคราะห์`
    : `ตำบลทดสอบ${place} อำเภอตัวอย่าง${place} จังหวัดสังเคราะห์`;
  return {
    templateId: corpus.prefix + "T" + String(index + 1).padStart(2, "0"),
    title: TITLES[index % TITLES.length],
    name: `${corpus.given[index]} ${corpus.family[index]}`,
    addressLines: [`${corpus.house(index)} ถนนสมมติ${place}`, area],
    taxId: withCheckDigit(corpus.taxBody(index)),
  };
}

function template(index) {
  const number = index + 1;
  const place = PLACES[index % PLACES.length];
  const house = `${number * 7 + 12}/${(index % 9) + 1} หมู่ ${(index % 8) + 1} ถนนสมมติ${place}`;
  const area = index % 2
    ? `ต.ทดสอบ${place} อ.ตัวอย่าง${place} จ.สังเคราะห์`
    : `ตำบลทดสอบ${place} อำเภอตัวอย่าง${place} จังหวัดสังเคราะห์`;
  const body = "0" + String(900000000 + number * 1234567).padStart(11, "0");
  return {
    templateId: "T" + String(number).padStart(2, "0"),
    title: TITLES[index % TITLES.length],
    name: `${GIVEN[index]} ${FAMILY[index % FAMILY.length]}`,
    addressLines: [house, area],
    taxId: withCheckDigit(body),
  };
}

function withCheckDigit(body) {
  const sum = [...body].reduce((total, digit, index) => total + Number(digit) * (13 - index), 0);
  return body + ((11 - (sum % 11)) % 10);
}

// 48 hand-written text cases. Expected values follow the stated field rules, not parser output.
function textCases() {
  const nameLabel = "ชื่อตัวและชื่อสกุล ";
  const first = withCheckDigit("090000000001");
  const second = withCheckDigit("090000000002");
  const wrong = first.slice(0, 12) + ((Number(first[12]) + 1) % 10);
  const name = (input, value, located = false) => ({ field: "name", input, value, located });
  const address = (input, value) => ({ field: "address", input, value });
  const taxId = (input, value) => ({ field: "taxId", input, value });
  const groups = {
    title: [
      name(nameLabel + "นาย สมมติ ทดสอบดี", "สมมติ ทดสอบดี"),
      name(nameLabel + "นางสาว ตัวอย่าง สังเคราะห์", "ตัวอย่าง สังเคราะห์"),
      name(nameLabel + "นาง ทดสอบ สมมติวงศ์", "ทดสอบ สมมติวงศ์"),
      name("น.ส. สมมติ ใจทดสอบ", "สมมติ ใจทดสอบ"),
      name("เด็กชาย ทดสอบ สังเคราะห์ศรี", "ทดสอบ สังเคราะห์ศรี"),
      name("เด็กหญิง ตัวอย่าง สมมติรัตน์", "ตัวอย่าง สมมติรัตน์"),
    ],
    tone: [
      name("กิ่งแก้ว ทดสอบใหม่", "กิ่งแก้ว ทดสอบใหม่", true),
      name("น้ำฝน สมมติรุ่งเรือง", "น้ำฝน สมมติรุ่งเรือง", true),
      name("จันทร์เพ็ญ สังเคราะห์ศรี", "จันทร์เพ็ญ สังเคราะห์ศรี", true),
      name("ต้อยติ่ง ทดสอบไว้ก่อน", "ต้อยติ่ง ทดสอบไว้ก่อน", true),
      name("ฟ้าใส สมมติเรื่อยมา", "ฟ้าใส สมมติเรื่อยมา", true),
      name("ปู่เจ้า ตัวอย่างเกื้อกูล", "ปู่เจ้า ตัวอย่างเกื้อกูล", true),
    ],
    noise: [
      name("| สมมติ ทดสอบดี", "สมมติ ทดสอบดี", true),
      name("สมมติ ทดสอบดี _", "สมมติ ทดสอบดี", true),
      name(nameLabel + "นาย สมมติ ใจทดสอบ |", "สมมติ ใจทดสอบ"),
      name("= ตัวอย่าง สังเคราะห์ ~", "ตัวอย่าง สังเคราะห์", true),
      name("ทดสอบ  สมมติวงศ์ 1", "ทดสอบ สมมติวงศ์", true),
      name("[ น้ำฝน สมมติรัตน์ ]", "น้ำฝน สมมติรัตน์", true),
    ],
    multiline_address: [
      address("ที่อยู่ 11/2 หมู่ 3 ถนนสมมติ\nตำบลทดสอบ อำเภอตัวอย่าง จังหวัดสังเคราะห์",
        "11/2 หมู่ 3 ถนนสมมติ ตำบลทดสอบ อำเภอตัวอย่าง จังหวัดสังเคราะห์"),
      address("ที่อยู่ 25 ซอยทดสอบ ถนนสมมติ\nแขวงตัวอย่าง เขตสังเคราะห์\nกรุงเทพมหานคร",
        "25 ซอยทดสอบ ถนนสมมติ แขวงตัวอย่าง เขตสังเคราะห์ กรุงเทพมหานคร"),
      address("ที่อยู่\n7/9 หมู่ 1 ตำบลสมมติ\nอำเภอทดสอบ จังหวัดตัวอย่าง",
        "7/9 หมู่ 1 ตำบลสมมติ อำเภอทดสอบ จังหวัดตัวอย่าง"),
      address("ที่อยู่ 300 หมู่บ้านสังเคราะห์ หมู่ 5\nถนนทดสอบ ตำบลสมมติ\nอำเภอตัวอย่าง จังหวัดทดสอบ",
        "300 หมู่บ้านสังเคราะห์ หมู่ 5 ถนนทดสอบ ตำบลสมมติ อำเภอตัวอย่าง จังหวัดทดสอบ"),
      address("48 ถนนตัวอย่าง\nแขวงสมมติ เขตทดสอบ กรุงเทพมหานคร",
        "48 ถนนตัวอย่าง แขวงสมมติ เขตทดสอบ กรุงเทพมหานคร"),
      address("ที่อยู่ 9/99 ซอยสมมติ 4\n\nตำบลทดสอบ อำเภอสังเคราะห์ จังหวัดตัวอย่าง",
        "9/99 ซอยสมมติ 4 ตำบลทดสอบ อำเภอสังเคราะห์ จังหวัดตัวอย่าง"),
    ],
    abbreviation: [
      address("ที่อยู่ 12 ม.4 ต.สมมติ อ.ทดสอบ จ.ตัวอย่าง", "12 ม.4 ต.สมมติ อ.ทดสอบ จ.ตัวอย่าง"),
      address("ที่อยู่ 5/1 ถ.สมมติ ต.ทดสอบ อ.สังเคราะห์ จ.ตัวอย่าง", "5/1 ถ.สมมติ ต.ทดสอบ อ.สังเคราะห์ จ.ตัวอย่าง"),
      address("ที่อยู่ 88 ม.2 ต.ตัวอย่าง\nอ.สมมติ จ.ทดสอบ", "88 ม.2 ต.ตัวอย่าง อ.สมมติ จ.ทดสอบ"),
      address("ที่อยู่ 101 ซอยทดสอบ แขวงสมมติ เขตตัวอย่าง กทม.", "101 ซอยทดสอบ แขวงสมมติ เขตตัวอย่าง กทม."),
      address("ที่อยู่ 64/3 หมู่ที่ 7 ต.สังเคราะห์ อ.เมืองทดสอบ จ.สมมติ", "64/3 หมู่ที่ 7 ต.สังเคราะห์ อ.เมืองทดสอบ จ.สมมติ"),
      address("ที่อยู่ 2 ม.11 ต.ทดสอบใหม่ อ.ตัวอย่าง จ.สมมติ 00000", "2 ม.11 ต.ทดสอบใหม่ อ.ตัวอย่าง จ.สมมติ 00000"),
    ],
    thai_digits: [
      address("ที่อยู่ ๑๒/๓ หมู่ ๔ ตำบลสมมติ อำเภอทดสอบ", "12/3 หมู่ 4 ตำบลสมมติ อำเภอทดสอบ"),
      address("ที่อยู่ ๙๙ ถนนทดสอบ ๕ แขวงสมมติ เขตตัวอย่าง", "99 ถนนทดสอบ 5 แขวงสมมติ เขตตัวอย่าง"),
      address("ที่อยู่ ๒๕๐ ม.๘ ต.สังเคราะห์\nอ.ทดสอบ จ.สมมติ", "250 ม.8 ต.สังเคราะห์ อ.ทดสอบ จ.สมมติ"),
      address("๗/๑ ซอยสมมติ ๒ ตำบลตัวอย่าง จังหวัดทดสอบ", "7/1 ซอยสมมติ 2 ตำบลตัวอย่าง จังหวัดทดสอบ"),
      taxId([...first].map(digit => String.fromCharCode(0x0e50 + Number(digit))).join(""), first),
      taxId([...second].map(digit => String.fromCharCode(0x0e50 + Number(digit))).join(" "), second),
    ],
    stop_date: [
      address("ที่อยู่ 15 หมู่ 2 ตำบลสมมติ อำเภอทดสอบ\nวันออกบัตร 1 ม.ค. 2569", "15 หมู่ 2 ตำบลสมมติ อำเภอทดสอบ"),
      address("ที่อยู่ 31 ถนนทดสอบ เขตสมมติ วันออกบัตร 2 ก.พ. 2569", "31 ถนนทดสอบ เขตสมมติ"),
      address("ที่อยู่ 4/4 ม.6 ต.ตัวอย่าง\nอ.ทดสอบ จ.สมมติ\nวันบัตรหมดอายุ 3 มี.ค. 2575", "4/4 ม.6 ต.ตัวอย่าง อ.ทดสอบ จ.สมมติ"),
      address("ที่อยู่ 77 ซอยสังเคราะห์ ตำบลทดสอบ\nDate of Issue 4 Apr 2026", "77 ซอยสังเคราะห์ ตำบลทดสอบ"),
      address("ที่อยู่ 52 หมู่ 9 ตำบลทดสอบ อำเภอสมมติ\nวันเกิด 5 พ.ค. 2530", "52 หมู่ 9 ตำบลทดสอบ อำเภอสมมติ"),
      address("ที่อยู่ 8 ถนนสมมติ แขวงทดสอบ\nเขตตัวอย่าง บัตรหมดอายุ 6 มิ.ย. 2575", "8 ถนนสมมติ แขวงทดสอบ เขตตัวอย่าง"),
    ],
    rejection: [
      name(nameLabel.trim(), ""),
      name("วันเกิด 5 พ.ค. 2530", "", true),
      address("ที่อยู่ ถนนสมมติ ตำบลทดสอบ อำเภอตัวอย่าง", ""),
      address("ชื่อตัวและชื่อสกุล นาย สมมติ ทดสอบดี", ""),
      taxId(first + "\n" + second, ""),
      taxId(wrong, ""),
    ],
  };
  return Object.entries(groups).flatMap(([category, items]) => items.map(({ value, ...item }, index) => ({
    id: `TEXT-${category}-${index + 1}`, category, ...item,
    // The app asks the user to confirm every value read from a single line or block.
    expected: { value, review: true },
    synthetic: true, origin: "invented",
  })));
}

function random(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let value = Math.imul(state ^ (state >>> 15), state | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

// Whole templates go to one split: 12 development, 4 validation, 4 holdout.
function assignSplits(seed, count) {
  const next = random(seed);
  const order = Array.from({ length: count }, (_, index) => index);
  for (let index = count - 1; index > 0; index--) {
    const other = Math.floor(next() * (index + 1));
    [order[index], order[other]] = [order[other], order[index]];
  }
  const splits = [];
  order.forEach((templateIndex, position) => {
    splits[templateIndex] = position < 12 ? "development" : position < 16 ? "validation" : "holdout";
  });
  return splits;
}

// For a corpus with a split policy: the first seeded shuffle that meets its text coverage.
function assignCoveredSplits(seed, names, policy) {
  const next = random(seed);
  const order = names.map((_, index) => index);
  const tone = new RegExp(policy.tone);
  for (let attempt = 0; attempt < policy.maximumShuffles; attempt++) {
    for (let index = order.length - 1; index > 0; index--) {
      const other = Math.floor(next() * (index + 1));
      [order[index], order[other]] = [order[other], order[index]];
    }
    const groups = { development: order.slice(0, 12), validation: order.slice(12, 16), holdout: order.slice(16) };
    const covered = Object.entries(groups).every(([split, members]) => {
      const texts = members.map(member => names[member].normalize("NFC"));
      return texts.filter(text => tone.test(text)).length >= policy.toneTemplates[split] &&
        Object.values(policy.everySplit).every(pattern => texts.some(text => new RegExp(pattern).test(text)));
    });
    if (!covered) continue;
    const splits = [];
    for (const [split, members] of Object.entries(groups)) for (const member of members) splits[member] = split;
    return splits;
  }
  throw new Error("No split meets the corpus coverage policy");
}

// Runs in the browser page.
async function draw({ card, layout, variants, degrees }) {
  const [width, height] = layout.canvas;
  const [left, top, cardWidth, cardHeight] = layout.card;
  const base = new OffscreenCanvas(width, height);
  const context = base.getContext("2d");
  context.fillStyle = "#6f7780";
  context.fillRect(0, 0, width, height);
  context.fillStyle = "#eef6fb";
  context.fillRect(left, top, cardWidth, cardHeight);
  context.strokeStyle = "#223344";
  context.lineWidth = 3;
  context.strokeRect(left, top, cardWidth, cardHeight);
  context.fillStyle = "#101820";
  context.textBaseline = "alphabetic";

  // Draw text and return its ink rectangle on the canvas.
  const write = (text, [x, baseline], size) => {
    context.font = `${size}px SyntheticThai`;
    context.fillText(text, left + x, top + baseline);
    const metrics = context.measureText(text);
    const box = [left + x - metrics.actualBoundingBoxLeft, top + baseline - metrics.actualBoundingBoxAscent,
      left + x + metrics.actualBoundingBoxRight, top + baseline + metrics.actualBoundingBoxDescent];
    if (box[0] < left || box[1] < top || box[2] > left + cardWidth || box[3] > top + cardHeight) {
      throw new Error("Synthetic text does not fit the card");
    }
    return box;
  };
  const labelled = (label, value, position) => {
    write(label, position, layout.fontPixels.label);
    const start = position[0] + context.measureText(label).width + 14;
    return { start, box: write(value, [start, position[1]], layout.fontPixels.value) };
  };
  const { fontPixels: size } = layout;
  const spaced = card.taxId.replace(/^(\d)(\d{4})(\d{5})(\d{2})(\d)$/, "$1 $2 $3 $4 $5");
  write(layout.watermark + " - แบบจำลองสำหรับทดสอบ OCR", layout.header, size.header);
  write("เลขประจำตัว " + spaced, layout.taxId, size.number);
  const nameBox = labelled("ชื่อตัวและชื่อสกุล", `${card.title} ${card.name}`, layout.name).box;
  write("Name Synthetic Sample", layout.english, size.small);
  write("Last name Testdata", layout.lastName, size.small);
  const addressStart = labelled("ที่อยู่", card.addressLines[0], layout.address);
  const secondLine = write(card.addressLines[1],
    [addressStart.start, layout.address[1] + layout.addressLineGap], size.value);
  const addressBox = [Math.min(addressStart.box[0], secondLine[0]), addressStart.box[1],
    Math.max(addressStart.box[2], secondLine[2]), secondLine[3]];
  write("วันออกบัตร (สมมติ) 1 ม.ค. 2569", layout.date, size.small);
  write(layout.watermark, layout.footer, size.header);

  const results = {};
  for (const [variant, setting] of Object.entries(variants)) {
    const scale = setting.scale ?? 1;
    const output = new OffscreenCanvas(Math.round(width * scale), Math.round(height * scale));
    const target = output.getContext("2d");
    target.fillStyle = "#6f7780";
    target.fillRect(0, 0, output.width, output.height);
    const angle = variant === "skew" ? degrees * Math.PI / 180 : 0;
    target.translate(output.width / 2, output.height / 2);
    target.rotate(angle);
    target.scale(scale, scale);
    target.filter = setting.filter ?? "none";
    target.imageSmoothingQuality = "high";
    target.drawImage(base, -width / 2, -height / 2);
    const matrix = target.getTransform();
    // Pad the ink rectangle so marks and blur stay inside the box.
    const place = ([x0, y0, x1, y1]) => {
      const corners = [[x0 - 6, y0 - 6], [x1 + 6, y0 - 6], [x1 + 6, y1 + 6], [x0 - 6, y1 + 6]]
        .map(([x, y]) => matrix.transformPoint(new DOMPoint(x - width / 2, y - height / 2)));
      const xs = corners.map(point => point.x);
      const ys = corners.map(point => point.y);
      return [Math.max(0, Math.floor(Math.min(...xs))), Math.max(0, Math.floor(Math.min(...ys))),
        Math.min(output.width, Math.ceil(Math.max(...xs))), Math.min(output.height, Math.ceil(Math.max(...ys)))];
    };
    const blob = await output.convertToBlob({ type: setting.type, quality: setting.quality });
    const bytes = new Uint8Array(await blob.arrayBuffer());
    let binary = "";
    for (let index = 0; index < bytes.length; index += 32768) {
      binary += String.fromCharCode(...bytes.subarray(index, index + 32768));
    }
    results[variant] = { base64: btoa(binary), width: output.width, height: output.height,
      boxes: { name: place(nameBox), address: place(addressBox) } };
  }
  return results;
}

async function generate(output, seed, corpus) {
  if (existsSync(output)) throw new Error("Output already exists. Choose a new path.");
  const require = createRequire(new URL("../web/package.json", import.meta.url));
  const { chromium } = require("playwright-core");
  const files = new URL("./node_modules/@fontsource/ibm-plex-sans-thai/files/", import.meta.url);
  const fonts = [];
  for (const [subset, range] of [["thai", "U+0E00-0E7F, U+200C-200D, U+25CC"], ["latin", "U+0000-00FF"]]) {
    const filename = `ibm-plex-sans-thai-${subset}-400-normal.woff2`;
    const bytes = await readFile(new URL(filename, files));
    fonts.push({ filename, range, sha256: createHash("sha256").update(bytes).digest("hex"),
      base64: bytes.toString("base64") });
  }

  const templates = GIVEN.map((_, index) => corpus ? freshTemplate(corpus, index) : template(index));
  // Decided before the browser opens, so an impossible policy produces nothing.
  const splits = corpus?.splitPolicy
    ? assignCoveredSplits(seed, templates.map(card => card.name), corpus.splitPolicy)
    : assignSplits(seed, templates.length);
  const cases = [];
  const boxes = [];
  const images = [];
  const parameters = [];
  let version;
  const browser = await chromium.launch({ channel: "msedge", headless: true,
    args: ["--disable-gpu", "--force-color-profile=srgb"] });
  try {
    version = browser.version();
    const page = await browser.newPage();
    await page.route("**/*", route => route.abort());
    await page.setContent('<!doctype html><meta charset="utf-8">');
    await page.evaluate(async fonts => {
      for (const { base64, range } of fonts) {
        const bytes = Uint8Array.from(atob(base64), letter => letter.charCodeAt(0));
        const face = new FontFace("SyntheticThai", bytes, { unicodeRange: range });
        document.fonts.add(await face.load());
      }
    }, fonts);
    for (let index = 0; index < templates.length; index++) {
      const card = templates[index];
      const next = random(seed + index + 1);
      const { minDegrees, maxDegrees } = VARIANTS.skew;
      const degrees = Number(((next() < 0.5 ? -1 : 1) * (minDegrees + next() * (maxDegrees - minDegrees))).toFixed(3));
      parameters.push({ templateId: card.templateId, skewDegrees: degrees });
      const drawn = await page.evaluate(draw, { card, layout: LAYOUT, variants: VARIANTS, degrees });
      for (const variant of Object.keys(VARIANTS)) {
        const image = drawn[variant];
        const bytes = Buffer.from(image.base64, "base64");
        const id = `SYN-${card.templateId}-${variant}`;
        const filename = path.join("images", id + (VARIANTS[variant].type === "image/jpeg" ? ".jpg" : ".png"));
        const imageSha256 = createHash("sha256").update(bytes).digest("hex");
        images.push({ filename, bytes });
        cases.push({ id, templateId: card.templateId, variant, split: splits[index],
          name: path.join(output, filename), imageSha256, width: image.width, height: image.height,
          synthetic: true, origin: "invented",
          cardExpected: { name: card.name, address: card.addressLines.join(" "), taxId: card.taxId },
          cardReviewed: true });
        boxes.push({ id, reviewed: true, imageSha256, boxes: image.boxes });
      }
    }
  } finally {
    await browser.close();
  }

  const metadata = {
    seed, synthetic: true, watermark: LAYOUT.watermark, generatorVersion: 1,
    renderer: `Microsoft Edge ${version} headless canvas, playwright-core ${require("playwright-core/package.json").version}`,
    fontSha256: fonts[0].sha256,
    fonts: fonts.map(({ filename, sha256 }) => ({ filename, sha256 })),
    variants: VARIANTS, layout: LAYOUT, templates: parameters,
  };
  if (corpus) {
    // Binds the words and numbers actually drawn: SHA-256 of the 20 templates as compact JSON.
    Object.assign(metadata, { generatorVersion: corpus.version ?? 2, corpusId: corpus.id,
      corpusSha256: createHash("sha256").update(JSON.stringify(templates)).digest("hex") });
  }
  if (corpus?.splitPolicy) {
    Object.assign(metadata, { splitPolicy: corpus.splitPolicy,
      splitPolicySha256: createHash("sha256").update(JSON.stringify(corpus.splitPolicy)).digest("hex") });
  }
  await mkdir(path.dirname(output), { recursive: true });
  await mkdir(output); // Fails instead of reusing a directory created meanwhile.
  await mkdir(path.join(output, "images"));
  for (const { filename, bytes } of images) await writeFile(path.join(output, filename), bytes, { flag: "wx" });
  for (const [filename, content] of [["cases.json", cases], ["boxes.json", boxes],
    ["text-cases.json", textCases()], ["dataset.json", metadata]]) {
    await writeFile(path.join(output, filename), JSON.stringify(content, null, 2), { flag: "wx" });
  }
  console.log(`Generated ${cases.length} invented images and 48 text cases (seed ${seed}).`);
}

const [target, flag, value, corpusFlag, corpusId, ...extra] = process.argv.slice(2);
if (!target || target.startsWith("-") || flag !== "--seed" || !/^\d{1,9}$/.test(value ?? "") || extra.length ||
    (corpusFlag !== undefined && (corpusFlag !== "--corpus" || !CORPORA.has(corpusId)))) {
  console.error("Expected OUTPUT --seed NUMBER [--corpus fresh-v2|fresh-v3]");
  process.exitCode = 1;
} else {
  await generate(path.resolve(target), Number(value), CORPORA.get(corpusId)).catch(error => {
    console.error("error: " + error.message);
    process.exitCode = 1;
  });
}
