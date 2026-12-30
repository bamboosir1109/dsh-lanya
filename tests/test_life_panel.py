"""Isolated operator surface. No live config, desktop handoff or real application grant."""
from http.server import ThreadingHTTPServer
from contextlib import contextmanager
import importlib.util
import json
import mimetypes
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"scripts"))
from life_panel import validate, token
from life_state import Store, LifeError, key
from test_life_state import instant

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


def test_host(root):
    spec=importlib.util.spec_from_file_location("operator_server",ROOT/"server"/"panel-server.py")
    server=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    server.ROOT=str(root)
    server.DATA=str(root.parent)
    class Limited(server.Handler):
        def do_GET(self):
            if self.path.startswith("/api/") and self.path not in ("/api/leisure", "/api/reply-times"):
                return self._json(200,{"ok":False})
            return super().do_GET()

        def do_POST(self):
            if self.path != "/api/leisure":
                return self._json(403,{"ok":False})
            return super().do_POST()

    return ThreadingHTTPServer(("127.0.0.1",0),Limited)


test_host.__test__=False


@contextmanager
def wrong_host_types():
    # Python 3.13+ uses guess_file_type. Older releases call guess_type.
    with patch.object(mimetypes, 'guess_file_type', return_value=('text/plain', None), create=True), \
            patch.object(mimetypes, 'guess_type', return_value=('text/plain', None)):
        yield


class OperatorTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        self.store=Store(root,key("home"),now=instant)
        pages=root/"pages"
        self.pages=pages
        pages.mkdir()
        (pages/"lanya-panel.html").write_bytes((ROOT/"panel"/"panel.html").read_bytes())
        (pages/"game.html").write_text("<!doctype html><p>Play</p>",encoding="utf8")
        fixture=patch("life_panel.configured",return_value=self.store)
        fixture.start()
        self.addCleanup(fixture.stop)
        server=test_host(pages)
        self.port=server.server_port
        self.origin="http://127.0.0.1:"+str(self.port)
        self.url=self.origin+"/api/leisure"
        self.headers={"Host":"127.0.0.1:"+str(self.port), "X-Lanya-Panel":"operator",
                      "Sec-Fetch-Site":"same-origin","Sec-Fetch-Dest":"empty",
                      "Referer":self.origin+"/lanya-panel.html"}
        t=threading.Thread(target=server.serve_forever,kwargs={"poll_interval":.04},daemon=True)
        t.start()
        self.addCleanup(t.join,3)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def get(self):
        with urlopen(Request(self.url, headers=self.headers),timeout=3) as r:
            self.assertNotIn("access-control-allow-origin",r.headers)
            self.assertEqual("no-store",r.headers["Cache-Control"])
            return json.load(r)

    def post(self, body, proof, **headers):
        args={**self.headers,"X-Lanya-Proof":proof,"Content-Type":"application/json","Origin":self.origin,**headers}
        data=body if isinstance(body,bytes) else json.dumps(body).encode()
        try:
            with urlopen(Request(self.url,headers=args,data=data),timeout=3) as r:
                return r.status,json.load(r)
        except HTTPError as e:
            with e:
                return e.code,json.load(e)

    def test_validation_protocol_requires_local_proof_and_ignores_corrupt_optional_history(self):
        import computer_runtime as kit
        root=kit.folder(self.store,create=True)
        kit.save(root/"state.json",dict(enabled=True,revision=3,status="ready",actor=self.store.actor,
                                        progress=100,version=kit.VERSION))
        payload=dict(action="computer_bench",revision=3,previous="",tests=["files"],rounds=1,goal=5000)
        first=self.get()
        self.assertEqual(first["leisure"]["checks"]["runs"],[])
        self.assertEqual(self.post(payload,"")[0],403)
        self.assertEqual(self.post(payload,first["proof"],Origin="https://example.com")[0],403)
        self.assertFalse((root/"validation.json").exists())
        ran=threading.Event()
        with patch("computer_bench.worker",side_effect=lambda *_:ran.set()) as worker:
            code,reply=self.post(payload,first["proof"])
            self.assertEqual(200,code)
            row=reply["leisure"]["checks"]["runs"][0]
            self.assertEqual(row["status"],"running")
            self.assertTrue(ran.wait(2))
            worker.assert_called_once()
            self.assertEqual(self.post(payload,reply["proof"])[0],409)
        kit.save(root/"validation.json",{"runs":[dict(row,status="unknown",note="untrusted")]})
        out=self.get()
        self.assertIsNone(out["leisure"]["checks"])
        self.assertNotIn("untrusted",json.dumps(out))
        self.assertEqual("ready",out["leisure"]["computer"]["status"])

    def test_persona_requires_local_proof_and_exact_operator_action(self):
        import computer_runtime as kit
        root = kit.folder(self.store, create=True)
        kit.save(root/"state.json",dict(enabled=True,revision=3,status="ready",actor=self.store.actor,
                                        progress=100,version=kit.VERSION))
        with patch("persona_bridge.start") as start, patch("persona_bridge._call", return_value=0) as call:
            first = self.get()
            self.assertEqual(first["leisure"]["persona_link"],1)
            call.assert_not_called()
            body = dict(action="computer_persona_start",revision=3)
            proof = first["proof"]
            self.assertEqual(self.post(body,"")[0],403)
            self.assertEqual(self.post(body,proof,Origin="https://example.com")[0],403)
            self.assertEqual(self.post(body|dict(revision=2),proof)[0],409)
            self.assertGreaterEqual(self.post(body|dict(command="other"),proof)[0],400)
            start.assert_not_called()
            call.assert_not_called()
            code, reply = self.post(body,proof)
            self.assertEqual(code,200)
            self.assertTrue(reply["persona"]["online"])
            start.assert_called_once_with()
            call.assert_called_once_with("inspect")
            self.assertNotIn("leisure",reply)
            self.assertNotIn(self.store.actor,json.dumps(reply))

    def test_readonly_and_local_proof(self):
        info=self.get()
        self.assertEqual(info["leisure"]["revision"],0)
        self.assertFalse(self.store.path.exists())
        for header, value in (("Host","www.example.org"),("Origin","null"),("Sec-Fetch-Site","same-site"),
                              ("Referer",self.origin+"/game.html"),("Sec-Fetch-Dest","iframe"),("X-Lanya-Panel","")):
            with self.assertRaises(LifeError):
                validate({**self.headers,header:value},self.port,"127.0.0.1")
        with self.assertRaises(LifeError):
            validate(self.headers,self.port,"192.0.2.1")
        change=dict(action="switch",feature="android",enabled=True,revision=0)
        for proof in ("",token(self.origin,key("other")),token(self.origin,self.store.actor,1)):
            self.assertEqual(self.post(change,proof)[0],403)
        for args in (dict(Origin="null"),dict(Referer=self.origin+"/game.html"),dict(Origin=self.origin+"1")):
            self.assertEqual(self.post(change,info["proof"],**args)[0],403)
        self.assertEqual(self.post(b'{"revision":0,"revision":1}',info["proof"])[0],400)
        self.assertFalse(self.store.path.exists())
        self.assertTrue(self.post(change,info["proof"])[1]["leisure"]["settings"]["android"])
        self.assertEqual(self.post(change,info["proof"])[0],409)
        with patch("life_panel.subprocess.Popen") as launch:
            self.assertEqual(self.post(dict(action="open_pad",revision=1),info["proof"])[0],409)
            launch.assert_not_called()
        self.assertTrue(self.post(dict(action="stop",revision=0),info["proof"])[1]["leisure"]["settings"]["paused"])

    def install_browser_assets(self):
        for name in ("qq-backend.js","theme-light.css","phone.html"):
            (self.pages/name).write_bytes((ROOT/"panel"/name).read_bytes())
        (self.pages/"2048").mkdir()
        for name in ("index.html","game.js","app.js"):
            (self.pages/"2048"/name).write_bytes((ROOT/"games"/"2048"/name).read_bytes())

    def test_static_health_detects_missing_script_and_ignores_wrong_host_mime(self):
        import panel_health
        report=panel_health.check(self.origin,routes=["/qq-backend.js"])
        self.assertFalse(report["ok"])
        self.assertEqual(report["assets"][0]["state"],"unavailable")
        self.install_browser_assets()
        with wrong_host_types():
            report=panel_health.check(self.origin,routes=panel_health.ASSETS)
            self.assertTrue(report["ok"],report)
            self.assertEqual(len(report["assets"]),7)
            self.assertEqual(report["checks"],[])
            with urlopen(self.origin+"/qq-backend.js?v=fixture",timeout=3) as r:
                self.assertEqual(r.headers.get_content_type(),"text/javascript")
                self.assertEqual(r.headers["X-Content-Type-Options"],"nosniff")
                self.assertIn("no-store",r.headers["Cache-Control"])

    @unittest.skipIf(sync_playwright is None,"requires Playwright with Chromium")
    def test_browser_uses_qq_selector_and_game_even_with_bad_host_types(self):
        self.install_browser_assets()
        with sync_playwright() as p:
            if not Path(p.chromium.executable_path).exists():
                self.skipTest("Playwright Chromium is not installed")
            browser=p.chromium.launch(headless=True)
            try:
                page=browser.new_page()
                page.set_default_timeout(7000)
                writes=[]
                def local(route):
                    req=route.request
                    if req.method!="GET":
                        writes.append(req.method)
                        return route.abort()
                    if req.url==self.origin+"/api/qq/backend":
                        row=dict(name="SnowLuma",provider="snowluma",configured=True)
                        return route.fulfill(json=dict(ok=True,backend=dict(
                            selected="snowluma",revision="fixture",providers=[row],runtime_guard=dict(ready=True))))
                    if req.url.startswith(self.origin+"/"):
                        return route.continue_()
                    route.abort()
                page.route("**/*",local)
                with wrong_host_types():
                    page.goto(self.origin+"/lanya-panel.html#/system")
                    page.locator("#qqBackendConfigured").filter(has_text="SnowLuma").wait_for()
                    self.assertEqual(page.locator("#qqBackendSelect").input_value(),"snowluma")
                    self.assertTrue(page.locator("#qqBackendApply").is_disabled())
                    self.assertIn("已就绪",page.locator("#qqBackendChoice").inner_text())
                    page.goto(self.origin+"/2048/")
                    page.locator('#status[data-state="playing"]').wait_for()
                    self.assertEqual(page.locator("#board [data-value]").count(),16)
                    for direction in ("left","right"):
                        page.locator('[data-direction="'+direction+'"]').click()
                        if page.locator("#status").get_attribute("data-moves")=="1":
                            break
                    self.assertEqual(page.locator("#status").get_attribute("data-moves"),"1")
                    self.assertEqual(writes,[])
            finally:
                browser.close()

    def test_operator_and_game_are_separate(self):
        for url,expected in (("/","frame-ancestors 'none'"),("/game.html","sandbox allow-scripts")):
            with urlopen(self.origin+url,timeout=3) as r:
                self.assertIn(expected,r.headers["Content-Security-Policy"])
        with self.assertRaises(HTTPError) as exc:
            urlopen(Request(self.url,method="OPTIONS"),timeout=3)
        exc.exception.close()
        self.assertEqual(exc.exception.code,403)

    def test_reply_times_are_same_origin_aggregate_only_and_never_trigger_recovery(self):
        import time
        now=int(time.time()*1000)
        timing=self.origin+"/api/reply-times"
        source=self.store.data/"interaction-health.jsonl"
        events=[dict(phase="received",reason="private_direct",operator=True,device="idle",at=now-4000),
                dict(phase="admitted",at=now-3800),dict(phase="delivery",status="sent",at=now-1000)]
        scope="f"*16
        rows=[dict(event, schema="qq-interaction/v1", scope=scope, input="a"*24,
                   note="never render this") for event in events]
        source.write_text("".join(json.dumps(r)+"\n" for r in rows),encoding="utf8")
        before=source.read_bytes()
        with self.assertRaises(HTTPError) as denied:
            urlopen(Request(timing,headers=dict(self.headers,Referer=self.origin+"/game.html")))
        self.assertEqual(denied.exception.code,403)
        denied.exception.close()
        with urlopen(Request(timing,headers=self.headers)) as resp:
            raw=resp.read().decode()
            self.assertIsNone(resp.headers.get("Access-Control-Allow-Origin"))
            self.assertEqual(resp.headers["Cache-Control"],"no-store")
        self.assertNotIn("never render this",raw)
        self.assertNotIn(scope,raw)
        self.assertNotIn("a"*24,raw)
        self.assertNotIn("proof",raw)
        self.assertEqual(json.loads(raw)["channels"]["owner"]["accepted"]["p50_ms"],3000)
        self.assertEqual(source.read_bytes(),before)
        source.write_bytes(b"not json\n")
        with urlopen(Request(timing,headers=self.headers)) as resp:
            partial=json.load(resp)
            self.assertTrue(partial["partial"])
            self.assertEqual(partial["channels"],{})

    @unittest.skipIf(sync_playwright is None,"requires Playwright with Chromium")
    def test_meme_picture_and_delete_have_separate_touch_targets(self):
        with sync_playwright() as p:
            if not Path(p.chromium.executable_path).exists():
                self.skipTest("Playwright Chromium is not installed")
            browser=p.chromium.launch(headless=True)
            try:
                page=browser.new_page()
                page.set_default_timeout(6000)
                writes=[]
                def local(route):
                    url=route.request.url
                    if route.request.method!="GET":
                        writes.append(route.request.method)
                        return route.abort()
                    if url==self.origin+"/api/memes":
                        return route.fulfill(json={"ok":True,"groups":[dict(name="很长的分类标签",
                            tag="test",source="plugin",count=2,files=["one.png","two.png"])]})
                    if url.startswith(self.origin+"/memes/plugin/test/"):
                        return route.fulfill(content_type="image/svg+xml",
                            body='<svg xmlns="http://www.w3.org/2000/svg" width="150" height="65"></svg>')
                    if url.startswith(self.origin+"/"):
                        return route.continue_()
                    route.abort()
                page.route("**/*",local)
                page.goto(self.origin+"/lanya-panel.html#/memes")
                choose=page.locator(".meme-select").first
                choose.wait_for()
                page.add_style_tag(content="#memeGrid button,#memeGrid .taglabel{font-size:125%!important}")
                for width in (1366,600,390,320):
                    page.set_viewport_size(dict(width=width,height=840))
                    self.assertTrue(page.locator("#memeGrid").evaluate("""grid => {
                      const tiles=[...grid.querySelectorAll('.meme')];
                      return tiles.length===2 && tiles.every(tile=>{
                        const box=s=>tile.querySelector(s).getBoundingClientRect();
                        const a=box('.meme-select'),b=box('.meme-delete'),c=box('.taglabel');
                        return a.bottom<=b.top && a.bottom<=c.top && c.right<=b.left &&
                          b.width>=44 && b.height>=44 && tile.scrollWidth<=tile.clientWidth+1;
                      })
                    }"""),width)
                choose.click()
                self.assertEqual(choose.get_attribute("aria-pressed"),"true")
                self.assertEqual(writes,[])
            finally:
                browser.close()

    @unittest.skipIf(sync_playwright is None,"requires Playwright with Chromium")
    def test_browser_controls_layout_and_timeline(self):
        with sync_playwright() as p:
            if not Path(p.chromium.executable_path).exists():
                self.skipTest("Playwright Chromium is not installed")
            browser=p.chromium.launch(headless=True)
            try:
                page=browser.new_page()
                page.set_default_timeout(4500)
                def local(route):
                    if route.request.url.startswith(self.origin+"/"):
                        return route.continue_()
                    route.abort()
                page.route("**/*",local)
                errors=[]
                page.on("pageerror",lambda err: errors.append(str(err)))
                page.goto(self.origin+"/lanya-panel.html#/activity")
                android=page.get_by_role("switch",name="安卓应用")
                android.click()
                page.locator('#explore [aria-label="安卓应用"][aria-checked="true"]').wait_for()
                target="android:org.example.read#"+key("viewer")
                self.store.request(target,"interact","<b>仅测试</b>")
                self.store.request("android:org.example.search","login","登录后再看")
                for n in range(5):
                    uid=key(n)
                    self.store.begin(uid,"android","move",key("activity"),key("turn"))
                    self.store.check(uid,claim=True)
                    self.store.finish(uid,"observed",summary=dict(moves=n,score=n*4,
                        board=[0]*14+[4,8],save="hidden"))
                uid=key("uncertain")
                self.store.begin(uid,"android","move",key("activity"),key("turn"))
                self.store.check(uid,claim=True)
                self.store.finish(uid,"unknown",summary=dict(moves=5,score=32,board=[0]*15+[64]))
                page.locator("#expRefresh").click()
                page.get_by_text("只允许点赞",exact=True).wait_for()
                self.assertEqual(page.locator("#expReviews b").count(),0)
                info=page.locator("#expDevices .exp-evidence").filter(has_text="此前核实")
                self.assertIn("第 4 步，16 分",info.inner_text())
                self.assertIn("6 步，已核对 5 步",info.inner_text())
                self.assertNotIn("32 分",info.inner_text())
                self.assertNotIn("hidden",info.inner_text())
                self.assertIn("第 4 步，16 分",page.locator("#expHistory").inner_text())
                self.assertEqual(page.locator("#expHistory .exp-grid span").count(),16)
                self.assertIn("最大方块 8",page.locator("#expHistory .exp-board").inner_text())
                self.assertNotIn("64",page.locator("#expHistory .exp-board").inner_text())
                page.locator("#expHistory summary").click()
                for width in (1366,900,600,390,320):
                    page.set_viewport_size({"width":width,"height":812})
                    self.assertTrue(page.locator("#explore").evaluate("""e=>{
                      const rect=e.getBoundingClientRect(), controls=[...e.querySelectorAll('button:not([hidden])')]
                        .map(x=>x.getBoundingClientRect()).filter(x=>x.width);
                      return rect.left>=-1 && rect.right<=innerWidth+1 && e.scrollWidth<=e.clientWidth+1 &&
                        controls.every((a,i)=>controls.slice(i+1).every(b=>a.left>=b.right-1 ||
                            a.right<=b.left+1 || a.top>=b.bottom-1 || a.bottom<=b.top+1));
                    }"""),width)
                page.get_by_text("只允许点赞",exact=True).click()
                page.get_by_text("撤销授权",exact=True).wait_for()
                self.assertTrue(self.store.can(target,"like",2))
                self.assertFalse(self.store.can(target,"follow",2))
                page.get_by_text("撤销授权",exact=True).click()
                page.get_by_text("撤销授权",exact=True).wait_for(state="detached")
                self.assertFalse(self.store.can(target,"like",3))
                page.get_by_text("拒绝",exact=True).click()
                page.get_by_text("拒绝",exact=True).wait_for(state="detached")
                page.get_by_text("暂停探索",exact=True).click()
                page.get_by_text("恢复探索",exact=True).wait_for()
                self.assertTrue(self.store.settings()[1]["paused"])
                page.get_by_text("恢复探索",exact=True).click()
                page.get_by_text("暂停探索",exact=True).wait_for()
                self.assertFalse(self.store.settings()[1]["paused"])
                self.assertEqual([],errors)
                import time
                now=int(time.time()*1000)
                events=[dict(phase='received',at=now-3900,reason='group',device='android'),
                        dict(phase='admitted',at=now-2900,direct_at=True,backend_wait_ms=10,inbound_prepare_ms=990,
                             bridge_prepare_ms=50,admission_wait_ms=300,context_prepare_ms=100,policy_record_ms=540,
                             policy_queue_ms=90,policy_owner_ms=110,policy_lock_ms=13,policy_prepare_ms=16,policy_save_ms=310),
                        dict(phase='claimed',at=now-2600),dict(phase='step_ready',at=now-2400),
                        dict(phase='decision',at=now-1040, verdict='reply'),
                        dict(phase='delivery',at=now-500,status='sent')]
                log=self.store.data/"interaction-health.jsonl"
                log.write_text("".join(json.dumps(dict(e,schema="qq-interaction/v1",scope="d"*16,
                                                        input="f"*24))+"\n" for e in events),encoding="utf8")
                page.locator('#nav [data-page="system"]').click()
                panel=page.locator("#replyTimes")
                panel.get_by_text("3.40 秒",exact=True).wait_for()
                self.assertIn("写入状态 540 毫秒",panel.inner_text())
                self.assertIn("本机排队 90 毫秒",panel.inner_text())
                self.assertIn("保存状态 310 毫秒",panel.inner_text())
                self.assertIn("其余耗时 1 毫秒",panel.inner_text())
                self.assertEqual(panel.locator('.reply-legend span').count(),5)
                page.add_style_tag(content='#replyTimes * {font-size:125% !important}')
                for width in (1366,900,600,390,320):
                    page.set_viewport_size({"width":width,"height":812})
                    self.assertTrue(panel.evaluate("""e=>{
                      const rect=e.getBoundingClientRect(), controls=[...e.querySelectorAll('button')].map(n=>n.getBoundingClientRect());
                      return rect.left>=-1 && rect.right<=innerWidth+1 && e.scrollWidth<=e.clientWidth+1 &&
                        controls.every((a,i)=>controls.slice(i+1).every(b=>a.right<=b.left+1 || a.bottom<=b.top+1));
                    }"""),width)
                panel.locator('[data-lane="friend"]').click()
                self.assertIn("没有可统计",panel.inner_text())
                self.assertNotIn("写入状态",panel.inner_text())
                self.assertNotIn("写入明细",panel.inner_text())
                failed=self.origin+"/api/reply-times"
                page.route(failed,lambda r:r.fulfill(status=503,json={"ok":False}))
                page.evaluate("loadReplyTimes()")
                self.assertIn("暂时不可用",panel.inner_text())
                self.assertNotIn("3.40 秒",panel.inner_text())
                page.unroute(failed)
                page.evaluate("loadReplyTimes()")
                panel.locator('[data-lane="direct_at"]').click()
                self.assertIn("3.40 秒",panel.inner_text())
                self.assertEqual([],errors)
            finally:
                browser.close()


if __name__=="__main__":
    unittest.main()
