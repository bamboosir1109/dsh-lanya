"""Local adapter boundary. No shell, free coordinates, clipboard or injected keys."""
from collections import OrderedDict
import ctypes
import hashlib
from ctypes import wintypes
import json
import os
from pathlib import Path
from queue import Queue, Empty
import re
import subprocess
import sys
import threading
import time

from computer_runtime import PINNED, checked, folder, locked, mkdir, require, runtime, save, load, state
from life_state import LifeError, key, need, ordinary
from computer_window import NAVIGATION, application, calculator_frame, temporary

OFFICE = {"word": "WINWORD.EXE", "excel": "EXCEL.EXE"}
BUTTONS = {
    "word": "放大|缩小|下一页|上一页|单页|多页|页宽|Zoom In|Zoom Out|Next Page|Previous Page|One Page|Multiple Pages|Page Width",
    "excel": "放大|缩小|下一个工作表|上一个工作表|Zoom In|Zoom Out|Next Sheet|Previous Sheet",
    "calculator": (r"[0-9+\-×÷=.%]|[零一二三四五六七八九加减乘除]|加上|减去|乘以|除以|等于|小数点|平方根|"
                   "平方|取反|百分比|清除|清除输入|退格|倒数|Plus|Minus|Multiply by|Divide by|Equals|"
                   "Decimal separator|Clear|Clear entry|Backspace|Square|Square root|Percent|Negate"),
}


def node():
    for var in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(var):
            app = Path(os.environ[var]) / "nodejs" / "node.exe"
            if app.is_absolute() and app.is_file():
                need(app.resolve() == app, "untrusted_node")
                return app
    raise LifeError("node_not_found")


def child_env():
    return {k: v for k, v in os.environ.items() if k.lower() in {
        "systemroot","windir","temp","tmp","userprofile","appdata","localappdata","programdata",
        "programfiles","programfiles(x86)","programw6432","commonprogramfiles","commonprogramfiles(x86)",
        "commonprogramw6432","comspec","username","userdomain","homedrive","homepath","os","processor_architecture"}}


def process(args, request, check, timeout, *, commit=None, cleanup_timeout=2):
    """Line protocol with live revocation while a bounded helper is working."""
    check()
    stream = Queue(maxsize=16)
    # An editor may recheck permission before each of 500 literal characters.
    limit = 512 if commit is not None else 12
    with subprocess.Popen(args, shell=False, cwd=Path(__file__).parent, env=child_env(),
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
        def read():
            for _ in range(limit):
                line = child.stdout.readline(5 * 1024 * 1024)
                stream.put(line)
                if not line:
                    break
        threading.Thread(target=read, daemon=True).start()
        deadline = time.monotonic() + timeout
        try:
            child.stdin.write(json.dumps(request, ensure_ascii=True, allow_nan=False).encode() + b"\n")
            child.stdin.flush()
            while True:
                need(time.monotonic() < deadline, "application_timeout", 408)
                try:
                    line = stream.get(timeout=.18)
                except Empty:
                    check()
                    continue
                need(line and line.endswith(b"\n"), "application_failed")
                data = json.loads(line)
                if data.get("guard") is True:
                    # Validate once per handshake after the wait, immediately
                    # before authorizing the next operation.
                    check()
                    if data.get("commit") is True:
                        need(commit is not None, "application_failed")
                        commit()
                        commit = None
                        check()
                    child.stdin.write(b"continue\n")
                    child.stdin.flush()
                    continue
                need("result" in data, data.get("error", "application_failed"))
                check()
                return data["result"]
        finally:
            child.stdin.close()
            try:
                child.wait(timeout=cleanup_timeout)
            except subprocess.TimeoutExpired:
                child.kill()


# Only geometry is pure. Never cache a foreground window, grant, view, label
# or input. Every use still validates the component pins and current lease.
_GEOMETRY = OrderedDict()
_GEOMETRY_LOCK = threading.Lock()


def sky(root, action, check, *, map_binding=None, **kw):
    hashes = {k: PINNED[k][1] for k in ("windows.js", "map.js", "windows-apps.js")}
    for name, digest in hashes.items():
        checked(root / name, digest=digest)
    args = [node(), Path(__file__).with_suffix(".mjs")]
    request = dict(root=str(root), hashes=hashes, action=action, **kw)
    if action != "map" or map_binding is None:
        return process(args, request, check, 24)
    check()
    encoded = json.dumps([map_binding,request], allow_nan=False, separators=(",", ":")).encode()
    index = hashlib.sha256(encoded).digest()
    with _GEOMETRY_LOCK:
        found = _GEOMETRY.get(index)
        if found is not None:
            _GEOMETRY.move_to_end(index)
    if found is None:
        result = process(args, request, check, 24)
        found = tuple(tuple(point) for point in result["points"])
        check()
        with _GEOMETRY_LOCK:
            _GEOMETRY[index] = found
            if len(_GEOMETRY) > 16:
                _GEOMETRY.popitem(last=False)
    check()
    return {"points":[list(point) for point in found]}


class SurfaceMap:
    """OpenSky target resolution for an isolated viewport, without a desktop grant.

    A standalone installation without the optional kit retains its original
    device controls. A verified binding cannot change or downgrade mid-view.
    No model-supplied coordinates ever reach this class.
    """
    @staticmethod
    def binding(store):
        config = state(store)
        if config.get("enabled") is not True:
            return None
        need(config.get("status") == "ready" and config.get("capabilities", {}).get("opensky") is True,
             "opensky_unavailable")
        return store.actor, config["revision"]

    def __init__(self, lease, size, boxes):
        self.boxes = tuple(tuple(row) for row in boxes)
        self.identity = self.binding(lease.store)
        self.points = {}
        if self.identity is None or not boxes:
            return

        def validate():
            lease.check()
            self.check(lease)
        result = sky(runtime(lease.store), "map", validate, map_binding=self.identity,
                     target=dict(size=size, boxes=self.boxes))
        validate()
        for index, x, y in result["points"]:
            need(all(type(n) is int for n in (index,x,y)) and 0 <= index < len(boxes)
                 and index not in self.points, "opensky_unavailable")
            _, left, top, width, height = self.boxes[index]
            need(0 <= left < x < left+width <= size[0] and 0 <= top < y < top+height <= size[1],
                 "opensky_unavailable")
            self.points[index] = x, y

    def check(self, lease):
        need(self.binding(lease.store) == self.identity, "control_changed")

    def available(self, index):
        return self.identity is None or index in self.points

    def annotate(self, result):
        if self.identity is not None:
            result["opensky"] = dict(available=len(self.points), observed=len(self.boxes))

    def resolve(self, lease, index, current):
        self.check(lease)
        if self.identity is None:
            return None
        need(type(index) is int and index in self.points, "ambiguous_control")
        _, *prior = self.boxes[index]
        need(len(current)==4 and all(abs(a-b)<=1 for a,b in zip(current,prior)), "view_changed")
        left, top, w, h = current
        x,y = self.points[index]
        need(left < x < left+w and top < y < top+h, "view_changed")
        return x,y


def locate(root, app, check):
    need(app in OFFICE, "unsupported_application")
    path = Path(sky(root, "locate", check, app=app)["binary"])
    need(path.is_absolute() and path.name.upper() == OFFICE[app] and path.resolve() == path, "application_changed")
    return path


def foreground():
    """Identity of the current window. Never returns the title or clipboard."""
    need(os.name == "nt", "windows_required")
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    user.GetForegroundWindow.restype = wintypes.HWND
    kernel.OpenProcess.restype = wintypes.HANDLE
    class LastInput(ctypes.Structure):
        _fields_ = [("size", wintypes.UINT), ("time", wintypes.DWORD)]
    last = LastInput()
    last.size = ctypes.sizeof(last)
    handle = user.GetForegroundWindow()
    pid = wintypes.DWORD()
    need(handle and user.GetWindowThreadProcessId(wintypes.HWND(handle), ctypes.byref(pid)), "window_unavailable")
    proc = kernel.OpenProcess(0x1000, False, pid.value)
    need(proc, "window_unavailable")
    try:
        buf, n = ctypes.create_unicode_buffer(4096), wintypes.DWORD(4096)
        need(kernel.QueryFullProcessImageNameW(wintypes.HANDLE(proc), 0, buf, ctypes.byref(n)), "window_unavailable")
        need(user.GetLastInputInfo(ctypes.byref(last)) and handle == user.GetForegroundWindow(), "window_changed")
        identity = dict(hwnd=handle, pid=pid.value, exe=buf.value, last=last.time)
        child = calculator_frame(user, kernel, identity)
        if child:
            identity["calculator"] = child
        return identity
    finally:
        kernel.CloseHandle(wintypes.HANDLE(proc))


def lend(store, app, revision, *, current=foreground, delay=6, readout=False):
    """Manual panel route. A QQ turn never calls this function."""
    need(app in BUTTONS, "unsupported_application")
    require(store, revision)
    base = folder(store)
    nonce = os.urandom(16).hex()
    record = base / "window.json"
    with locked(base, "foreground"), locked(base, "control"):
        require(store, revision)
        start = dict(nonce=nonce, app=app, revision=revision, status="selecting", expires=time.time()+delay+4,
                     readout=readout is True)
        save(record, start)
    def bind():
        try:
            check = lambda: require(store, revision)
            time.sleep(max(0, start["expires"]-4-time.time()))
            identity = current()
            application(store,app,identity,check)
            need(current()==identity, "window_changed")
            value = dict(start, status="lent", identity=identity, expires=time.time()+180)
        except Exception:
            value = dict(start, status="wrong_window", expires=0)
        try:
            with locked(base, "control"):
                require(store,revision)
                if load(record).get("nonce") != nonce:
                    return
                save(record, value)
            # A focus change between two model calls ends this grant even if
            # the original window returns before the next tool call.
            while value["status"]=="lent":
                time.sleep(.25)
                require(store,revision)
                if handoff(store,revision,current=current) != value:
                    return
        except (OSError, LifeError, ValueError):
            return
    threading.Thread(target=bind, daemon=True).start()


def handoff(store, revision, *, current=None):
    current = current or foreground
    path = folder(store) / "window.json"
    if not path.exists():
        return {"status": "idle"}
    grant = load(path)
    if grant["revision"] != revision:
        return {"status": "idle"}
    if grant["status"] == "wrong_window":
        return grant
    if time.time() < grant["expires"]:
        if grant["status"] == "selecting":
            return grant
        try:
            if grant["identity"] == current():
                return grant
        except Exception:
            pass
    if grant.get("status") != "ended":
        try:
            with locked(folder(store), "control"):
                if load(path) == grant:
                    save(path,dict(status="ended", revision=revision, expires=0))
        except (OSError, LifeError, ValueError):
            pass
    return {"status": "ended"}


def reading(root, grant, guard):
    """An old panel or handoff never enables new data. Revocation is not optional."""
    if grant.get("readout") is not True:
        return
    helper = Path(__file__).with_name("computer_display.py")
    identity = {k:grant["identity"][k] for k in ("hwnd", "pid", "last")}
    if grant["app"] == "calculator" and "calculator" in grant["identity"]:
        identity["calculator"] = grant["identity"]["calculator"]
    guard()
    try:
        ordinary(helper)
        return process([sys.executable, "-I", "-S", "-B", helper],
                       dict(root=str(root), identity=identity, app=grant["app"]), guard, 2.5 if grant["app"] == "calculator" else 4)
    except (OSError, LifeError, ValueError):
        return
    finally:
        guard()


def navigate(root, grant, target, guard):
    """Limit the UIA navigation extension to a fresh OpenSky re-observation."""
    from computer_navigation import candidates, label
    app = grant["app"]
    view = sky(root,"observe",guard)["view"]
    need(view["window"]==target["window"] and not view.get("truncated"),"observe_again")
    available,_ = candidates(app,view["controls"])
    chosen = target["control"]
    need(chosen in available, "observe_again")
    match = [r for r in view["controls"] if r.get("id")==chosen["id"] and label(app,r)==chosen["name"]]
    need(len(match)==1, "observe_again")
    helper = Path(__file__).with_name("computer_navigation.py")
    ordinary(helper)
    identity = {k:grant["identity"][k] for k in ("hwnd","pid","last")}
    return process([sys.executable,"-I","-S","-B",helper],dict(root=str(root),identity=identity,
                   app=app,control=match[0]),guard,5)


def native(root, grant, guard, target=None, *, test_empty=False, expected_reading=None):
    helper = Path(__file__).with_name("computer_controls.py")
    ordinary(helper)
    return process([sys.executable, "-I", "-S", "-B", helper],
                   dict(root=str(root), app=grant["app"], identity=grant["identity"], readout=grant.get("readout") is True,
                        action="press" if target else "observe", target=target, test_empty=test_empty, expected_reading=expected_reading),
                   guard, 7 if grant["app"] == "calculator" else 14)


def needs_zoom(app, view):
    if app not in OFFICE:
        return False
    if view.get("truncated"):
        return True
    names = [c["name"].lower() for c in view["controls"] if c["role"] == "button"]
    return (not any(re.fullmatch(BUTTONS[app], label, re.I) for label in names) or
            any(names.count(label) > 1 for label in ("放大", "缩小", "zoom in", "zoom out")))


def operate(store, revision, action, button, check, *, app=None, job=None, proof=None, text=None, expected_reading=None):
    with locked(folder(store), "foreground"):
        return _operate(store, revision, action, button, check, app=app, job=job, proof=proof,
                        text=text, expected_reading=expected_reading)


def _operate(store, revision, action, button, check, *, app, job, proof, text, expected_reading=None):
    grant = handoff(store, revision)
    if proof is not None:
        grant = temporary(store,revision,foreground,grant,action,job,proof,text,check)
    elif grant.get("source")=="qq":
        raise LifeError("handoff_required",403)
    need(grant["status"] == "lent", "handoff_required", 403)
    actual = grant["app"]
    need(app is None or actual==app or app=="browser" and actual in ("chrome","edge"), "wrong_window", 403)
    def guard():
        check()
        need(handoff(store, revision) == grant, "handoff_ended")
    directory = mkdir(folder(store) / "views")
    file = directory / (grant["nonce"] + ".json")
    framed = actual == "calculator" and "calculator" in grant.get("identity", {})

    def observe(frame=None):
        guard()
        if frame is None:
            frame = (native(runtime(store), grant, guard) if framed
                     else sky(runtime(store), "observe", guard))
        if needs_zoom(actual, frame["view"]):
            # Discard every row in an incomplete or ambiguous tree. An
            # independent worker can still verify the specific +/- pair.
            frame = native(runtime(store), grant, guard)
        narrow = actual in OFFICE and frame.get("zoom") is True
        view = frame["view"]
        need(not view.get("truncated"), "incomplete_controls")
        if actual in NAVIGATION:
            from computer_navigation import candidates
            rows,selected = candidates(actual,view["controls"])
            value = dict(section=selected) if selected else None
        else:
            rows = [c for c in view["controls"] if c["role"]=="button" and
                    re.fullmatch(BUTTONS[actual],c["name"],re.I)]
            value = (frame.get("reading") if grant.get("readout") is True else None) if framed or narrow else reading(
                runtime(store), grant, guard)
        # The same window can expose the same button after a click. An earlier
        # reference must not authorize it again, even for an identical snapshot.
        generation = os.urandom(16).hex()
        controls = {key(grant["nonce"], generation, view["window"], c): c for c in rows}
        guard()
        save(file, dict(window=view["window"], controls=controls, zoom=narrow))
        result = dict(application=grant["app"], buttons=[dict(id=i, name=c["name"]) for i,c in controls.items()])
        if value:
            result["reading"] = value
        return result
    if action == "observe":
        # A failed refresh must not leave a previous button usable on disk.
        if file.exists():
            save(file, {})
        return observe()
    need(action == "press" and isinstance(button, str) and file.is_file(), "observation_required")
    view = load(file)
    need(button in view.get("controls",{}), "observe_again")
    target = dict(window=view["window"], control=view["controls"][button])
    save(file, {})  # consume once, even if the result is uncertain
    narrow = framed or (actual in OFFICE and view.get("zoom") is True)
    if expected_reading is not None:
        # Consume the reference even if a document or display changed in place.
        # Never save the previous number to the view, task journal or filenames.
        need(grant.get("readout") is True and type(expected_reading) is dict and
             ((actual in OFFICE and set(expected_reading)=={"zoom_percent"} and
               type(expected_reading["zoom_percent"]) is int and 10<=expected_reading["zoom_percent"]<=500) or
              (actual=="calculator" and set(expected_reading)=={"number"} and
               type(expected_reading["number"]) is str and 0<len(expected_reading["number"])<=48)),
             "observe_again")
        if not narrow:
            need(reading(runtime(store),grant,guard)==expected_reading, "observe_again")
            guard()
    if actual in NAVIGATION:
        # This route is a single navigation, even if the caller were to
        # ignore the model-side stop and re-observe under the same job.
        marker = directory / (grant["nonce"] + ".used")
        need(not marker.exists(),"handoff_ended")
        save(marker,{"used":True})
    try:
        if actual in NAVIGATION:
            result = navigate(runtime(store), grant, target, guard)
        elif narrow:
            result = native(runtime(store), grant, guard, target, expected_reading=expected_reading)
        else:
            result = sky(runtime(store), "press", guard, target=target)
    except Exception as exc:
        raise LifeError("press_unconfirmed_no_retry") from exc
    if actual in NAVIGATION and result.get("pressed") is False and result.get("unavailable") is True:
        raise LifeError("navigation_unavailable")
    if (framed or actual in OFFICE) and result.get("pressed") is False and result.get("unavailable") is True:
        raise LifeError("observe_again")
    need(result.get("pressed") is True, "press_unconfirmed_no_retry")
    # An Invoke receipt never proves a document changed. Give the model the
    # new UI, never repeat Invoke if looking at the result fails.
    completed = dict(application=grant["app"], invoked=target["control"]["name"])
    try:
        if "after" in result and not result["after"]:
            return dict(completed, observe_again=True)
        refreshed = observe(result.get("after"))
    except Exception:
        return dict(completed, observe_again=True)
    return dict(refreshed, invoked=completed["invoked"], observed_after=True)
