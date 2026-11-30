// Smoke-test the packaged app with an isolated LOCALAPPDATA. No Facebook access.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, mkdir, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { createServer } from "node:net";
const { chromium } = createRequire(new URL("../web/package.json", import.meta.url))("playwright-core");
const exe = path.resolve(process.argv[2] || "build/posting-release/DataView.exe");
const sandbox = await mkdtemp(path.join(tmpdir(), "dataview-posting-qa-"));
const probe = createServer();
await new Promise(resolve => probe.listen(0, "127.0.0.1", resolve));
const port = probe.address().port;
await new Promise(resolve => probe.close(resolve));
const child = spawn(exe, ["--debug-port", String(port)], { windowsHide: true, env: { ...process.env, LOCALAPPDATA: sandbox }, stdio: "ignore" });
let browser;
try {
  const until = Date.now() + 45_000;
  while (true) {
    try { const response = await fetch(`http://127.0.0.1:${port}/json/version`); if (response.ok) break; } catch { /* startup */ }
    if (child.exitCode !== null || Date.now() > until) throw new Error("Packaged app did not start its WebView2 UI");
    await new Promise(resolve => setTimeout(resolve, 400));
  }
  browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`);
  const pages = browser.contexts().flatMap(context => context.pages());
  const page = pages.find(page => page.url().includes("index.html")) || pages[0];
  assert.ok(page, "Expected a WebView2 page");
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.getByRole("button", { name: "โพสต์กลุ่ม Facebook", exact: true }).waitFor({ timeout: 20_000 });
  await page.getByRole("button", { name: "โพสต์กลุ่ม Facebook", exact: true }).click();
  await page.waitForFunction(() => document.querySelector("#posting-message")?.value.includes("Carslan"));
  assert.equal(await page.getByRole("button", { name: "1. เปิด Facebook", exact: true }).isEnabled(), true);
  assert.equal(await page.getByRole("button", { name: "3. เริ่มโพสต์ / ทำต่อ", exact: true }).isEnabled(), false);
  assert.equal(await page.getByRole("button", { name: "Log in", exact: true }).isEnabled(), true);
  await page.getByRole("switch", { name: "แสดงการทำงานใน Chrome", exact: true }).uncheck();
  await page.waitForFunction(() => !document.querySelector('.chrome-visibility input').disabled);
  const result = await page.evaluate(async () => {
    const api = window.pywebview.api;
    return {
      state: await api.request("GET", "/api/posting"),
      invalidPost: await api.request("POST", "/api/posting", { action: "post" }),
      invalidFile: await api.request("POST", "/api/posting", { action: "open", imagePath: "C:/secret.txt" }),
      invalidImage: await api.request("POST", "/api/posting/image", { path: "C:/secret.jpg" }),
      invalidSelection: await api.request("POST", "/api/posting", { action: "selection", url: "https://www.facebook.com/groups/123/", selected: false }),
    };
  });
  assert.equal(result.state.body.browserOpen, false);
  assert.equal(result.state.body.chromeVisible, false);
  assert.equal(result.state.body.groups.length, 0);
  assert.equal(result.invalidPost.status, 400);
  assert.equal(result.invalidFile.status, 400);
  assert.equal(result.invalidImage.status, 400);
  assert.equal(result.invalidSelection.status, 400);
  assert.equal(await page.getByRole("button", { name: "เปลี่ยนรูป", exact: true }).isEnabled(), true);
  await page.locator(".posting-image img").waitFor();
  assert.equal(await page.locator(".posting-image img").evaluate(image => image.complete && image.naturalWidth === 853), true);
  const message = page.getByLabel("ข้อความโพสต์", { exact: true });
  const originalMessage = await message.inputValue();
  await page.getByLabel("ชื่อชุดใหม่", { exact: true }).fill("QA ชุดต้นฉบับ");
  await page.getByRole("button", { name: "บันทึกเป็นชุดใหม่", exact: true }).click();
  await page.waitForFunction(() => !!document.querySelector('#posting-preset').value);
  const firstId = await page.getByLabel("เลือกชุดโพสต์", { exact: true }).inputValue();
  await message.fill("ข้อความใหม่ทดสอบแพ็กเกจ ✨\nพร้อมรูปที่เลือกไว้");
  await page.getByLabel("ชื่อชุดใหม่", { exact: true }).fill("QA ชุดใหม่");
  await page.getByRole("button", { name: "บันทึกเป็นชุดใหม่", exact: true }).click();
  await page.waitForFunction(id => document.querySelector('#posting-preset').value !== id && !!document.querySelector('#posting-preset').value, firstId);
  await page.getByLabel("เลือกชุดโพสต์", { exact: true }).selectOption(firstId);
  await page.waitForFunction(id => document.querySelector('#posting-preset').value === id, firstId);
  assert.equal(await message.inputValue(), originalMessage);
  await page.getByRole("button", { name: "ลบชุดที่เลือก", exact: true }).click();
  await page.getByRole("button", { name: "ยืนยันลบชุด", exact: true }).click();
  await page.waitForFunction(() => document.querySelectorAll('#posting-preset option').length === 2);
  assert.equal(await message.inputValue(), originalMessage);
  const output = fileURLToPath(new URL("./test-results/", import.meta.url));
  const attachImage = page.getByRole("checkbox", { name: "แนบรูปภาพ", exact: true });
  await attachImage.uncheck();
  await page.waitForFunction(async () => {
    const saved = await window.pywebview.api.request("GET", "/api/posting/content");
    return saved.body.includeImage === false && !document.querySelector('.posting-image img');
  });
  await page.getByLabel("ชื่อชุดใหม่", { exact: true }).fill("QA ข้อความอย่างเดียว");
  await page.getByRole("button", { name: "บันทึกเป็นชุดใหม่", exact: true }).click();
  await page.waitForFunction(() => document.querySelector('#posting-preset')?.selectedOptions[0]?.textContent === "QA ข้อความอย่างเดียว");
  const textOnlyPreset = await page.getByLabel("เลือกชุดโพสต์", { exact: true }).inputValue();
  await attachImage.check();
  await page.waitForFunction(async () => {
    const saved = await window.pywebview.api.request("GET", "/api/posting/content");
    return saved.body.includeImage === true && Boolean(document.querySelector('.posting-image img'));
  });
  await page.getByLabel("เลือกชุดโพสต์", { exact: true }).selectOption("");
  await page.getByLabel("เลือกชุดโพสต์", { exact: true }).selectOption(textOnlyPreset);
  await page.waitForFunction(async () => {
    const saved = await window.pywebview.api.request("GET", "/api/posting/content");
    return saved.body.includeImage === false && !document.querySelector('.posting-attach input').checked && !document.querySelector('.posting-image img');
  });
  await attachImage.check();
  await page.locator('.posting-image img').waitFor();
  await mkdir(output, { recursive: true });
  await page.screenshot({ path: path.join(output, "packaged-posting.png"), fullPage: true });
  await page.getByRole("button", { name: "วิเคราะห์ยอดวิว", exact: true }).click();
  await page.getByRole("heading", { name: "เริ่มวิเคราะห์ช่อง", exact: true }).waitFor();
  assert.deepEqual(errors, []);
  console.log("PASS: packaged EXE, real Python bridge, editable message, named presets save/load/delete, bundled image, posting guards, mode switching. Isolated app data; no Chrome opened and no Facebook posts.");
} finally {
  if (browser) await browser.close().catch(() => {});
  // Terminate only this smoke-test process tree; no user DataView instance.
  if (child.exitCode === null) await new Promise(resolve => {
    const stop = spawn("taskkill", ["/PID", String(child.pid), "/T", "/F"], { windowsHide: true, stdio: "ignore" });
    stop.on("close", resolve); stop.on("error", resolve);
  });
  if (path.dirname(path.resolve(sandbox)) === path.resolve(tmpdir()) && path.basename(sandbox).startsWith("dataview-posting-qa-")) {
    await rm(sandbox, { recursive: true, force: true, maxRetries: 10, retryDelay: 250 }).catch(() => {});
  }
}
