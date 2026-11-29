// Step 3: invented OCR layout and mock canvas/worker only; no image inputs.
// Exercises the real readCardText function, with production text extraction.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import test from "node:test";

const require = createRequire(new URL("../web/package.json", import.meta.url));
const ts = require("typescript");
const compile = source => ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 },
}).outputText;
const dataModule = source => "data:text/javascript;base64," + Buffer.from(source).toString("base64");
const parser = dataModule(compile(await readFile(new URL("../web/src/lib/withholding-ocr.ts", import.meta.url), "utf8")));
const psm = dataModule("export const PSM = { SPARSE_TEXT:11, SINGLE_LINE:7, SINGLE_BLOCK:6 };");
const compiled = compile(await readFile(new URL("./src/card-text.ts", import.meta.url), "utf8"))
  .replace(/from ["']tesseract\.js["']/g, `from "${psm}"`)
  .replace(/from ["']@\/lib\/withholding-ocr["']/g, `from "${parser}"`);
const { readCardText } = await import(dataModule(compiled));

const line = (text, x0, y0, x1, y1) => ({ text, confidence: 90, bbox: { x0, y0, x1, y1 }, words: [] });

async function read(options = {}) {
  const frame = { width: 1000, height: 630 };
  const nameRow = options.row ?? line("ชื่อตัวและชื่อสกุล นาย กิ่งแก้ว สมมติวงศ์", 250, 160, 680, 180);
  const lines = [
    line("เลขประจำตัว 0000000000000", 300, 70, 700, 90), nameRow,
    line("Name Synthetic Sample", 300, 215, 600, 235),
    line("ที่อยู่ 99 ถนนสมมติ ตำบลทดสอบ", 80, 355, 750, 380),
  ];
  const layout = { rotateRadians: 0, blocks: [{ paragraphs: [{ lines }] }] };
  const draws = [];
  let mode;
  const worker = {
    setParameters: async parameters => { mode = parameters.tessedit_pageseg_mode; },
    recognize: async canvas => ({ data: canvas === frame ? layout : {
      text: mode === 6 ? "99 ถนนสมมติ ตำบลทดสอบ" : options.recognized ?? "นาย กิ่งแก้ว สมมติวงศ์",
      confidence: 90,
    } }),
  };
  const previous = globalThis.document;
  globalThis.document = { createElement: tag => {
    assert.equal(tag, "canvas");
    const canvas = { width: 0, height: 0 };
    canvas.getContext = () => ({
      fillRect() {},
      drawImage(_source, left, top, width, height, _dx, _dy, targetWidth, targetHeight) {
        draws.push({ left, top, width, height, targetWidth, targetHeight, canvasWidth: canvas.width });
      },
    });
    return canvas;
  } };
  try {
    return { attempts: await readCardText(frame, layout, worker, worker), draws, frame };
  } finally {
    if (previous === undefined) delete globalThis.document;
    else globalThis.document = previous;
  }
}

test("the selected name crop keeps marks above and below a tight OCR line box", async () => {
  // Invented line box excludes upper/lower marks by 15/14 pixels. Their known
  // positions are acceptance bounds, not values calculated from the production crop.
  const { draws } = await read();
  const crop = draws[0];
  assert.ok(crop.top <= 145, "Keep upper vowel/tone pixels at y=145");
  assert.ok(crop.top + crop.height >= 194, "Keep lower marks at y=194");
  assert.ok(crop.top + crop.height < 215, "Keep the separate English row out of the name crop");
});

test("a small name line is enlarged enough for readable marks without unlimited width", async () => {
  const { draws } = await read({ row: line("นาย กิ่งแก้ว สมมติวงศ์", 350, 160, 490, 168) });
  const crop = draws[0];
  const renderedOriginalLineHeight = 8 * crop.targetHeight / crop.height;
  assert.ok(renderedOriginalLineHeight >= 32, "An 8px line should reach at least 32px before OCR");
  assert.ok(crop.targetWidth <= 1550 && crop.canvasWidth <= 1566);
});

test("a long name crop respects the existing width cap", async () => {
  const { draws } = await read({ row: line("นาย กิ่งแก้ว สมมติวงศ์", 20, 160, 980, 185) });
  assert.ok(draws[0].targetWidth <= 1550 && draws[0].canvasWidth <= 1566);
});

for (const title of ["นาย", "นางสาว", "นาง"]) {
  test(`name attempts omit ${title} while retaining Thai vowels and tone marks`, async () => {
    const { attempts } = await read({ recognized: `${title} กิ่งแก้ว สมมติวงศ์` });
    assert.equal(attempts.find(item => item.field === "name").fields.name, "กิ่งแก้ว สมมติวงศ์");
  });
}

test("expanded crops stay inside the canvas at the left edge", async () => {
  const { draws, frame } = await read({ row: line("นาย กิ่งแก้ว สมมติวงศ์", 0, 160, 500, 180) });
  for (const crop of draws) {
    assert.ok(crop.left >= 0 && crop.top >= 0 && crop.width > 0 && crop.height > 0);
    assert.ok(crop.left + crop.width <= frame.width && crop.top + crop.height <= frame.height);
  }
});

test("name localization changes leave the address attempt and ID fields separate", async () => {
  const { attempts } = await read();
  assert.equal(attempts.find(item => item.field === "address").fields.address, "99 ถนนสมมติ ตำบลทดสอบ");
  assert.ok(attempts.every(item => item.fields.taxId === ""));
});
