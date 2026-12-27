"""Exercise the real Pages files offline with Playwright and Chromium."""
import unittest

from render_readme import VIEWS, public_page, sync_playwright


class Showcase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine = sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        cls.browser = engine.chromium.launch()
        cls.addClassCleanup(cls.browser.close)

    def visit(self, width=1280, scheme="light", query=""):
        page, errors = public_page(self.browser, width, 860, scheme=scheme, query=query)
        self.addCleanup(page.close)
        self.addCleanup(self.assertEqual, errors, [])
        page.set_default_timeout(5000)
        return page

    def test_exported_cover_edges(self):
        page = self.visit()
        # A scrolled header can leave a transparent strip even at the right dimensions.
        for name, ratio in (("cover-light", 3), ("cover-dark", 3),
                            ("cover-mobile-light", 48 / 53), ("cover-mobile-dark", 48 / 53),
                            ("lanya-social", 1200 / 630)):
            width, height, top, bottom = page.evaluate("""async name => {
                const img = new Image();
                img.src = '/assets/' + name + '.png';
                await img.decode();
                const canvas = document.createElement('canvas');
                canvas.width = 1; canvas.height = img.height;
                const ctx = canvas.getContext('2d');
                ctx.drawImage(img, -Math.floor(img.width / 2), 0);
                const alpha = y => ctx.getImageData(0, y, 1, 1).data[3];
                return [img.width, img.height, alpha(0), alpha(img.height - 1)];
            }""", name)
            self.assertAlmostEqual(width / height, ratio, msg=name)
            self.assertEqual([top, bottom], [255, 255], name)

    def test_responsive_views_and_links(self):
        for width in (320, 360, 390, 560, 740, 768, 820, 1024, 1280, 1440):
            with self.subTest(width=width):
                page = self.visit(width)
                self.assertTrue(page.evaluate("""[...document.links].every(a =>
                    !a.getAttribute('href').startsWith('#') || !!document.getElementById(a.hash.slice(1)))"""))
                for name in VIEWS:
                    page.locator("#tab-" + name).click()
                    self.assertTrue(page.locator("#view-" + name).is_visible())
                    self.assertEqual(page.locator('[role="tabpanel"]:visible').count(), 1)
                    self.assertEqual(page.locator('[role="tab"][tabindex="0"]').count(), 1)
                    self.assertEqual(page.evaluate("document.documentElement.scrollWidth"), width, name)
                    problems = page.evaluate("""() => {
                        const problems = [];
                        for (const el of document.querySelectorAll(
                          '.hero,.dashboard,.demo-tabs,.demo-view,.demo-card,.site-header,h1,' +
                          '.feature-grid,.install-steps,.actions,.demo-content,.metric-grid,button'
                        )) {
                          if (el.clientWidth && el.scrollWidth > el.clientWidth + 1)
                            problems.push(el.id || el.className || el.tagName);
                        }
                        for (const selector of ['.demo-brand img,.demo-brand div,.theme-button',
                            '.demo-tabs button','.bar-chart span','.site-header nav a','.actions a']) {
                          const boxes = [...document.querySelectorAll(selector)]
                            .map(el => el.getBoundingClientRect()).filter(b => b.width);
                          if (boxes.some((b,i) => boxes.slice(i+1).some(a =>
                            Math.min(a.right,b.right) - Math.max(a.left,b.left) > 1 &&
                            Math.min(a.bottom,b.bottom) - Math.max(a.top,b.top) > 1)))
                            problems.push(selector);
                        }
                        return problems;
                    }""")
                    self.assertEqual(problems, [], name)
                page.close()

    def test_deep_links_theme_and_keyboard(self):
        for view in (*VIEWS, "invalid"):
            page = self.visit(390, "dark", "?view=" + view + "#demo")
            active = view if view in VIEWS else "overview"
            self.assertTrue(page.locator("#view-" + active).is_visible())
            button = page.locator("#theme-toggle")
            self.assertEqual(button.get_attribute("aria-pressed"), "true")
            button.click()
            self.assertEqual(button.get_attribute("aria-pressed"), "false")
            page.locator("#tab-" + active).press("End")
            self.assertTrue(page.locator("#view-money").is_visible())
            page.keyboard.press("ArrowRight")
            self.assertTrue(page.locator("#view-overview").is_visible())
            page.keyboard.press("ArrowLeft")
            self.assertEqual(page.evaluate("document.activeElement.id"), "tab-money")
            page.keyboard.press("Home")
            self.assertEqual(page.evaluate("document.activeElement.id"), "tab-overview")

    def test_memory_budget_and_time_goal(self):
        page = self.visit(query="?view=memory")
        for term, count in (("纸飞机", 1), ("2048", 1), ("unmatched", 0), ("", 3)):
            page.locator("#memory-query").fill(term)
            self.assertEqual(page.locator("#memory-results article:visible").count(), count)
            self.assertEqual(page.locator("#memory-empty").is_visible(), count == 0)
        page.locator("#tab-money").click()
        self.assertEqual(page.locator(".bar-chart b").count(), 7)
        self.assertIn(page.locator(".today b").inner_text(), page.locator("#view-money .metric-grid").inner_text())
        page.locator("#tab-computer").click()
        for target, count in ((5, 1), (1, 3), (10, 0)):
            page.locator("#sample-goal").fill(str(target))
            self.assertEqual(page.locator("#sample-seconds").inner_text(), str(target) + " 秒")
            self.assertEqual(page.locator(".bench-row.over").count(), count)
            self.assertIn(str(count) + " 项超出" if count else "均在目标", page.locator("#bench-verdict").inner_text())

    def test_story_and_install(self):
        for width in (375, 1280):
            page = self.visit(width)
            play = page.locator("[data-story-toggle]")
            play.click()
            page.wait_for_function("Number(document.querySelector('[data-story-seek]').value) > 0")
            play.click()
            self.assertEqual(page.locator("[data-project-story]").get_attribute("data-playing"), "false")
            page.locator("[data-story-step='4']").click()
            self.assertEqual(page.locator("[data-story-seek]").input_value(), "32")
            page.locator("[data-story-seek]").fill("16")
            self.assertEqual(page.locator("[data-story-clock]").inner_text(), "00:16 / 00:48")
            page.locator("[data-story-previous]").click()
            page.locator("[data-story-next]").click()
            self.assertEqual(page.locator("[data-story-seek]").input_value(), "16")
            page.evaluate("""Object.defineProperty(navigator, 'clipboard', {value:{
                writeText: async text => { window.copied = text; }
            }})""")
            page.locator("[data-copy]").click()
            self.assertEqual(page.evaluate("window.copied"), page.locator("#clone-command").text_content())
            self.assertIn("--branch main", page.evaluate("window.copied"))
            page.evaluate("() => { navigator.clipboard.writeText = async () => { throw Error() } }")
            page.locator("[data-copy]").click()
            self.assertIn("手动", page.locator("#copy-result").inner_text())


if __name__ == "__main__":
    unittest.main()
