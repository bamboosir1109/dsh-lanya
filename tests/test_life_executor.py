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
