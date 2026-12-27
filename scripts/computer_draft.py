"""One literal, unsent draft for an explicitly delegated Windows editor.

This is a private transport. The model neither names a process nor chooses
a handle, a control path, a key sequence or a clipboard payload.
"""
import ctypes
from ctypes import wintypes
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import sys
import time
import unicodedata

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from computer_runtime import folder, locked, require, require_state, runtime, state
from computer_sky import foreground, handoff, process
from life_state import LifeError, key, need, ordinary


def anchor(job, identity):
    return key("screen-editor", job, *(identity[k] for k in ("hwnd", "pid", "last", "exe")))


def screen_anchor(job):
    """A photo remains available even when the window cannot be identified."""
    try:
        return anchor(job, foreground())
    except Exception:
        return None


def literal(text, source):
    from computer_documents import SECRET
    need(type(text) is str and type(source) is str and 1 <= len(text) <= 500 and
         len(source) <= 8000 and text == text.strip() and text in source and
         any(c.isalnum() for c in source.replace(text, "")) and
         all(unicodedata.category(c)[0] != "C" and c not in "\u2028\u2029" for c in text) and
         not SECRET.search(source) and not re.search(
             r"验证码|一次性口令|密码|密钥|私钥|助记词|令牌|\b(?:password|passcode|otp|token|cookie)\b", source, re.I),
         "draft_literal_required", 403)
    return text


def package(identity):
    """Bind to the foreground process' registered, installed Store package."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, identity["pid"])
    need(handle, "draft_application_unavailable")
    handle = wintypes.HANDLE(handle)
    try:
        name, n = ctypes.create_unicode_buffer(512), wintypes.UINT(512)
        need(kernel.GetPackageFullName(handle, ctypes.byref(n), name) == 0,
             "draft_application_unavailable")
    finally:
        kernel.CloseHandle(handle)
    directory = Path(os.environ["ProgramFiles"]) / "WindowsApps" / name.value
    path = Path(identity["exe"])
    need(path.is_absolute() and path.is_relative_to(directory) and
         path.resolve(strict=True) == path, "draft_application_unavailable")
    return name.value.split("_", 1)[0]


def application(identity, label, source):
    name = package(identity)
    notepad = name == "Microsoft.WindowsNotepad" and Path(identity["exe"]).name.lower() == "notepad.exe"
    # Only the installed package's own editor surface is eligible. Never
    # resolve aliases into an arbitrary process or accept a title substring.
    names = {"记事本", "notepad", "windows notepad"} if notepad else {name.rsplit(".", 1)[-1].lower()}
    if label is not None:
        need(type(label) is str and 1 < len(label) <= 40 and label.lower() in names and
             re.search(r"(?<![a-zA-Z0-9_])" + re.escape(label) + r"(?![a-zA-Z0-9_])", source),
             "draft_wrong_window", 403)
    need(not re.search(r"terminal|powershell|console|commandprompt|password|wallet|authenticator|vault",
                       name, re.I), "draft_application_unavailable")
    return "notepad" if notepad else "composer"


def authorise_picture(store, revision, origin, at):
    from computer_tasks import identifier, receipts
    need(type(origin) is dict and set(origin) == {"screen_at", "revision", "job", "anchor"} and
         type(origin["screen_at"]) is int and type(origin["revision"]) is int and
         origin["revision"] == revision, "draft_stale_picture", 403)
    screen = identifier(origin["job"])
    identifier(origin["anchor"])
    start = origin["screen_at"]
    current = state(store)
    need(start <= at and int(time.time()*1000) - start <= 300000 and
         all(type(current.get(k)) is int and current[k] <= start
             for k in ("screen_since", "vision_since", "window_since")), "draft_stale_picture", 403)
    try:
        rows = receipts(store, screen)
    except FileNotFoundError as exc:
        raise LifeError("draft_stale_picture", 403) from exc
    need(len(rows) == 1 and rows[0]["step"] == key("screen", screen) and
         rows[0]["action"] == "screenshot" and rows[0]["status"] == "accepted",
         "draft_stale_picture", 403)


def dispatch(store, request):
    from computer_tasks import identifier, jobs, note
    fields = {"tool", "cwd", "agent_preset", "conversation_key", "job", "revision",
              "draft_at", "direct_text", "origin", "args"}
    args = request["args"]
    need(set(request) == fields and args.get("action") == "draft" and
         set(args) <= {"action", "text", "window"}, "invalid_draft_request", 403)
    source, at, origin = request["direct_text"], request["draft_at"], request["origin"]
    text = literal(args.get("text"), source)
    label = args.get("window")
    if label is not None:
        need(type(label) is str and label in source.replace(text, ""), "draft_wrong_window", 403)
    need(type(at) is int and (origin is not None or label is not None), "draft_target_required", 403)
    need(type(request["revision"]) is int or request["revision"] is None, "invalid_draft_request", 403)
    revision = require(store, request["revision"])
    job = identifier(request["job"])
    step = key("draft", job)

    def permission():
        since = require_state(store, revision).get("window_since")
        need(type(since) is int and since <= at, "window_off", 403)
        need(-3000 <= int(time.time()*1000) - at <= 45000, "handoff_ended", 403)

    with locked(folder(store), "task"):
        permission()
        need(not (jobs(store) / job).exists(), "draft_already_attempted", 409)
        need(handoff(store, revision)["status"] not in ("lent", "selecting"), "window_in_use", 409)
        if origin is not None:
            authorise_picture(store, revision, origin, at)
        identity = foreground()
        if origin is not None:
            need(anchor(origin["job"], identity) == origin["anchor"], "draft_wrong_window", 403)
        kind = application(identity, label, source)
        attempted = False

        def guard():
            permission()
            if origin is not None:
                need(int(time.time()*1000) - origin["screen_at"] <= 300000, "draft_stale_picture", 403)
            need(foreground() == identity, "draft_wrong_window", 403)

        def commit():
            nonlocal attempted
            need(not attempted, "draft_already_attempted")
            guard()
            need(handoff(store, revision)["status"] not in ("lent", "selecting"), "window_in_use", 409)
            note(store, job, step, "draft", "unconfirmed")
            attempted = True

        note(store, job, step, "draft", "running")
        try:
            helper = Path(__file__).resolve()
            ordinary(helper)
            payload = dict(root=str(runtime(store)), identity=identity, kind=kind, text=text)
            # Chromium checks and acknowledges each character. Keep the
            # 45-second delegation and foreground checks live throughout.
            timeout = 5 + .024 * len(text) if kind == "composer" else 5
            result = process([sys.executable, "-I", "-S", "-B", helper], payload, guard, timeout, commit=commit)
            guard()
            need(attempted and result is True, "draft_field_unavailable")
            note(store, job, step, "draft", "done")
            return dict(revision=revision, verified=True, submitted=False)
        except Exception as exc:
            if attempted:
                raise LifeError("draft_unconfirmed_no_retry") from exc
            code = exc.code if isinstance(exc, LifeError) else "draft_field_unavailable"
            note(store, job, step, "draft", "error", code=code)
            raise LifeError(code) from exc


def visible(element, pid):
    return (element.CurrentProcessId == pid and not element.CurrentIsOffscreen and
            not element.CurrentIsPassword and element.CurrentIsEnabled)


@lru_cache(maxsize=1)
def ia2_type(api):
    """Read-only IAccessible2 states & attributes for the Windows MSAA bridge.

    Slot order follows LinuxA11y/IAccessible2 api/Accessible2.idl. Only the
    two named getters are called. The other slots are layout padding.
    """
    from comtypes import BSTR, COMMETHOD, GUID, HRESULT
    from ctypes import POINTER, c_long

    class EditorInfo(api.IAccessible):
        _iid_ = GUID("{E89F726E-C4F4-4c19-BB19-B647D7FA8478}")
        _methods_ = [COMMETHOD([], HRESULT, "unused%d" % k) for k in range(7)] + [
            COMMETHOD([], HRESULT, "readStates", (["out", "retval"], POINTER(c_long), "states")),
        ] + [COMMETHOD([], HRESULT, "unused%d" % k) for k in range(8, 17)] + [
            COMMETHOD([], HRESULT, "readAttributes", (["out", "retval"], POINTER(BSTR), "attrs")),
        ]

    return EditorInfo


def legacy_editor(api, item):
    from comtypes import IServiceProvider
    ptr = item.GetCurrentPattern(api.UIA_LegacyIAccessiblePatternId)
    if not ptr:
        return None, {}
    provider = ptr.QueryInterface(api.IUIAutomationLegacyIAccessiblePattern)
    base = provider.GetIAccessible()
    if not base:
        return None, {}
    service = base.QueryInterface(IServiceProvider)
    info = service.QueryService(api.IAccessible._iid_, ia2_type(api))
    states = info.readStates()
    if states & 0x208 != 0x208 or states & 0x2004:  # editable + multiline, not single-line/defunct
        return None, {}
    properties = {}
    for pair in (info.readAttributes() or "").split(";"):
        name, _, value = pair.partition(":")
        if name in ("tag", "class", "xml-roles"):
            properties[name] = value
    if properties.get("tag") not in ("div", "textarea"):
        return None, {}
    return provider, properties


def editor_check(ui, api, item, pid):
    """Read fresh editor state in one UIA call before each UTF-16 unit."""
    # Reuse only the list of requested properties. A previous snapshot
    # cannot authorize another character after focus or visibility changes.
    request = ui.CreateCacheRequest()
    request.TreeScope = api.TreeScope_Element
    request.AutomationElementMode = api.AutomationElementMode_None
    for prop in (api.UIA_ProcessIdPropertyId, api.UIA_HasKeyboardFocusPropertyId,
                 api.UIA_IsOffscreenPropertyId, api.UIA_IsPasswordPropertyId, api.UIA_IsEnabledPropertyId):
        request.AddProperty(prop)

    def current():
        snapshot = item.BuildUpdatedCache(request)
        return (snapshot.CachedProcessId == pid and snapshot.CachedHasKeyboardFocus and
                not snapshot.CachedIsOffscreen and not snapshot.CachedIsPassword and snapshot.CachedIsEnabled)

    return current


class RichDraft:
    """Target one Chromium editor even if it has no settable value."""
    def __init__(self, ui, api, item, identity, check, legacy):
        self.ui, self.api, self.item = ui, api, item
        self.check = check
        self.identity = identity
        self.legacy = legacy
        if legacy is None:
            provider = item.GetCurrentPattern(api.UIA_TextPatternId)
            need(provider, "draft_field_unavailable")
            self.reader = provider.QueryInterface(api.IUIAutomationTextPattern)

    @property
    def CurrentValue(self):
        if self.legacy is not None:
            return self.legacy.CurrentValue
        return self.reader.DocumentRange.GetText(1024)

    def SetValue(self, text):
        user = ctypes.WinDLL("user32", use_last_error=True)
        handle = wintypes.HWND(self.identity["hwnd"])
        current = editor_check(self.ui, self.api, self.item, self.identity["pid"])
        for char in text:
            self.check()
            need(unicodedata.category(char)[0] != "C" and char not in "\u2028\u2029", "draft_literal_required")
            data = char.encode("utf-16-le")
            for offset in range(0, len(data), 2):
                code = int.from_bytes(data[offset:offset+2], "little")
                need(current() and foreground() == self.identity, "draft_wrong_window")
                result = ctypes.c_size_t()
                need(user.SendMessageTimeoutW(handle, 0x0102, code, 1, 2, 300, ctypes.byref(result)),
                     "draft_unconfirmed_no_retry")  # WM_CHAR, only this delegated window


def composer_group(ui, api, root):
    where = ui.CreatePropertyCondition(api.UIA_ControlTypePropertyId, api.UIA_GroupControlTypeId)
    editable = ui.CreatePropertyCondition(api.UIA_IsKeyboardFocusablePropertyId, True)
    return root.FindAll(api.TreeScope_Descendants, ui.CreateAndCondition(where, editable))


def field(ui, api, identity, kind, screen, check=lambda: None):
    root = ui.ElementFromHandle(identity["hwnd"])
    pid = identity["pid"]
    need(root and visible(root, pid), "draft_wrong_window")
    types = [api.UIA_EditControlTypeId]
    if kind == "notepad":
        types.append(api.UIA_DocumentControlTypeId)
    else:
        types.append(api.UIA_GroupControlTypeId)
    found = []
    for role in types:
        query = ui.CreatePropertyCondition(api.UIA_ControlTypePropertyId, role)
        controls = (composer_group(ui, api, root) if role == api.UIA_GroupControlTypeId else
                    root.FindAll(api.TreeScope_Descendants, query))
        need(controls.Length <= 24, "draft_ambiguous")
        for i in range(controls.Length):
            item = controls.GetElement(i)
            if item.CurrentIsOffscreen or not item.CurrentIsEnabled:
                continue
            need(visible(item, pid) and item.CurrentControlType == role and
                 item.CurrentIsKeyboardFocusable, "draft_field_unavailable")
            legacy, attrs = None, {}
            if kind == "composer" and item.CurrentFrameworkId == "Chrome" and not item.CurrentAriaProperties:
                legacy, attrs = legacy_editor(api, item)
            rich = bool({"ProseMirror", "ql-editor"}.intersection(
                str(item.CurrentClassName or attrs.get("class", "")).split()))
            if role == api.UIA_GroupControlTypeId and not rich:
                continue
            found.append((item, rich, legacy, attrs))
    need(found, "draft_field_unavailable")
    need(len(found) == 1, "draft_ambiguous")
    item, rich, legacy, attrs = found[0]
    box = item.CurrentBoundingRectangle
    need(0 <= box.left < box.right <= screen[0] and 0 <= box.top < box.bottom <= screen[1],
         "draft_wrong_window")
    metadata = " ".join(str(x or "") for x in (
        item.CurrentName, item.CurrentAutomationId, item.CurrentClassName,
        item.CurrentAriaRole, item.CurrentAriaProperties, *attrs.values()))
    need(not re.search(r"passw|token|secret|credit|cardnumber|security code|search|address bar|"
                       r"one.time|username|password|terminal|command|验证码|密码|口令|搜索|查找|地址栏|终端",
                       metadata, re.I), "draft_field_unavailable")
    if kind == "composer":
        # A normal input (search, login, command palette, etc.) is never a
        # composer. Require an accessible multiline editor on the main surface.
        aria = item.CurrentAriaProperties or ""
        need(item.CurrentFrameworkId == "Chrome" and
             (legacy is not None or "multiline=true" in aria) and
             "readonly=true" not in aria, "draft_field_unavailable")
    else:
        need(str(item.CurrentClassName).lower().startswith("richedit"), "draft_field_unavailable")
    if kind == "composer" and (rich or attrs.get("tag") == "div"):
        pattern = RichDraft(ui, api, item, identity, check, legacy)
    else:
        pattern = value_pattern(item, api)
    if kind == "composer":
        children = item.FindAll(api.TreeScope_Descendants, ui.CreateTrueCondition())
        if legacy is not None and attrs.get("tag") == "div" and not children.Length and pattern.CurrentValue == "\n":
            pattern = EmptyParagraph(pattern)
        elif children.Length == 1 and pattern.CurrentValue == "\n":
            br = children.GetElement(0)
            if (br.CurrentControlType == api.UIA_TextControlTypeId and
                    br.CurrentName in ("", "\n") and br.CurrentAriaRole == "description"):
                pattern = EmptyParagraph(pattern)
        elif pattern.CurrentValue == "" and children.Length:
            raise LifeError("draft_occupied")
    return item, pattern


class EmptyParagraph:
    def __init__(self, pattern):
        self.pattern = pattern

    @property
    def CurrentValue(self):
        raw = self.pattern.CurrentValue
        return "" if raw == "\n" else raw

    def SetValue(self, text):
        self.pattern.SetValue(text)


def value_pattern(item, api):
    provider = item.GetCurrentPattern(api.UIA_ValuePatternId)
    need(provider, "draft_field_unavailable")
    pattern = provider.QueryInterface(api.IUIAutomationValuePattern)
    need(pattern and not pattern.CurrentIsReadOnly, "draft_field_unavailable")
    return pattern


def value(item, pattern):
    raw = pattern.CurrentValue
    # RichEdit exposes a final paragraph mark. Distinguish it from an
    # intentional line break by checking the native length, in UTF-16 units.
    if (isinstance(raw, str) and raw.endswith("\r") and
            str(item.CurrentClassName).lower().startswith("richedit") and item.CurrentNativeWindowHandle):
        length = ctypes.c_size_t()
        user = ctypes.WinDLL("user32", use_last_error=True)
        ok = user.SendMessageTimeoutW(wintypes.HWND(item.CurrentNativeWindowHandle), 0x000E,
                                      0, 0, 2, 200, ctypes.byref(length))  # WM_GETTEXTLENGTH
        if ok and length.value == len(raw[:-1].encode("utf-16-le")) // 2:
            return raw[:-1]
    return raw


def fill(ui, locate, text, guard, prepare):
    """Only the verified editor can take focus. No global input or submit action."""
    guard()
    chosen, initial = locate()
    need(value(chosen, initial) == "", "draft_occupied")
    guard()
    current, writer = locate()
    need(ui.CompareElements(chosen, current), "draft_wrong_window")
    need(value(current, writer) == "", "draft_occupied")
    prepare()
    guard()
    target = getattr(writer, "pattern", writer)
    if isinstance(target, RichDraft) and not current.CurrentHasKeyboardFocus:
        if target.legacy is not None:
            target.legacy.Select(1)  # SELFLAG_TAKEFOCUS, without selecting the text
        else:
            current.SetFocus()
        time.sleep(.08)
        guard()
        current, writer = locate()
        need(ui.CompareElements(chosen, current) and current.CurrentHasKeyboardFocus, "draft_wrong_window")
    need(value(current, writer) == "", "draft_occupied")
    writer.SetValue(text)
    for wait in (.06, .19):
        time.sleep(wait)
        guard()
        after, reader = locate()
        need(ui.CompareElements(chosen, after) and value(after, reader) == text, "draft_unconfirmed_no_retry")
    guard()
    return True


def worker(payload):
    from computer_display import automation
    from computer_screen import _interactive
    identity = payload["identity"]
    user = ctypes.WinDLL("user32")
    user.SetThreadDpiAwarenessContext.restype = wintypes.HANDLE
    need(user.SetThreadDpiAwarenessContext(wintypes.HANDLE(-4)), "draft_field_unavailable")
    screen = user.GetSystemMetrics(0), user.GetSystemMetrics(1)

    def guard():
        _interactive()
        need(foreground() == identity, "draft_wrong_window")

    def gate(commit=False):
        print(json.dumps({"guard": True, "commit": commit}), flush=True)
        need(sys.stdin.buffer.readline(16) == b"continue\n", "handoff_ended")

    guard()
    ui, api = automation(payload["root"])

    def locate():
        return field(ui, api, identity, payload["kind"], screen, gate)

    # Some providers expose controls only after the first accessibility query.
    # Warm the tree once before selection. Never retry a write.
    if payload["kind"] == "composer":
        root = ui.ElementFromHandle(identity["hwnd"])
        need(visible(root, identity["pid"]), "draft_wrong_window")
        root.FindFirst(api.TreeScope_Descendants,
                       ui.CreatePropertyCondition(api.UIA_ControlTypePropertyId, api.UIA_DocumentControlTypeId))
        time.sleep(.22)
    return fill(ui, locate, payload["text"], guard, lambda: gate(True))


if __name__ == "__main__":
    try:
        response = {"result": worker(json.loads(sys.stdin.buffer.readline(32768)))}
    except Exception as error:
        response = {"error": error.code if isinstance(error, LifeError) else "draft_field_unavailable"}
    print(json.dumps(response, ensure_ascii=True))
