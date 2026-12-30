"""Hermetic operator cases. No live account, real window, browser, Office or network."""
import io
import json
import os
from contextlib import contextmanager, ExitStack
from pathlib import Path
import secrets
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))

import computer_documents as documents
from computer_lab import decode, packages_for
from computer_materials import named_path, safe_name, walk, valid_root
import computer_runtime as kit
import computer_screen as screen
import computer_sky as sky
import computer_tasks as ct
import computer_web as web
from life_state import LifeError, Store, configured


class ComputerTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.data=kit.mkdir(self.root/"data")
        self.media=kit.mkdir(self.root/"cache")
        self.store=Store(self.data,"a"*32)
        self.base=kit.folder(self.store,create=True)
        kit.save(self.base/"state.json",dict(version=kit.VERSION,status="ready",actor=self.store.actor,
                                            revision=1,enabled=True,progress=100))
        self.raw=b"x,y\n1,3\n2,5\n"
        filename=f"media_{int(time.time()*1000)}_fcdd9931.csv"
        self.file=self.media/filename
        self.file.write_bytes(self.raw)
        self.request=dict(job=secrets.token_hex(16),step=secrets.token_hex(16),revision=1,
            direct_text="test",media_dir=str(self.media),files=[dict(file=filename,name="test.csv",
                size=len(self.raw),mtime_ns=str(self.file.stat().st_mtime_ns),digest=kit.sha(self.raw))])

    def call(self, action, *, callid=None, **args):
        req=dict(self.request,args=dict(action=action,**args),step=callid or secrets.token_hex(16))
        return ct.dispatch(self.store,req)

    def ids(self):
        return [self.call("list")["items"][0]["id"]]

    def test_trusted_storage_expands_short_temp_names_and_rejects_another_directory(self):
        # Use the original TemporaryDirectory spelling, which can contain
        # an 8.3 account directory even on a freshly installed Windows host.
        actual = Store(Path(self.temp.name) / "data", self.store.actor)
        self.assertEqual(kit.runtime(actual), self.base / kit.VERSION)
        self.assertEqual(kit.state(actual)["revision"], 1)
        other = Store(kit.mkdir(self.root / "short~1"), self.store.actor)
        with patch.object(Path, "resolve", return_value=self.data), self.assertRaises(LifeError) as caught:
            kit.folder(other)
        self.assertEqual(caught.exception.code, "unsafe_storage")

    def test_first_private_peer_bound_to_workspace_and_preset_only(self):
        kit.save(self.data/"lanya-config.json",{"adminQQ":[101,202]})
        with patch("project_conf.get",return_value="fixture"):
            for scope in ("group:101","private:202","private:0101","private:303",""):
                with self.subTest(scope=scope),self.assertRaises(LifeError):
                    configured(workspace=self.root,data=self.data,preset="fixture",scope=scope)
            self.assertNotEqual(self.store.actor,configured(workspace=self.root,data=self.data,
                                preset="fixture",scope="private:101").actor)
            with self.assertRaises(LifeError):
                configured(workspace=self.root,data=self.data,preset="other",scope="private:101")

    def test_install_failure_does_not_enable_and_install_can_resume(self):
        def fail(root,tick):
            tick(20)
            raise LifeError("download_digest_mismatch")
        with self.assertRaisesRegex(LifeError,"download_digest_mismatch"):
            kit.manage(self.store,"install",1,background=False,setup=fail)
        self.assertFalse(kit.state(self.store)["enabled"])
        self.assertEqual(kit.state(self.store)["progress"],20)
        with self.assertRaisesRegex(LifeError,"stale_revision"):
            kit.manage(self.store,"install",1)
        with patch("computer_runtime.verify",return_value=True):
            kit.manage(self.store,"install",2,background=False,setup=lambda root,tick:tick(98),
                       probe=lambda root:dict(opensky=True,lab=False))
        self.assertTrue(kit.state(self.store)["enabled"])
        self.assertFalse(ct.active_state(self.store)["capabilities"]["lab"])
        self.assertEqual([p["id"] for p in kit.REFS if p["state"]=="supported"],["opensky"])

    def test_control_rejects_args_and_stale_requests(self):
        for field in ("command","path","provider","url","agent","account"):
            with self.assertRaises(LifeError):
                ct.control(self.store,dict(action="computer_install",revision=1,**{field:"any"}))
        with self.assertRaises(LifeError):
            ct.control(self.store,dict(action="computer_lend",revision=1,app="arbitrary"))
        ct.control(self.store,dict(action="computer_stop",revision=1))
        self.assertTrue(kit.state(self.store)["enabled"])
        with self.assertRaisesRegex(LifeError,"computer_stopped"):
            self.call("list")
        ct.control(self.store,dict(action="computer_disable",revision=2))
        with self.assertRaisesRegex(LifeError,"computer_disabled"):
            self.call("list")

    def screen_call(self,action="capture",**changes):
        message=dict(tool="qq_screen_transport",cwd=str(self.root),agent_preset="fixture",
                     conversation_key="private:101",job=self.request["job"],
                     screen_at=int(time.time()*1000),revision=None if action=="capture" else 1,args=dict(action=action))
        return ct.screen_request(self.store,{**message,**changes})

    def allow_screen(self):
        kit.save(self.base/"state.json",dict(kit.state(self.store),screen_since=int(time.time()*1000)-2000))

    def test_screen_off_and_explicit_current_request_required(self):
        self.assertFalse(ct.active_state(self.store)["screen_enabled"])
        with patch.object(screen,"primary") as grab:
            with self.assertRaisesRegex(LifeError,"screen_off"):
                self.screen_call()
            for action in ("capture","screenshot","authorize","screen_on","accepted"):
                with self.assertRaisesRegex(LifeError,"invalid_computer_action"):
                    self.call(action)
            self.allow_screen()
            for args in (dict(screen_at=0),dict(screen_at=int(time.time()*1000)+5000),dict(recipient="other"),
                         dict(args=dict(action="capture",path="fake")),dict(job="other"),dict(revision=True)):
                with self.assertRaises(LifeError):
                    self.screen_call(**args)
            grab.assert_not_called()
        self.assertEqual(ct.active_state(self.store)["recent"],[])

    @unittest.skipUnless(os.name=="nt","Windows operator switch")
    def test_local_screen_switch_is_distinct_from_window_and_stop_revokes(self):
        with patch.object(screen,"primary") as grab:
            ct.control(self.store,dict(action="computer_screen_on",revision=1))
            state=ct.active_state(self.store)
            self.assertTrue(state["screen_enabled"])
            self.assertEqual(state["window"]["status"],"idle")
            with self.assertRaisesRegex(LifeError,"stale_revision"):
                ct.control(self.store,dict(action="computer_screen_off",revision=1))
            ct.control(self.store,dict(action="computer_screen_off",revision=2))
            self.assertFalse(ct.active_state(self.store)["screen_enabled"])
            ct.control(self.store,dict(action="computer_screen_on",revision=3))
            ct.control(self.store,dict(action="computer_stop",revision=4))
            self.assertFalse(ct.active_state(self.store)["screen_enabled"])
            self.assertTrue(ct.active_state(self.store)["enabled"])
            grab.assert_not_called()

    def test_screen_once_in_memory_and_transport_markers_only(self):
        self.allow_screen()
        with patch.object(screen,"primary",return_value=b"fixture-image-contents") as grab:
            frame=self.screen_call()
            self.assertIn("jpeg",frame)
            self.assertEqual(ct.active_state(self.store)["recent"][0]["status"],"captured")
            with self.assertRaises(LifeError):
                self.screen_call("accepted")
            self.assertEqual(self.screen_call("authorize")["stage"],"authorize")
            with self.assertRaisesRegex(LifeError,"screen_already_attempted"):
                self.screen_call("authorize")
            self.assertEqual(ct.active_state(self.store)["recent"][0]["status"],"unconfirmed")
            self.screen_call("accepted")
            item=ct.active_state(self.store)["recent"][0]
            self.assertEqual((item["status"],item["results"]),("accepted",[]))
            with self.assertRaisesRegex(LifeError,"screen_already_attempted"):
                self.screen_call()
            grab.assert_called_once()
        for p in self.base.rglob("*"):
            if p.is_file():
                self.assertIn(p.suffix,(".json",".lock"))
                self.assertNotIn(frame["jpeg"].encode(),p.read_bytes())
                self.assertNotIn(b"fixture-image-contents",p.read_bytes())
        self.assertNotIn(frame["jpeg"],json.dumps(item))

    def test_vision_requires_matching_accepted_transfer_and_permission(self):
        self.allow_screen()
        now = int(time.time()*1000)
        kit.save(self.base/"state.json",dict(kit.state(self.store),vision_since=now-1000))
        with patch.object(screen,"primary",return_value=b"fixture-image") as grab:
            value = self.screen_call(screen_at=now)
            self.assertIs(value["vision"],True)
            self.screen_call("authorize",screen_at=now)
            with self.assertRaises(LifeError):
                self.screen_call("review",screen_at=now)
            self.screen_call("accepted",screen_at=now)
            self.assertEqual(self.screen_call("review",screen_at=now),dict(stage="review", revision=1))
            with patch.object(time,"time",return_value=now/1000+301), self.assertRaises(LifeError):
                self.screen_call("review",screen_at=now)
            ct.control(self.store,dict(action="computer_vision_off",revision=1))
            self.assertFalse(ct.active_state(self.store)["vision_enabled"])
            self.assertTrue(ct.active_state(self.store)["screen_enabled"])
            for rev in [1,2]:
                with self.assertRaises(LifeError):
                    self.screen_call("review",screen_at=now,revision=rev)
            grab.assert_called_once()

    @unittest.skipUnless(os.name=="nt","Windows operator switch")
    def test_independent_permission_switches_and_stop(self):
        with self.assertRaisesRegex(LifeError,"screen_off"):
            ct.control(self.store,dict(action="computer_vision_on",revision=1))
        for i, (action,expected) in enumerate([
                ("window_on",(False,False,True)), ("screen_on",(True,False,True)),
                ("vision_on",(True,True,True)), ("window_off",(True,True,False)),
                ("screen_off",(False,False,False)), ("window_on",(False,False,True)),
                ("stop",(False,False,False))],1):
            ct.control(self.store,dict(action="computer_"+action,revision=i))
            state=ct.active_state(self.store)
            self.assertEqual(tuple(state[k+"_enabled"] for k in ("screen","vision","window")),expected)
            self.assertEqual(state["window"]["status"],"idle")

    def test_screen_revoke_and_cancel_consume_only_one_request(self):
        self.allow_screen()
        with patch.object(screen,"primary",side_effect=LifeError("screen_cancelled")):
            with self.assertRaisesRegex(LifeError,"screen_cancelled"):
                self.screen_call()
            self.assertEqual(ct.active_state(self.store)["recent"][0]["code"],"screen_cancelled")
        with patch.object(screen,"primary",return_value=b"fixture"):
            with self.assertRaisesRegex(LifeError,"screen_already_attempted"):
                self.screen_call()
            job=secrets.token_hex(16)
            self.screen_call(job=job)
            kit.manage(self.store,"stop",1)
            with self.assertRaisesRegex(LifeError,"computer_stopped"):
                self.screen_call("authorize",job=job)
        self.allow_screen()
        def stop(check):
            check()
            kit.manage(self.store,"stop",2)
            return b"must not be returned"
        with patch.object(screen,"primary",side_effect=stop):
            with self.assertRaisesRegex(LifeError,"computer_stopped"):
                self.screen_call(job=secrets.token_hex(16))

    @contextmanager
    def _memory_dc(self, width, height):
        # Only ever draw into a blank memory DC with our own selected bitmap.
        import ctypes as c
        from ctypes import wintypes as w
        gdi=c.WinDLL("gdi32")
        with ExitStack() as stack:
            src=screen._api(gdi,"CreateCompatibleDC",w.HDC,w.HDC)(None)
            self.assertTrue(src)
            stack.callback(gdi.DeleteDC,w.HDC(src))
            pixels=c.c_void_p()
            info=struct.pack("<IiiHHIIiiII",40,width,-height,1,32,0,0,0,0,0,0)
            dib=screen._api(gdi,"CreateDIBSection",w.HBITMAP,w.HDC,c.c_void_p,w.UINT,c.c_void_p,w.HANDLE,w.DWORD)
            handle=dib(src,info,0,c.byref(pixels),None,0)
            self.assertTrue(handle and pixels.value)
            stack.callback(gdi.DeleteObject,w.HBITMAP(handle))
            select=screen._api(gdi,"SelectObject",w.HGDIOBJ,w.HDC,w.HGDIOBJ)
            stack.callback(select,src,select(src,handle))
            yield src,pixels

    @unittest.skipUnless(os.name=="nt","Windows in-memory bitmap")
    def test_primary_encoder_reads_only_a_synthetic_memory_bitmap(self):
        import ctypes as c
        width,height=2400,1200
        with self._memory_dc(width,height) as (src,pixels):
            c.memset(pixels,120,width*height*4)
            with patch.object(screen,"_encode",wraps=screen._encode) as encode:
                frame=screen._copy(src,width,height)
            self.assertEqual([req.args[-1] for req in encode.call_args_list],[None])
            self.assertTrue(frame.startswith(b"\xff\xd8\xff") and frame.endswith(b"\xff\xd9"))
            self.assertEqual(struct.unpack_from(">HH",frame,frame.index(b"\xff\xc0")+5),(960,1920))
            self.assertLess(len(frame),screen.MAX_BYTES)

    @unittest.skipUnless(os.name=="nt","Windows in-memory bitmap")
    def test_dense_jpeg_fits_by_reencoding_one_bitmap_at_the_same_resolution(self):
        import ctypes as c
        import random
        width,height=1920,1080
        size=width*height*4
        with self._memory_dc(width,height) as (src,pixels):
            c.memmove(pixels,random.Random(617).randbytes(size),size)
            with patch.object(screen,"MAX_BYTES",size):
                original=screen._copy(src,width,height)
            # Trigger the fallback even on systems whose default JPEG quality differs.
            cap=min(screen.MAX_BYTES,len(original)-1)
            with patch.object(screen,"MAX_BYTES",cap), patch.object(screen,"_encode",wraps=screen._encode) as encode:
                frame=screen._copy(src,width,height)
            self.assertGreater(encode.call_count,1)
            self.assertEqual(len({id(req.args[2]) for req in encode.call_args_list}),1)
            self.assertLessEqual(len(frame),cap)
            self.assertTrue(frame.startswith(b"\xff\xd8\xff") and frame.endswith(b"\xff\xd9"))
            self.assertEqual(struct.unpack_from(">HH",frame,frame.index(b"\xff\xc0")+5),(height,width))

    @unittest.skipUnless(os.name=="nt","Windows in-memory bitmap")
    def test_jpeg_drops_impossible_frames_and_never_retries_other_errors(self):
        import ctypes as c
        with self._memory_dc(48,48) as (src,pixels):
            c.memset(pixels,79,48*48*4)
            with patch.object(screen,"MAX_BYTES",1), patch.object(screen,"_encode",wraps=screen._encode) as encode:
                with self.assertRaisesRegex(LifeError,"screen_too_large"):
                    screen._copy(src,48,48)
            self.assertEqual([req.args[-1] for req in encode.call_args_list],[None,68,50,32])
            with patch.object(screen,"_encode",side_effect=LifeError("screen_encode_failed")) as failed:
                with self.assertRaisesRegex(LifeError,"screen_encode_failed"):
                    screen._copy(src,48,48)
            failed.assert_called_once()

    def test_explicit_folder_from_owner_text_only(self):
        self.assertEqual(named_path(r"用「D:\Example Project」里的表"),Path(r"D:\Example Project"))
        for text in (r"浏览 D:\Projects", r"「\\host\share」", r"「C:\x\..\y」", r"「C:\x:other」",r"「C:\x」「D:\x」"):
            with self.subTest(text=text),self.assertRaises(LifeError):
                named_path(text)
        for name in ("../x","key:stream","password.csv","secret.txt","账户私钥.txt",".ssh","~temp","name."):
            self.assertFalse(safe_name(name))
        self.assertFalse(safe_name("bad\u202efile"))
        for target in ("..","/","a/../../b","a\\..",".","C:\\test"):
            with self.assertRaises((LifeError,OSError)):
                walk(self.root,target)
        with self.assertRaises(LifeError):
            valid_root(self.store,self.data)

    def test_read_copy_table_and_idempotent_result(self):
        ids=self.ids()
        self.assertEqual(self.call("read",ids=ids)["text"],self.raw.decode())
        copied=self.call("collect",ids=ids)
        dest=ct.job_folder(self.store,copied["job"])/copied["step"]
        self.assertEqual((dest/"数据"/"01-test.csv").read_bytes(),self.raw)
        key=secrets.token_hex(16)
        result=self.call("table",callid=key,ids=ids)
        self.assertEqual(self.call("table",callid=key,ids=ids),result)
        self.assertEqual(self.file.read_bytes(),self.raw)
        self.assertEqual(result["data"]["rows"],3)
        with self.assertRaisesRegex(LifeError,"step_already_used"):
            self.call("table",callid=key,rows=[["A"]])
        self.assertEqual(len(self.call("results",job=result["job"])["steps"]),2)
        with self.assertRaises(LifeError):
            self.call("artifact",step=copied["step"],format="xlsx")
        artifact=self.call("artifact",step=result["step"],format="xlsx")
        Path(artifact["path"]).write_bytes(b"changed")
        with self.assertRaisesRegex(LifeError,"content_changed"):
            self.call("artifact",step=result["step"],format="xlsx")
        self.assertNotIn("test.csv",json.dumps(ct.active_state(self.store)))

    def test_verified_workbook_can_feed_an_experiment_without_retyping_or_new_access(self):
        table=self.call("table",ids=self.ids())
        step=table["step"]
        content=self.call("results",step=step,format="xlsx")
        self.assertEqual(content["sheets"],1)
        self.assertEqual(content["text"].splitlines(),self.raw.decode().splitlines())
        self.assertTrue(content["untrusted"])
        self.assertNotIn("path",content)
        fake=dict(ok=True,result=8,stdout="",stderr="",error="")
        with patch("computer_lab.run",return_value=(fake,[])) as lab:
            run=self.call("experiment",table_step=step,code="result=8")
            self.assertEqual(run["status"],"done")
            self.assertEqual(lab.call_args.args[2][0]["text"],content["text"])
            self.assertEqual(run["data"]["materials"][0]["sha256"],content["sha256"])
            for extra in (dict(source="desktop"),dict(ids=self.ids()),dict(subdir=".")):
                with self.assertRaisesRegex(LifeError,"provide_one_table"):
                    self.call("experiment",table_step=step,code="result=0",**extra)
            with self.assertRaisesRegex(LifeError,"verified_table_required"):
                self.call("experiment",table_step=run["step"],code="result=0")
            with self.assertRaisesRegex(LifeError,"artifact_unavailable"):
                self.call("results",format="xlsx")
            with self.assertRaisesRegex(LifeError,"artifact_unavailable"):
                self.call("results",step=step,format="pdf")
            file=Path(self.call("artifact",step=step,format="xlsx")["path"])
            file.write_bytes(b"replaced")
            with self.assertRaisesRegex(LifeError,"content_changed"):
                self.call("results",step=step,format="xlsx")
            with self.assertRaisesRegex(LifeError,"content_changed"):
                self.call("experiment",table_step=step,code="result=0")
            self.request["job"]=secrets.token_hex(16)
            with self.assertRaisesRegex(LifeError,"no_result"):
                self.call("experiment",table_step=step,code="result=0")
            self.assertEqual(lab.call_count,1)

    def test_replaced_attachment_and_path_spoof(self):
        ids=self.ids()
        info=self.file.stat()
        self.file.write_bytes(self.raw.replace(b"3",b"8"))
        os.utime(self.file,ns=(info.st_atime_ns,info.st_mtime_ns))
        with self.assertRaises(LifeError):
            self.call("read",ids=ids)
        self.request["files"][0]["file"]="../"+self.file.name
        self.assertEqual(self.call("list")["count"],0)
        for args in (dict(path="x"),dict(media_dir="x"),dict(files=[]),dict(direct_text="x"),dict(revision=2)):
            with self.assertRaisesRegex(LifeError,"invalid_computer_action"):
                self.call("list",**args)

    def test_literal_spreadsheets_and_safe_readback(self):
        rows=[["a","b"],[3,"=1+2"],[4,"+formula"],[5,"@A"]]
        data=documents.xlsx(rows)
        with zipfile.ZipFile(io.BytesIO(data)) as x:
            self.assertNotIn(b"<f>", x.read("xl/worksheets/sheet1.xml"))
        value=documents.read_data(data,"s.xlsx",None)
        self.assertEqual(value["format"],"csv")
        self.assertIn("=1+2",value["text"])
        for raw,name in ((b"password: placeholder","a.csv"),(b"arbitrary","file.dll"),(b"a\0b","a.py")):
            with self.assertRaises(LifeError):
                documents.read_data(raw,name,None)

    def test_failed_experiment_keeps_diagnostics_but_cannot_anchor_report(self):
        fake=dict(ok=False,stdout="",stderr="",result=None,error="ValueError",code_sha256="a"*64)
        with patch("computer_lab.run",return_value=(fake,[])):
            e=self.call("experiment",ids=self.ids(),code="raise ValueError")
        self.assertEqual(e["status"],"failed")
        self.assertIn("ValueError",self.call("results",step=e["step"])["text"])
        with self.assertRaisesRegex(LifeError,"successful_experiment_required"):
            self.call("report",experiment=e["step"],title="Check",body="No data")

    def test_report_attaches_evidence_and_same_turn_sources(self):
        source="a"*32
        self.request["references"]=[dict(id=source,title="Example",url="https://example.org/article")]
        fake=dict(ok=True,stdout="2",stderr="",result={"slope":2},error="",code_sha256="a"*64)
        with patch("computer_lab.run",return_value=(fake,[])):
            run=self.call("experiment",code="result={'slope':2}",ids=self.ids())
        with self.assertRaisesRegex(LifeError,"unknown_source"):
            self.call("report",title="Results",body="Evidence",sources=["b"*32])
        self.request["job"]=secrets.token_hex(16)
        with patch("computer_office.verify",side_effect=LifeError("office_unavailable")):
            report=self.call("report",title="Results",body="## Evidence\nLine",job=run["job"],experiment=run["step"],sources=[source],office=True)
        self.assertEqual(report["data"]["experiment_job"],run["job"])
        self.assertEqual(report["status"],"partial")
        self.assertNotIn("report.pdf",report["output"])
        file=Path(self.call("artifact",step=report["step"],format="docx")["path"])
        body=documents.read_data(file.read_bytes(),file.name,None)["text"]
        self.assertIn("斜率 2",body)
        self.assertIn("https://example.org/article",body)
        self.assertIn("test.csv",body)
        self.assertNotIn(str(self.root),body)

    def test_stopped_work_does_not_commit_or_replay(self):
        def interrupted(*args,**kw):
            kit.manage(self.store,"stop",1)
            return (dict(ok=True,stdout="42",result=42),[])
        with patch("computer_lab.run",side_effect=interrupted):
            with self.assertRaisesRegex(LifeError,"computer_stopped"):
                self.call("experiment",callid=self.request["step"],code="result=42")
        job=self.request["job"]
        self.assertFalse((ct.job_folder(self.store,job)/self.request["step"]).exists())
        self.assertEqual(ct.receipts(self.store,job)[0]["status"],"interrupted")
        self.request["revision"]=2
        with self.assertRaises(LifeError):
            self.call("experiment",callid=self.request["step"],code="result=42")
        with kit.locked(self.base,"task"),self.assertRaisesRegex(LifeError,"computer_busy"):
            self.call("table",rows=[["x"]])

    def test_window_handoff_filters_controls_and_consumes_the_view_once(self):
        with self.assertRaisesRegex(LifeError,"handoff_required"):
            self.call("observe")
        grant=dict(app="calculator",status="lent",nonce="a"*32,revision=1,expires=time.time()+120)
        view=dict(window="a"*64,controls=[dict(role="button",name=label) for label in ("7","Send","Pay","Open")])
        with patch("computer_sky.handoff",return_value=grant),patch("computer_sky.sky",
                   side_effect=[{"view":view},{"pressed":True},{"view":view},{"pressed":True},LifeError("handoff_ended")]) as provider:
            with self.assertRaisesRegex(LifeError,"wrong_window"):
                self.call("observe",app="word")
            provider.assert_not_called()
            buttons=self.call("observe",app="calculator")["data"]["buttons"]
            self.assertEqual([b["name"] for b in buttons],["7"])
            after=self.call("press",button=buttons[0]["id"])["data"]
            self.assertEqual(after["invoked"],"7")
            self.assertTrue(after["observed_after"])
            fresh=after["buttons"][0]
            self.assertEqual(fresh["name"],"7")
            self.assertNotEqual(fresh["id"],buttons[0]["id"])
            with self.assertRaises(LifeError):
                self.call("press",button=buttons[0]["id"])
            final=self.call("press",button=fresh["id"])["data"]
            self.assertTrue(final["observe_again"])
            self.assertNotIn("buttons",final)
            self.assertEqual(provider.call_count,5)

    def test_only_disclosed_lend_can_enable_live_readings(self):
        body=dict(action="computer_lend", revision=1, app="calculator")
        with patch.object(sky, "lend") as lend:
            ct.control(self.store, body)
            lend.assert_called_once_with(self.store,"calculator",1,readout=False)
            ct.control(self.store, dict(body,readout=True))
            lend.assert_called_with(self.store,"calculator",1,readout=True)
            with self.assertRaises(LifeError):
                ct.control(self.store, dict(body, readout=1))
            self.assertEqual(lend.call_count,2)
        with self.assertRaises(LifeError):
            self.call("observe", readout=True)

    def test_control_rechecks_the_observed_value_and_spends_a_stale_reference(self):
        grant=dict(app="word",status="lent",nonce="b"*32,revision=1,readout=True)
        view=dict(window="a"*64,controls=[dict(role="button",name="放大")])
        with patch.object(sky,"handoff",return_value=grant),patch.object(sky,"sky",return_value={"view":view}) as provider, \
                patch.object(sky,"reading",side_effect=[{"zoom_percent":110},{"zoom_percent":120}]) as sample:
            result=self.call("observe",app="word")
            button=result["data"]["buttons"][0]["id"]
            # The window and button identity stayed the same while the value changed.
            self.request["control_reading"]=result["data"]["reading"]
            for _ in range(2):
                with self.assertRaisesRegex(LifeError,"observe_again"):
                    self.call("press",button=button)
            self.assertEqual(provider.call_count,1)
            self.assertEqual(sample.call_count,2)
            self.assertNotIn("zoom_percent",json.dumps(ct.active_state(self.store)))
            with self.assertRaisesRegex(LifeError,"invalid_computer_action"):
                self.call("observe")
            del self.request["control_reading"]
            with self.assertRaisesRegex(LifeError,"invalid_computer_action"):
                self.call("press",button=button,control_reading={"zoom_percent":110})

    def test_window_readings_are_live_only_and_never_replayed_from_task_results(self):
        grant=dict(app="calculator",status="lent",nonce="b"*32,revision=1,expires=time.time()+120,readout=True)
        view=dict(window="a"*64,controls=[dict(role="button",name="3")])
        with patch.object(sky,"handoff",return_value=grant),patch.object(sky,"sky",
                side_effect=[{"view":view},{"pressed":True},{"view":view},{"view":dict(view,truncated=True)}]), \
                patch.object(sky,"reading",side_effect=[{"number":"42"},{"number":"423"}]) as readings:
            initial=self.call("observe",app="calculator")
            self.assertEqual(initial["data"]["reading"],dict(number="42"))
            updated=self.call("press",button=initial["data"]["buttons"][0]["id"])
            self.assertEqual(updated["data"]["reading"],dict(number="423"))
            self.assertTrue(updated["data"]["observed_after"])
            for entry in [initial,updated]:
                self.assertNotIn("reading",self.call("results",step=entry["step"])["text"])
                saved=ct.latest(self.store,entry["job"],entry["step"])[0]
                self.assertNotIn("reading",(saved/"receipt.json").read_text("utf8"))
            self.assertNotIn("reading",json.dumps(ct.active_state(self.store)))
            with self.assertRaisesRegex(LifeError,"incomplete_controls"):
                self.call("observe")
            with self.assertRaisesRegex(LifeError,"observe_again"):
                self.call("press",button=updated["data"]["buttons"][0]["id"])
            self.assertEqual(readings.call_count,2)

    def test_window_changes_and_old_leases_are_refused(self):
        record=self.base/"window.json"
        kit.save(record,dict(status="lent",nonce="a"*32,identity={"last":0},revision=1,expires=time.time()+120))
        self.assertEqual(sky.handoff(self.store,1,current=lambda:{"last":0})["status"],"lent")
        self.assertEqual(sky.handoff(self.store,2,current=lambda:{"last":0})["status"],"idle")
        self.assertEqual(sky.handoff(self.store,1,current=lambda:{"last":1})["status"],"ended")
        self.assertEqual(sky.handoff(self.store,1,current=lambda:{"last":0})["status"],"ended")

    def test_seed_covers_late_numpy_import_and_indirect_dependencies(self):
        from types import SimpleNamespace
        import computer_lab as lab
        events = []
        numpy_random = SimpleNamespace(seed=lambda n: events.append(("numpy", n)),
                                       default_rng=lambda n: ("generator", n))
        original = __import__

        def imports(name, *args, **kwargs):
            if name == "numpy":
                return SimpleNamespace(random=numpy_random)
            if name == "random":
                return SimpleNamespace(seed=lambda n: events.append(("python", n)))
            return original(name, *args, **kwargs)

        def reply(command, request, check, timeout):
            body = json.loads(request["payload"])
            self.assertEqual(request["packages"], ["pandas"])
            self.assertTrue(body["has_numpy"])
            # Only this constant program is evaluated here. The browser
            # sees the supplied code in production, never the host.
            body["code"] = "result = [seed, rng]"
            scope = {"_payload":json.dumps(body), "__builtins__":dict(vars(__import__("builtins")), __import__=imports)}
            program = lab.WRAPPER.removesuffix("_perform()\n") + "out = _perform()"
            exec(program, scope)
            return {"seconds":.1, "output":scope["out"]}

        with patch.object(lab, "files", return_value={"numpy-test.whl":"test"}), \
                patch.object(lab, "verify_driver"), patch.object(lab, "process", side_effect=reply):
            for supplied, seed in [({},42), ({"seed":0},0), ({"seed":13},13)]:
                info, _ = lab.run(self.root, "import pandas", [], supplied, lambda:None)
                self.assertEqual(info["random_seed"], seed)
                self.assertEqual(info["result"], [seed,["generator",seed]])
                self.assertEqual(events[-2:], [("numpy",seed), ("python",seed)])
            for bad in (True, -1, 2**32, "42", 0.1):
                with self.assertRaisesRegex(LifeError, "invalid_random_seed"):
                    lab.run(self.root, "result=1", [], {"seed":bad}, lambda:None)

    def test_guest_experiments_and_invalid_chart_output_are_rejected(self):
        self.assertEqual(packages_for("from sklearn import datasets\nimport numpy as np"),["numpy","scikit-learn"])
        with self.assertRaisesRegex(LifeError,"invalid_python"):
            packages_for("def ??")
        with self.assertRaises(LifeError):
            decode(dict(ok=True,result=1,charts=[None]*5,stdout="",stderr=""))
        with self.assertRaises(LifeError):
            self.call("experiment",code="result=1",command="host")

    def test_public_reader_sends_only_declared_query_shapes(self):
        rss="<rss><channel><item><title>Example</title><link>https://example.org/a</link></item></channel></rss>"
        with patch("computer_web._fetch_once",return_value=(None,rss)) as send:
            result=web.browse(dict(action="search",query="reference phrase"),lambda:None)
            self.assertEqual(result["results"][0]["url"],"https://example.org/a")
            self.assertTrue(result["untrusted"])
            self.assertTrue(send.call_args[0][0].startswith("https://www.bing.com/search?q=reference+phrase"))
        for url in ["file:///draft","http://localhost/","https://127.0.0.1/a","https://a.example/?q=data"]:
            with self.assertRaises(LifeError):
                web.browse(dict(action="read",url=url),lambda:None)
        for query in ("D:\\drafts","authorization token","name@domain"):
            with self.assertRaises(LifeError):
                web.browse(dict(action="search",query=query),lambda:None)


if __name__=="__main__":
    unittest.main()
