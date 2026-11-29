"""Offline explanation of the saved name competition (synthetic development only).

python -m desktop.ocr_name_competition_analysis DATASET WORK TRIAL DETAILS.json REPORT.json

Reads JSON and source text only: no image, crop or model is opened and nothing is read again, so
image bytes are not revalidated. The trial's config.json predates a later guard fix; it is checked
against the saved results, not relocked. Needs Node on PATH for the production replay.
"""
from collections import Counter
import json
from pathlib import Path
import re
import statistics
import subprocess
import sys
import unicodedata

from desktop.ocr_benchmark import canonical
from desktop.ocr_engine_compare import digest
from desktop.ocr_name_error_analysis import NEAR, edits, kind_of

REPOSITORY = Path(__file__).resolve().parents[1]
PARSER = "web/src/lib/withholding-ocr.ts"
RULES = "desktop/ocr-name-value-trial.mjs"
# The whitespace JavaScript's \s removes, as in the application's agreement comparison.
JS_SPACE = re.compile(r"[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+")

# Uses the trial's own candidate and competition functions and the application's parser.
REPLAY = r"""
(async () => {
  const fs = require("node:fs");
  const trial = await import(require("node:url").pathToFileURL("desktop/ocr-name-value-trial.mjs").href);
  const parser = await trial.loadParser();
  const compact = value => value.normalize("NFC").replace(/\s+/g, "");
  // The name score inside combineCardAttempts, listed per attempt. Array sort is stable, as there.
  const scored = attempts => {
    const value = item => parser.withoutCardTitle(item.fields.name);
    return attempts.map((item, index) => {
      if (!value(item)) return null;
      const agreeing = new Set(attempts.filter(other => compact(value(other)) === compact(value(item)))
        .map(other => other.profile)).size;
      return { index, profile: item.profile, confidence: item.confidence, agreeing, value: value(item),
        score: item.confidence + 10 * agreeing + 30 * parser.profileScore({}, item.profile, "name") };
    }).filter(Boolean).sort((a, b) => b.score - a.score);
  };
  const rows = JSON.parse(fs.readFileSync(0, "utf8"));
  process.stdout.write(JSON.stringify(rows.map(row => {
    const candidate = row.error ? null : trial.chooseCandidate(row.segments, row.located, parser);
    const appended = candidate ? [...row.attempts, { profile: "nameLine", field: "name",
      confidence: candidate.confidence, fields: { name: candidate.name, address: "", taxId: "" } }] : row.attempts;
    return { candidate, baselineFields: parser.combineCardAttempts(row.attempts, {}).fields,
      combined: candidate ? trial.compete(row.attempts, candidate, parser) : null,
      before: scored(row.attempts), after: scored(appended), appendedIndex: candidate ? row.attempts.length : null };
  })));
})();
"""


def replay(rows):
    done = subprocess.run(["node", "-e", REPLAY], cwd=REPOSITORY, input=json.dumps(rows).encode("utf-8"),
                          capture_output=True, check=True)
    return json.loads(done.stdout.decode("utf-8"))


def load(dataset, work, trial):
    paths = {name: work / name for name in ("plan.json", "capture.json", "crops.json")}
    paths.update({name: trial / name for name in ("config.json", "segments.json", "decisions.json")})
    paths.update({name: dataset / name for name in ("cases.json", "dataset.json")})
    raw = {name: path.read_bytes() for name, path in paths.items()}
    data = {name: json.loads(value.decode("utf-8")) for name, value in raw.items()}
    plan, config, ledger = data["plan.json"], data["config.json"], data["crops.json"]
    chained = (
        data["dataset.json"].get("synthetic") is True
        and data["capture.json"].get("synthetic") is True
        and dataset.resolve() == Path(plan["dataset"]).resolve()
        and all(plan["sources"][name] == digest(raw[name]) for name in ("cases.json", "dataset.json"))
        and ledger["planSha256"] == digest(raw["plan.json"]) and ledger["captureSha256"] == digest(raw["capture.json"])
        and all(config["inputSha256"][name] == digest(raw[name]) for name in ("plan.json", "capture.json", "crops.json"))
        and data["segments.json"]["configSha256"] == digest(raw["config.json"])
        and data["decisions.json"]["segmentsSha256"] == digest(raw["segments.json"])
        and all(config["codeSha256"][name] == digest((REPOSITORY / name).read_bytes()) for name in (PARSER, RULES)))
    if not chained:
        raise ValueError("The saved results do not belong together")
    ids = [entry["id"] for entry in plan["entries"]]
    cases = {case["id"]: case for case in data["cases.json"]}
    orders = ([row["id"] for row in data["capture.json"]["rows"]], [row["id"] for row in data["segments.json"]["rows"]],
              [row["id"] for row in data["decisions.json"]["decisions"]])
    development = {key for key, case in cases.items() if case["split"] == "development"}
    if (len(ids) != len(set(ids)) or len(cases) != len(data["cases.json"]) or set(ids) != development
            or any(order != ids for order in orders) or any(cases[key]["synthetic"] is not True for key in ids)):
        raise ValueError("Records must be the planned synthetic development set, complete and unique")
    return data, cases, {name: digest(value) for name, value in raw.items()}


def analyse(dataset, work, trial):
    data, cases, hashes = load(dataset, work, trial)
    capture, segments = data["capture.json"]["rows"], data["segments.json"]["rows"]
    decisions = data["decisions.json"]["decisions"]
    results = replay([{"attempts": row["scan"]["attempts"], "segments": read.get("segments", []),
                       "error": read.get("error"), "located": (row["nameRow"] or {}).get("located") is True}
                      for row, read in zip(capture, segments)])
    if len(results) != len(capture):  # zip would silently drop records.
        raise ValueError("The replay does not reproduce the saved results")
    records = []
    for row, decision, result in zip(capture, decisions, results):
        saved = row["scan"]["fields"]
        candidate = result["candidate"]
        combined = result["combined"] if candidate else saved["name"]
        winner = lambda options: options[0]["value"] if options else ""
        if (result["baselineFields"] != saved or (candidate["name"] if candidate else "") != decision["candidate"]
                or (candidate and abs(candidate["confidence"] - decision["confidence"]) > 1e-9)
                or combined != decision["combined"] or winner(result["before"]) != saved["name"]
                or (candidate and winner(result["after"]) != combined)):
            raise ValueError("The replay does not reproduce the saved results")
        target = canonical(cases[row["id"]]["cardExpected"]["name"])
        text = decision["candidate"]
        distance = len(edits(canonical(text), target)) if text else None
        candidate_class = ("none" if not text else "exact" if canonical(text) == target
                           else "near" if distance <= NEAR else "otherWrong")
        if decision["reason"]:
            outcome = decision["reason"]
        elif canonical(combined) != canonical(text):
            outcome = "lostCompetition"
        elif canonical(text) == canonical(saved["name"]):
            outcome = "sameAsBaseline"
        else:
            outcome = "replacedBaseline"
        records.append({
            "id": row["id"], "target": target, "outcome": outcome, "candidateClass": candidate_class,
            "baselineExact": canonical(saved["name"]) == target, "finalExact": canonical(combined) == target,
            "baselineName": saved["name"], "candidateName": text, "finalName": combined,
            "before": result["before"], "after": result["after"], "appendedIndex": result["appendedIndex"]})
    return records, hashes


def spread(values):
    values = [value for value in values if value is not None]
    if not values:
        return None
    return {"min": round(min(values), 2), "median": round(statistics.median(values), 2), "max": round(max(values), 2)}


def compact(value):
    """Production's agreement key: NFC without whitespace. Not NFKC."""
    return JS_SPACE.sub("", unicodedata.normalize("NFC", value))


def contest(item):
    """The winning text against the candidate's text, or against the best other text if the candidate won."""
    after = item["after"]
    winner = after[0]
    added = next(option for option in after if option["index"] == item["appendedIndex"])
    differs = lambda option: compact(option["value"]) != compact(winner["value"])
    if not differs(added):
        loser = next((option for option in after if differs(option)), None)
    else:
        loser = added
    before = {option["index"]: option["agreeing"] for option in item["before"]}
    return {"winner": winner, "candidate": added, "opponent": loser, "margin": loser and winner["score"] - loser["score"],
            "ties": sum(differs(option) and abs(option["score"] - winner["score"]) < 1e-9 for option in after),
            "agreementChanged": any(before[o["index"]] != o["agreeing"] for o in after if o["index"] in before)}


def describe(group):
    if not group:
        return {"images": 0}
    duels = [contest(item) for item in group]
    tally = lambda values: {str(key): count for key, count in sorted(Counter(values).items(), key=lambda p: str(p[0]))}
    source = lambda item, option: ("paddleNameLine" if option["index"] == item["appendedIndex"]
                                   else "tesseractNameLine" if option["profile"] == "nameLine" else option["profile"])

    def mark_differences(side):
        found = Counter()
        for item in group:
            for operation, expected, actual in edits(canonical(item[side]), item["target"]):
                found[f"{operation} {kind_of(expected or actual)}"] += 1
        return dict(sorted(found.items()))

    return {
        "images": len(group),
        "candidateClass": tally(item["candidateClass"] for item in group),
        "baselineExact": sum(item["baselineExact"] for item in group),
        "winnerSource": tally(source(i, d["winner"]) for i, d in zip(group, duels)),
        "winnerConfidence": spread(d["winner"]["confidence"] for d in duels),
        "winnerAgreeingProfiles": tally(d["winner"]["agreeing"] for d in duels),
        "winnerScore": spread(d["winner"]["score"] for d in duels),
        "candidateMinSegmentConfidence": spread(d["candidate"]["confidence"] for d in duels),
        "candidateAgreeingProfiles": tally(d["candidate"]["agreeing"] for d in duels),
        "candidateScore": spread(d["candidate"]["score"] for d in duels),
        "winningMargin": spread(d["margin"] for d in duels),
        "imagesWithNoOtherText": sum(d["margin"] is None for d in duels),
        "opponentAgreeingProfiles": tally(d["opponent"]["agreeing"] for d in duels if d["opponent"]),
        "opponentConfidence": spread(d["opponent"] and d["opponent"]["confidence"] for d in duels),
        "candidateHadHigherRawConfidenceButLost": sum(
            compact(d["winner"]["value"]) != compact(d["candidate"]["value"]) and d["candidate"]["confidence"] > d["winner"]["confidence"]
            for d in duels),
        "imagesWithTiedTopScore": sum(d["ties"] > 0 for d in duels),
        "imagesWhereAppendingChangedAgreement": sum(d["agreementChanged"] for d in duels),
        "baselineTextErrors": mark_differences("baselineName"),
        "candidateTextErrors": mark_differences("candidateName"),
    }


def summarise(records, hashes):
    with_candidate = [item for item in records if item["appendedIndex"] is not None]
    lost_name = [i for i in records if i["baselineExact"] and not i["finalExact"]]
    rejected = [i for i in records if i["outcome"] == "lostCompetition"]
    wrong_with_correct = [i for i in records if not i["baselineExact"] and i["candidateClass"] == "exact"]
    count = lambda values: dict(sorted(Counter(values).items()))
    paddle, tesseract = [], []
    for item in with_candidate:
        for option in item["after"]:
            (paddle if option["index"] == item["appendedIndex"] else tesseract).append(option["confidence"])
    return {
        "synthetic": True, "split": "development", "images": len(records),
        "stage": "offline analysis of saved results; no rule was changed or tried",
        "control": {"productionReplayEqualsSaved": len(records), "total": len(records),
                    "imageBytesRevalidated": False,
                    "configIsFromBeforeTheLaterGuardFix": True},
        "formula": "confidence + 10 * distinct agreeing profiles + 30 * profileScore({}, profile, name); "
                   "equal scores keep attempt order, the added candidate last",
        "all72": {"outcomes": count(i["outcome"] for i in records),
                  "gained": sum(not i["baselineExact"] and i["finalExact"] for i in records),
                  "previouslyExactLost": len(lost_name),
                  "baselineExact": sum(i["baselineExact"] for i in records),
                  "finalExact": sum(i["finalExact"] for i in records)},
        "correctCandidateWhereBaselineWrong": {
            "images": len(wrong_with_correct), "becameExact": sum(i["finalExact"] for i in wrong_with_correct),
            "byOutcome": count(i["outcome"] for i in wrong_with_correct),
            "notChosen": describe([i for i in wrong_with_correct if not i["finalExact"]]),
            "chosen": describe([i for i in wrong_with_correct if i["finalExact"]])},
        "previouslyExactLost": describe(lost_name),
        "lostCompetition": {
            "all": describe(rejected),
            "byCandidateAndBaseline": count(
                f"candidate {i['candidateClass']}, baseline {'exact' if i['baselineExact'] else 'wrong'}"
                for i in rejected)},
        "rawConfidenceOfNameAttempts": {"tesseract": spread(tesseract), "paddle": spread(paddle),
                                        "note": "the two engines' confidences are not calibrated to each other"},
        "inputSha256": hashes,
        "sourceSha256": {name: digest((REPOSITORY / name).read_bytes()) for name in (PARSER, RULES)},
    }


def main(argv):
    if len(argv) != 5:
        raise SystemExit("Expected DATASET WORK TRIAL DETAILS.json REPORT.json")
    dataset, work, trial, details, report = (Path(value).resolve() for value in argv)
    try:
        records, hashes = analyse(dataset, work, trial)
        summary = summarise(records, hashes)
        details.parent.mkdir(parents=True, exist_ok=True)
        with open(details, "x", encoding="utf-8") as output:  # Never overwrite an earlier audit.
            json.dump({"synthetic": True, "records": records}, output, ensure_ascii=False, indent=1)
        text = json.dumps(summary, indent=2) + "\n"
        report.write_text(text, encoding="utf-8", newline="\n")
        print(text)
    except Exception as error:
        raise SystemExit(f"error: {error if type(error) is ValueError else 'The analysis failed'}") from None


if __name__ == "__main__":
    main(sys.argv[1:])
