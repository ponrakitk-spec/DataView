type BridgeResponse = { status: number; body: unknown };
interface DesktopBridge { request(method: string, path: string, body?: unknown): Promise<BridgeResponse> }
declare global {
  interface Window {
    __DATAVIEW_DESKTOP__?: boolean;
    pywebview?: { api?: DesktopBridge };
  }
}
export function isDesktop(): boolean {
  return typeof window !== "undefined" && window.__DATAVIEW_DESKTOP__ === true;
}
async function desktopBridge(signal?: AbortSignal | null): Promise<DesktopBridge> {
  if (window.pywebview?.api?.request) return window.pywebview.api;
  return new Promise((resolve, reject) => {
    const cleanup = () => { clearTimeout(timer); window.removeEventListener("pywebviewready", ready); signal?.removeEventListener("abort", abort); };
    const ready = () => { cleanup(); if (window.pywebview?.api?.request) resolve(window.pywebview.api); else reject(new Error("ตัวดึงข้อมูลยังไม่พร้อม กรุณาเปิด DataView ใหม่")); };
    const abort = () => { cleanup(); reject(new DOMException("Cancelled", "AbortError")); };
    const timer = setTimeout(() => { cleanup(); reject(new Error("เปิดตัวดึงข้อมูลไม่สำเร็จ กรุณาปิดแล้วเปิด DataView ใหม่")); }, 20_000);
    window.addEventListener("pywebviewready", ready);
    signal?.addEventListener("abort", abort, { once: true });
    if (signal?.aborted) abort();
  });
}
export async function apiRequest(path: string, init: RequestInit = {}): Promise<Response> {
  if (!isDesktop()) return fetch(path, init);
  const signal = init.signal;
  if (signal?.aborted) throw new DOMException("Cancelled", "AbortError");
  const bridge = await desktopBridge(signal);
  const body = typeof init.body === "string" ? JSON.parse(init.body) : null;
  const response = await new Promise<BridgeResponse>((resolve, reject) => {
    const abort = () => reject(new DOMException("Cancelled", "AbortError"));
    signal?.addEventListener("abort", abort, { once: true });
    bridge.request(init.method || "GET", path, body).then(resolve, reject).finally(() => signal?.removeEventListener("abort", abort));
    if (signal?.aborted) abort();
  });
  return new Response(JSON.stringify(response.body), { status: response.status, headers: { "Content-Type": "application/json" } });
}
