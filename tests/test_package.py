"""Validate the shipped package without running package lifecycle scripts."""
import json
import os
import pathlib
import shutil
import subprocess
import unittest


REPO = pathlib.Path(__file__).resolve().parents[1]


class PackageTests(unittest.TestCase):
    def test_entry_and_bundle_target_this_plugin(self):
        package = json.loads((REPO / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["main"], "plugin/lib/index.js")
        self.assertEqual(package["exports"]["."], "./plugin/lib/index.js")
        self.assertTrue((REPO / package["main"]).is_file())
        patch = (REPO / package["dsh"]["bundle"]["patch"]).read_text(encoding="utf-8")
        active = "\n".join(line for line in patch.splitlines() if not line.lstrip().startswith("#"))
        self.assertIn("- insert:", active)
        self.assertIn("name: dsh-lanya", active)
        for unrelated in ("dsh-onebot", "dsh-memento", "agent-default-model", "accessToken"):
            self.assertNotIn(unrelated, active)

    def test_pack_includes_runtime_and_excludes_local_artifacts(self):
        npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
        if not npm:
            self.skipTest("npm is not available")
        result = subprocess.run(
            [npm, "pack", "--dry-run", "--ignore-scripts", "--json"], cwd=REPO,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        paths = {entry["path"] for entry in json.loads(result.stdout)[0]["files"]}
        required = {
            "scripts/computer_window.py", "scripts/computer_navigation.py", "tests/test_computer_window.py",
            "scripts/computer_draft.py", "tests/test_computer_draft.py",
            "scripts/computer_display.py", "tests/test_computer_display.py", "scripts/computer_sky.mjs",
            "scripts/computer_bench.py", "scripts/computer_controls.py", "scripts/computer_probes.py",
            "scripts/persona_bridge.py", "scripts/persona_runtime.mjs", "scripts/persona_service.py",
            "docs/PERSONA.md", "tests/test_computer_bench.py", "tests/test_persona_runtime.mjs",
            "tests/persona_node_e2e.mjs",
            "scripts/panel_runtime.py", "tests/test_panel_runtime.py",
            "scripts/life_executor.py", "scripts/life_state.py", "scripts/life_guard.py", "scripts/life_reader.py",
            "scripts/life_android.py", "scripts/life_browser.py", "scripts/life_board.py", "scripts/life_desktop.py", "scripts/life_panel.py",
            "scripts/life_surface.py", "tests/test_life_surface.py",
            "scripts/life_brief.py", "tests/test_life_executor.py", "tests/test_life_android.py",
            "tests/test_life_desktop.py", "tests/test_life_panel.py", "tests/test_life_browser.py", "tests/test_life_state.py",
            "tests/leisure_pressure.mjs", "tests/fixtures/native_idle_wake/native-v03.mjs",
            "scripts/memory_metadata.py", "scripts/memory_presentation.py", "scripts/narrative_diary.py",
            "scripts/patch_memento_metadata.py", "plugin/lib/memento-metadata.mjs", "plugin/lib/narrative-diary.js",
            "tests/test_memory_metadata.py", "tests/test_memory_presentation.py", "tests/test_memory_retrieval.py",
            "tests/test_narrative_diary.py", "tests/test_narrative_diary.mjs", "tests/test_scoped_memory_events.mjs",
            "tests/test_patch_memento_metadata.py", "tests/test_memento_metadata.mjs", "tests/test_diary_bundle.py",
            "scripts/voice_status.py", "tests/test_voice_status.py",
            "scripts/bili_social_backend.py", "scripts/bili_video_content.py", "scripts/patch_bili_content.py",
            "tests/fixtures/bili_video_content/observed.json",
            "tests/fixtures/bili_main/v1-main-agent.js", "tests/fixtures/bili_main/frames-registration.js",
            "tests/fixtures/bili_main/LICENSE", "tests/fixtures/bili_main/README.md",
            "plugin/lib/index.js", "plugin/lib/runtime.js", "cordis.patch.yml", "install.ps1",
            "plugin/lib/panel-service-bridge.js",
            "server/panel-server.py", "server/meme_sources.py", "server/make_snapshots.py",
            "scripts/project_conf.py", "scripts/project_conf.ps1", "scripts/mind.py",
            "panel/panel.html", "panel/phone.html", "panel/theme-light.css",
            "games/2048/index.html", "games/2048/game.js", "games/2048/app.js",
            "docs/INSTALL.md", "docs/ARCHITECTURE.md", "docs/MAINTENANCE.md", "docs/LIMITATIONS.md",
            "docs/config.example.json", "docs/persona.example.md",
            "docs/ROADMAP.md", "docs/MEMORY.md", "docs/ANDROID.md", "docs/LEISURE.md", "docs/DECISIONS.md",
            "docs/DEVLOG.md", "scripts/patch_onebot_autonomy.py",
            "plugin/lib/decision-policy.js", "plugin/lib/onebot-policy-adapter.js",
            "plugin/lib/observation-queue.js", "plugin/lib/observation-producer.js",
            "plugin/lib/qq-inbox-recovery.js", "scripts/patch_onebot_live_inbox.py",
            "tests/test_onebot_live_inbox.mjs", "tests/friend_inbox.mjs", "tests/test_patch_onebot_live_inbox.py",
            "tests/test_qq_inbox_recovery.mjs", "tests/sdk_inbox.mjs",
            "scripts/androidd.py", "scripts/android_panel.py", "scripts/memory_context.py",
            "scripts/panel_activity.py", "scripts/panel_record_files.py",
            "scripts/panel_read_cache.py", "scripts/panel_health.py",
            "tests/test_panel_read_cache.py", "tests/test_panel_health.py",
            "scripts/activity_journal.py", "tests/test_activity_journal.py",
            "scripts/panel_autonomy.py", "scripts/budget_runtime.py",
            "scripts/budget_reports.py", "scripts/budget-native-report.mjs", "tests/test_budget_reports.py",
            "scripts/main_agent_watch.py", "tests/test_main_agent_watch.py", "tests/test_scheduler_marker.mjs",
            "tests/test_panel_activity.py", "tests/test_panel_record_views.py",
            "tests/test_panel_record_files.py", "tests/test_panel_snapshots.py", "tests/test_panel_records.mjs",
            "tests/fixtures/onebot_policy/lib/bridge.js", "tests/fixtures/onebot_policy/package.json",
            "plugin/lib/memento-history.mjs", "scripts/patch_memento_history.py",
            "scripts/memory_native_history.py",
            "tests/fixtures/memento_native_0_5_23/lib/store.mjs",
            "tests/fixtures/memento_native_0_5_23/lib/protocol.mjs",
            "tests/native_sources.py", "scripts/reply_worker.py", "tests/test_reply_performance.mjs",
            "tests/bench_reply_path.mjs", "tests/measure_duplicates.py",
            "tests/fixtures/memento_native_0_5_23/LICENSE.md",
            "tests/fixtures/memento_native_0_5_23/THIRD_PARTY_NOTICES.md",
            "scripts/patch_onebot_replay.py",
            "tests/fixtures/onebot_egress/lib/replay.js",
            "tests/fixtures/onebot_replay/run-case.mjs",
            "tests/fixtures/onebot_replay/LICENSE",
            "scripts/patch_memento_recall_scope.py", "plugin/lib/memento-recall-scope.mjs",
            "scripts/patch_onebot_egress.py", "plugin/lib/qq-egress.js",
            "scripts/patch_onebot_egress_activity.py", "tests/test_patch_onebot_egress_activity.py",
            "tests/test_qq_egress_activity.mjs", "tests/test_autonomy_sharing_guide.mjs",
            "tests/fixtures/onebot_egress/qq-egress-images-v1.js",
            "tests/fixtures/memento_native_0_5_23/index.mjs",
            "tests/fixtures/memento_native_0_5_23/lib/extract.mjs",
            "tests/fixtures/onebot_egress/lib/bridge.js",
            "tests/fixtures/onebot_egress/lib/inbound.js",
            "tests/fixtures/onebot_egress/lib/outbound.js",
            "tests/fixtures/onebot_egress/native-host.mjs",
            "tests/fixtures/onebot_egress/provenance.json",
            "tests/fixtures/onebot_egress/LICENSE",
            "plugin/lib/meme-qq-picker.mjs", "scripts/patch_meme_qq_picker.py",
            "tests/test_meme_qq_format.mjs",
            "tests/fixtures/meme_qq_picker/index.js", "tests/fixtures/meme_qq_picker/memes.js",
            "tests/fixtures/meme_qq_picker/bridge.edits.json", "tests/fixtures/meme_qq_picker/provenance.json",
            "tests/fixtures/meme_qq_picker/LICENSE", "tests/fixtures/meme_qq_picker/onebot/LICENSE",
            "tests/fixtures/meme_qq_picker/sdk/cordis/index.js", "tests/fixtures/meme_qq_picker/sdk/cordis/LICENSE",
            "tests/fixtures/meme_qq_picker/sdk/cosmokit/index.js", "tests/fixtures/meme_qq_picker/sdk/cosmokit/LICENSE",
            "tests/fixtures/meme_qq_picker/sdk/provenance.json",
            "tests/fixtures/qq_expression_media/fence.js", "tests/fixtures/qq_expression_media/provenance.json",
            "tests/fixtures/qq_expression_media/LICENSE",
        }
        self.assertFalse(required - paths, "Missing packaged runtime files: " + repr(required - paths))
        self.assertNotIn("docs/cordis.patch.yml", paths)
        for path in paths:
            self.assertNotIn("__pycache__", path)
            self.assertFalse(path.endswith((".pyc", ".log", ".local.json", ".lock")), path)


if __name__ == "__main__":
    unittest.main()
