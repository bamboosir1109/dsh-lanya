"""Same-origin operator surface. Read-only refresh never starts an agent, app or window."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from urllib.parse import urlsplit

from life_state import LifeError, configured, need, ordinary
from panel_read_cache import ReadCache

_SECRET = secrets.token_bytes(32)
_TIMINGS = ReadCache(ttl=10, entries=2, max_bytes=32768, max_wait=2)


def token(origin, actor, slot=None):
    slot = int(time.time()//1800) if slot is None else slot
    return hmac.new(_SECRET, f"{origin}\n{actor}\n{slot}".encode(), hashlib.sha256).hexdigest()


def validate(headers, port, client, *, write=False):
    host = headers.get("Host","")
    origin = "http://"+host
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}",f"[::1]:{port}"}
    need(host in allowed and client in ("::1","127.0.0.1"), "local_panel_only",403)
    referer = urlsplit(headers.get("Referer",""))
    need(referer.scheme=="http" and referer.netloc==host and referer.path in ("/","/lanya-panel.html")
         and headers.get("Sec-Fetch-Site")=="same-origin" and headers.get("Sec-Fetch-Dest")=="empty"
         and headers.get("X-Lanya-Panel")=="operator" and
         headers.get("Origin",None if write else origin)==origin,"operator_panel_required",403)
    if write:
        need(headers.get("Content-Type","").split(";")[0].strip().lower()=="application/json","invalid_body")
    return origin


def open_window(store, body):
    revision,flags=store.settings()
    from life_state import resting
    need(not resting(store.now()), "resting",409)
    need(set(body)=={"action","revision"} and type(body["revision"]) is int and revision==body["revision"],
         "stale_revision",409)
    need(flags["desktop"] and not flags["paused"],"not_enabled",409)
    need(os.name=="nt","desktop_not_available",503)
    pad=Path(__file__).with_name("life_desktop.py")
    ordinary(pad)
    from android_panel import worker_running
    path=store.data/"leisure-window.lock"
    if path.exists():
        ordinary(path)
        need(not worker_running(path),"window_already_open",409)
    subprocess.Popen([sys.executable,"-B",str(pad),"--operator-pad"], cwd=store.data.parent,
                     creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0), close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def operate(handler, *, write=False, factory=None):
    origin=validate(handler.headers, handler.server.server_port, handler.client_address[0], write=write)
    store=(factory or configured)()
    if write:
        proof=handler.headers.get("X-Lanya-Proof","")
        now=int(time.time()//1800)
        need(proof.isascii() and any(hmac.compare_digest(proof,token(origin,store.actor,slot))
                                    for slot in (now,now-1)), "refresh_required",403)
        body=handler._settings_body()
        if str(body.get("action","")).startswith("computer_persona_"):
            from persona_bridge import control
            return dict(ok=True, persona=control(store, body), proof=token(origin,store.actor))
        if str(body.get("action","")).startswith("computer_"):
            if body["action"].startswith("computer_bench"):
                from computer_bench import control
            else:
                from computer_tasks import control
            control(store, body)
        elif body.get("action")=="open_pad":
            open_window(store, body)
        else:
            store.manage(body)
    from life_brief import describe, device_brief
    data=store.snapshot(devices=True)
    data["devices"]=device_brief(data)
    data.pop("by_device",None)
    data["persona_link"] = 1 if Path(__file__).with_name("persona_bridge.py").is_file() else 0
    from life_board import valid_board
    for row in data["activity"]:
        row["description"]=describe(row)
        # No save tokens, account bindings or raw tool output in the UI.
        summary = row.pop("summary")
        cells = summary.get("board")
        if (row["status"] == "observed" and row["device"] in ("browser","android")
                and valid_board(cells) and any(cells)
                and all(type(summary.get(k)) is int and 0 <= summary[k] < 2**53 for k in ("score","moves"))):
            row["puzzle"] = dict(cells=cells, moves=summary["moves"], score=summary["score"])
    data["installed"]={name:Path(__file__).with_name("life_"+name+".py").is_file()
                       for name in ("browser","android","desktop")}
    # Keep the existing exploration panel usable if an optional component is absent or damaged.
    try:
        from computer_tasks import active_state
        data["computer"]=active_state(store)
    except Exception:
        data["computer"]={"status":"unavailable"}
    try:
        from computer_bench import visible
        data["checks"]=visible(store,data["computer"]["revision"])
    except Exception:
        data["checks"]=None
    return dict(ok=True, leisure=data, proof=token(origin,store.actor))


def reply_times(handler, path):
    """A bounded local projection. No conversation keys, permissions or message bodies."""
    validate(handler.headers, handler.server.server_port, handler.client_address[0])
    from interaction_health import read_log, summarize
    ordinary(path.parent, directory=True)
    try:
        raw = read_log(path)
    except FileNotFoundError:
        raw = b""
    now = int(time.time()*1000)

    def project():
        since = now - 86_400_000
        report = summarize(raw, now, since_ms=since)
        return dict(ok=True, since_ms=since, until_ms=now,
                    partial=report['status'] != 'ok' or report['capacity_limited'],
                    channels=report['channels'])

    return _TIMINGS.get((path, hashlib.sha256(raw).digest(), now//10000), project)


def serve(handler, *, write=False, timing_path=None):
    try:
        result=reply_times(handler, timing_path) if timing_path is not None else operate(handler,write=write)
        status=200
    except LifeError as exc:
        status=exc.http_status
        result=dict(ok=False,code=exc.code)
    except (ValueError,TypeError):
        status,result=400,dict(ok=False,code="invalid_request")
    except Exception:
        status,result=503,dict(ok=False,code="unavailable")
    body=json.dumps(result,ensure_ascii=False,allow_nan=False).encode("utf8")
    handler.send_response(status)
    for name,value in (("Content-Type","application/json; charset=utf-8"), ("Content-Length",str(len(body))),
                       ("Cache-Control","no-store"),("Cross-Origin-Resource-Policy","same-origin"),
                       ("X-Content-Type-Options","nosniff")):
        handler.send_header(name,value)
    handler.end_headers()
    handler.wfile.write(body)
