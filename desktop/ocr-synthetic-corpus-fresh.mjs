// Second invented vocabulary for the synthetic OCR cards. Every word here was written for testing:
// nothing comes from a person, a real address or a file, and nothing was chosen from OCR results.
// Given names, surname words and place words do not appear in the first corpus. Surnames keep a
// visible สมมติ / ทดสอบ / สังเคราะห์ marker. Changing a word creates a different corpus.
export const FRESH_V2 = {
  id: "fresh-v2",
  prefix: "F2-",
  given: ["สิทธิ์ชัย", "กุลธิดา", "บุญเรือน", "ธัญลักษณ์", "จำรัส", "อำไพ", "พิมพ์ลภัส", "สุรศักดิ์", "ชุติมา", "วรรณี",
    "ประเสริฐ", "นิตยา", "กัลยาณี", "ทรงวุฒิ", "รัชนีกร", "เอื้อมพร", "ปุณยวีร์", "ลำดวน", "ธนูศิลป์", "โสภิตา"],
  family: ["สมมติบูรพา", "ทดสอบสุวรรณ์", "สังเคราะห์พูลผล", "สมมติทิพย์", "ทดสอบอุดม", "สังเคราะห์ชัยภูมิ", "สมมติจำเนียร",
    "ทดสอบมั่นคง", "สังเคราะห์ดำรง", "สมมติผ่องใส", "ทดสอบนิลกาฬ", "สังเคราะห์วิเศษ", "สมมติอัมพร", "ทดสอบเกื้อหนุน",
    "สังเคราะห์พันธุ์ดี", "สมมติเลิศล้ำ", "ทดสอบสินธุ์", "สังเคราะห์ปรีดี", "สมมติกลิ่นหอม", "ทดสอบทวีสุข"],
  places: ["ดอกจาน", "ผาสุก", "หินเพิง", "สายธาร", "ลานเตียน", "คุ้งลมหวน", "เนินพยอม", "อิฐทอง", "ม่านเมฆ", "พฤกษ์งาม"],
  house: index => `${(index + 1) * 11 + 105}/${(index % 7) + 1} หมู่ ${(index % 9) + 1}`,
  taxBody: index => "0" + String(700000000 + (index + 1) * 7654321).padStart(11, "0"),
};
