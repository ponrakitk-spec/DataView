// Experimental rule engine-vote-v1: agreement counts engines, not reading passes.
// Not part of the application. Importing this module runs nothing.
//
//   input       baselineAttempts (all from Tesseract) and the parsed PaddleOCR candidate, or null
//   fallback    no candidate, or empty after the title: the application's own combination, unchanged
//   score       confidence + 10 * distinct engines with the same text + 30 * profileScore({}, ...)
//   same text   NFC without whitespace, after withoutCardTitle (as the application compares)
//   ties        earlier attempt wins; the candidate is last

const compact = value => value.normalize("NFC").replace(/\s+/g, "");

export function chooseName(baselineAttempts, candidate, parser) {
  const added = candidate ? parser.withoutCardTitle(candidate.name) : "";
  if (!added) return parser.combineCardAttempts(baselineAttempts, {}).fields.name;
  const { confidence } = candidate;
  if (typeof confidence !== "number" || !Number.isFinite(confidence) || confidence < 0 || confidence > 100) {
    throw new Error("The candidate confidence must be a number from 0 to 100");
  }
  // The engine comes from which argument supplied the reading, never from its profile name.
  const readings = [
    ...baselineAttempts.map(item => ({ engine: "tesseract", profile: item.profile, confidence: item.confidence,
      value: parser.withoutCardTitle(item.fields.name) })),
    { engine: "paddle", profile: "nameLine", confidence, value: added },
  ].filter(item => item.value);
  const scored = readings.map(item => {
    const engines = new Set(readings.filter(other => compact(other.value) === compact(item.value))
      .map(other => other.engine)).size;
    return { value: item.value,
      score: item.confidence + 10 * engines + 30 * parser.profileScore({}, item.profile, "name") };
  });
  return scored.sort((a, b) => b.score - a.score)[0].value; // Array sort is stable.
}
