"""Render the public demo in Chromium. No accounts, runtime APIs or external assets."""
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


DOCS = Path(__file__).resolve().parents[1] / "docs"
ASSETS = DOCS / "assets"
ORIGIN = "https://demo.invalid"
VIEWS = ("overview", "activity", "memory", "money", "computer")
MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


def public_page(browser, width, height, *, scheme="light", scale=1, query=""):
    page = browser.new_page(
        viewport={"width": width, "height": height}, device_scale_factor=scale,
        color_scheme=scheme, reduced_motion="reduce", service_workers="block", locale="zh-CN",
    )
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def serve(route):
        request = route.request
        path = urlsplit(request.url).path
        source = DOCS / ("index.html" if path == "/" else path.lstrip("/"))
        if (request.method != "GET" or not request.url.startswith(ORIGIN + "/")
                or source.parent not in (DOCS, ASSETS) or source.resolve() != source
                or source.suffix not in MIME or not source.is_file()):
            errors.append("Unexpected demo request")
            return route.abort()
        return route.fulfill(path=source, content_type=MIME[source.suffix])

    page.route("**/*", serve)
    page.goto(ORIGIN + "/" + query)
    page.evaluate("document.fonts.ready")
    page.evaluate("Promise.all([...document.images].map(i => i.decode()))")
    if errors:
        raise RuntimeError(errors)
    return page, errors


def capture(page, errors, selector, target):
    area = page.locator(selector)
    if errors or not area.is_visible() or area.evaluate("el => el.scrollWidth > el.clientWidth + 1"):
        raise RuntimeError(f"Check layout or requests before exporting {target.name}")
    if selector == ".hero" and not area.evaluate("""el => {
        const r = el.getBoundingClientRect();
        return r.x === 0 && r.y === 0 && r.width === innerWidth && r.height === innerHeight
            && el.scrollHeight <= el.clientHeight + 1;
    }"""):
        raise RuntimeError(f"Cover must fit the entire viewport for {target.name}")
    if target.resolve() != target or (target.exists() and target.stat().st_nlink != 1):
        raise ValueError("Unsafe export path")
    area.screenshot(path=target, animations="disabled", omit_background=True)
    page.close()


def render(browser, output):
    style = Path(__file__).with_name("cover.css").read_text(encoding="utf-8")
    for mobile, social in ((False, False), (True, False), (False, True)):
        for scheme in ("light", "dark") if not social else ("light",):
            width, height = (480, 530) if mobile else (1200, 630 if social else 400)
            page, errors = public_page(browser, width, height, scheme=scheme, scale=1 if social else 1.5)
            name = "lanya-social" if social else "cover-" + ("mobile-" if mobile else "") + scheme
            page.add_style_tag(content=style)
            capture(page, errors, ".hero", output / (name + ".png"))

    for view in VIEWS:
        page, errors = public_page(browser, 1280, 960, query="?view=" + view)
        if not page.locator("#view-" + view).is_visible():
            raise RuntimeError("Demo tab did not activate")
        page.add_style_tag(content=".dashboard{min-height:0;box-shadow:none}")
        capture(page, errors, "#dashboard", output / ("showcase-" + view + ".png"))


if __name__ == "__main__":
    with sync_playwright() as engine:
        browser = engine.chromium.launch()
        try:
            render(browser, ASSETS)
        finally:
            browser.close()
