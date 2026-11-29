// Adapter for the preregistered engine-vote measurement. Uses the locked helpers; no formula of its own.
// node desktop/ocr-name-engine-vote-run.mjs votes WORK SEGMENTS.json DECISIONS.json VOTES.json
// node desktop/ocr-name-engine-vote-run.mjs check WORK SEGMENTS.json DECISIONS.json VOTES.json
// "votes" writes both rules' names from one capture and one candidate per image.
// "check" recomputes everything from the saved attempts and segments and compares. Importing runs nothing.
import { createHash } from "node:crypto";
import { readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { chooseCandidate, compete, loadParser } from "./ocr-name-value-trial.mjs";
import { chooseName } from "./ocr-name-engine-vote.mjs";

const sha = value => createHash("sha256").update(value).digest("hex");

export function computeRows(captured, segmented, decided, parser) {
  if (segmented.length !== captured.length || decided.length !== captured.length) {
    throw new Error("Every stage must cover every record");
  }
  // Matching duplicates in every stage would otherwise pass the order check.
  const ids = captured.map(row => row.id);
  if (!ids.every(id => typeof id === "string" && id) || new Set(ids).size !== ids.length) {
    throw new Error("Record IDs must be non-empty and unique");
  }
  return captured.map((row, index) => {
    const segments = segmented[index], decision = decided[index];
    if (segments.id !== row.id || decision.id !== row.id) throw new Error("Stages are out of order");
    const fields = parser.combineCardAttempts(row.scan.attempts, {}).fields;
    if (["name", "address", "taxId"].some(key => fields[key] !== row.scan.fields[key])) {
      throw new Error("The baseline replay differs");
    }
    const candidate = segments.error ? null
      : chooseCandidate(segments.segments ?? [], row.nameRow?.located === true, parser);
    const profileVote = candidate ? compete(row.scan.attempts, candidate, parser) : row.scan.fields.name;
    // The same reasons, in the same order, as the locked candidate step.
    const reason = segments.error ? "error" : !(segments.segments ?? []).length ? "noBoxes"
      : !candidate ? "noAcceptedLine" : null;
    if (decision.candidate !== (candidate?.name ?? "") || decision.confidence !== (candidate?.confidence ?? null) ||
        decision.combined !== profileVote || decision.reason !== reason) {
      throw new Error("The saved decision differs");
    }
    return { id: row.id, profileVote, engineVote: chooseName(row.scan.attempts, candidate, parser),
      error: decision.reason };
  });
}

async function run(mode, work, segmentsFile, decisionsFile, votesFile) {
  const parser = await loadParser();
  const capture = JSON.parse(await readFile(path.join(work, "capture.json"), "utf8"));
  const segments = await readFile(segmentsFile), decisions = await readFile(decisionsFile);
  const decided = JSON.parse(decisions);
  if (decided.segmentsSha256 !== sha(segments)) throw new Error("The decisions belong to other segments");
  const rows = computeRows(capture.rows, JSON.parse(segments).rows, decided.decisions, parser);
  const result = { decisionsSha256: sha(decisions), rows };
  if (mode === "votes") {
    await writeFile(votesFile, JSON.stringify(result), { flag: "wx" });
  } else if (JSON.stringify(JSON.parse(await readFile(votesFile, "utf8"))) !== JSON.stringify(result)) {
    throw new Error("The saved votes differ");
  }
  console.log(`${mode === "votes" ? "Voted on" : "Checked"} ${rows.length} records.`);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [mode, ...paths] = process.argv.slice(2);
  try {
    if (!["votes", "check"].includes(mode) || paths.length !== 4) throw new Error();
    await run(mode, ...paths);
  } catch {
    console.error("error: The vote step failed. Details are hidden; check the inputs.");
    process.exitCode = 1;
  }
}
