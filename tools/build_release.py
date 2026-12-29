"""Build the Windows distribution from one reviewed Git tree. Never uploads."""
import argparse
import hashlib
import html
import io
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = r"\d+\.\d+\.\d+(?:-dev\.\d+)?"
HEADER = re.compile(r"^## v(" + VERSION + r")(?![\w.])(.*)$", re.M)
PROGRAM_DIRS = {"scripts", "server", "panel", "prompts"}
PACKAGE = {"plugin", "games", "skills", "config", "docs"} | PROGRAM_DIRS
# The memory migration verifies a pristine upstream consumer before applying
# an update. Keep the exact input and its notices in both distributions.
NATIVE_MEMORY = "tests/fixtures/memento_native_0_5_23/"
TOP = {"README.md", "CHANGELOG.md", "package.json", "install.ps1", "LICENSE",
       "cordis.patch.yml", "screenshots.json"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def command(*args, cwd=ROOT, env=None, timeout=240):
    result = subprocess.run(args, capture_output=True, cwd=cwd, timeout=timeout, env=env)
    if result.returncode:
        # Local paths and output from git / npm must stay out of CI logs.
        if Path(str(args[0])).name == "csc.exe":
            print(result.stdout.decode("utf8", "replace")[:1500], file=sys.stderr)
        raise ValueError(f"{Path(str(args[0])).name} failed ({result.returncode})")
    return result.stdout.decode("utf8").strip()


def history(source, devlog, template, version):
    headings = list(HEADER.finditer(source))
    numbers = [m[1] for m in headings]
    require(numbers and numbers[0] == version, "Wrong current changelog version")
    require(len(numbers) == len(set(numbers)) == len(re.findall("^## ", source, re.M)),
            "Every version needs one heading")
    titles = dict(re.findall(r"(?m)^## [^\n]*?\bv(" + VERSION + r")\s+([^\n]+)", devlog))
    entries = []
    for i, m in enumerate(headings):
        v = m[1]
        body = source[m.end():headings[i+1].start() if i+1 < len(headings) else None].strip()
        require(body, "No description for v" + v)
        name = titles.get(v) or m[2].strip("　 —·")
        if not name or name == "（开发预览）" or re.fullmatch(r"20\d\d-\d\d-\d\d", name):
            name = body.splitlines()[0].strip("# -*")[:65].replace(chr(96), "")
        kind = "dev" if "-dev." in v else "core"
        full = m[2].strip() + "\n\n" + body if m[2].strip() else body
        entries.append(f'<details id="v{v}" data-kind="{kind}"{" open" if i == 0 else ""}>'
                       f'<summary><b>v{v}</b><span>{html.escape(name)}</span></summary>'
                       f'<pre>{html.escape(full)}</pre></details>')
    return (template.replace("@COUNT@", str(len(entries))).replace("@VERSION@", "v" + version)
            .replace("@ENTRIES@", "\n".join(entries))).encode("utf8")


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def zip_bytes(files, prefix=""):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for name, body in sorted(files.items()):
            item = zipfile.ZipInfo(prefix + name, (2020, 1, 1, 0, 0, 0))
            item.create_system = 0
            item.external_attr = 0x20
            z.writestr(item, body, zipfile.ZIP_DEFLATED, compresslevel=9)
    return buffer.getvalue()


def export_tree(directory, staged):
    git = lambda *args: command("git", *args)
    require(not git("diff", "--name-only") and not git("ls-files", "--others", "--exclude-standard"),
            "Review and stage all source changes before packaging")
    tree = git("write-tree")
    require(staged or tree == git("rev-parse", "HEAD^{tree}"), "Expected a clean commit")
    listing = git("ls-tree", "-r", "-z", tree).rstrip("\0").split("\0")
    names = set()
    for line in listing:
        meta, name = line.split("\t", 1)
        require(meta.startswith(("100644 blob ", "100755 blob ")), "Unexpected link or submodule")
        require(re.fullmatch(r"[a-zA-Z0-9._/@+-]+", name) and ".." not in name.split("/"),
                "Check package path names")
        names.add(name)
    require(len(names) == len({name.casefold() for name in names}), "Windows name collision")
    # Use a throwaway index so ignored work files and subsequent edits never
    # reach npm, the compiler or an asset. Respect CRLF and binary attributes.
    env = dict(os.environ, GIT_INDEX_FILE=str(directory.parent / "index"))
    command("git", "read-tree", tree, env=env)
    command("git", "checkout-index", "--all", "--prefix=" + directory.as_posix() + "/", env=env)
    require(names == {p.relative_to(directory).as_posix() for p in directory.rglob("*") if p.is_file()},
            "Source export mismatch")
    return tree, names


def check_source(directory, names):
    version = json.loads((directory / "package.json").read_bytes())["version"]
    require(re.fullmatch(r"\d+\.\d+\.\d+", version), "Use a stable release version")
    for name in ["README.md", "CHANGELOG.md", "docs/DEVLOG.md", "docs/index.html"]:
        mark = re.search(r"\bv(" + VERSION + r")\b", (directory / name).read_text(encoding="utf8"))
        require(mark and mark[1] == version, "Mismatched version in " + name)
    programs = json.loads((directory / "config/install-files.json").read_bytes())
    require(len(programs) == len(set(programs)) and
            set(programs) == {n for n in names if n.split("/")[0] in PROGRAM_DIRS},
            "Review the deployment manifest against tracked programs")
    require("docs/cordis.patch.yml" not in names, "Full profile cannot ship")
    scanner = runpy.run_path(str(directory / "scripts/privacy-scan.py"))
    terms = scanner["local_terms"](str(ROOT))
    for name in sorted(names):
        require(not re.search(r"(?i)(^|/)(?:\.env(?:\..*)?|.*\.local\.json|(?:lanya|dafeiyu)-(?:config|tunables)\.json|"
                              r"persona\.md|.*\.(?:sqlite3?|db|key|pem|log|lock|pyc|bak))$", name, re.ASCII) or
                name == "docs/PERSONA.md", "Private or runtime file in source")
        if name.lower().endswith(".png"):
            continue
        findings = scanner["scan_file"](str(directory / name), terms, str(directory))
        require(not any(f[0] == "block" for f in findings), "Review privacy findings for " + name)
    return version


def npm_pack(directory, temp, version, names):
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    require(npm, "npm is required")
    info, = json.loads(command(npm, "pack", "--ignore-scripts", "--offline", "--json",
                               "--pack-destination", str(temp), cwd=directory))
    expected = "dsh-lanya-" + version + ".tgz"
    require(info["filename"] == expected, "Unexpected npm filename")
    data = (temp / expected).read_bytes()
    files = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as reader:
        for entry in reader:
            name = entry.name.removeprefix("package/")
            require(entry.isfile() and entry.name == "package/" + name and name in names and name not in files,
                    "Unexpected npm member")
            body = reader.extractfile(entry).read()
            require(body == (directory / name).read_bytes(), "npm changed " + name)
            files[name] = body
    require(set(files) == {p["path"] for p in info["files"]}, "npm inventory mismatch")
    def needed(path):
        return path.split("/")[0] in PACKAGE or path in TOP or path.startswith(NATIVE_MEMORY)

    portable = {k: v for k, v in files.items() if needed(k)}
    must = {n for n in names if needed(n)}
    # GitHub Pages publication control files are not needed locally.
    must.discard("docs/.nojekyll")
    require(must == set(portable), "Package coverage mismatch: " + repr(sorted(must ^ set(portable))[:8]))
    return expected, data, portable


def compile_wizard(directory, temp, payload, version):
    compiler = next((p for arch in ("Framework64", "Framework")
                     if (p := Path(os.environ["WINDIR"]) / "Microsoft.NET" / arch /
                         "v4.0.30319/csc.exe").is_file()), None)
    require(compiler, "Install the .NET Framework 4.8 C# compiler")
    (temp / "payload.zip").write_bytes(payload)
    # Reuse the project's PNG without need for a separate icon tool.
    logo = (directory / "docs/assets/icon.png").read_bytes()
    w, h = struct.unpack(">II", logo[16:24])
    require(logo.startswith(b"\x89PNG\r\n\x1a\n") and w == h and 0 < w <= 256, "Invalid icon")
    icon = struct.pack("<HHHBBBBHHII", 0, 1, 1, w % 256, h % 256, 0, 0, 1, 32, len(logo), 22)
    (temp / "app.ico").write_bytes(icon + logo)
    (temp / "logo.png").write_bytes(logo)
    metadata = f"""using System.Reflection;
[assembly: AssemblyVersion("{version}.0")]
[assembly: AssemblyFileVersion("{version}.0")]
[assembly: AssemblyTitle("dsh-lanya Windows Setup")]
[assembly: AssemblyProduct("dsh-lanya")]
namespace LanyaSetup {{
    internal static class ReleaseData {{
        internal const string Version = "{version}";
        internal const string Hash = "{sha(payload)}";
    }}
}}
"""
    (temp / "ReleaseData.cs").write_text(metadata, encoding="ascii")
    shutil.copyfile(directory / "tools/Setup.cs", temp / "Setup.cs")
    command(str(compiler), "/nologo", "/target:winexe", "/platform:anycpu", "/optimize+",
            "/debug-", "/codepage:65001", "/utf8output", "/out:Setup.exe", "/win32icon:app.ico",
            "/resource:payload.zip,payload.zip", "/resource:logo.png,logo.png",
            "/reference:System.IO.Compression.dll", "/reference:System.Web.Extensions.dll",
            "/reference:System.Drawing.dll", "/reference:System.Windows.Forms.dll",
            "Setup.cs", "ReleaseData.cs", cwd=temp)
    exe = (temp / "Setup.exe").read_bytes()
    require(exe.startswith(b"MZ") and exe.count(payload) == 1, "Embedded payload mismatch")
    for path in (directory, ROOT, Path.home(), temp):
        for encoding in ("utf8", "utf-16-le"):
            require(str(path).encode(encoding) not in exe, "Build path found in executable")
    command(str(temp / "Setup.exe"), "--verify", cwd=temp)
    return exe


def build(output, staged=False):
    output = output.resolve()
    require(not output.is_relative_to(ROOT) and not output.exists() and output.parent.is_dir(),
            "Choose a new output directory outside the repository")
    with tempfile.TemporaryDirectory(prefix="lanya-build-") as work:
        temp = Path(work)
        source = temp / "src"
        tree, names = export_tree(source, staged)
        version = check_source(source, names)
        base = "dsh-lanya-" + version
        tgz, plugin, files = npm_pack(source, temp, version, names)
        changelog = files["CHANGELOG.md"]
        page = history(changelog.decode(), files["docs/DEVLOG.md"].decode(),
                       (source / "tools/history.html").read_text(encoding="utf8"), version)
        files["history.html"] = page
        exe = compile_wizard(source, temp, zip_bytes(files), version)
        files["Setup.exe"] = exe
        portable = zip_bytes(files, base + "/")
        with zipfile.ZipFile(io.BytesIO(portable)) as z:
            require(z.testzip() is None and len(z.namelist()) == len(files), "ZIP check failed")
        assets = {base + "-windows.zip": portable, base + "-setup.exe": exe, tgz: plugin,
                  base + "-CHANGELOG.md": changelog, base + "-history.html": page}
        assets["SHA256SUMS.txt"] = "".join(f"{sha(b)}  {n}\n" for n, b in sorted(assets.items())).encode("ascii")
        require(command("git", "write-tree") == tree, "Staged content changed during build")
        output.mkdir()
        for name, blob in sorted(assets.items()):
            with (output / name).open("xb") as handle:
                handle.write(blob)
            print(name, len(blob), sha(blob))
        print(f"v{version}, {len(files)} Windows files, source tree {tree}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--staged", action="store_true", help="Allow a staged tree for pre-commit QA")
    options = parser.parse_args()
    try:
        build(options.output, options.staged)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit("Build stopped: " + str(exc))
