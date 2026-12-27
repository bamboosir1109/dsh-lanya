# -*- coding: utf-8 -*-
# 表情包的多来源支持（v2：补上 meme-packs 里那两个包）
#
# 之前只扫了 dafeiyu-001 一个包，所以 815 张里只显示 107 张。
# 现在扫三个位置：
#   .dsh/meme-packs/<pack>/memes/<tag>/   插件市场装的包（official-001 / whale-girl-emoji）
#   dsh-meme/memes/dafeiyu-001/memes/<tag>/  角色目录那个包
#   <dataDir>/memes/...                        她自己的
#
# ASCII-only 的标识符；注释里用中文没问题，这个文件是 python 不是 ps1。

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts")
                if os.path.basename(HERE).lower() == "server" else HERE)
import project_conf

ROOT = project_conf.work_dir()

IMG_EXT = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")

DSH_ROOT = os.path.join(os.path.expanduser("~"), ".dsh")
PACKS = os.path.join(DSH_ROOT, "meme-packs")
DSH_MEME = os.path.join(
    DSH_ROOT, "profiles", "desktop", "node_modules", "dsh-meme", "memes",
    "dafeiyu-001", "memes")
DAFEIYU_MEMES = os.path.join(project_conf.data_dir(), "memes")

# 这些子目录是临时/回收区，不算分类
SKIP_DIRS = {"rejected", "_scratch", "_stage", "_conv", "_tmpcls", "_archive"}

# pack id -> 中文显示名（manifest 里有 name，但直接读文件更省事，读不到就用 id）
PACK_LABELS = {
    "official-001": "官方表情包",
    "whale-girl-emoji": "鲸鱼娘",
    "dafeiyu-001": "角色目录",
}


def _imgs(folder, recursive=False):
    out = []
    if not os.path.isdir(folder):
        return out
    if recursive:
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for f in files:
                if f.lower().endswith(IMG_EXT) and not f.startswith("."):
                    out.append(os.path.relpath(os.path.join(root, f), folder))
    else:
        with os.scandir(folder) as files:
            out.extend(f.name for f in files if f.name.lower().endswith(IMG_EXT)
                       and not f.name.startswith(".") and f.is_file())
    return sorted(out)


def _pack_label(pack_id):
    label = PACK_LABELS.get(pack_id)
    if label:
        return label
    try:
        import json
        with open(os.path.join(PACKS, pack_id, "manifest.json"), "r", encoding="utf-8") as fh:
            return json.load(fh).get("name") or pack_id
    except Exception:
        return pack_id


def sources(collection=None, *, received=True):
    """(key, 显示名, 根目录, 是否按标签分目录)"""
    out = []

    collection = DAFEIYU_MEMES if collection is None else collection
    # 1. meme-packs 下的每个包
    if os.path.isdir(PACKS):
        for pid in sorted(os.listdir(PACKS)):
            memes_dir = os.path.join(PACKS, pid, "memes")
            if os.path.isdir(memes_dir) and _has_image(memes_dir):
                out.append((pid, _pack_label(pid), memes_dir, True))

    # 2. 角色目录那个包（在插件目录下，不在 meme-packs）
    if os.path.isdir(DSH_MEME):
        out.append(("plugin", "角色目录", DSH_MEME, True))

    # 3. 她自己的
    out.append(("stolen", "收回来的", os.path.join(collection, "stolen"), True))
    out.append(("mine", "自己做的", collection, False))
    if received:
        out.append(("received", "别人给的", os.path.join(collection, "received"), False))
    return out


def _has_image(folder):
    for root, dirs, files in os.walk(folder):
        for f in files:
            if f.lower().endswith(IMG_EXT) and not f.startswith("."):
                return True
    return False


def meme_groups(catalog=None):
    groups = []
    for key, label, root, tagged in (sources() if catalog is None else catalog):
        if not os.path.isdir(root):
            continue
        if tagged:
            for tag in sorted(os.listdir(root)):
                d = os.path.join(root, tag)
                if not os.path.isdir(d) or tag in SKIP_DIRS:
                    continue
                files = _imgs(d)
                if files:
                    groups.append({"source": key, "name": label, "tag": tag,
                                   "count": len(files), "files": files})
        else:
            files = _imgs(root)
            if files:
                groups.append({"source": key, "name": label, "tag": label,
                               "count": len(files), "files": files})
    return groups


def meme_path(source, tag, name, *, catalog=None):
    """Resolve a meme to a real file path, or None. Used by both the image
    endpoint and delete - one resolver means they cannot disagree."""
    if not source or not name:
        return None
    base = os.path.basename(str(name))
    if (base != str(name) or base.startswith(".") or "/" in base or "\\" in base or ":" in base
            or not base.lower().endswith(IMG_EXT)):
        return None
    if catalog is None:
        catalog = sources()
    if source == "merged":
        # Old clients may use a display group; ambiguity never selects a file.
        matches = [path for key, _label, _root, _tagged in catalog if key != "merged"
                   if (path := meme_path(key, tag, base, catalog=catalog)) is not None]
        return matches[0] if len(matches) == 1 else None

    matches = [s for s in catalog if s[0] == source]
    if len(matches) != 1:
        return None
    _key, _label, root, tagged = matches[0]
    if tagged:
        tagbase = os.path.basename(str(tag or ""))
        if (not tagbase or tagbase != str(tag or "") or tagbase.startswith(".")
                or tagbase in SKIP_DIRS or "/" in tagbase or "\\" in tagbase or ":" in tagbase):
            return None
        full = os.path.join(root, tagbase, base)
    else:
        full = os.path.join(root, base)
    try:
        real_root = os.path.normcase(os.path.realpath(root))
        if os.path.commonpath([real_root, os.path.normcase(os.path.realpath(full))]) != real_root:
            return None
    except (OSError, ValueError):
        return None
    return full if os.path.isfile(full) else None
