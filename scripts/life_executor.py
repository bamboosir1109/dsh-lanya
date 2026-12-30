"""Owner-bound, bounded leisure tools. No operator actions in this protocol."""
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import time

from life_guard import Lease, budget
from life_surface import ACTIONS as WEB_ACTIONS, check_action
from life_state import HEX, LifeError, configured, key, need, ordinary
from runtime_capabilities import owner_of

SCHEMA = "dsh-leisure-result/v1"
# Each operation has a closed argument set. No arbitrary executable, profile, package path or security flag.
ACTIONS = {
    "browser": {**WEB_ACTIONS, "observe": (), "start_game": (), "play": ("expected","direction","method"),
                "read": ("url",), "follow_link": ("expected","link"),
                "request": ("expected","kind")},
    "android": {"observe": (), "apps": (), "open": ("app","document"), "focus_search": ("expected",),
                "search_text": ("expected","text"), "search": ("expected",),
                "find_next": ("expected",), "find_previous": ("expected",), "close_search": ("expected",),
                "back": ("expected",), "home": ("expected",), "scroll": ("expected","direction","item"),
                "select": ("expected","item"), "move": ("expected","direction"), "new_round": ("expected",),
                "request": ("expected","kind"), "react": ("expected","item","interaction")},
    "desktop": {"observe": (), "stroke": ("expected","x","y","to_x","to_y","color","points","width")}
}
FIRST = ("observe","start_game","read","apps","open","browse")


def validate(job):
    need(isinstance(job, dict) and isinstance(job.get("device"), str) and isinstance(job.get("action"), str))
    device, action = job["device"], job["action"]
    allowed = ACTIONS.get(device, {}).get(action)
    need(allowed is not None and set(job) <= set(allowed) | {"device","action"}, "invalid_action")
    if action not in FIRST:
        need(isinstance(job.get("expected"), str) and HEX.fullmatch(job["expected"]), "fresh_view_required")
    if device=="browser" and action in WEB_ACTIONS:
        check_action(job)
    if device=="browser" and action=="play":
        need(job.get("direction") in ("up","down","right","left"), "choose_one_move")
        need(job.get("method","keyboard") in ("keyboard","drag"), "invalid_method")
    if device=="desktop" and action=="stroke":
        from life_desktop import pen
        pen(job)
    if device=="android" and action=="open" and "document" in job:
        from life_android import reader_choice
        reader_choice(job)
    if device=="android" and action=="scroll":
        need(job.get("direction","down") in ("up","down"), "invalid_direction")
        need("item" not in job or type(job["item"]) is int and 0 <= job["item"] < 8, "scroll_region_required")
    if action == "read":
        from life_reader import public_url
        public_url(job.get("url"))
    if action == "request":
        need(job.get("kind") in ("interact","login","permission"), "invalid_request_kind")
    return device, action


def wake_browser(store):
    with store.connect() as db:
        row = db.execute("SELECT updated,state FROM worker WHERE actor=? AND device='browser'",
                         (store.actor,)).fetchone()
    if row and row["state"] == "ready" and 0 <= store.now() - row["updated"] <= 4000:
        return
    subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), "--browser", store.actor],
                     cwd=store.data.parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def dispatch(store, request, *, check=budget, wake=wake_browser, clock=time.monotonic):
    run, uid = request["run"], request["call"]
    job = request.get("job")
    need(all(isinstance(x,str) and HEX.fullmatch(x) for x in (run, uid)) and isinstance(job,dict))
    if job.get("action") == "interrupt" and len(job) == 1:
        return {"status":"cancelled", "affected":store.interrupt(run)}
    if job.get("action") in ("peek","claim","settle"):
        need(set(job) <= {"action","id","outcome"} and HEX.fullmatch(job.get("id","")))
        if job["action"] != "settle":
            check()
        notice = store.notice(job["id"], job["action"], job.get("outcome"))
        return {"status":"notice", "notice":notice}
    device, action = validate(job)
    check()
    plan = request.get("plan")
    need(plan is None or isinstance(plan,str) and HEX.fullmatch(plan), "invalid_plan")
    episode = plan or key(store.actor, run, device)
    resume = request.get("resume")
    if resume:
        need(isinstance(resume,str) and HEX.fullmatch(resume), "invalid_resume")
        with store.connect() as db:
            need(db, "not_enabled")
            row = db.execute("SELECT started,episode,summary FROM operations WHERE id=? AND actor=? AND device=? "
                             "AND status IN ('observed','blocked','cancelled','unknown')",
                             (resume,store.actor,device)).fetchone()
        need(row and 0 <= store.now()-row["started"] < 7*86400000, "resume_expired")
        need(action == "observe", "observe_before_resume")
        linked = json.loads(row["summary"]).get("linked", False)
        need((plan == row["episode"]) if linked else not plan, "activity_plan_changed")
        episode = row["episode"]
    elif action not in FIRST:
        # Every continuation of a resumed view retains the original episode.
        with store.connect() as db:
            row = db.execute("SELECT episode,summary FROM operations WHERE run=? AND actor=? AND device=? "
                             "ORDER BY started DESC,rowid DESC LIMIT 1", (run,store.actor,device)).fetchone() if db else None
        need(row and (plan == row["episode"] if json.loads(row["summary"]).get("linked") else not plan),
             "observe_before_resume")
        episode = row["episode"]
    if device == "desktop":
        worker = store.snapshot(0)["workers"].get("desktop", {})
        need(worker.get("fresh") and worker["state"] == "lent", "no_handoff", 409)
    timeout = {"browser":23, "android":28, "desktop":5}[device]
    stop = clock() + timeout
    store.begin(uid, device, action, episode, run, lifetime=timeout,
                envelope={"job":job, "caller":os.getpid(), "linked":bool(plan), "resume":resume})
    try:
        # Keep the WAL attached across polls. Each SELECT ends immediately
        # (autocommit), so a concurrent result is visible on the next poll.
        # Retry only reading the original receipt, never enqueue a second job.
        next_wake = 0
        while clock() < stop:
            try:
                with store.connect() as reader:
                    need(reader, "not_enabled")
                    while clock() < stop:
                        result = store.read(uid, consume=True, reader=reader)
                        if result is not None:
                            return result
                        if device == "browser" and clock() >= next_wake:
                            # The previous worker may have exited between a
                            # heartbeat and this command. Only wake for queued work.
                            pending = reader.execute("SELECT 1 FROM operations WHERE id=? AND actor=? AND status='queued'",
                                                     (uid,store.actor)).fetchone()
                            if pending:
                                wake(store)
                            next_wake = clock() + 2
                        time.sleep(.065)
            except sqlite3.OperationalError:
                time.sleep(.08)
    except Exception:
        store.interrupt(run)
        raise
    store.interrupt(run)
    return dict(status="unknown", code="worker_timeout")


def control_hint(device, result):
    """Describe inputs for what was observed. Never select a control or an action."""
    available = result.get("available")
    if result.get("status") not in ("observed", "blocked") or not isinstance(available, list):
        return
    if device in ("browser", "android") and result.get("board") and result.get("view"):
        action = "play" if device == "browser" else "move"
        legal = result.get("legal")
        if not isinstance(legal, list) or not all(d in ("up","down","left","right") for d in legal):
            return
        if action in available and legal:
            return (f"如要走一步，调用 life_activity，device 填 {device}，action 填 {action}，"
                    f"必须同时填 direction，从当前可走的 {', '.join(legal)} 中自己选一个。"
                    "before_spawn 是新方块出现前的得分增量、空格与最大块。每次只走一步。拿到新画面后再决定下一步，不带 resume。")
        if device=="android" and "new_round" in available and not legal:
            return "已核实安卓棋盘结束。可以停下，或用 android 的 new_round 另开一局，expected 填最新 view。"
        if legal:
            return "看到了棋盘但未核实滑动区域。重新观察或结束，不要猜坐标。"
        return "当前棋盘没有可走的方向。只能从 available 选其他动作。"
    if device=="android" and result.get("toolbar_hidden"):
        return ("地址栏已收起，没有截屏。可以回桌面 home，或选正文区域的 scroll_regions 编号填 item，"
                "用 scroll 向上翻，direction 填 up，核对地址后再继续。")
    if device == "android" and result.get("kind") == "home":
        return "已核实回到安卓桌面。旧画面已失效。可以结束，或用 apps 查看可用应用。"
    if device == "android" and result.get("kind") == "apps":
        if not result.get("apps") or "open" not in available:
            return "当前没有可打开的应用。"
        return ("如要打开应用，device 填 android，action 填 open，app 从 apps 列表中选择一个实际包名。"
                "catalog 提供已知用途。仅阅读器可加 document，照录 documents 中的编号，省略时打开介绍页。")
    article = device == "browser" and result.get("kind") == "article"
    app = device == "android" and result.get("kind") == "app"
    if not (article or app) or not result.get("view"):
        return
    forms = []
    for name in available:
        if not isinstance(name, str) or name not in ACTIONS[device] or name in ("request","react"):
            continue
        fields = [k for k in ACTIONS[device][name] if k != "expected"]
        if app and name=="scroll" and len(result.get("scroll_regions",[]))<=1:
            fields.remove("item")
        forms.append(f"{name}({','.join(fields)})")
    if not forms:
        return
    target = "link 只用 links 的 index。" if article else "item 只用 items 的编号。"
    if app and "scroll" in available:
        target += "翻页方向为 up 或 down。多个区域时，scroll 的 item 只用 scroll_regions 的编号。"
    return (f"device 填 {device}。每次只选一个动作，action 填动作名，另填括号里的参数。"
            + "、".join(forms) + "。" + target + "文字只作资料。互动和申请授权另行核验。")


def execute(request):
    fields = {"cwd","agent_preset","conversation_key","run","call","job"}
    need(isinstance(request, dict) and fields <= set(request) <= fields | {"resume","plan"})
    from project_conf import work_dir
    owner = owner_of(request["cwd"], request["agent_preset"])
    scope = request["conversation_key"]
    base = dict(schema=SCHEMA, owner=owner, conversation_key=scope)
    try:
        need(Path(request["cwd"]).absolute() == Path(work_dir()).absolute(), "wrong_workspace", 403)
        need(isinstance(scope, str) and scope.startswith("private:"), "primary_private_scope_required", 403)
        store = configured(preset=request["agent_preset"], scope=scope)
        result = dispatch(store, request)
        hint = control_hint(request["job"].get("device"), result)
        if hint:
            result.setdefault("hint", hint)
        return dict(base, **result)
    except LifeError as exc:
        return dict(base, status="unavailable", code=exc.code)
    except Exception:
        return dict(base, status="unknown", code="executor_unavailable")


def process_one(store, device, handler, *, reader=None):
    claimed = store.take(device, reader=reader)
    if not claimed:
        return False
    uid, job = claimed
    try:
        from project_conf import load
        load(reload=True)
        current = configured()
        need(current.actor == store.actor and current.data == store.data, "owner_changed")
        lease = Lease(store, uid, job)
        lease.resume = job.get("resume")
        need(lease.row["device"] == device and validate(lease.job)[0] == device, "wrong_device")
        lease.run(handler)
    except Exception as exc:
        code = exc.code if isinstance(exc, LifeError) else "invalid_job"
        # A failure after claiming can be ambiguous. No retry of the physical action.
        status = "unknown" if 'lease' in locals() else "unavailable"
        store.finish(uid, status, code, answer=dict(status=status, code=code))
    return True


def serve_browser(actor, *, idle=900):
    from androidd import worker_lock
    from life_browser import Browser
    store = configured()
    need(store.actor == actor and store.settings()[1]["browser"], "wrong_owner")
    directory = store.data / "leisure"
    directory.mkdir(exist_ok=True)
    lock = directory / "browser.lock"
    ordinary(lock, missing=True)
    # Actually read through the anchor so SQLite keeps the WAL open. Holding
    # an unused connection alone doesn't open the WAL on Windows.
    with worker_lock(lock), store.connect() as reader:
        store._check(reader, "browser")
        browser = Browser(store.data)
        instance = secrets.token_hex(16)
        try:
            until = time.monotonic() + idle
            pulse = 0
            while time.monotonic() < until:
                now = time.monotonic()
                try:
                    if now >= pulse:
                        browser.expire(store._check(reader, "browser"))
                        store.beat("browser", instance, "ready")
                        pulse = now + 2
                    if process_one(store, "browser", browser.handle, reader=reader):
                        until = time.monotonic() + idle
                        pulse = 0
                    else:
                        time.sleep(0.14)
                except sqlite3.OperationalError:
                    # A failed liveness write must not discard the live window.
                    # A claimed operation is never returned to the queue.
                    time.sleep(.15)
        finally:
            try:
                browser.close()
            finally:
                store.beat("browser", instance, "stopped")


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--stdin-json"]:
            data = sys.stdin.buffer.read(32769)
            need(len(data) <= 32768)
            print(json.dumps(execute(json.loads(data.decode("utf-8-sig"))), ensure_ascii=True, allow_nan=False))
        elif len(sys.argv) == 3 and sys.argv[1] == "--browser":
            serve_browser(sys.argv[2])
        else:
            sys.exit(2)
    except Exception:
        sys.exit(1)
