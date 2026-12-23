"""Versioned, operator-installed components for private computer tasks.

Only fetch fixed, content-pinned resources. The installer never imports a
downloaded module, runs a setup program or starts a computer task.
"""
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import tarfile
import threading
import time
import urllib.request

from life_state import LifeError, need, ordinary

OPEN_SKY = "9b9880e063f5bd6541c39b23abf5ec272687da98"
PYODIDE = "314.0.8"
VERSION = "kit-1"
PDF = "pypdf-7.4.2-py3-none-any.whl"
COM = "comtypes-1.5.0-py3-none-any.whl"
PINNED = {
    COM: ("https://files.pythonhosted.org/packages/89/dc/818b43a6766800973e1611aeaff55e20cb38e36f3c499db1795838675f44/comtypes-1.5.0-py3-none-any.whl",
          "c648ed3b243b1eb3b7cb893a873d1b35104ca1c8922061f4b1efafeb255bacb5"),
    "windows.js": ("@app/controls/windows.js",
        "299b55c44a07de65370a6960c6c96d9ae37bc4c0a35cb26936ada2919c6e4609"),
    "map.js": ("@app/controls/map.js",
        "453f087555224c0ac1d845aa929dfcd261bf106193d23fd657dd4c8825640b1c"),
    "windows-apps.js": ("@app/windows-apps.js",
        "e5606c026d352eddef51277841ce92d14bda0461e4347d4088b9b6c75f4586f7"),
    "LICENSE": ("@LICENSE",
        "0e9f947fde9cfce1a29b679842c7ae8d57f905a95d367957209f173ef9a37814"),
    "pypdf-7.4.2-py3-none-any.whl": ("https://files.pythonhosted.org/packages/22/9e/d1dfa9f3fe72390050fff365c34137aab93f9d46771046fdd33ba0281ada/pypdf-7.4.2-py3-none-any.whl",
        "50c057d2928b337757944aff50d9da4f72666381f9f94f3684f490f1380bd3f7"),
}
ARCHIVE = ("https://registry.npmjs.org/pyodide/-/pyodide-314.0.8.tgz",
           "9a52704e0ae5b07aaacb8e4fed9f1658e8024694a078695ea45ac79dee4cefcb")
CORE = {
    "pyodide-lock.json": "5dc2fc119108bc148c7457dc86e7675b5c87e1cafd420b9c34c1eaef7b36c010",
    "pyodide.mjs": "1bb8cc14f9405aaa7cd4e00c12edd0a8539de9cc026618d6ee5a9663f367dc70",
    "pyodide.asm.mjs": "22514b8be6980e28a02c8b1d6387ce8dfe666fc4edf8d547cff5dce29ff4d972",
    "pyodide.asm.wasm": "e14d49ceca9b4a0e274ea918f3a898de2d3880b6e5573a6cfe1a2267ecc70329",
    "python_stdlib.zip": "2bd3394a145bfbbe5bbc9d9d6ab9136abbb986c6fef6c142b3a2962227aa5c28",
}
DRIVER_ARCHIVE = ("https://registry.npmjs.org/playwright-core/-/playwright-core-1.63.0.tgz",
                  "208593d4e1bcd8f8fe5f869cad1cc332dc7f1d70dc1d58c102dc3ac36e30f26c")
# JS library and notices only. No setup hooks, CLI, browser download or shell helpers.
DRIVER = {
    "LICENSE": "45873d00a0dd243596deb4aa23b2493b3d1f0671921bf2538ea431d7380220eb",
    "NOTICE": "6d602191187b35b9b01d2cffa01c8469c2c8d9de8a96f1bf868e0f264f51c81d",
    "ThirdPartyNotices.txt": "a549d329bad8806fe279f0ecae0fc0270dec7e7c2dc8ec10f90e394f7c32b144",
    "index.js": "a58fb2cec4293e7dcf73c58a179898a4f3986666451a19da4e731fa3af63265b",
    "package.json": "f061c58427e47e843e26d201f0a57076c734e57c734ecbbd87d4a23b7a20db9b",
    "browsers.json": "545d52f8382c391e605562c330e9c1c534a16045898203037a49bb8bd769a946",
    "lib/bootstrap.js": "4637f4dbfef9cfc01baeb5f5d2cb63fa0901522c96915ea2227290558d27123e",
    "lib/coreBundle.js": "549070af3acabb3efcc4f55bfe6210f9f7c2fcf633cf7eaa59bfe60719969171",
    "lib/package.js": "9f938e1d44a0dd231b1660ca62f7dae964859b79cbdc370b8542c5d375ca3c05",
    "lib/serverRegistry.js": "38025f08f335705b099b9f188bf45b5908a56a722825fe895b1e90f56d5595b6",
    "lib/utilsBundle.js": "2d1ccc01d21b7d54ca99a6305991d7fb6e072ea4e725d7fec5eb6184188c52c9"
}
PACKAGES = ("numpy", "pandas", "scipy", "matplotlib", "scikit-learn", "sympy")
LIMIT = 32 * 1024 * 1024
REFS = (
    {"id": "opensky", "name": "OpenSky", "state": "supported", "version": OPEN_SKY[:9]},
    {"id": "freefall", "name": "Freefall", "state": "reserved"},
    {"id": "openskydive", "name": "openSkydive", "state": "reserved"},
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def checked(path, limit=LIMIT, digest=None):
    ordinary(path)
    before = path.lstat()
    need(before.st_size <= limit, "file_too_large")
    with path.open("rb") as fh:
        need(os.path.samestat(before, os.fstat(fh.fileno())), "file_changed")
        data = fh.read(limit + 1)
    ordinary(path)
    after = path.lstat()
    need(len(data) == before.st_size == after.st_size and os.path.samestat(after, before)
         and after.st_mtime_ns == before.st_mtime_ns, "file_changed")
    need(not digest or sha(data) == digest, "content_changed", 409)
    return data


def mkdir(path):
    ordinary(path.parent, directory=True)
    path.mkdir(exist_ok=True)
    ordinary(path, directory=True)
    return path


def replace(path, data):
    ordinary(path.parent, directory=True)
    ordinary(path, missing=True)
    temp = path.with_name("." + secrets.token_hex(16) + ".part")
    try:
        with temp.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists() and ordinary(temp):
            temp.unlink()


def save(path, value):
    replace(path, json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode())


def load(path):
    return json.loads(checked(path, 1024 * 1024))


def storage_home(store):
    # Windows may pass a short (8.3) path to Python while Node checks long
    # paths. Expand the trusted data directory only, never a submitted path.
    data = store.data
    if "~" not in str(data):
        return data
    ordinary(data, directory=True)
    before = data.lstat()
    full = data.resolve(strict=True)
    ordinary(full, directory=True)
    need(os.path.samestat(before, full.lstat()) and os.path.samestat(before, data.lstat()), "unsafe_storage")
    return full


def folder(store, create=False):
    root = storage_home(store) / "computer"
    if create:
        mkdir(root)
    workspace = root / store.actor[:32]
    return mkdir(workspace) if create else workspace


def runtime(store):
    return folder(store) / VERSION


def packages(lock, wanted=PACKAGES):
    result = {}
    def include(name):
        item = lock["packages"][name]
        file = item["file_name"]
        need(re.fullmatch(r"[\w.~-]+\.whl", file) and re.fullmatch("[a-f0-9]{64}", item["sha256"]), "invalid_pack")
        if file not in result:
            result[file] = item["sha256"]
            for dep in item["depends"]:
                include(dep)
    for name in wanted:
        need(name in PACKAGES, "package_unavailable")
        include(name)
    return result


def files(root, wanted=PACKAGES):
    lock = json.loads(checked(root / "pyodide-lock.json", digest=CORE["pyodide-lock.json"]))
    return {**CORE, **packages(lock, wanted)}


def verify_driver(root):
    for name, digest in DRIVER.items():
        checked(root / "driver" / name, digest=digest)


def verify(root):
    verify_driver(root)
    for name, digest in {**files(root), **{n: h for n, (_, h) in PINNED.items()}}.items():
        checked(root / name, digest=digest)
    return True


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def download(url, digest):
    urls = [url] if not url.startswith("@") else [
        f"https://raw.githubusercontent.com/saadkamal/opensky/{OPEN_SKY}/{url[1:]}",
        f"https://cdn.jsdelivr.net/gh/saadkamal/opensky@{OPEN_SKY}/{url[1:]}"]
    for candidate in urls * 2:
        try:
            request = urllib.request.Request(candidate, headers={"User-Agent": "DSH-Lanya-Installer/1"})
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=40) as resp:
                need(resp.status == 200 and resp.url == candidate, "download_refused")
                data = resp.read(LIMIT + 1)
                need(len(data) <= LIMIT and sha(data) == digest, "download_digest_mismatch")
                return data
        except OSError as exc:
            if hasattr(exc, "close"):
                exc.close()
    raise LifeError("component_download_failed", 503)


def install(root, tick, *, fetch=download):
    """Write by verified content. Failed downloads can resume without activating a partial kit."""
    mkdir(root)
    def put(target, digest, read):
        if ordinary(target, missing=True) and sha(checked(target)) == digest:
            return
        data = read()
        need(0 < len(data) <= LIMIT and sha(data) == digest, "download_digest_mismatch")
        replace(target, data)

    def bundle(path, members, source):
        if all(ordinary(path / n, missing=True) and sha(checked(path / n)) == h for n, h in members.items()):
            return
        archive = fetch(*source)
        need(sha(archive) == source[1], "download_digest_mismatch")
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as package:
            for name, digest in members.items():
                member = package.getmember("package/" + name)
                need(member.isfile() and member.size <= LIMIT, "invalid_pack")
                put(path / name, digest, lambda: package.extractfile(member).read(LIMIT + 1))

    tick(2)
    driver = mkdir(root / "driver")
    mkdir(driver / "lib")
    bundle(driver, DRIVER, DRIVER_ARCHIVE)
    tick(9)
    bundle(root, CORE, ARCHIVE)
    tick(23)
    lock = json.loads(checked(root / "pyodide-lock.json", digest=CORE["pyodide-lock.json"]))
    queue = dict(PINNED)
    queue.update({name: (f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE}/full/{name}", digest)
                  for name, digest in packages(lock).items()})

    def grab(name, url, digest):
        put(root / name, digest, lambda: fetch(url, digest))

    with ThreadPoolExecutor(max_workers=5) as pool:
        batch = [pool.submit(grab, n, *args) for n, args in queue.items()]
        for i, item in enumerate(as_completed(batch), 1):
            item.result()
            tick(23 + int(71 * i / len(batch)))
    verify(root)
    tick(98)


@contextmanager
def locked(root, name):
    # Two independent panel processes and short-lived tool processes share the folder.
    file = root / (name + ".lock")
    ordinary(file, missing=True)
    with file.open("a+b") as fp:
        ordinary(file)
        try:
            if os.name == "nt":
                import msvcrt
                fp.seek(0)
                msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as err:
            raise LifeError("computer_busy") from err
        yield


def state(store):
    path = folder(store) / "state.json"
    if not path.exists():
        return dict(revision=0, status="absent", progress=0, enabled=False)
    current = load(path)
    need(current.get("actor") == store.actor and type(current.get("revision")) is int, "computer_binding_changed")
    if current.get("version") != VERSION:
        current.update(status="update_required", enabled=False)
    if current["status"] == "installing" and time.time() - current.get("updated", 0) > 240:
        current.update(status="interrupted", enabled=False)
    return current


def require_state(store, revision=None):
    """Return the same snapshot used to check the grant, including its scope."""
    current = state(store)
    need(current["enabled"] is True and current["status"] == "ready", "computer_disabled", 409)
    need(revision is None or current["revision"] == revision, "computer_stopped", 409)
    return current


def require(store, revision=None):
    return require_state(store, revision)["revision"]


def inspect_kit(root):
    # Only after every pin and the lockfile have passed. This neither reads the
    # desktop nor launches Office. An optional lab failure should not disable
    # ordinary material handling on a machine without a supported browser.
    from computer_sky import sky
    from computer_lab import run
    capabilities = sky(root, "check", lambda:None)
    need(capabilities == {"opensky":True}, "opensky_unavailable")
    try:
        result, _ = run(root, "result = sum(range(5))", [], {}, lambda:None, timeout=5)
        capabilities["lab"] = result.get("ok") is True and result.get("result") == 10
    except Exception:
        capabilities["lab"] = False
    return capabilities


def manage(store, action, revision, *, background=True, setup=install, probe=inspect_kit):
    need(action in ("install", "disable", "enable", "stop", "screen_on", "screen_off",
                    "vision_on", "vision_off", "window_on", "window_off") and type(revision) is int)
    root = folder(store, create=True)
    path = root / "state.json"
    with locked(root, "control"):
        old = state(store)
        need(revision == old["revision"], "stale_revision", 409)
        need(old["status"] != "installing", "computer_busy", 409)
        value = dict(old, version=VERSION, actor=store.actor, revision=revision+1, updated=time.time())
        # No implicit image permission when enabling or re-installing the kit.
        # Stop also withdraws the grant, including for work in progress.
        if action in ("install", "enable", "disable", "stop"):
            for field in ("screen_since", "vision_since", "window_since"):
                value.pop(field, None)
        else:
            require(store, revision)
            feature, setting = action.split("_")
            if feature == "screen":
                value.pop("vision_since", None)
            if setting == "on":
                need(os.name == "nt", "windows_required")
                if feature == "vision":
                    need(type(old.get("screen_since")) is int, "screen_off")
                value[feature + "_since"] = int(time.time()*1000)
            else:
                value.pop(feature + "_since", None)
        if action == "install":
            value.update(status="installing", enabled=False, progress=0)
            value.pop("code", None)
            value.pop("capabilities", None)
        elif action in ("stop", "enable", "disable"):
            need(old["status"] == "ready", "install_required", 409)
            if action == "enable":
                verify(runtime(store))
            value["enabled"] = action == "enable" or action == "stop" and old["enabled"]
        save(path, value)
    if action != "install":
        return

    def build():
        def publish(**changed):
            with locked(root, "control"):
                need(state(store)["revision"] == value["revision"], "stale_revision")
                value.update(**changed, updated=time.time())
                save(path, value)
        try:
            with locked(root, "installer"):
                setup(runtime(store), lambda n: publish(progress=n))
                verify(runtime(store))
                publish(progress=99)
                capabilities = probe(runtime(store))
                publish(progress=100, status="ready", enabled=True, capabilities=capabilities)
        except Exception as err:
            code = err.code if isinstance(err, LifeError) else "installation_failed"
            try:
                publish(status="failed", code=code, enabled=False)
            except Exception:
                pass  # An interrupted installer may be resumed after the stale threshold.
            if not background:
                raise
    if background:
        threading.Thread(name="computer-install", target=build, daemon=True).start()
    else:
        build()
