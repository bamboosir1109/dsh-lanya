"""Guarded Windows navigation for an already observed OpenSky control.

QQ navigation is a UIA toggle. OpenSky deliberately invokes buttons only.
Here the input is an opaque, previously observed control, never a coordinate,
a script, a URL to open, an arbitrary caption, or text to type.
"""
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

PAGES = {"上一页","下一页","Previous page","Next page","上一集","下一集"}
MEDIA = {"播放","暂停","播放视频","暂停视频","Play","Pause","Play video","Pause video"}
TOOLBAR = {"返回","后退","前进","Back","Forward"}
QQ = {"消息","联系人","Chats","Contacts"}


def label(app, row):
    text = row.get("name")
    if not isinstance(text,str):
        return
    if app=="qq" and row.get("role")=="switch" and type(row.get("state")) is bool:
        title = re.sub(r"\s*[0-9]{1,6}\+?\s*条未读$", "", text)
        if title in QQ:
            return title
    if app in ("chrome","edge") and row.get("role")=="button" and text in PAGES | MEDIA | TOOLBAR:
        return text


def candidates(app, controls):
    """Exclude duplicate names, actions on the active tab, and unpaired chat controls."""
    names = [label(app,c) for c in controls]
    if app=="qq" and not any(names.count(a)==names.count(b)==1 for a,b in (("消息","联系人"),("Chats","Contacts"))):
        return [],None
    selected = [name for name,c in zip(names,controls) if name and c.get("state") is True]
    current = selected[0] if app=="qq" and len(selected)==1 else None
    items = [dict(c,name=name) for c,name in zip(controls,names)
             if name and names.count(name)==1 and c.get("state") is not True]
    return items,current


def public_control(url, title):
    # Only familiar public reading, search, and video surfaces. No login,
    # admin console, payment, arbitrary form or permission dialogs.
    from life_state import site
    host = site(url)
    path = urlsplit(url).path
    if host=="web:www.bilibili.com" and re.fullmatch(r"/video/BV[a-zA-Z0-9]{10}/?",path):
        return title in MEDIA | {"上一集","下一集"}
    if title not in PAGES:
        return False
    return ((host=="web:search.bilibili.com" and path in ("/all","/video","/all/","/video/")) or
            (host in ("web:www.bing.com","web:cn.bing.com","web:www.google.com","web:github.com") and path=="/search") or
            (host=="web:www.baidu.com" and path=="/s"))


def match_control(node,api,raw):
    if node.CurrentControlType!=api.UIA_ButtonControlTypeId or not node.CurrentIsEnabled or \
            node.CurrentIsPassword or node.CurrentIsOffscreen or node.CurrentName!=raw["name"]:
        return False
    # Upstream Identity() salts the UIA runtime id with the provider PID.
    token = str(node.CurrentProcessId)+":"+".".join(map(str,node.GetRuntimeId()))
    if sha256(token.encode()).hexdigest()!=raw["id"]:
        return False
    box = node.CurrentBoundingRectangle
    return all(abs(v-raw[k])<=1 for v,k in ((box.left,"x"),(box.top,"y"),
        (box.right-box.left,"width"),(box.bottom-box.top,"height")))


def valid_surface(ui, api, root, node, app, title):
    cursor = node
    toolbar = False
    document = None
    for _ in range(32):
        cursor = ui.ControlViewWalker.GetParentElement(cursor)
        if not cursor:
            return False
        if ui.CompareElements(cursor,root):
            if app=="qq":
                return title in QQ and node.CurrentProcessId==root.CurrentProcessId
            if title in TOOLBAR:
                return document is None and toolbar and node.CurrentProcessId==root.CurrentProcessId
            if document is None:
                return False
            url = document.GetCurrentPropertyValueEx(api.UIA_ValueValuePropertyId,True)
            return isinstance(url,str) and public_control(url,title)
        if cursor.CurrentIsPassword or not cursor.CurrentIsEnabled or cursor.CurrentIsOffscreen:
            return False
        kind = cursor.CurrentControlType
        if kind in (api.UIA_WindowControlTypeId,api.UIA_EditControlTypeId,api.UIA_MenuControlTypeId):
            return False
        if kind==api.UIA_ToolBarControlTypeId:
            toolbar = True
        if kind==api.UIA_DocumentControlTypeId:
            if document is not None:
                return False
            document = cursor
    return False


def resolve(ui, api, root, app, raw):
    title = label(app,raw)
    if not title or raw.get("state") is True:
        return
    # Re-hit the center calculated by OpenSky. Never move the pointer.
    x,y = [math.floor(raw[a]+raw[b]/2) for a,b in (("x","width"),("y","height"))]
    node = ui.ElementFromPoint(api.tagPOINT(x,y))
    for _ in range(4):
        if not node:
            return
        if node.CurrentControlType not in (api.UIA_TextControlTypeId, api.UIA_ImageControlTypeId):
            break
        node = ui.ControlViewWalker.GetParentElement(node)
    if not match_control(node,api,raw) or not valid_surface(ui,api,root,node,app,title):
        return
    if app=="qq":
        toggle = node.GetCurrentPattern(api.UIA_TogglePatternId).QueryInterface(api.IUIAutomationTogglePattern)
        if toggle.CurrentToggleState==api.ToggleState_Off:
            return toggle.Toggle
    else:
        return node.GetCurrentPattern(api.UIA_InvokePatternId).QueryInterface(api.IUIAutomationInvokePattern).Invoke


def run(request):
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from computer_runtime import COM, PINNED, checked
    from computer_sky import foreground
    from life_state import need
    identity = request["identity"]

    def check():
        now = foreground()
        need(all(identity[k]==now[k] for k in ("pid","hwnd","last")), "handoff_ended")

    check()
    wheel = Path(request["root"]) / COM
    checked(wheel,digest=PINNED[COM][1])
    sys.path.insert(0,str(wheel))
    import comtypes.client as client
    import comtypes.gen
    client.gen_dir = None
    comtypes.gen.__path__ = [str(wheel / "comtypes" / "gen")]
    api = client.GetModule(str(Path(os.environ["SystemRoot"]) / "System32" / "UIAutomationCore.dll"))
    ui = client.CreateObject(api.CUIAutomation, interface=api.IUIAutomation)
    root = ui.ElementFromHandle(identity["hwnd"])
    need(root.CurrentNativeWindowHandle==identity["hwnd"] and root.CurrentProcessId==identity["pid"]
         and root.CurrentIsEnabled and not root.CurrentIsOffscreen, "wrong_window")
    app = request["app"]
    raw = request["control"]
    if resolve(ui,api,root,app,raw) is None:
        return {"pressed":False,"unavailable":True}
    print('{"guard":true}',flush=True)
    need(sys.stdin.buffer.readline(32)==b"continue\n","handoff_ended")
    check()
    press = resolve(ui,api,root,app,raw)
    if not callable(press):
        return {"pressed":False,"unavailable":True}
    check()
    press()
    return {"pressed":True}


if __name__=="__main__":
    try:
        result = run(json.loads(sys.stdin.buffer.readline(8192)))
    except Exception:
        print('{"error":"navigation_unconfirmed"}')
    else:
        print(json.dumps({"result":result}))
