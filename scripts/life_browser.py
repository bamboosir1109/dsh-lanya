"""A separate, ephemeral Chromium window for a verified game and inert public reading."""
import hashlib
import json
from pathlib import Path
import time

from life_guard import frame, new_view, require_view
from life_board import choices, valid_board, verify_move
from life_state import HEX, LifeError, key, need, ordinary, site, skip_browser_receipt
from life_reader import Article, fetch


ROOT = "https://play.invalid/2048/"
GAME = ROOT + "index.html"
READER = "https://read.invalid/article"
ASSETS = {
    "index.html": "94e24c623a8a4b90954dd914a926055ab278d8930764ecfc7e68417ca94556b1",
    "game.js": "4e1191e5765253c5c03a8abec6379f2e6db91633b1c0dda24b312488ba5640fb",
    "app.js": "65b72a466e03f78637c29f27dfa48da8ab0e6bc19ac5007ddce223f6423afbdc",
}
# The model chooses the preferred corner and stopping tile. Only the real page accepts moves.
CORNERS = {"bottom_left": ("left","down","right","up"), "bottom_right": ("right","down","left","up"),
           "top_left": ("left","up","right","down"), "top_right": ("right","up","left","down")}
BOARD = r"""() => {
    const cells = Array.from(document.querySelectorAll('#board > .cell'), x => Number(x.dataset.value))
    const score = Number(document.querySelector('#score').textContent)
    const status = document.querySelector('#status')
    const moves = Number(status.dataset.moves)
    return {board:cells, score, moves, state:status.dataset.state}
}"""


def assets(directory):
    files = {}
    for name, digest in ASSETS.items():
        path = Path(directory) / name
        ordinary(path)
        need(path.stat().st_size < 100000, "untrusted_game")
        data = path.read_text("utf-8-sig").encode()
        need(hashlib.sha256(data).hexdigest() == digest, "untrusted_game")
        files[ROOT + name] = data
    return files



def saved_checkpoint(lease, *, active=False):
    """Restore a confirmed game or verify the identity of a still-open document."""
    store, receipt = lease.store, lease.resume
    with store.connect() as db:
        rows = db.execute(
            "SELECT id,operation,status,started,summary FROM operations WHERE actor=? AND device='browser' "
            "AND episode=? AND id<>? ORDER BY rowid DESC",
            (store.actor, lease.row["episode"], lease.uid))
        row = next((r for r in rows if not skip_browser_receipt(r)), None)
    need(row and row["id"] == receipt and row["status"] in ("observed", "blocked") and
         0 <= store.now() - row["started"] < 7*86400000, "resume_not_current")
    saved = json.loads(row["summary"])
    if active and saved.get("target") != "2048":
        # Two articles can have the same title and site. Do not store their URLs.
        article_id = saved.get("article_id")
        need(isinstance(article_id, str) and HEX.fullmatch(article_id), "resume_not_current")
        return dict(article_id=article_id)
    board, moves, score, game = (saved.get(k) for k in ("board","moves","score","game"))
    need(saved.get("target") == "2048" and isinstance(game,str) and HEX.fullmatch(game)
         and valid_board(board)
         and type(moves) is int and 0 <= moves < 2**31 and type(score) is int and 0 <= score < 2**53
         and 2*(moves+2) <= sum(board) <= 4*(moves+2)
         and saved.get("save") == key(store.actor, receipt, game, board, moves, score), "save_unavailable")
    return dict(game=game, board=board, moves=moves, score=score)


class Browser:
    def __init__(self, data, *, source=None, read=fetch):
        self.data = data
        self.source = source or data / "made" / "2048"
        self.read = read
        self.driver = self.browser = self.context = self.page = None
        self.view = self.state = self.article = self.round = None
        self.served = {}
        self.view_time = 0

    def close(self):
        try:
            if self.browser:
                self.browser.close()
        finally:
            if self.driver:
                self.driver.stop()
            self.driver = self.browser = self.context = self.page = self.view = None

    def intercept(self, route):
        url = route.request.url
        if route.request.method != "GET" or url not in self.served:
            return route.abort()
        content = "text/javascript" if url.endswith(".js") else "text/html; charset=utf-8"
        route.fulfill(status=200, content_type=content, body=self.served[url],
                      headers={"Cache-Control":"no-store", "X-Content-Type-Options":"nosniff"})

    def launch(self, lease, *, article=None, saved=None):
        from playwright.sync_api import TimeoutError as BrowserTimeout, sync_playwright
        if not self.driver:
            self.driver = sync_playwright().start()
        if not self.browser or not self.browser.is_connected():
            self.view = None
            try:
                self.browser = self.driver.chromium.launch(headless=True, timeout=8000)
            except BrowserTimeout as exc:
                raise LifeError("browser_start_timeout") from exc
            self.context = None
        served = {READER:article.document().encode()} if article else assets(self.source)
        lease.check()
        self.view = None
        if self.context:
            self.context.close()
        self.context = self.browser.new_context(accept_downloads=False, service_workers="block",
                                                viewport={"width": 768, "height": 860},
                                                java_script_enabled=not article, reduced_motion="reduce")
        self.served = served
        self.context.route("**/*", self.intercept)
        self.page = self.context.new_page()
        self.page.set_default_timeout(3800)
        self.article = article
        self.round = saved["game"] if saved else new_view()
        if saved:
            # Never load a profile or replay moves. Supply only validated numbers
            # to the hash-pinned game in this new, network-isolated context.
            values = {k: saved[k] for k in ("board", "moves", "score")}
            self.page.add_init_script("if (location.href === " + json.dumps(GAME) +
                " && !sessionStorage.getItem('restored')) { sessionStorage.setItem('restored', '1'); "
                "globalThis.__lanyaSavedGame = " + json.dumps(values) + "; }")
        lease.before()
        try:
            self.page.goto(READER if article else GAME, wait_until="load")
        except BrowserTimeout as exc:
            raise LifeError("navigation_timeout") from exc
        self.state = self.observe()
        if saved:
            need(all(self.state[k] == saved[k] for k in values), "restore_unconfirmed")
        lease.verified()

    def observe(self):
        need(self.page and not self.page.is_closed(), "no_active_view")
        need(self.page.url == (READER if self.article else GAME) and len(self.context.pages) == 1,
             "window_changed")
        if not self.article:
            state = self.page.evaluate(BOARD)
            state["options"] = choices(state["board"])
            return state
        return self.page.evaluate("""() => ({
             position:Math.round(window.scrollY), height:document.documentElement.scrollHeight,
             excerpt:Array.from(document.querySelectorAll('h1,p')).filter(p => {
               const r = p.getBoundingClientRect(); return r.top < innerHeight && r.bottom > 0
             }).map(p => p.innerText).join(' ').slice(0,800)
        })""")

    def _capture(self, lease):
        from playwright.sync_api import TimeoutError as CaptureTimeout
        # Spend the original four seconds on at most two reads of the same
        # state. Never repeat navigation, a scroll, or a keypress.
        deadline = time.monotonic() + 4
        page = self.page
        for limit in (2500, 1500):
            lifetime = lease.row["expires"] - lease.store.now()
            need(lifetime > 0, "expired")
            remaining = min(int((deadline - time.monotonic()) * 1000), lifetime)
            need(remaining > 0, "capture_timeout")
            try:
                png = page.screenshot(type="png", animations="disabled", timeout=min(limit, remaining))
                need(isinstance(png, bytes) and png, "invalid_frame")
            except CaptureTimeout:
                lease.check()
                png = None
            need(self.page is page and self.observe() == self.state, "view_changed")
            if png is not None:
                return png
        raise LifeError("capture_timeout")

    def present(self, lease, *, new=False):
        self.view = None
        lease.check()
        current = self.observe()
        if lease.job["action"] != "observe" or lease.summary.get("restored"):
            need(current == self.state, "view_changed")
        self.state = current
        png = self._capture(lease)
        view = new_view()
        result = frame(self.data, png, view)
        self.view_time, self.view = time.monotonic(), view
        if self.article:
            target = site(self.article.url)
            lease.bind(target=target, title=self.article.title, position=self.state["position"], article_id=self.round)
            result.update(kind="article", title=self.article.title, site=target, **self.state,
                          links=[dict(index=index, label=x["label"], site=x["site"])
                                 for index, x in enumerate(self.article.links)])
        else:
            board = self.state["board"]
            lease.bind(target="2048", game=self.round, board=board, moves=self.state["moves"], score=self.state["score"],
                       save=key(lease.store.actor, lease.uid, self.round, board, self.state["moves"], self.state["score"]),
                       highest=max(self.state["board"]), new_game=new)
            result.update(kind="2048", game=self.round, new_game=new, legal=list(self.state["options"]),
                          **{k:self.state[k] for k in ("board", "score", "moves", "state")})
        return result

    def verify(self, expected):
        require_view(expected, self.view)
        need(0 <= time.monotonic() - self.view_time <= 90, "view_expired")
        need(self.observe() == self.state, "view_changed")

    def play(self, lease):
        job = lease.job
        order = CORNERS.get(job.get("corner", "bottom_left"))
        steps, stop = job.get("steps", 1), job.get("stop_tile", 2048)
        need(order and type(steps) is int and 1 <= steps <= 3 and type(stop) is int and
             stop in [2**i for i in range(2, 17)] and not self.article, "bad_strategy")
        requested = job.get("direction")
        need(requested is None or (steps == 1 and requested in order), "choose_one_move")
        lease.bind(target="2048", game=self.round)
        for _ in range(steps):
            lease.check()
            old = self.state
            need(self.observe() == old, "view_changed")
            if old["state"] != "playing" or max(old["board"]) >= stop:
                break
            direction = requested or next((d for d in order if d in old["options"]), None)
            if not direction or direction not in old["options"]:
                return dict(self.present(lease), code="invalid_move", status="blocked")
            lease.before()
            self.view = None
            self.page.keyboard.press("Arrow" + direction.capitalize())
            new = self.observe()
            progress = verify_move(old, direction, new)
            self.state = new
            lease.bind(moves=new["moves"], score=new["score"], highest=max(new["board"]))
            lease.verified(progress)
        return self.present(lease)

    def handle(self, lease):
        job = lease.job
        action = job["action"]
        if action == "observe":
            if getattr(lease, "resume", None):
                active = bool(self.page and not self.page.is_closed())
                saved = saved_checkpoint(lease, active=active)
                if not active:
                    self.launch(lease, saved=saved)
                    lease.bind(restored=True)
                    return dict(self.present(lease), restored=True)
                need(self.round == saved.get("article_id" if self.article else "game"), "resume_not_current")
            return self.present(lease)
        if action == "start_game":
            self.launch(lease)
            return self.present(lease, new=True)
        if action == "read":
            url = job["url"]
        else:
            self.verify(job.get("expected"))
            if action == "play":
                return self.play(lease)
            need(self.article, "article_required")
            if action == "scroll":
                before = self.state["position"]
                if before + 860 >= self.state["height"]:
                    return dict(self.present(lease), status="blocked", code="end_of_page")
                lease.before()
                self.view = None
                self.page.evaluate("() => window.scrollBy(0, Math.floor(innerHeight * 0.80))")
                self.page.wait_for_function("start => window.scrollY > start", arg=before, timeout=1000)
                after = self.observe()
                need(after["position"] > before, "scroll_unconfirmed")
                self.state = after
                lease.verified(dict(position=after["position"]))
                return self.present(lease)
            if action == "request":
                lease.bind(article_id=self.round)
                kind = job.get("kind")
                need(kind in ("interact","login"), "unsupported_request")
                # A public article has no logged-in identity. Never create a blanket grant for a host.
                if kind == "interact":
                    return dict(status="blocked", code="public_read_only")
                return lease.ask(site(self.article.url), kind, "查看站点登录要求")
            index = job.get("link")
            need(action == "follow_link" and type(index) is int and 0 <= index < len(self.article.links),
                 "invalid_link")
            url = self.article.links[index]["url"]
        target, raw = self.read(url, lease.check)
        self.launch(lease, article=Article(target, raw))
        return self.present(lease)
