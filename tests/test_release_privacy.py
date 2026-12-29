"""Test release defaults, protected values and offline legacy chat isolation."""
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCAN = runpy.run_path(str(ROOT / "scripts/privacy-scan.py"))


class ReleasePrivacy(unittest.TestCase):
    def test_literal_variants_and_redacted_findings(self):
        term = "示例"
        variants = [term, r"\u793a\u4f8b", r"\\u793a\\u4f8b",
                    "[char]0x793A + [char]0x4f8b", "[Char]0x793a+[CHAR]0x4f8b"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.txt"
            for variant in variants:
                path.write_text(variant, encoding="utf16")
                findings = SCAN["scan_file"](path, [term])
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0][:2], ("block", "local-term"))
                self.assertNotIn(variant, repr(findings))
            path.write_bytes(b"\xff")
            self.assertEqual(SCAN["scan_file"](path, [])[0][1], "unreadable")

    def test_bad_local_denylists_do_not_silently_turn_off_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(SCAN["local_terms"](tmp), [])
            f = Path(tmp) / "privacy-terms.local.json"
            for bad in ('{"terms":"broken"}', "null", "{", "[]", '{"terms":[1]}'):
                f.write_text(bad, encoding="utf8")
                with self.assertRaises(ValueError):
                    SCAN["local_terms"](tmp)
            f.write_text('{"terms":["sample"]}', encoding="utf-8-sig")
            self.assertEqual(SCAN["local_terms"](tmp), ["sample"])

    def test_credential_patterns_and_safe_near_misses(self):
        for prefix in ("ghp_", "github_pat_", "sk-proj-", "Bearer ", "SESSDATA=", "bili_jct="):
            self.assertTrue(any(level == "block" for _, level, _ in SCAN["scan_line"](prefix + "x" * 30)))
        for value in ("Bearer {token}", "Authorization: Bearer <token>", "github_pat_" + "demo"):
            self.assertFalse(SCAN["scan_line"](value))

    def test_public_defaults_and_manifest(self):
        self.assertFalse((ROOT / "docs/cordis.patch.yml").exists())
        identity = json.loads((ROOT / "docs/config.example.json").read_text(encoding="utf8"))
        for field in ("adminQQ", "adminCall", "adminCallVariants", "botQQ", "adminBiliName",
                      "adminBiliUid", "fanGroupQQ", "novelTitle", "penNames", "botBiliName"):
            self.assertFalse(identity[field], field)
        manifest = json.loads((ROOT / "config/install-files.json").read_text(encoding="utf8"))
        self.assertEqual(len(manifest), len(set(x.casefold() for x in manifest)))
        for entry in manifest:
            self.assertTrue((ROOT / entry).is_file(), entry)
        prompt = (ROOT / "prompts/groupwatch.prompt.txt").read_text(encoding="utf8")
        self.assertEqual(set(re.findall(r"\{\{([A-Z_]+)\}\}", prompt)),
                         set("CHAR_NAME CONTEXT PEOPLE THREADS SPEAKERS MINE IDLE SINCE TRIGGER MEME_TAGS".split()))

    @unittest.skipUnless(shutil.which("powershell.exe"), "Windows PowerShell required")
    def test_legacy_chat_contexts_are_disjoint_and_not_logged(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            runtime = workspace / "napcat"
            role = workspace / "fixture"
            runtime.mkdir()
            role.mkdir()
            (role / "lanya-config.json").write_text('{"botQQ":"23"}', encoding="utf8")
            (runtime / "qq_observation.ps1").write_text("""
function Test-QqUnifiedMode { return $false }
function Get-ProjectWorkDir { Split-Path -Parent $PSScriptRoot }
function Get-ProjectDataDir { Join-Path (Get-ProjectWorkDir) 'fixture' }
""", encoding="ascii")
            (runtime / "qq_backend.ps1").write_text(
                "function Get-QqBackendConnection { return @{} }", encoding="ascii")
            (runtime / "agentchat.prompt.txt").write_text("{{TARGET}} {{CONTEXT}}", encoding="ascii")
            code = (ROOT / "scripts/agentchat.ps1").read_text(encoding="ascii")
            # Replace the real transport and DSH lookup in this isolated copy.
            stub = """function Invoke-NapCat([string]$action, $bodyObj) {
  if ($action -ne $env:EXPECTED_ACTION) { throw 'Wrong context' }
  return '{"retcode":0,"data":{"messages":[{"sender":{"user_id":23},"message":"PRIVATE_SAMPLE"}]}}'
}
"""
            code, replaced = re.subn(r"(?ms)^function Invoke-NapCat\(.*?^}\n", stub, code)
            self.assertEqual(replaced, 1)
            code = code.replace("foreach ($d in 'CDEFG')", "foreach ($d in @())")
            path = runtime / "fixture.ps1"
            path.write_text(code, encoding="ascii")
            for args, expected in [(["-TargetGroup", "45"], "get_group_msg_history"),
                                   (["-TargetQQ", "67"], "get_friend_msg_history"),
                                   (["-TargetQQ", "67", "-TargetGroup", "45"], "")]:
                reply = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                                        str(path), "-DryRun", *args], cwd=workspace, capture_output=True,
                                       env=dict(os.environ, EXPECTED_ACTION=expected), timeout=20)
                self.assertEqual(reply.returncode == 0, bool(expected), reply.stderr)
                self.assertNotIn(b"PRIVATE_SAMPLE", reply.stdout + reply.stderr)
            self.assertNotIn("PRIVATE_SAMPLE", (runtime / "agentchat.log").read_text(encoding="utf-8-sig"))
            self.assertEqual([p.name for p in runtime.glob("*.txt")], ["agentchat.prompt.txt"])


if __name__ == "__main__":
    unittest.main()
