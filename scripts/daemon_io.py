"""Shared file and configuration helpers for the installed background jobs."""
import json
import os
from pathlib import Path
import tempfile
import time

import project_conf
import qq_backend


def cli_path():
    # An explicit root takes precedence. A bad setting must not silently select a different installation.
    configured = os.environ.get("DSH_ROOT") or project_conf.get("dshRoot", "")
    candidates = ([Path(os.path.expandvars(str(configured))).expanduser()] if configured else
                  [Path(project_conf.work_dir()).parent / "DSH", *[Path(d + ":/DSH") for d in "CDEFG"]])
    for root in candidates:
        if not root.is_absolute():
            continue
        cli = root / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
        if cli.is_file():
            return str(cli)
    return ""


def api(action, payload):
    return qq_backend.call(action, payload, timeout=15)


def load(path, default):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def save(path, obj):
    file = Path(path)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=file.parent, prefix=file.name+".", delete=False, encoding="utf8") as fh:
            tmp = Path(fh.name)
            json.dump(obj, fh, ensure_ascii=False, allow_nan=False)
        os.replace(tmp, file)
        tmp = None
        return True
    except (OSError, ValueError, TypeError):
        return False
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def log_line(path, msg):
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass
    print(line)
