// Third invented vocabulary (fresh-v3): chosen from the text alone so that every split can contain
// the Thai marks listed below. No word was chosen from OCR results; no image of these words, or of
// fresh-v2, had been read when this was written. Nothing comes from a person, address or file.
// Names do not reuse the first corpus. Some words are shared with fresh-v2, which stays unchanged.
export const FRESH_V3 = {
  id: "fresh-v3",
  prefix: "F3-",
  version: 3,
  given: ["สิทธิ์ชัย", "กุลธิดา", "บุญเรือน", "พิมพ์ลภัส", "จำรัส", "อำไพ", "เอื้อมพร", "ต้นข้าว", "พร้อมพงษ์", "มุ่งหมาย",
    "น้อมจิต", "ช่อลดา", "ยิ่งยศ", "เกื้อกูล", "ดำรงค์", "ธัญลักษณ์", "สุรศักดิ์", "ลำดวน", "ทรงวุฒิ", "โสภิตา"],
  family: ["สมมติบูรพา", "ทดสอบสุวรรณ์", "สังเคราะห์พูลผล", "สมมติทิพย์", "ทดสอบน่านฟ้า", "สังเคราะห์ชัยภูมิ", "สมมติจำเนียร",
    "ทดสอบมั่นคง", "สังเคราะห์ไม้งาม", "สมมติผ่องใส", "ทดสอบนิลกาฬ", "สังเคราะห์วิเศษ", "สมมติอัมพร", "ทดสอบอุดม",
    "สังเคราะห์พันธุ์ดี", "สมมติเลิศล้ำ", "ทดสอบสินธุ์", "สังเคราะห์ปรีดี", "สมมติกลิ่นหอม", "ทดสอบเรียบร้อย"],
  places: ["ดอกจาน", "ผาสุก", "หินเพิง", "สายธาร", "ลานเตียน", "คุ้งลมหวน", "เนินพยอม", "อิฐทอง", "ม่านเมฆ", "พฤกษ์งาม"],
  house: index => `${(index + 1) * 13 + 207}/${(index % 6) + 1} หมู่ ${(index % 9) + 1}`,
  taxBody: index => "0" + String(600000000 + (index + 1) * 6543217).padStart(11, "0"),
  // Written before any dataset was generated.
  splitPolicy: {
    description: "Shuffle the 20 templates with the seeded generator (positions 0-11 development, 12-15 " +
      "validation, 16-19 holdout) and keep the first shuffle in which every split meets the minimums.",
    maximumShuffles: 10000,
    counted: "the full NFC name, once per template",
    toneTemplates: { development: 6, validation: 2, holdout: 2 },
    // At least one template of each kind in every split.
    everySplit: { upperVowel: "[\\u0e31\\u0e34-\\u0e37\\u0e47\\u0e4d]", lowerVowel: "[\\u0e38-\\u0e3a]",
      saraAm: "\\u0e33", thanthakhat: "\\u0e4c" },
    tone: "[\\u0e48-\\u0e4b]",
  },
};
