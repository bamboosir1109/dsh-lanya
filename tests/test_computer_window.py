"""Synthetic Windows controls and real per-job state. Never touch a live window."""
import hashlib
import json
from pathlib import Path
import secrets
import sys
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from life_state import LifeError, Store
import computer_runtime as kit
import computer_sky as sky
import computer_tasks as tasks
import computer_window as window
import computer_navigation as nav


def row(name, role="button", n=1, **values):
    return dict(name=name,role=role,id=f"{n:064x}",x=10,y=20,width=18,height=14,**values)


def tabs(contacts=False):
    return dict(window="a"*64,controls=[
        row("消息 25条未读","switch",1,state=not contacts),
        row("联系人","switch",2,state=contacts),row("发送"),row("授权"),row("确认"),
        row("联系人","radio"),row("支付"),row("聊天内容","text")])


class PrivateWindowTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path=Path(temp.name).resolve()
        self.store=Store(kit.mkdir(path/"data"),"a"*32)
        self.base=kit.folder(self.store,create=True)
        self.at=int(time.time()*1000)-1000
        kit.save(self.base/"state.json",dict(version=kit.VERSION,enabled=True,status="ready",
                 actor=self.store.actor,revision=1,window_since=self.at-2000))
        self.job=secrets.token_hex(16)
        self.text="请操作 QQ，切到联系人"
        self.proof=dict(at=self.at,label="QQ",intent="operate")
        self.foreground=self.enterContext(patch.object(sky,"foreground",
            return_value=dict(hwnd=17,pid=99,last=501,exe="QQ.exe")))
        self.signer=self.enterContext(patch.object(window,"publisher",return_value="qq"))
        self.snapshot=self.enterContext(patch.object(sky,"sky",return_value={"view":tabs()}))
        self.extension=self.enterContext(patch.object(sky,"process",return_value=dict(pressed=True)))

    def call(self, action="observe", *, job=None, proof=True, text=None, **args):
        request=dict(args=dict(action=action,**args),revision=1,job=job or self.job,
                     step=secrets.token_hex(16),direct_text=text or self.text)
        if proof:
            request["window_proof"]=self.proof if proof is True else proof
        return tasks.dispatch(self.store,request)

    def test_real_store_one_job_and_one_app(self):
        with self.assertRaisesRegex(LifeError,"handoff_required"):
            self.call(proof=False)
        self.foreground.assert_not_called()
        view=self.call()["data"]
        self.assertEqual(view["reading"],dict(section="消息"))
        self.assertEqual([b["name"] for b in view["buttons"]],["联系人"])
        button=view["buttons"][0]["id"]
        self.assertEqual(tasks.active_state(self.store)["window"]["source"],"qq")
        for change in [dict(proof=False),dict(job=secrets.token_hex(16)),dict(proof=dict(self.proof,intent="inspect"))]:
            with self.assertRaises(LifeError):
                self.call("press",button=button,**change)
        with self.assertRaises(LifeError):
            self.call("observe",app="excel")
        self.extension.assert_not_called()
        self.snapshot.side_effect=[{"view":tabs()},{"view":tabs(True)}]
        after=self.call("press",button=button)["data"]
        self.assertTrue(after["observed_after"])
        self.assertEqual(after["invoked"],"联系人")
        self.assertEqual(after["reading"],dict(section="联系人"))
        self.assertEqual(self.extension.call_count,1)
        self.assertEqual(self.extension.call_args.args[1]["control"]["name"],"联系人")
        with self.assertRaises(LifeError):
            self.call("press",button=button)
        window.release(self.store,1,self.job,self.proof,self.text)
        self.assertEqual(sky.handoff(self.store,1)["status"],"ended")
        with self.assertRaisesRegex(LifeError,"handoff_ended"):
            self.call()
        self.assertEqual(self.extension.call_count,1)
        for p in self.base.rglob("*.json"):
            raw=p.read_text("utf8")
            for private in ["25条未读","聊天内容",self.text]:
                self.assertNotIn(private,raw)

    def test_clock_permission_and_named_app_are_independent(self):
        for args in [dict(label="Word"), dict(at=True), dict(intent="press"),
                     dict(at=self.at-181000),dict(at=self.at+50000),dict(at=self.at-3000)]:
            with self.assertRaises(LifeError):
                self.call(proof=dict(self.proof,**args))
        for label,text in [("QQ","QQnet"),("QQ","转到别处"),("Word","password"),
                           ("浏览","浏览器"),("管理工具","管理工具"),("Codex","Codex")]:
            with self.assertRaises(LifeError):
                self.call(proof=dict(self.proof,label=label),text=text)
        kit.manage(self.store,"window_off",1)
        with self.assertRaises(LifeError):
            self.call()
        self.assertFalse(self.foreground.called or self.signer.called or self.snapshot.called)
        self.assertFalse(tasks.active_state(self.store)["window_enabled"])

    def test_read_only_or_mismatched_focus_cannot_press(self):
        self.proof["intent"]="inspect"
        btn=self.call()["data"]["buttons"][0]["id"]
        with self.assertRaisesRegex(LifeError,"observation_required"):
            self.call("press",button=btn)
        with self.assertRaises(LifeError):
            self.call("press",button=btn,proof=dict(self.proof,intent="operate"))
        window.release(self.store,1,secrets.token_hex(16),self.proof,self.text)
        self.assertEqual(sky.handoff(self.store,1)["status"],"lent")
        lease=kit.load(self.base/"window.json")
        self.foreground.return_value={**lease["identity"],"last":502}
        self.assertEqual(sky.handoff(self.store,1)["status"],"ended")
        self.foreground.return_value=lease["identity"]
        with self.assertRaises(LifeError):
            self.call()
        self.extension.assert_not_called()

    def test_no_retry_after_rejected_navigation_even_with_another_view(self):
        button=self.call()["data"]["buttons"][0]["id"]
        self.extension.return_value=dict(pressed=False,unavailable=True)
        with self.assertRaisesRegex(LifeError,"navigation_unavailable"):
            self.call("press",button=button)
        second=self.call()["data"]["buttons"][0]["id"]
        with self.assertRaisesRegex(LifeError,"handoff_ended"):
            self.call("press",button=second)
        self.assertEqual(self.extension.call_count,1)

    def test_screen_repaint_or_foreground_change_invalidates_control(self):
        original=dict(self.foreground.return_value)
        for changed in [dict(window="b"*64),dict(truncated=True),dict(controls=tabs(True)["controls"])]:
            self.job=secrets.token_hex(16)
            self.snapshot.return_value={"view":tabs()}
            btn=self.call()["data"]["buttons"][0]["id"]
            self.snapshot.return_value={"view":dict(tabs(),**changed)}
            with self.assertRaisesRegex(LifeError,"press_unconfirmed_no_retry"):
                self.call("press",button=btn)
            with self.assertRaises(LifeError):
                self.call("press",button=btn)
            window.release(self.store,1,self.job,self.proof,self.text)
        self.snapshot.return_value={"view":tabs()}
        self.job=secrets.token_hex(16)
        btn=self.call()["data"]["buttons"][0]["id"]
        self.foreground.return_value={**original,"hwnd":18}
        with self.assertRaises(LifeError):
            self.call("press",button=btn)
        self.extension.assert_not_called()

    def test_manual_grant_stays_scoped_when_model_echoes_program_name(self):
        path=self.base/"state.json"
        config=kit.load(path)
        config.pop("window_since")
        kit.save(path,config)
        original=dict(app="word",status="lent",revision=1,identity=self.foreground.return_value,
                      expires=time.time()+80,nonce="e"*32,readout=False)
        kit.save(self.base/"window.json",original)
        self.proof["label"]="Word"
        self.text="Word 往前翻一页"
        self.snapshot.return_value={"view":dict(window="b"*64,controls=[row("上一页"),row("发送")])}
        data=self.call()["data"]
        self.assertNotIn("reading",data)
        self.assertEqual(len(data["buttons"]),1)
        self.assertEqual(data["buttons"][0]["name"],"上一页")
        with self.assertRaisesRegex(LifeError,"wrong_window"):
            self.call(text="帮我看看 QQ 窗口",proof=dict(self.proof,label="QQ"))
        self.assertEqual(kit.load(self.base/"window.json"),original)

    def test_foreground_publisher_is_verified_before_binding(self):
        self.foreground.return_value["exe"]="other.exe"
        with self.assertRaisesRegex(LifeError,"wrong_window"):
            self.call()
        self.foreground.return_value["exe"]="QQ.exe"
        self.signer.side_effect=LifeError("window_unverified")
        with self.assertRaisesRegex(LifeError,"window_unverified"):
            self.call()
        self.assertFalse((self.base/"window.json").exists())
        self.snapshot.assert_not_called()

    def test_browser_and_office_are_bound_to_actual_program(self):
        self.foreground.return_value["exe"]="msedge.exe"
        self.signer.return_value="edge"
        self.snapshot.return_value={"view":dict(window="a"*64,
            controls=[row(k) for k in ("下一页","提交","同意","已发送","删除","确认","播放")])}
        self.text="让浏览器翻一页"
        self.proof["label"]="浏览器"
        data=self.call(app="browser")["data"]
        self.assertEqual(data["application"],"edge")
        self.assertEqual([r["name"] for r in data["buttons"]],["下一页","播放"])
        window.release(self.store,1,self.job,self.proof,self.text)
        self.foreground.return_value["exe"]="WINWORD.EXE"
        self.text="帮我把 Word 调到适合的大小"
        self.proof["label"]="Word"
        self.snapshot.return_value={"view":dict(window="b"*64,controls=[row("放大"),row("另存为")])}
        with patch.object(sky,"locate",return_value=Path("WINWORD.EXE")), \
                patch.object(sky,"reading",return_value={"zoom_percent":100}):
            data=self.call(job=secrets.token_hex(16))["data"]
            self.assertEqual(data["reading"],dict(zoom_percent=100))
            self.assertEqual([r["name"] for r in data["buttons"]],["放大"])


class NavigationTest(unittest.TestCase):
    def test_qq_requires_unique_native_pair(self):
        for rows in [tabs()["controls"][:1],tabs()["controls"][1:],tabs()["controls"]+[row("联系人","switch",6,state=False)]]:
            self.assertEqual(nav.candidates("qq",rows),([],None))
        self.assertFalse(nav.label("qq",row("消息","button")))
        self.assertFalse(nav.label("qq",row("联系人也说可以","switch",state=False)))

    def test_only_limited_public_controls(self):
        self.assertTrue(nav.public_control("https://search.bilibili.com/all?keyword=test","下一页"))
        self.assertTrue(nav.public_control("https://www.bilibili.com/video/BV1234567890/","播放"))
        for url in ["https://example.org/search","https://www.bilibili.com/account","https://github.com/settings",
                    "https://github.com.evil.example/search","https://www.google.com/login"]:
            self.assertFalse(nav.public_control(url,"下一页"))
        for bad in ("提交","确认","支付","已发送","发送"):
            self.assertFalse(nav.public_control("https://www.google.com/search",bad))

    def test_live_toggle_requires_matching_runtime_geometry_and_off_state(self):
        calls=[]
        tag=NS(UIA_ButtonControlTypeId=1,UIA_TextControlTypeId=2,UIA_ImageControlTypeId=3,
               UIA_WindowControlTypeId=4,UIA_EditControlTypeId=5,UIA_MenuControlTypeId=6,
               UIA_ToolBarControlTypeId=7,UIA_DocumentControlTypeId=8,UIA_TogglePatternId=9,
               IUIAutomationTogglePattern=11,ToggleState_Off=0,tagPOINT=lambda x,y:(x,y))
        ctrl=row("联系人","switch",state=False)
        ctrl["id"]=hashlib.sha256(b"7:4.5.6").hexdigest()
        toggle=NS(CurrentToggleState=0,Toggle=lambda:calls.append("toggled"))
        toggle.QueryInterface=lambda kind:toggle
        node=NS(CurrentName="联系人",CurrentProcessId=7,GetRuntimeId=lambda:[4,5,6],
                CurrentIsEnabled=True,CurrentIsPassword=False,CurrentIsOffscreen=False,CurrentControlType=1,
                CurrentBoundingRectangle=NS(left=10,top=20,right=28,bottom=34),GetCurrentPattern=lambda kind:toggle)
        root=NS(CurrentProcessId=7)
        ui=NS(ControlViewWalker=NS(GetParentElement=lambda current:root),CompareElements=lambda x,y:x is y,
              ElementFromPoint=lambda point:node if point==(19,27) else None)
        action=nav.resolve(ui,tag,root,"qq",ctrl)
        self.assertEqual(calls,[])
        action()
        self.assertEqual(calls,["toggled"])
        for field,value in (("CurrentName","发送"),("CurrentIsPassword",True),("CurrentIsEnabled",False),
                            ("CurrentIsOffscreen",True),("CurrentProcessId",9)):
            with patch.object(node,field,value):
                self.assertIsNone(nav.resolve(ui,tag,root,"qq",ctrl))
        toggle.CurrentToggleState=1
        self.assertIsNone(nav.resolve(ui,tag,root,"qq",ctrl))
        self.assertEqual(calls,["toggled"])


if __name__=="__main__":
    unittest.main()
