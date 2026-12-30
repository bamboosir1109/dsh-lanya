"""Visible, revocable Windows drawing window. It never captures other windows or injects global input."""
import base64
import ctypes
import os
import re
import secrets
import struct
import sys
import time
import zlib

from life_guard import frame, require_view, new_view
from life_state import configured, need, ordinary

WIDTH, HEIGHT = 640, 400


def window_status(hwnd):
    """Return an input counter only on the unlocked interactive foreground desktop."""
    from ctypes import wintypes as wt
    if os.name != "nt" or not hwnd:
        return None
    user = ctypes.WinDLL("user32",use_last_error=True)
    user.GetForegroundWindow.restype = wt.HWND
    user.OpenInputDesktop.restype = wt.HANDLE
    if user.GetForegroundWindow()!=hwnd or user.IsIconic(wt.HWND(hwnd)) or not user.IsWindowVisible(wt.HWND(hwnd)):
        return None
    desktop = user.OpenInputDesktop(0,False,1)  # DESKTOP_READOBJECTS
    if not desktop:
        return None
    try:
        name = ctypes.create_unicode_buffer(64)
        used = wt.DWORD()
        if not user.GetUserObjectInformationW(wt.HANDLE(desktop),2,name,ctypes.sizeof(name),ctypes.byref(used)):
            return None
        if name.value.lower() != "default":
            return None
    finally:
        user.CloseDesktop(wt.HANDLE(desktop))
    wts = ctypes.WinDLL("wtsapi32")
    state = ctypes.POINTER(wt.DWORD)()
    if not wts.WTSQuerySessionInformationW(None, -1, 8, ctypes.byref(state),ctypes.byref(used)):
        return None
    try:
        if used.value < 4 or state.contents.value != 0:
            return None
    finally:
        wts.WTSFreeMemory(state)
    class LastInput(ctypes.Structure):
        _fields_ = [("cbSize",wt.UINT),("dwTime",wt.DWORD)]
    value = LastInput(ctypes.sizeof(LastInput),0)
    if not user.GetLastInputInfo(ctypes.byref(value)):
        return None
    return value.dwTime


def png(pixels):
    def chunk(tag, data):
        return struct.pack(">I",len(data))+tag+data+struct.pack(">I",zlib.crc32(tag+data))
    stride = WIDTH*3
    lines = b"".join(b"\x00"+pixels[i:i+stride] for i in range(0,len(pixels),stride))
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",WIDTH,HEIGHT,8,2,0,0,0))+
            chunk(b"IDAT",zlib.compress(lines,3))+chunk(b"IEND",b""))


def pen(job):
    fields = ("x","y","to_x","to_y")
    if "points" in job:
        coords = job["points"]
        need(not any(k in job for k in fields) and isinstance(coords,list)
             and 4 <= len(coords) <= 64 and len(coords)%2 == 0,"invalid_path")
    else:
        coords = [job.get(k) for k in fields]
    need(all(type(v) is int and 0 <= v < (HEIGHT if i%2 else WIDTH)
             for i,v in enumerate(coords)), "outside_canvas")
    width = job.get("width",5)
    need(type(width) is int and 1 <= width <= 15 and width%2 == 1, "invalid_width")
    color = job.get("color","#296556")
    need(isinstance(color,str) and re.fullmatch(r"#[a-fA-F0-9]{6}",color), "invalid_ink")
    return list(zip(coords[::2],coords[1::2])), width//2, bytes.fromhex(color[1:])


def stroke(pixels, job):
    """Prepare one continuous path off-screen. Invalid vertices never draw a partial line."""
    points,radius,ink = pen(job)
    brush = [(dy,int(((radius+.5)**2-dy*dy)**.5)) for dy in range(-radius,radius+1)]
    output = bytearray(pixels)
    samples = []
    for (x0,y0),(x1,y1) in zip(points, points[1:]):
        count = max(abs(x1-x0),abs(y1-y0),1)
        for i in range(count+1):
            x,y = round(x0+(x1-x0)*i/count), round(y0+(y1-y0)*i/count)
            if "points" in job and i in (0,count//2):
                samples.append((x,y))
            for dy,margin in brush:
                if 0 <= y+dy < HEIGHT:
                    left,right = max(x-margin,0),min(WIDTH,x+margin+1)
                    start = ((y+dy)*WIDTH+left)*3
                    output[start:start+(right-left)*3] = ink*(right-left)
    need(output!=pixels,"stroke_unchanged")
    return bytes(output), (*points[-1],tuple(ink),*samples)


class Drawing:
    def __init__(self, store, probe, show, *, clock=time.monotonic):
        self.store,self.probe,self.show,self.clock = store,probe,show,clock
        self.pixels = bytes([255])*(WIDTH*HEIGHT*3)
        self.strokes = 0
        self.instance = self.view = None
        self.current = None

    def lend(self):
        """Only the native button invokes this method. Idleness and panel visits cannot lend the window."""
        self.release()
        self.current = self.probe()
        need(self.current is not None,"desktop_not_foreground")
        self.revision = self.store.settings()[0]
        token = secrets.token_hex(16)
        self.store.arm_window(token,self.revision)
        self.instance = token
        self.until = self.clock()+600
        self.next_beat = self.clock()+1.5
        self.check()

    def release(self):
        instance = self.instance
        self.instance = self.view = None
        if instance:
            self.store.release_window(instance)

    def check(self, *, local=False):
        try:
            need(self.instance and self.clock()<self.until and self.probe()==self.current, "handoff_ended")
            if not local or self.clock()>=self.next_beat:
                refresh = self.clock()>=self.next_beat
                self.store.check_window(self.instance,self.revision,refresh=refresh)
                if refresh:
                    self.next_beat = self.clock()+1.5
        except Exception:
            self.release()
            raise

    def handle(self, lease):
        self.check()
        lease.bind(target="desktop:canvas")
        if lease.job["action"]=="stroke":
            require_view(lease.job.get("expected"), self.view)
            updated, proof = stroke(self.pixels,lease.job)
            photo = png(updated)
            self.view = None
            lease.before()
            self.check()
            need(self.show(photo,proof),"stroke_unconfirmed")
            self.pixels = updated
            self.strokes += 1
            self.check()
            lease.verified(dict(strokes=self.strokes, segments=len(lease.job.get("points",[]))//2-1
                                if "points" in lease.job else 1))
        else:
            need(lease.job["action"]=="observe","window_action_unavailable")
            photo = png(self.pixels)
        self.check()
        lease.bind(strokes=self.strokes)
        self.view = new_view()
        return dict(frame(self.store.data,photo,self.view), kind="canvas", strokes=self.strokes,
                    available=["observe","stroke"], size=[WIDTH,HEIGHT],
                    hint="一笔可用 points 依次填 2 到 32 个点的扁平坐标，如 [20,50,80,10,120,60]。"
                         "width 为 1 到 15 的奇数，color 用 #RRGGBB。只在当前画板落笔，expected 用最新 view。")


def window(store):
    import tkinter as tk
    from life_executor import process_one
    ui = tk.Tk()
    ui.title("一起画画 · 仅此窗口")
    ui.configure(bg="#edf3f2")
    ui.resizable(False,False)
    tk.Label(ui,text="一起画画",font=("Microsoft YaHei UI",17,"bold"),bg="#edf3f2",fg="#1d3f38").pack(anchor="w",padx=22,pady=(18,3))
    tk.Label(ui,text="交出后最多 10 分钟。动鼠标、打字或切走窗口就收回。",font=("Microsoft YaHei UI",10),
             bg="#edf3f2",fg="#485d57").pack(anchor="w",padx=22,pady=(0,14))
    canvas = tk.Canvas(ui,width=WIDTH,height=HEIGHT,bg="white",highlightthickness=0)
    canvas.pack(padx=22)
    drawing = canvas.create_image(0,0,anchor="nw")
    state = tk.StringVar(value="画板在你手里")
    bar = tk.Frame(ui,bg="#edf3f2")
    bar.pack(fill="x",padx=22,pady=16)
    tk.Label(bar,textvariable=state,font=("Microsoft YaHei UI",10),bg="#edf3f2",fg="#205649").pack(side="left")
    ui.update_idletasks()
    get_window = ctypes.windll.user32.GetAncestor
    get_window.restype = ctypes.c_void_p
    hwnd = get_window(ctypes.c_void_p(ui.winfo_id()),2)

    def show(raw,proof):
        canvas.image = tk.PhotoImage(data=base64.b64encode(raw).decode("ascii"),format="png")
        canvas.itemconfigure(drawing,image=canvas.image)
        canvas.update_idletasks()
        x,y,color,*samples = proof
        return (canvas.itemcget(drawing,"image")==str(canvas.image)
                and all(canvas.image.get(px,py)==color for px,py in [(x,y),*samples]))

    pad = Drawing(store,lambda:window_status(hwnd),show)
    def release():
        try:
            pad.release()
        finally:
            state.set("已收回。再次交出需要你点击按钮。")

    def lend():
        try:
            pad.lend()
            state.set("只交出了这张画板。随时可以收回。")
        except Exception:
            state.set("未交出。请确认开关、休息时段和窗口焦点。")

    def poll():
        if pad.instance:
            try:
                pad.check(local=True)
                process_one(store,"desktop",pad.handle)
                if not pad.instance:
                    state.set("已收回")
            except Exception:
                release()
        ui.after(65,poll)

    def close():
        try:
            release()
        finally:
            ui.destroy()

    tk.Button(bar,text="收回画板",command=release,padx=13,pady=5,relief="flat").pack(side="right")
    tk.Button(bar,text="交出这张画板",command=lend,bg="#167461",fg="white",padx=13,pady=5,relief="flat").pack(side="right",padx=8)
    ui.protocol("WM_DELETE_WINDOW",close)
    ui.bind("<Escape>",lambda _:release())
    ui.after(65,poll)
    ui.mainloop()


def main():
    from androidd import worker_lock
    need(os.name=="nt" and sys.argv[1:]==["--operator-pad"],"desktop_not_available")
    store = configured()
    _,flags = store.settings()
    need(flags["desktop"] and not flags["paused"],"not_enabled")
    path = store.data/"leisure-window.lock"
    ordinary(path,missing=True)
    with worker_lock(path):
        store.release_window()
        window(store)


if __name__=="__main__":
    main()
