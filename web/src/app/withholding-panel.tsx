"use client";

import { useEffect, useRef, useState, type ChangeEvent } from "react";
import { apiRequest } from "@/lib/transport";
import { asciiDigits, cardFeedback, type CardFields, type CardScan, type ScanStats } from "@/lib/withholding-ocr";
import "./withholding.css";

declare global {
  interface Window {
    __DATAVIEW_READ_CARD__?: (image: File, stats: ScanStats) => Promise<CardScan>;
  }
}

type ExportedFile = { key: string; book: string; number: string; filename: string };
type Entry = CardFields & {
  key: string;
  filename: string;
  preview: string;
  amount: string;
  sequence: string;
  reading: boolean;
  confirmed: boolean;
  ocrError?: boolean;
  scan?: CardScan;
  learned?: boolean;
  exported?: ExportedFile;
};
type Template = { name: string; sheets: string[]; cancelled?: boolean };

const bookFormat = /^(0?[1-9]|1[0-2])\/\d{2}$/;
const validSequence = (value: string) => /^\d{1,9}$/.test(value) && Number(value) >= 1;
const validAmount = (value: string) => /^\d{1,12}(?:\.\d{1,2})?$/.test(value) && Number(value) > 0;
const money = new Intl.NumberFormat("th-TH", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const fieldLabels = { name: "ชื่อ–นามสกุล", taxId: "เลขประจำตัวผู้เสียภาษี", address: "ที่อยู่" };

function blankRecipient(): Entry {
  return { key: crypto.randomUUID(), filename: "", preview: "", name: "", taxId: "", address: "",
    amount: "", sequence: "", reading: false, confirmed: false };
}

async function request<T>(action: string, body?: object): Promise<T> {
  const response = await apiRequest("/api/withholding/" + action, {
    method: "POST",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "ทำรายการไม่สำเร็จ");
  return result;
}

export default function WithholdingPanel({ active, onBusy }: { active: boolean; onBusy: (busy: boolean) => void }) {
  const previews = useRef(new Set<string>());
  const scanQueue = useRef(Promise.resolve());
  const scanStats = useRef<Promise<ScanStats> | null>(null);
  const [template, setTemplate] = useState<Template | null>(null);
  const [sheet, setSheet] = useState("");
  const [folder, setFolder] = useState("");
  const [book, setBook] = useState("");
  const [paymentDate, setPaymentDate] = useState("");
  const [issueDate, setIssueDate] = useState("");
  const [amount, setAmount] = useState("");
  const [start, setStart] = useState("1");
  const [auto, setAuto] = useState(false);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [selected, setSelected] = useState("");
  const [working, setWorking] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    const urls = previews.current;
    return () => urls.forEach(url => URL.revokeObjectURL(url));
  }, []);

  const current = entries.find(row => row.key === selected);
  const reading = entries.filter(row => row.reading).length;
  const month = book.match(bookFormat)?.[1];
  const paidMonth = paymentDate && `${Number(paymentDate.slice(5, 7))}/${String((Number(paymentDate.slice(0, 4)) + 543) % 100).padStart(2, "0")}`;
  const roundMismatch = month && paidMonth && `${Number(month)}/${book.slice(-2)}` !== paidMonth;
  const pending = entries.filter(row => row.confirmed && !row.exported);
  const sequences = new Map(pending.map((row, index) => [row.key, auto ? String(Number(start) + index) : row.sequence]));
  const currentSequence = current && sequences.get(current.key);
  const blocked = !!working;

  function update(key: string, changes: Partial<Entry>) {
    setEntries(rows => rows.map(row => row.key === key ? { ...row, ...changes } : row));
  }

  function edit(changes: Partial<Entry>) {
    if (!current) return;
    const scan = current.scan && { ...current.scan, review: current.scan.review.filter(field => !(field in changes)) };
    update(current.key, { ...changes, scan, confirmed: false });
  }

  async function perform(message: string, action: () => Promise<void>) {
    if (working) return;
    setError("");
    setNotice("");
    setWorking(message);
    onBusy(true);
    try {
      await action();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "ทำรายการไม่สำเร็จ");
    } finally {
      setWorking("");
      onBusy(false);
    }
  }

  function chooseTemplate() {
    return perform("กำลังเปิดแม่แบบ Excel…", async () => {
      const value = await request<Template>("template");
      if (value.cancelled) return;
      setTemplate(value);
      setSheet(value.sheets.length === 1 ? value.sheets[0] : "");
    });
  }

  function chooseFolder() {
    return perform("กำลังเลือกโฟลเดอร์…", async () => {
      const value = await request<{ folder?: string }>("folder");
      if (value.folder) setFolder(value.folder);
    });
  }

  function prepareImage(file: File) {
    const preview = URL.createObjectURL(file);
    previews.current.add(preview);
    return { filename: file.name, preview, reading: true };
  }

  function preferences() {
    return scanStats.current ??= request<ScanStats>("ocr").catch(() => ({}));
  }

  function queueScan(key: string, file: File) {
    scanQueue.current = scanQueue.current.then(async () => {
      try {
        if (!window.__DATAVIEW_READ_CARD__) throw new Error();
        const scan = await window.__DATAVIEW_READ_CARD__(file, await preferences());
        setEntries(rows => rows.map(row => row.key !== key ? row : {
          ...row, scan, reading: false,
          name: row.name || scan.fields.name,
          taxId: row.taxId || scan.fields.taxId,
          address: row.address || scan.fields.address,
        }));
      } catch {
        update(key, { reading: false, ocrError: true });
      }
    });
  }

  function addImages(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files || []);
    event.target.value = "";
    if (!files.length || working) return;
    setError("");
    setNotice("");
    const incoming = files.map(file => ({ ...blankRecipient(), ...prepareImage(file) }));
    setEntries(rows => [...rows, ...incoming]);
    setSelected(incoming[0].key);
    files.forEach((file, index) => queueScan(incoming[index].key, file));
  }

  function addRecipient() {
    const row = blankRecipient();
    setError("");
    setNotice("");
    setEntries(rows => [...rows, row]);
    setSelected(row.key);
  }

  function attachImage(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file || !current || current.preview || current.exported || working) return;
    update(current.key, { ...prepareImage(file), confirmed: false });
    queueScan(current.key, file);
  }

  function remove(entry: Entry) {
    if (entry.preview) {
      URL.revokeObjectURL(entry.preview);
      previews.current.delete(entry.preview);
    }
    const others = entries.filter(row => row.key !== entry.key);
    setEntries(others);
    setSelected(others[0]?.key || "");
  }

  function confirm(entry: Entry) {
    setError("");
    if (!entry.name.trim() || !/^\d{13}$/.test(entry.taxId) || !entry.address.trim()) {
      setError("กรุณาตรวจชื่อ ที่อยู่ และเลขประจำตัว 13 หลักให้ครบ");
    } else if (!auto && !validSequence(entry.sequence)) {
      setError("กรุณากรอกเลขลำดับของฉบับนี้ตั้งแต่ 1");
    } else if (entry.amount && !validAmount(entry.amount)) {
      setError("กรุณากรอกยอดจ่ายมากกว่า 0 และมีทศนิยมไม่เกิน 2 ตำแหน่ง");
    } else {
      if (entry.scan && !entry.learned) {
        const feedback = cardFeedback(entry.scan, entry);
        scanStats.current = preferences().then(previous => request<ScanStats>("ocr", feedback).catch(() => previous));
      }
      update(entry.key, { confirmed: true, learned: Boolean(entry.scan) });
    }
  }

  function changeNumbering(checked: boolean) {
    const manual = pending[0]?.sequence || current?.sequence || "";
    if (checked && validSequence(manual)) setStart(String(Number(manual)));
    setAuto(checked);
  }

  function exportPdfs() {
    return perform("กำลังสร้าง PDF จาก Excel…", async () => {
      if (!month || !paymentDate || !issueDate) throw new Error("กรุณากรอกเล่มที่ วันจ่าย และวันออกหนังสือรับรองให้ครบ");
      if (auto && !validSequence(start)) throw new Error("กรุณากรอกเลขลำดับเริ่มต้นตั้งแต่ 1");
      const rows = pending.map(row => ({
        key: row.key,
        name: row.name.trim(),
        taxId: row.taxId,
        address: row.address.trim(),
        amount: row.amount || amount,
        sequence: sequences.get(row.key) || "",
      }));
      if (rows.some(row => !validAmount(row.amount))) throw new Error("กรุณาตรวจยอดจ่ายของทุกฉบับที่ยืนยัน");
      if (rows.some(row => !validSequence(row.sequence))) throw new Error("กรุณาตรวจเลขลำดับของทุกฉบับที่ยืนยัน");
      const result = await request<{ files: ExportedFile[]; error?: string }>("export", { book, sheet, paymentDate, issueDate, rows });
      const byKey = new Map(result.files.map(file => [file.key, file]));
      if (result.files.length) {
        setEntries(values => values.map(row => {
          const exported = byKey.get(row.key);
          return exported ? { ...row, exported } : row;
        }));
        if (auto) setStart(String(Number(start) + result.files.length));
        setNotice(`บันทึก PDF สำเร็จ ${result.files.length} ไฟล์`);
      }
      if (result.error) setError(result.error);
    });
  }

  return <div className="withholding" hidden={!active}>
    <div className="page-heading"><div><h1>ออกหนังสือรับรองหัก ณ ที่จ่าย</h1><p>ตั้งค่ารอบจ่าย ตรวจข้อมูลจากบัตร แล้วสร้าง PDF แยกรายคน</p></div></div>

    <section className="tax-panel" aria-labelledby="tax-round-title">
      <h2 id="tax-round-title">ตั้งค่ารอบจ่าย</h2>
      <fieldset disabled={blocked}>
        <div className="tax-grid">
          <label>เล่มที่ (เดือน/ปี พ.ศ. 2 หลัก)<input placeholder="10/69" inputMode="text" maxLength={5} value={book} onChange={e => setBook(asciiDigits(e.target.value.trim()))} /></label>
          <label>วันจ่าย<input type="date" value={paymentDate} onChange={e => setPaymentDate(e.target.value)} /></label>
          <label>วันออกหนังสือรับรอง<input type="date" value={issueDate} onChange={e => setIssueDate(e.target.value)} /></label>
          <label>ยอดจ่ายตั้งต้น (บาท)<input inputMode="decimal" maxLength={15} placeholder="1000" value={amount} onChange={e => setAmount(asciiDigits(e.target.value.trim()))} /></label>
          {auto && <label>เลขลำดับเริ่มต้น<input inputMode="numeric" maxLength={9} value={start} onChange={e => setStart(asciiDigits(e.target.value.trim()))} /></label>}
          <label className="tax-checkbox"><input type="checkbox" checked={auto} onChange={e => changeNumbering(e.target.checked)} /> รันเลขอัตโนมัติสำหรับไฟล์ถัดไป</label>
        </div>
        {roundMismatch && <p className="tax-state">เดือน/ปีของเล่มต่างจากวันจ่าย กรุณาตรวจรอบก่อนสร้าง PDF</p>}
        <div className="tax-paths">
          <div><button type="button" className="tax-button" onClick={chooseTemplate}>เลือกแม่แบบ Excel</button><span>{template?.name || "ยังไม่ได้เลือกไฟล์ .xlsx"}</span></div>
          {template && <label>ชีตแม่แบบ<select value={sheet} onChange={e => setSheet(e.target.value)}><option value="" disabled>เลือกชีตที่ใช้กับรอบนี้</option>{template.sheets.map(name => <option key={name}>{name}</option>)}</select></label>}
          <div><button type="button" className="tax-button" onClick={chooseFolder}>เลือกโฟลเดอร์เก็บ PDF</button><span title={folder}>{folder || "ยังไม่ได้เลือกโฟลเดอร์"}</span></div>
        </div>
      </fieldset>
    </section>

    <section className="tax-panel" aria-labelledby="tax-review-title">
      <div className="tax-heading">
        <div><h2 id="tax-review-title">ตรวจข้อมูลผู้ถูกหักภาษี</h2><p>เลือกรูปได้หลายใบพร้อมกัน รูปละหนึ่งรายการ หรือสร้างรายการแล้วกรอกเอง</p></div>
        <div className="tax-actions">
          <label className="tax-upload">เลือกรูปบัตรหลายใบ<input aria-label="เลือกรูปบัตรหลายใบ" type="file" accept=".jpeg,.jpg,.png,.webp,.bmp" multiple disabled={blocked} onChange={addImages} /></label>
          <button type="button" className="tax-button" disabled={blocked} onClick={addRecipient}>สร้างรายการต่อเนื่อง</button>
        </div>
      </div>
      {reading > 0 && <p className="tax-state" role="status">กำลังอ่านรูปในเครื่อง เหลือ {reading} ใบ</p>}
      {entries.length > 0 && <div className="tax-review">
        <div className="tax-queue" aria-label="รายการผู้ถูกหักภาษี">
          {entries.map((row, index) => {
            const sequence = sequences.get(row.key);
            const status = row.exported ? `PDF ${row.exported.number}` : row.reading ? "รออ่านรูป" : row.confirmed ? (month && sequence && validSequence(sequence) ? `พร้อมออก ${month}-${Number(sequence)}` : "ยืนยันแล้ว") : "รอตรวจ";
            return <button type="button" key={row.key} aria-pressed={selected === row.key} onClick={() => setSelected(row.key)} title={row.filename}>
              <span>{row.name || `รายการที่ ${index + 1}`}</span><small>{status}</small>
            </button>;
          })}
        </div>
        {current && <article className="tax-editor">
          {current.preview && <img src={current.preview} alt="รูปบัตรที่กำลังตรวจ" />}
          {current.exported ? <div className="tax-state"><strong>บันทึก PDF แล้ว</strong><p>{current.exported.filename}</p></div> :
            <fieldset disabled={blocked || current.reading}>
              {!current.preview && <div className="tax-actions"><label className="tax-upload">แนบรูปบัตรให้รายการนี้<input aria-label="แนบรูปบัตรให้รายการนี้" type="file" accept=".jpeg,.jpg,.png,.webp,.bmp" onChange={attachImage} /></label></div>}
              {current.ocrError && <p className="tax-state">อ่านรูปอัตโนมัติไม่สำเร็จ คุณกรอกข้อมูลจากรูปได้</p>}
              {!!current.scan?.review.length && <p className="tax-state">กรุณาตรวจจากรูปอีกครั้งที่ช่อง {current.scan.review.map(field => fieldLabels[field]).join(", ")}</p>}
              <label>ชื่อ–นามสกุล<input maxLength={160} value={current.name} onChange={e => edit({ name: e.target.value })} /></label>
              <label>เลขประจำตัวผู้เสียภาษี<input inputMode="numeric" value={current.taxId} onChange={e => edit({ taxId: asciiDigits(e.target.value).replace(/\D/g, "").slice(0, 13) })} /></label>
              <label>ที่อยู่<textarea aria-label="ที่อยู่" rows={2} maxLength={400} value={current.address} onChange={e => edit({ address: e.target.value })} /></label>
              <div className="tax-grid tax-person-amount">
                <label>ยอดจ่ายเฉพาะราย (บาท)<input inputMode="decimal" placeholder={amount || "ใช้ยอดจ่ายตั้งต้น"} maxLength={15} value={current.amount} onChange={e => edit({ amount: asciiDigits(e.target.value.trim()) })} /></label>
                {!auto && <label>เลขลำดับฉบับนี้<input inputMode="numeric" maxLength={9} value={current.sequence} onChange={e => edit({ sequence: asciiDigits(e.target.value.trim()) })} /></label>}
              </div>
              <div className="tax-actions">
                <button type="button" className="tax-button tax-primary" disabled={current.confirmed} onClick={() => confirm(current)}>{current.confirmed ? "ยืนยันแล้ว" : "ยืนยันข้อมูลคนนี้"}</button>
                <button type="button" className="tax-button" onClick={() => remove(current)}>นำรายการออก</button>
              </div>
              {month && currentSequence && validSequence(currentSequence) && <p className="tax-state">เล่มที่ {book} เลขที่ {month}-{Number(currentSequence)}</p>}
            </fieldset>}
        </article>}
      </div>}
    </section>

    <section className="tax-panel" aria-labelledby="tax-export-title">
      <div className="tax-heading">
        <div><h2 id="tax-export-title">สร้าง PDF</h2><p>ยืนยันแล้ว {pending.length} คน · บันทึกแล้ว {entries.filter(row => row.exported).length} ไฟล์</p></div>
        <button type="button" className="tax-button tax-primary" disabled={blocked || !pending.length || !sheet || !folder} onClick={exportPdfs}>สร้าง PDF ที่ยืนยัน</button>
      </div>
      {pending.length > 0 && <div className="tax-table">
        <table><thead><tr><th>ชื่อ–นามสกุล</th><th>เล่มที่</th><th>เลขที่</th><th>วันจ่าย</th><th>ยอดจ่าย (บาท)</th><th>ภาษี 3% (บาท)</th></tr></thead>
          <tbody>{pending.map(row => {
            const effective = row.amount || amount;
            const sequence = sequences.get(row.key) || "";
            return <tr key={row.key}><td>{row.name}</td><td>{month ? book : "—"}</td><td>{month && validSequence(sequence) ? `${month}-${Number(sequence)}` : "—"}</td><td>{paymentDate || "—"}</td><td>{validAmount(effective) ? money.format(Number(effective)) : "—"}</td><td>{validAmount(effective) ? money.format(Number(effective) * .03) : "—"}</td></tr>;
          })}</tbody></table>
      </div>}
    </section>
    {working && <p className="tax-feedback" role="status">{working}</p>}
    {notice && <p className="tax-feedback" role="status">{notice}</p>}
    {error && <p className="tax-feedback tax-error" role="alert">{error}</p>}
  </div>;
}
