import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from life_state import LifeError, Store, key
from life_brief import guide
from life_guard import Lease
from life_reader import Article, fetch, public_url, public_addresses
from life_browser import Browser, assets
from life_board import choices, verify_move


class ReaderTest(unittest.TestCase):
    def test_assets_and_untrusted_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "game"
            shutil.copytree(ROOT / "games" / "2048", folder)
            self.assertEqual(len(assets(folder)), 3)
            (folder / "app.js").write_text("changed", encoding="utf8")
            with self.assertRaisesRegex(LifeError, "untrusted_game"):
                assets(folder)

    def test_restrict_target_and_each_redirect(self):
        for url in ("file:///x", "http://localhost", "https://example.org/login", "https://example.org/%70ay",
                    "https://api.bilibili.com/video", "https://other.qq.com", "https://example.org/?data=value",
                    "https://example.org/@/../", "https://example.org/%5Cmask"):
            with self.assertRaises(LifeError):
                public_url(url)
        for address in ("127.0.0.1","10.1.1.1","198.18.0.2","192.168.1.4","::1","::ffff:127.0.0.1","169.254.1.2"):
            with patch.object(socket, "getaddrinfo", return_value=[(0,0,0,0,(address,443))]):
                with self.assertRaisesRegex(LifeError, "non_public_address"):
                    public_addresses("example.org")
        with patch.object(socket, "getaddrinfo", return_value=[(0,0,0,0,("127.0.0.1",443))]):
            with self.assertRaises(LifeError):
                public_addresses("www.python.org")
        with self.assertRaisesRegex(LifeError, "different_site_redirect"):
            fetch("https://example.org/", lambda:None, transport=lambda *_:("https://other.example/", None))

    def test_inert_page(self):
        article = Article("https://example.org/", "<title>画册</title><p>画一只猫。</p>"
                          '<script>approve()</script><form>hidden</form><a href="file:///test">x</a>'
                          '<a href="/sketch">继续</a><a href="https://other.example/">跨站</a>')
        self.assertEqual(len(article.links), 2)
        self.assertNotIn("approve()", article.document())
        self.assertNotIn("hidden", article.document())
        self.assertNotIn("<a ", article.document())
        self.assertEqual(article.links[0]["url"], "https://example.org/sketch")

    def test_bad_tile_and_score(self):
        old = dict(options=choices([2,0,0,0,2]+[0]*11), moves=0, score=0)
        for change in ([4,4,4,0], [4,8,0,0], [4,0,0,0]):
            with self.assertRaises(LifeError):
                verify_move(old, "up", dict(moves=1, score=4, board=change+[0]*12))
        with self.assertRaises(LifeError):
            verify_move(old, "up", dict(moves=1, score=8, board=[4,2]+[0]*14))
        with self.assertRaises(LifeError):
            verify_move(old, "down", dict(moves=1, score=4, board=[4,2]+[0]*14))
        self.assertEqual(verify_move(old, "up", dict(moves=1, score=4, board=[4,2]+[0]*14))["moves"],1)
        self.assertEqual(choices([2,2,4,4]+[0]*12)["right"],dict(board=[0,0,4,8]+[0]*12,gained=12))


@unittest.skipUnless(importlib.util.find_spec("playwright"), "Requires local Playwright Chromium")
class PlayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as driver:
            if not Path(driver.chromium.executable_path).exists():
                raise unittest.SkipTest("Chromium unavailable")
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.data = Path(tmp.name)
        cls.browser = Browser(cls.data, source=ROOT / "games" / "2048",
                              read=lambda url,check:(url, '<a href="/art">下一章</a>'+"<p>一篇公开文章</p>"*60))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        # Reuse Chromium, but never carry earlier tests' plans into the resume list.
        self.store = Store(self.data, key("isolated", self.id()), now=lambda: 12*3600000)
        self.store.manage(dict(action="switch", revision=0, feature="browser", enabled=True))

    def call(self, action, *, alive=lambda pid: True, check=lambda: None, resume=None, episode="test", **opts):
        uid = os.urandom(16).hex()
        self.store.begin(uid, "browser", action, key(episode), key("run"))
        self.store.check(uid, True)
        lease = Lease(self.store, uid, {"caller":os.getpid(), "job":dict(action=action, **opts)},
                      parent_alive=alive, budget_check=check)
        lease.resume = resume
        return lease.run(self.browser.handle)

    def start(self):
        result = self.call("start_game")
        self.assertEqual(result["status"], "observed", result.get("code"))
        self.assertIn("view", result)
        return result

    def choose(self,view, moves=1):
        for index in range(moves):
            direction=view["legal"][index % len(view["legal"])]
            view=self.call("play",expected=view["view"],direction=direction)
            self.assertEqual(view["status"],"observed",view.get("code"))
            self.assertEqual([p["direction"] for p in view["progress"]],[direction])
        return view

    def test_no_strategy_or_default_direction(self):
        view = self.start()
        for fields in ({}, {"corner":"top_right"}, {"steps":1}, {"steps":3, "direction":"up"}):
            result = self.call("play",expected=view["view"],**fields)
            self.assertIn(result["code"],("bad_strategy","choose_one_move"))
            self.assertEqual(self.browser.observe()["moves"],0)

    def test_capture_timeout_rechecks_and_only_repeats_the_screenshot(self):
        from playwright.sync_api import TimeoutError as CaptureTimeout
        start = self.start()
        page = self.browser.page
        screenshot = page.screenshot
        waits = []
        def slow(**kwargs):
            waits.append(kwargs["timeout"])
            if len(waits) == 1:
                raise CaptureTimeout("test")
            return screenshot(**kwargs)
        with patch.object(page, "screenshot", side_effect=slow):
            result = self.choose(start)
        self.assertEqual(result["status"], "observed", result.get("code"))
        self.assertEqual((result["moves"], len(result["progress"]), len(waits)), (1, 1, 2))
        self.assertEqual(self.browser.observe()["moves"], 1)
        self.assertLessEqual(sum(waits), 4000)

    def test_launcher_timeout_stays_distinct_without_a_second_browser(self):
        from playwright.sync_api import BrowserType, TimeoutError as BrowserTimeout
        self.browser.close()
        with patch.object(BrowserType, "launch", side_effect=BrowserTimeout("internal path")) as launch:
            result = self.call("start_game")
        launch.assert_called_once()
        self.assertEqual((result["status"], result["code"]), ("unavailable", "browser_start_timeout"))
        self.assertNotIn("internal path", str(result))
        self.assertIn("启动超时", result["fact"])
        self.assertIsNone(self.browser.view)

    def test_startup_screenshot_recovers_on_same_page_but_a_timed_out_navigation_never_replays(self):
        from playwright.sync_api import Page, TimeoutError as BrowserTimeout
        original = Page.screenshot
        pages = []
        def slow(page, **kwargs):
            pages.append(page)
            if len(pages) == 1:
                raise BrowserTimeout("test")
            return original(page, **kwargs)
        with patch.object(Page, "screenshot", slow):
            start = self.start()
        self.assertEqual(pages, [self.browser.page, self.browser.page])
        self.assertEqual(start["moves"], 0)
        with patch.object(Page, "goto", side_effect=BrowserTimeout("internal URL")) as goto:
            failed = self.call("start_game")
        goto.assert_called_once()
        self.assertEqual((failed["status"], failed["code"]), ("unknown", "navigation_timeout"))
        self.assertNotIn("internal URL", str(failed))
        self.assertIsNone(self.browser.view)

    def test_no_second_capture_after_budget_stop_or_device_expiry(self):
        from playwright.sync_api import TimeoutError as CaptureTimeout
        self.start()
        for reason in ("budget_exhausted", "expired"):
            with self.subTest(reason=reason):
                stopped = False
                def check():
                    if stopped and reason == "budget_exhausted":
                        raise LifeError(reason)
                def slow(**kwargs):
                    nonlocal stopped
                    stopped = True
                    if reason == "expired":
                        self.store.now = lambda: 12 * 3600000 + 16000
                    raise CaptureTimeout("test")
                with patch.object(self.browser.page, "screenshot", side_effect=slow) as capture:
                    result = self.call("observe", check=check)
                self.assertEqual((result["status"], result["code"]), ("cancelled", reason))
                capture.assert_called_once()
                self.assertIsNone(self.browser.view)

    def test_capture_rejects_a_changed_board_and_stops_when_interrupted(self):
        from playwright.sync_api import TimeoutError as CaptureTimeout
        start = self.start()
        page = self.browser.page
        def change(**kwargs):
            page.keyboard.press("Arrow" + start["legal"][0].capitalize())
            raise CaptureTimeout("test")
        with patch.object(page, "screenshot", side_effect=change) as capture:
            result = self.call("observe")
        self.assertEqual(result["code"], "view_changed")
        capture.assert_called_once()
        self.assertIsNone(self.browser.view)
        active = True
        def interrupt(**kwargs):
            nonlocal active
            active = False
            raise CaptureTimeout("test")
        with patch.object(page, "screenshot", side_effect=interrupt) as capture:
            result = self.call("observe", alive=lambda pid: active)
        self.assertEqual(result["code"], "caller_left")
        capture.assert_called_once()
        self.assertIsNone(self.browser.view)

    def test_capture_failure_revokes_stale_view_without_replaying_or_exposing_error_text(self):
        from playwright.sync_api import TimeoutError as CaptureTimeout
        start = self.start()
        with patch.object(self.browser.page, "screenshot", side_effect=CaptureTimeout("private diagnostic")) as grab:
            result = self.call("observe")
        self.assertEqual(grab.call_count, 2)
        self.assertEqual(result["code"], "capture_timeout")
        self.assertIn("截图", result["fact"])
        self.assertNotIn("private diagnostic", str(result))
        self.assertNotIn("view", result)
        self.assertIsNone(self.browser.view)
        self.assertEqual(self.call("play", expected=start["view"])["code"], "stale_view")
        self.assertEqual(self.call("observe")["moves"], 0)
        with patch.object(self.browser.page, "screenshot", side_effect=RuntimeError("unavailable")) as grab:
            result = self.call("observe")
        self.assertEqual(result["code"], "device_error")
        grab.assert_called_once()
        self.assertIsNone(self.browser.view)

    def test_restore_rehydrates_real_cells_without_counting_moves_or_replaying_inputs(self):
        start = self.start()
        moved = self.choose(start,3)
        self.browser.close()
        self.assertEqual(self.call("observe", resume=start["receipt"])["code"], "resume_not_current")
        fresh = self.call("observe", resume=moved["receipt"])
        self.assertTrue(fresh.get("restored"), fresh.get("code"))
        self.assertFalse(fresh["new_game"])
        self.assertEqual(fresh["progress"], [])
        self.assertIn("接着上局", fresh["fact"])
        for k in ("game","moves","score","board"):
            self.assertEqual(fresh[k], moved[k])
        self.assertNotEqual(fresh["view"], moved["view"])
        self.assertEqual(self.call("play", expected=moved["view"])["code"], "stale_view")
        current = self.choose(fresh)
        self.assertEqual(current["moves"], 4)
        self.assertEqual(current["game"], moved["game"])
        self.browser.close()
        with self.store.connect(True) as db:
            db.execute("UPDATE operations SET summary=json_set(summary,'$.score',4080) WHERE id=?",
                       (current["receipt"],))
        self.assertEqual(self.call("observe", resume=current["receipt"])["code"], "save_unavailable")
        self.assertIsNone(self.browser.page)

    def test_interrupted_queued_moves_never_hide_or_replay_the_last_board(self):
        start = self.start()
        saved = self.choose(start,3)
        for n in range(3):
            run = key("not claimed", n)
            self.store.begin(key("pending", n), "browser", "play" if not n else "observe", key("test"), run)
            self.assertEqual(self.store.interrupt(run), 1)
        self.browser.close()
        history = guide(self.store, full=True)["recent"]
        self.assertEqual([r["resume"] for r in history if "resume" in r], [saved["receipt"]])
        self.assertEqual(history[0]["status"], "cancelled")
        self.assertEqual(self.call("observe", resume=start["receipt"])["code"], "resume_not_current")
        fresh = self.call("observe", resume=saved["receipt"])
        self.assertEqual((fresh["status"],fresh.get("restored")),("observed",True),fresh.get("code"))
        self.assertFalse(fresh["progress"])
        for k in ("moves", "score", "board", "game"):
            self.assertEqual(fresh[k], saved[k])
        self.assertNotEqual(fresh["view"], saved["view"])
        self.assertEqual(self.choose(fresh)["moves"], 4)

    def test_timed_out_restore_does_not_consume_save_or_replay_any_input(self):
        from playwright.sync_api import Page, Keyboard, TimeoutError as BrowserTimeout
        saved = self.choose(self.start())
        self.browser.close()
        with patch.object(Keyboard,"press",side_effect=AssertionError("unexpected input")) as press:
            with patch.object(Page,"goto",side_effect=BrowserTimeout("test")) as goto:
                failed = self.call("observe",resume=saved["receipt"])
            goto.assert_called_once()
            self.assertEqual((failed["status"],failed["code"]),("unavailable","navigation_timeout"))
            self.assertFalse(failed["progress"])
            self.assertIsNone(self.browser.page)
            self.assertIsNone(self.browser.view)
            history = guide(self.store,full=True)["recent"]
            self.assertEqual([r["resume"] for r in history if "resume" in r],[saved["receipt"]])
            fresh = self.call("observe",resume=saved["receipt"])
            self.assertTrue(fresh.get("restored"),fresh.get("code"))
            for k in ("moves","score","game","board"):
                self.assertEqual(fresh[k],saved[k])
            self.assertFalse(fresh["progress"])
            press.assert_not_called()

    def test_unproven_cancellation_does_not_restore_the_previous_board(self):
        start = self.start()
        uid = os.urandom(16).hex()
        self.store.begin(uid, "browser", "play", key("test"), key("cancel"))
        self.store.check(uid, True)
        self.store.finish(uid, "cancelled", "interrupted")
        self.browser.close()
        self.assertFalse(any("resume" in r for r in guide(self.store, full=True)["recent"]))
        self.assertEqual(self.call("observe", resume=start["receipt"])["code"], "resume_not_current")
        self.assertIsNone(self.browser.page)

    def test_uncertain_later_move_prevents_restoring_older_board(self):
        start = self.start()
        uid = os.urandom(16).hex()
        self.store.begin(uid, "browser", "play", key("test"), key("other-run"))
        self.store.check(uid, True)
        self.store.interrupt(key("other-run"))
        self.browser.close()
        self.assertFalse(any("resume" in r for r in guide(self.store, full=True)["recent"]))
        self.assertEqual(self.call("observe", resume=start["receipt"])["code"], "resume_not_current")
        self.assertIsNone(self.browser.page)

    def test_real_moves_stale_view_and_repeat(self):
        result = self.start()
        self.assertEqual(hashlib.sha256(Path(result["file"]).read_bytes()).hexdigest(), result["sha256"])
        for expected in range(3,13,3):
            old = result["view"]
            result = self.choose(result,3)
            self.assertEqual(result["moves"], expected)
            self.assertEqual(len(result["progress"]), 1)
            stale = self.call("play", expected=old)
            self.assertEqual(stale["code"], "stale_view")
        self.assertEqual(self.call("play", steps=4, expected=result["view"])["code"], "bad_strategy")
        self.assertEqual(self.call("observe")["moves"], 12)

    def test_interrupt_after_one_input_and_late_arrival(self):
        start = self.start()
        def budget():
            if self.browser.state["moves"] >= 1:
                raise LifeError("budget_exhausted")
        result = self.call("play", expected=start["view"], direction=start["legal"][0], check=budget)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(len(result["progress"]), 1)
        self.assertEqual(self.call("observe")["moves"], 1)
        self.assertEqual(self.call("start_game", alive=lambda pid:False)["code"], "caller_left")
        self.assertEqual(self.call("observe")["moves"], 1)

    def test_url_change_or_unexpected_interaction(self):
        result = self.start()
        self.browser.page.keyboard.press("Arrow" + result["legal"][0].capitalize())
        self.assertEqual(self.call("play", expected=result["view"])["code"], "view_changed")
        result = self.call("observe")
        self.browser.page.goto("about:blank")
        self.assertEqual(self.call("play", expected=result["view"])["code"], "window_changed")
        self.browser.close()
        self.assertEqual(self.call("observe")["code"], "no_active_view")
        fresh = self.start()
        self.assertNotEqual(fresh["game"], result["game"])
        self.assertEqual(fresh["moves"], 0)

    def test_reading_resume_requires_the_same_open_document_even_on_the_same_site(self):
        first = self.call("read", url="https://example.org/one", episode="first")
        same = self.call("observe", resume=first["receipt"], episode="first")
        self.assertEqual(same["status"], "observed")
        second = self.call("read", url="https://example.org/two", episode="second")
        self.assertEqual((first["site"], first["title"]), (second["site"], second["title"]))
        other = self.call("observe", resume=same["receipt"], episode="first")
        self.assertEqual(other.get("code"), "resume_not_current")
        self.assertNotIn("file", other)
        self.assertEqual(self.browser.view, second["view"])
        pending = self.call("request", kind="login", expected=second["view"], episode="second")
        again = self.call("observe", resume=pending["receipt"], episode="second")
        self.assertEqual(again["status"], "observed")
        self.assertNotIn("article_id", again)
        self.browser.close()
        self.assertEqual(self.call("observe", resume=again["receipt"], episode="second")["code"], "save_unavailable")
        self.assertIsNone(self.browser.page)

    def test_read_follow_and_prevent_forged_authorization(self):
        first = self.call("read", url="https://example.org/")
        self.assertEqual(first["kind"], "article")
        second = self.call("scroll", expected=first["view"])
        self.assertGreater(second["position"], 0)
        third = self.call("follow_link", expected=second["view"], link=0)
        self.assertEqual(third["status"], "observed")
        blocked = self.call("request", expected=third["view"], kind="interact")
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(self.store.snapshot()["permissions"], [])
        self.assertEqual(self.call("play", expected=third["view"])["code"], "bad_strategy")


if __name__ == "__main__":
    unittest.main()
