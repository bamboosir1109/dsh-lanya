import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from life_desktop import Drawing, stroke
from life_guard import Lease
from life_state import Store, LifeError, key
from androidd import verify_png


class DesktopTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.millis=12*3600000
        self.store=Store(Path(tmp.name),key("isolated"),now=lambda:self.millis)
        self.store.manage(dict(action="switch",feature="desktop",enabled=True,revision=0))
        self.current=123
        self.shown=[]
        def show(raw,proof):
            self.shown.append((raw,proof))
            return True
        self.pad=Drawing(self.store,lambda:self.current,show,clock=lambda:self.millis/1000)

    def task(self, action="observe", **fields):
        uid=os.urandom(16).hex()
        self.store.begin(uid,"desktop",action,key("art"),key("turn"))
        self.store.check(uid,True)
        lease=Lease(self.store,uid,dict(caller=os.getpid(),job=dict(action=action,**fields)),budget_check=lambda:None)
        return lease.run(self.pad.handle)

    def draw(self,view):
        return self.task("stroke",expected=view,x=20,y=30,to_x=520,to_y=355,color="#13236a")

    def test_idle_or_restart_never_hands_over(self):
        self.millis += 3600000
        self.assertEqual(self.task()["code"],"handoff_ended")
        self.current=None
        with self.assertRaises(LifeError):
            self.pad.lend()
        self.current=321
        self.pad.lend()
        fresh=Drawing(self.store,lambda:self.current,lambda *x:True)
        with self.assertRaises(LifeError):
            fresh.check()
        self.assertFalse(self.shown)

    def test_bounded_verified_stroke_and_no_replay(self):
        self.pad.lend()
        frame=self.task()
        self.assertEqual(frame["status"],"observed")
        result=self.draw(frame["view"])
        self.assertEqual(result["strokes"],1)
        self.assertNotEqual(frame["sha256"],result["sha256"])
        self.assertEqual(len(self.shown),1)
        self.assertEqual(verify_png(self.shown[0][0]),(640,400))
        self.assertEqual(self.shown[0][1],(520,355,(19,35,106)))
        self.assertEqual(self.draw(frame["view"])["code"],"stale_view")
        self.assertEqual(len(self.shown),1)
        with self.assertRaisesRegex(LifeError,"outside_canvas"):
            stroke(self.pad.pixels,dict(x=20,y=-5,to_x=80,to_y=50))

    def test_polyline_validates_entire_path_before_rendering_and_tracks_one_stroke(self):
        from life_executor import validate
        self.pad.lend()
        view = self.task()["view"]
        for bad in (dict(points=[1,2,3]), dict(points=[1,2,3,4,640,3]),
                    dict(points=[True,1,2,3]), dict(points=[1,2]*33),
                    dict(points=[0,0,4,4],x=1), dict(points=[1,2,3,4],width=16)):
            with self.assertRaises(LifeError):
                validate(dict(device="desktop",action="stroke",expected=view,**bad))
            self.assertEqual(self.task("stroke",expected=view,**bad)["status"],"unavailable")
        self.assertFalse(self.shown)
        points = [0,0,639,0,639,399,0,399,0,0]
        ok = self.task("stroke",expected=view,points=points,width=1,color="#173854")
        self.assertEqual(ok["progress"],[dict(strokes=1,segments=4)])
        self.assertEqual(len(self.shown),1)
        self.assertEqual(ok["available"],["observe","stroke"])
        self.assertEqual(self.pad.pixels[:3],bytes.fromhex("173854"))
        self.assertEqual(self.pad.pixels[-3:],bytes.fromhex("173854"))
        self.assertEqual(self.task("stroke",expected=view,points=points)["code"],"stale_view")

    def test_every_takeover_suppresses_the_next_stroke(self):
        for cause in ("mouse","key","focus","lock","session_disconnect","operator","heartbeat_timeout","expired"):
            with self.subTest(cause=cause):
                self.current=444
                self.pad.lend()
                initial=self.task()
                if cause in ("mouse","key"):
                    self.current+=1
                elif cause=="operator":
                    self.store.manage(dict(action="release",revision=1))
                elif cause in ("focus","lock","session_disconnect"):
                    self.current=None
                else:
                    self.millis+=7000 if cause=="heartbeat_timeout" else 601000
                self.assertNotEqual(self.draw(initial["view"])["status"],"observed")
                self.assertFalse(self.pad.instance)
                self.assertFalse(self.shown)

    @unittest.skipUnless(os.name=="nt", "Windows drawing window")
    def test_withdrawn_tk_canvas_renders_the_verified_pixels_and_drops_pending_work(self):
        # Never map a real window or send OS input. Use the actual Tk controls,
        # queue, PNG loader and renderer with synthetic input telemetry.
        from unittest.mock import patch
        import life_desktop as desktop
        try:
            import tkinter as tk
        except ImportError:
            self.skipTest("Tk unavailable")
        if __name__ != "__main__":
            # The deployed pad has its own main thread and Tcl interpreter.
            # Keep Tk finalizers out of subsequent browser/worker tests too.
            import subprocess
            result = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", str(Path(__file__).resolve()),
                 f"{type(self).__name__}.{self._testMethodName}"],
                capture_output=True, encoding="utf8", timeout=45,
                creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Ran 1 test", result.stderr)
            self.assertNotIn("Exception ignored", result.stderr)
            return
        import gc
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(gc.collect)
        self.addCleanup(root.destroy)
        pending = []
        self.addCleanup(pending.clear)
        def exercise():
            self.assertFalse(root.winfo_ismapped())
            canvas = next(w for w in root.winfo_children() if isinstance(w,tk.Canvas))
            bar = next(w for w in root.winfo_children() if isinstance(w,tk.Frame))
            buttons = {w.cget("text"): w for w in bar.winfo_children() if isinstance(w,tk.Button)}
            tick = lambda: pending.pop(0)()
            def enqueue(action, **fields):
                uid = os.urandom(16).hex()
                self.store.begin(uid,"desktop",action,key("art"),key("turn"),
                                 envelope=dict(caller=os.getpid(),job=dict(device="desktop",action=action,**fields)))
                return uid
            tick()
            self.assertNotIn("desktop",self.store.snapshot()["workers"])
            buttons["交出这张画板"].invoke()
            first = enqueue("observe")
            tick()
            view = self.store.read(first,consume=True)["view"]
            job = dict(x=12,y=30,to_x=500,to_y=280,color="#178956")
            second = enqueue("stroke",expected=view,**job)
            tick()
            result = self.store.read(second,consume=True)
            self.assertEqual(result["strokes"],1)
            self.assertEqual(canvas.image.get(500,280),(23,137,86))
            self.assertEqual(canvas.image.get(0,0),(255,255,255))
            poly = enqueue("stroke",expected=result["view"],points=[20,100,80,100,80,140,100,140],
                           width=9,color="#044277")
            tick()
            result = self.store.read(poly,consume=True)
            self.assertEqual(result["strokes"],2)
            for point in ((20,100),(50,100),(80,120),(90,140),(100,140),(50,104)):
                self.assertEqual(canvas.image.get(*point),(4,66,119))
            enqueue("stroke",expected=result["view"],**dict(job,to_y=40))
            buttons["收回画板"].invoke()
            tick()
            self.assertEqual(canvas.image.get(500,40),(255,255,255))
            self.assertEqual(self.store.snapshot()["activity"][0]["status"],"cancelled")
            self.assertFalse(root.winfo_ismapped())
        with patch.object(tk,"Tk",return_value=root), patch.object(root,"mainloop",exercise), \
                patch.object(root,"after",side_effect=lambda delay,fn:pending.append(fn)), \
                patch.object(desktop,"window_status",return_value=123), \
                patch("life_executor.configured",return_value=self.store), patch("project_conf.load"), \
                patch("life_executor.Lease",side_effect=lambda *args:Lease(*args,budget_check=lambda:None)):
            desktop.window(self.store)

    def test_revocation_between_preparation_and_window_update(self):
        self.pad.lend()
        initial=self.task()
        entered=0
        def changed():
            nonlocal entered
            entered+=1
            return self.current if entered==1 else None
        self.pad.probe=changed
        self.assertNotEqual(self.draw(initial["view"])["status"],"observed")
        self.assertFalse(self.shown)
        self.assertFalse(self.store.snapshot()["workers"].get("desktop"))


if __name__=="__main__":
    unittest.main()
