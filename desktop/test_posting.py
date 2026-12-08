"""Local-only rehearsals; never load Facebook or use the saved Chrome profile."""
import base64
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import quote

from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webelement import WebElement

from desktop.bridge import DesktopAPI
from desktop.posting import PostingService, asset_directory
from desktop.posting_browser import PostingBrowser, joined_group_rows
from desktop.posting_store import CheckRequired, Group, GroupPendingLimit, Ledger, Restriction, StopRequested, campaign_id, canonical_group_url
from worker import server

ASSETS = asset_directory()
IMAGE = ASSETS / "carslan-original.jpg"
MESSAGE = (ASSETS / "message.txt").read_text(encoding="utf-8").rstrip("\n")


def fixture(outcome="published", checked=True):
    src = "data:image/jpeg;base64," + base64.b64encode(IMAGE.read_bytes()).decode()
    result = {"published": "Your post was published", "pending": "Your post is pending approval", "submitted": "Your post has been submitted", "restricted": "We limit how often you can post"}[outcome]
    return f"""<main><button onclick="document.querySelector('[role=dialog]').hidden=false">Anonymous post</button>
    <div role="dialog" hidden><button role="switch" aria-label="Post anonymously" aria-checked="{str(checked).lower()}"></button>
    <div contenteditable="true" role="textbox"></div><input type="file" accept="image/*" onchange="attach()">
    <button onclick="send()">Post</button></div></main><script>window.sent=0;
    function attach(){{let img=document.createElement('img');img.src={src!r};document.querySelector('[role=dialog]').append(img)}}
    function send(){{sent++;document.querySelector('[role=dialog]').hidden=true;let a=document.createElement('div');a.setAttribute('role','alert');a.innerText={result!r};document.body.append(a)}}
    </script>"""


def introduction_fixture(label="สร้างโพสต์ที่ไม่ระบุตัวตน"):
    html = fixture().replace(">Anonymous post</button>", ">โพสต์แบบไม่ระบุตัวตน</button>")
    html = html.replace('<div role="dialog" hidden>', f'''<div id="introduction" role="dialog" hidden>
      <h2>โพสต์แบบไม่ระบุตัวตน</h2><p>ผู้ดูแล ผู้ควบคุม และระบบของ Facebook จะมองเห็นชื่อและรูปโปรไฟล์ของคุณได้</p>
      <button onclick="window.cancelClicks++;document.getElementById('introduction').hidden=true">ยกเลิก</button>
      <button onclick="window.introClicks++;document.getElementById('introduction').hidden=true;document.getElementById('composer').hidden=false">{label}</button>
      </div><div id="composer" role="dialog" hidden>''')
    html = html.replace("document.querySelector('[role=dialog]').append(img)", "document.getElementById('composer').append(img)")
    return html.replace("window.sent=0;", "window.sent=0;window.introClicks=0;window.cancelClicks=0;")


def thai_identity_fixture(checked=True):
    html = introduction_fixture()
    return html.replace('<button role="switch" aria-label="Post anonymously" aria-checked="true"></button>',
                        f'''<div><span id="anon-label">โพสต์โดยไม่ระบุตัวตน</span><div><div>
                        <button role="switch" aria-labelledby="anon-label" aria-checked="{str(checked).lower()}"></button>
                        </div></div></div><div>ผู้มีส่วนร่วมที่ไม่ระบุตัวตน</div><div>กลุ่มสาธารณะ</div>''').replace('>Post</button>', '>โพสต์</button>')


class BrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        options = webdriver.ChromeOptions()
        options.add_argument("--headless=new")
        # No user-data-dir: Selenium creates a temporary profile for these tests.
        cls.driver = webdriver.Chrome(options=options)

    @classmethod
    def tearDownClass(cls):
        cls.driver.quit()

    def load(self, html):
        self.driver.get("data:text/html;charset=utf-8," + quote(html))
        return PostingBrowser(self.driver, lambda: None, lambda _: None)

    def test_original_text_and_image_prepare_without_submission(self):
        browser = self.load(fixture())
        browser.prepare(MESSAGE, IMAGE)
        editor = self.driver.find_element(By.CSS_SELECTOR, '[contenteditable=true]')
        self.assertEqual(browser.editor_text(editor).strip(), MESSAGE.strip())
        self.assertEqual(self.driver.execute_script("return sent"), 0)
        self.assertEqual(self.driver.execute_script("return document.querySelector('input').files[0].name"), IMAGE.name)
        self.assertIn("60 วัน", MESSAGE)
        self.assertEqual(MESSAGE.count("อันดับ 1 เงินรางวัล"), 3)

    def test_text_only_prepare_needs_no_upload_control_and_does_not_submit(self):
        html = fixture().replace('<input type="file" accept="image/*" onchange="attach()">', '')
        browser = self.load(html)
        dialog = browser.prepare(MESSAGE, None)
        self.assertIsNotNone(dialog)
        editor = self.driver.find_element(By.CSS_SELECTOR, '[contenteditable=true]')
        self.assertEqual(browser.editor_text(editor).strip(), MESSAGE.strip())
        self.assertEqual(self.driver.execute_script("return sent"), 0)
        self.assertEqual(dialog.find_elements(By.CSS_SELECTOR, 'input[type=file]'), [])

    def test_text_only_still_requires_anonymous_identity(self):
        html = fixture(checked=False).replace('<input type="file" accept="image/*" onchange="attach()">', '')
        browser = self.load(html)
        with self.assertRaises(CheckRequired):
            browser.prepare(MESSAGE, None)
        self.assertEqual(self.driver.execute_script("return sent"), 0)

    def test_completed_send_does_not_scroll_or_click_share_or_copy_controls(self):
        browser = self.load(fixture())
        dialog = browser.prepare(MESSAGE, IMAGE)
        self.driver.execute_script("""
          window.extraClicks=0;window.scrollCalls=0;window.scrollBy=()=>scrollCalls++;
          for(const name of ['แชร์','คัดลอกลิงก์']){
            const button=document.createElement('button');button.innerText=name;
            button.onclick=()=>extraClicks++;document.body.append(button);
          }
        """)
        self.assertEqual(browser.submit(dialog), 'published')
        self.assertEqual(self.driver.execute_script('return [sent,extraClicks,scrollCalls]'), [1,0,0])

    def test_no_anonymous_entry_is_skipped_after_load_wait(self):
        browser = self.load('<main><button>เขียนอะไรสักหน่อย...</button></main>')
        clock = MagicMock()
        elapsed = [0]
        clock.monotonic.side_effect = lambda: elapsed[0]
        def advance(_):
            elapsed[0] += 5
        clock.sleep.side_effect = advance
        with patch('desktop.posting_browser.time', clock):
            self.assertIsNone(browser.prepare(MESSAGE, IMAGE))

    def test_thai_introduction_wording_from_screenshot_opens_draft_without_sending(self):
        browser = self.load(introduction_fixture())
        dialog = browser.prepare(MESSAGE, IMAGE)
        editor = dialog.find_element(By.CSS_SELECTOR, '[contenteditable=true]')
        self.assertEqual(browser.editor_text(editor).strip(), MESSAGE.strip())
        self.assertEqual(self.driver.execute_script('return [introClicks,cancelClicks,sent]'), [1, 0, 0])
        self.assertEqual(self.driver.execute_script("return document.querySelector('input').files[0].name"), IMAGE.name)

    def test_existing_english_and_thai_introduction_buttons_still_work(self):
        for label in ('Create anonymous post', 'สร้างโพสต์แบบไม่ระบุตัวตน'):
            with self.subTest(label=label):
                browser = self.load(introduction_fixture(label))
                self.assertIsNotNone(browser.prepare(MESSAGE, IMAGE))
                self.assertEqual(self.driver.execute_script('return [introClicks,cancelClicks,sent]'), [1, 0, 0])

    def test_thai_identity_and_labelledby_switch_from_live_composer_prepare_without_sending(self):
        browser = self.load(thai_identity_fixture())
        dialog = browser.prepare(MESSAGE, IMAGE)
        editor = dialog.find_element(By.CSS_SELECTOR, '[contenteditable=true]')
        self.assertEqual(browser.editor_text(editor).strip(), MESSAGE.strip())
        self.assertEqual(self.driver.execute_script('return [introClicks,cancelClicks,sent]'), [1, 0, 0])
        self.assertEqual(self.driver.execute_script("return document.querySelector('input').files[0].name"), IMAGE.name)

    def test_thai_labelledby_switch_off_stops_even_if_identity_has_not_updated(self):
        browser = self.load(thai_identity_fixture(checked=False))
        with self.assertRaisesRegex(CheckRequired, 'ยังไม่ได้เปิด Anonymous post'):
            browser.prepare(MESSAGE, IMAGE)
        self.assertEqual(self.driver.execute_script('return sent'), 0)
        self.assertEqual(self.driver.execute_script("return document.querySelector('input').files.length"), 0)

    def test_thai_participant_identity_without_switch_and_personal_identity(self):
        for identity in ('ผู้มีส่วนร่วมที่ไม่ระบุตัวตน', 'Anonymous participant', 'Personal Name'):
            with self.subTest(identity=identity):
                browser = self.load(f'<div role="dialog"><div>{identity}</div><div contenteditable="true" role="textbox"></div></div>')
                if identity == 'Personal Name':
                    with self.assertRaises(CheckRequired):
                        browser.ensure_anonymous(browser.dialog())
                else:
                    browser.ensure_anonymous(browser.dialog())



    def test_refinds_composer_replaced_between_identity_check_and_typing(self):
        browser = self.load(fixture())
        self.driver.find_element(By.TAG_NAME, 'button').click()
        original_check = browser.ensure_anonymous
        replaced = False
        def replace_once(dialog):
            nonlocal replaced
            original_check(dialog)
            if not replaced:
                replaced = True
                self.driver.execute_script('arguments[0].replaceWith(arguments[0].cloneNode(true))', dialog)
        browser.ensure_anonymous = replace_once
        browser.fill_message(MESSAGE)
        editor = browser.dialog().find_element(By.CSS_SELECTOR, '[contenteditable=true]')
        self.assertEqual(browser.editor_text(editor).strip(), MESSAGE.strip())
        self.assertEqual(self.driver.execute_script('return sent'), 0)

    def test_retries_do_not_append_the_same_message_twice(self):
        browser = self.load(fixture())
        self.driver.find_element(By.TAG_NAME, 'button').click()
        browser.fill_message(MESSAGE)
        browser.fill_message(MESSAGE)
        editor = browser.dialog().find_element(By.CSS_SELECTOR, '[contenteditable=true]')
        self.assertEqual(browser.editor_text(editor).strip(), MESSAGE.strip())
        self.assertEqual(self.driver.execute_script('return sent'), 0)

    def test_preserves_unexpected_existing_draft_text(self):
        browser = self.load(fixture())
        self.driver.find_element(By.TAG_NAME, 'button').click()
        editor = browser.dialog().find_element(By.CSS_SELECTOR, '[contenteditable=true]')
        editor.click()
        self.driver.execute_cdp_cmd('Input.insertText', {'text': 'Keep this existing draft'})
        with self.assertRaises(CheckRequired):
            browser.fill_message(MESSAGE)
        self.assertEqual(browser.editor_text(editor), 'Keep this existing draft')
        self.assertEqual(self.driver.execute_script('return sent'), 0)

    def test_reacquires_editor_replaced_after_input_before_upload(self):
        browser = self.load(fixture())
        self.driver.execute_script("document.addEventListener('input', e=>{if(e.target.isContentEditable)e.target.replaceWith(e.target.cloneNode(true))},{once:true})")
        dialog = browser.prepare(MESSAGE, IMAGE)
        editor = dialog.find_element(By.CSS_SELECTOR, '[contenteditable=true]')
        self.assertEqual(browser.editor_text(editor).strip(), MESSAGE.strip())
        self.assertEqual(self.driver.execute_script('return sent'), 0)

    def test_publication_and_pending_and_submission_remain_distinct(self):
        for result in ("published", "pending", "submitted"):
            with self.subTest(result=result):
                browser = self.load(fixture(result))
                dialog = browser.prepare(MESSAGE, IMAGE)
                self.assertEqual(browser.submit(dialog), result)
                self.assertEqual(self.driver.execute_script("return sent"), 1)

    def test_composer_removed_after_send_does_not_reuse_stale_elements_or_reclick(self):
        original_is_displayed = WebElement.is_displayed
        for result in ("published", "pending", "submitted"):
            with self.subTest(result=result):
                html = fixture(result).replace("document.querySelector('[role=dialog]').hidden=true;", "document.querySelector('[role=dialog]').remove();")
                browser = self.load(html)
                dialog = browser.prepare(MESSAGE, IMAGE)
                def stale_after_send(element):
                    if self.driver.execute_script('return sent'):
                        raise StaleElementReferenceException('Composer or alert was replaced after sending')
                    return original_is_displayed(element)
                with patch.object(WebElement, 'is_displayed', stale_after_send):
                    self.assertEqual(browser.submit(dialog), result)
                self.assertEqual(self.driver.execute_script('return sent'), 1)

    def test_closed_composer_without_publication_confirmation_is_only_submitted(self):
        html = fixture().replace('Your post was published', 'Action completed').replace("document.querySelector('[role=dialog]').hidden=true;", "document.querySelector('[role=dialog]').remove();")
        browser = self.load(html)
        dialog = browser.prepare(MESSAGE, IMAGE)
        self.assertEqual(browser.submit(dialog), 'submitted')
        self.assertEqual(self.driver.execute_script('return sent'), 1)

    def test_anonymous_off_never_sends(self):
        browser = self.load(fixture(checked=False))
        with self.assertRaises(CheckRequired):
            browser.prepare(MESSAGE, IMAGE)
        self.assertEqual(self.driver.execute_script("return sent"), 0)

    def test_stop_before_click_never_sends(self):
        browser = self.load(fixture())
        dialog = browser.prepare(MESSAGE, IMAGE)
        def stop():
            raise StopRequested()
        browser.check = stop
        with self.assertRaises(StopRequested):
            browser.submit(dialog)
        self.assertEqual(self.driver.execute_script("return sent"), 0)

    def test_restriction_is_not_a_success(self):
        browser = self.load(fixture("restricted"))
        dialog = browser.prepare(MESSAGE, IMAGE)
        with self.assertRaises(Restriction):
            browser.submit(dialog)

    def test_pending_capacity_banner_skips_before_opening_a_composer(self):
        browser = self.load("<main><div>You're at the limit for pending content in this group.</div></main>")
        with self.assertRaises(GroupPendingLimit):
            browser.prepare(MESSAGE, IMAGE)
        self.assertEqual(len(self.driver.find_elements(By.CSS_SELECTOR, '[role=dialog]')), 0)

    def test_capacity_text_quoted_in_a_feed_post_is_not_a_limit_banner(self):
        browser = self.load("<main><div><article><div>You're at the limit for pending content in this group.</div></article></div></main>")
        browser.check_group_capacity()

    def test_account_rate_limit_still_stops_the_job(self):
        browser = self.load('<main><div role="alert">We limit how often you can post.</div></main>')
        with self.assertRaises(Restriction):
            browser.prepare(MESSAGE, IMAGE)

    def test_cookie_logout_deletes_only_facebook_cookies(self):
        browser = self.load('<main>Local cookie test only</main>')
        for domain, name in (('.facebook.com', 'dataview_fake_facebook'), ('m.facebook.com', 'dataview_fake_fb_mobile'), ('.youtube.com', 'dataview_fake_youtube')):
            self.driver.execute_cdp_cmd('Network.setCookie', {'name': name, 'value': 'fixture', 'domain': domain, 'path': '/', 'secure': True})
        browser.clear_facebook_cookies()
        remaining = self.driver.execute_cdp_cmd('Storage.getCookies', {})['cookies']
        names = {cookie['name'] for cookie in remaining}
        self.assertNotIn('dataview_fake_facebook', names)
        self.assertNotIn('dataview_fake_fb_mobile', names)
        self.assertIn('dataview_fake_youtube', names)

    def test_visibility_uses_minimize_and_restores_the_previous_window_state(self):
        driver = MagicMock()
        browser = PostingBrowser(driver, lambda: None, lambda _: None)
        window_state = 'maximized'
        def cdp(command, params):
            nonlocal window_state
            if command == 'Browser.getWindowForTarget':
                return {'windowId': 7, 'bounds': {'windowState': window_state}}
            if command == 'Browser.setWindowBounds':
                window_state = params['bounds']['windowState']
            return {}
        driver.execute_cdp_cmd.side_effect = cdp
        browser.set_visible(False)
        browser.set_visible(True)
        states = [call.args[1]['bounds']['windowState'] for call in driver.execute_cdp_cmd.call_args_list if call.args[0] == 'Browser.setWindowBounds']
        self.assertEqual(states, ['minimized', 'normal', 'maximized'])
        focused = [call.args[1]['enabled'] for call in driver.execute_cdp_cmd.call_args_list if call.args[0] == 'Emulation.setFocusEmulationEnabled']
        self.assertEqual(focused, [True, False])

    def test_rendering_emulation_is_configured_once_per_tab_and_mode(self):
        driver = MagicMock(); driver.current_window_handle = 'tab-one'
        driver.execute_cdp_cmd.return_value = {'windowId': 7, 'bounds': {'windowState': 'minimized'}}
        browser = PostingBrowser(driver, lambda: None, lambda _: None)
        browser.set_visible(False); browser.set_visible(False)
        driver.current_window_handle = 'tab-two'
        browser.set_visible(False)
        requests = [call.args[1] for call in driver.execute_cdp_cmd.call_args_list if call.args[0] == 'Emulation.setFocusEmulationEnabled']
        self.assertEqual(requests, [{'enabled': True}, {'enabled': True}])

    def test_hidden_real_window_prepares_frame_driven_dialog_in_multiple_tabs(self):
        options = webdriver.ChromeOptions(); options.add_argument('--window-size=900,700')
        driver = webdriver.Chrome(options=options)  # Isolated profile, no Facebook access.
        try:
            show = True
            browser = PostingBrowser(driver, lambda: browser.set_visible(show), lambda _: None)
            html = fixture().replace('onclick="document.querySelector(\'[role=dialog]\').hidden=false"', 'onclick="openWhenRendered()"')
            html += "<script>function openWhenRendered(){requestAnimationFrame(()=>document.querySelector('[role=dialog]').hidden=false)}</script>"
            for show in (True, False, False, True, False):
                with self.subTest(show=show):
                    browser.set_visible(show)
                    browser.new_group(Group('data:text/html;charset=utf-8,' + quote(html), 'Local rendering fixture'))
                    dialog = browser.prepare(MESSAGE, IMAGE)
                    editor = dialog.find_element(By.CSS_SELECTOR, '[contenteditable=true]')
                    self.assertEqual(browser.editor_text(editor).strip(), MESSAGE.strip())
                    self.assertEqual(driver.execute_script('return sent'), 0)
                    window = driver.execute_cdp_cmd('Browser.getWindowForTarget', {})['bounds']['windowState']
                    self.assertEqual(window == 'minimized', not show)
                    browser.close_draft()
        finally:
            driver.quit()

    def test_new_blank_tab_does_not_report_that_facebook_was_logged_out(self):
        driver = MagicMock(); driver.current_url = 'about:blank'
        browser = PostingBrowser(driver, lambda: None, lambda _: None)
        self.assertEqual(browser.auth_status(), 'unknown')
        driver.get_cookie.assert_not_called()
        driver.current_url = 'https://www.facebook.com/groups/123/'
        driver.get_cookie.return_value = {'name': 'c_user', 'value': 'fixture'}
        self.assertEqual(browser.auth_status(), 'logged_in')

    def test_new_group_applies_visibility_before_the_page_navigation(self):
        driver = MagicMock(); events = []
        browser = PostingBrowser(driver, lambda: events.append('check'), lambda _: None)
        browser.wait = lambda _: None
        driver.get.side_effect = lambda _: events.append('navigate')
        browser.new_group(Group('https://www.facebook.com/groups/123/', 'One'))
        self.assertEqual(events, ['check', 'navigate'])

    def test_scan_deduplicates_and_checks_complete_count(self):
        html = """<main><h1>All groups you've joined (2)</h1>
        <a href='https://www.facebook.com/groups/123/'>Group One</a>
        <a href='https://www.facebook.com/groups/123/?ref=test'>View group</a>
        <a href='https://www.facebook.com/groups/456/'>Group Two</a></main>"""
        browser = self.load(html)
        original_get = self.driver.get
        browser.wait = lambda _: None
        with patch.object(self.driver, "get", lambda _: original_get("data:text/html;charset=utf-8," + quote(html))):
            groups, count = browser.scan()
        self.assertEqual(count, 2)
        self.assertEqual([g.name for g in groups], ["Group One", "Group Two"])

    def test_scan_waits_for_a_joined_heading_rendered_after_dom_ready(self):
        html = """<main></main><script>setTimeout(()=>{document.querySelector('main').innerHTML=
        "<h1>All groups you've joined (1)</h1><a href='https://www.facebook.com/groups/123/'>One</a>"},5000)</script>"""
        browser = self.load("<main></main>")
        original_get = self.driver.get
        with patch.object(self.driver, "get", lambda _: original_get("data:text/html;charset=utf-8," + quote(html))):
            groups, count = browser.scan()
        self.assertEqual((len(groups), count), (1, 1))

    def test_missing_window_info_is_a_webdriver_error_not_a_type_error(self):
        driver = MagicMock(); driver.execute_cdp_cmd.return_value = None
        with self.assertRaises(WebDriverException):
            PostingBrowser(driver, lambda: None, lambda _: None).set_visible(True)

    def test_incomplete_scan_cannot_enable_posting(self):
        html = "<main><h1>All groups you've joined (2)</h1><a href='https://www.facebook.com/groups/123/'>One</a></main>"
        browser = self.load(html)
        original_get = self.driver.get
        browser.wait = lambda _: None
        with patch.object(self.driver, "get", lambda _: original_get("data:text/html;charset=utf-8," + quote(html))):
            with self.assertRaises(CheckRequired):
                browser.scan()

    def test_scan_75_joined_excludes_three_pending_requests(self):
        pending = ''.join(f"<a href='https://www.facebook.com/groups/pending{i}/'>Pending {i}</a>" for i in range(3))
        joined = ''.join(f"<article><h3><a href='https://www.facebook.com/groups/joined{i}/'>Joined {i}</a></h3><a href='https://www.facebook.com/groups/joined{i}/'>View group</a></article>" for i in range(75))
        html = f"<main><section><h2>Pending group requests (3)</h2>{pending}</section><section><h2>All groups you've joined (75)</h2>{joined}</section><section><h2>Suggested groups</h2><a href='https://www.facebook.com/groups/suggested/'>Suggested</a></section></main>"
        browser = self.load(html)
        original_get = self.driver.get
        browser.wait = lambda _: None
        with patch.object(self.driver, "get", lambda _: original_get("data:text/html;charset=utf-8," + quote(html))):
            groups, count = browser.scan()
        self.assertEqual(count, 75)
        self.assertEqual(len(groups), 75)
        self.assertTrue(all('/joined' in group.url for group in groups))

    def test_pending_after_joined_heading_is_also_excluded(self):
        html = """<main><h2>All groups you've joined (1)</h2>
        <a href='https://www.facebook.com/groups/joined/'>Joined</a>
        <h2>Pending group requests (1)</h2>
        <a href='https://www.facebook.com/groups/pending/'>Pending</a></main>"""
        self.load(html)
        section = joined_group_rows(self.driver, self.driver.find_element(By.TAG_NAME, 'main'))
        self.assertEqual([row['name'] for row in section['anchors']], ['Joined'])

    def test_pending_links_cannot_make_incomplete_joined_scan_look_complete(self):
        html = """<main><h2>Pending group requests (1)</h2>
        <a href='https://www.facebook.com/groups/pending/'>Pending</a>
        <h2>All groups you've joined (2)</h2>
        <a href='https://www.facebook.com/groups/joined/'>Joined</a></main>"""
        browser = self.load(html)
        original_get = self.driver.get
        browser.wait = lambda _: None
        with patch.object(self.driver, "get", lambda _: original_get("data:text/html;charset=utf-8," + quote(html))):
            with self.assertRaises(CheckRequired):
                browser.scan()

    def test_nonsemantic_joined_heading_and_pending_boundary(self):
        html = """<main><div><span>All groups you’ve joined (1)</span></div>
        <a href='https://www.facebook.com/groups/joined/'>Joined</a>
        <div><span>Pending group requests (1)</span></div>
        <a href='https://www.facebook.com/groups/pending/'>Pending</a></main>"""
        self.load(html)
        section = joined_group_rows(self.driver, self.driver.find_element(By.TAG_NAME, 'main'))
        self.assertEqual(section['expected'], 1)
        self.assertEqual([row['name'] for row in section['anchors']], ['Joined'])


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.service = PostingService(threading.Lock(), state=Path(self.folder.name))

    def tearDown(self):
        self.service.stop()
        self.service.thread.join(3)
        self.folder.cleanup()

    def test_native_commands_reject_paths_and_incomplete_scan(self):
        for raw in ({"action": "post"}, {"action": "open", "imagePath": "C:/secret.txt"}, {"action": "unknown"}, {"action": "open", "interval": True}):
            with self.assertRaises(ValueError):
                self.service.command(raw)

    def test_previously_sending_is_not_retried(self):
        group = Group("https://www.facebook.com/groups/123/", "One")
        self.service.groups = [group]
        ledger = Ledger(Path(self.folder.name) / "post-history.sqlite3")
        ledger.set(campaign_id(MESSAGE, IMAGE), group, "sending")
        ledger.close()
        self.service.browser = MagicMock()
        self.service.posts(1, False)
        self.service.browser.new_group.assert_not_called()
        self.assertEqual(self.service.snapshot()["groups"][0]["status"], "sending")

    def test_uncertain_previous_send_is_skipped_when_resuming(self):
        group = Group("https://www.facebook.com/groups/123/", "One")
        self.service.groups = [group]
        ledger = Ledger(Path(self.folder.name) / "post-history.sqlite3")
        ledger.set(campaign_id(MESSAGE, IMAGE), group, "needs_review", "Post appeared but confirmation element was replaced")
        ledger.close()
        self.service.browser = MagicMock()
        self.service.posts(1, False)
        self.service.browser.new_group.assert_not_called()
        self.service.browser.submit.assert_not_called()
        self.assertEqual(self.service.snapshot()["groups"][0]["status"], "needs_review")

    def test_unknown_send_stops_remaining_and_checkpoints(self):
        group = Group("https://www.facebook.com/groups/123/", "One")
        second = Group("https://www.facebook.com/groups/456/", "Two")
        self.service.groups = [group, second]
        self.service.browser = MagicMock()
        self.service.browser.submit.side_effect = CheckRequired("Unknown outcome")
        with self.assertRaises(CheckRequired):
            self.service.posts(1, False)
        self.assertEqual(self.service.browser.new_group.call_count, 1)
        ledger = Ledger(Path(self.folder.name) / "post-history.sqlite3")
        self.assertEqual(ledger.status(campaign_id(MESSAGE, IMAGE), group.url), "needs_review")
        self.assertIsNone(ledger.status(campaign_id(MESSAGE, IMAGE), second.url))
        ledger.close()

    def test_preview_never_submits(self):
        self.service.groups = [Group("https://www.facebook.com/groups/123/", "One")]
        self.service.browser = MagicMock()
        self.service.posts(1, True)
        self.service.browser.submit.assert_not_called()

    def test_waits_two_seconds_after_success_before_closing_the_tab(self):
        group = Group("https://www.facebook.com/groups/123/", "One")
        self.service.groups = [group]
        self.service.browser = MagicMock()
        self.service.browser.submit.return_value = 'submitted'
        events = []
        self.service.pause = lambda seconds: events.append(('wait', seconds))
        self.service.browser.close_draft.side_effect = lambda: events.append(('close', None))
        self.service.posts(1, False)
        self.assertEqual(events, [('wait', 2), ('close', None)])
        self.assertEqual(self.service.snapshot()['groups'][0]['status'], 'submitted')

    def test_group_pending_limit_is_recorded_and_next_group_is_attempted(self):
        first = Group("https://www.facebook.com/groups/123/", "Full")
        second = Group("https://www.facebook.com/groups/456/", "Next")
        self.service.groups = [first, second]
        self.service.browser = MagicMock()
        self.service.browser.prepare.side_effect = [GroupPendingLimit('Pending content limit in this group'), None]
        self.service.posts(1, False)
        self.assertEqual(self.service.browser.new_group.call_count, 2)
        self.service.browser.submit.assert_not_called()
        self.assertEqual([g['status'] for g in self.service.snapshot()['groups']], ['pending_limit', 'no_anonymous'])
        ledger = Ledger(Path(self.folder.name) / 'post-history.sqlite3')
        self.assertEqual(ledger.status(campaign_id(MESSAGE, IMAGE), first.url), 'pending_limit')
        ledger.close()

    def test_capacity_message_after_a_send_attempt_remains_uncertain(self):
        self.service.groups = [Group("https://www.facebook.com/groups/123/", "One"), Group("https://www.facebook.com/groups/456/", "Two")]
        self.service.browser = MagicMock()
        self.service.browser.submit.side_effect = GroupPendingLimit('Capacity message after click')
        with self.assertRaises(CheckRequired):
            self.service.posts(1, False)
        self.assertEqual(self.service.browser.new_group.call_count, 1)
        self.assertEqual(self.service.snapshot()['groups'][0]['status'], 'needs_review')

    def test_visibility_can_change_during_work_and_is_persisted(self):
        self.service.busy = True
        snapshot = self.service.command({'action': 'visibility', 'visible': False})
        self.assertFalse(snapshot['chromeVisible'])
        self.assertTrue(snapshot['busy'])
        settings = (Path(self.folder.name) / 'post-settings.json').read_text(encoding='utf-8')
        self.assertIn('false', settings)
        self.service.busy = False
        other = PostingService(threading.Lock(), state=Path(self.folder.name))
        try:
            self.assertFalse(other.snapshot()['chromeVisible'])
        finally:
            other.stop(); other.thread.join(2)

    def test_visibility_change_is_applied_on_the_browser_worker_during_a_job(self):
        entered, release, hidden = threading.Event(), threading.Event(), threading.Event()
        calls = []
        fake = MagicMock()
        fake.auth_status.return_value = 'logged_in'
        def change(show):
            calls.append((show, threading.get_ident()))
            if not show:
                hidden.set()
        fake.set_visible.side_effect = change
        def hold_open():
            entered.set()
            while not release.is_set():
                self.service.check()
                time.sleep(.01)
        fake.open.side_effect = hold_open
        self.service.factory = lambda **_: fake.driver
        with patch('desktop.posting.PostingBrowser', return_value=fake):
            try:
                self.service.command({'action': 'open'})
                self.assertTrue(entered.wait(2))
                self.service.command({'action': 'visibility', 'visible': False})
                self.assertTrue(hidden.wait(2))
                self.assertTrue(self.service.snapshot()['busy'])
                self.assertTrue(all(owner == self.service.thread.ident for _, owner in calls))
            finally:
                release.set()
            until = time.monotonic() + 2
            while self.service.snapshot()['busy'] and time.monotonic() < until:
                time.sleep(.02)

    def test_login_logout_wait_until_active_posting_finishes(self):
        self.service.busy = True
        for action in ('login', 'logout'):
            with self.assertRaises(OverflowError):
                self.service.command({'action': action})

    def test_logout_uses_local_cookie_clear_and_preserves_posting_history(self):
        path = Path(self.folder.name) / 'post-history.sqlite3'
        group = Group('https://www.facebook.com/groups/123/', 'Posted')
        ledger = Ledger(path); ledger.set('campaign', group, 'submitted'); ledger.close()
        fake = MagicMock()
        fake.auth_status.return_value = 'logged_out'
        self.service.factory = lambda **_: fake.driver
        with patch('desktop.posting.PostingBrowser', return_value=fake):
            self.service.command({'action': 'logout'})
            until = time.monotonic() + 3
            while self.service.snapshot()['busy'] and time.monotonic() < until:
                time.sleep(.02)
        self.assertEqual(self.service.snapshot()['status'], 'idle')
        self.assertEqual(self.service.snapshot()['authStatus'], 'logged_out')
        fake.clear_facebook_cookies.assert_called_once()
        fake.driver.get.assert_called_with('https://www.facebook.com/login/')
        ledger = Ledger(path); self.assertEqual(ledger.status('campaign', group.url), 'submitted'); ledger.close()

    def test_group_urls_reject_other_sites_and_posts(self):
        self.assertIsNone(canonical_group_url("https://example.com/groups/123/"))
        self.assertIsNone(canonical_group_url("https://www.facebook.com/groups/123/posts/456/"))
        self.assertIsNone(canonical_group_url("https://www.facebook.com/groups/joins/"))

    def test_factory_uses_dataview_profile_without_copying_cookies(self):
        options = webdriver.ChromeOptions()
        with patch.object(server.webdriver, "Chrome") as chrome:
            server.local_chrome(options=options)
        passed = chrome.call_args.kwargs["options"]
        self.assertIn("--user-data-dir=" + str(server.STATE / "chrome-profile"), passed.arguments)

    def test_posting_chrome_does_not_wait_for_every_image_to_load(self):
        passed = {}
        def factory(*, options):
            passed["options"] = options
            return MagicMock()
        service = PostingService(threading.Lock(), factory=factory, state=Path(self.folder.name))
        try:
            with patch('desktop.posting.PostingBrowser'):
                service.launch_browser()
            self.assertEqual(passed["options"].page_load_strategy, "eager")
        finally:
            service.stop(); service.thread.join(3)

    def test_busy_posting_blocks_analysis(self):
        self.service.busy = True
        api = DesktopAPI(posting=self.service)
        try:
            self.assertEqual(api.request("POST", "/api/analyze", {})["status"], 429)
        finally:
            api._stop(); api._join(2)

    def test_analysis_waits_for_the_posting_browser_lock(self):
        api = DesktopAPI()
        api._browser_lock.acquire()
        called = threading.Event()
        def fake(*args, **kwargs):
            called.set()
        with patch("desktop.bridge.local_analyze", fake):
            thread = threading.Thread(target=lambda: api._analyze(None, None, None, None, lambda _: None, lambda: None))
            thread.start()
            self.assertFalse(called.wait(.1))
            api._browser_lock.release()
            thread.join(2)
            self.assertTrue(called.is_set())
        api._stop(); api._join(2)

    def test_analysis_can_queue_while_posting_browser_is_closing(self):
        self.service.busy = True
        self.service.action = "close"
        self.service.close_if_idle()  # Must not reject the legitimate mode switch.


if __name__ == "__main__":
    unittest.main()
