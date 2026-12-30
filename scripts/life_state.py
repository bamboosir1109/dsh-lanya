"""Private, owner-scoped controls and receipts for interactive leisure.

Only the local operator path changes settings or grants.  A notification is
never a grant and an interrupted action is never automatically replayed.
"""
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time
from urllib.parse import urlsplit

BEIJING = timezone(timedelta(hours=8))
FEATURES = ("browser", "android", "desktop")
SOCIAL = ("like", "follow")
KINDS = ("login", "interact", "permission")
DEFAULTS = dict(browser=False, android=False, desktop=False, paused=False)
HEX = re.compile(r"[a-f0-9]{32}")
PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+")
TARGET = re.compile(r"(?:android:[a-zA-Z0-9_.]+|web:[a-z0-9.-]+|desktop:[a-z0-9_.-]+)(?:#[a-f0-9]{32})?")
DEVICES = {"android": "android", "web": "browser", "desktop": "desktop"}
CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
# SQLite stores rowid as the final ascending key. A reverse scan gives
# started DESC, rowid DESC together, even for steps in the same millisecond.
DEVICE_INDEX = "CREATE INDEX IF NOT EXISTS recent_device_actions ON operations(actor,device,started ASC);"
SCHEMA = """
CREATE TABLE IF NOT EXISTS controls(
 actor TEXT PRIMARY KEY, revision INTEGER NOT NULL, flags TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS requests(
 id TEXT PRIMARY KEY, actor TEXT NOT NULL, target TEXT NOT NULL, kind TEXT NOT NULL,
 purpose TEXT NOT NULL, status TEXT NOT NULL, notice TEXT NOT NULL, updated INTEGER NOT NULL,
 UNIQUE(actor,target,kind));
CREATE TABLE IF NOT EXISTS permits(
 actor TEXT, target TEXT, grants TEXT NOT NULL, updated INTEGER NOT NULL, PRIMARY KEY(actor,target));
CREATE TABLE IF NOT EXISTS operations(
 id TEXT PRIMARY KEY, actor TEXT NOT NULL, device TEXT NOT NULL, operation TEXT NOT NULL,
 revision INTEGER NOT NULL, started INTEGER NOT NULL, expires INTEGER NOT NULL,
 status TEXT NOT NULL, code TEXT NOT NULL, summary TEXT NOT NULL, finished INTEGER,
 episode TEXT NOT NULL, run TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS recent_actions ON operations(actor,started DESC);
CREATE TABLE IF NOT EXISTS worker(
 actor TEXT, device TEXT, instance TEXT, updated INTEGER, state TEXT, PRIMARY KEY(actor,device));
CREATE TABLE IF NOT EXISTS mail(
 id TEXT PRIMARY KEY, actor TEXT, device TEXT, command TEXT, result TEXT, expires INTEGER);
CREATE TABLE IF NOT EXISTS interactions(
 actor TEXT, target TEXT, action TEXT, item TEXT, operation TEXT, status TEXT, created INTEGER,
 PRIMARY KEY(actor,target,action,item));
""" + DEVICE_INDEX


# The same UPDATE that revokes a queued job records that no worker claimed it.
# A running command, even a very brief one, cannot gain that assurance.
STOP_ACTIVE = """UPDATE operations SET
 status=CASE WHEN status='queued' THEN 'cancelled' ELSE 'unknown' END,
 summary=CASE WHEN status='queued' AND device='browser' THEN '{"unclaimed":true}' ELSE summary END,
 code=?,finished=? WHERE actor=? AND status IN ('queued','running')"""


def skip_browser_receipt(row):
    """Use the same checkpoint rules for the model's history and the browser worker."""
    if row["status"] == "unavailable" and row["operation"] == "observe":
        return True
    if row["status"] != "cancelled":
        return False
    info = row["summary"]
    if isinstance(info, str):
        info = json.loads(info)
    return isinstance(info, dict) and len(info) == 1 and info.get("unclaimed") is True


class LifeError(Exception):
    def __init__(self, code, http_status=409):
        self.code = code
        self.http_status = http_status
        super().__init__(code)


def need(ok, code="invalid_request", http=400):
    if not ok:
        raise LifeError(code, http)


def ordinary(path, *, directory=False, missing=False):
    path = Path(path)
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            if missing and part == path:
                return False
            raise
        if getattr(info, "st_file_attributes", 0) & 0x400 or stat.S_ISLNK(info.st_mode):
            raise LifeError("unsafe_storage", 503)
        if part != path or directory:
            need(stat.S_ISDIR(info.st_mode), "invalid_directory", 503)
        else:
            need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "invalid_file", 503)
    return True


def stamp():
    return int(time.time() * 1000)


def resting(now):
    return datetime.fromtimestamp(now / 1000, BEIJING).hour < 8


def key(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()[:32]


def safe_label(value, length=72):
    """A short display label, never a URL, credentials, raw IDs or paths."""
    if not isinstance(value, str):
        return ""
    value = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]+", " ", value)
    value = re.sub(r"(?i)https?://\S+|[a-z]:[\\/]\S+|\b\S+@\S+|\d{5,}|[a-z0-9_-]{28,}", "…", value)
    if re.search(r"(?i)验证码|口令|密[码钥]|登录码|password|cookie|secret|token|api[_ -]?key|bearer", value):
        return ""
    return " ".join(value.split())[:length]


def site(url):
    need(isinstance(url, str) and len(url) <= 2048 and not re.search(r"[\x00-\x20\\\x7f]", url), "invalid_url")
    try:
        parsed = urlsplit(url)
        need(parsed.scheme == "https" and parsed.hostname and parsed.username is None and
             parsed.password is None and parsed.port in (None, 443), "public_https_only")
        host = parsed.hostname.rstrip(".").encode("idna").decode().lower()
    except ValueError as exc:
        raise LifeError("invalid_url", 400) from exc
    need(1 < len(host) < 254 and "." in host and all(re.fullmatch(
        r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", s) for s in host.split(".")), "invalid_host")
    return "web:" + host


def configured(data=None, workspace=None, preset=None, scope=None):
    from project_conf import data_dir, work_dir, get
    from runtime_capabilities import owner_of
    workspace = Path(work_dir() if workspace is None else workspace).absolute()
    data = Path(data_dir() if data is None else data).absolute()
    need(data.parent == workspace, "invalid_workspace")
    ordinary(data, directory=True)
    identity = data / "lanya-config.json"
    ordinary(identity)
    need(identity.stat().st_size <= 1048576, "identity_unavailable", 503)
    primary = json.loads(identity.read_text("utf-8-sig")).get("adminQQ")
    if isinstance(primary, list):
        primary = primary[0] if primary else ""
    need(type(primary) in (str, int) and re.fullmatch("[1-9][0-9]{0,18}", str(primary)), "primary_unavailable", 403)
    need(scope is None or scope == "private:" + str(primary), "primary_private_scope_required", 403)
    expected = get("decisions.agentPreset", "")
    need(preset is None or preset == expected, "preset_mismatch", 403)
    owner = owner_of(str(workspace), expected)
    return Store(data, key(owner["workspace_key"], owner["agent_key"], str(primary)))


def _read_or_prepare(operation, *args):
    """Only retry a read or a connection setup, never a mutation or commit."""
    for attempt in range(3):
        try:
            return operation(*args)
        except sqlite3.OperationalError as exc:
            # Extended codes (e.g. BUSY_RECOVERY) share the low byte. Python
            # 3.10 only exposes the standard message, not the numeric code.
            code = getattr(exc, "sqlite_errorcode", None)
            transient = (code & 255) in (5, 6) if code is not None else str(exc) in (
                "database is locked", "database table is locked")
            if not transient or attempt == 2:
                raise
            time.sleep(0.02 * (attempt + 1))


def _prepare_writer(db, ephemeral):
    # Reaching the first PRAGMA can itself need recovery of a closing WAL.
    # Only liveness signals and consumed-mail cleanup use relaxed durability.
    db.execute("PRAGMA synchronous=" + ("NORMAL" if ephemeral else "FULL"))
    db.execute("BEGIN IMMEDIATE")


class Store:
    def __init__(self, data, actor, *, now=stamp):
        self.data = Path(data).absolute()
        self.path = self.data / "leisure.sqlite3"
        self.actor, self.now = actor, now
        need(HEX.fullmatch(actor), "invalid_owner")

    def check_sidecars(self):
        for suffix in ("-journal", "-shm", "-wal"):
            if os.path.lexists(str(self.path) + suffix):
                ordinary(str(self.path) + suffix, missing=True)

    @contextmanager
    def connect(self, write=False, create=False, *, ephemeral=False, snapshot=False, read_timeout=0.45):
        exists = ordinary(self.path, missing=True)
        if not exists and not create:
            if write:
                raise LifeError("not_enabled")
            yield None
            return
        self.check_sidecars()
        mode = "rwc" if create else "rw" if write else "ro"
        timeout = 1.8 if create else 0.55 if write else read_timeout
        db = sqlite3.connect(self.path.as_uri() + "?mode=" + mode, timeout=timeout, uri=True, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            if create and db.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
                need(db.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() == "wal", "storage_unavailable", 503)
            if create:
                db.execute("PRAGMA synchronous=FULL")
                db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
                db.execute("INSERT OR IGNORE INTO controls VALUES(?,0,?)", (self.actor, json.dumps(DEFAULTS)))
            elif write:
                _read_or_prepare(_prepare_writer, db, ephemeral)
            elif snapshot:
                # One revision for controls, approvals, workers and results.
                db.execute("BEGIN")
            else:
                # Attach the WAL before handing a read-only connection to a
                # caller. Polling readers must see future changes in autocommit.
                _read_or_prepare(lambda: db.execute("PRAGMA schema_version").fetchone())
            yield db
            if write:
                db.commit()
        finally:
            db.close()

    def _config(self, db):
        row = db.execute("SELECT revision,flags FROM controls WHERE actor=?", (self.actor,)).fetchone() if db else None
        if row is None:
            return 0, DEFAULTS.copy()
        flags = json.loads(row["flags"])
        need(isinstance(flags, dict) and flags.keys() == DEFAULTS.keys() and
             all(type(v) is bool for v in flags.values()), "settings_unavailable", 503)
        return row["revision"], flags

    def settings(self, *, live=False):
        # The optional hint for an incoming chat needs just one current SELECT.
        # Skip the polling reader's WAL setup and retries. A busy read must not
        # block a reply or fall back to a previously granted device permission.
        options = dict(snapshot=True, read_timeout=0.04) if live else {}
        with self.connect(**options) as db:
            return self._config(db)

    def _check(self, db, device, revision=None, *, daylight=True):
        rev, flags = self._config(db)
        need(device in FEATURES and flags[device], "not_enabled", 409)
        need(not flags["paused"], "paused", 409)
        need(revision is None or revision == rev, "control_changed", 409)
        need(not daylight or not resting(self.now()), "resting", 409)
        return rev

    def snapshot(self, limit=18, *, devices=False):
        return _read_or_prepare(self._snapshot, limit, devices)

    def _snapshot(self, limit, devices=False):
        with self.connect(snapshot=True) as db:
            revision, flags = self._config(db)
            result = dict(schema="dsh-leisure/v1", revision=revision, settings=flags, resting=resting(self.now()),
                          requests=[], permissions=[], activity=[], workers={})
            if not db or not revision:
                return result
            result["requests"] = [dict(x) for x in db.execute(
                "SELECT id,target,kind,purpose,status,notice,updated FROM requests WHERE actor=? "
                "ORDER BY (status='pending') DESC,updated DESC LIMIT 48", (self.actor,))]
            result["permissions"] = [dict(x, grants=json.loads(x["grants"])) for x in db.execute(
                "SELECT target,grants,updated FROM permits WHERE actor=? ORDER BY updated DESC", (self.actor,))]
            for row in db.execute("SELECT device,state,updated FROM worker WHERE actor=?", (self.actor,)):
                result["workers"][row["device"]] = dict(state=row["state"], updated=row["updated"],
                                                         fresh=0 <= self.now() - row["updated"] <=
                                                         (5000 if row["device"] == "desktop" else 6000))
            now = self.now()
            def rows(extra, args):
                query = ("SELECT id,device,operation,started,expires,finished,status,code,summary,episode "
                         "FROM operations WHERE actor=? " + extra + " ORDER BY started DESC,rowid DESC LIMIT ?")
                for row in db.execute(query, (self.actor, *args)):
                    try:
                        info = json.loads(row["summary"])
                    except (TypeError, ValueError, RecursionError):
                        info = None
                    item = dict(row, summary=info if isinstance(info,dict) else {})
                    if item["status"] in ("queued","running") and now >= item["expires"]:
                        if item["device"]=="browser" and item["status"]=="queued":
                            item["summary"] = {"unclaimed": True}
                        item.update(status="unknown" if item["status"]=="running" else "cancelled", code="expired")
                    elif not isinstance(info,dict) and item["status"] in ("observed","blocked"):
                        item.update(status="unknown",code="record_unreadable")
                    yield item
            result["activity"] = list(rows("", (limit,)))
            if devices and not flags["paused"]:
                # One busy player must not evict the last phone or canvas fact.
                # Internal projection only, never sent as raw mail or kept in a chat.
                result["by_device"] = {
                    name: list(rows("AND device=? AND started>? AND started<=?", (name,now-7*86400000,now,12)))
                    for name in FEATURES if flags[name]
                }
            return result

    def manage(self, body):
        """This method is exclusively for the local control surface."""
        need(isinstance(body, dict))
        op = body.get("action")
        need(op in ("switch", "review", "revoke", "stop", "release"))
        rev = body.get("revision")
        need(type(rev) is int)
        if op == "release":
            if self.path.exists():
                self.release_window()
            return self.snapshot()
        with self.connect(True, True) as db:
            current, flags = self._config(db)
            need(current == rev or op in ("stop", "release"), "stale_revision", 409)
            if op == "switch":
                need(set(body) == {"action", "revision", "feature", "enabled"} and
                     body["feature"] in flags and type(body["enabled"]) is bool)
                flags[body["feature"]] = body["enabled"]
            elif op == "stop":
                flags["paused"] = True
            elif op == "review":
                need(set(body) <= {"action", "revision", "id", "decision", "grants"})
                row = db.execute("SELECT kind,target FROM requests WHERE actor=? AND id=? AND status='pending'",
                                 (self.actor, body.get("id"))).fetchone()
                need(row, "request_changed", 409)
                decision = body.get("decision")
                need(decision in ("allowed", "denied", "resolved"))
                grants = body.get("grants", [])
                if decision == "allowed":
                    need(row["kind"] == "interact" and "#" in row["target"] and isinstance(grants, list) and
                         0 < len(grants) <= len(SOCIAL) and all(x in SOCIAL for x in grants))
                    db.execute("INSERT OR REPLACE INTO permits VALUES(?,?,?,?)",
                               (self.actor, row["target"], json.dumps(sorted(set(grants))), self.now()))
                else:
                    need(not grants and (decision == "denied" or row["kind"] != "interact"))
                db.execute("UPDATE requests SET status=?,updated=? WHERE actor=? AND id=?",
                           (decision, self.now(), self.actor, body["id"]))
            elif op == "revoke":
                target = body.get("target")
                need(db.execute("DELETE FROM permits WHERE actor=? AND target=?", (self.actor, target)).rowcount == 1,
                     "permit_changed", 409)
                db.execute("UPDATE requests SET status='revoked',updated=? WHERE actor=? AND target=? AND kind='interact'",
                           (self.now(), self.actor, target))
            db.execute("UPDATE controls SET revision=?,flags=? WHERE actor=?", (current+1, json.dumps(flags), self.actor))
            # All grants are checked again after a settings change. Never discard a potentially executed action.
            db.execute(STOP_ACTIVE, ("control_changed", self.now(), self.actor))
            db.execute("DELETE FROM worker WHERE device='desktop' AND actor=?", (self.actor,))
            db.execute("UPDATE mail SET command=NULL WHERE actor=?", (self.actor,))
        return self.snapshot()

    def arm_window(self, instance, revision):
        """Called only by the foreground drawing window on the operator's explicit handoff."""
        need(HEX.fullmatch(instance))
        with self.connect(True) as db:
            self._check(db,"desktop",revision)
            db.execute("INSERT OR REPLACE INTO worker VALUES(?,'desktop',?,?,'lent')",
                       (self.actor, instance, self.now()))

    def check_window(self, instance, revision, *, refresh=False):
        with self.connect(refresh) as db:
            self._check(db,"desktop",revision)
            row = db.execute("SELECT updated FROM worker WHERE actor=? AND device='desktop' "
                             "AND instance=? AND state='lent'", (self.actor, instance)).fetchone()
            need(row and 0 <= self.now()-row["updated"] <= 5000, "handoff_ended")
            if refresh:
                db.execute("UPDATE worker SET updated=? WHERE actor=? AND device='desktop' AND instance=?",
                           (self.now(), self.actor, instance))

    def release_window(self, instance=None):
        with self.connect(True) as db:
            if not db.execute("DELETE FROM worker WHERE actor=? AND device='desktop' AND (? IS NULL OR instance=?)",
                              (self.actor, instance, instance)).rowcount:
                return
            db.execute(STOP_ACTIVE + " AND device='desktop'", ("interrupted", self.now(), self.actor))
            db.execute("DELETE FROM mail WHERE actor=? AND device='desktop'", (self.actor,))

    def request(self, target, kind, purpose, *, revision=None):
        need(isinstance(target, str) and len(target) <= 292 and TARGET.fullmatch(target) and kind in KINDS)
        purpose = safe_label(purpose, 52)
        need(purpose, "invalid_purpose")
        device = DEVICES[target.split(":")[0]]
        with self.connect(True) as db:
            self._check(db, device, revision)
            prior = db.execute("SELECT id,status,notice FROM requests WHERE actor=? AND target=? AND kind=?",
                               (self.actor, target, kind)).fetchone()
            if prior and prior["status"] != "resolved":
                return dict(prior)
            rid = secrets.token_hex(16)
            db.execute("INSERT OR REPLACE INTO requests VALUES(?,?,?,?,?,'pending','pending',?)",
                       (rid, self.actor, target, kind, purpose, self.now()))
            return dict(id=rid, status="pending", notice="pending")

    def can(self, target, action, revision):
        need(isinstance(target, str), "invalid_grant")
        if action not in SOCIAL or "#" not in target:
            return False
        with self.connect() as db:
            self._check(db, DEVICES.get(target.split(":")[0]), revision)
            row = db.execute("SELECT grants FROM permits WHERE actor=? AND target=?", (self.actor, target)).fetchone()
            return bool(row and action in json.loads(row["grants"]))

    def notice(self, rid, action, result=None):
        with self.connect(True) as db:
            row = db.execute("SELECT * FROM requests WHERE actor=? AND id=?", (self.actor, rid)).fetchone()
            need(row, "request_missing", 409)
            if action == "settle":
                need(result in ("sent", "unknown", "pending") and row["notice"] == "attempting", "notice_changed", 409)
                db.execute("UPDATE requests SET notice=?,updated=? WHERE id=?", (result, self.now(), rid))
                return {"status": result}
            device = DEVICES[row["target"].split(":")[0]]
            self._check(db, device)
            need(action in ("peek","claim") and row["status"] == "pending" and row["notice"] == "pending",
                 "notice_not_pending", 409)
            if action == "claim":
                db.execute("UPDATE requests SET notice='attempting',updated=? WHERE id=?", (self.now(), rid))
            return {k:row[k] for k in ("id","kind","target","purpose")}

    def claim_interaction(self, uid, target, action, item):
        """One reservation per verified app account, action and object, including uncertain attempts."""
        need(HEX.fullmatch(item) and TARGET.fullmatch(target) and "#" in target and action in SOCIAL)
        with self.connect(True) as db:
            row = db.execute("SELECT * FROM operations WHERE id=? AND actor=? AND status='running'",
                             (uid, self.actor)).fetchone()
            need(row and row["operation"] == "react" and row["started"] <= self.now() < row["expires"] and
                 row["device"] == DEVICES[target.split(":")[0]], "operation_cancelled")
            self._check(db, row["device"], row["revision"])
            grant = db.execute("SELECT grants FROM permits WHERE actor=? AND target=?", (self.actor,target)).fetchone()
            need(grant and action in json.loads(grant[0]), "not_authorized", 403)
            changed = db.execute("INSERT OR IGNORE INTO interactions VALUES(?,?,?,?,?,'unknown',?)",
                                 (self.actor,target,action,item,uid,self.now())).rowcount
            need(changed == 1, "interaction_already_attempted", 409)

    def confirm_interaction(self, uid):
        with self.connect(True) as db:
            need(db.execute("UPDATE interactions SET status='observed' WHERE actor=? AND operation=? AND status='unknown'",
                            (self.actor, uid)).rowcount == 1, "no_pending_interaction")

    def begin(self, uid, device, operation, episode, run, lifetime=15, *, envelope=None):
        need(all(isinstance(x, str) and HEX.fullmatch(x) for x in (uid, episode, run)) and
             isinstance(operation, str) and CODE.fullmatch(operation) and 0 < lifetime <= 60)
        now = self.now()
        with self.connect(True) as db:
            rev = self._check(db, device)
            need(not db.execute("SELECT 1 FROM operations WHERE id=?", (uid,)).fetchone(), "already_submitted", 409)
            db.execute(STOP_ACTIVE + " AND expires<=?", ("expired", now, self.actor, now))
            need(not db.execute("SELECT 1 FROM operations WHERE actor=? AND device=? AND status IN "
                                "('queued','running')", (self.actor, device)).fetchone(), "device_busy", 409)
            # Existing installations may never open the settings page again.
            # Upgrade within an accepted write, never on a read or heartbeat.
            db.execute(DEVICE_INDEX)
            db.execute("INSERT INTO operations VALUES(?,?,?,?,?,?,?,'queued','', '{}',NULL,?,?)",
                       (uid, self.actor, device, operation, rev, now, now + int(lifetime*1000), episode, run))
            if envelope is not None:
                db.execute("INSERT INTO mail VALUES(?,?,?,?,NULL,?)",
                           (uid, self.actor, device, json.dumps(envelope), now+int(lifetime*1000)+30000))
            db.execute("DELETE FROM mail WHERE expires<?", (now,))
            db.execute("DELETE FROM operations WHERE actor=? AND finished IS NOT NULL AND finished<?",
                       (self.actor, now-90*86400000))
        return rev

    def check(self, uid, claim=False):
        with self.connect(claim) as db:
            need(db, "not_enabled", 409)
            row = db.execute("SELECT * FROM operations WHERE id=? AND actor=?", (uid, self.actor)).fetchone()
            need(row and row["status"] == ("queued" if claim else "running"), "operation_cancelled", 409)
            need(row["started"] <= self.now() < row["expires"], "expired", 409)
            self._check(db, row["device"], row["revision"])
            if claim:
                db.execute("UPDATE operations SET status='running' WHERE id=?", (uid,))
            return row

    def finish(self, uid, status, code="", summary=None, *, answer=None):
        need(status in ("observed","unavailable","unknown","cancelled","blocked","error") and
             (not code or CODE.fullmatch(code)))
        requested = status
        info = json.dumps(summary or {}, ensure_ascii=False)
        need(len(info) <= 1600)
        with self.connect(True) as db:
            if status == "observed":
                row = db.execute("SELECT status,expires FROM operations WHERE actor=? AND id=?", (self.actor,uid)).fetchone()
                if not row or row["status"] != "running":
                    return False
                if self.now() >= row["expires"]:
                    status, code, info = "unknown", "expired", "{}"
            changed = db.execute("UPDATE operations SET status=?,code=?,summary=?,finished=? WHERE actor=? AND id=? "
                                 "AND status IN ('queued','running')",
                                 (status, code, info, self.now(), self.actor, uid)).rowcount
            if changed and answer is not None:
                response = answer if status == requested else {"status":status,"code":code}
                db.execute("UPDATE mail SET command=NULL,result=? WHERE id=? AND actor=?",
                           (json.dumps(response, allow_nan=False), uid, self.actor))
            return changed == 1 and status == requested

    def interrupt(self, run):
        """Retain uncertain in-flight receipts and remove unclaimed commands."""
        need(isinstance(run, str) and HEX.fullmatch(run))
        with self.connect(True) as db:
            changed = db.execute(STOP_ACTIVE + " AND run=?", ("interrupted", self.now(), self.actor, run)).rowcount
            db.execute("UPDATE mail SET command=NULL WHERE id IN (SELECT id FROM operations WHERE actor=? AND run=?)",
                       (self.actor, run))
            return changed

    def beat(self, device, instance, state):
        need(device in ("browser","android"))
        with self.connect(True, ephemeral=True) as db:
            db.execute("DELETE FROM mail WHERE actor=? AND expires<=?", (self.actor,self.now()))
            db.execute("INSERT OR REPLACE INTO worker VALUES(?,?,?,?,?)",
                       (self.actor, device, instance, self.now(), state))

    def take(self, device, *, reader=None):
        with (self.connect() if reader is None else nullcontext(reader)) as db:
            if not db:
                return None
            row = db.execute("SELECT m.id,m.command FROM mail m JOIN operations o ON m.id=o.id WHERE m.actor=? "
                             "AND m.device=? AND o.status='queued' AND o.expires>? ORDER BY o.started LIMIT 1",
                             (self.actor, device, self.now())).fetchone()
        if row:
            self.check(row["id"], claim=True)
            return row["id"], json.loads(row["command"])
        return None

    def read(self, uid, *, consume=False, reader=None):
        # Observe terminal state and associated response in the same SQLite snapshot.
        with (self.connect() if reader is None else nullcontext(reader)) as db:
            row = db.execute("SELECT m.result, o.status, o.code FROM operations AS o LEFT JOIN mail AS m "
                             "ON o.id=m.id AND m.actor=o.actor AND m.expires>? WHERE o.id=? AND o.actor=?",
                             (self.now(), uid, self.actor)).fetchone()
        if not row:
            return {"status":"unknown", "code":"lost_receipt"}
        if not row["result"]:
            if row["status"] in ("queued", "running"):
                return None
            return dict(status=row["status"] if row["status"] in ("unknown","cancelled") else "unknown",
                        code=row["code"] or "lost_receipt")
        if consume:
            # A slow cleanup must not hide a committed result. Worker expiry also purges the copy.
            try:
                with self.connect(True, ephemeral=True) as db:
                    db.execute("DELETE FROM mail WHERE id=? AND actor=?", (uid,self.actor))
            except (sqlite3.OperationalError, OSError):
                pass
        return json.loads(row["result"])
