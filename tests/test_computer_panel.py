"""Exercise the console with synthetic requests, never a live account or window."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_life_panel as fixtures


def sample(status="ready", **values):
    data = dict(status=status, revision=12, enabled=status == "ready",
                capabilities=dict(opensky=True, lab=True), window=dict(status="idle"), screen_enabled=False, recent=[])
    return {**data, **values}


def record(i, status="done", count=1):
    at = 1700000000000 + i * 60000
    return dict(job=f"{i:032x}", label=f"任务 {i}", status=status, at=at,
                results=[dict(step=f"{i * 100 + j:032x}", label=f"结果 {i}-{j}",
                              status="done" if j else status, at=at-j*1000)
                         for j in range(count)])


@unittest.skipUnless(fixtures.sync_playwright, "Playwright unavailable")
class ComputerPanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manager = fixtures.sync_playwright().start()
        cls.addClassCleanup(cls.manager.stop)
        if not Path(cls.manager.chromium.executable_path).is_file():
            raise unittest.SkipTest("Playwright Chromium unavailable")
        cls.browser = cls.manager.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.host = f = fixtures.OperatorTest()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.install_browser_assets()
        self.url = f.origin + "/lanya-panel.html#/computer"
        self.projection = f.get()
        self.projection["leisure"]["computer"] = sample()
        self.requests, self.posts, self.errors = [], [], []
        self.failure = None
        self.reply = None
        self.page = page = self.browser.new_page(viewport=dict(width=1280, height=840))
        self.addCleanup(page.close)
        page.set_default_timeout(5000)
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        page.route("**/*", self.intercept)

    def tearDown(self):
        self.assertEqual([], self.errors)

    def intercept(self, route):
        r = route.request
        if not r.url.startswith(self.host.origin + "/"):
            return route.abort()
        self.requests.append(r.url.removeprefix(self.host.origin))
        if r.url == self.host.url:
            self.assertEqual(r.headers.get("x-lanya-panel"), "operator")
            if r.method == "POST":
                self.assertEqual(r.headers["x-lanya-proof"], self.projection["proof"])
                self.posts.append(r.post_data_json)
                if self.reply:
                    return self.reply(route)
            if self.failure:
                return route.fulfill(status=503, json=dict(ok=False, code=self.failure))
            return route.fulfill(json=self.projection)
        if r.method != "GET":
            return route.abort()
        return route.continue_()

    def open(self, data):
        self.projection["leisure"]["computer"] = data
        self.page.goto(self.url)
        from playwright.sync_api import expect
        expect(self.page.locator("#kitMode")).not_to_have_text("正在检查")

    def refresh(self, data):
        self.projection["leisure"]["computer"] = data
        self.page.evaluate("refreshCurrentPage(true)")

    def test_direct_route_examples_and_sample(self):
        p = self.page
        self.open(sample())
        self.assertTrue(p.locator("#kitEmpty").is_visible())
        self.assertEqual(p.locator("#kitMode").inner_text(), "按需启用")
        self.assertEqual(p.locator('#nav [aria-current="page"]').get_attribute("data-page"), "computer")
        self.assertEqual(self.requests.count("/api/leisure"), 1)
        self.assertFalse(set(self.requests) & {"/api/live", "/api/activity/journal", "/api/autonomy/settings"})
        p.add_init_script("Object.defineProperty(navigator, 'clipboard', {value:{writeText:async t=>window.copied=t}})")
        p.reload()
        guide = (fixtures.ROOT / "docs" / "COMPUTER.md").read_text(encoding="utf8")
        for topic, text in (("整理资料", "副本"), ("写报告", "来源"), ("做实验", "Excel")):
            p.get_by_role("button", name=topic, exact=True).click()
            p.locator("#kitCopy").click()
            self.assertIn(text, p.evaluate("window.copied"))
            message = p.locator("#kitExample").inner_text()
            self.assertEqual(p.evaluate("window.copied"), message)
            self.assertIn(message, guide)
            self.assertEqual(p.locator("#kitSample").is_visible(), topic == "做实验")
        with p.expect_download() as event:
            p.locator("#kitSample").click()
        self.assertEqual(event.value.suggested_filename, "linear.csv")
        self.assertIn(event.value.suggested_filename, message)
        table = event.value.path().read_bytes()
        self.assertEqual(table, b"x,y\n1,3\n2,5\n3,7\n4,9\n")
        self.assertIn("```csv\n" + table.decode("utf8") + "```", guide)
        p.locator('#nav [data-page="activity"]').click()
        p.locator("#kitShortcut").get_by_role("link").click()
        p.wait_for_url(self.url)
        p.go_back()
        p.locator("#kitShortcut").wait_for()
        self.assertEqual(self.posts, [])

    def test_copy_denied_selects_current_example_without_sending_it(self):
        p = self.page
        p.add_init_script("Object.defineProperty(navigator,'clipboard',{value:undefined})")
        self.open(sample())
        p.get_by_role("button", name="写报告", exact=True).click()
        p.locator("#kitCopy").click()
        self.assertIn("手动复制", p.locator("#kitCopyNote").inner_text())
        self.assertEqual(p.evaluate("getSelection().toString()"), p.locator("#kitExample").inner_text())
        self.assertEqual(self.posts, [])

    def test_rapid_refresh_shares_one_read_and_displays_new_activity(self):
        p = self.page
        self.open(sample())
        self.projection["leisure"]["computer"] = sample(recent=[record(1,"running",0)])
        initial = self.requests.count("/api/leisure")
        p.evaluate("Promise.all(Array.from({length:12},()=>loadLeisure()))")
        self.assertEqual(self.requests.count("/api/leisure"),initial+1)
        self.assertTrue(p.locator("#kitControls").get_by_text("停止任务并收回").is_visible())
        self.projection["leisure"]["computer"] = sample(recent=[record(1)])
        self.projection["leisure"]["computer"]["recent"][0]["results"][0]["label"]="任务 1"
        p.locator("#kitJobs").get_by_text("打开结果").wait_for()
        self.assertTrue(p.locator("#kitControls").get_by_text("停止任务并收回").is_hidden())
        self.assertEqual(self.posts, [])

    def test_installation_and_restart(self):
        p = self.page
        self.open(sample("absent"))
        self.projection["leisure"]["computer"] = sample("installing", revision=13, progress=28)
        p.get_by_role("button", name="一键安装").click()
        p.locator("#kitProgress").wait_for()
        self.assertEqual(self.posts,[dict(action="computer_install", revision=12)])
        self.assertEqual(p.locator("#kitProgress").get_attribute("value"),"28")
        self.projection["leisure"]["computer"] = sample(revision=13)
        p.get_by_text("按需启用", exact=True).wait_for()
        self.assertTrue(p.locator("#kitProgress").is_hidden())
        p.reload()
        p.get_by_text("按需启用", exact=True).wait_for()
        for status, action in [("interrupted","继续安装"),("update_required","更新组件"),("failed","继续安装")]:
            self.refresh(sample(status))
            self.assertTrue(p.get_by_role("button", name=action).is_visible())
        self.refresh(sample(enabled=False))
        self.assertTrue(p.get_by_role("button", name="启用", exact=True).is_visible())
        self.assertTrue(p.locator("#kitWindow").is_hidden())
        self.assertEqual(len(self.posts),1)

    def test_all_eight_jobs_and_diagnostic_rows_survive_refresh(self):
        p = self.page
        rows = [record(1,"running",0), record(2,"failed"), record(3,"partial"),
                record(4,"error",0), record(5,"interrupted",0), record(6), record(7), record(8,count=8)]
        rows[1]["label"] = "<em>文件</em>"
        rows[1]["results"][0]["label"] = rows[1]["label"]
        self.open(sample(recent=rows))
        jobs = p.locator("#kitJobs")
        self.assertEqual(jobs.locator("article").count(), 8)
        self.assertEqual(jobs.locator("em").count(), 0)
        self.assertTrue(p.locator("#kitControls").get_by_text("停止任务并收回").is_visible())
        self.assertTrue(jobs.get_by_role("button", name="打开诊断").is_visible())
        p.get_by_role("button", name="需关注", exact=True).click()
        self.assertEqual(jobs.locator("article").count(), 4)
        p.get_by_role("button", name="有结果", exact=True).click()
        self.assertEqual(jobs.locator("article").count(), 4)
        job = jobs.locator("article").filter(has_text="任务 8")
        job.locator("summary").click()
        pick = job.get_by_role("button", name="打开结果").last
        pick.focus()
        rows[0] = record(1)
        self.refresh(sample(recent=rows))
        self.assertEqual(jobs.locator("article").count(), 5)
        self.assertTrue(job.locator("details[open]").is_visible())
        self.assertTrue(pick.evaluate("el=>el===document.activeElement"))
        pick.click()
        p.locator("#kitMessage").get_by_text("已请求在本机打开结果文件夹。").wait_for()
        self.assertEqual(self.posts,[dict(action="computer_open",job=rows[-1]["job"],
                                          step=rows[-1]["results"][-1]["step"],revision=12)])

    def test_new_disclosure_is_bound_to_the_handoff_and_skipped_on_earlier_servers(self):
        p = self.page
        self.open(sample())
        p.locator("#kitWindow summary").click()
        self.assertTrue(p.locator("#kitReading").is_hidden())
        p.get_by_role("button",name="交出 Word",exact=True).click()
        p.wait_for_function("document.querySelector('#kitMessage').textContent === ''")
        self.assertEqual(self.posts,[dict(action="computer_lend",revision=12,app="word")])
        self.refresh(sample(readout_supported=True))
        p.locator("#kitReading").wait_for()
        self.assertIn("计算器当前数字",p.locator("#kitReading").inner_text())
        p.get_by_role("button",name="交出 计算器",exact=True).click()
        p.wait_for_function("document.querySelector('#kitMessage').textContent === ''")
        self.assertEqual(self.posts[-1],dict(action="computer_lend",revision=12,app="calculator",readout=True))
        self.refresh(sample(readout_supported=True,window=dict(status="lent",app="excel")))
        p.get_by_text("立即收回", exact=True).wait_for()
        self.assertTrue(p.locator("#kitReading").is_hidden())

    def test_unavailable_clears_controls_and_recovers_without_replaying_posts(self):
        p = self.page
        self.open(sample())
        self.assertNotIn("Cannot read", p.locator("#footStamp").inner_text())
        p.locator("#kitWindow summary").click()
        self.assertEqual(p.locator("#kitApps button").count(), 3)
        self.refresh(dict(status="unavailable"))
        self.assertTrue(p.locator("#kitWindow").is_hidden())
        self.assertEqual(p.locator("#kitApps button").count(), 0)
        self.assertEqual(p.locator("#recordSync").get_attribute("data-state"), "error")
        self.assertTrue(p.locator("#kitEmpty").is_hidden())
        self.refresh(sample(window=dict(status="selecting",app="word")))
        self.assertIn("切换到Word",p.locator("#kitIntro").inner_text())
        self.refresh(sample(window=dict(status="lent",app="word")))
        self.assertTrue(p.get_by_text("立即收回",exact=True).is_visible())
        self.failure = "stale_revision"
        p.get_by_text("立即收回",exact=True).click()
        p.get_by_text("设置已在别处更改，请核对后再操作。",exact=True).and_(p.locator("#kitMessage")).wait_for()
        p.locator("#kitMode").filter(has_text="状态不可用").wait_for()
        self.failure = None
        self.refresh(sample(revision=13))
        self.assertEqual(p.locator("#recordSync").get_attribute("data-state"), "live")
        self.assertEqual(self.posts,[dict(action="computer_stop",revision=12)])
        self.assertTrue(p.locator("#kitControls").get_by_text("停止任务并收回").is_hidden())
        self.assertIn("未交出",p.locator("#kitAccess").inner_text())

    def test_draft_has_a_separate_receipt_and_never_claims_delivery(self):
        p = self.page
        p.set_viewport_size({"width":354,"height":812})
        pending = record(1, "draft_unknown", 0)
        pending.update(label="填写未发送草稿", code="draft_unconfirmed_no_retry")
        self.open(sample(window_enabled=True, draft_supported=True, recent=[pending]))
        self.assertIn("只填草稿，不发送",p.locator("#kitDraftHint").inner_text())
        jobs = p.locator("#kitJobs").inner_text()
        self.assertIn("草稿待核对",jobs)
        self.assertIn("不会重复填写",jobs)
        self.assertNotIn("QQ 受理",jobs)
        self.assertEqual(p.locator("#kitJobs").locator("img,a,button").count(),0)
        self.assertFalse(p.evaluate("document.documentElement.scrollWidth > innerWidth+1"))

    def test_private_screen_and_foreground_choices_are_independent(self):
        p = self.page
        p.set_viewport_size({"width":354,"height":812})
        flags = dict(screen_enabled=True, vision_enabled=False, window_enabled=False)
        self.open(sample(**flags))
        self.assertIn("DSH",p.locator("#kitVisionHint").inner_text())
        self.assertIn("最长 3 分钟",p.locator("#kitRemoteHint").inner_text())
        sequence = [
            ("允许模型看图","vision_on",{"vision_enabled":True},"关闭模型看图"),
            ("允许私聊交接","window_on",{"window_enabled":True},"关闭私聊交接"),
            ("关闭模型看图","vision_off",{"vision_enabled":False},"允许模型看图"),
            ("关闭私聊交接","window_off",{"window_enabled":False},"允许私聊交接")]
        for i,(button,action,next_flags,after) in enumerate(sequence,12):
            flags.update(next_flags)
            self.projection["leisure"]["computer"] = sample(revision=i+1,**flags)
            p.get_by_role("button",name=button,exact=True).click()
            p.get_by_role("button",name=after,exact=True).wait_for()
            self.assertEqual(self.posts[-1],dict(action="computer_"+action,revision=i))
            self.assertTrue(p.get_by_role("button",name="关闭主屏截图").is_visible())
            self.assertTrue(p.evaluate("document.documentElement.scrollWidth <= innerWidth+1"))
        self.assertEqual(len(self.posts),4)
        self.refresh(sample(window_enabled=True,window=dict(status="lent",app="qq",source="qq")))
        p.locator("#kitRemoteState").filter(has_text="QQ 使用中").wait_for()
        self.assertIn("QQ 窗口已交出",p.locator("#kitAccess").inner_text())
        self.assertTrue(p.locator("#kitVisionHint").is_hidden())

    def test_primary_screen_switch_and_receipts_never_offer_a_saved_image(self):
        p = self.page
        self.open(sample())
        panel = p.locator("#kitSnapshot")
        self.assertIn("3 秒",panel.inner_text())
        self.assertIn("主 QQ",panel.inner_text())
        self.assertIn("已关闭",panel.inner_text())
        self.assertEqual(self.posts,[])
        self.projection["leisure"]["computer"] = sample(revision=13,screen_enabled=True)
        panel.get_by_role("button",name="允许主屏截图").click()
        panel.get_by_role("button",name="关闭主屏截图").wait_for()
        self.assertIn("仅主 QQ 私聊",panel.inner_text())
        self.assertIn("未交出",p.locator("#kitAccess").inner_text())
        rows=[record(n,status,0) for n,status in enumerate(("captured","accepted","unconfirmed","error"),1)]
        rows[-1]["code"]="screen_cancelled"
        self.projection["leisure"]["computer"] = sample(revision=14,recent=rows)
        panel.get_by_role("button",name="关闭主屏截图").click()
        panel.get_by_role("button",name="允许主屏截图").wait_for()
        self.assertEqual(self.posts,[dict(action="computer_screen_on",revision=12),dict(action="computer_screen_off",revision=13)])
        jobs=p.locator("#kitJobs")
        self.assertIn("QQ 接口已受理",jobs.inner_text())
        self.assertIn("已在电脑上取消",jobs.inner_text())
        self.assertIn("发送待确认",jobs.inner_text())
        self.assertEqual(jobs.locator("img,button,a").count(),0)
        p.get_by_role("button",name="需关注",exact=True).click()
        self.assertEqual(jobs.locator("article").count(),3)
        self.refresh(sample(window=dict(status="lent",app="word")))
        self.assertTrue(panel.locator("button").is_disabled())
        self.refresh(sample(enabled=False))
        self.assertTrue(panel.is_hidden())
        self.refresh(sample(screen_enabled=None))
        self.assertTrue(panel.is_hidden())
        self.assertEqual(len(self.posts),2)

    def test_persona_probe_start_preview_and_removal_are_deliberate(self):
        from playwright.sync_api import expect
        p = self.page
        self.projection["leisure"]["persona_link"] = 1
        self.open(sample())
        metrics = dict(active=1, done=2, failed=1, other=0, timed=2, median=425, worst=540)
        info = dict(online=True, available=True, previous=0, stats=metrics, preview="d"*64)
        def reply(route):
            if len(self.posts)==1:
                return route.fulfill(status=503, json={"ok":False, "code":"persona_offline"})
            return route.fulfill(json=dict(ok=True, persona=info))
        self.reply = reply
        self.assertEqual(self.posts, [])
        p.locator("#peerProbe").evaluate("b=>b.click()")
        self.assertEqual(self.posts, [])
        self.assertTrue(p.locator("#peerShare").is_hidden())
        self.assertTrue(p.locator("#peerStart").is_hidden())
        p.locator("#peerProbe").click()
        p.locator("#peerStart").click()
        expect(p.locator("#peerDetails")).to_contain_text("425 ms")
        self.assertEqual(self.posts, [dict(action="computer_persona_"+op, revision=12)
                                     for op in ("probe", "start")])
        self.assertEqual(p.locator("#peerOpen a").count(), 2)
        p.locator("#peerGuide summary").focus()
        p.keyboard.press("Enter")
        expect(p.locator("#peerGuide")).to_contain_text("未关联待办")
        self.assertTrue(p.locator("#peerGuide p").first.is_visible())
        self.assertEqual(len(self.posts), 2)
        self.assertTrue(p.locator("#peerRemove").is_hidden())
        info["previous"] = 1700000000100
        p.locator("#peerShare").click()
        p.locator("#peerRemove").wait_for()
        self.assertEqual(self.posts[-1], dict(action="computer_persona_share", revision=12,
                                              preview="d"*64, previous=0))
        for width in (1366,1040,768,390,320):
            p.set_viewport_size(dict(width=width,height=895))
            self.assertTrue(p.locator("#kitPeer").evaluate("""el=>{
              const r=[...el.querySelectorAll('button,a')].map(b=>b.getBoundingClientRect()).filter(b=>b.width>0);
              return el.scrollWidth<=el.clientWidth+1 && r.every((a,i)=>a.left>=0 && a.right<=innerWidth+1 &&
                r.slice(i+1).every(b=>a.left>=b.right-1||a.right<=b.left+1||a.top>=b.bottom-1||a.bottom<=b.top+1))
            }"""),width)
        info["previous"] = 0
        p.locator("#peerRemove").click()
        expect(p.locator("#peerReceipt")).to_contain_text("已移除")
        self.assertEqual(self.posts[-1], dict(action="computer_persona_remove", revision=12, previous=1700000000100))
        self.refresh(sample(revision=13))
        expect(p.locator("#peerReview")).to_be_hidden()
        self.assertEqual(len(self.posts),4)
        self.assertTrue(all("18660" not in r for r in self.requests))

    def test_validation_is_manual_and_revision_bound(self):
        p=self.page
        data=dict(v=1,runs=[])
        self.projection["leisure"]["checks"]=data
        self.open(sample())
        p.locator("#checkToggle").click()
        options=p.locator("#checkCases input:checked")
        selected=lambda:options.evaluate_all("els=>els.map(e=>e.value)")
        self.assertEqual(selected(),["map","files"])
        p.locator("#checkApps").click()
        self.assertEqual(selected(),["map","files","browser","lab","excel","word"])
        p.locator("#checkCases input[value=workflow]").check()
        self.assertIn("workflow",selected())
        p.locator("#checkCases input[value=calculator]").check()
        self.assertTrue(p.locator("#checkCalc").is_visible())
        p.locator("#checkQuick").click()
        self.assertTrue(p.locator("#checkCalc").is_hidden())
        p.locator("#checkRounds").select_option("3")
        p.locator("#checkGoal").fill("99")
        self.assertTrue(p.locator("#checkStart").is_disabled())
        p.locator("#checkGoal").fill("1250")
        p.evaluate("loadLeisure()")
        self.assertEqual(p.locator("#checkGoal").input_value(),"1250")
        self.assertEqual(self.posts,[])
        self.assertTrue(p.locator("#checkShare").is_hidden())
        self.assertTrue(p.locator("#checkLink").is_hidden())
        run=dict(at=1700000000000,id="b"*32,revision=12,goal=1250,rounds=3,tests=selected(),
                 status="running",samples=[],shared="none")
        data["runs"]=[run]
        p.locator("#checkStart").click()
        p.locator("#checkStop").wait_for()
        self.assertEqual(self.posts,[dict(action="computer_bench",revision=12,previous="",
                                          goal=1250,tests=run["tests"],rounds=3)])
        self.assertTrue(p.locator("#checkRounds").is_disabled())
        run.update(status="stopped")
        p.locator("#checkStop").click()
        p.locator("#checkStart").wait_for()
        self.assertEqual(self.posts[1],dict(action="computer_bench_stop",revision=12,previous=run["id"]))
        run["tests"]=["calculator","map"]
        self.refresh(sample())
        p.wait_for_function("document.getElementById('checkSummary').textContent.includes('/6')")
        p.locator("#checkReuse").click()
        self.assertEqual(selected(),["map"])
        self.assertFalse(p.locator("#checkCases input[value=calculator]").is_checked())
        self.assertTrue(p.locator("#checkShare").is_hidden())
        self.assertTrue(all("18660" not in r for r in self.requests))

    def test_validation_history_share_and_responsive_layout(self):
        p=self.page
        latest=dict(at=1700000003000,id="a"*32,revision=12,goal=500,rounds=2,shared="none",
                    tests=["map","workflow","persona"],status="partial",
                    samples=[dict(test=t,code="ok",ms=ms) for t,ms in
                             [("map",150),("map",160)]]+
                            [dict(test="workflow",ms=700,code="ok",steps=[100,200,400]) for _ in range(2)]+
                            [dict(test="persona",code="ok",ms=900)]+
                            [dict(test="persona",code="persona_offline",ms=800)])
        earlier=dict(latest,id="c"*32,at=1700000000000,tests=["map"],status="complete",
                     samples=latest["samples"][:2])
        self.projection["leisure"]["checks"]=dict(v=1,runs=[latest,earlier])
        self.open(sample(recent=[dict(record(1),elapsed_ms=1430)]))
        self.assertIn("1.43 秒",p.locator("#kitJobs").inner_text())
        p.locator("#checkToggle").click()
        chart=p.locator("#checkChart")
        self.assertIn("155 ms",chart.inner_text())
        self.assertIn("P95 160 ms",chart.inner_text())
        workflow=chart.locator("details").filter(has_text="跨应用报告")
        workflow.evaluate("el=>el.open=true")
        self.assertIn("Excel 100 ms · Python 200 ms · Word 400 ms",workflow.inner_text())
        self.assertNotIn("按键",workflow.inner_text())
        self.assertIn("请启动本机 Persona",chart.inner_text())
        self.assertTrue(p.locator("#checkLink").is_hidden())
        p.locator("#checkHistory").select_option(earlier["id"])
        self.assertTrue(p.locator("#checkShare").is_hidden())
        self.assertEqual(chart.locator("details").count(),1)
        p.locator("#checkReuse").click()
        self.assertEqual(p.locator("#checkGoal").input_value(),"500")
        self.assertEqual(p.locator("#checkRounds").input_value(),"2")
        self.assertEqual(p.locator("#checkCases input:checked").count(),1)
        p.locator("#checkHistory").select_option(latest["id"])
        p.locator("#checkCases input[value=calculator]").check()
        p.add_style_tag(content="#kitBench :is(button,summary,p){font-size:17px!important}")
        for width in (1440,1181,1024,950,768,540,390,320):
            p.set_viewport_size(dict(width=width,height=830))
            self.assertTrue(p.locator("#kitBench").evaluate("""el=>{
              const rects=[...el.querySelectorAll('button,select,input,summary,a')].map(b=>b.getBoundingClientRect()).filter(b=>b.width>0)
              return el.scrollWidth<=el.clientWidth+1 && el.closest('main').scrollWidth<=el.closest('main').clientWidth+1 &&
                 rects.every((a,i)=>a.right<=innerWidth+1 && a.left>=-1 && rects.slice(i+1).every(b=>
                    a.left>=b.right-1||a.right<=b.left+1||a.top>=b.bottom-1||a.bottom<=b.top+1))
            }"""),width)
        self.assertEqual(self.posts,[])
        latest["shared"]="listed"
        p.locator("#checkShare").click()
        p.locator("#checkLink").wait_for()
        self.assertEqual(self.posts,[dict(action="computer_bench_share",previous=latest["id"],revision=12)])
        self.assertTrue(p.locator("#checkShare").is_disabled())
        self.assertTrue(all("18660" not in r for r in self.requests))

    def test_reflow_and_keyboard_navigation(self):
        p = self.page
        item = record(1,"partial",2)
        item["label"] = "LongLabel"*26
        item["results"][0]["label"] = "Other"*24
        self.open(sample(recent=[item]))
        for selector in ("#kitWindow", "#kitHow", "#kitJobs"):
            p.locator(selector+" summary").click()
        p.add_style_tag(content="#computerKit :is(button,summary,p){font-size:17px!important}")
        for width in (1470,1181,1024,901,900,720,490,390,320):
            p.set_viewport_size(dict(width=width,height=820))
            self.assertTrue(p.locator("#computerKit").evaluate("""el=>{
              const main=el.closest('main')
              const hits=[...el.querySelectorAll('button,a,summary')].map(b=>b.getBoundingClientRect()).filter(b=>b.width)
              return main.scrollWidth<=main.clientWidth+1 && el.scrollWidth<=el.clientWidth+1 &&
                hits.every((a,i)=>a.right<=innerWidth+1 && a.left>=-1 &&
                  hits.slice(i+1).every(b=>a.left>=b.right-1||a.right<=b.left+1||
                     a.top>=b.bottom-1||a.bottom<=b.top+1))
            }"""), width)
        p.locator('#nav [data-page="activity"]').press("Enter")
        p.locator("#kitShortcut").wait_for()
        p.locator('#nav [data-page="computer"]').press("Enter")
        p.locator("#computerKit").wait_for()
        self.assertEqual(self.posts, [])


if __name__ == "__main__":
    unittest.main()
