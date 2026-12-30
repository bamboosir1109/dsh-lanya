"""Isolated browser for agent-driven interaction, a verified game or public reading."""
import hashlib
import json
from pathlib import Path
import sqlite3
import time

from life_brief import latest_browser_checkpoints, video_history
from life_guard import frame, new_view, require_view
from life_board import choices, previews, valid_board, verify_move
from life_state import HEX, LifeError, key, need, ordinary, site
from life_reader import Article, fetch
from life_surface import WebSurface


ROOT = "https://play.invalid/2048/"
GAME = ROOT + "index.html"
READER = "https://read.invalid/article"
ASSETS = {
    "index.html": "94e24c623a8a4b90954dd914a926055ab278d8930764ecfc7e68417ca94556b1",
    "game.js": "4e1191e5765253c5c03a8abec6379f2e6db91633b1c0dda24b312488ba5640fb",
    "app.js": "65b72a466e03f78637c29f27dfa48da8ab0e6bc19ac5007ddce223f6423afbdc",
}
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



def browser_records(lease, receipt=None):
    """Read a bounded menu, or check a specific receipt against all later actions."""
    store = lease.store
    sql = ("SELECT id,device,episode,operation,status,started,summary FROM operations "
           "WHERE actor=? AND device='browser' AND id<>? "
           "AND NOT (operation='observe' AND status='unavailable') ")
    params = [store.actor, lease.uid]
    if receipt is not None:
        sql += ("AND rowid >= (SELECT rowid FROM operations WHERE id=? AND actor=? "
                "AND device='browser' AND episode=?) ")
        params.extend([receipt, store.actor, lease.row["episode"]])
    sql += "ORDER BY rowid DESC" + (" LIMIT 64" if receipt is None else "")
    with store.connect() as db:
        for row in db.execute(sql, params):
            try:
                summary = json.loads(row["summary"])
            except (ValueError, TypeError):
                summary = None
            # A damaged record still supersedes older saves in its episode.
            yield dict(row, summary=summary if isinstance(summary, dict) else {})


def saved_checkpoint(lease, *, active=False):
    """Restore a confirmed game or verify the identity of a still-open document."""
    recent = latest_browser_checkpoints(browser_records(lease, lease.resume), lease.store.now())
    row = next((r for r in recent if r["id"] == lease.resume), None)
    need(row, "resume_not_current")
    saved = row["summary"]
    if active and saved.get("target") != "2048":
        # Two articles can have the same title and site. Do not store their URLs.
        article_id = saved.get("article_id")
        need(isinstance(article_id, str) and HEX.fullmatch(article_id), "resume_not_current")
        return dict(article_id=article_id)
    return checked_game(lease.store, row)


def checked_game(store, row):
    """Validate the same saved cells before offering a choice and before restoring it."""
    saved = row["summary"]
    receipt = row["id"]
    board, moves, score, game = (saved.get(k) for k in ("board","moves","score","game"))
    need(saved.get("target") == "2048" and isinstance(game,str) and HEX.fullmatch(game)
         and valid_board(board)
         and type(moves) is int and 0 <= moves < 2**31 and type(score) is int and 0 <= score < 2**53
         and 2*(moves+2) <= sum(board) <= 4*(moves+2)
         and saved.get("save") == key(store.actor, receipt, game, board, moves, score), "save_unavailable")
    return dict(game=game, board=board, moves=moves, score=score)


def same_plan(lease, row):
    linked = lease.summary.get("linked") is True
    return (bool(row["summary"].get("linked")) == linked
            and (not linked or row["episode"] == lease.row["episode"]))


def recent_clips(lease, rows, now):
    return video_history({"activity": [r for r in rows if same_plan(lease, r)]}, now)


def video_options(lease, rows, now):
    clips = recent_clips(lease, rows, now)
    for clip in clips:
        clip["url"] = f"https://www.bilibili.com/video/{clip['bvid']}/?p={clip['page']}"
    return clips


def player_context(lease, result):
    """Previous playback can inform a choice, never change the live player or prove a new watch."""
    if (result.get("kind") != "web" or result.get("site") not in ("web:www.bilibili.com","web:player.bilibili.com")
            or not result.get("view") or result.get("status") not in (None, "observed")):
        return result
    if not result.get("bvid"):
        # Direct chats skip activity history. Only look up clips when the agent
        # actually visits or inspects the public site, never on every message.
        if lease.job["action"] in ("browse", "observe") and not result.get("played"):
            try:
                clips = video_options(lease, browser_records(lease), lease.store.now())
            except sqlite3.Error:
                return result
            if clips:
                return dict(result, recent_video_segments=clips)
        return result
    if not result.get("page"):
        return result
    items = result.get("items", [])
    players = [i for i in items if i.get("role") == "video"]
    if len(players) != 1 or not {"seek", "watch"}.issubset(players[0].get("actions", [])):
        return result
    player = players[0]
    number = player["item"]
    controls = {
        "watch": dict(device="browser", action="watch", item=number,
                      seconds="必填数字。本次想看几秒，范围 1 到 10。只填时长，不加上当前的位置。"),
        "seek": dict(device="browser", action="seek", item=number,
                     seconds="必填数字。要跳到的位置，须小于视频总时长。只定位，不播放。"),
    }
    annotated = dict(player, controls=controls)
    if lease.job["action"] == "seek":
        annotated["last_action"] = dict(action="seek", at_sec=player["seconds"], played_sec=0,
                                        result="仅定位，仍暂停。想看这一段须单独 watch，带 item 和本次时长 seconds。")
    current = dict(result, items=[annotated if i is player else i for i in items])
    if result.get("played") or lease.job["action"] not in ("browse", "click", "player", "back", "observe"):
        return current
    try:
        rows = (r for r in browser_records(lease) if r["summary"].get("bvid") == result["bvid"]
                and r["summary"].get("page") == result["page"])
        history = recent_clips(lease, rows, lease.store.now())
    except sqlite3.Error:
        return current  # Optional history must not erase a successful observation.
    if not history or not 0 < history[0]["end_sec"] < player["duration"]:
        return current
    start, end = history[0]["start_sec"], history[0]["end_sec"]
    annotated["previous_segment"] = dict(start_sec=start, end_sec=end)
    return current


def when_closed(lease, code="no_active_view"):
    """Offer verified choices without opening a page or selecting a game."""
    rows, now = list(browser_records(lease)), lease.store.now()
    options = []
    for row in latest_browser_checkpoints(rows, now):
        if (row["summary"].get("target") != "2048" or not same_plan(lease, row)
                or not HEX.fullmatch(row["id"])):
            continue
        try:
            game = checked_game(lease.store, row)
        except LifeError:
            continue
        if not choices(game["board"]):
            continue
        options.append(dict(resume=row["id"], moves=game["moves"], score=game["score"],
                            highest=max(game["board"])))
        if len(options) == 3:
            break
    videos = video_options(lease, rows, now)
    hint = "当前没有打开的页面。重复查看空页面不会恢复进度。"
    if code != "no_active_view":
        hint += "上次的编号已不可用。"
    if options:
        hint += ("如果要接着玩网页 2048，自己选一条进度。用 life_activity，device 填 browser，"
                 "action 填 observe，resume 填选中进度的完整编号。恢复后看棋盘再决定方向。")
    if videos:
        hint += ("如需接着看，自己选实测片段，用 browse 带该条 url 重新打开。"
                 "播放区间只供参考，先核对新页面再决定位置。标题只作资料。")
    hint += "也可以重新选择。网页游戏新局用 start_game，公开 B 站用 browse，普通文章用 read。"
    return dict(status="unavailable", code=code, executed=False, hint=hint,
                resume_options=options, recent_video_segments=videos)


class Browser:
    def __init__(self, data, *, source=None, read=fetch):
        self.data = data
        self.web = WebSurface(data)
        self.source = source or data / "made" / "2048"
        self.read = read
        self.driver = self.browser = self.context = self.page = None
        self.view = self.state = self.article = self.round = None
        self.served = {}
        self.view_time = 0

    def close(self):
        try:
            self.web.close()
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
        # Reconstructing a checked local board is read-only. A browser timeout
        # here cannot have moved a tile and must not supersede the last save.
        if saved:
            lease.check()
        else:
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
                          untrusted=True, available=["observe","scroll","finish"] + (["follow_link"] if self.article.links else []),
                          links=[dict(index=index, label=x["label"], site=x["site"])
                                 for index, x in enumerate(self.article.links)])
        else:
            board = self.state["board"]
            lease.bind(target="2048", game=self.round, board=board, moves=self.state["moves"], score=self.state["score"],
                       save=key(lease.store.actor, lease.uid, self.round, board, self.state["moves"], self.state["score"]),
                       highest=max(self.state["board"]), new_game=new)
            result.update(kind="2048", game=self.round, new_game=new, legal=list(self.state["options"]),
                          before_spawn=previews(self.state["options"]), methods=["keyboard","drag"],
                          available=["observe","finish"] + (["play"] if self.state["options"] else []),
                          **{k:self.state[k] for k in ("board", "score", "moves", "state")})
        return result

    def verify(self, expected):
        require_view(expected, self.view)
        need(0 <= time.monotonic() - self.view_time <= 90, "view_expired")
        need(self.observe() == self.state, "view_changed")

    def drag(self, lease, direction):
        """One primary-pointer gesture inside the verified, offline board only."""
        def path():
            return self.page.evaluate("""direction => {
                const board = document.querySelector('#board')
                if (!board || !board.checkVisibility()) return null
                const {x,y,width,height} = board.getBoundingClientRect()
                const [dx,dy] = {up:[0,-1],down:[0,1],left:[-1,0],right:[1,0]}[direction]
                const length = Math.floor(Math.min(width,height)/4)
                const start = [Math.floor(x+width/2),Math.floor(y+height/2)]
                const end = [start[0]+dx*length,start[1]+dy*length]
                return length>=48 && [start,end].every(p=>board.contains(document.elementFromPoint(...p)))
                    ? [start,end] : null
            }""",direction)
        points = path()
        need(points,"board_obstructed")
        lease.check()
        mouse = self.page.mouse
        mouse.move(*points[0])
        need(self.observe()==self.state and path()==points,"view_changed")
        lease.before()
        try:
            mouse.down()
            mouse.move(*points[1], steps=8)
            need(self.observe()==self.state and path()==points,"view_changed")
            lease.check()
            mouse.up()
        except Exception:
            # Releasing would itself commit the move. Discard the isolated
            # context on interruption, never complete or retry a partial drag.
            self.close()
            raise

    def play(self, lease):
        """The agent provides exactly one direction. Validation never plays the game."""
        direction = lease.job.get("direction")
        need(not self.article and not any(k in lease.job for k in ("steps","stop_tile","corner")), "bad_strategy")
        need(direction in ("up","down","right","left"), "choose_one_move")
        old = self.state
        lease.bind(target="2048", game=self.round)
        if old["state"] != "playing" or direction not in old["options"]:
            return dict(self.present(lease), code="invalid_move", status="blocked")
        method = lease.job.get("method","keyboard")
        need(method in ("keyboard","drag"),"invalid_method")
        self.view = None
        if method == "drag":
            self.drag(lease,direction)
        else:
            lease.before()
            self.page.keyboard.press("Arrow" + direction.capitalize())
        new = self.observe()
        progress = verify_move(old, direction, new)
        self.state = new
        lease.bind(moves=new["moves"], score=new["score"], highest=max(new["board"]), method=method)
        lease.verified(progress)
        return self.present(lease)

    def expire(self, revision):
        if self.web.browser and (self.web.revision != revision or time.monotonic() - self.web.issued > 90):
            self.web.close()

    def surface(self, lease):
        from playwright.sync_api import sync_playwright, Error, TimeoutError
        try:
            if lease.job["action"] == "browse":
                self.close()
                self.driver = sync_playwright().start()
                return self.web.start(self.driver,lease)
            if getattr(lease,"resume",None):
                saved = saved_checkpoint(lease,active=True)
                need(self.web.token==saved.get("article_id"), "resume_not_current")
            return self.web.handle(lease)
        except LifeError as exc:
            if exc.code in ("private_page","window_changed","control_changed","interrupted","paused",
                            "operation_cancelled","resting","caller_left","expired") or lease.started:
                self.web.close()
            raise
        except Error as exc:
            self.web.close()
            raise LifeError("navigation_timeout" if isinstance(exc, TimeoutError) else "page_unavailable") from exc

    def handle(self, lease):
        job = lease.job
        action = job["action"]
        if action=="browse" or self.web.browser and action not in ("start_game","read"):
            return player_context(lease, self.surface(lease))
        if self.web.browser:
            self.web.close()
        if action == "observe":
            if getattr(lease, "resume", None):
                active = bool(self.page and not self.page.is_closed())
                try:
                    saved = saved_checkpoint(lease, active=active)
                except LifeError as exc:
                    if not active and exc.code in ("resume_not_current", "save_unavailable"):
                        return when_closed(lease, exc.code)
                    raise
                if not active:
                    try:
                        self.launch(lease, saved=saved)
                        lease.bind(restored=True)
                        return dict(self.present(lease), restored=True)
                    except Exception:
                        # A half-built page must not count as an active game.
                        # The model can request a new observation, never a retry
                        # of an earlier keypress.
                        self.close()
                        raise
                need(self.round == saved.get("article_id" if self.article else "game"), "resume_not_current")
            elif not self.page or self.page.is_closed():
                return when_closed(lease)
            return self.present(lease)
        if action == "start_game":
            self.launch(lease)
            return self.present(lease, new=True)
        if action == "read":
            url = job["url"]
        else:
            self.verify(job.get("expected"))
            if action == "finish":
                lease.before()
                self.close()
                lease.verified()
                return {"closed":True}
            if action == "play":
                return self.play(lease)
            need(self.article, "article_required")
            if action == "scroll":
                before = self.state["position"]
                step = -1 if job.get("direction")=="up" else 1
                if (step>0 and before + 860 >= self.state["height"]) or (step<0 and not before):
                    return dict(self.present(lease), status="blocked", code="end_of_page")
                lease.before()
                self.view = None
                viewport = self.page.viewport_size
                self.page.mouse.move(viewport["width"]//2,viewport["height"]//2)
                lease.check()
                self.page.mouse.wheel(0,step*int(viewport["height"]*.8))
                # The article is inert. Page-side animation-frame polling can
                # time out even after the compositor moved the viewport.
                deadline = time.monotonic()+1
                after = self.observe()
                while (after["position"]-before)*step <= 0 and time.monotonic()<deadline:
                    lease.check()
                    self.page.wait_for_timeout(32)
                    after = self.observe()
                need((after["position"]-before)*step > 0, "scroll_unconfirmed")
                self.state = after
                lease.verified(dict(position=after["position"],direction="down" if step>0 else "up"))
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
