"""Synthetic operator runs. No account, WSL, COM or visible foreground is needed."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import computer_bench as bench
import computer_controls as calc
import computer_probes as probes
import computer_runtime as kit
import computer_sky as sky
import computer_tasks as tasks
import computer_window as window
import persona_bridge as bridge
from life_state import LifeError, Store


class Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name).resolve(), "d"*32)
        self.base = kit.folder(self.store, create=True)
        self.value = dict(version=kit.VERSION, actor=self.store.actor, enabled=True,
                          revision=1, status="ready", progress=100)
        kit.save(self.base/"state.json", self.value)

    def first(self):
        return bench.visible(self.store,1)["runs"][0]

    def action(self, verb="", **kwargs):
        rows = bench.visible(self.store,1)["runs"]
        return dict(action="computer_bench"+verb, revision=1, previous=rows[0]["id"] if rows else "", **kwargs)

    def start(self, tests=None, rounds=1):
        body = self.action(tests=tests or ["map"], goal=2500, rounds=rounds)
        with patch.object(bench.threading,"Thread") as worker:
            bench.control(self.store,body)
            worker.return_value.start.assert_called_once()
        return self.first()

    def test_empty_and_read_only(self):
        self.assertEqual([],bench.visible(self.store,1)["runs"])
        self.assertFalse((self.base/bench.KEY).exists())
        with self.assertRaisesRegex(LifeError,"invalid_computer_action"):
            tasks.dispatch(self.store,dict(args=dict(action="computer_bench")))
        self.assertNotIn("checks",tasks.active_state(self.store))
        with self.assertRaises(LifeError):
            bench.control(self.store,self.action("_share"))

    def test_only_bounded_known_operator_options(self):
        b=self.action(tests=["map"],goal=2000,rounds=1)
        for change in (dict(app="word"),dict(tests=[]),dict(tests=["map","map"]),dict(tests=["shell"]),
                       dict(tests=[{}]),dict(rounds=True),dict(rounds=6),dict(goal=0),dict(goal=60001),
                       dict(goal=100.5),dict(revision=True),dict(previous=None),dict(action="computer_bench_foo"),
                       dict(revision=2),dict(previous="wrong"),dict(raw="unsafe")):
            with self.subTest(change=change), self.assertRaises(LifeError):
                bench.control(self.store,b|change)
        self.assertFalse((self.base/bench.KEY).exists())
        with patch.object(sky,"handoff",return_value={"status":"selecting"}),self.assertRaisesRegex(LifeError,"window_in_use"):
            bench.control(self.store,b)
        with kit.locked(self.base,"task"),self.assertRaisesRegex(LifeError,"computer_busy"):
            bench.control(self.store,b)
        self.assertEqual([],bench.visible(self.store,1)["runs"])

    def test_revision_and_stop_apply_to_running_step(self):
        for change in ["revision","stop","late"]:
            with self.subTest(change=change):
                row=self.start(["map","browser"],2)
                called=[]
                def run(store,name,check,grant,index):
                    called.append(name)
                    if change=="stop":
                        bench.control(store,self.action("_stop"))
                    if change=="revision":
                        kit.save(self.base/"state.json",self.value|dict(revision=2))
                    if change=="late":
                        record = self.first()
                        record.update(at=record["at"]-160000,updated=record["at"]-160000)
                        bench._persist(self.base,[record])
                    check()
                    return []
                bench.worker(self.store,row,execute=run)
                self.assertEqual(["map"],called)
                self.assertEqual(self.first()["status"],"stopped")
                kit.save(self.base/"state.json",self.value)

    def test_other_panel_cannot_start_twice_or_stop_another_run(self):
        row=self.start()
        for body,error in [(self.action(tests=["map"],rounds=1,goal=2000),"computer_busy"),
                           (self.action("_share"),"computer_busy"),
                           (self.action("_stop")|dict(previous=""),"stale_test")]:
            with self.assertRaisesRegex(LifeError,error):
                bench.control(self.store,body)
        bench.worker(self.store,row,execute=lambda *_:[])
        new=self.start()
        with self.assertRaisesRegex(LifeError,"stale_test"):
            bench._record(self.base,row["id"],finish="interrupted")
        self.assertEqual(new,self.first())

    def test_ordinary_jobs_remain_available_during_noninteractive_tests(self):
        row=self.start(["word"])
        started,release=threading.Event(),threading.Event()
        def run(*args):
            started.set()
            if not release.wait(4): raise AssertionError()
            return []
        worker=threading.Thread(target=bench.worker,args=(self.store,row),kwargs=dict(execute=run))
        worker.start()
        try:
            self.assertTrue(started.wait(2))
            with kit.locked(self.base,"task"),kit.locked(self.base,"foreground"):
                self.assertEqual("running",self.first()["status"])
                bench.control(self.store,self.action("_stop"))
        finally:
            release.set()
            worker.join(4)
        self.assertEqual("stopped",self.first()["status"])
        self.assertFalse(worker.is_alive())

    def test_calculator_failure_blocks_repetition_and_remaining_actions(self):
        row=self.start(["map","calculator"],4)
        run=Mock(side_effect=LifeError("press_unconfirmed_no_retry"))
        waits=Mock()
        bench.worker(self.store,row,execute=run,pause=waits)
        self.assertEqual(waits.call_count,30)
        run.assert_called_once()
        self.assertEqual(self.first()["status"],"interrupted")
        self.assertEqual(self.first()["samples"][0]["code"],"press_unconfirmed_no_retry")
        with self.assertRaisesRegex(LifeError,"test_not_finished"):
            bench.summary(self.first())

    def test_expired_countdown_or_other_window_cannot_take_desktop(self):
        row=self.start(["calculator"])
        run=Mock()
        with patch.object(bench,"stamp",return_value=row["at"]+13000):
            bench.worker(self.store,row,execute=run,pause=lambda _:None)
        run.assert_not_called()
        self.assertEqual("interrupted",self.first()["status"])
        row=self.start(["calculator"])
        with kit.locked(self.base,"foreground"):
            bench.worker(self.store,row,execute=run,pause=lambda _:None)
        run.assert_not_called()
        self.assertEqual("computer_busy",self.first()["samples"][0]["code"])

    def test_totals_never_turn_failure_into_zero_latency(self):
        row=self.start(["persona","map"],3)
        def run(store,name,check,grant,index):
            if name=="persona":raise LifeError("persona_offline")
            if index==2:raise ValueError("sensitive")
            return []
        bench.worker(self.store,row,execute=run)
        row=self.first()
        self.assertEqual("partial",row["status"])
        self.assertNotIn("sensitive",json.dumps(row))
        row["samples"][0].update(ms=110,label="private")
        row["samples"][1].update(ms=115)
        row["samples"][2]["ms"]=9500
        row["note"]="private"
        public=bench.summary(row)
        self.assertEqual(public["tests"],[
            dict(id="map",ok=2,failed=1,median=113,p95=115,worst=115),
            dict(id="persona",ok=0,failed=3,median=0,p95=0,worst=0)])
        for forbidden in ("private",row["id"],"persona_offline","9500","revision","steps"):
            self.assertNotIn(forbidden,json.dumps(public))
        for change in [dict(status="complete"),dict(tests=["map"]),dict(samples=row["samples"][:1])]:
            with self.assertRaises(LifeError):bench.project(row|change)

    def test_history_bounded_and_only_manual_share(self):
        with patch.object(bridge,"exchange") as send:
            for _ in range(7):
                bench.worker(self.store,self.start(),execute=lambda *_:[])
            rows=bench.visible(self.store,1)["runs"]
            self.assertEqual(len(rows),5)
            send.assert_not_called()
            req=self.action("_share")
            send.side_effect=LifeError("publication_unknown")
            with self.assertRaisesRegex(LifeError,"publication_unknown"):
                bench.control(self.store,req)
            self.assertEqual(self.first()["shared"],"unknown")
            send.side_effect=None
            send.return_value=True
            bench.control(self.store,req)
            self.assertEqual(self.first()["shared"],"listed")
            self.assertEqual(send.call_args_list[0],send.call_args_list[1])
            with self.assertRaisesRegex(LifeError,"stale_test"):
                bench.control(self.store,req)
            self.assertEqual(send.call_count,2)

    def test_file_probe_uses_its_own_temporary_directory_only(self):
        check=Mock()
        probes.documents(self.store,"files",check)
        self.assertFalse(list(self.base.glob("probe-*")))
        existing=kit.mkdir(self.base/"probe-existing")
        file=existing/"report.docx"
        file.write_bytes(b"original")
        with patch.object(probes.secrets,"token_hex",return_value="existing"),self.assertRaises(FileExistsError):
            probes.documents(self.store,"files",check)
        self.assertEqual(file.read_bytes(),b"original")
        with patch("computer_office.verify",side_effect=LifeError("computer_stopped")),self.assertRaises(LifeError):
            probes.documents(self.store,"excel",check)
        self.assertEqual(list(self.base.glob("probe-*")),[existing])

    def test_workflow_confirms_each_stage_and_never_shares_stage_data(self):
        row=self.start(["workflow"])
        def successful(store,name,check,grant,index):
            old=self.first()
            old.update(at=old["at"]-20000,updated=old["at"]-20000)
            bench._persist(self.base,[old])
            check()
            self.assertGreater(self.first()["updated"],old["updated"])
            return [120,215,350]
        bench.worker(self.store,row,execute=successful)
        done=self.first()
        self.assertEqual(done["status"],"complete")
        self.assertEqual(done["samples"][0]["steps"],[120,215,350])
        self.assertNotIn("steps",json.dumps(bench.summary(done)))
        for steps in ([],[1,2],[1,2,3,4],[1,2,True]):
            with self.assertRaises(LifeError):
                bench.project(done|dict(samples=[done["samples"][0]|dict(steps=steps)]))
        self.assertFalse(tasks.active_state(self.store)["recent"])

    def test_workflow_never_creates_word_on_failed_cross_check(self):
        call=Mock()
        with patch("computer_office.verify",return_value=dict(rows=5,columns=2,
                   fit=dict(n=4,slope=3,intercept=2))) as office, patch("computer_lab.run",
                   return_value=(dict(ok=True,result=dict(count=4,slope=0,intercept=2,predicted=17)),
                                 [b"unused"])) as lab:
            with self.assertRaisesRegex(LifeError,"result_mismatch"):
                probes.documents(self.store,"workflow",call)
            self.assertEqual(office.call_count,1)
            self.assertEqual(office.call_args.args[2],"excel")
            table=lab.call_args.args[2][0]
            self.assertEqual(table["text"].splitlines(),["x,y","1,5","2,8","3,11","4,14"])
            self.assertFalse(list(self.base.glob("probe-*")))

    def test_no_task_duration_fabricated_or_leaked(self):
        self.assertEqual(tasks.timing({}),{})
        for v in [True,-1,86400000,"test"]:
            self.assertEqual(tasks.timing(dict(elapsed_ms=v)),{})
        with patch.object(tasks.time,"perf_counter",return_value=12.2):
            tasks.note(self.store,"a"*32,"b"*32,"report","done",started=11.0)
        item=tasks.active_state(self.store)["recent"][0]
        self.assertEqual(1200,item["elapsed_ms"])
        self.assertEqual(1200,item["results"][0]["elapsed_ms"])

    def test_pure_geometry_reuse_is_scoped_fresh_and_immutable(self):
        sky._GEOMETRY.clear()
        self.addCleanup(sky._GEOMETRY.clear)
        guard=Mock()
        target={"size":[800,600],"boxes":[["link",10,5,20,10]]}
        with patch.object(sky,"node",return_value="node"),patch.object(sky,"checked") as pins, \
             patch.object(sky,"process",return_value={"points":[[0,20,10]]}) as worker:
            def get(binding=("one",1)):
                return sky.sky(self.base,"map",guard,map_binding=binding,target=target)
            first=get()
            first["points"].clear()
            self.assertEqual(get(),{"points":[[0,20,10]]})
            worker.assert_called_once()
            self.assertEqual(pins.call_count,6)
            get(("two",1));get(("one",2))
            self.assertEqual(worker.call_count,3)
            target["size"]=[800,601]
            get()
            self.assertEqual(worker.call_count,4)
            for i in range(20):get(("one",i+3))
            self.assertLessEqual(len(sky._GEOMETRY),16)
            guard.side_effect=LifeError("computer_stopped")
            with self.assertRaisesRegex(LifeError,"computer_stopped"):get(("one",22))
            pins.side_effect=LifeError("content_changed")
            with self.assertRaisesRegex(LifeError,"content_changed"):get(("one",22))

    def test_persona_connection_is_fixed_and_checks_exact_ack(self):
        fake_os=NS(name="nt",environ={"SystemRoot":str(self.base),"TEST_SECRET":"not for WSL"},)
        exe=kit.mkdir(self.base/"System32")/"wsl.exe"
        exe.write_bytes(b"test")
        with patch.object(bridge,"os",fake_os),patch.object(bridge.subprocess,"CREATE_NO_WINDOW",1,create=True):
            run=Mock(return_value=NS(returncode=0,stdout=b'{"online":true}'))
            self.assertTrue(bridge.exchange(runner=run))
            args,kwargs=run.call_args
            self.assertEqual(args[0],[str(exe),"--distribution","Lanya-Persona","--user","lanya","--cd","/",
                "--exec","/usr/local/bin/node",bridge.VIEWER,"status"])
            self.assertEqual(kwargs["input"],b"")
            self.assertFalse(kwargs["shell"])
            self.assertNotIn("TEST_SECRET",kwargs["env"])
            row=self.start()
            bench.worker(self.store,row,execute=lambda *_:[])
            summary=bench.summary(self.first())
            ack=dict(online=True,listed=True,at=summary["at"])
            for bad in [ack|dict(at=0),ack|dict(listed=1),ack|dict(online=1),ack|dict(debug=True),{}]:
                run.return_value.stdout=json.dumps(bad).encode()
                with self.assertRaisesRegex(LifeError,"publication_unknown"):
                    bridge.exchange(summary,runner=run)
            run.return_value.stdout=json.dumps(ack).encode()
            self.assertTrue(bridge.exchange(summary,runner=run))
            self.assertEqual(json.loads(run.call_args.kwargs["input"]),summary)
            self.assertEqual(run.call_args.args[0][-1],"publish")
            run.side_effect=subprocess.TimeoutExpired("wsl",8)
            with self.assertRaisesRegex(LifeError,"persona_offline"):
                bridge.exchange(runner=run)

    def test_snapshot_requires_review_and_shares_only_counters(self):
        peer = [0]
        payloads = []
        def call(command, data=None):
            if command == "inspect":
                return peer[0]
            self.assertEqual(command, "work")
            self.assertEqual(data["previous"], peer[0])
            payloads.append(data)
            peer[0] = (data["activity"] or {"at":0})["at"]
            return peer[0]
        def request(action="probe", **extra):
            return bridge.control(self.store, dict(action="computer_persona_"+action, revision=1, **extra))
        rows = [dict(status=s, elapsed_ms=ms, actor="PRIVATE", text="SECRET", path="file")
                for s, ms in [("done",500),("error",True),("partial",50),("running",None)]]
        with patch.object(bridge,"_call",side_effect=call), patch.object(tasks,"active_state",return_value={"recent":rows}):
            first = request()
            self.assertEqual(first["stats"],dict(done=1,active=1,failed=1,other=1,timed=2,median=275,worst=500))
            self.assertEqual(payloads, [])
            with self.assertRaises(LifeError):
                request("share",preview=first["preview"],previous=0,text="test")
            rows[0]["elapsed_ms"] += 2
            with self.assertRaisesRegex(LifeError,"persona_changed"):
                request("share",preview=first["preview"],previous=0)
            self.assertEqual(payloads, [])
            fresh = request()
            receipt = request("share",preview=fresh["preview"],previous=0)
            self.assertEqual(payloads,[dict(previous=0,activity=dict(v=1,at=receipt["previous"],**fresh["stats"]))])
            self.assertNotIn("PRIVATE",json.dumps(receipt))
            with self.assertRaisesRegex(LifeError,"persona_changed"):
                request("remove",previous=0)
            peer[0] += 1
            self.assertFalse(request()["available"])
            with self.assertRaisesRegex(LifeError,"persona_changed"):
                request("remove",previous=peer[0])
            peer[0] -= 1
            self.assertEqual(request("remove",previous=receipt["previous"])["previous"],0)
            self.assertIsNone(payloads[-1]["activity"])

    def test_owner_status_contains_only_local_measurements_and_never_launches_persona(self):
        row=self.start(["files","persona"])
        bench.worker(self.store,row,execute=lambda *_:[])
        status=lambda:tasks.dispatch(self.store,{"args":{"action":"status"}})
        with patch.object(bridge,"_call",side_effect=LifeError("persona_offline")) as probe:
            data=status()
            probe.assert_not_called()
            self.assertEqual(data["last_validation"]["passed"],2)
            self.assertTrue(data["last_persona_test"]["historical"])
            self.assertTrue(data["last_persona_test"]["passed"])
            self.assertNotIn(row["id"],json.dumps(data))
            with self.assertRaisesRegex(LifeError,"persona_offline"):
                bridge.control(self.store, dict(action="computer_persona_probe", revision=1))
            self.assertFalse(status()["last_persona_test"]["passed"])
            probe.assert_called_once_with("inspect")
            kit.save(self.base/"state.json",self.value|dict(revision=2))
            self.assertNotIn("last_validation",status())
            self.assertNotIn("last_persona_test",status())
            kit.save(self.base/bench.KEY,dict(runs=[None]))
            self.assertTrue(status()["enabled"])

    def test_missing_ack_retains_the_option_to_withdraw(self):
        jobs = {"recent":[dict(status="done",elapsed_ms=0)]}
        now = 1700000000020
        with patch.object(bridge,"stamp",return_value=now), patch.object(tasks,"active_state",return_value=jobs), \
             patch.object(bridge,"_call",side_effect=[0,0,LifeError("publication_unknown"),now,now,0]):
            first = bridge.control(self.store,dict(action="computer_persona_probe",revision=1))
            with self.assertRaisesRegex(LifeError, "publication_unknown"):
                bridge.control(self.store,dict(action="computer_persona_share",revision=1,
                                               preview=first["preview"],previous=0))
            got = bridge.control(self.store,dict(action="computer_persona_probe",revision=1))
            self.assertTrue(got["available"])
            self.assertEqual(got["previous"],now)
            self.assertEqual(bridge.control(self.store,dict(action="computer_persona_remove",
                             revision=1,previous=now))["previous"],0)

    def test_package_identity_and_ambiguous_buttons(self):
        package="Microsoft.WindowsCalculator_11.0.1.0_x64__8wekyb3d8bbwe"
        valid=self.base/"WindowsApps"/package/"CalculatorApp.exe"
        with patch.dict(os.environ,ProgramFiles=str(self.base)):
            self.assertTrue(window.calculator_package(valid,package))
            self.assertFalse(window.calculator_package(valid,package+"x"))
            self.assertFalse(window.calculator_package(valid.with_name("other.exe"),package))
            self.assertFalse(window.calculator_package(self.base/valid.name,package))
        button={"automation":"num2Button"}
        self.assertTrue(calc.unique([button]))
        self.assertFalse(calc.unique([button,button]))
        self.assertFalse(calc.unique([]))

    def test_resolve_rejects_covered_disabled_or_replaced_control(self):
        box=NS(left=3,right=41,top=5,bottom=27)
        item=NS(CurrentProcessId=7,CurrentControlType=1,CurrentIsEnabled=True,CurrentIsOffscreen=False,
                CurrentIsPassword=False,CurrentBoundingRectangle=box,CurrentAutomationId="num5Button",
                GetRuntimeId=lambda:[1,2],GetCurrentPattern=Mock())
        api=NS(UIA_ButtonControlTypeId=1,UIA_TextControlTypeId=2,UIA_ImageControlTypeId=3,
               UIA_AutomationIdPropertyId=4,TreeScope_Descendants=5,UIA_InvokePatternId=6,
               IUIAutomationInvokePattern=7,tagPOINT=lambda x,y:(x,y))
        hits=NS(Length=1,GetElement=lambda _:item)
        root=NS(FindAll=lambda *_:hits)
        ui=NS(CreatePropertyCondition=lambda *_:1,ElementFromPoint=lambda _:item,CompareElements=lambda x,y:x is y)
        expected=calc.describe(item,api,7)
        self.assertEqual(expected["name"],"5")
        self.assertTrue(callable(calc.resolve(ui,api,root,7,expected)))
        item.GetCurrentPattern.reset_mock()
        for change in (dict(CurrentProcessId=9),dict(CurrentIsEnabled=False),dict(CurrentIsPassword=True),
                       dict(CurrentIsOffscreen=True),dict(GetRuntimeId=lambda:[9]),dict(CurrentAutomationId="other")):
            with patch.multiple(item,**change):
                self.assertIsNone(calc.resolve(ui,api,root,7,expected))
        with patch.object(ui,"ElementFromPoint",return_value=NS(CurrentProcessId=6)):
            self.assertIsNone(calc.resolve(ui,api,root,7,expected))
        hits.Length=2
        self.assertIsNone(calc.resolve(ui,api,root,7,expected))
        item.GetCurrentPattern.assert_not_called()

    def test_fresh_calculator_expression_versus_unfinished_zero(self):
        label=NS(CurrentProcessId=2, CurrentIsPassword=False, CurrentAutomationId="CalculatorExpression",
                 CurrentControlType=50020, CurrentIsOffscreen=True)
        hits=NS(Length=1, GetElement=lambda _:label)
        def empty():
            return calc.empty_expression(NS(CreatePropertyCondition=lambda *_:None),
                 NS(TreeScope_Descendants=1,UIA_AutomationIdPropertyId=1,UIA_TextControlTypeId=50020),
                 NS(FindAll=lambda *_:hits),2)
        for label.CurrentName in ("表达式为 ", "Expression is "):
            self.assertTrue(empty())
            label.CurrentIsOffscreen=False
            self.assertFalse(empty())
            label.CurrentIsOffscreen=True
        for label.CurrentName in ("表达式为 0 + ", "Expression is 0 + ", "表达式为 1 - 1 =", "0"):
            self.assertFalse(empty())
        label.CurrentName="表达式为 "
        label.CurrentControlType=0
        self.assertFalse(empty())
        label.CurrentControlType=50020
        label.CurrentIsPassword=True
        self.assertFalse(empty())
        label.CurrentIsPassword=False
        hits.Length=2
        self.assertFalse(empty())

    def test_pending_zero_and_no_automatic_retry(self):
        label=NS(CurrentProcessId=2,CurrentIsPassword=False,CurrentAutomationId="CalculatorExpression",
                 CurrentName="0 +")
        hits=NS(Length=1,GetElement=lambda _:label)
        self.assertFalse(calc.empty_expression(NS(CreatePropertyCondition=lambda *_:None),
             NS(TreeScope_Descendants=1,UIA_AutomationIdPropertyId=1), NS(FindAll=lambda *_:hits),2))
        identity=dict(calculator=dict(hwnd=1,pid=2))
        frame=dict(view=dict(window="x",controls=[dict(name="7")]),reading=dict(number="0"),empty=False)
        with patch.object(sky,"foreground",return_value=identity),patch.object(sky,"application",return_value="calculator"), \
             patch.object(sky,"native",return_value=frame) as call:
            with self.assertRaisesRegex(LifeError,"calculator_not_empty"):
                probes.calculation(self.store,lambda:None,{},first=True)
            call.assert_called_once()
            call.side_effect=[frame|dict(empty=True),dict(pressed=True,after=None)]
            with self.assertRaisesRegex(LifeError,"press_unconfirmed_no_retry"):
                probes.calculation(self.store,lambda:None,{},first=True)
            self.assertEqual(call.call_count,3)
            self.assertTrue(call.call_args.kwargs["test_empty"])
