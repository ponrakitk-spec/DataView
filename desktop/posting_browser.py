"""Selenium posting using the same Chrome factory/profile as DataView analysis."""
import re
import time
from urllib.parse import urlsplit

from selenium.common.exceptions import (ElementClickInterceptedException,
    ElementNotInteractableException, StaleElementReferenceException, WebDriverException)
from selenium.webdriver.common.by import By

from desktop.posting_store import (ANONYMOUS, ANONYMOUS_IDENTITY, CREATE_ANON, GROUPS_URL, GROUP_PENDING_LIMIT, PENDING,
    RATE_LIMIT, SUBMIT, SUBMITTED, SUCCESS, CheckRequired, Group, Restriction,
    canonical_group_url, GroupPendingLimit)



def visible(elements):
    for element in elements:
        try:
            if element.is_displayed():
                return element
        except StaleElementReferenceException:
            continue
    return None


def named(root, pattern, selector='[role="button"],button'):
    for element in root.find_elements(By.CSS_SELECTOR, selector):
        try:
            if element.is_displayed() and (pattern.fullmatch(element.text.strip()) or pattern.fullmatch((element.get_attribute("aria-label") or "").strip())):
                return element
        except StaleElementReferenceException:
            continue
    return None




def joined_group_rows(driver, main):
    """Read links only inside the joined section, not every group link in main."""
    return driver.execute_script(r"""
      const main = arguments[0];
      const joined = /^(?:All groups you['’]ve joined|Groups you['’]ve joined|กลุ่มทั้งหมดที่คุณเข้าร่วม|กลุ่มที่คุณเข้าร่วมทั้งหมด|กลุ่มที่คุณเข้าร่วม)\s*\(([\d,]+)\)$/i;
      const pending = /^(?:Pending group requests|คำขอเข้าร่วมกลุ่มที่รอดำเนินการ|คำขอเข้าร่วมกลุ่มที่รออยู่)\s*\([\d,]+\)$/i;
      const text = el => (el.innerText || '').replace(/\s+/g, ' ').trim();
      const visible = el => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';
      const headings = [...main.querySelectorAll('h1,h2,h3,h4,h5,h6,[role="heading"]')].filter(visible);
      let titles = headings.filter(el => joined.test(text(el)));
      // Some Facebook versions use spans instead of semantic heading elements.
      const leaves = [...main.querySelectorAll('span,div')].filter(el => visible(el) &&
        (joined.test(text(el)) || pending.test(text(el))) &&
        ![...el.children].some(child => joined.test(text(child)) || pending.test(text(child))));
      if (!titles.length) titles = leaves.filter(el => joined.test(text(el)));
      if (titles.length !== 1) return null;
      const title = titles[0];
      const level = el => Number(el.getAttribute('aria-level') || (/^H[1-6]$/.test(el.tagName) ? el.tagName[1] : 2));
      const after = (a, b) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
      const boundaries = [...new Set([...headings, ...leaves.filter(el => pending.test(text(el)))])]
        .filter(el => !title.contains(el) && !el.contains(title) && after(title, el) &&
          (pending.test(text(el)) || level(el) <= level(title)) &&
          !el.closest('a[href*="/groups/"]') && !el.querySelector('a[href*="/groups/"]'));
      boundaries.sort((a, b) => after(a, b) ? -1 : 1);
      const end = boundaries[0];
      const anchors = [...main.querySelectorAll('a[href*="/groups/"]')]
        .filter(a => !a.contains(title) && after(title, a) && (!end || after(a, end)))
        .map(a => ({url: a.href, name: (a.innerText || a.getAttribute('aria-label') || '').trim()}));
      return {expected: Number(text(title).match(joined)[1].replaceAll(',', '')), anchors};
    """, main)


class PostingBrowser:
    def __init__(self, driver, check, progress):
        self.driver, self.check, self.progress = driver, check, progress
        self.home = driver.current_window_handle
        self.draft = None
        self.phase = "เปิด Facebook"
        self.restore_window_state = "normal"
        self.focus_emulation = {}

    def set_focus_emulation(self, enabled):
        target = self.driver.current_window_handle
        if self.focus_emulation.get(target) != enabled:
            # A minimized Chrome window otherwise suspends requestAnimationFrame,
            # leaving React dialogs/transitions stuck even after a successful click.
            self.driver.execute_cdp_cmd("Emulation.setFocusEmulationEnabled", {"enabled": enabled})
            self.focus_emulation[target] = enabled

    def set_visible(self, show):
        info = self.driver.execute_cdp_cmd("Browser.getWindowForTarget", {})
        if not info:  # A closing Chrome can answer with nothing; keep the worker thread alive.
            raise WebDriverException("Chrome returned no window information")
        current = info["bounds"].get("windowState", "normal")
        if not show:
            self.set_focus_emulation(True)
            if current != "minimized":
                self.restore_window_state = current
                self.driver.execute_cdp_cmd("Browser.setWindowBounds", {"windowId": info["windowId"], "bounds": {"windowState": "minimized"}})
        else:
            if current == "minimized":
                self.driver.execute_cdp_cmd("Browser.setWindowBounds", {"windowId": info["windowId"], "bounds": {"windowState": "normal"}})
                if self.restore_window_state in {"maximized", "fullscreen"}:
                    self.driver.execute_cdp_cmd("Browser.setWindowBounds", {"windowId": info["windowId"], "bounds": {"windowState": self.restore_window_state}})
            self.set_focus_emulation(False)

    def auth_status(self):
        host = (urlsplit(self.driver.current_url).hostname or "").lower()
        if host != "facebook.com" and not host.endswith(".facebook.com"):
            return "unknown"
        return "logged_in" if self.driver.get_cookie("c_user") else "logged_out"

    def clear_facebook_cookies(self):
        # Delete only Facebook cookies in this Chrome profile. Do not log values.
        cookies = self.driver.execute_cdp_cmd("Storage.getCookies", {}).get("cookies", [])
        for cookie in cookies:
            domain = cookie.get("domain", "").lstrip(".").lower()
            if domain != "facebook.com" and not domain.endswith(".facebook.com"):
                continue
            target = {key: cookie[key] for key in ("name", "domain", "path")}
            if "partitionKey" in cookie:
                target["partitionKey"] = cookie["partitionKey"]
            self.driver.execute_cdp_cmd("Network.deleteCookies", target)

    def check_group_capacity(self):
        # Match the group's banner exactly, excluding text quoted in feed posts.
        texts = self.driver.execute_script("""
          const main = document.querySelector('[role="main"],main');
          if (!main) return [];
          return [...main.querySelectorAll('span,div,[role="alert"],[role="status"]')]
            .filter(e=>e.getClientRects().length && !e.closest('article,[role="article"]') && !e.querySelector('article,[role="article"]'))
            .map(e=>(e.innerText||'').replace(/\\s+/g,' ').trim())
            .filter(t=>t.length>0&&t.length<260);
        """)
        if any(GROUP_PENDING_LIMIT.fullmatch(text) for text in texts):
            raise GroupPendingLimit("กลุ่มนี้มีโพสต์รออนุมัติครบจำนวนแล้ว")

    def stage(self, phase):
        self.phase = phase
        self.progress(f"กำลัง{phase}…")

    def checkpoint(self):
        self.check()
        driver = self.driver
        if re.search(r"/(login(?:\.php)?|checkpoint|challenge|two_step_verification)(?:/|\?|$)", driver.current_url):
            raise CheckRequired("กรุณาล็อกอินหรือยืนยันตัวตนใน Chrome ของ DataView แล้วลองขั้นตอนนี้อีกครั้ง")
        texts = driver.execute_script("return [...document.querySelectorAll('[role=\"alert\"], [role=\"dialog\"], main h1, [role=\"main\"] h1')].filter(e=>e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden').map(e=>e.innerText||'')")
        for text in texts:
            if RATE_LIMIT.search(text):
                raise Restriction("Facebook แจ้งจำกัดการใช้งาน งานหยุดแล้ว กรุณารอให้ข้อจำกัดสิ้นสุดก่อนทำต่อ")
        if visible(driver.find_elements(By.CSS_SELECTOR, 'input[type="password"], iframe[src*="captcha"], [id*="captcha"]')):
            raise CheckRequired("กรุณาล็อกอินหรือยืนยันตัวตนใน Chrome ของ DataView ด้วยตนเอง")

    def wait(self, seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self.checkpoint()
            time.sleep(.2)

    def open(self):
        self.driver.get(GROUPS_URL)

    def wait_for_joined_section(self):
        # "eager" returns before Facebook has rendered; on timeout, scan() reports what is missing.
        until = time.monotonic() + 20
        while time.monotonic() < until:
            try:
                mains = [m for m in self.driver.find_elements(By.CSS_SELECTOR, '[role="main"],main') if m.is_displayed()]
                if len(mains) == 1 and joined_group_rows(self.driver, mains[0]) is not None:
                    return
            except StaleElementReferenceException:
                pass
            self.wait(.5)

    def scan(self):
        self.close_draft()
        self.driver.switch_to.window(self.home)
        self.check()
        self.driver.get(GROUPS_URL)
        self.wait_for_joined_section()
        seen, stable, expected = {}, 0, None
        for _ in range(300):
            self.checkpoint()
            mains = self.driver.find_elements(By.CSS_SELECTOR, '[role="main"],main')
            mains = [m for m in mains if m.is_displayed()]
            if len(mains) != 1:
                raise CheckRequired("ไม่พบส่วนรายชื่อกลุ่มหลัก กรุณาเปิด Your groups แล้วลองอ่านใหม่")
            main = mains[0]
            section = joined_group_rows(self.driver, main)
            if section is None:
                raise CheckRequired("อ่านจำนวนกลุ่มจากหัวข้อไม่ได้ จึงยังยืนยันว่าครบไม่ได้ ลองตั้งภาษา Facebook เป็นอังกฤษแล้วอ่านใหม่")
            expected = section["expected"]
            before = len(seen)
            anchors = section["anchors"]
            for item in anchors:
                url = canonical_group_url(item["url"])
                if not url:
                    continue
                name = item["name"].split("\n")[0].strip()
                if not name or re.fullmatch(r"View group|ดู(?:กลุ่ม)?", name, re.I):
                    name = seen[url].name if url in seen else url
                seen[url] = Group(url, name)
            self.progress(f"อ่านรายชื่อกลุ่ม {len(seen)}/{expected}")
            if len(seen) == expected:
                return list(seen.values()), expected
            if len(seen) > expected:
                raise CheckRequired("พบลิงก์เกินจำนวนกลุ่มในหัวข้อ จึงหยุดเพื่อไม่ให้โพสต์กลุ่มนอกขอบเขต")
            stable = stable + 1 if len(seen) == before else 0
            if stable >= 8:
                break
            self.driver.execute_script("for(const n of [arguments[0],...arguments[0].querySelectorAll('div')]){if(/(auto|scroll)/.test(getComputedStyle(n).overflowY)&&n.scrollHeight>n.clientHeight+100&&n.clientHeight>200)n.scrollTop=n.scrollHeight} window.scrollTo(0,document.documentElement.scrollHeight)", main)
            self.wait(1.5)
        raise CheckRequired(f"อ่านได้ {len(seen)}/{expected} กลุ่ม ยังไม่ครบ กรุณาลองอ่านรายชื่อใหม่ก่อนเริ่มโพสต์")

    def close_draft(self):
        if self.draft and self.draft in self.driver.window_handles:
            self.driver.switch_to.window(self.draft)
            self.driver.close()
            self.focus_emulation.pop(self.draft, None)
        self.draft = None
        if self.home in self.driver.window_handles:
            self.driver.switch_to.window(self.home)

    def new_group(self, group):
        if self.draft and self.draft in self.driver.window_handles:
            raise CheckRequired("กรุณากดปิดตัวอย่างก่อนเริ่มโพสต์ เพื่อไม่ให้มีร่างซ้ำ")
        self.driver.switch_to.new_window("tab")
        self.draft = self.driver.current_window_handle
        self.check()  # Reapply the chosen window state before navigation can block.
        self.driver.get(group.url)
        self.wait(2)

    def dialog(self):
        for dialog in self.driver.find_elements(By.CSS_SELECTOR, '[role="dialog"]'):
            try:
                if dialog.is_displayed() and visible(dialog.find_elements(By.CSS_SELECTOR, '[contenteditable="true"]')):
                    return dialog
            except StaleElementReferenceException:
                continue
        return None

    def ensure_anonymous(self, dialog):
        switches = dialog.find_elements(By.CSS_SELECTOR, '[role="switch"], [role="checkbox"]')
        for switch in switches:
            label = (switch.get_attribute("aria-label") or "").strip()
            if not label:
                # Facebook may link a separate label via aria-labelledby.
                label = (switch.accessible_name or "").strip()
            parent_text = switch.find_element(By.XPATH, "..").text.strip()
            if switch.is_displayed() and (ANONYMOUS.fullmatch(label) or ANONYMOUS.fullmatch(parent_text)):
                if switch.get_attribute("aria-checked") == "true":
                    return
                raise CheckRequired("ยังไม่ได้เปิด Anonymous post จึงหยุดก่อนส่ง")
        if not any(ANONYMOUS_IDENTITY.fullmatch(line.strip()) for line in dialog.text.splitlines()):
            raise CheckRequired("ยืนยันผู้โพสต์เป็น Anonymous ไม่ได้ จึงหยุดก่อนส่ง")

    def prepare(self, message, image=None):
        self.check_group_capacity()
        self.stage("เปิดหน้าต่าง Anonymous post")
        until = time.monotonic() + 20
        entry = None
        while time.monotonic() < until:
            self.checkpoint()
            self.check_group_capacity()
            entry = named(self.driver, ANONYMOUS)
            if entry:
                break
            time.sleep(.25)
        if entry is None:
            return None  # No Anonymous entry after the bounded load wait: skip.
        entry.click()
        until = time.monotonic() + 15
        dialog = None
        while time.monotonic() < until:
            self.checkpoint()
            dialog = self.dialog()
            if dialog:
                break
            intro = named(self.driver, CREATE_ANON)
            if intro:
                intro.click()
            time.sleep(.25)
        if dialog is None:
            raise CheckRequired("เปิดหน้าต่าง Anonymous post ไม่สำเร็จ")
        self.stage("กรอกข้อความต้นฉบับ")
        self.fill_message(message)
        self.stage("ตรวจผู้โพสต์" if image is None else "แนบรูปที่เลือก")
        dialog = self.dialog()
        if dialog is None:
            raise CheckRequired("หน้าต่างโพสต์เปลี่ยนระหว่างกรอกข้อความ กรุณาลองเตรียมตัวอย่างใหม่")
        self.ensure_anonymous(dialog)
        before = None if image is None else self.attach_image(dialog, image)
        self.stage("ตรวจข้อความและปุ่มส่ง" if image is None else "รอรูปอัปโหลดและตรวจข้อความ")
        until = time.monotonic() + 60
        while time.monotonic() < until:
            self.checkpoint()
            dialog = self.dialog()
            if dialog is None:
                time.sleep(.25)
                continue
            loaded = image is None or self.driver.execute_script("return [...arguments[0].querySelectorAll('img')].some(e=>!arguments[1].includes(e.currentSrc||e.src)&&e.complete&&e.naturalWidth>0&&e.naturalHeight>0)", dialog, before)
            busy = visible(dialog.find_elements(By.CSS_SELECTOR, '[role="progressbar"], [aria-busy="true"]'))
            button = named(dialog, SUBMIT)
            if loaded and not busy and button and button.is_enabled() and button.get_attribute("aria-disabled") != "true":
                self.wait(1)
                self.ensure_anonymous(dialog)
                editor = visible(dialog.find_elements(By.CSS_SELECTOR, '[contenteditable="true"][role="textbox"]')) or visible(dialog.find_elements(By.CSS_SELECTOR, '[contenteditable="true"]'))
                if editor is None or self.editor_text(editor).strip() != message.strip():
                    raise CheckRequired("ข้อความในช่องโพสต์ไม่ตรงกับต้นฉบับ จึงหยุดก่อนส่ง")
                return dialog
            time.sleep(.25)
        raise CheckRequired("ปุ่มส่งโพสต์ยังไม่พร้อม จึงหยุดก่อนส่ง" if image is None else "ยังยืนยันไม่ได้ว่ารูปอัปโหลดเสร็จ จึงหยุดก่อนส่ง")

    def attach_image(self, dialog, image):
        """Send the file to the composer; returns the pictures it showed before, to recognise the new one."""
        inputs = dialog.find_elements(By.CSS_SELECTOR, 'input[type="file"][accept*="image"]')
        if not inputs:
            add = named(dialog, re.compile(r".*(?:Photo/video|รูปภาพ/วิดีโอ|รูปภาพหรือวิดีโอ).*", re.I))
            if add is None:
                raise CheckRequired("ไม่พบปุ่มแนบรูป")
            add.click()
            inputs = dialog.find_elements(By.CSS_SELECTOR, 'input[type="file"][accept*="image"]')
        if not inputs:
            raise CheckRequired("ไม่พบช่องอัปโหลดรูปในหน้าต่างโพสต์")
        before = self.driver.execute_script("return [...arguments[0].querySelectorAll('img')].map(e=>e.currentSrc||e.src)", dialog)
        inputs[0].send_keys(str(image.resolve()))
        return before

    def fill_message(self, message):
        # React can replace the composer/editor between discovery and click.
        # Re-find it after replacement; never append a second copy of our text.
        until = time.monotonic() + 20
        while time.monotonic() < until:
            self.checkpoint()
            try:
                dialog = self.dialog()
                if dialog is None:
                    time.sleep(.2)
                    continue
                self.ensure_anonymous(dialog)
                editor = visible(dialog.find_elements(By.CSS_SELECTOR, '[contenteditable="true"][role="textbox"]')) or visible(dialog.find_elements(By.CSS_SELECTOR, '[contenteditable="true"]'))
                if editor is None:
                    time.sleep(.2)
                    continue
                existing = self.editor_text(editor).strip()
                if existing == message.strip():
                    return
                if existing:
                    raise CheckRequired("มีข้อความอื่นในร่างโพสต์ จึงหยุดโดยไม่แก้ข้อความนั้น")
                editor.click()
                focused = self.driver.execute_script("return document.activeElement===arguments[0]||arguments[0].contains(document.activeElement)", editor)
                if not focused:
                    time.sleep(.2)
                    continue
                # Supports Thai and non-BMP emoji without pressing Enter/Post.
                self.driver.execute_cdp_cmd("Input.insertText", {"text": message})
            except (StaleElementReferenceException, ElementClickInterceptedException, ElementNotInteractableException):
                pass
            time.sleep(.2)
        raise CheckRequired("ช่องพิมพ์ยังไม่พร้อมหลังรอแล้ว กรุณาปิดร่างและลองเตรียมตัวอย่างใหม่")

    def editor_text(self, editor):
        return self.driver.execute_script(r"""
          function read(node){
            if(node.nodeType===Node.TEXT_NODE)return node.textContent;
            if(node.nodeName==='BR')return '\n';
            const c=[...node.childNodes];
            if(/^(DIV|P)$/.test(node.nodeName)&&c.length===1&&c[0].nodeName==='BR')return '';
            return c.map((n,i)=>(i>0&&(/^(DIV|P)$/.test(n.nodeName)||/^(DIV|P)$/.test(c[i-1].nodeName))?'\n':'')+read(n)).join('');
          } return read(arguments[0]).replaceAll('\u00a0',' ');
        """, editor)

    def submit(self, dialog):
        self.phase = "ส่งโพสต์และตรวจผล"
        self.checkpoint()
        self.ensure_anonymous(dialog)
        button = named(dialog, SUBMIT)
        if button is None:
            raise CheckRequired("ไม่พบปุ่มส่งโพสต์")
        button.click()
        until = time.monotonic() + 40
        closed_since = None
        while time.monotonic() < until:
            self.checkpoint()
            # Sending may remove the composer and replace alerts immediately.
            # Read current DOM atomically; never reuse WebElements after clicking.
            state = self.driver.execute_script("""
              const visible = e => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
              const editorVisible = e => [...e.querySelectorAll('[contenteditable="true"]')].some(visible);
              const regions = [...document.querySelectorAll('[role="alert"],[role="status"],[role="dialog"]')].filter(visible);
              return {messages: regions.filter(e=>!editorVisible(e)).map(e=>e.innerText||''),
                composerOpen: [...document.querySelectorAll('[role="dialog"]')].some(e=>visible(e)&&editorVisible(e))};
            """)
            for text in state["messages"]:
                if PENDING.search(text):
                    return "pending"
                if SUBMITTED.search(text):
                    return "submitted"
                if SUCCESS.search(text):
                    return "published"
            if not state["composerOpen"]:
                if closed_since is None:
                    closed_since = time.monotonic()
                elif time.monotonic() - closed_since >= 1:
                    return "submitted"
            else:
                closed_since = None
            time.sleep(.25)
        raise CheckRequired("กดส่งแล้วแต่ยังยืนยันผลไม่ได้ กรุณาตรวจกลุ่มนี้ก่อนส่งซ้ำ")
