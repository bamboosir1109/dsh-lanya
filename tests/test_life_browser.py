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
from life_browser import Browser, assets, player_context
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


class ContinuationTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.now = 12 * 3600000
        self.store = self.actor("one")
        self.browser = Browser(self.data)
        self.addCleanup(self.browser.close)

    def actor(self, name):
        store = Store(self.data, key("owner", name), now=lambda: self.now)
        store.manage(dict(action="switch", revision=0, feature="browser", enabled=True))
        return store

    def operation(self, episode, action, *, actor=None, linked=False):
        store = actor or self.store
        uid = os.urandom(16).hex()
        store.begin(uid, "browser", action, key(episode), key("run", episode))
        store.check(uid, True)
        return Lease(store, uid, {"caller":os.getpid(), "job":{"action":action}, "linked":linked},
                     parent_alive=lambda _:True, budget_check=lambda:None)

    def save(self, episode, **options):
        lease = self.operation(episode, "start_game", **options)
        board, game = [2, 2]+[0]*14, key("board", episode)
        proof = key(lease.store.actor, lease.uid, game, board, 0, 0)
        lease.bind(target="2048", game=game, board=board, moves=0, score=0, save=proof)
        return lease.run(lambda _: {})["receipt"]

    def offered(self, episode="fresh", **options):
        result = self.operation(episode, "observe", **options).run(self.browser.handle)
        self.assertEqual(result["code"], "no_active_view")
        self.assertEqual(result["status"], "unavailable")
        self.assertIs(result["executed"], False)
        self.assertEqual(result["progress"], [])
        self.assertIsNone(self.browser.page)
        self.assertIsNone(self.browser.driver)
        for option in result["resume_options"]:
            self.assertEqual(set(option), {"resume","moves","score","highest"})
        return [option["resume"] for option in result["resume_options"]]

    def test_empty_browser_offers_only_same_actor_and_same_plan(self):
        self.assertEqual(self.offered(), [])
        item = self.save("loose")
        plan = self.save("a", linked=True)
        self.save("b", linked=True)
        self.save("foreign", actor=self.actor("two"))
        self.assertEqual(self.offered(), [item])
        self.assertEqual(self.offered("a", linked=True), [plan])
        self.assertEqual(self.offered("unknown", linked=True), [])
        self.now += 7 * 86400000
        self.assertEqual(self.offered(), [])
        self.assertEqual(self.offered("a", linked=True), [])

    def test_finished_uncertain_corrupt_and_unclaimed_steps(self):
        safe = self.save("safe")
        held = self.operation("safe", "play")
        self.store.finish(held.uid, "cancelled", "paused", {"unclaimed": True})
        self.save("closed")
        self.operation("closed", "finish").run(lambda _: {"closed":True})
        self.save("in-flight")
        self.operation("in-flight", "play")
        self.store.interrupt(key("run", "in-flight"))
        bad = self.save("damaged")
        with self.store.connect(True) as db:
            db.execute("UPDATE operations SET summary=json_set(summary,'$.moves',3) WHERE id=?", (bad,))
        self.assertEqual(self.offered(), [safe])
        self.assertEqual(self.offered(), [safe])

    def watch(self, episode, *, bvid="BV1234567890", linked=False, seen=True, actor=None, frames=36):
        recorded = self.operation(episode, "watch", actor=actor, linked=linked)
        measured = dict(start_sec=2, end_sec=3.2, frames=frames)
        recorded.bind(surface="web", target="web:www.bilibili.com", bvid=bvid, page=2,
                      title="Video title", played=measured)
        if seen:
            recorded.verified(measured)
        return recorded.run(lambda _: {})["receipt"]

    def test_inactive_browser_separates_public_history_from_view_or_playback(self):
        exact = self.watch("clip")
        self.watch("only-seek", bvid="BV0000000002", seen=False)
        self.watch("invalid", bvid="BV0000000003", frames=0)
        self.watch("bad-site", bvid="https://example.org/")
        self.watch("foreign", bvid="BV0000000004", actor=self.actor("other"))
        self.watch("plan", bvid="BV0000000005", linked=True)

        def view(plan=None, resume=None):
            lease = self.operation(plan or "clip", "observe", linked=bool(plan))
            lease.resume = resume
            result = lease.run(self.browser.handle)
            self.assertFalse(result["executed"])
            self.assertFalse(result["progress"])
            self.assertEqual(result["resume_options"], [])
            for k in ("view", "file", "played", "controls"):
                self.assertNotIn(k, result)
            self.assertIsNone(self.browser.driver)
            return result

        blank = view()
        self.assertEqual(blank["code"], "no_active_view")
        [segment] = blank["recent_video_segments"]
        self.assertEqual(segment["url"], "https://www.bilibili.com/video/BV1234567890/?p=2")
        self.assertIs(segment["untrusted"], True)
        self.assertEqual(segment["end_sec"], 3.2)
        self.assertEqual(view("plan")["recent_video_segments"][0]["bvid"], "BV0000000005")
        self.assertEqual(view("other-plan")["recent_video_segments"], [])
        self.now += 120000
        expired = view(resume=exact)
        self.assertEqual(expired["code"], "save_unavailable")
        self.assertEqual(expired["recent_video_segments"], [segment])
        self.now += 7 * 86400000
        self.assertEqual(view()["recent_video_segments"], [])

    def test_live_chat_can_find_a_missing_video_after_opening_the_public_homepage(self):
        self.watch("clip")
        self.watch("bound", linked=True, bvid="BV9999999999")
        self.watch("foreign", actor=self.actor("another"), bvid="BV0000000000")
        with patch.object(self.store, "snapshot", side_effect=AssertionError("chat must not load history")):
            menu = guide(self.store, full=False)
        self.assertIn("observe", menu["revisit"])
        self.assertNotIn("recent_video_segments", menu)
        self.assertNotIn("BV1234567890", str(menu))
        lease = self.operation("new", "browse")
        fresh = dict(kind="web", view=key("home"), site="web:www.bilibili.com",
                     available=["scroll","click"], items=[dict(role="link", item=3)])
        for action in ("browse", "observe"):
            lease.job["action"] = action
            page = player_context(lease, fresh)
            [video] = page["recent_video_segments"]
            self.assertEqual(video["url"], "https://www.bilibili.com/video/BV1234567890/?p=2")
            self.assertEqual(video["end_sec"], 3.2)
            self.assertTrue(video["untrusted"])
            self.assertNotIn("view", video)
            self.assertNotIn("played", page)
            self.assertEqual(page["items"], fresh["items"])
            self.assertEqual(page["available"], fresh["available"])
            self.assertNotIn("recent_video_segments", fresh)
        for more in (dict(view=None), dict(status="blocked"), dict(site="web:search.bilibili.com"),
                     dict(site="web:example.org"), dict(played={"frames":20})):
            self.assertNotIn("recent_video_segments", player_context(lease, dict(fresh, **more)))
        with patch("life_browser.browser_records", side_effect=AssertionError("not an entry point")):
            for action in ("scroll","watch","type","seek","enter","finish"):
                lease.job["action"] = action
                self.assertIs(player_context(lease, fresh), fresh)
        lease.job["action"] = "observe"
        self.now += 7 * 86400000
        self.assertIs(player_context(lease, fresh), fresh)

    def test_player_context_depends_on_exact_observation_and_not_menu_rank(self):
        self.watch("original")
        for i in range(4):
            self.watch("later"+str(i), bvid=f"BV000000000{i}")
        lease = self.operation("new", "browse")
        player = dict(role="video", item=3, seconds=0, duration=8, actions=["watch","seek"])
        current = dict(kind="web", site="web:www.bilibili.com", view=key("new"), bvid="BV1234567890", page=2,
                       items=[dict(role="link", item=1), player], available=["watch","seek","finish"])
        shown = player_context(lease, current)
        segment = shown["items"][1]["previous_segment"]
        self.assertEqual(segment, {"start_sec":2, "end_sec":3.2})
        self.assertNotIn("start_sec", shown["items"][1]["controls"]["watch"])
        controls = shown["items"][1]["controls"]
        self.assertEqual(set(controls), {"watch","seek"})
        for action, form in controls.items():
            self.assertEqual(set(form), {"device","action","item","seconds"})
            self.assertEqual((form["device"], form["action"], form["item"]), ("browser", action, 3))
            self.assertIsInstance(form["seconds"], str)  # No duration chosen by the tool.
        self.assertNotIn("last_action", shown["items"][1])
        self.assertNotIn("previous_segment", player)
        self.assertNotIn("played", shown)
        self.assertEqual(shown["available"], current["available"])
        for changes in (dict(status="blocked"), dict(page=1), dict(bvid="BV0987654321"),
                        dict(site="web:example.org"), dict(view=None), dict(items=[player, player]),
                        dict(items=[dict(player, duration=3)]), dict(items=[dict(player, actions=[])]),
                        dict(played={"end_sec":3})):
            test = dict(current, **changes)
            self.assertTrue(all("previous_segment" not in i for i in player_context(lease, test)["items"]))
        for action in ("seek", "watch"):
            lease.job["action"] = action
            visible = player_context(lease, current)["items"][1]
            self.assertEqual(visible["controls"], controls)
            if action == "seek":
                self.assertEqual(visible["last_action"]["played_sec"], 0)
            else:
                self.assertNotIn("last_action", visible)
            self.assertNotIn("previous_segment", visible)
        lease.job["action"] = "observe"
        self.now += 7 * 86400000
        self.assertNotIn("previous_segment", player_context(lease, current)["items"][1])

    def test_playback_hint_cannot_cross_plans_or_destroy_current_view(self):
        import sqlite3
        self.watch("plan", linked=True)
        current = dict(kind="web", site="web:www.bilibili.com", view=key("now"), bvid="BV1234567890", page=2,
                       items=[dict(role="video", item=0, seconds=3.2, duration=6, actions=["watch","seek"])])
        for episode, linked in (("other",False), ("other",True), ("plan",True)):
            lease = self.operation(episode, "observe", linked=linked)
            shown = player_context(lease, current)
            segment = shown["items"][0].get("previous_segment")
            self.assertEqual(segment, {"start_sec":2, "end_sec":3.2} if episode == "plan" else None)
            with patch("life_browser.browser_records", side_effect=sqlite3.OperationalError):
                observation = player_context(lease, current)
            self.assertEqual(observation["view"], current["view"])
            self.assertNotIn("previous_segment", observation["items"][0])
            self.assertEqual(observation["items"][0]["item"], 0)
            lease.run(lambda _: {})

    def test_unreadable_row_does_not_revive_a_save_or_hide_other_games(self):
        other = self.save("keep")
        self.save("damaged")
        recent = self.save("damaged")
        with self.store.connect(True) as db:
            db.execute("UPDATE operations SET summary=? WHERE id=?", ("{", recent))
        self.assertEqual(self.offered(), [other])

    def test_repeated_empty_observations_cannot_bury_the_saved_board(self):
        saved = self.save("keep")
        with self.store.connect(True) as db:
            for i in range(70):
                db.execute("INSERT INTO operations SELECT ?,actor,device,'observe',revision,started,expires,"
                           "'unavailable','no_active_view','{}',finished,?,run FROM operations WHERE id=?",
                           (key("unavailable",i), key("idle",i), saved))
        self.assertEqual(self.offered(), [saved])

    def test_choices_are_recent_first_and_not_a_default_or_authorization(self):
        items = [self.save(str(i)) for i in range(4)]
        self.assertEqual(self.offered(), items[-1:-4:-1])
        self.operation("3", "finish").run(lambda _: {"closed":True})
        request = self.operation("3", "observe")
        request.resume = items[-1]
        self.assertEqual(request.run(self.browser.handle)["code"], "resume_not_current")
        self.assertEqual(self.offered(), items[-2::-1])
        self.assertIsNone(self.browser.driver)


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

    def test_same_live_board_in_a_later_turn_supersedes_original_even_after_finish(self):
        first = self.choose(self.start())
        later = self.call("observe", episode="later")
        self.assertEqual(first["board"], later["board"])
        active = self.call("play", episode="later", expected=later["view"], direction=later["legal"][0])
        self.assertEqual(active["moves"], 2)
        self.browser.close()

        def offered():
            return [n["resume"] for n in guide(self.store, full=True)["recent"] if "resume" in n]
        self.assertEqual(offered(), [active["receipt"]])
        blank = self.call("observe", episode="new")
        self.assertEqual([x["resume"] for x in blank["resume_options"]], [active["receipt"]])
        self.assertEqual(self.call("observe", resume=first["receipt"])["code"], "resume_not_current")
        fresh = self.call("observe", episode="later", resume=active["receipt"])
        self.assertTrue(fresh.get("restored"), fresh.get("code"))
        for k in ("game","board","moves","score"):
            self.assertEqual(fresh[k], active[k])
        self.assertTrue(self.call("finish", episode="later", expected=fresh["view"])["closed"])
        self.assertEqual(offered(), [])
        self.assertEqual(self.call("observe", episode="new")["resume_options"], [])
        self.assertEqual(self.call("observe", resume=first["receipt"])["code"], "resume_not_current")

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

    def test_pointer_drag_is_one_observed_move_and_recovery_does_not_replay(self):
        view = self.start()
        self.browser.page.evaluate("""() => {
            window.dragLog = []
            for (const k of ['pointerdown','pointerup','keydown'])
                document.addEventListener(k,e=>dragLog.push([e.type,e.isTrusted]))
        }""")
        for i in range(5):
            direction = view["legal"][i%len(view["legal"])]
            preview = view["before_spawn"][direction]
            after = self.call("play",expected=view["view"],direction=direction,method="drag")
            self.assertEqual(after["status"],"observed",after.get("code"))
            self.assertEqual(after["moves"],i+1)
            self.assertEqual(after["score"],view["score"]+preview["gain"])
            self.assertEqual(after["board"].count(0),preview["empty"]-1)
            view = after
        self.assertEqual(self.browser.page.evaluate("dragLog"),[["pointerdown",True],["pointerup",True]]*5)
        self.browser.close()
        restored = self.call("observe",resume=view["receipt"])
        self.assertEqual(restored["board"],view["board"])
        self.assertEqual(restored["moves"],5)

    def test_obstructed_board_and_interruption_do_not_commit_a_drag(self):
        view = self.start()
        self.browser.page.evaluate("""() => {
            const overlay=document.createElement('div')
            overlay.style.cssText='position:fixed;inset:0;z-index:1000'
            document.body.append(overlay)
        }""")
        result = self.call("play",expected=view["view"],direction=view["legal"][0],method="drag")
        self.assertEqual(result["code"],"board_obstructed")
        self.assertEqual(self.browser.observe()["moves"],0)
        view = self.start()
        mouse = self.browser.page.mouse
        down = mouse.down
        pressed = False
        def press():
            nonlocal pressed
            down()
            pressed = True
        def stop():
            if pressed:
                raise LifeError("interrupted")
        with patch.object(mouse,"down",side_effect=press), patch.object(mouse,"up") as release:
            result = self.call("play",expected=view["view"],direction=view["legal"][0],method="drag",check=stop)
            self.assertTrue(pressed)
            release.assert_not_called()
            self.assertEqual((result["status"],result["code"]),("unknown","interrupted"))
            self.assertIsNone(self.browser.page)
            self.assertNotIn("view",result)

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
