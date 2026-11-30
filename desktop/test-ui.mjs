// Local UI rehearsal with a stub native bridge. Never contacts Facebook.
import assert from "node:assert/strict";
import { readFile, mkdir } from "node:fs/promises";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";
const { chromium } = createRequire(new URL("../web/package.json", import.meta.url))("playwright-core");
const root = path.resolve(fileURLToPath(new URL("./ui-dist/", import.meta.url)));
const output = fileURLToPath(new URL("./test-results/", import.meta.url));
await mkdir(output, { recursive: true });
const content = {
  includeImage: true,
  message: (await readFile(new URL("./post_assets/message.txt", import.meta.url), "utf8")).replace(/\n$/, ""),
  imageName: "carslan-original.jpg",
  imagePreview: "data:image/jpeg;base64," + (await readFile(new URL("./post_assets/carslan-original.jpg", import.meta.url))).toString("base64"),
};
const server = createServer(async (request, response) => {
  try {
    const pathname = decodeURIComponent(new URL(request.url, "http://localhost").pathname);
    const target = path.resolve(root, "." + (pathname === "/" ? "/index.html" : pathname));
    if (!target.startsWith(root + path.sep) && target !== path.join(root, "index.html")) throw new Error();
    const mime = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2", ".woff": "font/woff" }[path.extname(target)];
    const data = await readFile(target);
    response.writeHead(200, { "Content-Type": mime || "application/octet-stream" }); response.end(data);
  } catch { response.writeHead(404); response.end(); }
});
await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
const browser = await chromium.launch({ channel: "chrome", headless: true });
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1100 } });
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.addInitScript(content => {
    const state = { status: "idle", message: "พร้อมเปิด Facebook", busy: false, browserOpen: false, scanComplete: false, hasDraft: false, chromeVisible: true, visibilityPending: false, visibilityError: "", authStatus: "logged_out", groups: [], logs: [] };
    window.testCommands = [];
    let presets = [];
    window.pywebview = { api: { request: async (method, path, body) => {
      if (path === "/api/worker") return { status: 200, body: { status: "online" } };
      if (path === "/api/posting/content") {
        if (method === "POST") {
          content.message = body.message;
          if (typeof body.includeImage === "boolean") content.includeImage = body.includeImage;
        }
        return { status: 200, body: structuredClone(content) };
      }
      if (path === "/api/posting/presets") {
        if (method === "GET") return { status: 200, body: { presets } };
        let selectedId = "";
        if (body.action === "save") { selectedId = String(presets.length + 1); content.message = body.message; presets.push({ id: selectedId, name: body.name, content: structuredClone(content) }); }
        if (body.action === "load") { selectedId = body.id; Object.assign(content, presets.find(p => p.id === body.id).content); }
        if (body.action === "delete") presets = presets.filter(p => p.id !== body.id);
        return { status: 200, body: { content: structuredClone(content), presets: structuredClone(presets), selectedId } };
      }
      if (path === "/api/posting/image") { content.imageName = "new-campaign.png"; return { status: 200, body: structuredClone(content) }; }
      if (path !== "/api/posting") return { status: 404, body: { error: "Unknown endpoint" } };
      if (method === "POST") {
        window.testCommands.push(body.action === "visibility" ? `visibility:${body.visible}` : body.action);
        if (body.action === "open" || body.action === "login") { state.browserOpen = true; state.authStatus = "logged_in"; }
        if (body.action === "logout") { state.browserOpen = true; state.authStatus = "logged_out"; state.scanComplete = false; state.groups = []; }
        if (body.action === "visibility") state.chromeVisible = body.visible;
        if (body.action === "scan") { state.scanComplete = true; state.groups = ["กลุ่มรีวิวสินค้า", "กลุ่มบิวตี้และสกินแคร์", "กลุ่มครีเอเตอร์"].map((name, i) => ({ name, url: `https://www.facebook.com/groups/${i + 1}/`, selected: true, status: "waiting", label: "ยังไม่ได้ทำ" })); }
        if (body.action === "selection") state.groups.find(group => group.url === body.url).selected = body.selected;
        if (body.action === "preview") { state.hasDraft = true; state.message = "เตรียมตัวอย่างแล้ว ยังไม่ได้กดส่ง"; }
        if (body.action === "close_draft") state.hasDraft = false;
        if (body.action === "post") { state.busy = true; state.message = "กำลังโพสต์กลุ่ม Facebook"; }
        if (body.action === "stop") {
          state.busy = false; state.status = "stopped"; state.message = "หยุดแล้ว เก็บประวัติไว้ป้องกันส่งซ้ำ";
          state.groups[0] = { ...state.groups[0], status: "published", label: "เผยแพร่แล้ว" };
          state.groups[1] = { ...state.groups[1], status: "pending_limit", label: "ข้าม: โพสต์รออนุมัติเต็ม" };
          state.groups[2] = { ...state.groups[2], status: "needs_review", label: "ต้องตรวจสอบก่อนส่งซ้ำ" };
        }
        if (body.action === "close") { state.browserOpen = false; state.scanComplete = false; state.hasDraft = false; }
      }
      return { status: 200, body: structuredClone(state) };
    } } };
  }, content);
  await page.goto(`http://127.0.0.1:${server.address().port}/`);
  await page.getByRole("button", { name: "โพสต์กลุ่ม Facebook", exact: true }).waitFor();
  await page.getByLabel("ลิงก์ช่องหรือโปรไฟล์", { exact: false }).fill("https://www.youtube.com/@Google/videos");
  await page.getByRole("button", { name: "โพสต์กลุ่ม Facebook", exact: true }).click();
  const message = page.getByLabel("ข้อความโพสต์", { exact: true });
  await page.waitForFunction(() => document.querySelector("#posting-message")?.value.includes("Carslan"));
  assert.equal(await message.inputValue(), content.message);
  await page.getByLabel("ชื่อชุดใหม่", { exact: true }).fill("ชุดต้นฉบับ");
  await page.getByRole("button", { name: "บันทึกเป็นชุดใหม่", exact: true }).click();
  await page.waitForFunction(() => document.querySelector('#posting-preset').value === '1');
  await message.fill("ข้อความใหม่ที่แก้ไข 💄\nพร้อมรูปชุดใหม่");
  await page.getByRole("button", { name: "เปลี่ยนรูป", exact: true }).click();
  await page.getByText("new-campaign.png", { exact: true }).waitFor();
  assert.equal(await message.inputValue(), "ข้อความใหม่ที่แก้ไข 💄\nพร้อมรูปชุดใหม่");
  await page.getByLabel("ชื่อชุดใหม่", { exact: true }).fill("งานชุดใหม่");
  await page.getByRole("button", { name: "บันทึกเป็นชุดใหม่", exact: true }).click();
  await page.waitForFunction(() => document.querySelector('#posting-preset').value === '2');
  await page.getByLabel("เลือกชุดโพสต์", { exact: true }).selectOption("1");
  await page.waitForFunction(() => document.querySelector('#posting-preset').value === '1');
  assert.equal(await message.inputValue(), content.message);
  await page.getByText("carslan-original.jpg", { exact: true }).waitFor();
  await page.getByLabel("เลือกชุดโพสต์", { exact: true }).selectOption("2");
  await page.waitForFunction(() => document.querySelector('#posting-preset').value === '2');
  assert.equal(await message.inputValue(), "ข้อความใหม่ที่แก้ไข 💄\nพร้อมรูปชุดใหม่");
  await page.getByRole("button", { name: "ลบชุดที่เลือก", exact: true }).click();
  await page.getByRole("button", { name: "ยืนยันลบชุด", exact: true }).click();
  await page.waitForFunction(() => document.querySelectorAll('#posting-preset option').length === 2);
  assert.equal(await message.inputValue(), "ข้อความใหม่ที่แก้ไข 💄\nพร้อมรูปชุดใหม่");
  assert.equal(await page.getByRole("button", { name: "2. อ่านรายชื่อกลุ่ม", exact: true }).isEnabled(), false);
  const attachImage = page.getByRole("checkbox", { name: "แนบรูปภาพ", exact: true });
  await attachImage.uncheck();
  await page.waitForFunction(() => !document.querySelector('.posting-image img'));
  await page.getByLabel("ชื่อชุดใหม่", { exact: true }).fill("QA ข้อความอย่างเดียว");
  await page.getByRole("button", { name: "บันทึกเป็นชุดใหม่", exact: true }).click();
  await page.waitForFunction(() => document.querySelector('#posting-preset')?.selectedOptions[0]?.textContent === "QA ข้อความอย่างเดียว");
  const textOnlyPreset = await page.getByLabel("เลือกชุดโพสต์", { exact: true }).inputValue();
  await attachImage.check();
  await page.locator('.posting-image img').waitFor();
  await page.getByLabel("เลือกชุดโพสต์", { exact: true }).selectOption("");
  await page.getByLabel("เลือกชุดโพสต์", { exact: true }).selectOption(textOnlyPreset);
  await page.waitForFunction(() => !document.querySelector('.posting-attach input').checked && !document.querySelector('.posting-image img'));
  await attachImage.check();
  await page.locator('.posting-image img').waitFor();
  await page.screenshot({ path: path.join(output, "posting-ready.png"), fullPage: true });
  await page.getByRole("button", { name: "Log in", exact: true }).click();
  await page.getByRole("button", { name: "Log out", exact: true }).click();
  await page.waitForFunction(() => document.querySelector('.facebook-account-label')?.innerText.includes('ยังไม่ได้เข้าสู่ระบบ'));
  await page.getByRole("button", { name: "Log in", exact: true }).click();
  await page.getByRole("button", { name: "1. เปิด Facebook", exact: true }).click();
  await page.getByRole("button", { name: "2. อ่านรายชื่อกลุ่ม", exact: true }).click();
  await page.locator(".posting-table tbody tr").first().waitFor();
  assert.equal(await page.locator(".posting-table tbody tr").count(), 3);
  const groupChecks = page.locator('.posting-table input[type="checkbox"]');
  assert.equal(await page.locator('.posting-table input:checked').count(), 3);
  await groupChecks.nth(0).uncheck();
  await page.getByText("เลือกโพสต์ 2 จาก 3 กลุ่ม", { exact: true }).waitFor();
  const groupSearch = page.getByLabel("ค้นหาชื่อกลุ่ม", { exact: true });
  await groupSearch.fill("รีวิว");
  assert.equal(await page.locator(".posting-table tbody tr").count(), 1);
  assert.equal(await groupChecks.first().isChecked(), false);
  await groupSearch.fill("ไม่มีกลุ่มชื่อนี้");
  await page.getByRole("heading", { name: "ไม่พบชื่อกลุ่มที่ค้นหา", exact: true }).waitFor();
  await page.getByText("เลือกโพสต์ 2 จาก 3 กลุ่ม", { exact: true }).waitFor();
  await groupSearch.fill("");
  await groupChecks.nth(1).uncheck();
  await groupChecks.nth(2).uncheck();
  await page.getByText("เลือกโพสต์ 0 จาก 3 กลุ่ม", { exact: true }).waitFor();
  assert.equal(await page.getByRole("button", { name: "3. เริ่มโพสต์ / ทำต่อ", exact: true }).isEnabled(), false);
  assert.equal(await page.getByRole("button", { name: "เตรียมตัวอย่าง (ไม่ส่ง)", exact: true }).isEnabled(), false);
  for (let index = 0; index < 3; index++) await groupChecks.nth(index).check();
  await page.getByText("เลือกโพสต์ 3 จาก 3 กลุ่ม", { exact: true }).waitFor();
  await page.getByRole("button", { name: "เตรียมตัวอย่าง (ไม่ส่ง)", exact: true }).click();
  await page.getByRole("button", { name: "ปิดตัวอย่าง / ร่างโพสต์", exact: true }).waitFor();
  assert.equal(await attachImage.isEnabled(), false);
  assert.equal(await page.getByRole("button", { name: "เปลี่ยนรูป", exact: true }).isEnabled(), false);
  assert.equal(await message.isEnabled(), false);
  assert.equal(await groupChecks.first().isEnabled(), false);
  assert.equal(await page.getByLabel("เลือกชุดโพสต์", { exact: true }).isEnabled(), false);
  assert.equal(await page.getByRole("button", { name: "3. เริ่มโพสต์ / ทำต่อ", exact: true }).isEnabled(), false);
  await page.getByRole("button", { name: "ปิดตัวอย่าง / ร่างโพสต์", exact: true }).click();
  await page.getByRole("button", { name: "3. เริ่มโพสต์ / ทำต่อ", exact: true }).click();
  await page.getByRole("button", { name: "หยุด", exact: true }).waitFor();
  assert.equal(await groupChecks.first().isEnabled(), false);
  assert.equal(await page.getByRole("button", { name: "เปลี่ยนรูป", exact: true }).isEnabled(), false);
  await page.waitForFunction(() => document.querySelector('.workspace-navigation button').disabled);
  assert.equal(await page.getByRole("button", { name: "วิเคราะห์ยอดวิว", exact: true }).isEnabled(), false);
  assert.equal(await page.getByRole("button", { name: "Log out", exact: true }).isEnabled(), false);
  await page.getByRole("switch", { name: "แสดงการทำงานใน Chrome", exact: true }).uncheck();
  await page.waitForFunction(() => !document.querySelector('.chrome-visibility input').checked);
  await page.getByRole("switch", { name: "แสดงการทำงานใน Chrome", exact: true }).check();
  await page.getByRole("button", { name: "หยุด", exact: true }).click();
  await page.getByText("ต้องตรวจสอบก่อนส่งซ้ำ", { exact: true }).waitFor();
  assert.equal(await page.getByRole("link", { name: "เปิดโพสต์", exact: true }).count(), 0);
  assert.equal(await page.getByRole("columnheader", { name: "ลิงก์โพสต์", exact: true }).count(), 0);
  assert.equal(await page.locator('.posting-table thead th').count(), 4);
  assert.equal(await page.getByRole("link", { name: "เปิดกลุ่ม", exact: true }).count(), 3);
  assert.deepEqual(await page.locator(".posting-metrics .metric-value").allTextContents().then(values => values.map(v => v.replace(/\s/g, ""))), ["1กลุ่ม", "1กลุ่ม", "1กลุ่ม"]);
  await page.screenshot({ path: path.join(output, "posting-results.png"), fullPage: true });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: path.join(output, "posting-mobile.png"), fullPage: true });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
  await page.setViewportSize({ width: 1440, height: 1100 });
  await page.getByRole("button", { name: "วิเคราะห์ยอดวิว", exact: true }).click();
  assert.equal(await page.getByLabel("ลิงก์ช่องหรือโปรไฟล์", { exact: false }).inputValue(), "https://www.youtube.com/@Google/videos");
  assert.deepEqual(await page.evaluate(() => window.testCommands), ["login", "logout", "login", "open", "scan", "selection", "selection", "selection", "selection", "selection", "selection", "preview", "close_draft", "post", "visibility:false", "visibility:true", "stop", "close"]);
  assert.deepEqual(errors, []);
  console.log("PASS: preserved analysis state, original posting content, staged controls, preview, stop, per-group statuses, shared-session release, desktop/mobile layout; no browser errors. No Facebook requests.");
} finally {
  await browser.close(); server.close();
}
