"""One current private instruction can lend one foreground window.

No selection based on a chat transcript. The caller must provide an explicit
application designation from the current instruction, independently of the
model's choice of a control. Neither is an executable name or a command.
"""
import os
from pathlib import Path
import re
import subprocess
import time

from computer_runtime import folder, load, locked, require, save, state
from life_state import LifeError, key, need, ordinary

# Validation of the model-selected literal, never a search for an activity.
NAMES = {
    "calculator": ("计算器", "calculator"),
    "word": ("word", "微软word"),
    "excel": ("excel", "微软excel"),
    "edge": ("edge", "微软浏览器", "microsoft edge"),
    "chrome": ("chrome", "谷歌浏览器", "google chrome"),
    "browser": ("浏览器", "browser"),
    "qq": ("qq", "电脑qq", "桌面qq", "腾讯qq", "qqnt"),
}
PUBLISHERS = {
    "qq.exe": ("qq", "Tencent Technology (Shenzhen) Company Limited"),
    "msedge.exe": ("edge", "Microsoft Corporation"),
    "chrome.exe": ("chrome", "Google LLC"),
}
NAVIGATION = frozenset(("qq","chrome","edge"))


def designation(label, text):
    need(type(label) is str and type(text) is str and 1 < len(label) <= 32 and len(text) <= 8000,
         "named_window_required")
    # Don't extract e.g. Word from a larger Latin word, or QQ from an ID.
    need(re.search(r"(?<![a-zA-Z0-9_])" + re.escape(label) + r"(?![a-zA-Z0-9_])", text),
         "named_window_required")
    selected = [app for app,names in NAMES.items() if label.lower() in names]
    need(len(selected)==1, "unsupported_application")
    return selected[0]


def publisher(path):
    """Verify the signed foreground binary, including non-default installations."""
    from computer_sky import child_env
    need(os.name == "nt" and path.is_absolute() and path.name.lower() in PUBLISHERS, "wrong_window")
    ordinary(path)
    need(path.resolve(strict=True) == path, "wrong_window")
    before = path.stat()
    binary = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    # Fixed, non-interactive signature inspection only. No model/QQ text in
    # the command, no prompts and no dependency on user profile scripts.
    query = ("$ErrorActionPreference='Stop';"
             "$s=Microsoft.PowerShell.Security\\Get-AuthenticodeSignature -LiteralPath $env:CHECK_BINARY;"
             "if($s.Status -ne 'Valid'){exit 1};"
             "[Console]::WriteLine($s.SignerCertificate.GetNameInfo('SimpleName',$false))")
    try:
        result = subprocess.run([str(binary), "-NoLogo", "-NonInteractive", "-NoProfile", "-Command", query],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=dict(child_env(),CHECK_BINARY=str(path)), creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=7, shell=False)
    except (OSError,subprocess.SubprocessError) as exc:
        raise LifeError("window_unverified") from exc
    after = path.stat()
    app, signer = PUBLISHERS[path.name.lower()]
    need(result.returncode == 0 and result.stdout.strip() == signer.encode("ascii") and
         os.path.samestat(before,after) and before.st_mtime_ns==after.st_mtime_ns, "window_unverified")
    return app


def calculator_package(path, package):
    """The signed Store family, not just the name of a process or window."""
    return bool(re.fullmatch(r"Microsoft\.WindowsCalculator_[0-9.]+_(?:x64|x86|arm64|neutral)__8wekyb3d8bbwe",
                             package, re.I) and
                path.parent == Path(os.environ["ProgramFiles"]) / "WindowsApps" / package and
                path.name.lower() in ("calculatorapp.exe", "calculator.exe"))


def calculator_frame(user, kernel, identity):
    """Unwrap only an unambiguous, visible UWP Calculator in the OS frame.

    Keep the real top-level HWND/PID for foreground and input guards. The
    second pair binds controls and readout and must survive every recheck.
    """
    path = Path(identity["exe"])
    framed = path == Path(os.environ["SystemRoot"]) / "System32" / "ApplicationFrameHost.exe"
    if not framed and not calculator_package(path, path.parent.name):
        return
    import ctypes
    from ctypes import wintypes

    def class_name(handle):
        buf = ctypes.create_unicode_buffer(128)
        need(user.GetClassNameW(handle, buf, len(buf)), "window_unavailable")
        return buf.value

    host = wintypes.HWND(identity["hwnd"])
    if framed and class_name(host) != "ApplicationFrameWindow":
        return
    candidates = []
    owners = set()
    failed = False

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(raw, _):
        nonlocal failed
        try:
            handle = wintypes.HWND(raw)
            if user.IsWindowVisible(handle):
                pid = wintypes.DWORD()
                need(user.GetWindowThreadProcessId(handle, ctypes.byref(pid)) and pid.value, "window_unavailable")
                if pid.value != identity["pid"]:
                    owners.add(pid.value)
                    if class_name(handle) == "Windows.UI.Core.CoreWindow":
                        candidates.append((raw, pid.value))
            return True
        except Exception:
            failed = True
            return False

    if framed:
        user.EnumChildWindows(host, visit, 0)
        if failed or len(owners) != 1 or len(candidates) != 1:
            return
        child, pid = candidates[0]
    else:
        child, pid = identity["hwnd"], identity["pid"]
    proc = kernel.OpenProcess(0x1000, False, pid)
    if not proc:
        return
    handle = wintypes.HANDLE(proc)
    try:
        name, n = ctypes.create_unicode_buffer(512), wintypes.UINT(512)
        if kernel.GetPackageFullName(handle, ctypes.byref(n), name) != 0:
            return
        binary, size = ctypes.create_unicode_buffer(4096), wintypes.DWORD(4096)
        if not kernel.QueryFullProcessImageNameW(handle, 0, binary, ctypes.byref(size)):
            return
        if not calculator_package(Path(binary.value), name.value):
            return
        if not framed and path != Path(binary.value):
            return
        if (not framed or user.IsChild(host, wintypes.HWND(child))) and user.GetForegroundWindow() == identity["hwnd"]:
            return dict(hwnd=child, pid=pid)
    finally:
        kernel.CloseHandle(handle)


def application(store, expected, identity, check):
    from computer_sky import OFFICE, locate, runtime
    path = Path(identity["exe"])
    if expected in OFFICE:
        need(path.name.upper()==OFFICE[expected] and path==locate(runtime(store),expected,check), "wrong_window")
    elif expected == "calculator":
        if identity.get("calculator") and path == Path(os.environ["SystemRoot"]) / "System32" / "ApplicationFrameHost.exe":
            return expected
        need(path.parent.parent == Path(os.environ["ProgramFiles"]) / "WindowsApps"
             and path.parent.name.startswith("Microsoft.WindowsCalculator_")
             and path.name.lower() in ("calculatorapp.exe","calculator.exe"), "wrong_window")
    else:
        allowed = ("chrome","edge") if expected == "browser" else (expected,)
        need(PUBLISHERS.get(path.name.lower(),(None,))[0] in allowed, "wrong_window")
        return publisher(path)
    return expected


def binding(store, revision, job, proof, text):
    need(type(proof) is dict and set(proof)=={"label","at","intent"} and
         type(proof["at"]) is int and proof["intent"] in ("inspect","operate") and
         type(job) is str and re.fullmatch("[0-9a-f]{32}",job), "named_window_required",403)
    target = designation(proof["label"], text)
    require(store, revision)
    since = state(store).get("window_since")
    need(type(since) is int and since <= proof["at"], "window_off",403)
    now = int(time.time()*1000)
    need(-3000 <= now-proof["at"] < 180000, "handoff_ended",403)
    return target, key("window",job,revision,target,proof["intent"],proof["at"])


def temporary(store, revision, current, grant, action, job, proof, text, check):
    """A turn-scoped grant cannot replace, extend, or borrow another grant."""
    need(type(proof) is dict and (action=="observe" or action=="press" and proof.get("intent")=="operate"),
         "observation_required")
    if grant["status"]=="lent" and grant.get("source")!="qq":
        # An existing manual handoff still works when the model echoes the
        # same window. Keep its original readout choice, expiry and nonce.
        target = designation(proof.get("label"), text)
        need(target==grant["app"],"wrong_window")
        return grant
    target, owner = binding(store,revision,job,proof,text)
    if grant.get("source")=="qq" and grant.get("binding")==owner:
        need(grant["status"]=="lent", "handoff_ended")
        return grant
    need(action=="observe" and grant["status"] not in ("selecting","lent"),"window_in_use")
    base = folder(store)
    path = base / "window.json"
    # A consumed job cannot re-arm, even after focus returns or the last
    # visible grant has been replaced. No message, title or PID in this marker.
    from computer_tasks import job_folder
    marker = job_folder(store,job) / "window-claimed.json"
    need(not marker.exists(), "handoff_ended")
    need(time.time()*1000-proof["at"] <= 45000, "handoff_ended")
    check()
    identity = current()
    app = application(store,target,identity,check)
    expires = proof["at"]/1000 + 180
    value = dict(nonce=os.urandom(16).hex(), app=app, revision=revision, status="lent",
                 source="qq", binding=owner, identity=identity, expires=expires,
                 readout=app not in NAVIGATION)
    with locked(base,"control"):
        check()
        old = load(path) if path.exists() else {}
        need(old.get("revision")!=revision or old.get("status") not in ("selecting","lent"),"window_in_use")
        need(not marker.exists() and current()==identity and time.time()<expires, "handoff_ended")
        save(marker,dict(consumed=True))
        save(path,value)
    return value


def release(store, revision, job, proof, text):
    _, owner = binding(store,revision,job,proof,text)
    path = folder(store) / "window.json"
    with locked(folder(store),"control"):
        grant = load(path) if path.exists() else {}
        if grant.get("source")=="qq" and grant.get("binding")==owner and grant.get("revision")==revision:
            save(path,dict(status="ended",revision=revision,expires=0))
            if re.fullmatch("[a-f0-9]{32}",grant["nonce"]):
                view = folder(store) / "views" / (grant["nonce"]+".json")
                if view.exists():
                    save(view,{})
    return dict(released=True)
