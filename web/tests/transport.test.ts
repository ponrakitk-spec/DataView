import { test } from "node:test";
import assert from "node:assert/strict";
import { apiRequest, isDesktop } from "../src/lib/transport";

test("web requests keep using the deployed API", async () => {
  const original = globalThis.fetch;
  try {
    globalThis.fetch = async (url, init) => {
      assert.equal(url, "/api/worker");
      assert.equal(init?.headers, undefined);
      return Response.json({ status: "online" });
    };
    assert.equal(isDesktop(), false);
    assert.equal((await apiRequest("/api/worker")).status, 200);
  } finally { globalThis.fetch = original; }
});

test("desktop requests use the native bridge without network credentials", async () => {
  const original = globalThis.fetch;
  const calls: unknown[] = [];
  Object.defineProperty(globalThis, "window", { configurable: true, value: { __DATAVIEW_DESKTOP__: true, pywebview: { api: { request: async (...args: unknown[]) => { calls.push(args); return { status: 202, body: { jobId: "fixture", status: "queued" } }; } } } } });
  try {
    globalThis.fetch = async () => { throw new Error("Desktop must not fetch a remote backend"); };
    const response = await apiRequest("/api/analyze", { method: "POST", body: JSON.stringify({ amount: 2 }) });
    assert.equal(response.status, 202);
    assert.equal((await response.json()).status, "queued");
    assert.deepEqual(calls, [["POST", "/api/analyze", { amount: 2 }]]);
  } finally { globalThis.fetch = original; Reflect.deleteProperty(globalThis, "window"); }
});

test("desktop cancellation interrupts a pending native request", async () => {
  let finish: ((value: { status: number; body: unknown }) => void) | undefined;
  Object.defineProperty(globalThis, "window", { configurable: true, value: { __DATAVIEW_DESKTOP__: true, pywebview: { api: { request: () => new Promise(resolve => { finish = resolve; }) } } } });
  try {
    const controller = new AbortController();
    const request = apiRequest("/api/analyze", { method: "POST", body: "{}", signal: controller.signal });
    await new Promise(resolve => setTimeout(resolve, 0));
    controller.abort();
    await assert.rejects(request, { name: "AbortError" });
    finish?.({ status: 202, body: {} });
  } finally { Reflect.deleteProperty(globalThis, "window"); }
});
