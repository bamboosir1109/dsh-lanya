"""Count excess lines in identical contiguous production code blocks.

Run from a Git checkout. A revision selects the committed tree, otherwise
measure working files, including untracked nonignored code. Ignore blank and
comment-only lines and leading/trailing whitespace. Each later line covered by
one or more duplicate windows counts once. Tests are reported separately.
"""
from collections import Counter
import io
import json
from pathlib import Path
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
EXTENSIONS = {".py", ".mjs", ".js", ".ps1", ".cmd", ".html", ".css", ".java"}
WIDTH = 10


def sources(revision):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(ROOT), *args])

    if revision:
        commit = git("rev-parse", "--verify", "--end-of-options", revision + "^{commit}").strip().decode()
        with zipfile.ZipFile(io.BytesIO(git("archive", "--format=zip", commit))) as tree:
            for name in sorted(tree.namelist()):
                if Path(name).suffix in EXTENSIONS:
                    yield name, tree.read(name)
    else:
        names = git("ls-files", "-co", "--exclude-standard", "-z").decode().split("\0")
        for name in sorted(set(names)):
            path = ROOT / name
            if path.suffix in EXTENSIONS and path.is_file():
                yield name, path.read_bytes()


def measure(revision=None):
    seen = set()
    totals = {"production": Counter(), "tests": Counter()}
    for name, raw in sources(revision):
        group = "tests" if name.startswith("tests/") else "production"
        counts = totals[group]
        rows = [line.strip() for line in raw.decode("utf-8-sig").splitlines()
                if line.strip() and not line.strip().startswith(("#", "//", "<!--", "/*", "* "))]
        counts["files"] += 1
        counts["lines"] += len(rows)
        covered = 0
        for i in range(len(rows) - WIDTH + 1):
            window = (group, *rows[i:i + WIDTH])
            if window in seen:
                counts["duplicate_lines"] += i + WIDTH - max(covered, i)
                covered = i + WIDTH
            seen.add(window)
    return totals


if __name__ == "__main__":
    print(json.dumps(measure(*sys.argv[1:]), indent=2))
