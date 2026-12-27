"""Fixed local workloads for the operator's computer test. No user materials."""
import csv
import io
import secrets
import time

from computer_runtime import checked, folder, replace, runtime
from life_state import LifeError, need, ordinary

CASES = ("calculator", "map", "files", "browser", "lab", "excel", "word", "persona")


def expect(condition):
    need(condition, "result_mismatch")


def locate(root, check):
    from computer_sky import sky
    # Two visible controls and two fully overlapping controls. A missing
    # negative test here could make ambiguous hit targets look like a pass.
    target = dict(size=[1000,600], boxes=[["button",20,20,120,80],["link",280,50,80,60],
                                         ["button",600,100,80,80],["button",600,100,80,80]])
    value = sky(root, "map", check, target=target)
    expect(value == {"points":[[0,80,60],[1,320,80]]})


def browser(root, check):
    from computer_sky import sky
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise LifeError("browser_unavailable") from exc
    with sync_playwright() as engine:
        check()
        instance = engine.chromium.launch(headless=True, timeout=8500)
        try:
            context = instance.new_context(offline=True, service_workers="block", viewport={"width":900,"height":620})
            context.route("**/*", lambda route: route.abort())
            page = context.new_page()
            page.set_default_timeout(3000)
            page.set_content('<button style="margin:28px;width:148px;height:52px" '
                             'onclick="this.textContent=String(+this.textContent+1)">40</button>')
            target = page.get_by_role("button")
            for expected in ("41","42"):
                check()
                box = target.bounding_box()
                expect(box is not None)
                rect = ["button",box["x"],box["y"],box["width"],box["height"]]
                data = sky(root, "map", check, target={"size":[900,620],"boxes":[rect]})
                expect(len(data["points"])==1 and data["points"][0][0]==0)
                check()
                expect(target.bounding_box()==box)
                page.mouse.click(*data["points"][0][1:])
                expect(target.inner_text()==expected)
            check()
        finally:
            instance.close()


def documents(store, name, check):
    from computer_documents import docx, read_data, xlsx
    from computer_office import verify
    root = runtime(store)
    base = folder(store)
    ordinary(base, directory=True)
    directory = base / ("probe-" + secrets.token_hex(12))
    directory.mkdir(mode=0o700)
    ordinary(directory, directory=True)
    try:
        marker = "Lanya-Check-" + secrets.token_hex(4)
        rows = [["x","y"],[1,5],[2,8],[3,11],[4,14]]
        if name in ("files","excel"):
            check()
            target = directory / "table.xlsx"
            replace(target, xlsx(rows))
            parsed = read_data(checked(target), target.name, root)
            actual = list(csv.reader(io.StringIO(parsed["text"])))
            expect(actual == [[str(c) for c in row] for row in rows])
        if name in ("files","word"):
            check()
            target = directory / "report.docx"
            replace(target, docx("验证样本", marker, [], []))
            expect(marker in read_data(checked(target), target.name, root)["text"])
        if name=="files":
            return
        check()
        result = verify(root, directory, name, check, fit=name=="excel")
        if name=="excel":
            fit = result["fit"]
            expect(result["rows"]==5 and result["columns"]==2 and fit["n"]==4 and
                   abs(fit["slope"]-3)<1e-7 and abs(fit["intercept"]-2)<1e-7)
        else:
            pdf = read_data(checked(directory / "report.pdf"), "report.pdf", root)
            expect(pdf["pages"]==result["pages"]==1 and marker in "".join(pdf["text"].split()))
    finally:
        # Only this run's synthetic, regular files. Never recurse into unexpected
        # contents left by another process, or touch an existing user document.
        for filename in ("table.xlsx","report.docx","report.pdf"):
            target = directory / filename
            if ordinary(target, missing=True):
                target.unlink()
        directory.rmdir()


def calculation(store, check, grant, *, first):
    """An explicit test of 7+8. No general window grant or caller-provided key."""
    from computer_sky import application, native, foreground
    current = foreground()
    if first:
        need("calculator" in current and application(store,"calculator",current,check)=="calculator",
             "calculator_required")
        grant.update(app="calculator", identity=current, readout=True)

    def guard():
        check()
        need(foreground()==grant["identity"], "handoff_ended")

    guard()
    frame = native(runtime(store),grant,guard,test_empty=first)
    need(not first or frame.get("empty") is True, "calculator_not_empty")
    need(frame.get("reading")=={"number":"0" if first else "15"}, "calculator_not_empty")
    steps = []
    for name, expected in (("7","7"),("+","7"),("8","8"),("=","15")):
        guard()
        view = frame["view"]
        choices = [row for row in view["controls"] if row["name"]==name]
        need(len(choices)==1, "observe_again")
        started = time.perf_counter()
        target = {"window":view["window"],"control":choices[0]}
        outcome = native(runtime(store),grant,guard,target,test_empty=first and not steps)
        need(outcome.get("pressed") is True and outcome.get("after"), "press_unconfirmed_no_retry")
        guard()
        frame = outcome["after"]
        expect(frame.get("reading")=={"number":expected})
        steps.append(round((time.perf_counter()-started)*1000))
    return steps


def probe(store, name, check, grant, index):
    check()
    root = runtime(store)
    if name in ("word","excel","files"):
        documents(store, name, check)
    elif name=="calculator":
        return calculation(store, check, grant, first=index==0)
    elif name=="map":
        locate(root, check)
    elif name=="browser":
        browser(root, check)
    elif name=="lab":
        from computer_lab import run
        result, images = run(root, "result = sum(i*i for i in range(1, 11))", [], {}, check)
        expect(result.get("ok") is True and result.get("result")==385 and not images)
    elif name=="persona":
        from persona_bridge import exchange
        expect(exchange() is True)
    else:
        raise LifeError("invalid_test")
    check()
    return []
