"""Release-specific tests. They do not publish or contact a running profile."""
import io
import json
from pathlib import Path
import re
import unittest
import zipfile

import build_release as build

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


def version():
    return json.loads((ROOT / "package.json").read_bytes())["version"]


def history():
    return build.history((ROOT / "CHANGELOG.md").read_text(encoding="utf8"),
                         (DOCS / "DEVLOG.md").read_text(encoding="utf8"),
                         (ROOT / "tools/history.html").read_text(encoding="utf8"), version())


class PublicRelease(unittest.TestCase):
    def test_preserve_every_version_including_first_development_series(self):
        page = history().decode()
        numbers = re.findall(r'<details id="v([^"]+)"', page)
        self.assertEqual(numbers[0], version())
        self.assertEqual(numbers[-1], "0.1.0")
        self.assertIn("1.3.6", numbers)
        series = [v for v in numbers if v.startswith("1.4.0-dev.")]
        self.assertEqual(series, [f"1.4.0-dev.{i}" for i in range(347, 0, -1)])
        self.assertEqual(len(set(numbers)), len(numbers))

    def test_history_escapes_data_and_rejects_omissions(self):
        payload = '## v2.0.0\n\n</pre><script>alert(1)</script>'
        markup = build.history(payload, "", "@ENTRIES@", "2.0.0")
        self.assertNotIn(b"<script>", markup)
        self.assertIn(b"&lt;script&gt;", markup)
        for bad in ("", payload + "\n" + payload, payload + "\n## 1.9.9\nentry", "## v2.0.0\n"):
            with self.assertRaises(ValueError):
                build.history(bad, "", "@ENTRIES@", "2.0.0")

    def test_release_assets_have_unambiguous_versioned_links(self):
        readme = (ROOT / "README.md").read_text(encoding="utf8")
        demo = (DOCS / "index.html").read_text(encoding="utf8")
        # Preview builds still need working links to the first stable entry.
        releases = re.findall(r"^## v(\d+\.\d+\.\d+)(?=\s|$)",
                              (ROOT / "CHANGELOG.md").read_text(encoding="utf8"), re.M)
        self.assertTrue(releases)
        now = releases[0]
        if "-dev." not in version():
            self.assertEqual(version(),now)
        for text in (readme,demo):
            self.assertIn("v"+version(),text)
            links = re.findall(r"/releases/download/v([^/]+)/",text)
            self.assertTrue(links)
            self.assertEqual(set(links),{now})
        root = f"https://github.com/bamboosir1109/dsh-lanya/releases/download/v{now}/"
        for suffix in ("-setup.exe", "-windows.zip", "-history.html"):
            for text in (readme, demo):
                self.assertIn(root + "dsh-lanya-" + now + suffix, text)
                self.assertIn(root + "SHA256SUMS.txt", text)
        self.assertIn(root + "dsh-lanya-" + now + ".tgz", readme)

    def test_zip_with_binary_file_has_stable_names_and_bytes(self):
        data = {"b": bytes(range(256)), "lib/a": b"source\r\n"}
        zip1 = build.zip_bytes(data, "package/")
        self.assertEqual(zip1, build.zip_bytes(dict(reversed(data.items())), "package/"))
        with zipfile.ZipFile(io.BytesIO(zip1)) as archive:
            self.assertEqual(archive.namelist(), ["package/b", "package/lib/a"])
            for name, body in data.items():
                self.assertEqual(archive.read("package/" + name), body)

    def test_history_on_phone_and_desktop_never_needs_network(self):
        from playwright.sync_api import sync_playwright
        content = history().decode()
        with sync_playwright() as engine:
            browser = engine.chromium.launch()
            try:
                for width, scheme in ((320, "light"), (1280, "dark")):
                    with self.subTest(width=width):
                        page = browser.new_page(viewport={"width": width, "height": 820},
                                                color_scheme=scheme, offline=True)
                        errors = []
                        page.on("pageerror", lambda exc: errors.append(str(exc)))
                        page.on("request", lambda req: errors.append(req.url))
                        page.set_content(content)
                        page.set_default_timeout(4000)
                        self.assertEqual(page.locator("details[open]").count(), 1)
                        self.assertTrue(page.evaluate("document.body.scrollWidth <= innerWidth"))
                        page.fill("#query", "v1.4.0-dev.347")
                        self.assertEqual(page.locator("details:visible").count(), 1)
                        page.click("#expand")
                        self.assertEqual(page.locator("details[open]:visible").count(), 1)
                        page.select_option("#kind", "core")
                        self.assertEqual(page.locator("details:visible").count(), 0)
                        self.assertTrue(page.is_disabled("#expand"))
                        page.click("#clear")
                        page.fill("#query", "私聊 补查")
                        self.assertGreater(page.locator("details:visible").count(), 0)
                        page.evaluate("location.hash='v1.3.6'")
                        page.wait_for_selector('details[id="v1.3.6"][open]')
                        self.assertTrue(page.evaluate("document.body.scrollWidth <= innerWidth"))
                        self.assertEqual(errors, [])
                        page.close()
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
