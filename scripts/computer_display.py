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
    if (item.CurrentProcessId != pid or item.CurrentIsOffscreen or item.CurrentIsPassword
            or not item.CurrentIsEnabled or item.CurrentControlType not in kinds):
        return
    box = item.CurrentBoundingRectangle
    if box.right > box.left and box.bottom > box.top:
        return item


def one(ui, api, root, app, pid):
    if (root.CurrentProcessId != pid or root.CurrentIsOffscreen or root.CurrentIsPassword
            or not root.CurrentIsEnabled):
        return
    if app == "calculator":
        field = unique(ui, api, root, api.UIA_AutomationIdPropertyId, "CalculatorResults", pid,
                       (api.UIA_TextControlTypeId, api.UIA_CustomControlTypeId, api.UIA_GroupControlTypeId))
        if field is not None and field.CurrentAutomationId == "CalculatorResults":
            return number(field.CurrentName)
    elif app in ("word", "excel"):
        kind = api.UIA_StatusBarControlTypeId
        bar = unique(ui, api, root, api.UIA_ControlTypePropertyId, kind, pid, (kind,))
        if bar is None:
            return
        kind = api.UIA_SliderControlTypeId
        slider = unique(ui, api, bar, api.UIA_ControlTypePropertyId, kind, pid, (kind,))
        if slider is None or slider.CurrentName not in ("Zoom", "Zoom level", "缩放", "显示比例", "缩放比例"):
            return
        value = slider.GetCurrentPropertyValueEx(api.UIA_RangeValueValuePropertyId, True)
        if type(value) in (int, float) and 10 <= value <= (400 if app == "excel" else 500) and int(value) == value:
            return {"zoom_percent": int(value)}


def sample(ui, api, app, identity, check):
    # Only report matching observations, even when a provider is mid-animation.
    check()
    root = ui.ElementFromHandle(identity["hwnd"])
    if root.CurrentNativeWindowHandle != identity["hwnd"]:
        return
    previous = one(ui, api, root, app, identity["pid"])
    check()
    if previous:
        time.sleep(.065)
        check()
        current = one(ui, api, root, app, identity["pid"])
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
        need(all(actual[k] == identity[k] for k in ("hwnd", "pid", "last")), "handoff_ended")

    check()
    ui, api = automation(request["root"])
    return sample(ui, api, request["app"], identity, check)


if __name__ == "__main__":
    try:
        result = read(json.loads(sys.stdin.buffer.readline(8192)))
    except Exception:
        result = None
    print(json.dumps({"result": result}, ensure_ascii=True, allow_nan=False))
