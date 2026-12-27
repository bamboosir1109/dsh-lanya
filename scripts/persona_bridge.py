"""Explicit Windows operator to a local, read-only Persona runtime.

Only the fixed WSL distribution receives a summary on stdin. There is no URL,
file, shell command, session credential or machine selector in the panel API.
"""
import hashlib
import json
import statistics
import sys
import os
from pathlib import Path
import subprocess

from life_state import LifeError, need, ordinary, stamp

DISTRO = "Lanya-Persona"
VIEWER = "/opt/lanya/scripts/persona_runtime.mjs"


def _env():
    return {k:v for k,v in os.environ.items() if k.lower() in {
        "systemroot","windir","userprofile","localappdata","temp","tmp","appdata"}}


def _call(command, summary=None, *, runner=subprocess.run):
    need(command in ("status", "publish", "inspect", "work"), "invalid_action")
    sending = command in ("publish", "work")
    error = "publication_unknown" if sending else "persona_offline"
    need(os.name == "nt", "persona_not_installed")
    wsl = Path(os.environ["SystemRoot"]) / "System32" / "wsl.exe"
    need(wsl.is_absolute() and wsl.is_file(), "persona_not_installed")
    body = json.dumps(summary, separators=(",", ":"), allow_nan=False).encode("ascii") if sending else b""
    need(len(body) <= 4096, "invalid_summary")
    args = [str(wsl), "--distribution", DISTRO, "--user", "lanya", "--cd", "/", "--exec",
            "/usr/local/bin/node", VIEWER, command]
    try:
        completed = runner(args, input=body, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           shell=False, creationflags=subprocess.CREATE_NO_WINDOW, timeout=8,
                           env=_env())
        need(completed.returncode == 0 and len(completed.stdout) <= 256, error)
        ack = json.loads(completed.stdout)
        need(type(ack) is dict and ack.get("online") is True, error)
        if command in ("inspect", "work"):
            at = ack.get("activity")
            need(set(ack) == {"online", "activity"} and type(at) is int and
                 (at == 0 or 1577836800000 <= at <= 4102444800000), error)
            if command == "work":
                need(at == (summary["activity"] or {"at":0})["at"], error)
            return at
        expected = {"online": True}
        if sending:
            expected.update(listed=True, at=summary["at"])
        need(ack == expected and ack.get("online") is True and
             (not sending or ack.get("listed") is True and type(ack.get("at")) is int), error)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise LifeError(error) from exc
    return True


def exchange(summary=None, *, runner=subprocess.run):
    return _call("publish" if summary is not None else "status", summary, runner=runner)


def counts(rows):
    """Project the last step of each job, without exporting the step or its identity."""
    stats = dict(active=0, done=0, failed=0, other=0)
    times = []
    for row in rows[:8]:
        state = row["status"]
        key = ("active" if state == "running" else "done" if state in ("done", "accepted")
               else "failed" if state in ("error", "interrupted", "failed") else "other")
        stats[key] += 1
        ms = row.get("elapsed_ms")
        if type(ms) is int and 0 <= ms < 86400000:
            times.append(ms)
    return dict(**stats, timed=len(times), median=int(statistics.median(times) + .5) if times else 0,
                worst=max(times, default=0))


def start():
    need(os.name == "nt", "persona_not_installed")
    helper = Path(__file__).with_name("persona_service.py")
    ordinary(helper)
    try:
        child = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", helper, "start"],
                               shell=False, env=_env(), creationflags=subprocess.CREATE_NO_WINDOW,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=165)
        need(child.returncode == 0, "persona_start_failed")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LifeError("persona_start_failed") from exc


def control(store, body):
    """Separate operator channel. A GET, model, or session item can never start a service."""
    from computer_runtime import folder, load, locked, require, save, state
    from computer_tasks import active_state

    action, revision = body.get("action"), body.get("revision")
    need(action in ("computer_persona_probe", "computer_persona_start",
                    "computer_persona_share", "computer_persona_remove"), "invalid_action")
    edit = action in ("computer_persona_share", "computer_persona_remove")
    expected = {"action", "revision"}
    if edit:
        expected.add("previous")
        need(type(body.get("previous")) is int, "invalid_action")
    if action == "computer_persona_share":
        expected.add("preview")
    need(set(body) == expected and type(revision) is int, "invalid_action")
    need(revision == state(store)["revision"], "stale_revision", 409)
    if action == "computer_persona_start":
        require(store, revision)
        start()
    root = folder(store)
    ordinary(root, directory=True)
    with locked(root, "persona-share"):
        # Persist only timestamps locally. The actual work snapshot lives in
        # memory on the node. A lost acknowledgement must still allow removal.
        record = root / "persona-share.json"
        prior = load(record)["times"] if ordinary(record, missing=True) else []
        need(isinstance(prior, list) and len(prior) <= 2 and all(type(t) is int for t in prior),
             "persona_record_invalid")
        connection = root / "persona-probe.json"
        try:
            at = _call("inspect")
        except LifeError:
            save(connection, {"at":stamp(), "connected":False, "revision":revision})
            raise
        save(connection, {"at":stamp(), "connected":True, "revision":revision})
        mine = not at or at in prior
        stats = counts(active_state(store)["recent"])
        preview = hashlib.sha256(json.dumps(stats, sort_keys=True).encode()).hexdigest()
        if edit:
            need(mine and body["previous"] == at and state(store)["revision"] == revision,
                 "persona_changed", 409)
            snapshot = None
            if action == "computer_persona_share":
                need(stats["done"] + stats["active"] + stats["failed"] + stats["other"] > 0 and
                     body["preview"] == preview, "persona_changed", 409)
                require(store, revision)
                now = stamp()
                need(now > at, "persona_changed", 409)
                snapshot = dict(v=1, at=now, **stats)
                save(record, {"times":[at, now]})
                require(store, revision)
            else:
                need(at != 0, "persona_changed", 409)
            at = _call("work", {"previous": at, "activity": snapshot})
            save(record, {"times":[at] if at else []})
            mine = True
        return dict(online=True, stats=stats, preview=preview, available=mine, previous=at if mine else 0)
