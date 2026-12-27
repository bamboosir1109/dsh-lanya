"""Local Git integration tests. No GitHub credentials or network are used."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import publish_main as pm


class Publishing(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.remote = self.root / "origin.git"
        self.checkout = self.root / "local"
        self.checkout.mkdir()
        scanner = pm.ROOT / "scripts/privacy-scan.py"
        (self.checkout / "scripts").mkdir()
        shutil.copy(scanner, self.checkout / "scripts")
        self.enter(patch.object(pm, "ROOT", self.checkout))
        self.enter(patch.dict(os.environ, {k: v for k, v in os.environ.items()
                                          if not k.startswith("GIT_")}, clear=True))
        self.git("init", "-q", "-b", "main")
        self.git("init", "--bare", "-q", "-b", "main", str(self.remote))
        self.git("config", "user.name", "Test Contributor")
        self.git("config", "user.email", "test" + "@users.noreply.github.com")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.autocrlf", "false")
        self.git("remote", "add", "origin", str(self.remote))
        self.write("plugin/lib/index.js", "export default {}")
        self.write("cordis.patch.yml", "{}")
        self.release(1)
        self.original = self.commit()
        self.git("branch", "preview")
        self.git("push", "-q", "origin", "main", "preview")

    def enter(self, context):
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.checkout,
                                       stderr=subprocess.PIPE).decode().strip()

    def write(self, path, content):
        p = self.checkout / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content + "\n", encoding="utf-8", newline="\n")

    def release(self, number):
        version = "1.0.0-dev." + str(number)
        self.write("package.json", json.dumps({"name": "example", "version": version}))
        for path in pm.PAGES:
            self.write(path, "Current v" + version)

    def commit(self):
        self.git("add", "--", ".")
        self.git("commit", "-qm", "Synthetic test change")
        return self.git("rev-parse", "HEAD")

    def check_origin(self, main=None, preview=None):
        self.assertEqual(self.git("--git-dir", str(self.remote), "rev-parse", "main"), main or self.original)
        self.assertEqual(self.git("--git-dir", str(self.remote), "rev-parse", "preview"), preview or self.original)

    def test_dry_run_paired_publish_and_idempotent_readback(self):
        self.release(2)
        target = self.commit()
        self.git("switch", "-q", "preview")
        self.git("merge", "-q", "--no-ff", "main", "-m", "Synthetic preview")
        preview = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", "main")
        pm.publish("preview")
        self.check_origin()
        pm.publish("preview", target)
        pm.publish("preview", target)
        self.check_origin(target, preview)

    def test_hidden_preview_stops_before_any_write(self):
        self.release(2)
        target = self.commit()
        self.git("switch", "-q", "preview")
        self.git("merge", "-q", "--ff-only", "main")
        self.git("switch", "-q", "main")
        self.git("--git-dir", str(self.remote), "config", "receive.hideRefs", "refs/heads/preview")
        with self.assertRaisesRegex(pm.Refused, "receive-side references"):
            pm.publish("preview", target)
        self.check_origin()

    def test_no_fallback_when_server_does_not_support_atomic_push(self):
        self.release(2)
        target = self.commit()
        self.git("switch", "-q", "preview")
        self.git("merge", "-q", "--ff-only", "main")
        self.git("switch", "-q", "main")
        self.git("--git-dir", str(self.remote), "config", "receive.advertiseAtomic", "false")
        with self.assertRaises(pm.Refused):
            pm.publish("preview", target)
        self.check_origin()

    def test_lost_acknowledgement_reads_back_without_resending(self):
        self.release(2)
        target = self.commit()
        actual_git = pm.git
        attempts = []

        def lose_ack(*args):
            result = actual_git(*args)
            if args[0] == "push" and "--dry-run" not in args:
                attempts.append(args)
                raise pm.Refused("Synthetic connection lost")
            return result

        with patch.object(pm, "git", lose_ack):
            pm.publish(expected=target)
        self.assertEqual(len(attempts), 1)
        self.check_origin(target)

    def test_missing_bump_inconsistent_page_and_main_only(self):
        self.write("guide.md", "A change")
        with self.assertRaisesRegex(pm.Refused, "Bump"):
            pm.publish(expected=self.commit())
        self.release(2)
        self.write("docs/index.html", "Current v1.0.0-dev.1")
        with self.assertRaisesRegex(pm.Refused, "docs/index.html"):
            pm.publish(expected=self.commit())
        self.check_origin()
        self.release(2)
        target = self.commit()
        pm.publish(expected=target)
        self.check_origin(target)

    def test_dirty_work_wrong_head_branch_and_tree(self):
        self.release(2)
        with self.assertRaisesRegex(pm.Refused, "Commit reviewed"):
            pm.publish()
        target = self.commit()
        with self.assertRaisesRegex(pm.Refused, "exact reviewed"):
            pm.publish(expected=self.original)
        with self.assertRaisesRegex(pm.Refused, "identical file trees"):
            pm.publish("preview", target)
        self.git("switch", "-q", "preview")
        with self.assertRaisesRegex(pm.Refused, "on main first"):
            pm.publish()
        self.check_origin()

    def test_upstream_moved(self):
        self.git("switch", "-qc", "peer")
        self.write("guide.md", "A change on origin")
        upstream = self.commit()
        self.git("push", "-q", "origin", "peer:main")
        self.git("switch", "-q", "main")
        self.release(2)
        with self.assertRaises(pm.Refused):
            pm.publish(expected=self.commit())
        self.check_origin(upstream)

    def test_identity_and_removed_private_content(self):
        self.release(2)
        self.write("example.txt", "private" + "@example.invalid")
        self.commit()
        self.write("example.txt", "Removed")
        with self.assertRaisesRegex(pm.Refused, "outgoing history"):
            pm.publish(expected=self.commit())
        self.git("config", "user.email", "private" + "@example.invalid")
        self.release(3)
        with self.assertRaisesRegex(pm.Refused, "private email"):
            pm.publish(expected=self.commit())
        self.check_origin()

    def test_version_order(self):
        ordered = ["1.0.0-dev.9", "1.0.0-dev.10", "1.0.0", "1.0.1-dev.1"]
        self.assertEqual(ordered, sorted(reversed(ordered), key=pm.key))


if __name__ == "__main__":
    unittest.main()
