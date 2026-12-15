"""Common execution boundary for independent play, the emulator and a lent window."""
import hashlib
import os
import secrets
import time

from life_state import LifeError, need, ordinary, HEX


def alive(pid):
    if type(pid) is not int or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes as c
    library = c.WinDLL("kernel32", use_last_error=True)
    library.OpenProcess.restype = c.c_void_p
    handle = library.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE only
    if handle:
        try:
            return library.WaitForSingleObject(c.c_void_p(handle), 0) == 258
        finally:
            library.CloseHandle(c.c_void_p(handle))
    return False


def budget():
    from budget_runtime import get_snapshot
    try:
        account = get_snapshot()["usage"]["buckets"]["autonomy"]
        need(account["exhausted"] is False, "budget_exhausted", 409)
    except LifeError:
        raise
    except Exception as exc:
        raise LifeError("budget_unavailable", 503) from exc


def frame(data, png, view):
    from androidd import verify_png
    from android_executor import stage_frame
    size = verify_png(png)
    directory = data / "leisure"
    directory.mkdir(exist_ok=True)
    ordinary(directory, directory=True)
    captured_at = time.time()
    path = stage_frame(directory, view, png, captured_at)
    return dict(file=path, view=view, sha256=hashlib.sha256(png).hexdigest(), bytes=len(png),
                width=size[0], height=size[1], captured_at=captured_at)


class Lease:
    """An input is uncertain from the moment it starts until the new state is verified."""
    def __init__(self, store, uid, envelope, *, budget_check=budget, parent_alive=alive):
        self.store, self.uid = store, uid
        self.pid = envelope["caller"]
        self.job = envelope["job"]
        self.budget_check, self.parent_alive = budget_check, parent_alive
        self.started = False
        self.progress = []
        self.summary = {"linked":True} if envelope.get("linked") is True else {}
        self.row = store.check(uid)
        need(self.job["action"] == self.row["operation"], "wrong_operation")
        self.revision = self.row["revision"]

    def check(self):
        self.store.check(self.uid)
        need(self.parent_alive(self.pid), "caller_left", 409)
        self.budget_check()

    def before(self):
        self.check()
        self.started = True

    def verified(self, fact=None):
        if fact:
            self.progress.append(fact)
            self.summary["steps"] = self.progress
        self.started = False
        self.check()

    def bind(self, **values):
        self.summary.update(values)

    def ask(self, target, kind, purpose):
        self.check()
        result = self.store.request(target, kind, purpose, revision=self.revision)
        self.summary.update(target=target.split("#")[0], request=kind)
        return dict(status="blocked", code="needs_" + kind, request=result)

    def run(self, handle):
        try:
            self.check()
            result = handle(self)
            self.check()
            need(not self.started, "unconfirmed_result", 409)
        except Exception as exc:
            code = exc.code if isinstance(exc, LifeError) else "device_error"
            cancelled = code in {"resting", "paused", "operation_cancelled", "control_changed",
                                 "interrupted", "caller_left", "expired", "budget_exhausted"}
            result = dict(status="unknown" if self.started else "cancelled" if cancelled else "unavailable", code=code)
        status = result.get("status", "observed")
        from life_brief import describe
        fact = describe(dict(self.row, status=status, code=result.get("code"), summary=self.summary))
        answer = dict(result, status=status, episode=self.row["episode"], receipt=self.uid,
                      progress=self.progress, fact=fact)
        if not self.store.finish(self.uid, status, result.get("code", ""), self.summary, answer=answer):
            return {"status":"unknown","code":"interrupted"}
        return answer


def require_view(expected, current):
    need(isinstance(expected, str) and HEX.fullmatch(expected) and current is not None and
         secrets.compare_digest(expected, current), "stale_view", 409)


def new_view():
    return secrets.token_hex(16)
