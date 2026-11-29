// Experiment only: choose a name candidate from PaddleOCR text segments and let it compete.
// node desktop/ocr-name-value-trial.mjs WORK SEGMENTS.json DECISIONS.json
// Uses the application's own extractNameLine, withoutCardTitle and combineCardAttempts unchanged.
//
// Rules, fixed before measuring:
//   lines      boxes whose vertical centre lies above the bottom of a line's first box, left to right
//   label      a segment with ชื่อ or สกุล and no title is dropped; with a title it stays ("merged")
//   located    the line had a label segment, or the app located this crop's name row
//   candidate  first line with a title or label that the filter accepts, else the first accepted line
//   confidence lowest recognition score among the used segments, times 100
//   competition combineCardAttempts([...baseline attempts, candidate as nameLine], {}).fields.name
//   fallback   no segment, error or no accepted line keeps the baseline
import { createHash } from "node:crypto";
import { createRequire } from "node:module";
import { readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const repository = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const sha = value => createHash("sha256").update(value).digest("hex");
const heading = /ชื่อ|สกุล/;
const title = /นาย|นาง|เด็ก|น\s*\.\s*ส/;

export function segmentKind(text) {
  return heading.test(text) ? (title.test(text) ? "merged" : "label") : "value";
}

export function groupLines(segments) {
  const lines = [];
  const centre = item => (item.box[1] + item.box[3]) / 2;
  for (const segment of [...segments].sort((a, b) => centre(a) - centre(b))) {
    const line = lines.at(-1);
    if (line && centre(segment) < line[0].box[3]) line.push(segment);
    else lines.push([segment]);
  }
  return lines.map(line => line.sort((a, b) => a.box[0] - b.box[0]));
}

export function chooseCandidate(segments, cropLocated, parser) {
  const options = groupLines(segments).map(line => {
    const used = line.filter(item => segmentKind(item.text) !== "label");
    const text = used.map(item => item.text).join(" ");
    const labelled = line.some(item => segmentKind(item.text) !== "value");
    const name = used.length ? parser.withoutCardTitle(parser.extractNameLine(text, labelled || cropLocated)) : "";
    return { name, anchored: labelled || parser.hasNameAnchor(text),
      confidence: used.length ? 100 * Math.min(...used.map(item => item.score)) : 0 };
  }).filter(option => option.name);
  const chosen = options.find(option => option.anchored) ?? options[0];
  return chosen ? { name: chosen.name, confidence: chosen.confidence } : null;
}

export function compete(baselineAttempts, candidate, parser) {
  const attempt = { profile: "nameLine", field: "name", confidence: candidate.confidence,
    fields: { name: candidate.name, address: "", taxId: "" } };
  return parser.combineCardAttempts([...baselineAttempts, attempt], {}).fields.name;
}

export async function loadParser() {
  const ts = createRequire(new URL("../web/package.json", import.meta.url))("typescript");
  const source = await readFile(path.join(repository, "web/src/lib/withholding-ocr.ts"), "utf8");
  const compiled = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 },
  }).outputText;
  return import("data:text/javascript;base64," + Buffer.from(compiled).toString("base64"));
}

async function run(work, segmentsFile, output) {
  const parser = await loadParser();
  const capture = JSON.parse(await readFile(path.join(work, "capture.json"), "utf8"));
  const bytes = await readFile(segmentsFile);
  const read = new Map(JSON.parse(bytes).rows.map(row => [row.id, row]));
  // The production combination must reproduce every saved baseline field before it is used.
  for (const row of capture.rows) {
    const fields = parser.combineCardAttempts(row.scan.attempts, {}).fields;
    if (["name", "address", "taxId"].some(field => fields[field] !== row.scan.fields[field]) || !read.has(row.id)) {
      throw new Error("The baseline replay differs");
    }
  }
  const decisions = capture.rows.map(row => {
    const result = read.get(row.id);
    const segments = result.segments ?? [];
    const candidate = result.error ? null : chooseCandidate(segments, row.nameRow?.located === true, parser);
    const reason = result.error ? "error" : !segments.length ? "noBoxes" : !candidate ? "noAcceptedLine" : null;
    return { id: row.id, reason, candidate: candidate?.name ?? "", confidence: candidate?.confidence ?? null,
      combined: candidate ? compete(row.scan.attempts, candidate, parser) : row.scan.fields.name,
      kinds: segments.map(item => segmentKind(item.text)) };
  });
  await writeFile(output, JSON.stringify({ segmentsSha256: sha(bytes), replayEqualsBaseline: decisions.length,
    decisions }), { flag: "wx" });
  console.log(`Replay matched ${decisions.length}; candidates for ${decisions.filter(d => d.candidate).length} images.`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [work, segments, output, ...extra] = process.argv.slice(2);
  try {
    if (!work || !segments || !output || extra.length) throw new Error();
    await run(work, segments, output);
  } catch {
    console.error("error: The candidate step failed. Details are hidden; check the inputs and use a new output.");
    process.exitCode = 1;
  }
}
