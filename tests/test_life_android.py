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

    def test_launcher_back_and_home_are_verified_without_reading_the_launcher(self):
        original = self.worker.shell
        def exit_app(*args, **kwargs):
            if args[:2] == ("input","keyevent"):
                self.worker.focus = "app.lawnchair"
            return original(*args,**kwargs)
        self.worker.shell = exit_app
        for action in ("back", "home"):
            self.worker.focus = APP
            start = self.call()
            with patch.object(la,"tree",return_value=self.nodes) as read:
                home = self.call(action,expected=start["view"])
                self.assertEqual((home["status"],home["kind"]),("observed","home"))
                self.assertNotIn("view",home)
                self.assertNotIn("file",home)
                self.assertEqual(self.call()["kind"],"home")
                self.assertEqual(read.call_count,1)
            self.assertEqual(self.call(action,expected=start["view"])["code"],"stale_view")
        self.assertEqual(len(self.worker.inputs),2)

    def test_open_after_home_keeps_the_quiet_period_and_aborts_on_new_input(self):
        original=self.worker.shell
        opens=[]
        clock=[0.0]
        def command(*args,**kwargs):
            if args[:2]==("input","keyevent"):
                self.worker.focus="app.lawnchair"
                self.worker.age=500
            elif args[:2]==("am","start"):
                opens.append(clock[0])
                self.worker.focus=APP
            return original(*args,**kwargs)
        self.worker.shell=command
        for mode in ("pause","touch","restart","success"):
            self.worker.focus=APP
            self.worker.age=40000
            clock[0]=0
            def tick(delay):
                clock[0]+=delay
                self.worker.age+=round(delay*1000)
                if mode=="pause":
                    self.worker.cmd.parent.mkdir(exist_ok=True)
                    self.worker.cmd.write_text("{}")
                if mode=="touch":
                    self.worker.age=10
                if mode=="restart":
                    self.worker.boot="after"
            with patch.object(la.time,"monotonic",side_effect=lambda:clock[0]):
                with patch.object(la.time,"sleep"):
                    view=self.call()
                    self.assertEqual(self.call("home",expected=view["view"])["kind"],"home")
                with patch.object(la.time,"sleep",side_effect=tick):
                    result=self.call("open",app=APP)
                if mode!="success":
                    self.assertEqual(result["code"],"android_operator_active")
                    self.assertFalse(opens)
                    self.worker.cmd.unlink(missing_ok=True)
                else:
                    self.assertEqual(result["status"],"observed")
                    self.assertEqual(len(opens),1)
                    self.assertGreaterEqual(opens[0],9.5)
                self.worker.boot="first"

    def test_open_after_verified_navigation_distinguishes_a_human_touch_and_a_different_turn(self):
        original=self.worker.shell
        clock=[0.0]
        launches=[]
        self.nodes=[node("list",scrollable="true",bounds="[0,80][720,1160]")]
        def advance(amount):
            clock[0]+=amount
            self.worker.age+=round(amount*1000)
        def command(*args,**kwargs):
            if args[:2]==("input","swipe"):
                advance(.3)
                self.worker.age=0
                self.nodes[0]["text"]+="."
            if args[:2]==("am","start"):
                launches.append(self.worker.age)
            return original(*args,**kwargs)
        self.worker.shell=command
        with patch.object(la.time,"monotonic",side_effect=lambda:clock[0]),patch.object(la.time,"sleep",side_effect=advance):
            for mode in ("touched","later_turn","same"):
                self.worker.age=30000
                res=self.call("scroll",direction="down",expected=self.call()["view"])
                self.assertEqual(res["status"],"observed")
                advance(.8)
                if mode=="touched":
                    self.worker.age=20
                if mode=="later_turn":
                    prior=list(self.device.open_wait)
                    prior[2]=key("other-turn")
                    self.device.open_wait=tuple(prior)
                opened=self.call("open",app=APP)
                if mode=="same":
                    self.assertEqual(opened["status"],"observed")
                    self.assertEqual(len(launches),1)
                    self.assertGreaterEqual(launches[0],10000)
                else:
                    self.assertEqual(opened["code"],"android_operator_active")
                    self.assertFalse(launches)
        self.assertIsNone(self.device.open_wait)

    def test_empty_in_page_search_avoids_a_select_all_and_extra_dump(self):
        self.worker.focus=la.READER
        def field(text):
            return node("find_query",text,focused="true",app=la.READER,**{"class":"android.widget.EditText"})
        def call(*args):
            return json.dumps({"one":{"index":1,"adb_host_ip":"127.0.0.1","adb_port":16111,"is_android_started":True}})
        with patch.object(la.time,"sleep"):
            for source,count in (("",1),("Previous",2)):
                self.worker.inputs.clear()
                from unittest.mock import Mock
                read=Mock(return_value=[field("Python")])
                la.enter_query(self.worker,la.READER,lambda:None,"Python",call=call,initial=[field(source)],read=read)
                self.assertEqual(read.call_count,count)
                self.assertEqual(len(self.worker.inputs),count-1)

    def test_back_to_unrelated_window_or_restart_is_not_success(self):
        original = self.worker.shell
        def change(*args, **kwargs):
            if args[:2] == ("input","keyevent"):
                self.worker.focus = after
                self.worker.boot = "second"
            return original(*args,**kwargs)
        self.worker.shell = change
        for after,reason in ((la.READER,"android_focus_changed"),("app.lawnchair","android_restarted")):
            self.worker.focus,self.worker.boot = APP,"first"
            result = self.call("back",expected=self.call()["view"])
            self.assertEqual((result["status"],result["code"]),("unknown",reason))
            self.assertNotIn("view",result)

    def test_scroll_is_bound_to_a_named_visible_pane_and_rechecks_it(self):
        self.nodes = [node("list", scrollable="true", bounds=box) for box in
                      ("[0,40][720,1190]", "[10,100][260,700]", "[290,100][680,700]")]
        regions = la.scroll_regions(self.nodes,APP,(720,1280))
        self.assertEqual(regions,[(0,700,720,490),(10,100,250,600),(290,100,390,600)])
        start = self.call()
        self.assertEqual([r["item"] for r in start["scroll_regions"]],[0,1,2])
        self.assertEqual(self.call("scroll",expected=start["view"])["code"],"scroll_region_required")
        for bad in (True, -1, 3):
            self.assertEqual(self.call("scroll",expected=self.call()["view"],item=bad)["code"],"scroll_region_required")
        stale = self.call()["view"]
        self.nodes[1]["scrollable"] = "false"
        self.assertEqual(self.call("scroll",expected=stale,item=0)["code"],"view_changed")
        self.nodes[1]["scrollable"] = "true"
        self.assertFalse(self.worker.inputs)
        original = self.worker.shell
        def move(*args,**kwargs):
            if args[:2] == ("input","swipe"):
                self.nodes[1]["selected"] = "true"
            return original(*args,**kwargs)
        self.worker.shell = move
        result = self.call("scroll",expected=self.call()["view"],item=1,direction="down")
        self.assertEqual(result["status"], "observed")
        self.assertEqual(self.worker.inputs,[("input","swipe",135,550,135,250,340)])

    def test_invalid_viewports_do_not_expose_scroll(self):
        for props in ({"bounds":"[1,2][20,32]"},{"bounds":"[70,50][721,450]"},
                      {"enabled":"false"},{"visible-to-user":"false"},{"class":"android.widget.HorizontalScrollView"}):
            self.nodes=[node("list",scrollable="true",**props)]
            self.assertNotIn("scroll",self.call()["available"])

    def test_discovery(self):
        self.assertEqual(set(self.call("apps")["apps"]),{APP,la.GAME,la.READER})
        self.assertEqual(la.home_package(self.worker),"app.lawnchair")
        self.assertEqual(self.call("open",app="com.tencent.mobileqq")["code"],"android_app_unavailable")
        self.assertEqual(self.call("open",app="org.example;touch")["code"],"android_app_unavailable")

    def test_reader_catalog_matches_installed_apps_and_limits_open_to_named_documents(self):
        from life_executor import validate
        self.assertFalse(la.app_catalog([APP]))
        known=self.call("apps")["catalog"]
        self.assertEqual({x["app"] for x in known},{la.READER,la.GAME})
        books=next(x for x in known if x["app"]==la.READER)["documents"]
        self.assertEqual({x["document"] for x in books},set(la.DOCUMENTS))
        with patch.object(self.worker,"shell",wraps=self.worker.shell) as shell:
            for app,doc in [(APP,"about"),(la.READER,None),(la.READER,{}),(la.GAME,"quotes"),
                            (la.READER,"https://not-allowed.invalid/"),(la.READER,"other")]:
                with self.assertRaisesRegex(LifeError,"android_document_required"):
                    validate(dict(device="android",action="open",app=app,document=doc))
                self.assertEqual(self.call("open",app=app,document=doc)["code"],"android_document_required")
            self.assertFalse(any(c.args[:2]==("am","start") for c in shell.call_args_list))

    def test_reader_switch_waits_for_the_selected_document_without_opening_or_capturing_twice(self):
        self.worker.focus=la.READER
        def page(key,address=None):
            url,title=la.DOCUMENTS[key]
            return [node("url_bar",address or url,app=la.READER),
                    node("",title+" | Python.org",app=la.READER,**{"class":"android.webkit.WebView"})]
        old,new=page("about"),page("applications")
        mixed=page("about",la.DOCUMENTS["applications"][0])
        for rows in [mixed,page("about",la.READER_URL+"?x=1"),old+new,page("about","https://not-allowed.invalid/")]:
            self.assertIsNone(la.public_reader(rows))
        for views,code in [([old,old],"android_document_changed"),([old,mixed],"android_private_page"),
                           ([mixed,new],None)]:
            with patch.object(la,"tree",side_effect=views),patch.object(la.time,"sleep"), \
                    patch.object(self.worker,"shell",wraps=self.worker.shell) as shell, \
                    patch.object(self.worker,"adb",create=True,return_value=b"image") as shot, \
                    patch.object(la,"verify_png",return_value=(720,1280)),patch.object(la,"frame",return_value={}):
                res=self.call("open",app=la.READER,document="applications")
            commands=[call.args for call in shell.call_args_list if call.args[:2]==("am","start")]
            self.assertEqual(len(commands),1)
            self.assertIn(la.DOCUMENTS["applications"][0],commands[0])
            if code:
                self.assertEqual(res["code"],code)
                shot.assert_not_called()
                self.assertNotIn("title",res)
            else:
                self.assertEqual(res["document"],"applications")
                self.assertEqual(shot.call_count,1)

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
            self.assertEqual(game["before_spawn"]["left"],dict(gain=4,highest=4,empty=15))
            self.assertEqual(set(game["before_spawn"]),set(game["legal"]))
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

    def test_guard_reads_a_single_report_and_rejects_conflicting_or_incomplete_fields(self):
        report=("01234567-1234-4321-9999-123456789abc\nPhysical size: 720x1280\nOverride size: 512x800\n"
                " mCurrentFocus=Window{x u0 org.example.books/.Main}\nInput Dispatcher State:\n"
                "RecentQueue: length=2\n MotionEvent, age=3000ms\n KeyEvent, age=250ms")
        self.worker.surface_report = lambda: report
        self.assertEqual(la.surface_state(self.worker),(APP,(512,800),report.splitlines()[0],250))
        with patch.object(self.worker,"surface_report",return_value=report+"\n mFocusedApp=Activity{x u0 com.example.other/.Main}"):
            with self.assertRaisesRegex(LifeError,"android_focus_changed"):
                la.surface_state(self.worker)
        for truncated in (report.partition("\n")[2], report.split(" MotionEvent")[0]):
            self.worker.surface_report = lambda: truncated
            with self.assertRaises(LifeError):
                la.surface_state(self.worker)

    def test_private_reader_has_no_match_or_click_authority_from_labels(self):
        self.worker.focus = la.READER
        self.nodes = [node("find_toolbar",app=la.READER), node("find_status","1/3",app=la.READER),
                      node("find_query","Python",app=la.READER,focused="true"),
                      node("find_next_button",app=la.READER), node("close_find_button",app=la.READER)]
        self.assertEqual(self.call()["code"],"android_private_page")
        options,count = la.find_controls(self.nodes,(720,1280))
        self.assertEqual(set(options),{"find_next","close_search"})
        self.assertEqual(count,{"current":1,"total":3})
        self.assertFalse(self.worker.inputs)
        self.nodes.append(node("find_next_button",app=la.READER))
        self.assertNotIn("find_next",la.find_controls(self.nodes,(720,1280))[0])
        self.nodes[1]["text"] = "300 of 3"
        self.assertIsNone(la.find_controls(self.nodes,(720,1280))[1])
        self.nodes.append(node("url_bar","https://elsewhere.invalid/",app=la.READER))
        self.device.reader_ready = True
        self.assertEqual(self.call()["code"],"android_private_page")
        self.assertFalse(self.worker.inputs)

    def test_hidden_reader_must_have_an_unbroken_document_and_never_returns_pixels(self):
        self.worker.focus = la.READER
        def web():
            area=node("","About Python",app=la.READER,scrollable="true",bounds="[0,80][720,1200]",
                      **{"class":"android.webkit.WebView"})
            return [area]+[node("",f"Public label {i}",app=la.READER,**{
                "class":"android.widget.TextView","resource-id":"","clickable":"false"}) for i in range(24)]
        original=self.worker.shell
        def change(*args,**kwargs):
            if args[:2]==("input","swipe"):
                self.nodes=web()
            return original(*args,**kwargs)
        with patch.object(self.worker,"adb",create=True,return_value=b"image") as capture, \
                patch.object(la,"verify_png",return_value=(720,1280)),patch.object(la,"frame",return_value={}), \
                patch.object(self.worker,"shell",side_effect=change):
            for cause in ("touch","expired","boot","content"):
                self.nodes=[node("url_bar",la.READER_URL,app=la.READER)]+web()
                view=self.call()
                count=capture.call_count
                down=self.call("scroll",direction="down",expected=view["view"])
                self.assertTrue(down["toolbar_hidden"])
                self.assertEqual(down["scroll_directions"],["up"])
                self.assertNotIn("focus_search",down["available"])
                self.assertTrue(self.call()["toolbar_hidden"])
                if cause=="touch":
                    self.device.measured_at-=10
                    self.worker.age=4000
                elif cause=="expired":
                    self.device.measured_at-=40
                elif cause=="boot":
                    self.worker.boot="other"
                else:
                    self.nodes[-1]["text"]="Changed heading"
                self.assertEqual(self.call()["code"],"android_private_page")
                self.assertEqual(capture.call_count,count)
                self.worker.age=40000
        self.assertEqual(len(self.worker.inputs),4)

    def test_android_round_requires_terminal_proof_and_reads_back_a_fresh_board(self):
        def setup(cells, status):
            self.nodes = [node("title", status,app=la.GAME),
                node("board", app=la.GAME, **{"content-desc":"2048 board","bounds":"[40,200][680,840]"}),
                node("reset", "New game", app=la.GAME,bounds="[32,900][688,1000]")] + [
                node("tile",app=la.GAME, **{"content-desc":str(n) if n else "Empty"}) for n in cells]
        self.worker.focus = la.GAME
        full = [2,4,2,4,4,2,4,2]*2
        terminal = "Score 120 Moves 54\nNo moves left"
        initial=self.worker.shell
        def press(*args,**kwargs):
            if args[:2]==("input","tap"):
                setup([2,4]+[0]*14,"Score 0 Moves 0")
            return initial(*args,**kwargs)
        with patch.object(self.worker,"adb",create=True,return_value=b"frame"), patch.object(la,"verify_png",return_value=(720,1280)), \
                patch.object(la,"frame",return_value={}), patch.object(self.worker,"shell",side_effect=press):
            for cells,label in (([2,2]+[0]*14,terminal),(full,"Score 120 Moves 54")):
                setup(cells,label)
                screen=self.call()
                self.assertNotIn("new_round",screen["available"])
                self.assertEqual(self.call("new_round",expected=screen["view"])["code"],"game_not_over")
                self.assertFalse(self.worker.inputs)
            setup(full,terminal)
            screen=self.call()
            self.assertIn("new_round",screen["available"])
            result=self.call("new_round",expected=screen["view"])
            self.assertEqual((result["moves"],result["score"]),(0,0))
            self.assertTrue(result["legal"])
            self.assertNotIn("new_round",result["available"])
            self.assertEqual(self.call("new_round",expected=screen["view"])["code"],"stale_view")
            self.assertEqual(self.worker.inputs,[("input","tap",360,950)])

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
