import { createWorker, OEM, PSM, type Page, type Rectangle, type Worker } from "tesseract.js";
import {
  asciiDigits, cardFields, combineCardAttempts, parseCard, profileScore, readTaxIdLine, validCardChecksum,
  type CardAttempt, type ScanProfile, type ScanStats,
} from "@/lib/withholding-ocr";
import { locateCard } from "./card-frame";
import { readCardText } from "./card-text";

let ready: Promise<Worker> | undefined;
let thaiReady: Promise<Worker> | undefined;

function startWorker(languages = ["tha", "eng"]) {
  const assets = new URL("./ocr/", window.location.href);
  return createWorker(languages, OEM.LSTM_ONLY, {
    workerPath: new URL("worker.min.js", assets).href,
    corePath: assets.href,
    langPath: assets.href.replace(/\/$/, ""),
    workerBlobURL: false,
    cacheMethod: "none",
  });
}

type Orientation = "original" | "contrast" | "right" | "left" | "upsideDown";
type CardLayout = { canvas: HTMLCanvasElement; data: Page };

function cardCanvas(image: ImageBitmap | HTMLCanvasElement, profile: Orientation) {
  const quarterTurn = profile === "right" || profile === "left";
  const upsample = profile === "original" ? 1 : Math.max(1, 650 / Math.min(image.width, image.height));
  const scale = Math.min(2100 / Math.max(image.width, image.height), upsample);
  const width = Math.max(1, Math.round(image.width * scale));
  const height = Math.max(1, Math.round(image.height * scale));
  const canvas = document.createElement("canvas");
  canvas.width = quarterTurn ? height : width;
  canvas.height = quarterTurn ? width : height;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("เปิดรูปไม่ได้");
  context.fillStyle = "white";
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.translate(canvas.width / 2, canvas.height / 2);
  const turns = { original: 0, contrast: 0, right: 1, left: -1, upsideDown: 2 };
  context.rotate(turns[profile] * Math.PI / 2);
  if (profile !== "original") context.filter = "grayscale(1) contrast(1.4)";
  context.drawImage(image, -width / 2, -height / 2, width, height);
  return canvas;
}

function numberBand(page: Page, { width, height }: HTMLCanvasElement): { rectangle: Rectangle; singleLine: boolean } {
  const lines = page.blocks?.flatMap(block => block.paragraphs.flatMap(paragraph => paragraph.lines)) || [];
  const candidates = lines.filter(line => line.bbox.y0 >= height * .08 && line.bbox.y1 <= height * .49).map(line => {
    const words = line.words.filter(word => /^[0-9OIl. -]+$/.test(asciiDigits(word.text)));
    const digits = words.map(word => word.text).join("").replace(/[^0-9๐-๙]/g, "").length;
    return { words, digits };
  }).filter(line => line.digits >= 8).sort((a, b) => b.digits - a.digits);
  if (candidates.length && Math.abs(page.rotateRadians ?? 0) < .015) {
    const boxes = candidates[0].words.map(word => word.bbox);
    const top = Math.min(...boxes.map(box => box.y0));
    const bottom = Math.max(...boxes.map(box => box.y1));
    const lineHeight = bottom - top;
    const x = Math.max(0, Math.floor(Math.min(...boxes.map(box => box.x0)) - lineHeight * 2));
    const y = Math.max(0, Math.floor(top - lineHeight * .45));
    const right = Math.min(width, Math.ceil(Math.max(...boxes.map(box => box.x1)) + lineHeight * 2));
    return { rectangle: { left: x, top: y, width: right - x, height: Math.min(height, Math.ceil(bottom + lineHeight * .45)) - y }, singleLine: true };
  }
  return {
    rectangle: { left: Math.floor(width * .05), top: Math.floor(height * .10), width: Math.floor(width * .90), height: Math.floor(height * .30) },
    singleLine: false,
  };
}

async function scanFramedTaxId(frames: HTMLCanvasElement[], attempts: CardAttempt[], stats: ScanStats): Promise<CardLayout | undefined> {
  if (!frames.length) return;
  const worker = await (ready ??= startWorker());
  const methods: ["card" | "cardContrast", PSM][] = [["card", PSM.SPARSE_TEXT], ["cardContrast", PSM.SINGLE_BLOCK]];
  methods.sort(([first], [second]) => profileScore(stats, second, "taxId") - profileScore(stats, first, "taxId"));
  const record = (profile: ScanProfile, taxId: string, confidence: number) => {
    attempts.push({ profile, confidence, fields: { name: "", address: "", taxId }, field: "taxId" });
    return Boolean(taxId);
  };
  for (const frame of frames) {
    const directions: Orientation[] = frame.width >= frame.height ? ["original", "upsideDown"] : ["right", "left"];
    for (const direction of directions) {
      const canvas = direction === "original" ? frame : cardCanvas(frame, direction);
      let found: CardLayout | undefined;
      for (const [method, mode] of methods) {
        const improved = method === "cardContrast" ? cardCanvas(canvas, "contrast") : canvas;
        await worker.setParameters({ tessedit_pageseg_mode: mode, tessedit_char_whitelist: "" });
        const { data } = await worker.recognize(improved, { rotateAuto: true }, { text: true, blocks: true });
        const cardId = parseCard(data.text).taxId;
        const cardFound = record(method, validCardChecksum(cardId) ? cardId : "", data.confidence);
        const { rectangle, singleLine } = numberBand(data, improved);
        await worker.setParameters({
          tessedit_pageseg_mode: singleLine ? PSM.SINGLE_LINE : PSM.SPARSE_TEXT,
          tessedit_char_whitelist: "0123456789",
        });
        const { data: number } = await worker.recognize(improved, { rectangle }, { text: true });
        const lineFound = record("numberLine", readTaxIdLine(number.text), number.confidence);
        if (cardFound || lineFound) found = { canvas: improved, data };
        if (found && !combineCardAttempts(attempts, stats).review.includes("taxId")) return found;
      }
      if (found) return found; // Keep a single reading as a suggestion, with the review flag.
    }
  }
}

async function findLayout(frames: HTMLCanvasElement[], taxId: string): Promise<CardLayout | undefined> {
  const worker = await (ready ??= startWorker());
  await worker.setParameters({ tessedit_pageseg_mode: PSM.SPARSE_TEXT, tessedit_char_whitelist: "" });
  let best: CardLayout | undefined;
  let bestScore = 0;
  for (const frame of frames) {
    const directions: Orientation[] = frame.width >= frame.height ? ["original", "upsideDown"] : ["right", "left"];
    for (const direction of directions) {
      const canvas = direction === "original" ? frame : cardCanvas(frame, direction);
      const { data } = await worker.recognize(canvas, { rotateAuto: true }, { text: true, blocks: true });
      const id = parseCard(data.text).taxId;
      const labelled = /ชื่อ|ที่\s*อยู่|(?:^|\s)Name\b/i.test(data.text);
      const sameId = Boolean(taxId && taxId === id);
      if (sameId && labelled) return { canvas, data };
      const thai = (data.text.match(/[ก-ฮ]/g) || []).length;
      const score = Math.min(150, thai) + data.confidence + (sameId ? 90 : validCardChecksum(id) ? 45 : 0) + (labelled ? 35 : 0);
      if (score > bestScore) {
        best = { canvas, data };
        bestScore = score;
      }
    }
  }
  return best;
}

export async function readCard(image: File, stats: ScanStats) {
  const bitmap = await createImageBitmap(image);
  try {
    const attempts: CardAttempt[] = [];
    let lastError: unknown;
    const readiness = (profile: ScanProfile) => cardFields.reduce((score, field) => score + profileScore(stats, profile, field), 0);
    const preferred: Orientation[] = ["original", "contrast"];
    preferred.sort((a, b) => readiness(b) - readiness(a));
    const rotations: Orientation[] = bitmap.height > bitmap.width ? ["right", "left", "upsideDown"] : ["upsideDown", "right", "left"];
    rotations.sort((a, b) => readiness(b) - readiness(a));
    for (const profile of [...preferred, ...rotations]) {
      try {
        const worker = await (ready ??= startWorker());
        // Tesseract corrects slight tilt; the other rotations cover photos where the card is on its side.
        await worker.setParameters({ tessedit_pageseg_mode: profile === "contrast" ? PSM.AUTO : PSM.SPARSE_TEXT, tessedit_char_whitelist: "" });
        const { data } = await worker.recognize(cardCanvas(bitmap, profile), { rotateAuto: true });
        attempts.push({ profile, fields: parseCard(data.text), confidence: data.confidence });
      } catch (error) {
        lastError = error;
        const failed = ready;
        ready = undefined;
        if (failed) await failed.then(worker => worker.terminate()).catch(() => {});
        continue;
      }
      const result = combineCardAttempts(attempts, stats);
      // Once all fields are present with a valid ID, alternative readings are handled in the review form.
      if (attempts.length >= 2 && result.review.every(field => field !== "taxId") &&
          result.fields.name && result.fields.address) break;
    }
    const preliminary = combineCardAttempts(attempts, stats);
    try {
      const frames = await locateCard(bitmap);
      const numLayout = preliminary.review.includes("taxId") ? await scanFramedTaxId(frames, attempts, stats) : undefined;
      if (frames.length) {
        const layout = numLayout ?? await findLayout(frames, preliminary.fields.taxId);
        if (layout) {
          const worker = await (thaiReady ??= startWorker(["tha"]));
          attempts.push(...await readCardText(layout.canvas, layout.data, worker, await (ready ??= startWorker())));
        }
      }
    } catch (error) {
      lastError = error;
      const failed = thaiReady;
      thaiReady = undefined;
      if (failed) await failed.then(worker => worker.terminate()).catch(() => {});
    }
    if (!attempts.length) throw lastError || new Error("อ่านรูปไม่สำเร็จ");
    const result = combineCardAttempts(attempts, stats);
    // Even a confident whole-photo read can confuse Thai letters or miss part of the address.
    return { ...result, review: cardFields.filter(field => field !== "taxId" || result.review.includes(field)) };
  } finally {
    bitmap.close();
  }
}
