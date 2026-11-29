// Baseline measurements for the generated (invented) dataset only.
// node desktop/benchmark-ocr-synthetic.mjs text DATASET OUTPUT.json
// node desktop/benchmark-ocr-synthetic.mjs images DATASET EXE RESULTS.json
// "images" reads development and validation through benchmark-ocr.mjs; holdout is not offered.
import { spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import { readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

class Rejected extends Error {}
const check = (condition, message) => { if (!condition) throw new Rejected(message); };
const readJson = async filename => JSON.parse(await readFile(filename, "utf8"));

// Refuse anything the generator did not mark as invented, before any image is read.
async function requireSynthetic(dataset) {
  const metadata = await readJson(path.join(dataset, "dataset.json"));
  const cases = await readJson(path.join(dataset, "cases.json"));
  check(metadata.synthetic === true && Array.isArray(cases) && cases.length && cases.every(item => {
    const relative = path.relative(path.resolve(dataset), path.resolve(String(item.name)));
    return item.synthetic === true && item.origin === "invented" &&
      relative && !relative.startsWith("..") && !path.isAbsolute(relative);
  }), "Only generated synthetic datasets are accepted");
  return metadata;
}

// The same comparison as ocr_benchmark: Unicode NFKC, whitespace ignored.
const canonical = value => value.normalize("NFKC").replace(/\s+/g, "");

async function measureText(dataset, output) {
  const metadata = await requireSynthetic(dataset);
  const cases = await readJson(path.join(dataset, "text-cases.json"));
  check(cases.every(item => item.synthetic === true && item.origin === "invented"),
    "Only generated synthetic datasets are accepted");
  const ts = createRequire(new URL("../web/package.json", import.meta.url))("typescript");
  const source = await readFile(new URL("../web/src/lib/withholding-ocr.ts", import.meta.url), "utf8");
  const compiled = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022 },
  }).outputText;
  const parser = await import("data:text/javascript;base64," + Buffer.from(compiled).toString("base64"));
  const extract = {
    name: item => parser.extractNameLine(item.input, item.located === true),
    address: item => parser.extractAddressBlock(item.input),
    taxId: item => parser.readTaxIdLine(item.input),
  };
  const profile = { name: "nameLine", address: "addressBlock", taxId: "numberLine" };
  const categories = {};
  const total = { total: 0, value: 0, review: 0, both: 0 };
  for (const item of cases) {
    const value = extract[item.field](item);
    const fields = { name: "", address: "", taxId: "", [item.field]: value };
    const combined = parser.combineCardAttempts(
      [{ profile: profile[item.field], field: item.field, confidence: 90, fields }], {});
    // readCard always asks for review of name and address.
    const review = item.field !== "taxId" || combined.review.includes("taxId");
    const valueMatch = canonical(value) === canonical(item.expected.value);
    const reviewMatch = review === item.expected.review;
    for (const counts of [categories[item.category] ??= { total: 0, value: 0, review: 0, both: 0 }, total]) {
      counts.total++;
      counts.value += valueMatch;
      counts.review += reviewMatch;
      counts.both += valueMatch && reviewMatch;
    }
  }
  const report = { synthetic: true, seed: metadata.seed, total, categories };
  await writeFile(output, JSON.stringify(report, null, 2), { flag: "wx" });
  console.log(JSON.stringify(report, null, 2));
}

const [mode, dataset, ...rest] = process.argv.slice(2);
try {
  if (mode === "text" && dataset && rest.length === 1) {
    await measureText(dataset, rest[0]);
  } else if (mode === "images" && dataset && rest.length === 2) {
    await requireSynthetic(dataset);
    const runner = fileURLToPath(new URL("./benchmark-ocr.mjs", import.meta.url));
    process.exitCode = spawnSync(process.execPath, [runner, dataset, ...rest], { stdio: "inherit" }).status ?? 1;
  } else {
    throw new Rejected("Expected: text DATASET OUTPUT.json, or images DATASET EXE RESULTS.json");
  }
} catch (error) {
  console.error("error: " + (error instanceof Rejected ? error.message : "Synthetic benchmark failed"));
  process.exitCode = 1;
}
