"use client";

import { useEffect, useRef, useState } from "react";
import { apiRequest } from "@/lib/transport";

type Account = { busy: boolean; browserOpen: boolean; authStatus: "unknown" | "logged_in" | "logged_out" };
export default function FacebookAccount({ disabled, onBusy, onActivate }: { disabled: boolean; onBusy: (busy: boolean) => void; onActivate: () => void }) {
  const [state, setState] = useState<Account>({ busy: false, browserOpen: false, authStatus: "unknown" });
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const version = useRef(0);
  useEffect(() => { onBusy(sending || state.busy); }, [sending, state.busy, onBusy]);
  useEffect(() => {
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      const current = version.current;
      try {
        const response = await apiRequest("/api/posting");
        const data = await response.json();
        if (response.ok && !disposed && current === version.current) setState(data);
      } catch { /* The main panel shows connection errors. */ }
      if (!disposed) timer = setTimeout(poll, 1500);
    }
    poll();
    return () => { disposed = true; clearTimeout(timer); };
  }, []);
  async function command(action: "login" | "logout") {
    if (disabled || sending || state.busy) return;
    ++version.current;
    setSending(true); setError("");
    onActivate();
    try {
      const response = await apiRequest("/api/posting", { method: "POST", body: JSON.stringify({ action }) });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "จัดการบัญชีไม่สำเร็จ");
      setState(data);
    } catch (error) { setError(error instanceof Error ? error.message : "จัดการบัญชีไม่สำเร็จ"); }
    finally { setSending(false); }
  }
  const label = state.authStatus === "logged_in" ? "เข้าสู่ระบบแล้ว" : state.authStatus === "logged_out" ? "ยังไม่ได้เข้าสู่ระบบ" : "ใช้บัญชีที่บันทึกไว้";
  return <div className="sidebar-bottom facebook-account" aria-label="บัญชี Facebook">
    <div className="facebook-account-heading" title={`Facebook · ${label}`}><div className="avatar facebook-avatar" aria-hidden="true">f<span className={`account-dot ${state.authStatus}`} /></div><div className="facebook-account-label"><strong>Facebook</strong><span>{label}</span></div></div>
    <div className="facebook-account-actions"><button disabled={disabled || sending || state.busy} onClick={() => command("login")} title="เปิด Chrome เพื่อเข้าสู่ระบบ Facebook ด้วยตนเอง">Log in</button><button disabled={disabled || sending || state.busy || state.authStatus === "logged_out"} onClick={() => command("logout")} title="ล้างเฉพาะคุกกี้ Facebook ใน DataView">Log out</button></div>
    {error && <p className="facebook-account-error" role="alert">{error}</p>}
  </div>;
}
