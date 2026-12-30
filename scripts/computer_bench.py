"""Same-origin operator benchmarks, separate from the QQ/agent task journal."""
from contextlib import contextmanager, ExitStack
import math
import re
import secrets
import statistics
import threading
import time

from computer_probes import CASES, probe
from computer_runtime import folder, load, locked, require, save
from life_state import LifeError, need, ordinary, stamp

KEY = "validation.json"
ACTIONS = {"computer_bench", "computer_bench_stop", "computer_bench_share"}
ACTIVE = {"countdown","running","stopping"}
CODES = {"calculator_not_empty","calculator_required","handoff_ended","wrong_window","observe_again",
         "press_unconfirmed_no_retry","result_mismatch","calculator_unavailable","browser_unavailable","window_in_use",
         "computer_stopped","computer_disabled","office_unavailable","office_instance_busy",
         "office_path_mismatch","application_timeout","persona_not_installed","persona_offline",
         "content_changed","computer_busy","application_failed","opensky_unavailable","failed",
         "interrupted","window_unavailable","lab_unavailable"}
LIMIT = 5


def valid_int(n, end, start=0):
    return type(n) is int and start <= n <= end


def options(body):
    tests = body["tests"]
    need(isinstance(tests,list) and 0 < len(tests) <= len(CASES) and
         all(t in CASES for t in tests) and len(set(tests))==len(tests)
         and valid_int(body["rounds"],5,1) and valid_int(body["goal"],60000,100), "invalid_test")
    return [t for t in CASES if t in tests]


def project(run):
    """Strict projection even if a local report has been edited or truncated."""
    need(isinstance(run,dict) and isinstance(run.get("id"),str) and re.fullmatch(r"[a-f0-9]{32}",run["id"]))
    tests = options(run)
    need(run["tests"] == tests and run["status"] in ACTIVE | {"complete","partial","interrupted","stopped"})
    need(valid_int(run["revision"],2**53-1) and all(valid_int(run[k],4102444800000,1577836800000)
           for k in ("at","updated")) and run["updated"]>=run["at"])
    need(run["shared"] in ("none","sending","listed","unknown"))
    schedule = [t for t in tests for _ in range(run["rounds"])]
    raw = run["samples"]
    need(isinstance(raw,list) and len(raw)<=len(schedule))
    samples = []
    for t,s in zip(schedule,raw):
        need(isinstance(s,dict) and s["test"]==t and valid_int(s["ms"],600000)
             and s["code"] in CODES | {"ok"})
        keys = s.get("steps",[])
        need(isinstance(keys,list) and len(keys)==({"calculator":4,"workflow":3}.get(t,0) if s["code"]=="ok" else 0)
             and all(valid_int(ms,600000) for ms in keys))
        samples.append(dict(test=t,ms=s["ms"],code=s["code"],steps=keys))
    if run["status"] in {"complete","partial"}:
        need(len(samples)==len(schedule) and
             (run["status"]=="complete")==all(s["code"]=="ok" for s in samples))
    result = {k:run[k] for k in ("id","status","at","updated","revision","rounds","goal","shared")}
    result.update(tests=tests,samples=samples)
    return result


def read(root):
    if not ordinary(root / KEY, missing=True):
        return []
    runs = load(root / KEY)["runs"]
    need(isinstance(runs,list) and len(runs)<=LIMIT)
    return [project(r) for r in runs]


def inactive(row, revision, now):
    return row["status"] in ACTIVE and (row["revision"]!=revision or now-row["updated"]>120000)


def visible(store, revision):
    root = folder(store)
    runs = read(root) if root.is_dir() else []
    now = stamp()
    for row in runs:
        if inactive(row, revision, now):
            row["status"]="interrupted"
        if row["shared"]=="sending" and now-row["updated"]>16000:
            row["shared"]="unknown"
    return dict(v=1, tests=list(CASES), runs=runs)


def glance(store, revision):
    """Small owner-only status. Never connect to WSL, take a grant or launch a test here."""
    snapshot = {}
    runs = [r for r in visible(store, revision)["runs"] if r["revision"] == revision]
    if runs:
        row = runs[0]
        snapshot["last_validation"] = {
            "started_ms": row["at"], "state": row["status"], "rounds": row["rounds"],
            "probes": row["tests"], "passed": sum(s["code"] == "ok" for s in row["samples"]),
            "attempted": len(row["samples"]), "total": row["rounds"] * len(row["tests"]),
        }
    probe = folder(store) / "persona-probe.json"
    checks = [(r["at"], s["code"] == "ok") for r in runs
              for s in reversed(r["samples"]) if s["test"] == "persona"]
    if ordinary(probe, missing=True):
        data = load(probe)
        if (data.get("revision") == revision and valid_int(data.get("at"),4102444800000,1577836800000)
                and type(data.get("connected")) is bool):
            checks.insert(0, (data["at"], data["connected"]))  # Direct probe wins a timestamp tie.
    if checks:
        at, ok = max(checks, key=lambda item: item[0])
        snapshot["last_persona_test"] = dict(at_ms=at, passed=ok, read_only=True, historical=True)
    return snapshot


def summary(run):
    """No actor, filenames, individual readings, job identifiers or free text."""
    run = project(run)
    need(run["status"] in {"complete","partial"}, "test_not_finished")
    tests = []
    for name in run["tests"]:
        ms = sorted(s["ms"] for s in run["samples"] if s["test"]==name and s["code"]=="ok")
        tests.append(dict(id=name,ok=len(ms),failed=run["rounds"]-len(ms),
                          median=math.floor(statistics.median(ms)+.5) if ms else 0,
                          p95=ms[math.ceil(.95*len(ms))-1] if ms else 0,worst=ms[-1] if ms else 0))
    return dict(v=1,at=run["at"],goal=run["goal"],rounds=run["rounds"],tests=tests)


@contextmanager
def _edit(root):
    # The only contended operation here is the short, atomic journal write.
    # Do not lose a Stop click to the other panel appending a sample.
    with ExitStack() as stack:
        for attempt in range(21):
            try:
                stack.enter_context(locked(root, "bench-edit"))
                break
            except LifeError as err:
                if err.code!="computer_busy" or attempt==20:
                    raise
                time.sleep(.015)
        yield


def _persist(root, runs):
    save(root / KEY, {"runs":[project(r) for r in runs[:LIMIT]]})


def _selected(root, current):
    runs = read(root)
    need(runs and runs[0]["id"]==current, "stale_test",409)
    return runs


def _record(root, current, *, sample=None, finish=None):
    with _edit(root):
        runs = _selected(root,current)
        row = runs[0]
        need(row["status"] in ACTIVE,"stale_test",409)
        if row["status"]=="stopping":
            finish="stopped"
        elif sample:
            row["samples"].append(sample)
        row.update(updated=max(row["at"],stamp()),status=finish or "running")
        _persist(root,runs)
        return row["status"]


def worker(store, run, *, execute=probe, pause=time.sleep):
    root, current, revision = folder(store), run["id"],run["revision"]
    finished, grant = "complete", {}
    started = time.monotonic()

    def check():
        require(store,revision)
        if grant:
            from computer_sky import handoff
            need(handoff(store,revision)["status"] not in {"selecting","lent"}, "handoff_ended",409)
        row = _selected(root,current)[0]
        now=stamp()
        need(row["status"] in {"running","countdown"} and time.monotonic()-started<900
             and not inactive(row,revision,now) and 0 <= now-row["at"] < 900000,
             "computer_stopped",409)
        if row["status"]=="countdown":
            need(now-row["at"] < 12000, "handoff_ended",409)
        elif "workflow" in run["tests"] and now-row["updated"] >= 15000:
            # A cold Office + Python + Office sample can outlast the inactive
            # deadline. Only an active worker can renew it, never a panel read.
            need(_record(root,current)=="running","computer_stopped",409)

    try:
        with locked(root,"bench-worker"):
            if "calculator" in run["tests"]:
                # Only this explicit selection can authorize the fixed, short calculator check.
                for _ in range(30):
                    check()
                    pause(.2)
                check()
                if _record(root,current) != "running":
                    return
            for name in run["tests"]:
                for i in range(run["rounds"]):
                    check()
                    steps,code = [],"ok"
                    start = time.perf_counter()
                    try:
                        if name=="calculator":
                            # Never race a real handoff or an in-flight foreground click.
                            # No other test holds this lock or the ordinary task lock.
                            from computer_sky import handoff
                            with locked(root,"foreground"):
                                need(handoff(store,revision)["status"] not in {"selecting","lent"},
                                     "window_in_use",409)
                                steps=execute(store,name,check,grant,i)
                        else:
                            steps=execute(store,name,check,grant,i)
                        check()
                    except Exception as exc:
                        check()
                        cause=getattr(exc,"code","failed")
                        code=cause if cause in CODES else "failed"
                        finished="partial"
                        steps=[]
                    ms=min(600000, round(1000*(time.perf_counter()-start)))
                    if _record(root,current,sample=dict(test=name,ms=ms,code=code,steps=steps)) != "running":
                        return
                    # No second input after an uncertain press, focus change,
                    # or unexpected display. Do not infer later samples.
                    if name=="calculator" and code!="ok":
                        finished="interrupted"
                        return
                grant.clear()
    except Exception as exc:
        finished="stopped" if getattr(exc,"code","") in {"computer_stopped","computer_disabled"} else "interrupted"
    finally:
        try:
            _record(root,current,finish=finished)
        except (OSError,LifeError,ValueError,KeyError):
            pass  # A newer run owns the file, or the stale timer will close this one.


def control(store, body, *, background=True):
    action, rev = body["action"], body.get("revision")
    need(isinstance(action,str) and action in ACTIONS and valid_int(rev,2**53-1) and isinstance(body.get("previous"),str))
    wanted = {"action","revision","previous"}
    need(set(body)==(wanted | {"tests","rounds","goal"} if action=="computer_bench" else wanted))
    root = folder(store)
    require(store,rev)
    current = body["previous"]
    with _edit(root):
        require(store,rev)
        runs = read(root)
        prior = runs[0] if runs else None
        now = stamp()
        need(current==(prior["id"] if prior else ""), "stale_test",409)
        if action=="computer_bench_stop":
            need(prior and prior["status"] in ACTIVE,"stale_test",409)
            prior["status"]="stopping"
            _persist(root,runs)
            return
        if prior:
            if inactive(prior,rev,now):
                prior["status"]="interrupted"
            if prior["shared"]=="sending" and now-prior["updated"]>16000:
                prior["shared"]="unknown"
            need(prior["status"] not in ACTIVE and prior["shared"]!="sending","computer_busy",409)
        if action=="computer_bench_share":
            need(prior and prior["revision"]==rev and prior["shared"] in ("none","unknown"),"stale_test",409)
            payload = summary(prior)
            prior.update(shared="sending",updated=now)
            _persist(root,runs)
        else:
            tests = options(body)
            from computer_sky import handoff
            need(handoff(store,rev)["status"] not in {"selecting","lent"},"window_in_use",409)
            # A short nonblocking check. The tests never queue ordinary QQ tasks behind Office.
            with locked(root,"task"),locked(root,"bench-worker"):
                row = dict(id=secrets.token_hex(16),at=now,updated=now,revision=rev,tests=tests,
                           goal=body["goal"],rounds=body["rounds"],shared="none",samples=[],
                           status="countdown" if "calculator" in tests else "running")
                _persist(root,[row,*runs])
    if action=="computer_bench_share":
        from persona_bridge import exchange
        shared = "unknown"
        try:
            require(store,rev)
            if exchange(payload) is True:
                shared="listed"
        finally:
            with _edit(root):
                runs=_selected(root,current)
                runs[0].update(shared=shared,updated=stamp())
                _persist(root,runs)
        return
    if not background:
        worker(store,row)
    else:
        try:
            threading.Thread(target=worker,args=(store,row),name="computer-check",daemon=True).start()
        except RuntimeError:
            _record(root,row["id"],finish="interrupted")
            raise
