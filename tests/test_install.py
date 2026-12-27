"""Install into disposable directories; never start the system or touch live data."""
import json
import pathlib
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
             str(REPO / "install.ps1"), "-Target", str(self.target), *args],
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


if __name__ == "__main__":
    unittest.main()
