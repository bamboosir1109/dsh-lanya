"""Check a reviewed main commit. Only --publish FULL_SHA can update origin."""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
MAIN = "refs/heads/main"
VERSION = r"(\d+)\.(\d+)\.(\d+)(?:-dev\.(\d+))?"
PAGES = ("README.md", "CHANGELOG.md", "docs/DEVLOG.md", "docs/index.html")


class Refused(Exception):
    pass


def require(ok, message):
    if not ok:
        raise Refused(message)


def run(*args):
    # Avoid echoing remote URLs, credentials or findings into public logs.
    result = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=180,
                            env=dict(os.environ, GIT_NO_REPLACE_OBJECTS="1"))
    require(result.returncode == 0, f"{Path(args[0]).name} {args[1]} failed. Inspect locally before retrying.")
    return result.stdout.decode("utf-8", errors="replace").rstrip("\n")


def git(*args):
    return run("git", *args)


def key(version):
    match = re.fullmatch(VERSION, version)
    require(match, "Expected X.Y.Z or X.Y.Z-dev.N.")
    major, minor, patch, preview = match.groups()
    return int(major), int(minor), int(patch), preview is None, int(preview or 0)


def version_at(commit):
    return json.loads(git("show", commit + ":package.json"))["version"]


def check_version(previous, head):
    version = version_at(head)
    require(key(version) > key(version_at(previous)) or previous == head,
            "Bump package.json above origin/main.")
    for page in PAGES:
        marker = re.search(r"\bv" + VERSION + r"\b", git("show", head + ":" + page))
        require(marker and marker.group(0) == "v" + version, f"Update the current version in {page}.")
    return version


def check_files(version):
    run(sys.executable, "-B", "scripts/privacy-scan.py")
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    require(npm, "Install npm to check the package.")
    package, = json.loads(run(npm, "pack", "--dry-run", "--ignore-scripts", "--json"))
    files = {entry["path"] for entry in package["files"]}
    tracked = set(git("ls-files", "-z").split("\0"))
    require(package["version"] == version and files <= tracked and
            {"package.json", "README.md", "plugin/lib/index.js", "cordis.patch.yml"} <= files,
            "Package contains untracked files, the wrong version or missing entry points.")
    require(not any(re.search(r"(^|/)\.env($|\.)|\.(log|sqlite3?|db|key|pem|jsonl|local\.json)$",
                              path, re.I) for path in files), "Review local data in the package.")
    print(f"Checked privacy patterns and {len(files)} package files. Review the diff and images manually.")


def remote(refs):
    output = git("ls-remote", "--symref", "origin", "HEAD", *refs)
    values = {ref: sha for sha, ref in (line.split("\t") for line in output.splitlines())}
    require(f"ref: {MAIN}\tHEAD" in output.splitlines(), "origin must use main as its default branch.")
    require(all(ref in values for ref in refs), "Missing remote branch. No branches will be created.")
    return {ref: values[ref] for ref in refs}


def check_push(targets, previous):
    # Fetch and receive can advertise different refs. A hidden preview looks
    # like a new branch to git push even when git ls-remote can read it.
    specs = [sha + ":" + ref for ref, sha in targets.items()]
    args = ("push", "--atomic", "--no-follow-tags", "origin", *specs)
    report = git("push", "--porcelain", "--dry-run", *args[1:])
    changes = {}
    for line in report.splitlines():
        fields = line.split("\t")
        if len(fields) == 3:
            kind, spec, _ = fields
            changes[spec] = kind
    allowed = {sha + ":" + ref: "=" if previous[ref] == sha else " "
               for ref, sha in targets.items()}
    require(changes == allowed, "Unexpected receive-side references. Check branch visibility on origin.")
    return args


def local(also):
    require(git("branch", "--show-current") == "main", "Integrate reviewed changes on main first.")
    require(not git("status", "--porcelain=v1", "--untracked-files=all"), "Commit reviewed files first.")
    targets = {MAIN: git("rev-parse", "HEAD")}
    if also:
        ref = "refs/heads/" + also
        git("check-ref-format", ref)
        require(ref != MAIN, "Choose a separate preview branch.")
        targets[ref] = git("rev-parse", "--verify", ref)
        require(git("rev-parse", ref + "^{tree}") == git("rev-parse", "HEAD^{tree}"),
                "Preview and main must have identical file trees.")
        git("merge-base", "--is-ancestor", targets[MAIN], targets[ref])
    return targets


def inspect_range(before, after, omit=()):
    if before == after:
        return
    # Both the new author and committer identities are public on GitHub.
    try:
        git("merge-base", "--is-ancestor", before, after)
    except Refused as exc:
        raise Refused("Fetch origin and integrate its latest changes before publishing.") from exc
    try:
        git("diff", "--no-ext-diff", "--check", before, after)
    except Refused as exc:
        raise Refused(f"Check whitespace with git diff --check {before} {after}.") from exc
    revisions = (after, "--not", before, *omit)
    identities = git("log", "--format=%ae%n%ce", *revisions).splitlines()
    require(all(re.fullmatch(r"[\w.+-]+@users\.noreply\.github\.com", email) for email in identities),
            "New commits must use GitHub private email addresses for author and committer.")
    # A secret added and then deleted in a later commit still ships in Git history.
    scanner = runpy.run_path(str(ROOT / "scripts/privacy-scan.py"))
    terms = scanner["local_terms"](str(ROOT))
    messages = git("log", "--format=%B", *revisions)
    patches = git("log", "--format=", "--no-ext-diff", "--no-textconv",
                  "--diff-merges=first-parent", "-p", "-U0", *revisions)
    for line in messages.splitlines() + [s[1:] for s in patches.splitlines() if s.startswith("+")]:
        require(not any(level == "block" for _, level, _ in scanner["scan_line"](line)) and
                not scanner["matches_terms"](line, terms), "Privacy pattern found in outgoing history.")


def publish(also=None, expected=None):
    urls = git("remote", "get-url", "--all", "origin").splitlines()
    require(len(urls) == 1 and urls == git("remote", "get-url", "--push", "--all", "origin").splitlines(),
            "Use one matching origin fetch and push destination.")
    targets = local(also)
    head = targets[MAIN]
    require(expected is None or expected == head, "Pass the exact reviewed main commit ID.")
    previous = remote(targets)
    for ref, sha in targets.items():
        inspect_range(previous[ref], sha, () if ref == MAIN else (head,))
    version = check_version(previous[MAIN], head)
    check_files(version)
    for ref, sha in targets.items():
        print(f"{ref}   {previous[ref][:10]} -> {sha}")
    print(f"v{version}   tree {git('rev-parse', head + '^{tree}')}")
    if previous == targets:
        print("Already verified on origin.")
        return
    push_args = check_push(targets, previous)
    if expected is None:
        print("Preview only. After review, use --publish with the full main commit ID.")
        return
    require(local(also) == targets and remote(targets) == previous,
            "References changed during checks. Fetch and review again.")
    try:
        git(*push_args)
    except (Refused, subprocess.TimeoutExpired):
        print("Push did not report success. Reading origin without retrying.", file=sys.stderr)
    require(remote(targets) == targets, "Remote verification failed. Inspect origin before retrying.")
    print("Verified all requested remote commit IDs.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--also", metavar="BRANCH", help="Atomically include an existing matching preview.")
    parser.add_argument("--publish", metavar="FULL_SHA", help="Push the reviewed main commit.")
    args = parser.parse_args()
    try:
        publish(args.also, args.publish)
    except (Refused, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        print("Stopped:", exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
