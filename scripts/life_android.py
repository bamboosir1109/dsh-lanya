"""Guarded Android exploration. Shares the selected emulator and queue with androidd."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import subprocess
import time
from xml.etree.ElementTree import fromstring, ParseError

from androidd import AndroidError, FOCUSED_PACKAGE, OPERATOR_ONLY_APPS, agent_emulator_target, verify_png
from computer_sky import SurfaceMap
from life_guard import frame, new_view, require_view
from life_board import choices, valid_board, verify_move
from life_state import configured, key, LifeError, need, ordinary, PACKAGE
from project_conf import get

GAME = "org.dshlanya.game2048"
READER = "com.android.chromium"
READER_URL = "https://www.python.org/about/"
READER_FIELD = READER + ":id/find_query"
NATIVE = {"com.tencent.mobileqq", "com.tencent.tim", "tv.danmaku.bili", "com.bilibili.app.in"}
SYSTEM = ("android.", "com.android.", "com.nemu.", "com.netease.mumu.", "com.mumu.", "com.google.android.")
PRIVATE_PACKAGE = re.compile(r"(?:^|\.)(?:bank\w*|wallet|pay\w*|mail|phone|sms|settings|camera|store|gallery|"
                             r"authenticator|contacts|password\w*|alipay\w*|mm|vpn\w*)(?:\.|$)", re.I)
SENSITIVE = re.compile(r"支付密码|手机号登录|短信验证码|扫描二维码|请输入密码|确认付款|订单确认|实名认证|"
                       r"登录或注册|请输入手机号|sign in to continue|verification code|one.time password", re.I)
SEARCH_ID = re.compile(r"(?:^|[/_.-])(?:search(?:[_-](?:text|box|input|field|edit|src_text|edittext))?|query|"
                       r"et_search|input_search|find_query)(?:$|[_-](?:edit|text|box|field|input)$)", re.I)
NAV_ID = re.compile(r"(?i)^(?:tab_)?(?:home|discover|explore|recommend|gallery|category|categories|"
                    r"browse|popular|next_page|play_game|game_start|play_pause|next_level|start_game|open_article)$")
NAV_LABEL = re.compile(r"^(?:首页|发现|浏览|推荐|分类|热门|下一页|下一关|继续游戏|开始游戏|查看文章|探索|"
                       r"home|discover|explore|browse|next page|play game|next level|read article)$",re.I)
QUERY = re.compile(r"[\u3400-\u9fffA-Za-z0-9 \-，。！？、：；,.!?《》“”‘’（）【】·]{1,80}")
SCREEN = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
SCORE = re.compile(r"Score\s+(\d+).*?Moves\s+(\d+)", re.I)
MUMU = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Netease/MuMuPlayer/nx_main/MuMuManager.exe"


def apps(worker):
    raw = worker.shell("cmd", "package", "query-activities", "--brief", "--components",
                       "-a","android.intent.action.MAIN", "-c","android.intent.category.LAUNCHER", timeout=5)
    found = {}
    for line in raw.splitlines():
        name, sep, entry = line.strip().partition("/")
        if not sep or not PACKAGE.fullmatch(name) or not re.fullmatch(r"[a-zA-Z0-9_.$]+",entry):
            continue
        if name != READER and (name.startswith(SYSTEM) or name in OPERATOR_ONLY_APPS or
                               name in NATIVE or PRIVATE_PACKAGE.search(name)):
            continue
        found.setdefault(name, name + "/" + entry)
    return dict(sorted(found.items())[:96])


def tree(worker):
    xml = worker.adb("exec-out", "uiautomator", "dump", "/dev/tty", timeout=7)
    start, end = xml.find(b"<hierarchy"), xml.rfind(b"</hierarchy>")
    need(0 <= start < end <= 3000000 and b"<!" not in xml, "android_tree_unavailable")
    try:
        root = fromstring(xml[start:end+12])
    except ParseError as exc:
        raise LifeError("android_tree_unavailable") from exc
    nodes = [dict(node.attrib) for node in root.iter("node")]
    need(0 < len(nodes) <= 5000, "android_tree_unavailable")
    return nodes


def package(worker):
    names = set(FOCUSED_PACKAGE.findall(worker.shell("dumpsys", "window", timeout=3)))
    need(len(names) == 1, "android_focus_changed")
    return next(iter(names))


def home_package(worker):
    result = worker.shell("cmd","package","resolve-activity","--brief","-a","android.intent.action.MAIN",
                          "-c","android.intent.category.HOME",timeout=3)
    component = result.strip().splitlines()[-1] if result.strip() else ""
    package_name, sep, _ = component.partition("/")
    need(sep and PACKAGE.fullmatch(package_name), "android_home_unknown")
    return package_name


def last_touch(worker):
    # InputDispatcher exposes event ages. No keystrokes, coordinates or clipboard contents are collected.
    report = worker.shell("dumpsys", "input", timeout=3)
    ages = re.findall(r"(?:MotionEvent|KeyEvent), age=(\d+)ms", report)
    # A confirmed empty queue after a cold start is different from missing input telemetry.
    need(ages or ("Input Dispatcher State:" in report and re.search(r"RecentQueue: length=0\b", report)),
         "android_input_unknown")
    return min(map(int, ages)) if ages else None


def display(worker):
    sizes = re.findall(r"(?:Physical|Override) size:\s*(\d+)x(\d+)", worker.shell("wm","size",timeout=3))
    need(sizes, "android_size_changed")
    return tuple(map(int,sizes[-1]))


def safe_query(text):
    return (isinstance(text, str) and QUERY.fullmatch(text) and bool(text.strip()) and
            not re.search(r"\d{5}|[a-z0-9]\.[a-z]{2,}|验证码|密码|口令|密钥|令牌|支付|转账|银行卡|token|password|secret",text,re.I))


def rectangle(node, size):
    rect = SCREEN.fullmatch(node.get("bounds",""))
    need(rect, "android_item_unavailable")
    x,y,r,b = map(int, rect.groups())
    need(0 <= x < r <= size[0] and 0 <= y < b <= size[1] and r-x > 6 and b-y > 6,
         "android_item_offscreen")
    return x,y,r-x,b-y


def bounds(node, size):
    x,y,w,h = rectangle(node, size)
    return x+w//2,y+h//2


def search_field(nodes, target, focused=True):
    fields = []
    for node in nodes:
        rid = node.get("resource-id","")
        if (node.get("package") != target or node.get("password") != "false" or
                node.get("enabled") != "true" or not node.get("class","").endswith("EditText") or
                (focused and node.get("focused") != "true")):
            continue
        if (rid == READER_FIELD if target == READER else bool(SEARCH_ID.search(rid))):
            fields.append(node)
    need(len(fields)==1, "android_search_focus_required" if focused else "android_search_unavailable")
    return fields[0]


def manager_call(*args):
    ordinary(MUMU)
    result = subprocess.run([str(MUMU), *args], capture_output=True, timeout=6,
                            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    need(result.returncode == 0, "mumu_command_failed")
    return result.stdout


def instance(worker, call=manager_call):
    need(worker.desktop_loopback, "mumu_instance_unavailable")
    try:
        records = json.loads(call("info","-v","all"))
        matches = [str(row["index"]) for row in records.values()
                   if row.get("is_android_started") is True and
                   str(row.get("adb_host_ip")) + ":" + str(row.get("adb_port")) == worker.serial]
        need(len(matches)==1 and re.fullmatch(r"\d{1,4}",matches[0]), "mumu_instance_changed")
        return matches[0]
    except (ValueError, KeyError, AttributeError, TypeError) as exc:
        raise LifeError("mumu_instance_unavailable") from exc


def enter_query(worker, target, before, text, *, call=manager_call, read=tree, initial=None, after_select=None):
    need(safe_query(text), "ordinary_search_only")
    field = search_field(initial if initial is not None else read(worker), target)
    index = instance(worker, call)
    need(package(worker) == target, "android_focus_changed")
    # Only the in-page find control can replace existing text. Never select a URL or another app's draft.
    if target == READER:
        before()
        worker.shell("input","keycombination","KEYCODE_CTRL_LEFT","KEYCODE_A",timeout=3)
        if after_select:
            after_select()
        need(package(worker) == target, "android_focus_changed")
        need(search_field(read(worker),target).get("resource-id") == field["resource-id"], "android_focus_changed")
    else:
        need(field.get("text","").strip().lower() in ("","搜索","search","请输入搜索内容"), "android_search_not_empty")
    need(instance(worker,call) == index and package(worker) == target, "mumu_instance_changed")
    before()
    call("control","-v",index,"tool","cmd","--cmd","input_text","--text",text)
    time.sleep(0.22)
    need(package(worker)==target, "android_focus_changed")
    nodes = read(worker)
    need(search_field(nodes,target).get("text") == text, "android_input_unconfirmed")
    return nodes


def game_progress(nodes):
    score = next((match for node in nodes if (match := SCORE.search(node.get("text","")))), None)
    tiles = [int(n["content-desc"]) if n.get("content-desc","").isdigit() else 0 for n in nodes
             if n.get("content-desc") == "Empty" or n.get("content-desc","").isdigit()]
    need(score and valid_board(tiles), "android_board_unavailable")
    return dict(score=int(score[1]),moves=int(score[2]),board=tiles)


def navigation(nodes, target, size):
    items = []
    for node in nodes:
        label = (node.get("text") or node.get("content-desc","")).strip()
        rid = node.get("resource-id","").split("/")[-1]
        if (node.get("package") == target and node.get("enabled") == node.get("clickable") == "true"
                and NAV_ID.fullmatch(rid) and NAV_LABEL.fullmatch(label)):
            try:
                box = rectangle(node,size)
            except LifeError:
                continue
            items.append(dict(label=label,box=box))
    return items[:16]


def screen_key(nodes):
    # Changes to app, action targets, focused text and navigation invalidate previous views.
    return key([(n.get("package"),n.get("resource-id"),n.get("bounds"),n.get("focused"),
                 n.get("text"),n.get("content-desc"),n.get("checked"),n.get("selected"))
                for n in nodes if n.get("package") != "com.android.systemui"])


def sensitive(nodes):
    return any(n.get("password") == "true" or SENSITIVE.search(n.get("text","") + n.get("content-desc",""))
               for n in nodes)


def social_targets(nodes, target, size):
    """Only apps exposing a single current-user and content ID have a verifiable interaction target."""
    if target in NATIVE | OPERATOR_ONLY_APPS | {READER,GAME,"com.sankuai.meituan","com.autonavi.minimap"}:
        return None, []
    prefix = target + ":id/"
    account = stable_id(nodes, target, "current_user_id")
    content = stable_id(nodes, target, "post_id")
    creator = stable_id(nodes, target, "creator_id")
    if not account:
        return None, []
    buttons = []
    for node in nodes:
        for action,label,item in (("like","点赞",content),("follow","关注",creator)):
            if (item and node.get("resource-id") == prefix + action + "_button" and
                    node.get("package") == target and node.get("clickable") == node.get("enabled") == "true" and
                    node.get("checked") == node.get("selected") == "false" and
                    (node.get("text") or node.get("content-desc")) in (action.title(),label)):
                buttons.append(dict(action=action,item=item,box=rectangle(node,size)))
    return "android:" + target + "#" + account, buttons


def stable_id(nodes, app, name):
    found = [n.get("text","") for n in nodes if n.get("package") == app and
             n.get("resource-id") == app + ":id/" + name]
    if len(found)==1 and re.fullmatch(r"[\w.-]{1,96}",found[0]):
        return key(app, name, found[0])


def has_confirmed_change(nodes, app, action, item):
    if sensitive(nodes) or stable_id(nodes, app, "post_id" if action == "like" else "creator_id") != item:
        return False
    buttons = [n for n in nodes if n.get("package")==app and n.get("resource-id")==app + ":id/" + action + "_button"]
    return len(buttons)==1 and (buttons[0].get("checked")=="true" or buttons[0].get("selected")=="true")


class Android:
    def __init__(self, worker):
        self.worker = worker
        self.invalidate()

    def invalidate(self):
        self.controls = None
        self.reader_ready = False
        self.view = self.target = self.snapshot = self.size = self.boot = None
        self.measured_at = 0

    def verify_target(self):
        w = self.worker
        options = get("android", {})
        need(agent_emulator_target(options,w.serial) and w.serial == options.get("serial","emulator-5556"),
             "dedicated_emulator_required")
        need(w.work.resolve() == (self.store.data/"android").resolve(), "wrong_device")
        w.online()

    def guard(self, *, require_view=True):
        need(not self.worker.cmd.exists(), "android_operator_active")
        need(package(self.worker) == self.target, "android_focus_changed")
        need(display(self.worker)==self.size, "android_size_changed")
        need(self.worker.shell("cat","/proc/sys/kernel/random/boot_id",timeout=2) == self.boot, "android_restarted")
        age = last_touch(self.worker)
        elapsed = (time.monotonic()-self.measured_at)*1000
        if require_view:
            need(0 <= elapsed <= self.worker.max_age*1000, "view_expired")
            need(age is None or age + 100 >= elapsed, "android_operator_active")

    def ask(self, lease, target, kind, purpose):
        self.invalidate()
        return lease.ask("android:"+target, kind, purpose)

    def observe(self, lease, target, nodes=None):
        w = self.worker
        lease.check()
        need(target in apps(w) and package(w)==target, "android_focus_changed")
        nodes = tree(w) if nodes is None else nodes
        if sensitive(nodes):
            return self.ask(lease,target,"login","当前页面需要本人登录或核对账号")
        need(any(n.get("package")==target for n in nodes), "android_tree_unavailable")
        need(not any(n.get("package") not in {target,"com.android.systemui"} and n.get("clickable")=="true" for n in nodes),
             "android_overlay")
        self.size = display(w)
        self.boot = w.shell("cat","/proc/sys/kernel/random/boot_id",timeout=2)
        self.measured_at = time.monotonic()
        self.target = target
        self.view = new_view()
        self.snapshot = screen_key(nodes)
        self.guard()
        available = ["observe","back","home"]
        result = dict(kind="app", app=target, view=self.view, untrusted=True, available=available)
        if any(n.get("package")==target and n.get("scrollable")=="true" for n in nodes):
            available.append("scroll")
        lease.bind(target="android:"+target)
        share = False
        keys = {}
        if target == GAME:
            boards = [n for n in nodes if n.get("package")==GAME and n.get("content-desc","").startswith("2048 board")]
            if len(boards)==1:
                keys["move",0] = rectangle(boards[0],self.size)
            progress = game_progress(nodes)
            result.update(progress, legal=list(choices(progress["board"])))
            if result["legal"]:
                available.append("move")
            lease.bind(**progress, highest=max(progress["board"]))
            share = True
        elif target == READER:
            # Never expose other tabs, address-bar drafts, suggestions or saved account content.
            page = [n for n in nodes if n.get("resource-id")==READER+":id/url_bar"]
            safe_page = (len(page)==1 and page[0].get("focused")=="false" and
                         page[0].get("text","").removeprefix("https://").rstrip("/") == READER_URL[8:].rstrip("/"))
            finding = any(n.get("resource-id")==READER_FIELD and n.get("focused")=="true" for n in nodes)
            public = any("Python" in n.get("text","") for n in nodes)
            need(public and (safe_page or (finding and getattr(self,"reader_ready",False))), "android_private_page")
            self.reader_ready = True
            share = safe_page
            result.update(title="About Python", search_focused=finding)
            available.append("search_text" if finding else "focus_search")
            lease.bind(title=result["title"])
        else:
            # Unclassified apps expose navigation labels, not the raw UI tree or a full screenshot.
            buttons = navigation(nodes,target,self.size)
            keys.update({("select",i):item["box"] for i,item in enumerate(buttons)})
            result["items"] = [dict(item=i, label=item["label"]) for i,item in enumerate(buttons)]
            if result["items"]:
                available.append("select")
            _, actions = social_targets(nodes,target,self.size)
            keys.update({("react",i):item["box"] for i,item in enumerate(actions)})
            result["interactions"] = [dict(item=i,interaction=v["action"]) for i,v in enumerate(actions)]
            if actions:
                available.extend(("request","react"))
            try:
                field = search_field(nodes,target,False)
                result["search_focused"] = field.get("focused")=="true"
                result["search_available"] = True
                if result["search_focused"]:
                    available.append("search_text")
                    if safe_query(field.get("text")):
                        available.append("search")
                else:
                    keys["focus_search",0] = rectangle(field,self.size)
                    available.append("focus_search")
            except LifeError:
                result["search_available"] = False
        self.control_ids = {k:i for i,k in enumerate(keys)}
        self.controls = SurfaceMap(lease,self.size,[("button", *box) for box in keys.values()])
        self.controls.annotate(result)
        if self.controls.identity is not None:
            for action,name in (("select","items"),("react","interactions")):
                if action in available:
                    result[name] = [row for row in result[name]
                                    if self.controls.available(self.control_ids[action,row["item"]])]
                    if not result[name]:
                        available.remove(action)
                        if action=="react":
                            available.remove("request")
            for action in ("move","focus_search"):
                if target!=READER and action in available and not self.controls.available(self.control_ids.get((action,0))):
                    available.remove(action)
        if share:
            raw = w.adb("exec-out","screencap","-p",timeout=5)
            self.guard()
            need(verify_png(raw) == self.size, "android_size_changed")
            result.update(frame(self.store.data,raw,self.view))
        self.guard()
        lease.verified()
        return result

    def launch(self, lease, target):
        w = self.worker
        known = apps(w)
        need(isinstance(target,str) and target in known, "android_app_unavailable")
        age = last_touch(w)
        need(age is None or age >= 10000, "android_operator_active")
        current = package(w)
        need(current in known or current==home_package(w), "android_operator_active")
        self.invalidate()
        self.reader_ready = False
        lease.bind(target="android:"+target)
        need(not w.cmd.exists(), "android_operator_active")
        lease.before()
        w.current_shot = None
        if target == READER:
            w.shell("am","start","-W","-a","android.intent.action.VIEW","-d",READER_URL,"-p",target,timeout=7)
        else:
            w.shell("am","start","-W","-a","android.intent.action.MAIN","-c","android.intent.category.LAUNCHER",
                    "-n",known[target],timeout=7)
        time.sleep(0.8 if target==READER else 0.35)
        actual = package(w)
        if "permissioncontroller" in actual or "packageinstaller" in actual:
            lease.verified()
            return self.ask(lease,target,"permission","打开应用时遇到系统权限请求")
        need(actual==target, "android_focus_changed")
        lease.verified()
        return self.observe(lease,target)

    def handle(self, lease):
        w = self.worker
        self.store = lease.store
        try:
            w.agent_deadline = time.monotonic()+max(0,(lease.row["expires"]-self.store.now())/1000)
            self.verify_target()
            job = lease.job
            if job["action"]=="apps":
                return dict(kind="apps", apps=list(apps(w)),available=["open","observe"])
            if job["action"]=="open":
                return self.launch(lease,job.get("app"))
            if job["action"]=="observe":
                age = last_touch(w)
                need(age is None or age >= 3000, "android_operator_active")
                return self.observe(lease,package(w))
            require_view(job.get("expected"),self.view)
            self.view = None
            self.guard()
            nodes = tree(w)
            self.guard()
            need(screen_key(nodes)==self.snapshot, "view_changed")
            need(not sensitive(nodes), "android_private_page")
            return self.action(lease,nodes)
        except AndroidError as exc:
            self.invalidate()
            raise LifeError(exc.code) from exc
        except Exception:
            self.invalidate()
            raise
        finally:
            w.agent_deadline = None

    def action(self, lease, nodes):
        job, target, w = lease.job, self.target, self.worker
        action = job["action"]
        width,height = self.size
        x,y = width//2, height//2
        def point(box, index=0):
            key = self.control_ids.get((action,index))
            need(key is not None,"android_item_unavailable")
            pos = self.controls.resolve(lease,key,box)
            if pos:
                return pos
            left,top,width,height = box
            return left+width//2,top+height//2

        def before():
            self.controls.check(lease)
            self.guard()
            lease.before()
            w.current_shot = None
        def tap(x,y):
            before()
            w.shell("input","tap",x,y,timeout=3)
        def submit(*args):
            before()
            w.shell("input",*args,timeout=3)
        if action=="request":
            kind = job.get("kind")
            account,_ = social_targets(nodes,target,self.size)
            if kind == "interact":
                need(account, "verified_account_required")
                return lease.ask(account,kind,"申请使用这个账号的点赞或关注功能")
            return self.ask(lease,target,kind,"当前任务需要本人核对应用状态")
        if action=="react":
            account, actions = social_targets(nodes,target,self.size)
            index, verb = job.get("item"), job.get("interaction")
            need(account and type(index) is int and 0<=index<len(actions) and actions[index]["action"]==verb,
                 "verified_interaction_required")
            if not self.store.can(account,verb,lease.revision):
                return lease.ask(account,"interact","申请使用这个账号的点赞或关注功能")
            item = actions[index]
            position = point(item["box"],index)
            self.store.claim_interaction(lease.uid,account,verb,item["item"])
            tap(*position)
            updated = tree(w)
            need(package(w)==target and social_targets(updated,target,self.size)[0]==account and
                 has_confirmed_change(updated,target,verb,item["item"]), "interaction_unconfirmed")
            self.store.confirm_interaction(lease.uid)
            lease.verified(dict(interaction=verb))
            return self.observe(lease,target,updated)
        if action=="search_text":
            def input_sent():
                self.measured_at = time.monotonic()
            updated = enter_query(w,target,before,job.get("text"),initial=nodes,after_select=input_sent)
            lease.verified(dict(text_confirmed=True))
            return dict(self.observe(lease,target,updated), text_confirmed=True)
        if action=="focus_search":
            if target==READER:
                need(not any(n.get("resource-id")==READER_FIELD for n in nodes), "search_already_focused")
                submit("keycombination","KEYCODE_CTRL_LEFT","KEYCODE_F")
            else:
                tap(*point(rectangle(search_field(nodes,target,False),self.size)))
        elif action=="search":
            need(target!=READER and safe_query(search_field(nodes,target).get("text")), "ordinary_search_only")
            submit("keyevent","KEYCODE_ENTER")
        elif action=="scroll":
            need(any(n.get("package")==target and n.get("scrollable")=="true" for n in nodes), "not_scrollable")
            direction = job.get("direction","down")
            need(direction in ("up","down"), "invalid_direction")
            start,end = (.72,.32) if direction=="down" else (.32,.72)
            submit("swipe",x,int(height*start),x,int(height*end),340)
        elif action=="select":
            index = job.get("item")
            items = navigation(nodes,target,self.size)
            need(target not in (READER,GAME) and type(index) is int and 0<=index<len(items), "navigation_required")
            tap(*point(items[index]["box"],index))
        elif action=="move":
            need(target==GAME, "android_game_required")
            initial = game_progress(nodes)
            board = next((n for n in nodes if n.get("content-desc","").startswith("2048 board")),None)
            need(board, "android_board_unavailable")
            x,y = point(rectangle(board,self.size))
            delta = min(width,height)//5
            directions = dict(up=(0,-delta),down=(0,delta),left=(-delta,0),right=(delta,0))
            need(job.get("direction") in directions, "direction_required")
            initial["options"] = choices(initial["board"])
            if job["direction"] not in initial["options"]:
                return dict(self.observe(lease,target,nodes),status="blocked",code="invalid_move")
            dx,dy = directions[job["direction"]]
            submit("swipe",x,y,x+dx,y+dy,190)
        elif action in ("home","back"):
            submit("keyevent","KEYCODE_"+action.upper())
        else:
            raise LifeError("unsupported_action")
        time.sleep(.3)
        current = package(w)
        if action=="home" and current==home_package(w):
            lease.verified()
            self.invalidate()
            return dict(kind="home")
        need(current==target,"android_focus_changed")
        updated = tree(w)
        if action=="move":
            progress = game_progress(updated)
            lease.verified(verify_move(initial,job["direction"],progress))
        elif action=="focus_search":
            search_field(updated,target)
            lease.verified()
        else:
            need(screen_key(updated)!=self.snapshot, "android_progress_unconfirmed")
            lease.verified(dict(action=action, direction=direction) if action=="scroll" else dict(action=action))
        return self.observe(lease,target,updated)


class AndroidQueue:
    """Keep one autocommit WAL reader only while this device is enabled."""
    def __init__(self, worker):
        self.worker = worker
        self.device = Android(worker)
        self.instance = new_view()
        self.connections = ExitStack()
        self.store = self.reader = self.binding = None
        self.revision = self.version = self.inactive = None
        self.pulse = 0

    def close(self):
        self.store = self.reader = self.binding = None
        self.revision = self.version = self.inactive = None
        self.pulse = 0
        self.device.invalidate()
        self.connections.close()

    def poll(self):
        try:
            self._poll()
        except BaseException:
            self.close()
            raise

    def _poll(self):
        path = self.worker.work.parent / "leisure.sqlite3"
        if not ordinary(path, missing=True):
            self.close()
            return
        info = path.stat()
        binding = (info.st_dev, info.st_ino)
        now = time.monotonic()
        changed = None
        if self.reader is None:
            # A paused device releases all SQLite handles. A new grant may
            # update just the WAL while another worker has the database open.
            try:
                wal = path.with_suffix(path.suffix + "-wal").stat()
                log = (wal.st_mtime_ns, wal.st_size)
            except FileNotFoundError:
                log = None
            changed = (binding, info.st_mtime_ns, log)
            if changed == self.inactive and now < self.pulse:
                return
        if self.store is None or now >= self.pulse or binding != self.binding:
            current = configured()
            need(current.path == path, "owner_changed")
            if self.store is None or binding != self.binding or self.store.actor != current.actor:
                self.close()
                self.store = current
                self.reader = self.connections.enter_context(current.connect())
                need(self.reader is not None, "not_enabled")
                after = path.stat()
                need(binding == (after.st_dev, after.st_ino), "owner_changed")
                self.binding = binding

        # A heartbeat is a short, separate write. Holding no transaction here
        # allows checkpointing and lets the next SELECT see grants/revocations.
        self.store.check_sidecars()
        version = self.reader.execute("PRAGMA data_version").fetchone()[0]
        if version == self.version and now < self.pulse:
            return
        self.version = version
        revision, flags = self.store._config(self.reader)
        if not flags["android"] or flags["paused"]:
            self.close()
            self.inactive, self.pulse = changed, now + 2.5
            return
        if revision != self.revision:
            self.revision = revision
            self.device.invalidate()
        if now >= self.pulse:
            self.store.beat("android", self.instance, "ready")
            self.pulse = now + 2.5
        if self.worker.cmd.exists():
            self.version = None  # Look again as soon as manual work finishes.
            return
        from life_executor import process_one
        if process_one(self.store, "android", self.device.handle, reader=self.reader):
            self.version = None
