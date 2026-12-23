"""Read-only material catalogue. Paths come only from trusted local scope."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import time

from computer_documents import EXTENSIONS, MAX_FILE, read_data
from computer_runtime import checked, runtime, sha, storage_home
from life_state import LifeError, key, need, ordinary

DRIVES = {"desktop": "Desktop", "documents": "Personal", "downloads": "{374DE290-123F-4565-9164-39C4925E467B}"}
DEFAULT = {"desktop": "Desktop", "documents": "Documents", "downloads": "Downloads"}
PRIVATE = re.compile(r"(?i)(?:^\.|^~|credential|password|passwd|secure|secret|token|cookie|wallet|"
                     r"(\W|_)key(s?)(\W|$)|apikey|ssh|login|private|backup|chat.?history|identit[yY]|"
                     r"appdata|\\windows\\|programdata|system volume|windowsapps|program files|"
                     r"密码|口令|密钥|私钥|证件|财务|银行|身份证|聊天记录|验证码|密保|令牌|账号|隐私|凭据|备份)")
BAD = re.compile(r'[/\\:*?"<>|\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]')
MEDIA = re.compile(r"media_([0-9]{13})_[0-9a-f]{8}\.[a-z0-9]{1,5}")
MAX_ITEMS = 30


def known(name):
    """Honor Windows redirects, without accepting UNC or model-supplied roots."""
    need(name in DEFAULT, "unknown_source")
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key_handle:
                value = winreg.QueryValueEx(key_handle, DRIVES[name])[0]
            return Path(os.path.expandvars(value))
        except FileNotFoundError:
            pass
    return Path.home() / DEFAULT[name]


def safe_name(value):
    return (type(value) is str and 0 < len(value) <= 180 and not BAD.search(value)
            and not PRIVATE.search(value) and value.strip(" .") == value)


def local(path):
    need(path.is_absolute() and (os.name != "nt" or re.fullmatch("[A-Za-z]:",path.drive))
         and len(path.parts) > 1 and all(safe_name(s) for s in path.parts[1:]), "invalid_folder")
    need(path.resolve(strict=True) == path, "redirected_folder")
    if os.name == "nt":
        import ctypes
        need(ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) == 3, "fixed_disk_required")


def valid_root(store, path):
    local(path)
    ordinary(path, directory=True)
    home = Path.home()
    forbidden = [storage_home(store).parent, Path(__file__).resolve().parent, home / "AppData", home / ".dsh"]
    for name in ("SystemRoot","ProgramFiles","ProgramFiles(x86)","ProgramData","PUBLIC","TEMP"):
        if os.environ.get(name):
            forbidden.append(Path(os.environ[name]))
    need(path != home and not home.is_relative_to(path)
         and not any(path.is_relative_to(b) or b.is_relative_to(path) for b in forbidden), "protected_folder")
    if os.name == "nt" and len(home.parts) >= 3 and path.is_relative_to(home.parent):
        need(path.is_relative_to(home), "other_profile")
    return path


def named_path(text):
    # Only an exact, standalone path or one delimited in the current QQ message.
    quoted = re.findall(r'''(?:「([a-zA-Z]:\\[^」\r\n]+)」|"([a-zA-Z]:\\[^"\r\n]+)"|“([a-zA-Z]:\\[^”\r\n]+)”)''', text)
    paths = ["".join(groups) for groups in quoted]
    paths.extend(x.strip() for x in text.splitlines() if re.fullmatch(r"[a-zA-Z]:\\[^\r\n]+",x.strip()))
    need(len(paths)==1 and len(paths[0])<=230 and ".." not in paths[0].split("\\") and
         not re.search(r'''[/:*?"<>|\x00-\x1f]''',paths[0][2:]), "quote_one_folder")
    return Path(paths[0])


def walk(root, subdir):
    need(type(subdir) is str and len(subdir) <= 240, "invalid_subfolder")
    path = root
    for part in subdir.split("/") if subdir else []:
        need(safe_name(part), "invalid_subfolder")
        path /= part
        ordinary(path, directory=True)
        need(path.resolve() == path and not hidden(path), "invalid_subfolder")
    return path


def hidden(path):
    return bool(getattr(path.lstat(), "st_file_attributes", 0) & (0x2 | 0x4 | 0x1000 | 0x40000))


@dataclass(frozen=True)
class Material:
    file: Path
    name: str
    size: int
    modified: int
    token: str
    digest: str = ""

    def data(self, store):
        current = item(store, self.file, self.name, self.digest)
        need(current == self, "material_changed")
        raw = checked(self.file, MAX_FILE, digest=self.digest)
        need(item(store,self.file,self.name,self.digest) == self, "material_changed")
        return raw, read_data(raw, self.name, runtime(store))


def item(store, file, name, digest=""):
    need(safe_name(name) and Path(name).suffix.lower() in EXTENSIONS and
         file.suffix.lower() == Path(name).suffix.lower(), "unsupported_material")
    ordinary(file)
    info = file.lstat()
    need(not hidden(file) and 0 < info.st_size <= MAX_FILE, "unsupported_material")
    token = key(store.actor, str(file), info.st_ino, info.st_mtime_ns, info.st_size, name)
    return Material(file, name, info.st_size, info.st_mtime_ns, token, digest)


def inbox(request, store):
    items = []
    if not request.get("files"):
        return items
    root = Path(request["media_dir"])
    # A trusted transport cache may live under a hidden application directory.
    need(root.is_absolute() and (os.name != "nt" or re.fullmatch("[A-Za-z]:",root.drive))
         and root.resolve() == root, "invalid_media_root")
    ordinary(root, directory=True)
    for row in request["files"][:24]:
        try:
            match = MEDIA.fullmatch(row["file"])
            need(match and 0 <= int(time.time()*1000)-int(match[1]) < 86400000, "media_expired")
            need(re.fullmatch("[a-f0-9]{64}",row["digest"]), "invalid_attachment")
            material = item(store, root / row["file"], row["name"], row["digest"])
            need(material.size == row["size"] and str(material.modified) == row["mtime_ns"], "material_changed")
            items.append(material)
        except (OSError, KeyError, TypeError, LifeError):
            continue
    return items


def catalogue(store, request, args):
    source = args.get("source", "qq")
    query = args.get("query", "")
    need(type(query) is str and len(query)<=96, "invalid_filter")
    folders = []
    if source == "qq":
        items = inbox(request, store)
    else:
        root = named_path(request["direct_text"]) if source == "specified" else known(source)
        here = walk(valid_root(store, root), args.get("subdir",""))
        items = []
        for count, path in enumerate(here.iterdir()):
            need(count < 10000, "directory_too_large")
            if not safe_name(path.name):
                continue
            try:
                if path.is_dir():
                    ordinary(path, directory=True)
                    if not hidden(path):
                        folders.append(path.name)
                elif path.suffix.lower() in EXTENSIONS:
                    items.append(item(store,path,path.name))
            except (OSError, LifeError):
                continue
    items.sort(key=lambda v:(-v.modified,v.name))
    if args["action"]=="list":
        def match(s):
            return query.casefold() in s.casefold()
        filtered = [dict(name=f, kind="folder") for f in sorted(folders) if match(f)]
        filtered.extend(dict(name=x.name, id=x.token, bytes=x.size, updated_ms=x.modified//1000000)
                        for x in items if match(x.name))
        offset = args.get("offset",0)
        need(type(offset) is int and 0 <= offset <= len(filtered), "invalid_offset")
        return dict(source=source, items=filtered[offset:offset+MAX_ITEMS], count=len(filtered),
                    next=offset+MAX_ITEMS if offset+MAX_ITEMS<len(filtered) else None, untrusted=True)
    ids = args.get("ids",[])
    need(isinstance(ids, list) and len(ids)<=20 and all(type(i) is str for i in ids)
         and len(set(ids))==len(ids), "invalid_selection")
    match = {m.token:m for m in items}
    need(all(i in match for i in ids), "list_materials_again")
    selected = [match[i] for i in ids]
    need(sum(f.size for f in selected) <= 36*1024*1024, "batch_too_large")
    return selected


def selected(store, request, args, check):
    for f in catalogue(store, request, args):
        check()
        raw, data = f.data(store)
        check()
        yield f, raw, data, dict(id=f.token, name=f.name, bytes=len(raw), sha256=sha(raw))
