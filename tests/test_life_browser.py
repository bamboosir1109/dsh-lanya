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
        cls.store = Store(cls.data, key("isolated"), now=lambda: 12*3600000)
        cls.store.manage(dict(action="switch", revision=0, feature="browser", enabled=True))
        cls.browser = Browser(cls.data, source=ROOT / "games" / "2048",
                              read=lambda url,check:(url, '<a href="/art">下一章</a>'+"<p>一篇公开文章</p>"*60))
        cls.addClassCleanup(cls.browser.close)

    def call(self, action, *, alive=lambda pid: True, check=lambda: None, resume=None, **opts):
        uid = os.urandom(16).hex()
        self.store.begin(uid, "browser", action, key("test"), key("run"))
        self.store.check(uid, True)
        lease = Lease(self.store, uid, {"caller":os.getpid(), "job":dict(action=action, **opts)},
                      parent_alive=alive, budget_check=check)
        lease.resume = resume
        return lease.run(self.browser.handle)

    def test_restore_rehydrates_real_cells_without_counting_moves_or_replaying_inputs(self):
        start = self.call("start_game")
        moved = self.call("play", expected=start["view"], steps=3)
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
        current = self.call("play", expected=fresh["view"], steps=1)
        self.assertEqual(current["moves"], 4)
        self.assertEqual(current["game"], moved["game"])
        self.browser.close()
        with self.store.connect(True) as db:
            db.execute("UPDATE operations SET summary=json_set(summary,'$.score',4080) WHERE id=?",
                       (current["receipt"],))
        self.assertEqual(self.call("observe", resume=current["receipt"])["code"], "save_unavailable")
        self.assertIsNone(self.browser.page)

    def test_uncertain_later_move_prevents_restoring_older_board(self):
        start = self.call("start_game")
        uid = os.urandom(16).hex()
        self.store.begin(uid, "browser", "play", key("test"), key("other-run"))
        self.store.check(uid, True)
        self.store.interrupt(key("other-run"))
        self.browser.close()
        self.assertEqual(self.call("observe", resume=start["receipt"])["code"], "resume_not_current")
        self.assertIsNone(self.browser.page)

    def test_real_moves_stale_view_and_repeat(self):
        result = self.call("start_game")
        self.assertEqual(result["status"], "observed", result.get("code"))
        self.assertEqual(hashlib.sha256(Path(result["file"]).read_bytes()).hexdigest(), result["sha256"])
        for expected in range(3,13,3):
            old = result["view"]
            result = self.call("play", expected=old, steps=3)
            self.assertEqual(result["moves"], expected)
            self.assertEqual(len(result["progress"]), 3)
            stale = self.call("play", expected=old)
            self.assertEqual(stale["code"], "stale_view")
        self.assertEqual(self.call("play", steps=4, expected=result["view"])["code"], "bad_strategy")
        self.assertEqual(self.call("observe")["moves"], 12)

    def test_interrupt_during_batch_and_late_arrival(self):
        start = self.call("start_game")
        def budget():
            if self.browser.state["moves"] >= 1:
                raise LifeError("budget_exhausted")
        result = self.call("play", expected=start["view"], steps=3, check=budget)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(len(result["progress"]), 1)
        self.assertEqual(self.call("observe")["moves"], 1)
        self.assertEqual(self.call("start_game", alive=lambda pid:False)["code"], "caller_left")
        self.assertEqual(self.call("observe")["moves"], 1)

    def test_url_change_or_unexpected_interaction(self):
        result = self.call("start_game")
        self.browser.page.keyboard.press("Arrow" + result["legal"][0].capitalize())
        self.assertEqual(self.call("play", expected=result["view"])["code"], "view_changed")
        result = self.call("observe")
        self.browser.page.goto("about:blank")
        self.assertEqual(self.call("play", expected=result["view"])["code"], "window_changed")
        self.browser.close()
        self.assertEqual(self.call("observe")["code"], "no_active_view")
        fresh = self.call("start_game")
        self.assertNotEqual(fresh["game"], result["game"])
        self.assertEqual(fresh["moves"], 0)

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
