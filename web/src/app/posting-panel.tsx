"use client";

import { useEffect, useRef, useState } from "react";
import { apiRequest } from "@/lib/transport";

type Group = { url: string; name: string; selected: boolean; status: string; label: string; detail?: string };
type PostingState = { status: string; message: string; busy: boolean; browserOpen: boolean; scanComplete: boolean; hasDraft: boolean; chromeVisible: boolean; visibilityPending: boolean; visibilityError: string; authStatus: "unknown" | "logged_in" | "logged_out"; groups: Group[]; logs: { time: string; message: string }[] };
type Content = { message: string; imageName: string; imagePreview: string; includeImage: boolean };
type Preset = { id: string; name: string };
const initial: PostingState = { status: "idle", message: "กำลังเตรียมโหมดโพสต์…", busy: false, browserOpen: false, scanComplete: false, hasDraft: false, chromeVisible: true, visibilityPending: false, visibilityError: "", authStatus: "unknown", groups: [], logs: [] };

export default function PostingPanel({ active, onBusy }: { active: boolean; onBusy: (busy: boolean) => void }) {
  const [state, setState] = useState<PostingState>(initial);
  const [content, setContent] = useState<Content | null>(null);
  const [message, setMessage] = useState("");
  const [presets, setPresets] = useState<Preset[]>([]);
  const [selectedPreset, setSelectedPreset] = useState("");
  const [presetName, setPresetName] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [interval, setIntervalValue] = useState("120");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const [changingVisibility, setChangingVisibility] = useState(false);
  const [choosingImage, setChoosingImage] = useState(false);
  const [attachPending, setAttachPending] = useState<boolean | null>(null);
  const [groupSearch, setGroupSearch] = useState("");
  const sequence = useRef(0);
  const selectionPending = useRef(false);
  const busy = sending || state.busy || choosingImage;
  useEffect(() => { onBusy(active && busy); }, [active, busy, onBusy]);
  useEffect(() => {
    if (!active) return;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      const version = sequence.current;
      try {
        const response = await apiRequest("/api/posting");
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "อ่านสถานะโหมดโพสต์ไม่สำเร็จ");
        if (!disposed && sequence.current === version && !selectionPending.current) setState(data);
      } catch (error) {
        if (!disposed) setError(error instanceof Error ? error.message : "ติดต่อโปรแกรมไม่สำเร็จ");
      }
      if (!disposed) timer = setTimeout(poll, 1000);
    }
    poll();
    if (!content) apiRequest("/api/posting/content").then(async response => {
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "อ่านข้อความและรูปไม่สำเร็จ");
      if (!disposed) { setContent(data); setMessage(data.message); }
    }).catch(error => { if (!disposed) setError(error.message); });
    return () => { disposed = true; clearTimeout(timer); };
  }, [active, content]);
  useEffect(() => {
    if (!active) return;
    let disposed = false;
    apiRequest("/api/posting/presets").then(async response => {
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "อ่านชุดโพสต์ไม่สำเร็จ");
      if (!disposed) setPresets(data.presets);
    }).catch(error => { if (!disposed) setError(error.message); });
    return () => { disposed = true; };
  }, [active]);

  async function command(action: string) {
    if (action !== "stop" && (sending || state.busy)) return;
    const seconds = Number(interval);
    if (!Number.isInteger(seconds) || seconds < 1 || seconds > 3600) { setError("กรอกระยะรอเป็นจำนวนเต็ม 1–3600 วินาที"); return; }
    ++sequence.current;
    setSending(true); setError("");
    try {
      if (action === "preview" || action === "post") await persistMessage();
      const response = await apiRequest("/api/posting", { method: "POST", body: JSON.stringify({ action, interval: seconds }) });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "ส่งคำสั่งไม่สำเร็จ");
      setState(data);
      if (action === "scan") setGroupSearch("");
    } catch (error) { setError(error instanceof Error ? error.message : "ส่งคำสั่งไม่สำเร็จ"); }
    finally { setSending(false); }
  }

  async function persistMessage(includeImage?: boolean) {
    const response = await apiRequest("/api/posting/content", { method: "POST", body: JSON.stringify({ message, includeImage }) });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "ใช้ข้อความโพสต์ไม่สำเร็จ");
    setContent(data);
    return data as Content;
  }

  async function presetAction(action: "save" | "load" | "delete", id = selectedPreset) {
    if (busy || state.hasDraft) return;
    ++sequence.current;
    setSending(true); setError(""); setConfirmDelete(false);
    try {
      const body = action === "save" ? { action, name: presetName, message } : { action, id };
      const response = await apiRequest("/api/posting/presets", { method: "POST", body: JSON.stringify(body) });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "จัดการชุดโพสต์ไม่สำเร็จ");
      setPresets(data.presets); setSelectedPreset(data.selectedId); setPresetName("");
      if (action !== "delete") { setContent(data.content); setMessage(data.content.message); }
      const status = await apiRequest("/api/posting");
      if (status.ok) setState(await status.json());
    } catch (error) { setError(error instanceof Error ? error.message : "จัดการชุดโพสต์ไม่สำเร็จ"); }
    finally { ++sequence.current; setSending(false); }
  }

  async function changeVisibility(show: boolean) {
    if (changingVisibility) return;
    const previous = state.chromeVisible !== false;
    ++sequence.current;
    setChangingVisibility(true); setError("");
    setState(current => ({ ...current, chromeVisible: show, visibilityPending: current.browserOpen }));
    try {
      const response = await apiRequest("/api/posting", { method: "POST", body: JSON.stringify({ action: "visibility", visible: show }) });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "ปรับหน้าต่าง Chrome ไม่สำเร็จ");
      setState(data);
    } catch (error) { setState(current => ({ ...current, chromeVisible: previous, visibilityPending: false })); setError(error instanceof Error ? error.message : "ปรับหน้าต่าง Chrome ไม่สำเร็จ"); }
    finally { setChangingVisibility(false); }
  }

  async function changeAttachment(include: boolean) {
    if (busy || state.hasDraft || !content) return;
    ++sequence.current;
    // The box shows the request while it is saved; on failure it returns to the saved choice.
    setAttachPending(include); setSending(true); setError("");
    try {
      await persistMessage(include);
      const status = await apiRequest("/api/posting");
      if (status.ok) setState(await status.json());
    } catch (error) { setError(error instanceof Error ? error.message : "ปรับการแนบรูปไม่สำเร็จ"); }
    finally { ++sequence.current; setAttachPending(null); setSending(false); }
  }

  async function chooseImage() {
    if (busy || state.hasDraft) return;
    ++sequence.current;
    setChoosingImage(true); setError("");
    try {
      await persistMessage();
      const response = await apiRequest("/api/posting/image", { method: "POST", body: "{}" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "เปลี่ยนรูปไม่สำเร็จ");
      setContent(data); setMessage(data.message);
      const status = await apiRequest("/api/posting");
      if (status.ok) setState(await status.json());
    } catch (error) { setError(error instanceof Error ? error.message : "เปลี่ยนรูปไม่สำเร็จ"); }
    finally { ++sequence.current; setChoosingImage(false); }
  }

  async function selectGroup(url: string, selected: boolean) {
    if (busy || state.hasDraft) return;
    const previous = state.groups.find(group => group.url === url)?.selected !== false;
    ++sequence.current;
    selectionPending.current = true;
    setSending(true); setError("");
    setState(current => ({ ...current, groups: current.groups.map(group => group.url === url ? { ...group, selected } : group) }));
    try {
      const response = await apiRequest("/api/posting", { method: "POST", body: JSON.stringify({ action: "selection", url, selected }) });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "เลือกกลุ่มไม่สำเร็จ");
      setState(data);
    } catch (error) {
      setState(current => ({ ...current, groups: current.groups.map(group => group.url === url ? { ...group, selected: previous } : group) }));
      setError(error instanceof Error ? error.message : "เลือกกลุ่มไม่สำเร็จ");
    }
    finally { ++sequence.current; selectionPending.current = false; setSending(false); }
  }

  const attached = content?.includeImage !== false;
  const selectedCount = state.groups.filter(group => group.selected !== false).length;
  const query = groupSearch.trim().toLocaleLowerCase("th-TH");
  const visibleGroups = state.groups.map((group, index) => ({ group, index })).filter(({ group }) => group.name.toLocaleLowerCase("th-TH").includes(query));
  const sent = state.groups.filter(group => ["published", "pending", "submitted"].includes(group.status)).length;
  const skipped = state.groups.filter(group => ["no_anonymous", "pending_limit"].includes(group.status)).length;
  const review = state.groups.filter(group => ["needs_review", "sending", "error", "restricted"].includes(group.status)).length;
  return <div className="posting-workspace" hidden={!active}>
    <div className="page-heading"><div><span className="eyebrow">SHARE WITH YOUR COMMUNITY</span><h1>ทุกกลุ่ม จัดการในที่เดียว<span>.</span></h1><p>โพสต์ข้อความด้วย Anonymous post และบัญชี Facebook ของ DataView จะแนบรูปหรือไม่ก็ได้</p></div><span className="posting-facebook" aria-hidden="true">f</span></div>
    <section className="analysis-panel" aria-labelledby="posting-title">
      <div className="section-heading"><div className="section-title"><span className="section-icon" aria-hidden="true">↗</span><div><h2 id="posting-title">โพสต์กลุ่ม Facebook</h2><p>ทุกกลุ่มใน Your groups · ข้ามกลุ่มที่ไม่มี Anonymous post</p></div></div><span className="pill">{state.authStatus === "logged_out" ? "ยังไม่ได้เข้าสู่ระบบ" : state.authStatus === "logged_in" ? "เข้าสู่ระบบแล้ว" : "บัญชีที่บันทึกไว้"}</span></div>
      <div className="posting-session"><span className={`worker-indicator ${state.browserOpen ? "online" : "unset"}`} /><div><strong>{state.browserOpen ? "Chrome ของ DataView เปิดอยู่" : "ใช้การล็อกอินร่วมกับ DataView"}</strong><p>หากเคยเข้าสู่ระบบไว้แล้ว โปรแกรมจะใช้บัญชีนั้นต่อ หากหมดอายุให้ล็อกอินใน Chrome อีกครั้ง</p></div></div>
      <div className="posting-steps" aria-label="ขั้นตอนการโพสต์">
        <div className={state.browserOpen ? "done" : ""}><span>1</span><strong>เปิด Facebook</strong><small>ใช้บัญชีที่บันทึกไว้</small></div>
        <div className={state.scanComplete ? "done" : ""}><span>2</span><strong>อ่านรายชื่อกลุ่ม</strong><small>ตรวจจำนวนให้ครบ</small></div>
        <div><span>3</span><strong>ตรวจแล้วเริ่มโพสต์</strong><small>บันทึกผลทีละกลุ่ม</small></div>
      </div>
      <div className="posting-presets">
        <div className="posting-preset-heading"><div><h3>ชุดโพสต์ที่บันทึกไว้</h3><p>เลือกชื่อเพื่อเรียกข้อความและการแนบรูปกลับมาใช้</p></div><span>{presets.length} ชุด</span></div>
        <div className="posting-preset-row"><label htmlFor="posting-preset">เลือกชุดโพสต์</label><select id="posting-preset" value={selectedPreset} disabled={busy || state.hasDraft || !presets.length} onChange={event => { setConfirmDelete(false); if (event.target.value) presetAction("load", event.target.value); else setSelectedPreset(""); }}><option value="">{presets.length ? "เลือกชุดที่บันทึกไว้…" : "ยังไม่มีชุดที่บันทึกไว้"}</option>{presets.map(preset => <option value={preset.id} key={preset.id}>{preset.name}</option>)}</select><button className="posting-secondary posting-delete" disabled={busy || state.hasDraft || !selectedPreset} onClick={() => setConfirmDelete(true)}>ลบชุดที่เลือก</button></div>
        {confirmDelete && <div className="posting-delete-confirm" role="group" aria-label="ยืนยันลบชุดโพสต์"><span>ลบ “{presets.find(preset => preset.id === selectedPreset)?.name}” ออกจากรายการ?</span><button className="posting-secondary posting-delete" onClick={() => presetAction("delete")}>ยืนยันลบชุด</button><button className="posting-secondary" onClick={() => setConfirmDelete(false)}>ยกเลิก</button></div>}
        <div className="posting-preset-row"><label htmlFor="posting-preset-name">ชื่อชุดใหม่</label><input id="posting-preset-name" value={presetName} maxLength={100} disabled={busy || state.hasDraft} onChange={event => setPresetName(event.target.value)} placeholder="เช่น งานรีวิว Carslan เดือนพฤศจิกายน" /><button className="posting-secondary" disabled={busy || state.hasDraft || !content || !message.trim() || !presetName.trim()} onClick={() => presetAction("save")}>บันทึกเป็นชุดใหม่</button></div>
        <p className="input-help">บันทึกข้อความและการแนบรูปตามที่แสดงด้านล่าง · ข้อความ รูป หรือการแนบรูปต่างจากเดิมถือเป็นคนละงาน</p>
      </div>
      <div className="posting-content">
        <div className="posting-message"><label htmlFor="posting-message">ข้อความโพสต์</label><textarea id="posting-message" disabled={busy || state.hasDraft || !content} value={message} maxLength={60000} onChange={event => setMessage(event.target.value)} placeholder="พิมพ์ข้อความที่ต้องการโพสต์…" rows={15} /><p className="input-help">แก้ข้อความได้ที่นี่ ข้อความนี้จะใช้เมื่อเตรียมตัวอย่างหรือเริ่มโพสต์ · กดบันทึกเป็นชุดใหม่เพื่อเก็บไว้เลือกครั้งหน้า</p></div>
        <figure className="posting-image"><label className="posting-attach"><input type="checkbox" checked={attachPending ?? attached} disabled={busy || state.hasDraft || !content} onChange={event => changeAttachment(event.target.checked)} /><span>แนบรูปภาพ</span></label>{content && (attached ? <img src={content.imagePreview} alt="รูปที่เลือกสำหรับแนบโพสต์" /> : <div className="posting-no-image">ไม่แนบรูปภาพ</div>)}<figcaption title={content?.imageName}>{!content ? "กำลังโหลดรูป…" : attached ? content.imageName : "โพสต์ข้อความอย่างเดียว"}</figcaption><button className="posting-secondary" disabled={busy || state.hasDraft} onClick={chooseImage}>{choosingImage ? "กำลังเลือกรูป…" : "เปลี่ยนรูป"}</button><p>JPG, PNG, WebP · ไม่เกิน 20 MB</p><p>การแนบรูปเป็นตัวเลือก<br />รูปต่างจากเดิม = งานคนละชุด</p></figure>
      </div>
      <div className="posting-controls">
        <div className="chrome-visibility"><label><input role="switch" type="checkbox" checked={state.chromeVisible !== false} disabled={changingVisibility} onChange={event => changeVisibility(event.target.checked)} /><span>แสดงการทำงานใน Chrome</span></label><p>{state.visibilityPending ? "กำลังปรับหน้าต่าง Chrome…" : "ปิดตัวเลือกเพื่อย่อหน้าต่าง Chrome งานยังทำต่อได้"}</p></div>
        <div className="posting-actions"><button className="posting-secondary" disabled={busy} onClick={() => command("open")}>1. เปิด Facebook</button><button className="posting-secondary" disabled={busy || !state.browserOpen || state.hasDraft} onClick={() => command("scan")}>2. อ่านรายชื่อกลุ่ม</button><button className="posting-secondary" disabled={busy || !state.scanComplete || !selectedCount || state.hasDraft || !message.trim()} onClick={() => command("preview")}>เตรียมตัวอย่าง (ไม่ส่ง)</button>{state.hasDraft && <button className="posting-secondary" disabled={busy} onClick={() => command("close_draft")}>ปิดตัวอย่าง / ร่างโพสต์</button>}</div>
        <div className="posting-start"><div><label htmlFor="posting-interval">เว้นระหว่างกลุ่ม</label><div className="posting-interval"><input id="posting-interval" type="number" min={1} max={3600} step={1} value={interval} onChange={event => setIntervalValue(event.target.value)} disabled={busy} /><span>วินาที</span></div></div><button className="primary-button" disabled={busy || !state.scanComplete || !selectedCount || state.hasDraft || !content || !message.trim()} onClick={() => command("post")}>3. เริ่มโพสต์ / ทำต่อ</button></div>
        <p className="input-help">ส่งสำเร็จแล้วรอ 2 วินาทีก่อนปิดแท็บ · กลุ่มที่โพสต์รออนุมัติเต็มจะถูกข้าม ส่วนข้อจำกัดของบัญชีจะหยุดทั้งงาน</p>
      </div>
      <div className={`posting-status ${state.status === "error" ? "has-error" : ""}`} role="status">{busy && <span className="spinner" />}<div><strong>{state.message}</strong><p>{state.hasDraft ? "ตรวจข้อความ (และรูปถ้าแนบ) ใน Chrome แล้วปิดร่างโดยไม่ส่ง ก่อนเริ่มโพสต์" : "ใช้ Chrome ทีละงานร่วมกับโหมดวิเคราะห์ เพื่อรักษาการล็อกอินชุดเดียวกัน"}</p></div>{busy && <button className="cancel-button" disabled={sending} onClick={() => command("stop")}>หยุด</button>}{!busy && state.browserOpen && <button className="cancel-button" onClick={() => command("close")}>ปิด Chrome</button>}</div>
      {error && <div className="error-box posting-error" role="alert">{error}</div>}
      {state.visibilityError && <div className="error-box posting-error" role="alert">{state.visibilityError}</div>}
    </section>
    <section className="results" aria-labelledby="posting-results-title">
      <div className="results-heading"><div><h2 id="posting-results-title">รายการกลุ่มและผลการโพสต์</h2><p>{state.scanComplete ? `อ่านรายชื่อครบ ${state.groups.length.toLocaleString("th-TH")} กลุ่มแล้ว` : "อ่านรายชื่อก่อนเริ่ม เพื่อให้ตรวจสอบทุกกลุ่มได้ครบ"}</p></div><span className="result-badge complete">Anonymous post</span></div>
      <div className="metric-grid posting-metrics"><div className="metric-card"><div className="metric-top">ส่งแล้ว / รออนุมัติ</div><div className="metric-value">{sent}<span>กลุ่ม</span></div><p>การส่งแล้วอาจยังรอผู้ดูแลอนุมัติ</p></div><div className="metric-card"><div className="metric-top">ข้ามกลุ่ม</div><div className="metric-value">{skipped}<span>กลุ่ม</span></div><p>ไม่มี Anonymous post หรือโพสต์รออนุมัติเต็ม</p></div><div className="metric-card"><div className="metric-top">ต้องตรวจสอบ</div><div className="metric-value">{review}<span>กลุ่ม</span></div><p>ตรวจสถานะก่อนลองส่งอีกครั้ง</p></div></div>
      <div className="table-panel"><div className="table-heading"><h3>กลุ่มใน Your groups</h3><span>งานชุดเดิมที่ส่งแล้วจะไม่ส่งซ้ำอัตโนมัติ</span></div>
        {state.scanComplete && <div className="posting-group-filter"><div><label htmlFor="posting-group-search">ค้นหาชื่อกลุ่ม</label><input id="posting-group-search" type="search" value={groupSearch} onChange={event => setGroupSearch(event.target.value)} placeholder="พิมพ์ชื่อกลุ่มที่ต้องการค้นหา…" /></div><p><strong>เลือกโพสต์ {selectedCount} จาก {state.groups.length} กลุ่ม</strong><span>พบ {visibleGroups.length} กลุ่ม · การค้นหาไม่เปลี่ยนกลุ่มที่เลือก</span></p></div>}
        {state.groups.length ? visibleGroups.length ? <div className="table-scroll"><table className="posting-table"><thead><tr><th className="posting-select-column">โพสต์</th><th>กลุ่ม</th><th>ผลการทำงาน</th><th><span className="sr-only">ลิงก์กลุ่ม</span></th></tr></thead><tbody>{visibleGroups.map(({ group, index }) => <tr key={group.url} className={group.selected === false ? "posting-unselected" : undefined}><td className="posting-select-column"><input type="checkbox" aria-label={`โพสต์ใน ${group.name}`} checked={group.selected !== false} disabled={busy || state.hasDraft || !state.scanComplete} onChange={event => selectGroup(group.url, event.target.checked)} /></td><td><span className="posting-group-number">{index + 1}</span>{group.name}</td><td><span className={`posting-result ${group.status}`} title={group.detail}>{group.label}</span></td><td><a className="clip-link" href={group.url} target="_blank" rel="noopener noreferrer">เปิดกลุ่ม</a></td></tr>)}</tbody></table></div> : <div className="empty-state"><h3>ไม่พบชื่อกลุ่มที่ค้นหา</h3><p>ลองใช้คำค้นอื่นหรือล้างช่องค้นหาเพื่อดูทุกกลุ่ม</p></div> : <div className="empty-state"><h3>พร้อมอ่านรายชื่อกลุ่มของคุณ</h3><p>เปิด Facebook แล้วกดอ่านรายชื่อกลุ่ม โปรแกรมจะเลื่อนหน้าเพื่อเก็บรายชื่อทั้งหมด</p></div>}
      </div>
      <details className="posting-log"><summary>บันทึกการทำงาน · {state.logs.length} รายการ</summary><div>{state.logs.length ? state.logs.map((log, index) => <p key={index}><time>{new Date(log.time).toLocaleTimeString("th-TH", { timeZone: "Asia/Bangkok" })}</time>{log.message}</p>) : <p>ยังไม่มีรายการทำงาน</p>}</div></details>
      <p className="data-note">ประวัติการส่งเก็บใน DataView เพื่อกลับมาทำต่อโดยไม่โพสต์ซ้ำ รายการที่ยืนยันผลไม่ได้จะเก็บไว้ให้ตรวจสอบก่อนส่งอีกครั้ง</p>
    </section>
  </div>;
}
