"""Install into disposable directories; never start the system or touch live data."""
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest


REPO = pathlib.Path(__file__).resolve().parents[1]


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="lanya-install-")
        self.addCleanup(self.cleanup_temp)
        self.target = pathlib.Path(self.temp.name) / "workspace with spaces"

    def cleanup_temp(self):
        # Check the exact disposable root before recursively removing fixtures.
        root = pathlib.Path(self.temp.name).resolve()
        self.assertEqual(root.parent, pathlib.Path(tempfile.gettempdir()).resolve())
        self.assertTrue(root.name.startswith("lanya-install-"))
        self.temp.cleanup()

    def install(self, *args, ok=True):
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             str(getattr(self, "package", REPO) / "install.ps1"), "-Target", str(self.target), *args],
            cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60,
        )
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
        return result

    def test_fresh_install_whatif_and_force_protection(self):
        role = "role with spaces"
        self.install("-DataDir", role, "-WhatIf")
        self.assertFalse(self.target.exists())
        self.install("-DataDir", role)
        runtime = self.target / "napcat"
        data = self.target / role
        self.assertFalse((data / "activities.json").exists())
        for relative in ("lanya-panel-server.py", "make_snapshots.py", "meme_sources.py",
                         "project_conf.py", "project_conf.ps1", "mind.py", "groupwatch.prompt.txt",
                         "budget_runtime.py", "budget_reports.py", "budget-native-report.mjs", "panel_autonomy.py",
                         "panel_activity.py", "activity_journal.py", "life_executor.py", "life_android.py",
                         "life_state.py", "life_brief.py", "life_browser.py", "life_surface.py", "life_board.py", "life_guard.py",
                         "computer_display.py", "computer_draft.py", "computer_window.py", "computer_navigation.py", "computer_sky.py", "computer_sky.mjs",
                         "computer_bench.py", "computer_controls.py", "computer_probes.py",
                         "persona_bridge.py", "persona_runtime.mjs", "persona_service.py",
                         "life_reader.py", "life_desktop.py", "life_panel.py"):
            self.assertTrue((runtime / relative).is_file(), relative)
        for name in ("lanya-panel.html", "theme-light.css", "phone.html"):
            self.assertTrue((data / "made" / name).is_file(), name)
        for name in ("index.html", "game.js", "app.js"):
            self.assertEqual((data / "made" / "2048" / name).read_bytes(),
                             (REPO / "games" / "2048" / name).read_bytes())
        project = self.target / "config" / "project.json"
        settings = json.loads(project.read_text(encoding="utf-8-sig"))
        self.assertEqual(settings["dataDirName"], role)
        settings["panelPort"] = 23456
        project.write_text(json.dumps(settings), encoding="utf-8")
        protected = [project, runtime / "persona.md", data / "lanya-config.json",
                     data / "lanya-tunables.json", data / "activities.json", data / "leisure.sqlite3"]
        for path in protected[1:]:
            path.write_text("local sentinel content\n", encoding="utf-8")
        before = {path: path.read_bytes() for path in protected}
        program = runtime / "mind.py"
        program.write_text("local program marker\n", encoding="utf-8")
        self.install()
        self.assertEqual(program.read_text(), "local program marker\n")
        self.install("-Force")
        self.assertEqual(program.read_bytes(), (REPO / "scripts" / "mind.py").read_bytes())
        for path, value in before.items():
            self.assertEqual(path.read_bytes(), value, str(path))

    def test_existing_legacy_configuration_and_persona_are_preserved(self):
        role = "legacy-role"
        runtime = self.target / "napcat"
        legacy_project = runtime / "config" / "project.json"
        legacy_project.parent.mkdir(parents=True)
        legacy_project.write_text(json.dumps({"dataDirName": role}), encoding="utf-8")
        data = self.target / role
        data.mkdir()
        persona = data / (role + "-\u4eba\u8bbe\u6b63\u6587.md")
        persona.write_text("existing persona", encoding="utf-8")
        identity = data / "dafeiyu-config.json"
        identity.write_text("existing identity", encoding="utf-8")
        self.install("-Force")
        self.assertEqual(persona.read_text(), "existing persona")
        self.assertEqual(identity.read_text(), "existing identity")
        self.assertFalse((runtime / "persona.md").exists())
        self.assertFalse((data / "lanya-config.json").exists())
        self.assertFalse((self.target / "config" / "project.json").exists())
        self.install("-DataDir", "different-role", ok=False)

    def test_unicode_data_name_is_persisted_and_installed(self):
        role = "role-\u6d4b\u8bd5"
        self.install("-DataDir", role)
        project = json.loads((self.target / "config" / "project.json").read_text(encoding="utf-8"))
        self.assertEqual(project["dataDirName"], role)
        self.assertTrue((self.target / role / "made" / "lanya-panel.html").is_file())

    def test_invalid_data_directory_fails_before_writes(self):
        for role in ("../outside", "napcat", "snowluma", "SNOWLUMA", "config", "CON", "NUL.txt"):
            with self.subTest(role=role):
                self.install("-DataDir", role, ok=False)
                self.assertFalse(self.target.exists())

    def test_explicit_initial_backend_and_whatif_do_not_install_vendor_or_rewrite_local_choice(self):
        self.install('-QQBackend', 'snowluma', '-WhatIf')
        self.assertFalse(self.target.exists())
        self.install('-QQBackend', 'snowluma')
        project = self.target / 'config/project.json'
        original = project.read_bytes()
        self.assertEqual(json.loads(original)['qqBackend']['provider'], 'snowluma')
        self.assertFalse((self.target / 'snowluma').exists())
        self.assertTrue((self.target / 'napcat/qq_backend.py').is_file())
        self.assertTrue((self.target / 'napcat/qq-backend-heal.ps1').is_file())
        self.assertTrue((self.target / json.loads(original)['dataDirName'] / 'made/qq-backend.js').is_file())
        self.install('-QQBackend', 'napcat', '-Force', ok=False)
        self.assertEqual(project.read_bytes(), original)
        self.install('-Force')
        self.assertEqual(project.read_bytes(), original)


    def sandbox_package(self):
        package = self.target.parent / "portable"
        files = ["package.json", "install.ps1", "config/project.json", "config/install-files.json",
                 "docs/persona.example.md", "docs/config.example.json", "docs/tunables.example.json",
                 "games/2048/index.html", "games/2048/app.js", "games/2048/game.js",
                 "skills/lanya-mobile-gui/SKILL.md", "skills/lanya-mobile-gui/references/qq.md",
                 "skills/lanya-mobile-gui/references/meituan.md"]
        files += json.loads((REPO / "config/install-files.json").read_text(encoding="utf-8"))
        for path in files:
            target = package / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / path, target)
        self.package = package
        return package

    def test_release_allowlist_rejects_missing_inputs_before_writing(self):
        package = self.sandbox_package()
        (package / "games/2048/app.js").unlink()
        self.install("-WhatIf", ok=False)
        self.install("-Force", ok=False)
        self.assertFalse(self.target.exists())

    def test_unchanged_upgrade_preserves_mtime_and_ignores_scratch_files(self):
        package = self.sandbox_package()
        self.target /= "demo [isolated] 中文"
        (package / "prompts/not-for-install.txt").write_text("temporary", encoding="utf8")
        report = json.loads(self.install("-WhatIf", "-Report").stdout)
        self.assertTrue(report["preview"])
        self.assertGreater(report["created"], 0)
        self.assertFalse(self.target.exists())
        fresh = json.loads(self.install("-Report").stdout)
        self.assertEqual(fresh["copied"], report["created"])
        self.assertEqual(fresh["role"], "character")
        self.assertFalse((self.target / "napcat/not-for-install.txt").exists())
        program = self.target / "napcat/mind.py"
        os.utime(program, (1000000000, 1000000000))
        stamp = program.stat().st_mtime_ns
        report = json.loads(self.install("-Force", "-Report").stdout)
        self.assertEqual(report["copied"], 0)
        self.assertEqual(report["protected"], 4)
        self.assertEqual(report["unchanged"] + report["protected"], fresh["copied"])
        self.assertEqual(program.stat().st_mtime_ns, stamp)
        identity = json.loads((self.target / "character/lanya-config.json").read_text(encoding="utf8"))
        self.assertEqual(identity["adminQQ"], [])
        self.assertFalse(identity["botQQ"] or identity["adminCall"])

    def test_late_directory_conflict_fails_before_earlier_programs_change(self):
        program = self.target / "napcat/mind.py"
        program.parent.mkdir(parents=True)
        program.write_bytes(b"original")
        (self.target / "test/made/2048/app.js").mkdir(parents=True)
        self.install("-DataDir", "test", "-Force", ok=False)
        self.assertEqual(program.read_bytes(), b"original")
        self.assertFalse((program.parent / "lanya-panel-server.py").exists())
        self.assertFalse((self.target / "config/project.json").exists())

    def test_unconfigured_older_workspace_needs_an_explicit_data_directory(self):
        (self.target / "napcat").mkdir(parents=True)
        self.install("-Force", ok=False)
        self.assertFalse((self.target / "character").exists())
        self.install("-Force", "-DataDir", "kept")
        self.assertTrue((self.target / "kept/made/lanya-panel.html").is_file())

    def test_partial_project_retains_compatibility_directory(self):
        project = self.target / "config/project.json"
        project.parent.mkdir(parents=True)
        project.write_bytes(b'{"panelPort": 1234}')
        result = self.install("-Report", "-WhatIf")
        self.assertEqual(json.loads(result.stdout)["role"], "\u5927\u80a5\u9c7c")
        self.assertEqual(project.read_bytes(), b'{"panelPort": 1234}')

    def test_explicit_migration_keeps_legacy_files_and_does_not_overwrite_current(self):
        role = self.target / "legacy"
        role.mkdir(parents=True)
        old = role / "dafeiyu-config.json"
        old.write_bytes(b'{"adminQQ":["123"]}')
        active = role / "lanya-config.json"
        plan = json.loads(self.install("-DataDir", "legacy", "-Report", "-WhatIf", "-CopyLegacySettings").stdout)
        self.assertEqual((plan["legacy"], plan["migrations"]), (1, 1))
        self.assertFalse(active.exists())
        old.write_bytes(b'{"adminQQ":["456"]}')
        self.install("-DataDir", "legacy", "-CopyLegacySettings", "-ExpectedPlan", plan["plan"], ok=False)
        self.assertFalse(active.exists())
        self.assertFalse((self.target / "napcat").exists())
        self.install("-DataDir", "legacy", "-CopyLegacySettings")
        self.assertEqual(old.read_bytes(), active.read_bytes())
        self.assertEqual(old.read_bytes(), b'{"adminQQ":["456"]}')
        active.write_bytes(b'{"adminQQ":[]}')
        self.install("-CopyLegacySettings", "-Force")
        self.assertEqual(active.read_bytes(), b'{"adminQQ":[]}')
        self.assertEqual(old.read_bytes(), b'{"adminQQ":["456"]}')

    def test_migration_refuses_invalid_legacy_file_before_writing(self):
        role = self.target / "legacy"
        role.mkdir(parents=True)
        (role / "dafeiyu-config.json").write_bytes(b"bad json")
        self.install("-DataDir", "legacy", "-CopyLegacySettings", ok=False)
        self.assertFalse((self.target / "napcat").exists())
        self.assertFalse((role / "lanya-config.json").exists())

    def test_bad_program_path_or_duplicate_manifest_entry_is_rejected(self):
        manifest = self.sandbox_package() / "config/install-files.json"
        clean = json.loads(manifest.read_text(encoding="utf8"))
        for name in ("scripts/../install.ps1", clean[1], "prompts/work.json"):
            with self.subTest(name=name):
                manifest.write_text(json.dumps(clean + [name]), encoding="utf8")
                self.install("-Force", ok=False)
                self.assertFalse(self.target.exists())

    @unittest.skipUnless(os.name == "nt", "Windows sharing modes required")
    def test_locked_file_rolls_back_committed_files_and_preserves_user_data(self):
        self.install("-DataDir", "role")
        runtime = self.target / "napcat"
        first = self.target / "role/made/lanya-panel.html"
        late = self.target / "role/made/2048/game.js"
        first.write_bytes(b"before update")
        late.write_bytes(b"locked")
        protected = runtime / "persona.md"
        protected.write_bytes(b"mine")
        with late.open("rb"):
            self.install("-Force", ok=False)
        self.assertEqual(first.read_bytes(), b"before update")
        self.assertEqual(late.read_bytes(), b"locked")
        self.assertEqual(protected.read_bytes(), b"mine")
        self.assertFalse(list(self.target.rglob("*.new")))
        self.assertFalse(list(self.target.rglob("*.original")))
        self.install("-Force")
        self.assertEqual(first.read_bytes(), (REPO / "panel/panel.html").read_bytes())


if __name__ == "__main__":
    unittest.main()
