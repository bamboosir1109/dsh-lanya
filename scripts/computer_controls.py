"""One verified Calculator keypad or Office zoom operation per worker.

The frame and application must remain identical. No simulated pointer,
general selector or text input. A partial OpenSky tree is never used.
"""
from hashlib import sha256
import json
from pathlib import Path
import sys
import time

# Automation identifiers are application protocol, never a chat intent filter.
LABELS = {
    **{f"num{n}Button": str(n) for n in range(10)},
    "plusButton": "+", "minusButton": "-", "multiplyButton": "×", "divideButton": "÷",
    "equalButton": "=", "clearButton": "清除", "clearEntryButton": "清除输入",
    "backSpaceButton": "退格", "percentButton": "%", "negateButton": "取反",
    "decimalSeparatorButton": ".", "xpower2Button": "平方", "squareRootButton": "平方根",
    "invertButton": "倒数",
}


def button(node, pid, key, label):
    rect = node.CurrentBoundingRectangle
    if rect.right <= rect.left or rect.bottom <= rect.top:
        return
    token = [pid, key, list(node.GetRuntimeId()), rect.left, rect.top, rect.right, rect.bottom]
    return dict(id=sha256(json.dumps(token).encode()).hexdigest(), role="button", name=label, automation=key)


def describe(node, api, pid):
    if (node.CurrentProcessId != pid or node.CurrentControlType != api.UIA_ButtonControlTypeId or
            not node.CurrentIsEnabled or node.CurrentIsOffscreen or node.CurrentIsPassword):
        return
    key = node.CurrentAutomationId
    if key not in LABELS:
        return
    return button(node, pid, key, LABELS[key])


def unique(buttons):
    seen = set()
    for row in buttons:
        if row["automation"] in seen:
            return False
        seen.add(row["automation"])
    return 0 < len(buttons) <= len(LABELS)


def resolve(ui, api, root, pid, expected):
    key = expected.get("automation")
    if key not in LABELS:
        return
    items = root.FindAll(api.TreeScope_Descendants, ui.CreatePropertyCondition(api.UIA_AutomationIdPropertyId, key))
    if items.Length != 1:
        return
    node = items.GetElement(0)
    if describe(node, api, pid) != expected:
        return
    return invocation(ui, api, node, pid)


def office_pair(ui, api, bar, pid):
    """Excel names the track halves just like the +/- buttons. Exclude the track."""
    from computer_display import status_items, zoom_label, zoom_slider

    slider = zoom_slider(ui, api, bar, pid)
    if slider is None:
        return []
    track = slider.CurrentBoundingRectangle
    candidates = status_items(ui, api, bar, pid, api.UIA_ButtonControlTypeId)
    found = {}
    for item in candidates or ():
        name = zoom_label(item.CurrentName)
        if not name:
            continue
        box = item.CurrentBoundingRectangle
        if not box.top <= (track.top + track.bottom) // 2 < box.bottom:
            continue
        gap = box.left - track.right if name == "放大" else track.left - box.right
        if not 0 <= gap <= (track.bottom - track.top):
            continue
        if name in found:
            return []
        row = button(item, pid, "zoomIn" if name == "放大" else "zoomOut", name)
        if row:
            found[name] = (row, item)
    return list(found.values()) if len(found) == 2 else []


def invocation(ui, api, node, pid):
    # Covering dialogs or controls must not receive an invocation.
    box = node.CurrentBoundingRectangle
    current = ui.ElementFromPoint(api.tagPOINT((box.left + box.right)//2, (box.top + box.bottom)//2))
    for _ in range(4):
        if not current:
            return
        if ui.CompareElements(current, node):
            return node.GetCurrentPattern(api.UIA_InvokePatternId).QueryInterface(api.IUIAutomationInvokePattern).Invoke
        if current.CurrentProcessId != pid or current.CurrentControlType not in (
                api.UIA_TextControlTypeId, api.UIA_ImageControlTypeId):
            return
        current = ui.ControlViewWalker.GetParentElement(current)


def empty_expression(ui, api, root, pid):
    # 0 can be the right-hand side of an unfinished calculation. The test
    # must never clear it. Return only a boolean, not the expression.
    hits = root.FindAll(api.TreeScope_Descendants,
                        ui.CreatePropertyCondition(api.UIA_AutomationIdPropertyId, "CalculatorExpression"))
    if hits.Length == 0:
        # Clearing standard mode collapses the expression element. Require
        # the same standard keypad and stable zero in the caller.
        return True
    if hits.Length != 1:
        return False
    label = hits.GetElement(0)
    if (label.CurrentProcessId != pid or label.CurrentIsPassword
            or label.CurrentAutomationId != "CalculatorExpression"):
        return False
    name = label.CurrentName.strip()
    if name in {"", "表达式为空", "The expression is empty"}:
        return True
    # On a fresh launch, the hidden text node can contain only the localized
    # accessibility prefix. A pending “0 +” has the same prefix, plus operands.
    return (name in {"表达式为", "Expression is"} and bool(label.CurrentIsOffscreen)
            and label.CurrentControlType == api.UIA_TextControlTypeId)


def run(request):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from computer_display import automation, sample, status_bar
    from computer_sky import foreground
    from life_state import need

    identity = request["identity"]
    app = request["app"]
    need(app in ("word", "excel", "calculator"), "wrong_window")
    office = app != "calculator"
    child = identity if office else identity["calculator"]
    pid = child["pid"]
    window = sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()

    def check():
        need(foreground() == identity, "handoff_ended")

    def authorize():
        print('{"guard":true}', flush=True)
        need(sys.stdin.buffer.readline(32) == b"continue\n", "handoff_ended")
        check()

    authorize()
    ui, api = automation(request["root"])

    def surface():
        check()
        root = ui.ElementFromHandle(child["hwnd"])
        need(root.CurrentNativeWindowHandle == child["hwnd"] and root.CurrentProcessId == pid
             and root.CurrentIsEnabled and not root.CurrentIsOffscreen and not root.CurrentIsPassword,
             "wrong_window")
        return root

    def observe():
        root = surface()
        if office:
            bar = status_bar(ui, api, root, pid)
            controls = [row for row, item in office_pair(ui, api, bar, pid)
                        if callable(invocation(ui, api, item, pid))]
            need(len(controls) == 2, "incomplete_controls")
            result = dict(view=dict(window=window, controls=controls), zoom=True)
            if request.get("readout") is True:
                result["reading"] = sample(ui, api, app, identity, check, bar=bar)
            check()
            return result
        nodes = root.FindAll(api.TreeScope_Descendants,
                             ui.CreatePropertyCondition(api.UIA_ControlTypePropertyId, api.UIA_ButtonControlTypeId))
        need(0 < nodes.Length <= 160, "incomplete_controls")
        controls = [row for i in range(nodes.Length) if (row := describe(nodes.GetElement(i), api, pid))]
        need(unique(controls), "incomplete_controls")
        result = dict(view=dict(window=window, controls=controls))
        if request.get("readout") is True:
            result["reading"] = sample(ui, api, "calculator", identity, check)
            if request.get("test_empty") is True:
                keys = {row["automation"] for row in controls}
                required = {"clearButton","plusButton","equalButton",*(f"num{n}Button" for n in range(10))}
                result["empty"] = (required <= keys and result["reading"] == {"number":"0"}
                                   and empty_expression(ui, api, root, pid))
        check()
        return result

    if request["action"] == "observe":
        return observe()
    target = request["target"]
    need(request["action"] == "press" and target["window"] == window, "observe_again")
    def lookup():
        root = surface()
        if office:
            bar = status_bar(ui, api, root, pid)
            if bar is not None:
                for row, item in office_pair(ui, api, bar, pid):
                    if row == target["control"]:
                        return invocation(ui, api, item, pid)
            return
        return resolve(ui, api, root, pid, target["control"])

    if not callable(lookup()):
        return {"pressed": False, "unavailable": True}
    authorize()
    if request.get("expected_reading") is not None:
        if request.get("readout") is not True or observe().get("reading")!=request["expected_reading"]:
            return {"pressed": False, "unavailable": True}
        # A stop may arrive while the two matching UIA samples are being read.
        authorize()
    if not office and request.get("test_empty") is True:
        # The operator may have started typing in this same window since the
        # empty observation. Recheck the entire keypad and display before input.
        if observe().get("empty") is not True:
            return {"pressed": False, "unavailable": True}
    invoke = lookup()
    if not callable(invoke):
        return {"pressed": False, "unavailable": True}
    check()
    invoke()
    try:
        time.sleep(.075)
        after = observe()
    except Exception:
        after = None
    return {"pressed": True, "after": after}


if __name__ == "__main__":
    try:
        data = run(json.loads(sys.stdin.buffer.readline(16384)))
    except Exception:
        print('{"error":"incomplete_controls"}')
    else:
        print(json.dumps({"result":data}, ensure_ascii=True, allow_nan=False))
