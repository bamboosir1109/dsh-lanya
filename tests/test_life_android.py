import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import life_android as la
from life_state import key, Store, LifeError
from life_guard import Lease


APP = "org.example.books"


def node(id, text="", *, app=APP, **props):
    return {"resource-id": app+":id/"+id, "package":app, "text":text, "bounds":"[20,70][240,190]",
            "enabled":"true","clickable":"true","selected":"false","checked":"false",
            "focused":"false","password":"false","class":"android.widget.Button", **props}


class Worker:
    serial = "127.0.0.1:16111"
    desktop_loopback = True
    max_age = 30

    def __init__(self, data):
        self.work = data/"android"
        self.cmd = self.work/"cmd.json"
        self.focus = APP
        self.size = "720x1280"
        self.age = 40000
        self.boot = "first"
        self.inputs = []
        self.offline = False

    def shell(self, *args, **kwargs):
        if args[0] == "input":
            self.inputs.append(args)
            return ""
        return {"dumpsys window": "  mCurrentFocus=Window{x u0 "+self.focus+"/.Main}",
                "dumpsys input":"MotionEvent, age="+str(self.age)+"ms",
                "wm size":"Physical size: "+self.size,
                "cat /proc/sys/kernel/random/boot_id":self.boot,
                "cmd package resolve-activity":"app.lawnchair/.Home",
                "cmd package query-activities": "\n".join(v+"/.Main" for v in (
                    APP, "com.android.settings", "com.android.contacts", "app.bank",la.READER,la.GAME,
                    "com.tencent.mobileqq","com.sankuai.meituan.takeoutnew"))}.get(" ".join(args[:3]), "")

    def online(self):
        if self.offline:
            raise la.AndroidError("offline","device offline")


class AndroidCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.worker = Worker(Path(tmp.name))
        self.device = la.Android(self.worker)
        self.store = Store(Path(tmp.name), key("operator"), now=lambda:12*3600000)
        self.store.manage(dict(action="switch",revision=0,feature="android",enabled=True))
        self.nodes=[node("tab_home","首页")]
        for shim in (patch.object(la,"tree",side_effect=lambda w:self.nodes),
                     patch.object(la,"get",return_value=dict(agentEnabled=True,agentTransport="desktop_loopback",
                                                             serial=self.worker.serial,adbServerPort=17111))):
            shim.start()
            self.addCleanup(shim.stop)

    def call(self, action="observe", **opts):
        uid = os.urandom(16).hex()
        self.store.begin(uid,"android",action,key("episode"),key("turn"))
        self.store.check(uid,True)
        lease=Lease(self.store,uid,dict(caller=os.getpid(),job=dict(action=action,**opts)),budget_check=lambda:None)
        return lease.run(self.device.handle)

    def test_opensky_maps_observed_controls_and_never_retargets_a_stale_grant(self):
        config=dict(enabled=True,status='ready',revision=5,capabilities=dict(opensky=True))
        original=self.worker.shell

        def device(*args,**kwargs):
            if args[:2]==('input','tap'):
                self.nodes[0]['selected']='true'
            return original(*args,**kwargs)

        self.worker.shell=device
        with patch('computer_sky.state',return_value=config), patch('computer_sky.sky',return_value={'points':[[0,129,131]]}) as mapped:
            view=self.call()
            self.assertEqual(view['opensky'],dict(available=1,observed=1))
            self.assertEqual(mapped.call_args.kwargs['target'],dict(size=(720,1280),boxes=(('button',20,70,220,120),)))
            self.assertEqual(self.worker.inputs,[])
            moved=self.call('select',expected=view['view'],item=0)
            self.assertEqual(moved['status'],'observed',moved.get('code'))
            self.assertEqual(self.worker.inputs,[('input','tap',129,131)])
            config['enabled']=False
            self.assertEqual(self.call('select',expected=moved['view'],item=0)['code'],'control_changed')
            self.assertEqual(self.worker.inputs,[('input','tap',129,131)])

    def test_opensky_ambiguous_or_unavailable_never_falls_back_to_an_unverified_tap(self):
        config=dict(enabled=True,status='ready',revision=5,capabilities=dict(opensky=True))
        with patch('computer_sky.state',return_value=config), patch('computer_sky.sky',return_value={'points':[]}) as mapped:
            view=self.call()
            self.assertNotIn('select',view['available'])
            self.assertEqual(view['items'],[])
            self.assertEqual(self.call('select',expected=view['view'],item=0)['code'],'ambiguous_control')
            mapped.return_value={'points':[[0,500,112]]}
            self.assertEqual(self.call()['code'],'opensky_unavailable')
            config['capabilities']={}
            self.assertEqual(self.call()['code'],'opensky_unavailable')
            self.assertEqual(self.worker.inputs,[])

    def test_agent_decides_to_scroll_up_or_down_on_current_surface(self):
        self.nodes[0]["scrollable"]="true"
        original=self.worker.shell
        def change(*args,**kwargs):
            if args[:2]==("input","swipe"):
                self.nodes[0]["selected"]="false" if self.nodes[0]["selected"]=="true" else "true"
            return original(*args,**kwargs)
        self.worker.shell=change
        view=self.call()
        self.assertIn("scroll",view["available"])
        self.assertIn("select",view["available"])
        self.assertNotIn("search",view["available"])
        self.assertNotIn("react",view["available"])
        for direction in ("up","down"):
            view=self.call("scroll",expected=view["view"],direction=direction)
            self.assertEqual(view["status"],"observed",view.get("code"))
            self.assertEqual(view["progress"][0]["direction"],direction)
            swipe=self.worker.inputs[-1]
            self.assertEqual(swipe[3]<swipe[5],direction=="up")
        refused=self.call("scroll",expected=view["view"],direction="left")
        self.assertEqual(refused["code"],"invalid_direction")
        self.assertEqual(len(self.worker.inputs),2)

    def test_discovery(self):
        self.assertEqual(set(self.call("apps")["apps"]),{APP,la.GAME,la.READER})
        self.assertEqual(la.home_package(self.worker),"app.lawnchair")
        self.assertEqual(self.call("open",app="com.tencent.mobileqq")["code"],"android_app_unavailable")
        self.assertEqual(self.call("open",app="org.example;touch")["code"],"android_app_unavailable")

    def test_game_move_rechecks_board_and_does_not_submit_invalid_or_stale_moves(self):
        def board(score, moves, cells):
            return [node("score", f"Score {score} Moves {moves}", app=la.GAME),
                    node("board", app=la.GAME, **{"content-desc": "2048 board", "bounds": "[0,200][720,920]"})] + [
                node("cell", app=la.GAME, **{"content-desc": str(n) if n else "Empty"}) for n in cells]
        self.worker.focus = la.GAME
        self.nodes = board(0, 0, [2, 2] + [0]*14)
        original = self.worker.shell

        def after_swipe(*args, **kwargs):
            if args[:2] == ("input", "swipe"):
                self.nodes = board(4, 1, [4] + [0]*14 + [2])
            return original(*args, **kwargs)

        with patch.object(self.worker, "adb", create=True, return_value=b"image"), \
                patch.object(la, "verify_png", return_value=(720,1280)), patch.object(la, "frame", return_value={}), \
                patch.object(self.worker, "shell", side_effect=after_swipe):
            game = self.call()
            self.assertIn("left", game["legal"])
            self.assertNotIn("up", game["legal"])
            blocked = self.call("move", expected=game["view"], direction="up")
            self.assertEqual(blocked.get("code"), "invalid_move")
            self.assertFalse(self.worker.inputs)
            played = self.call("move", expected=blocked["view"], direction="left")
            self.assertEqual(played["status"], "observed")
            self.assertEqual((played["score"], played["moves"]), (4, 1))
            self.assertEqual(played["progress"], [dict(direction="left", moves=1, score=4, highest=4)])
            self.assertEqual(self.call("move", expected=blocked["view"], direction="left")["code"], "stale_view")
            self.assertEqual(len(self.worker.inputs), 1)
            self.assertEqual(self.worker.inputs[0][:2], ("input", "swipe"))

    def test_unreadable_input_state_is_not_an_idle_device(self):
        for age, code in ((None, "android_input_unknown"), (10, "android_operator_active")):
            self.worker.age = age
            self.assertEqual(self.call("observe")["code"], code)
            self.assertEqual(self.call("open", app=APP)["code"], code)
        self.assertFalse(self.worker.inputs)
        with patch.object(self.worker, "shell", return_value="Input Dispatcher State:\n RecentQueue: length=0"):
            self.assertIsNone(la.last_touch(self.worker))

    def queued_device(self):
        queue = la.AndroidQueue(self.worker)
        self.addCleanup(queue.close)
        return queue

    def test_poll_reuses_reader_without_snapshot_or_held_writer(self):
        queue = self.queued_device()
        with patch.object(la, "configured", return_value=self.store), patch("life_executor.process_one", return_value=False) as run:
            queue.poll()
            reader = queue.reader
            self.assertIs(run.call_args.kwargs["reader"], reader)
            self.assertFalse(reader.in_transaction)
            for _ in range(4):
                queue.pulse = 0
                queue.poll()
                self.assertIs(queue.reader, reader)
                self.assertFalse(reader.in_transaction)
            with self.store.connect() as probe:
                self.assertEqual(probe.execute("SELECT COUNT(*) FROM worker").fetchone()[0], 1)
            writer = sqlite3.connect(self.store.path, timeout=.1)
            try:
                self.assertEqual(writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0], 0)
            finally:
                writer.close()
            queue.close()
            with self.assertRaises(sqlite3.ProgrammingError):
                reader.execute("SELECT 1")

    def test_ordinary_poll_rechecks_stop_and_discards_prior_view(self):
        queue = self.queued_device()
        with patch.object(la, "configured", return_value=self.store), patch("life_executor.process_one", return_value=False) as run:
            queue.poll()
            queue.device.view = "do not reuse"
            before = queue.reader
            run.reset_mock()
            state = self.store.manage(dict(action="stop", revision=1))
            queue.poll()
            self.assertIsNone(queue.reader)
            self.assertIsNone(queue.device.view)
            run.assert_not_called()
            with self.assertRaises(sqlite3.ProgrammingError):
                before.execute("SELECT 1")
            queue.poll()
            queue.poll()
            run.assert_not_called()
            self.store.manage(dict(action="switch", revision=state["revision"], feature="paused", enabled=False))
            queue.pulse = 0
            queue.poll()
            self.assertIsNotNone(queue.reader)
            self.assertIsNot(queue.reader, before)
            run.assert_called_once()

    def test_new_actor_cannot_reuse_grant_or_screen(self):
        queue = self.queued_device()
        other = Store(self.store.data, key("another"), now=self.store.now)
        with patch.object(la, "configured", side_effect=[self.store, other]), patch("life_executor.process_one", return_value=False) as run:
            queue.poll()
            queue.pulse = 0
            queue.device.view = "previous"
            queue.poll()
            self.assertIsNone(queue.device.view)
            self.assertIsNone(queue.reader)
            run.assert_called_once()

    def test_manual_priority_and_changed_mail_without_new_file_timestamp(self):
        queue = self.queued_device()
        with patch.object(la, "configured", return_value=self.store), patch("life_executor.process_one", return_value=False) as run:
            queue.poll()
            queue.poll()
            run.reset_mock()
            self.worker.cmd.parent.mkdir(exist_ok=True)
            self.worker.cmd.touch()
            self.store.begin(key("work"), "android", "observe", key("topic"), key("run"))
            queue.poll()
            run.assert_not_called()
            self.worker.cmd.unlink()
            queue.poll()
            run.assert_called_once()
            queue.poll()
            run.assert_called_once()

    def test_poll_failure_closes_handles_and_reopens_on_recovery(self):
        queue = self.queued_device()
        with patch.object(la, "configured", return_value=self.store), patch("life_executor.process_one", return_value=False):
            queue.poll()
            reader = queue.reader
            queue.device.view = "old"
            with patch.object(self.store, "check_sidecars", side_effect=LifeError("unsafe_storage")):
                with self.assertRaises(LifeError):
                    queue.poll()
            self.assertIsNone(queue.device.view)
            self.assertIsNone(queue.reader)
            with self.assertRaises(sqlite3.ProgrammingError):
                reader.execute("SELECT 1")
            queue.poll()
            self.assertIsNotNone(queue.reader)
            with patch.object(la, "ordinary", return_value=False):
                queue.poll()
            self.assertIsNone(queue.reader)

    def test_poll_sees_writes_during_an_open_read_transaction(self):
        queue = self.queued_device()
        with self.store.connect() as reader, patch.object(la, "configured", return_value=self.store), \
                patch("life_executor.process_one", return_value=False) as process:
            reader.execute("BEGIN")
            reader.execute("SELECT * FROM controls").fetchall()
            queue.poll()
            queue.poll()
            process.reset_mock()
            queue.poll()
            process.assert_not_called()
            self.store.begin(key("item"), "android", "observe", key("topic"), key("round"))
            queue.poll()
            process.assert_called_once()

    def test_user_takeover_disconnect_stale_change_no_replay(self):
        for prop, value, expected in (("offline",True,"offline"),("focus",la.GAME,"android_focus_changed"),
                                      ("boot","restarted","android_restarted"),("size","800x1200","android_size_changed"),
                                      ("age",10,"android_operator_active")):
            saved = getattr(self.worker,prop)
            view = self.call()["view"]
            self.device.measured_at -= 1
            setattr(self.worker,prop,value)
            self.assertEqual(self.call("select",expected=view,item=0)["code"],expected)
            setattr(self.worker,prop,saved)
            self.assertEqual(self.call("select",expected=view,item=0)["code"],"stale_view")
        view = self.call()["view"]
        self.nodes[0]["text"]="支付"
        self.assertEqual(self.call("select",expected=view,item=0)["code"],"view_changed")
        self.assertFalse(self.worker.inputs)

    def test_login_pauses_without_sensitive_frame(self):
        self.nodes = [node("password","",password="true")]
        first, second = self.call(), self.call()
        self.assertEqual(first["status"],"blocked")
        self.assertNotIn("file",first)
        self.assertEqual(first["request"],second["request"])
        self.assertEqual(len(self.store.snapshot()["requests"]),1)
        self.assertNotIn("password",json.dumps(self.store.snapshot()))
        self.assertFalse(self.worker.inputs)

    def test_search_recognition_and_chinese_roundtrip(self):
        for value in ("热茶杯", "字 母，数字 9！", "青色（浅）"):
            self.assertTrue(la.safe_query(value))
        for value in ("", "123456", "http://test", "xx.test", "验证码", "a\nb","a & b"):
            self.assertFalse(la.safe_query(value))
        def field(name, text=""):
            return node(name, text, focused="true", **{"class":"android.widget.EditText"})
        with self.assertRaises(LifeError):
            la.search_field([field("login")],APP)
        with self.assertRaises(LifeError):
            la.search_field([field("search"), field("search")],APP)
        calls = []
        def mumu(*args):
            calls.append(args)
            return json.dumps({"one":{"index":1,"adb_host_ip":"127.0.0.1","adb_port":16111,"is_android_started":True}})
        with patch.object(la.time,"sleep"):
            la.enter_query(self.worker, APP, lambda:None, "茶杯", call=mumu, initial=[field("search")],
                           read=lambda _: [field("search","茶杯")])
            self.assertEqual(calls[-1][-1],"茶杯")
            with self.assertRaisesRegex(LifeError,"android_input_unconfirmed"):
                la.enter_query(self.worker, APP, lambda:None, "茶杯", call=mumu, read=lambda _:[field("search")])
            with self.assertRaisesRegex(LifeError,"mumu_instance_changed"):
                la.enter_query(self.worker, APP, lambda:None, "茶杯", call=lambda *_:"{}",read=lambda _:[field("search")])

    def test_blocked_before_grant_and_no_repeat_after_unknown(self):
        self.nodes = [node("current_user_id","viewer"),node("post_id","post"),node("like_button","点赞")]
        def react():
            return self.call("react",expected=self.call()["view"],interaction="like",item=0)
        pending=react()
        self.assertEqual(pending["code"],"needs_interact")
        self.assertFalse(self.worker.inputs)
        self.store.manage(dict(revision=1,action="review",id=pending["request"]["id"],decision="allowed",grants=["like"]))
        with patch.object(la.time,"sleep"):
            self.assertEqual(react()["status"],"unknown")
            self.assertEqual(react()["code"],"interaction_already_attempted")
            self.nodes[0]["text"]="different"
            self.assertEqual(react()["status"],"blocked")
        self.assertEqual(len(self.worker.inputs),1)

    def test_safety_only_accepts_known_controls(self):
        self.nodes=[node("tab_home","付款"),node("confirm","首页"),node("unknown","关注")]
        result=self.call()
        self.assertEqual(result["items"],[])
        self.assertEqual(result["interactions"],[])
        self.assertEqual(self.call("select",expected=result["view"],item=0)["status"],"unavailable")
        self.assertFalse(self.worker.inputs)


if __name__=="__main__":
    unittest.main()
