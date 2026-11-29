import { PSM, type Page, type Rectangle, type Worker } from "tesseract.js";
import {
  addressEndsBefore, asciiDigits, extractAddressBlock, extractNameLine, hasNameAnchor, looksLikeAddressLine,
  type CardAttempt,
} from "@/lib/withholding-ocr";

type Box = { x0: number; y0: number; x1: number; y1: number };
type TextRow = { text: string; box: Box; score: number };

function rowsOf(page: Page, canvas: HTMLCanvasElement): TextRow[] {
  if (Math.abs(page.rotateRadians ?? 0) > .035) return [];
  const lines = page.blocks?.flatMap(block => block.paragraphs.flatMap(paragraph => paragraph.lines)) || [];
  const groups: typeof lines[] = [];
  for (const line of lines.toSorted((a, b) => a.bbox.y0 - b.bbox.y0)) {
    if (line.bbox.x0 >= canvas.width * .90 || line.bbox.y0 >= canvas.height * .87) continue;
    const center = (line.bbox.y0 + line.bbox.y1) / 2;
    const group = groups.find(row => {
      const { y0, y1 } = row[0].bbox;
      return Math.abs(center - (y0 + y1) / 2) < .42 * Math.min(y1 - y0, line.bbox.y1 - line.bbox.y0);
    });
    if (group) group.push(line);
    else groups.push([line]);
  }
  return groups.map(group => ({
    text: group.toSorted((a, b) => a.bbox.x0 - b.bbox.x0).map(line => line.text.trim()).join(" "),
    box: {
      x0: Math.min(...group.map(line => line.bbox.x0)),
      y0: Math.min(...group.map(line => line.bbox.y0)),
      x1: Math.max(...group.map(line => line.bbox.x1)),
      y1: Math.max(...group.map(line => line.bbox.y1)),
    },
    score: Math.min(...group.map(line => line.confidence)),
  }));
}

function bounds(canvas: HTMLCanvasElement, box: Box): Rectangle {
  const left = Math.max(0, Math.floor(box.x0));
  const top = Math.max(0, Math.floor(box.y0));
  return { left, top, width: Math.min(canvas.width, Math.ceil(box.x1)) - left, height: Math.min(canvas.height, Math.ceil(box.y1)) - top };
}

function expanded(box: Box, xRatio: number, yRatio: number): Box {
  const height = box.y1 - box.y0;
  return { x0: box.x0 - height * xRatio, x1: box.x1 + height * xRatio, y0: box.y0 - height * yRatio, y1: box.y1 + height * yRatio };
}

const englishNameLabel = /(?:^|\s)(?:name|last\s*name)\b/i;

// OCR line boxes can leave out Thai marks above and below, so pad them but stop before the English name row.
function nameBox(row: Box, englishRows: (TextRow | undefined)[]): Box {
  const box = expanded(row, 1.1, .75);
  const below = englishRows.flatMap(english => english && english.box.y0 >= row.y1 ? [english.box.y0] : []);
  return { ...box, y1: Math.min(box.y1, ...below) };
}

function nameCandidate(rows: TextRow[], frame: HTMLCanvasElement) {
  const idRow = rows.find(row => asciiDigits(row.text).replace(/\D/g, "").length >= 10 && row.box.y0 < frame.height * .32);
  const englishName = rows.find(row => englishNameLabel.test(row.text) && row.box.y0 > frame.height * .18);
  const top = idRow ? idRow.box.y0 + frame.height * .022 : frame.height * .16;
  const bottom = Math.min(englishName?.box.y0 ?? frame.height, frame.height * .42);
  const hints = rows.filter(row => row.box.y0 >= frame.height * .13 && row.box.y0 < frame.height * .47)
    .map(row => {
      const anchor = hasNameAnchor(row.text);
      const possibleLabel = /ชื่อ|ช[ื่ีอ]+\s*ตัว/.test(row.text) && !/วัน\s*(?:ออก|หมด|เกิด)/.test(row.text);
      const positioned = row.box.y0 >= top && row.box.y0 < bottom && Boolean(idRow || englishName);
      const name = extractNameLine(row.text, positioned);
      const rank = row.score + (anchor ? 55 : possibleLabel ? 36 : 0) + (positioned ? 20 : 0) -
        150 * Math.abs(row.box.y0 / frame.height - .265);
      return { row, name, rank, anchor, possibleLabel, positioned };
    }).filter(hint => hint.name || hint.anchor || hint.possibleLabel ||
      (hint.positioned && (hint.row.text.match(/[ก-ฮ]/g) || []).length >= 4))
    .sort((a, b) => b.rank - a.rank);
  return { hint: hints[0], englishName };
}

function addressRows(rows: TextRow[], frameHeight: number) {
  const start = rows.findIndex(row => row.box.y0 > frameHeight * .42 && looksLikeAddressLine(row.text));
  if (start < 0) return [];
  const selected = [rows[start]];
  for (const row of rows.slice(start + 1, start + 4)) {
    const previous = selected.at(-1)!;
    if (row.box.y0 > frameHeight * .81 || row.box.y0 - previous.box.y1 > frameHeight * .065 || addressEndsBefore(row.text)) break;
    selected.push(row);
  }
  return selected;
}

async function readRegion(canvas: HTMLCanvasElement, rectangle: Rectangle, mode: PSM, worker: Worker, lineHeight?: number) {
  const sample = document.createElement("canvas");
  // A known small line is enlarged toward 48px (at most 6x); other regions stay at 2x or less.
  const zoom = lineHeight ? Math.min(6, Math.max(2, 48 / lineHeight)) : 2;
  const scale = Math.min(zoom, 1550 / rectangle.width);
  sample.width = Math.round(rectangle.width * scale) + 16;
  sample.height = Math.round(rectangle.height * scale) + 16;
  const context = sample.getContext("2d")!;
  context.fillStyle = "white";
  context.fillRect(0, 0, sample.width, sample.height);
  context.drawImage(canvas, rectangle.left, rectangle.top, rectangle.width, rectangle.height, 8, 8, sample.width - 16, sample.height - 16);
  await worker.setParameters({ tessedit_pageseg_mode: mode, tessedit_char_whitelist: "" });
  return (await worker.recognize(sample, { rotateAuto: true })).data;
}

export async function readCardText(canvas: HTMLCanvasElement, layout: Page, worker: Worker, bilingual: Worker) {
  await worker.setParameters({ tessedit_pageseg_mode: PSM.SPARSE_TEXT, tessedit_char_whitelist: "" });
  const thaiLayout = (await worker.recognize(canvas, { rotateAuto: true }, { text: true, blocks: true })).data;
  const thaiRows = rowsOf(thaiLayout, canvas);
  const rows = thaiRows.length ? thaiRows : rowsOf(layout, canvas);
  const attempts: CardAttempt[] = [];
  {
    const { hint: name, englishName } = nameCandidate(rows, canvas);
    const band = {
      x0: canvas.width * .16, y0: canvas.height * .17, x1: canvas.width * .87, y1: canvas.height * .39,
    };
    // The bilingual layout also locates the English row when the Thai-only pass misses it.
    const box = name ? nameBox(name.row.box,
      [englishName, rowsOf(layout, canvas).find(row => englishNameLabel.test(row.text) && row.box.y0 >= name.row.box.y1)]) : band;
    const lineHeight = name ? name.row.box.y1 - name.row.box.y0 : undefined;
    const { text, confidence } = await readRegion(canvas, bounds(canvas, box), name ? PSM.SINGLE_LINE : PSM.SPARSE_TEXT, worker, lineHeight);
    const lines = text.split("\n");
    let anchored = lines.map(value => extractNameLine(value, false)).find(Boolean);
    let anchoredConfidence = confidence;
    if (!anchored && name) {
      // A tight line may lose the name heading or an accent. Recheck the upper card as a block.
      const broad = await readRegion(canvas, bounds(canvas, band), PSM.SPARSE_TEXT, worker);
      anchored = broad.text.split("\n").map(value => extractNameLine(value, false)).find(Boolean);
      anchoredConfidence = broad.confidence;
    }
    if (!anchored) {
      const reread = await readRegion(canvas, bounds(canvas, band), PSM.SPARSE_TEXT, bilingual);
      anchored = reread.text.split("\n").map(value => extractNameLine(value, false)).find(Boolean);
      anchoredConfidence = reread.confidence;
    }
    let focused = "";
    let focusedConfidence = 0;
    if (!anchored && name && (name.positioned || name.possibleLabel || name.anchor)) {
      const focus = { ...box, x0: Math.max(box.x0, englishName ? englishName.box.x0 - canvas.width * .028 : canvas.width * .32) };
      if (focus.x1 - focus.x0 > canvas.width * .15) {
        const second = await readRegion(canvas, bounds(canvas, focus), PSM.SINGLE_LINE, worker, lineHeight);
        focused = extractNameLine(second.text, true);
        focusedConfidence = second.confidence;
      }
    }
    const line = anchored || focused || lines.map(value => extractNameLine(value, !!name?.positioned || !!name?.anchor)).find(Boolean) || "";
    const candidate = line || name?.name || "";
    attempts.push({
      profile: "nameLine", field: "name", confidence: anchored ? anchoredConfidence : focused ? focusedConfidence : line ? confidence : (name?.row.score ?? 0),
      fields: { name: candidate, address: "", taxId: "" },
    });
  }
  {
    const selected = addressRows(rows, canvas.height);
    const box = selected.length ? {
      x0: Math.max(canvas.width * .04, Math.min(...selected.map(row => row.box.x0)) - canvas.width * .055),
      y0: selected[0].box.y0 - canvas.height * .025,
      x1: Math.max(canvas.width * .87, ...selected.map(row => row.box.x1)),
      y1: Math.min(canvas.height * .84, selected.at(-1)!.box.y1 + canvas.height * .043),
    } : { x0: canvas.width * .065, y0: canvas.height * .52, x1: canvas.width * .92, y1: canvas.height * .80 };
    const { text, confidence } = await readRegion(canvas, bounds(canvas, box), PSM.SINGLE_BLOCK, worker);
    const block = extractAddressBlock(text);
    const candidate = block || extractAddressBlock(selected.map(row => row.text).join("\n"));
    attempts.push({
      profile: "addressBlock", field: "address",
      confidence: block ? confidence : Math.min(...(selected.length ? selected.map(row => row.score) : [0])),
      fields: { name: "", address: candidate, taxId: "" },
    });
  }
  return attempts;
}
