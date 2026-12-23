import concurrent.futures
import sqlite3
from unittest.mock import patch
from datetime import datetime
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from life_state import BEIJING, DEFAULTS, LifeError, Store, key, resting, safe_label, site


def instant(hour=12, minute=0, day=1):
    return int(datetime(2026, 1, day, hour, minute, tzinfo=BEIJING).timestamp() * 1000)


class StateTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now = instant()
        self.s = self.open()
        self.target = "web:example.org#" + key("test-user")
        self.episode, self.run, self.uid = map(key, ("episode", "turn", "job"))

    def open(self, actor="home"):
        return Store(self.root, key(actor), now=lambda: self.now)

    def change(self, action="switch", **args):
        return self.s.manage(dict(revision=self.s.settings()[0], action=action, **args))

    def enable(self):
        self.change(feature="browser", enabled=True)

    def begin(self, uid=None, *, envelope=None):
        self.s.begin(uid or self.uid, "browser", "open", self.episode, self.run, envelope=envelope)

    def test_expiry_keeps_claimed_and_unclaimed_operations_distinct(self):
        self.enable()
        for taken in (False, True):
            uid = key("expiring", taken)
            self.begin(uid, envelope={"job": {"action": "play"}})
            if taken:
                self.assertEqual(self.s.take("browser")[0], uid)
            self.now += 16000
            predicted = self.s.snapshot()["activity"][0]
            self.assertEqual(predicted["status"], "unknown" if taken else "cancelled")
            self.assertEqual(predicted["summary"], {} if taken else {"unclaimed": True})
            self.assertIsNone(self.s.take("browser"))
            self.begin(key("next", taken))
            actual = self.s.snapshot()["activity"][1]
            self.assertEqual(actual["id"], uid)
            for name in ("status", "summary", "code"):
                self.assertEqual(predicted[name], actual[name])
            self.assertFalse(self.s.finish(uid, "observed", summary={"moves": 1}))
            self.assertEqual(self.s.interrupt(self.run), 1)

    def test_disabled_and_read_only(self):
        self.assertEqual(self.s.snapshot()["settings"], DEFAULTS)
        with self.assertRaisesRegex(LifeError, "not_enabled"):
            self.begin()
        self.assertFalse(list(self.root.iterdir()))
        self.enable()
        with self.assertRaisesRegex(LifeError, "stale_revision"):
            self.s.manage(dict(revision=0, action="switch", feature="android", enabled=True))
        with self.assertRaises(LifeError):
            self.change(feature="browser", enabled=1)
        self.assertFalse(self.s.settings()[1]["android"])

    def test_snapshot_does_not_mix_earlier_controls_with_later_receipts(self):
        self.enable()
        self.begin()
        original = self.s._config
        def pause_after_read(db):
            settings = original(db)
            self.open().manage({"revision": settings[0], "action": "stop"})
            return settings
        with patch.object(self.s, "_config", pause_after_read):
            before = self.s.snapshot()
        self.assertFalse(before["settings"]["paused"])
        self.assertEqual(before["activity"][0]["status"], "queued")
        after = self.s.snapshot()
        self.assertTrue(after["settings"]["paused"])
        self.assertEqual(after["activity"][0]["status"], "cancelled")

    def test_snapshot_reopens_only_transient_read_locks_never_replays_an_update(self):
        self.enable()
        original = self.s._config
        calls = []
        def busy_once(db):
            calls.append(db)
            if len(calls) == 1:
                raise sqlite3.OperationalError("database is locked")
            return original(db)
        with patch.object(self.s, "_config", busy_once):
            self.assertTrue(self.s.snapshot()["settings"]["browser"])
        self.assertEqual(len(calls), 2)
        self.assertIsNot(calls[0], calls[1])
        with patch.object(self.s, "_config", side_effect=sqlite3.OperationalError("disk I/O error")) as fatal:
            with self.assertRaisesRegex(sqlite3.OperationalError, "disk I/O"):
                self.s.snapshot()
            self.assertEqual(fatal.call_count, 1)
        with patch.object(self.s, "_config", side_effect=sqlite3.OperationalError("database is locked")) as stuck:
            with self.assertRaises(sqlite3.OperationalError):
                self.s.snapshot()
            self.assertEqual(stuck.call_count, 3)
            stuck.reset_mock()
            with self.assertRaises(sqlite3.OperationalError):
                self.s.manage({"revision":1, "action":"stop"})
            self.assertEqual(stuck.call_count, 1)
        self.assertFalse(self.s.snapshot()["settings"]["paused"])

    def test_busy_recovery_before_transaction_only(self):
        self.enable()
        real_connect = sqlite3.connect
        started = []
        class Recovering(sqlite3.Connection):
            def execute(self, sql, *args, **kwargs):
                if sql.startswith("PRAGMA synchronous="):
                    started.append(self.in_transaction)
                    if len(started) == 1:
                        error = sqlite3.OperationalError("database is locked")
                        error.sqlite_errorcode = 261  # SQLITE_BUSY_RECOVERY
                        raise error
                return super().execute(sql, *args, **kwargs)
        with patch("life_state.sqlite3.connect", lambda *a, **kw: real_connect(*a, factory=Recovering, **kw)):
            self.s.beat("android", key("active"), "ready")
            self.assertEqual(started, [False, False])
            with self.assertRaisesRegex(sqlite3.OperationalError, "database is locked"):
                with self.s.connect(True) as db:
                    db.execute("UPDATE worker SET state='stopped'")
                    raise sqlite3.OperationalError("database is locked")
            self.assertEqual(len(started), 3)
        self.assertEqual(self.s.snapshot()["workers"]["android"]["state"], "ready")

    def test_read_only_settings_waits_for_wal_and_does_not_pin_a_snapshot(self):
        self.enable()
        real_connect = sqlite3.connect
        seen = []
        class Recovering(sqlite3.Connection):
            def execute(self, sql, *args, **kwargs):
                if sql.startswith(("PRAGMA schema_version", "SELECT")):
                    seen.append(sql)
                    if len(seen) == 1:
                        raise sqlite3.OperationalError("database is locked")
                return super().execute(sql, *args, **kwargs)
        with patch("life_state.sqlite3.connect", lambda *a, **kw: real_connect(*a, factory=Recovering, **kw)):
            with self.s.connect() as db:
                self.assertFalse(self.s._config(db)[1]["paused"])
                self.change(action="stop")
                self.assertTrue(self.s._config(db)[1]["paused"])
                self.assertFalse(db.in_transaction)
                with self.assertRaises(sqlite3.OperationalError):
                    db.execute("DELETE FROM controls")

    def test_restart_at_every_notification_stage(self):
        self.enable()
        for index, result in enumerate((None, "attempting", "sent", "unknown")):
            target = f"web:sample{index}.example.org"
            rid = self.s.request(target, "login", "查看书单")["id"]
            if result:
                self.s.notice(rid, "claim")
            if result in ("sent", "unknown"):
                self.s.notice(rid, "settle", result)
            reopened = self.open()
            self.assertEqual(reopened.request(target, "login", "只改描述")["id"], rid)
            self.assertEqual(reopened.snapshot()["permissions"], [])
            if result is None:
                self.assertEqual(reopened.notice(rid, "claim")["purpose"], "查看书单")
            with self.assertRaisesRegex(LifeError, "notice_not_pending"):
                self.open().notice(rid, "claim")
        self.assertEqual(len(self.open().snapshot()["requests"]), 4)

    def test_two_claims_one_notice(self):
        self.enable()
        def attempt(_):
            store = self.open()
            rid = store.request(self.target, "interact", "关注这个创作者")["id"]
            try:
                store.notice(rid, "claim")
                return 1
            except LifeError as err:
                self.assertEqual(err.code, "notice_not_pending")
                return 0
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(attempt, range(8))), 1)

    def test_new_account_grants_and_revocation(self):
        self.enable()
        rid = self.s.request(self.target, "interact", "看看作品")["id"]
        self.assertFalse(self.s.can(self.target, "like", 1))
        with self.assertRaises(LifeError):
            self.change("review", id=rid, decision="allowed", grants=["pay"])
        self.change("review", id=rid, decision="allowed", grants=["like"])
        self.assertTrue(self.open().can(self.target, "like", 2))
        self.assertFalse(self.s.can(self.target, "comment", 2))
        self.assertFalse(self.s.can("web:example.org#" + key("other"), "like", 2))
        self.assertFalse(self.s.can(self.target.replace("example.org", "sub.example.org"), "like", 2))
        self.assertFalse(self.open("another").snapshot()["requests"])
        self.assertEqual(self.open("another").settings(), (0, DEFAULTS))
        self.change("revoke", target=self.target)
        self.assertFalse(self.s.can(self.target, "like", 3))
        self.assertEqual(self.s.request(self.target, "interact", "再次尝试")["status"], "revoked")
        with self.assertRaises(LifeError):
            self.s.notice(rid, "claim")

    def test_denied_does_not_reopen_and_login_does_not_grant_interaction(self):
        self.enable()
        for index, decision in enumerate(("denied", "resolved")):
            target = f"web:sample{index}.example.org"
            rid = self.s.request(target, "login", "查看已登录状态")["id"]
            with self.assertRaises(LifeError):
                self.change("review", id=rid, decision="allowed", grants=["like"])
            self.change("review", id=rid, decision=decision)
            self.assertEqual(self.s.snapshot()["permissions"], [])
            self.assertEqual(self.s.request(target, "login", "查看书单")["id"] == rid, decision == "denied")
        self.begin()

    def test_device_exclusive_while_peer_can_continue(self):
        self.enable()
        self.change(feature="android", enabled=True)
        self.begin(envelope={"operation":"open"})
        with self.assertRaisesRegex(LifeError, "device_busy"):
            self.begin(key("job2"))
        self.s.begin(key("other"), "android", "observe", self.episode, key("new-turn"))
        self.assertEqual(self.open().take("browser")[0], self.uid)
        self.assertIsNone(self.open().take("browser"))
        self.assertEqual(self.open().interrupt(self.run), 1)
        self.assertFalse(self.s.finish(self.uid, "observed"))
        self.assertEqual(self.s.check(key("other"), True)["device"], "android")
        with self.assertRaisesRegex(LifeError, "already_submitted"):
            self.begin()

    def test_stale_expiry_pause_and_readback(self):
        self.enable()
        self.begin(envelope={})
        self.now += 15000
        self.assertIsNone(self.s.take("browser"))
        self.assertEqual(self.s.snapshot()["activity"][0]["status"], "cancelled")
        uid = key("next")
        self.begin(uid)
        self.s.check(uid, True)
        self.assertTrue(self.s.finish(uid, "observed", summary={"moves": 2}))
        last = key("last")
        self.begin(last, envelope={"operation":"open"})
        self.s.take("browser")
        self.s.manage(dict(action="stop", revision=0))
        with self.assertRaisesRegex(LifeError, "operation_cancelled"):
            self.open().check(last)
        self.assertFalse(self.s.finish(last, "observed"))
        self.assertEqual(self.open().snapshot()["activity"][0]["status"], "unknown")
        with self.assertRaisesRegex(LifeError, "paused"):
            self.begin(key("again"))

    def test_concurrent_readers_never_observe_success_without_corresponding_mail(self):
        self.enable()
        self.begin(envelope={"job":{"action":"observe"}})
        self.assertEqual(self.s.take("browser")[0],self.uid)
        with self.s.connect() as idle:
            idle.execute("BEGIN")
            self.assertTrue(idle.execute("SELECT status FROM operations").fetchone())
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                writer = pool.submit(self.open().finish, self.uid, "observed", answer={"status":"observed","moves":12})
                self.assertTrue(writer.result(timeout=4))
                self.assertEqual(self.open().read(self.uid,consume=True),{"status":"observed","moves":12})
                self.assertEqual(idle.execute("SELECT status FROM operations").fetchone()[0],"running")
            idle.rollback()
        self.assertEqual(self.open().snapshot()["activity"][0]["status"],"observed")

    def test_boundary_minutes_and_late_control(self):
        for hour, minute, asleep in ((23,59,False), (0,0,True), (7,59,True), (8,0,False)):
            self.assertEqual(resting(instant(hour,minute)), asleep)
        self.enable()
        self.now = instant(23,59) + 59990
        self.begin()
        self.s.check(self.uid, True)
        self.now += 10
        with self.assertRaisesRegex(LifeError, "resting"):
            self.open().check(self.uid)
        self.assertEqual(self.open().interrupt(self.run), 1)
        self.now = instant(8, day=2)
        self.begin(key("morning"))

    def test_site_and_purpose_filter(self):
        for bad in ("http://example.org", "https://@example.org", "https://foo.bar:6000", "file:///abc",
                    "https://bad url", "https://host", "https://user:!@example.org", "https://["):
            with self.assertRaises(LifeError):
                site(bad)
        self.assertEqual(site("https://eXample.org/abcd"), "web:example.org")
        self.assertEqual(safe_label("请核对登录密码"), "")
        self.assertNotIn("example.org", safe_label("继续浏览 https://example.org/"))


if __name__ == "__main__":
    unittest.main()
