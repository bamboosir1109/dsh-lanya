"""Read a single result from the explicitly lent application.

This helper cannot issue input. It never walks the desktop, reads document
bodies, inspects edit fields or returns arbitrary UI text. A missing reading
is not an action failure and never authorizes repeating a button.
"""
import json
import os
from pathlib import Path
import re
import sys
import time


def number(label):
    if not isinstance(label, str) or len(label) > 80:
        return
    # Fixed English and Chinese Calculator accessibility formats. Keep digits
    # as text: a double would round long results. Don't guess other locales.
    match = re.fullmatch(
        r"(?:显示为 |Display is )?([−-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)"
        r"(?:\.[0-9]+)?(?:[eE][+−-]?[0-9]{1,3})?)", label)
    if match:
        value = match[1].replace(",", "").replace("−", "-")
        if len(value) <= 48:
            return {"number": value}


def unique(ui, api, parent, prop, identifier, pid, kinds):
    matches = parent.FindAll(api.TreeScope_Descendants, ui.CreatePropertyCondition(prop, identifier))
    if matches.Length != 1:
        return
    item = matches.GetElement(0)
    if not usable(item, pid) or item.CurrentControlType not in kinds:
        return
    box = item.CurrentBoundingRectangle
    if box.right > box.left and box.bottom > box.top:
        return item


def status_bar(ui, api, root, pid):
    if usable(root, pid):
        kind = api.UIA_StatusBarControlTypeId
        return unique(ui, api, root, api.UIA_ControlTypePropertyId, kind, pid, (kind,))


def zoom_slider(ui, api, bar, pid):
    if bar is None or not usable(bar, pid) or bar.CurrentControlType != api.UIA_StatusBarControlTypeId:
        return
    kind = api.UIA_SliderControlTypeId
    slider = unique(ui, api, bar, api.UIA_ControlTypePropertyId, kind, pid, (kind,))
    if slider is not None and slider.CurrentName in ("Zoom", "Zoom level", "缩放", "显示比例", "缩放比例"):
        return slider


def status_items(ui, api, bar, pid, kind):
    items = bar.FindAll(api.TreeScope_Descendants, ui.CreatePropertyCondition(api.UIA_ControlTypePropertyId, kind))
    if items.Length > 64:
        return None
    return [item for i in range(items.Length)
            if usable(item := items.GetElement(i), pid) and item.CurrentControlType == kind]


def zoom_label(name):
    if re.fullmatch(r"(?:放大|Zoom in)(?: *\((?:Ctrl|Control) *\+\))?", name, re.I):
        return "放大"
    if re.fullmatch(r"(?:缩小|Zoom out)(?: *\((?:Ctrl|Control) *[−-]\))?", name, re.I):
        return "缩小"


def zoom(ui, api, bar, slider, pid, limit):
    """Office can expose a non-linear position. Verify the displayed percentage."""
    value = slider.GetCurrentPropertyValueEx(api.UIA_RangeValueValuePropertyId, True)
    if type(value) not in (int, float) or not 10 <= value <= 10 * limit or int(value) != value:
        return
    buttons = status_items(ui, api, bar, pid, api.UIA_ButtonControlTypeId)
    captions = status_items(ui, api, bar, pid, api.UIA_TextControlTypeId)
    if buttons is None or captions is None:
        return
    percent = None
    peers = []
    for item in buttons + captions:
        if item.CurrentControlType == api.UIA_ButtonControlTypeId and zoom_label(item.CurrentName):
            other = item.GetCurrentPropertyValueEx(api.UIA_ValueValuePropertyId, True)
            if isinstance(other, str) and re.fullmatch(r"[0-9]{1,3}", other):
                peers.append(int(other))
            continue
        match = re.fullmatch(r"(?:缩放(?:比例)?|显示比例|Zoom(?: level)?) *([0-9]{1,3}) *%", item.CurrentName, re.I)
        if match:
            box = item.CurrentBoundingRectangle
            if percent is not None or box.right <= box.left or box.bottom <= box.top:
                return
            percent = int(match[1])
    upper = slider.GetCurrentPropertyValueEx(api.UIA_RangeValueMaximumPropertyId, True)
    if type(upper) not in (int, float) or not value <= upper:
        return
    # On the same Word slider, 1000 can mean 100% and 1020 can mean 108%.
    # Never infer a conversion factor from a single sample.
    if upper <= limit:
        if percent is not None and percent != value:
            return
        percent = int(value)
    elif not peers:
        return
    if percent is not None and 10 <= percent <= limit and all(n == percent for n in peers):
        return {"zoom_percent": percent}


def usable(item, pid):
    return (item.CurrentProcessId == pid and not item.CurrentIsOffscreen and not item.CurrentIsPassword
            and item.CurrentIsEnabled)


def one(ui, api, root, app, pid, bar=None):
    if not usable(root, pid):
        return
    if app == "calculator":
        field = unique(ui, api, root, api.UIA_AutomationIdPropertyId, "CalculatorResults", pid,
                       (api.UIA_TextControlTypeId, api.UIA_CustomControlTypeId, api.UIA_GroupControlTypeId))
        if field is not None and field.CurrentAutomationId == "CalculatorResults":
            return number(field.CurrentName)
    elif app in ("word", "excel"):
        slider = zoom_slider(ui, api, bar, pid)
        if slider is None:
            return
        return zoom(ui, api, bar, slider, pid, 400 if app == "excel" else 500)


def sample(ui, api, app, identity, check, *, bar=None):
    # Only report matching observations, even when a provider is mid-animation.
    check()
    if app == "calculator" and "calculator" in identity:
        identity = identity["calculator"]
    root = ui.ElementFromHandle(identity["hwnd"])
    if root.CurrentNativeWindowHandle != identity["hwnd"]:
        return
    # A full Office tree walk can take seconds. Locate the unique status
    # bar just once in this call. Resolve the live slider and caption afresh
    # in each sample; a stale provider or a focus change invalidates both.
    pid = identity["pid"]
    if app in ("word", "excel") and bar is None:
        bar = status_bar(ui, api, root, pid)
        if bar is None:
            return
        check()
    previous = one(ui, api, root, app, pid, bar)
    check()
    if previous:
        time.sleep(.065)
        check()
        if root.CurrentNativeWindowHandle != identity["hwnd"]:
            return
        current = one(ui, api, root, app, pid, bar)
        check()
        if current == previous:
            return current


def automation(root):
    """Use only the locally verified UIA dependency in an isolated worker."""
    from computer_runtime import COM, PINNED, checked
    wheel = Path(root) / COM
    checked(wheel, digest=PINNED[COM][1])
    sys.path.insert(0, str(wheel))
    import comtypes.client as client
    import comtypes.gen
    # Generate the system UIA typelib in memory, never load cached wrappers.
    client.gen_dir = None
    comtypes.gen.__path__ = [str(wheel / "comtypes" / "gen")]
    api = client.GetModule(str(Path(os.environ["SystemRoot"]) / "System32" / "UIAutomationCore.dll"))
    ui = client.CreateObject(api.CUIAutomation, interface=api.IUIAutomation)
    return ui, api


def read(request):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from computer_sky import foreground
    from life_state import need
    identity = request["identity"]

    def check():
        actual = foreground()
        need(all(actual[k] == identity[k] for k in ("hwnd", "pid", "last"))
             and actual.get("calculator") == identity.get("calculator"), "handoff_ended")

    check()
    ui, api = automation(request["root"])
    return sample(ui, api, request["app"], identity, check)


if __name__ == "__main__":
    try:
        result = read(json.loads(sys.stdin.buffer.readline(8192)))
    except Exception:
        result = None
    print(json.dumps({"result": result}, ensure_ascii=True, allow_nan=False))
