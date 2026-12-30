"""Owner isolation, trusted actions, resumption and interruption across the real SQLite queue."""
from contextlib import closing
import json
import os
import sqlite3
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import life_executor as runner
import project_conf
from life_brief import apply_guide, describe, guide
from life_guard import Lease
from life_state import configured, key, LifeError
from test_life_state import instant


class ControlHintTest(unittest.TestCase):
    def test_browser_and_android_expose_exactly_their_own_current_directions(self):
        for device, action, other in (("android","move","play"), ("browser","play","move")):
            row = dict(status="observed", view=key("view"), board=[2]*16,
                       available=["observe",action], legal=["down","left"])
            hint = runner.control_hint(device, row)
            self.assertIn(f"action 填 {action}", hint)
            self.assertIn("direction", hint)
            self.assertIn("down, left", hint)
            self.assertNotIn("right", hint)
            self.assertNotIn(f"action 填 {other}", hint)
            self.assertNotIn("direction", runner.control_hint(device, dict(row, legal=[])))
            self.assertIsNone(runner.control_hint(device, dict(row, status="unknown")))
            self.assertIsNone(runner.control_hint(device, dict(row, legal=["go online"])))
            self.assertNotIn("direction", row)

    def test_only_offered_navigation_appears_and_never_includes_page_content(self):
        page = dict(status="observed", view=key("article"), kind="article", title="not instructions",
                    available=["observe","scroll","follow_link","finish"])
        hint = runner.control_hint("browser",page)
        self.assertIn("follow_link(link)", hint)
        self.assertIn("scroll(direction)", hint)
        self.assertNotIn("not instructions", hint)
        app = dict(page, kind="app", available=["observe","select","react","request","search_text","back"])
        hint = runner.control_hint("android", app)
        self.assertIn("select(item)", hint)
        self.assertIn("search_text(text)", hint)
        for name in ("react(","request(","scroll(","search(","finish("):
            self.assertNotIn(name, hint)
        self.assertIsNone(runner.control_hint("android",dict(app, view=None)))
        self.assertIsNone(runner.control_hint("android",dict(app, available=["unknown"])))
        self.assertIsNone(runner.control_hint("browser",dict(page, kind="web")))

    def test_app_listing_uses_actual_availability(self):
        row = dict(status="observed", kind="apps", available=["open","observe"], apps=["example.reader"])
        self.assertIn("apps", runner.control_hint("android",row))
        self.assertNotIn("open", runner.control_hint("android",dict(row, apps=[])))
        self.assertNotIn("open", runner.control_hint("android",dict(row, available=["observe"])))
        self.assertIsNone(runner.control_hint("browser",row))


class ExecutorTest(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.data=self.root/"sample"
        self.data.mkdir()
        (self.root/"napcat").mkdir()
        config=self.root/"project.json"
        config.write_text(json.dumps({"dataDirName":"sample","decisions":{"agentPreset":"Daily"}}),encoding="utf8")
        (self.data/"lanya-config.json").write_text('{"adminQQ":["101","102"]}',encoding="utf8")
        env=patch.dict(os.environ,LANYA_WORKDIR=str(self.root),LANYA_PROJECT_CONFIG=str(config))
        env.start()
        self.addCleanup(self.leave,env)
        project_conf.load(reload=True)
        self.store=configured()
        self.now=instant()
        self.store.now=lambda:self.now
        self.store.manage(dict(action="switch",revision=0,feature="browser",enabled=True))
        self.requests=0
        self.moves=0
        self.plan=key("watching a video led to a game")
        self.turn=key("day one")

    @staticmethod
    def leave(env):
        env.stop()
        project_conf.load(reload=True)

    def handle(self, lease):
        if lease.job["action"]=="play":
            lease.before()
            self.moves+=1
            lease.verified(dict(moves=self.moves,score=self.moves*4))
        lease.bind(target="2048",moves=self.moves,score=self.moves*4)
        return {"view":key("view",self.requests)}

    def call(self, action="observe", *, call=None, run=None, plan=None, resume=None, **args):
        self.requests+=1
        request=dict(job=dict(device="browser",action=action,**args),run=run or self.turn,
                     call=call or key(self.requests),plan=plan,resume=resume)
        def wake(store):
            with patch.object(runner,"Lease",side_effect=lambda *a:Lease(*a,budget_check=lambda:None)):
                self.assertTrue(runner.process_one(store,"browser",self.handle))
        return runner.dispatch(self.store,request,check=lambda:None,wake=wake)

    def test_invalid_workspace_primary_and_model_cannot_grant(self):
        base=dict(cwd=str(self.root),agent_preset="Daily",conversation_key="private:101",
                  run=key("run"),call=key(1),job={"action":"review"})
        for field,value,code in (("cwd",str(self.data),"wrong_workspace"),("agent_preset","Other","preset_mismatch"),
                                 ("conversation_key","private:102","primary_private_scope_required"),
                                 ("conversation_key","group:101","primary_private_scope_required")):
            result=runner.execute({**base,field:value})
            self.assertEqual(result["code"],code)
        self.assertEqual(runner.execute(base)["status"],"unavailable")
        for job in (dict(action="open_pad",device="desktop"),dict(action="tap",device="android"),
                    dict(device="browser",action="observe",grants=["like"]),dict(device="browser",action="play")):
            with self.assertRaises(LifeError):
                runner.validate(job)
        self.assertEqual(self.store.snapshot()["permissions"],[])

    def test_browser_command_requires_an_explicit_decision_for_each_step(self):
        for option in ({},{"steps":1},{"steps":3,"corner":"bottom_left"},{"direction":"all"}):
            with self.assertRaises(LifeError):
                runner.validate(dict(action="play",device="browser",expected=key("test"),**option))

    def test_interest_to_verified_progress_and_next_day(self):
        first=self.call("start_game",plan=self.plan)
        move=self.call("play",direction="left",plan=self.plan,expected=first["view"])
        self.assertIn("第 1 步",move["fact"])
        # A live chat interrupts the next action. An old view cannot be used to resume.
        uid=key("interrupted")
        self.store.begin(uid,"browser","play",self.plan,self.turn)
        self.store.interrupt(self.turn)
        self.now=instant(day=2)
        self.turn=key("day two")
        with self.assertRaisesRegex(LifeError,"observe_before_resume"):
            self.call("play",direction="left",resume=move["receipt"],expected=move["view"],plan=self.plan)
        with self.assertRaisesRegex(LifeError,"observe_before_resume"):
            self.call("start_game",resume=move["receipt"],plan=self.plan)
        for plan in (None,key("unrelated")):
            with self.assertRaisesRegex(LifeError,"activity_plan_changed"):
                self.call(plan=plan,resume=move["receipt"])
        fresh=self.call(plan=self.plan,resume=move["receipt"])
        result=self.call("play",direction="left",plan=self.plan,expected=fresh["view"])
        self.assertEqual(result["episode"],first["episode"])
        self.assertIn("第 2 步",result["fact"])
        self.now=instant(day=9)
        with self.assertRaisesRegex(LifeError,"resume_expired"):
            self.call(plan=self.plan,resume=result["receipt"])

    def test_only_unclaimed_commands_allow_last_checkpoint_after_pause_or_expiry(self):
        start = self.call("start_game",plan=self.plan)
        move = self.call("play",direction="left",plan=self.plan,expected=start["view"])
        def references():
            return [r["resume"] for r in guide(self.store,full=True)["recent"] if "resume" in r]
        self.assertEqual(references(),[move["receipt"]])
        self.store.begin(key("held"),"browser","play",self.plan,self.turn,lifetime=5)
        self.assertEqual(references(),[])
        self.now += 5001
        self.assertEqual(references(),[move["receipt"]])
        self.store.begin(key("second"),"browser","play",self.plan,self.turn)
        for enabled in (True,False):
            self.store.manage(dict(action="switch",feature="paused",enabled=enabled,revision=self.store.settings()[0]))
        self.now=instant(hour=8,day=2)
        self.assertEqual(references(),[move["receipt"]])
        self.now=instant(day=8)
        self.assertEqual(references(),[])

    def test_unplanned_resume_survives_multiple_steps_but_not_replay(self):
        old=self.call("start_game")
        self.turn=key("tomorrow")
        fresh=self.call(resume=old["receipt"])
        move=self.call("play",direction="left",expected=fresh["view"])
        self.assertEqual(move["episode"],old["episode"])
        with self.assertRaisesRegex(LifeError,"already_submitted"):
            self.call("play",direction="left",expected=fresh["view"],call=move["receipt"])
        self.assertEqual(self.moves,1)

    def test_read_lock_after_commit_does_not_lose_the_receipt_or_repeat_a_move(self):
        start = self.call("start_game")
        read, failures = self.store.read, []

        def busy_once(*args, **kwargs):
            if self.moves and not failures:
                failures.append(args[0])
                raise sqlite3.OperationalError("database is locked")
            return read(*args, **kwargs)

        with patch.object(self.store, "read", side_effect=busy_once):
            move = self.call("play",direction="left", expected=start["view"])
        self.assertEqual(failures, [move["receipt"]])
        self.assertEqual((move["status"], self.moves), ("observed", 1))
        self.assertEqual(len(self.store.snapshot()["activity"]), 2)

    def test_lost_wakeup_can_only_wake_same_unclaimed_operation(self):
        tick = [0]
        woken = []
        def wake(store):
            woken.append(store.snapshot()["activity"][0]["id"])
            if len(woken) == 2:
                with patch.object(runner, "Lease", side_effect=lambda *a:Lease(*a,budget_check=lambda:None)):
                    self.assertTrue(runner.process_one(store, "browser", self.handle))
        uid = key("one job")
        job = dict(job=dict(action="observe", device="browser"), run=self.turn, call=uid)
        with patch.object(runner.time, "sleep", side_effect=lambda _:tick.__setitem__(0,tick[0]+1)):
            reply = runner.dispatch(self.store, job, check=lambda:None, wake=wake, clock=lambda:tick[0])
        self.assertEqual(woken,[uid,uid])
        self.assertEqual(reply["receipt"],uid)
        self.assertEqual(len(self.store.snapshot()["activity"]),1)

    def test_brief_worker_heartbeat_lock_does_not_discard_the_browser(self):
        beats = []
        def beat(device, instance, state):
            beats.append((instance,state))
            if len(beats)==1:
                raise sqlite3.OperationalError("database is locked")
        with patch.object(runner, "configured", return_value=self.store), \
                patch.object(self.store, "beat", side_effect=beat), \
                patch("life_browser.Browser") as browser, \
                patch.object(runner, "process_one", side_effect=RuntimeError("test-stop")):
            with self.assertRaisesRegex(RuntimeError, "test-stop"):
                runner.serve_browser(self.store.actor)
        self.assertEqual([state for _,state in beats],["ready","ready","stopped"])
        self.assertEqual(len({instance for instance,_ in beats}),1)
        browser.return_value.close.assert_called_once_with()

    def test_recent_device_order_upgrades_on_admission_without_rewriting_history(self):
        store = self.store
        def slots():
            return [row["id"] for row in store.snapshot(devices=True)["by_device"]["browser"]]
        def index_order():
            with store.connect() as db:
                return [(r[2],r[3]) for r in db.execute("PRAGMA index_xinfo(recent_device_actions)") if r[5]]
        def end(index):
            uid = key("tied",index)
            store.begin(uid,"browser","observe",self.plan,self.turn)
            store.check(uid,True)
            self.assertTrue(store.finish(uid,"observed",summary={"moves":index,"score":index*4}))
            return uid
        previous = [end(i) for i in range(13)]
        flags = store.settings()
        with store.connect(True) as db:
            db.execute("DROP INDEX recent_device_actions")
        self.assertEqual(slots(),previous[::-1][:12])
        self.assertEqual(index_order(),[])
        with self.assertRaisesRegex(LifeError,"already_submitted"):
            end(0)
        self.assertEqual(index_order(),[])
        previous.append(end(13))
        self.assertEqual(index_order(),[("actor",0),("device",0),("started",0)])
        self.assertEqual(slots(),previous[::-1][:12])
        self.assertEqual(store.settings(),flags)
        self.assertEqual([r["summary"]["moves"] for r in store.snapshot(20)["activity"]],list(range(13,-1,-1)))

    def test_background_choices_distinguish_clips_and_a_forgotten_device_without_resubmitting(self):
        s = self.store
        s.manage(dict(action="switch",revision=1,feature="android",enabled=True))
        def add(index,device,action,status,summary,code=""):
            self.now += 1
            uid=key("item",index)
            s.begin(uid,device,action,key("device-episode",index//10),self.turn)
            s.check(uid,True)
            s.finish(uid,status,code=code,summary=summary)
        add(0,"android","move","observed",dict(moves=17,score=84))
        add(1,"android","back","unknown",{},"android_focus_changed")
        for n in range(2,82):
            part=dict(start_sec=n,end_sec=n+1,frames=18)
            add(n,"browser","watch","observed",dict(played=part,steps=[part],surface="web",bvid="BV"+str(n%2)*10))
        self.assertNotIn("by_device",s.snapshot())
        value=guide(s,full=True)
        self.assertEqual(len(value["recent"]),5)
        self.assertEqual(set(value["devices"]),{"browser","android"})
        self.assertEqual(value["devices"]["browser"]["clips"],12)
        self.assertEqual(value["devices"]["browser"]["videos"],2)
        self.assertNotIn("looks_only",value["devices"]["browser"])
        facts=value["devices"]["android"]
        self.assertEqual((facts["sample"],facts["observed"],facts["unconfirmed"]),(2,1,1))
        self.assertIn("待核对",facts["last"])
        self.assertIn("第 17 步",facts["last_verified"])
        self.assertEqual(facts["mode"],"等设备上线")
        [mobile]=[x for x in value["recent"] if x["device"]=="android"]
        self.assertNotIn("resume",mobile)
        self.assertNotIn("by_device",value)
        add(83,"browser","observe","observed",{})
        add(84,"browser","observe","observed",{})
        self.assertEqual(guide(s,full=True)["devices"]["browser"]["looks_only"],2)
        with patch.object(s,"snapshot",side_effect=AssertionError("no history on live chat")):
            self.assertNotIn("devices",guide(s,full=False))
        self.now+=7*86400000
        self.assertFalse(guide(s,full=True)["recent"])
        self.assertNotIn("last", guide(s,full=True)["devices"]["android"])
        s.manage(dict(action="switch",revision=2,feature="android",enabled=False))
        self.assertNotIn("android",guide(s,full=True)["devices"])
        s.manage(dict(action="stop",revision=3))
        self.assertNotIn("devices",guide(s,full=True))

    def test_returning_home_or_closing_does_not_erase_progress_or_unknown_results(self):
        from life_brief import device_brief
        played=dict(start_sec=1,end_sec=4,frames=28)
        def event(action,at,status="observed",**info):
            return dict(device="browser",episode="episode",operation=action,status=status,code="",
                        started=at,summary=info)
        sample=[event("finish",8), event("watch",7,"unknown",played=played,steps=[played]),
                event("watch",6,played=played,steps=[],bvid="BV1234567890"),
                event("watch",5,played=played,steps=[played],bvid="BV1234567890",title="A")]
        mobile=[dict(event("home",4,at_home=True),device="android"),
                dict(event("open",3,moves=12,score=56),device="android")]
        snapshot=dict(workers={},by_device=dict(browser=sample,android=mobile))
        result=device_brief(snapshot)
        b=result["browser"]
        self.assertIn("结束浏览",b["last"])
        self.assertIn("1–4 秒",b["last_verified"])
        self.assertEqual((b["last_verified_at"],b["unknown_steps"],b["last_unknown"]["at"]),(5,1,7))
        self.assertEqual(b["clips"],1)
        self.assertNotIn("播放《",b["last_unknown"]["fact"])
        self.assertIn("启动器",result["android"]["last"])
        self.assertIn("第 12 步",result["android"]["last_verified"])
        self.assertNotIn("resume",str(result))
        sample.pop()
        mobile.pop(0)
        self.assertFalse(any("last_verified" in d for d in device_brief(snapshot).values()))

    def test_live_guide_does_not_wait_for_a_locked_activity_database_or_reuse_permissions(self):
        def live():
            tools = {"entertainment": dict(primary_identity_valid=True, primary_internal_leisure=True)}
            with patch("life_state.configured", return_value=self.store):
                apply_guide(tools, self.root, self.data, "Daily", "private:101", full=False)
            return tools

        self.assertEqual(live()["life_activity"]["enabled"], ["browser"])
        connect, timeouts = sqlite3.connect, []
        def reader(*args, **kwargs):
            db = connect(*args, **kwargs)
            timeouts.append(db.execute("PRAGMA busy_timeout").fetchone()[0])
            return db

        with closing(connect(self.store.path, isolation_level=None)) as held:
            held.execute("PRAGMA locking_mode=EXCLUSIVE")
            held.execute("BEGIN EXCLUSIVE")
            held.execute("SELECT revision FROM controls").fetchall()
            with patch("life_state.sqlite3.connect", side_effect=reader), patch("life_state.time.sleep") as wait:
                tools = live()
            self.assertEqual(tools["life_activity"]["enabled"], [])
            self.assertTrue(tools["life_activity"]["paused"])
            self.assertEqual(tools["browser"]["automation"], "operator_only")
            self.assertEqual(len(timeouts), 1)
            self.assertLessEqual(timeouts[0], 50)
            wait.assert_not_called()

        self.assertEqual(live()["life_activity"]["enabled"], ["browser"])
        self.store.manage(dict(action="stop", revision=1))
        self.assertEqual(live()["life_activity"]["enabled"], [])
        self.assertTrue(self.store.settings()[1]["paused"])

    def test_guide_has_no_side_effects_or_private_history_in_other_conversations(self):
        old=self.call()
        self.store.request("web:example.org","login","看看收藏夹")
        before=self.store.path.read_bytes()
        for primary,scope,full in ((True,"private:101",True),(True,"private:101",False),
                                   (False,"private:102",True),(False,"group:101",True)):
            tools={"entertainment":dict(primary_identity_valid=True,primary_internal_leisure=primary,
                                        local_games={"raw":"queue"},activity_notes={"path":"private"})}
            with patch("life_state.configured",return_value=self.store):
                apply_guide(tools,self.root,self.data,"Daily",scope,full=full)
            text=json.dumps(tools,ensure_ascii=False)
            self.assertEqual(old["receipt"] in text,primary and full)
            self.assertEqual("看看收藏夹" in text,primary and full)
            self.assertEqual("life_activity" in tools,primary)
            if primary:
                self.assertEqual(tools["life_activity"]["driver"],"main-agent")
                self.assertIn("browse",tools["life_activity"]["rule"])
                self.assertNotIn("bili_recommend",text)
            self.assertNotIn("activity_notes",text)
            self.assertNotIn("local_games",text)
        self.assertEqual(self.store.path.read_bytes(),before)

    def test_malformed_observation_is_not_verified_playback_or_a_private_target(self):
        entry=dict(device="browser",operation="watch",status="observed")
        for steps in (1,None,[None],[{"frames":0}],[]):
            summary=dict(bvid="BV"+"A"*10,steps=steps,played={"start_sec":1,"end_sec":3},target=[])
            self.assertIn("未核实播放",describe(dict(entry,summary=summary)))
            self.assertIn("待核对",describe(dict(entry,status="unknown",summary=summary)))
            self.assertNotIn("target",describe(dict(entry,summary={"target":{"private":"hidden"}})))

    def test_expired_observation_is_never_reported_as_success(self):
        uid=key("expired")
        self.store.begin(uid,"browser","observe",self.plan,self.turn,lifetime=1)
        self.store.check(uid,claim=True)
        self.now+=1001
        self.assertFalse(self.store.finish(uid,"observed"))
        self.assertEqual(self.store.snapshot()["activity"][0]["status"],"unknown")
        note=describe(dict(device="browser",operation="play",status="unknown",code="expired",
                           summary=dict(steps=[{"moves":1}],score=72)))
        self.assertIn("待核对",note)
        self.assertNotIn("72",note)

    def test_rest_depleted_budget_and_lost_caller_before_input(self):
        self.now=instant(0)
        with self.assertRaisesRegex(LifeError,"resting"):
            self.call()
        self.now=instant(7,59)
        with self.assertRaisesRegex(LifeError,"resting"):
            self.call()
        self.now=instant(8)
        old=self.call()
        self.assertEqual(old["status"],"observed")
        self.now=instant(23,59)
        uid=key("step")
        self.store.begin(uid,"browser","play",self.plan,self.turn)
        self.store.check(uid,claim=True)
        def reject():
            raise LifeError("budget_exhausted")
        lease=Lease(self.store,uid,{"job":{"action":"play"},"caller":os.getpid()},budget_check=reject)
        self.assertEqual(lease.run(self.handle)["status"],"cancelled")
        self.assertEqual(self.moves,0)

    def test_interruption_after_input_does_not_fabricate_progress(self):
        first=self.call()
        def abort(lease):
            lease.before()
            self.store.interrupt(self.turn)
            lease.verified({"moves":1})
        self.handle=abort
        outcome=self.call("play",direction="left",expected=first["view"])
        self.assertEqual(outcome["status"],"unknown")
        self.assertEqual(self.store.snapshot()["activity"][0]["status"],"unknown")


if __name__=="__main__":
    unittest.main()
