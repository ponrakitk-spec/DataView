export const cardFields = ["name", "taxId", "address"] as const;
export type CardFields = Record<(typeof cardFields)[number], string>;
export type CardField = keyof CardFields;
export const scanProfiles = ["original", "contrast", "right", "left", "upsideDown", "card", "cardContrast", "numberLine", "nameLine", "addressBlock"] as const;
export type ScanProfile = (typeof scanProfiles)[number];
export type ScanStats = Partial<Record<ScanProfile, Partial<Record<CardField, [matches: number, samples: number]>>>>;
export type CardAttempt = { profile: ScanProfile; confidence: number; fields: CardFields; field?: CardField };
export type CardScan = { fields: CardFields; attempts: CardAttempt[]; review: CardField[] };

export const asciiDigits = (value: string) => value.replace(/[๐-๙]/g, digit => String(digit.charCodeAt(0) - 0x0e50));
const compact = (value: string) => value.normalize("NFC").replace(/\s+/g, "");
const tidy = (value: string) => value.replace(/\s+/g, " ").trim();
const nameLabel = /ชื่อ\s*ตัว\s*(?:และ|เเละ|แสะ)\s*ชื่อ\s*สกุล\s*[:：]?\s*/;
const prefix = /^(?:นาย|นางสาว|นาง|น\s*\.\s*ส\s*\.|เด็กชาย|เด็กหญิง)\s*[ก-ฮ]/;
const addressLabel = /ท[ิี][\s่้]*อ\s*ย[ูุู่\s]+[:：]?\s*/;
const addressTerms = /ถนน|ซอย|หมู่|แขวง|เขต|ตำบล|อำเภอ|จังหวัด|กรุงเทพ|ต\.|อ\.|จ\.|ม\./;
const addressLevels = [/แขวง|ตำบล|ต\./, /เขต|อำเภอ|อ\./, /จังหวัด|กรุงเทพ|จ\./];
const otherField = /วัน\s*(?:เดือน|ออก|หมด|เกิด)|บัตร\s*หมด|\b(?:date|expiry|issue|officer|last name)\b/i;
// Cutting an address must also take the day word of the expiry label, or it is left on the end.
const addressStop = new RegExp(String.raw`วัน\s*บัตร\s*หมด|` + otherField.source, "i");

const title = /^(?:นาง\s*สาว|นา\s*ย|นาง|น\s*\.\s*ส\s*\.|เด็ก\s*ชาย|เด็ก\s*หญิง)\s*/;
const thaiNameLabel = /(?:ช[ื่ีอ]+\s*ตั?ว.{0,12}?)?ช[ื่ีอ]+\s*ส\s*[กค]\s*[ุู]?\s*ล\s*[:：]?\s*/;
export const addressHead = /ท[ิี][\s่้]*(?:อ\s*ย[ูุู่\s]+)\s*[:：]?\s*/;
export function hasNameAnchor(line: string) {
  return nameLabel.test(line) || thaiNameLabel.test(line) || title.test(line.trim());
}

export function withoutCardTitle(value: string) {
  return value.trim().replace(title, "");
}

// Marks that OCR leaves at the edges of a name line (card rules and specks). Never removed inside a name.
const nameEdges = /^[|_=~\[\]•:：.\s]+|[|_=~\[\]•:：.\s]+$/g;

export function extractNameLine(value: string, located: boolean) {
  const line = tidy(value.normalize("NFC"));
  if (!line || (!located && !hasNameAnchor(line)) || otherField.test(line)) return "";
  const label = nameLabel.exec(line) ?? thaiNameLabel.exec(line);
  const flexible = label ? line.slice(label.index + label[0].length).replace(/^น\s*\.\s*[ก-ฮ][ิีุู]?\s*\.\s*/, "") : line;
  // Applied only to a line that already passed the evidence tests above.
  const candidate = withoutCardTitle(flexible.replace(nameEdges, "")).replace(nameEdges, "");
  // A digit means the reading is wrong: reject it for the user to check, never delete it.
  // The range below also contains the Thai digits, so they are tested first.
  if (/[0-9๐-๙]/.test(candidate)) return "";
  if (candidate.length < 6 || candidate.length > 90 || !/^[ก-๙ .'-]+$/.test(candidate) ||
      /(?:ชื่อ|สกุล|ที่อยู่|บัตร|ประจำตัว|เกิด|ประชาชน|ประเทศไทย|ศาสนา|พุทธ)/.test(candidate)) return "";
  return candidate;
}

export function looksLikeAddressLine(line: string) {
  return addressHead.test(line) || (/^\s*\d{1,6}(?:\/\d{1,6})?(?!\d)/.test(asciiDigits(line)) && addressTerms.test(line));
}

export function addressEndsBefore(line: string) {
  return otherField.test(line) || /^(?:บัตร|เกิด|บริษัทผู้ผลิต|ชื่อ|เลขประจำตัว|ลงชื่อ)/.test(line.trim());
}

export function extractAddressBlock(raw: string) {
  const lines = asciiDigits(raw.normalize("NFC")).split(/\r?\n/).map(tidy).filter(Boolean);
  const start = lines.findIndex(looksLikeAddressLine);
  if (start < 0) return "";
  const first = lines[start].split(addressHead).at(-1)!.split(addressStop)[0].trim();
  const parts = first ? [first] : [];
  for (const line of lines.slice(start + 1, start + 4)) {
    const continuation = line.split(addressStop)[0].trim();
    if (!/[ก-๙]/.test(continuation) || addressEndsBefore(continuation) || /^\d{7,}/.test(continuation)) break;
    parts.push(continuation);
    if (continuation !== line) break;
  }
  const address = parts.join(" ").trim().replace(/^[•:：\s]+|[•:：\s]+$/g, "");
  if (!/^\d{1,6}(?:\s*\/\s*\d{1,6})?(?!\d)/.test(address) || !addressTerms.test(address) || address.length < 15 || address.length > 400) return "";
  return address;
}

export function validCardChecksum(id: string) {
  if (!/^\d{13}$/.test(id)) return false;
  const sum = Array.from(id.slice(0, 12), (digit, index) => Number(digit) * (13 - index)).reduce((a, b) => a + b, 0);
  return (11 - sum % 11) % 10 === Number(id[12]);
}

export function readTaxIdLine(text: string) {
  const ids = new Set(
    asciiDigits(text).split(/\r?\n/).map(line => line.replace(/[\s.-]+/g, "")).filter(validCardChecksum)
  );
  return ids.size === 1 ? [...ids][0] : "";
}

export function parseCard(text: string): CardFields {
  const lines = asciiDigits(text.normalize("NFC")).split(/\r?\n/).map(tidy).filter(Boolean);
  const idLabel = lines.findIndex(line => /เลข\s*ประจ(?:ำ|ํา)\s*ตัว|identification number/i.test(line));
  const idRows = lines.map((line, index) => ({ line, near: idLabel >= 0 && index >= idLabel && index <= idLabel + 2 }));
  const ids = idRows.flatMap(({ line, near }) =>
    (line.match(/(?<![\dOIl-])[0-9OIl](?:[ \t-]*[0-9OIl]){12}(?![ \t-]*[\dOIl])/g) || []).flatMap(value => {
      const normalized = value.replace(/O/g, "0").replace(/[Il]/g, "1").replace(/\D/g, "");
      const verified = validCardChecksum(normalized);
      if (/[OIl]/.test(value) && (!near || !verified)) return [];
      return [{ value: normalized, score: (near ? 3 : 0) + (verified ? 5 : 0) }];
    })
  ).sort((a, b) => b.score - a.score);

  const nameIndex = lines.findIndex(line => nameLabel.test(line));
  const titledName = lines.find(line => prefix.test(line));
  const nameCandidates = nameIndex >= 0 ? [lines[nameIndex].split(nameLabel).at(-1), titledName, lines[nameIndex + 1]] : [titledName];
  const name = nameCandidates.map(value => value?.split(otherField)[0].trim()).find(value =>
    value && /^[ก-๙ .'-]{3,160}$/.test(value) && !/^(?:เลข|ชื่อ|ที่อยู่|ออกบัตร)/.test(value)
  ) || "";

  let addressIndex = lines.findIndex(line => addressLabel.test(line));
  let first = "";
  if (addressIndex >= 0) {
    first = lines[addressIndex].split(addressLabel).at(-1) || "";
  } else {
    // Recover a house number and street when the small address label itself was unreadable.
    const houseLine = /^[A-Za-zก-๙ ]{0,16}(\d{1,6}(?:\s*[/\-]\s*\d{1,6})?(?!\d)\s*.*)$/;
    addressIndex = lines.findIndex(line => houseLine.test(line) && addressTerms.test(line) && !otherField.test(line));
    if (addressIndex >= 0) first = lines[addressIndex].match(houseLine)?.[1] || "";
  }
  const parts = [];
  if (addressIndex >= 0) {
    first = first.split(addressStop)[0].trim();
    if (first) parts.push(first);
    const remaining = /\b\d{5}$/.test(first) ? [] : lines.slice(addressIndex + 1, addressIndex + 4);
    for (const line of remaining) {
      const continuation = line.split(addressStop)[0].trim();
      if (!/[ก-๙]/.test(continuation) || /^(?:บัตร|เกิด|บริษัทผู้ผลิต|ชื่อ|เลขประจำตัว|ลงชื่อ)/.test(continuation)) break;
      parts.push(continuation);
      if (/\b\d{5}$/.test(continuation) || continuation !== line) break;
    }
  }
  return { name, taxId: ids[0]?.value || "", address: parts.join(" ").slice(0, 400) };
}

export function profileScore(stats: ScanStats, profile: ScanProfile, field: CardField) {
  const [correct, count] = stats[profile]?.[field] || [0, 0];
  return (correct + 2) / (count + 4);
}

export function combineCardAttempts(attempts: CardAttempt[], stats: ScanStats): CardScan {
  const fields: CardFields = { name: "", taxId: "", address: "" };
  const review: CardField[] = [];
  const levelCount = (address: string) => addressLevels.filter(level => level.test(address)).length;
  // The most locality levels found by any reading that was not limited to one field.
  const wholeLevels = Math.max(0, ...attempts.filter(attempt => attempt.field === undefined && attempt.fields.address)
    .map(attempt => levelCount(attempt.fields.address)));
  for (const field of cardFields) {
    const readValue = (attempt: CardAttempt) => field === "name" ? withoutCardTitle(attempt.fields[field]) : attempt.fields[field];
    const options = attempts.filter(readValue).map(attempt => {
      const value = readValue(attempt);
      const agreeing = new Set(attempts.filter(other => compact(readValue(other)) === compact(value)).map(other => other.profile)).size;
      const verified = field === "taxId" && validCardChecksum(value);
      const complete = field === "address" ? levelCount(value) * 5 : 0;
      // When readings are close, favor the card-only address over text detected elsewhere in the photo,
      // unless it names fewer localities than a whole-photo reading (rule address-locality-bonus-v1).
      const croppedAddress = field === "address" && attempt.field === "address" && levelCount(value) >= wholeLevels ? 8 : 0;
      const score = attempt.confidence + 10 * agreeing + 30 * profileScore(stats, attempt.profile, field) + complete + croppedAddress;
      return { value, score, confidence: attempt.confidence, verified, agreeing, scope: attempt.field };
    }).sort((a, b) => Number(b.verified) - Number(a.verified) || b.score - a.score);
    const best = options[0];
    if (!best) {
      review.push(field);
      continue;
    }
    fields[field] = best.value;
    const alternative = options.find(option => compact(option.value) !== compact(best.value));
    const idUncertain = field === "taxId" && (!best.verified || options.some(option => option.verified && option.value !== best.value) ||
      (best.scope === "taxId" && best.agreeing < 2));
    const textUncertain = field !== "taxId" && attempts.some(attempt => attempt.field === field);
    if (best.confidence < 60 || (alternative && best.score - alternative.score < 12) ||
        idUncertain || textUncertain) review.push(field);
  }
  return { fields, attempts, review };
}

export function cardFeedback(scan: CardScan, confirmed: CardFields) {
  const byMethod = new Map<ScanProfile, CardAttempt>();
  for (const attempt of scan.attempts) {
    const prior = byMethod.get(attempt.profile);
    if (!prior || attempt.confidence > prior.confidence) byMethod.set(attempt.profile, attempt);
  }
  return [...byMethod.values()].flatMap(attempt => (attempt.field ? [attempt.field] : cardFields).map(field =>
    [attempt.profile, field, field === "name"
      ? compact(withoutCardTitle(attempt.fields[field])) === compact(withoutCardTitle(confirmed[field]))
      : compact(attempt.fields[field]) === compact(confirmed[field])] as const
  ));
}
