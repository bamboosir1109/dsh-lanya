"""Private tasks attached to a verified primary QQ turn. No path or command API."""
import base64
import csv
import io
import json
import math
import os
from pathlib import Path
import re
import secrets
import sys
import time

import computer_documents as documents
from computer_materials import catalogue, selected
from computer_runtime import (REFS, checked, folder, load, locked, mkdir, replace, require,
                              runtime, save, sha, state)
from life_state import LifeError, configured, key, need, ordinary

ID = re.compile("[0-9a-f]{32}")
ACTIONS = {
    "status": set(), "list": {"source","query","subdir","offset"},
    "read": {"source","subdir","ids","offset"}, "collect": {"source","subdir","ids"},
    "experiment": {"source","subdir","ids","code","params","table_step"},
    "table": {"source","subdir","ids","rows","office","fit"},
    "report": {"title","body","office","sources","experiment","job"},
    "observe": {"app"}, "press": {"button"}, "results": {"job","step","offset","format"},
    "artifact": {"job","step","format"},
}
MUTATIONS = frozenset(("collect","experiment","report","table","observe","press"))
EXPORTS = {"pdf":"report.pdf", "docx":"report.docx", "xlsx":"table.xlsx",
           "markdown":"report.md", "plot":"figure-1.png"}
TITLES = {"collect":"整理资料", "experiment":"运行实验", "report":"撰写报告",
          "screenshot":"电脑主屏截图", "draft":"填写未发送草稿",
          "table":"制作表格", "observe":"查看已交出的窗口", "press":"操作已交出的窗口"}


def identifier(value):
    need(type(value) is str and ID.fullmatch(value), "invalid_reference")
    return value


def small(value, limit):
    need(type(value) is str and 0<len(value.strip()) <= limit and not documents.SECRET.search(value)
         and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", value), "invalid_text")
    return value.strip()


def jobs(store):
    return mkdir(folder(store) / "jobs")


def job_folder(store, job):
    path = jobs(store) / identifier(job)
    ordinary(path, directory=True)
    return path


def list_jobs(store):
    path = folder(store) / "recent.json"
    return load(path)["items"] if path.exists() else []


def receipts(store, job):
    path = job_folder(store, job) / "steps.json"
    return load(path)["steps"] if path.exists() else []


def latest(store, job, step):
    steps = receipts(store, job)
    row = next((row for row in steps if row["step"] == step), None)
    need(row and row["status"] in ("done","partial","failed"), "no_result")
    path = job_folder(store, job) / identifier(step)
    ordinary(path, directory=True)
    return path, row


def note(store, job, step, action, status, outputs=(), code=None, *, started=None):
    base = folder(store)
    directory = mkdir(jobs(store) / job)
    rows = receipts(store, job)
    entry = dict(job=job, step=step, action=action, label=TITLES[action], status=status,
                 at=int(time.time()*1000), outputs=list(outputs), code=code)
    if started is not None:
        entry["elapsed_ms"] = max(0,round((time.perf_counter()-started)*1000))
    rows = [entry] + [r for r in rows if r["step"] != step]
    save(directory / "steps.json", {"steps": rows})
    recent = [entry] + [r for r in list_jobs(store) if r["job"] != job]
    save(base / "recent.json", {"items": recent[:20]})


def timing(row):
    # A tool step, excluding model inference and QQ delivery. Earlier
    # receipts with no measurement must not show a fictitious zero.
    elapsed = row.get("elapsed_ms")
    return {"elapsed_ms":elapsed} if type(elapsed) is int and 0 <= elapsed < 86400000 else {}


def active_state(store):
    from computer_sky import handoff
    value = state(store)
    revision = value["revision"]
    grant = handoff(store, revision) if value["enabled"] else {"status":"idle"}
    window = {k:grant[k] for k in ("app","status","expires","readout","source") if k in grant}
    latest_jobs = list_jobs(store)[:8]
    for row in latest_jobs:
        if row.get("action") == "draft" and row["status"] == "unconfirmed":
            row.update(status="draft_unknown", code="draft_unconfirmed_no_retry")
        if row["status"] == "captured" and time.time()*1000-row["at"] > 45000:
            row.update(status="interrupted",code="screen_expired")
        if row["status"] == "running" and time.time()*1000-row["at"] > 105000:
            row["status"]="interrupted"
        row["results"] = []
        try:
            for result in receipts(store,row["job"]):
                if result["status"] not in ("done","partial","failed") or result["action"] not in ("experiment","report","collect","table"):
                    continue
                row["results"].append({k:result[k] for k in ("step","label","at","status")} | timing(result))
                if len(row["results"]) >= 8:
                    break
        except (LifeError, OSError, ValueError):
            continue
    # Avoid publishing paths, filenames, immutable source hashes or task inputs on the panel.
    return dict(**{k:value[k] for k in ("revision","status","enabled","progress","code","version","capabilities") if k in value},
                window=window, readout_supported=Path(__file__).with_name("computer_display.py").is_file(),
                draft_supported=Path(__file__).with_name("computer_draft.py").is_file(),
                screen_enabled=value["enabled"] and type(value.get("screen_since")) is int,
                vision_enabled=value["enabled"] and all(type(value.get(k)) is int for k in ("screen_since","vision_since")),
                window_enabled=value["enabled"] and type(value.get("window_since")) is int,
                providers=REFS, recent=[{k:row[k] for k in
                    ("job","label","status","at","code","results")} | timing(row) for row in latest_jobs])


def control(store, body):
    from computer_runtime import manage
    from computer_sky import lend, node
    import subprocess
    name = body["action"].removeprefix("computer_")
    extra = {"lend":{"app"}, "open":{"job","step"}}.get(name,set())
    if name=="lend" and "readout" in body:
        need(body["readout"] is True and Path(__file__).with_name("computer_display.py").is_file())
        extra.add("readout")
    need(set(body) == {"action","revision"} | extra and type(body["revision"]) is int)
    revision = body["revision"]
    need(revision == state(store)["revision"],"stale_revision",409)
    if name=="open":
        need(os.name=="nt" and any(r["job"]==body["job"] for r in list_jobs(store)), "no_result")
        path, row = latest(store,body["job"],body["step"])
        need(row["action"] in ("experiment","report","collect","table"),"no_result")
        # Open only an actor-owned task folder. Never open an uploaded document automatically.
        executable = Path(os.environ["SystemRoot"]) / "explorer.exe"
        subprocess.Popen([str(executable),str(path)], shell=False, close_fds=True,
                         creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    elif name=="lend":
        lend(store,body["app"],revision,readout=body.get("readout", False))
    else:
        if name in ("install","enable"):
            node()
        manage(store,name,revision)


def document_result(directory, name, data):
    replace(directory / name, data)
    return dict(name=name, bytes=len(data), sha256=sha(data))


def from_result(store, job, step, filename):
    directory, row = latest(store, job, step)
    ref = next((r for r in row["outputs"] if r["name"]==filename), None)
    need(ref, "artifact_unavailable")
    file = directory / filename
    return file, checked(file, digest=ref["sha256"])


def page(text, offset=0):
    need(type(offset) is int and 0<=offset<=len(text),"invalid_offset")
    end = offset+5500
    return dict(text=text[offset:end], next=end if end<len(text) else None, untrusted=True)


def result(store, job, args):
    if "step" not in args:
        need("format" not in args and args["action"]!="artifact", "artifact_unavailable")
        return dict(job=job, steps=receipts(store,job)[:24]) if "job" in args else dict(recent=list_jobs(store))
    step = identifier(args["step"])
    _, info = latest(store, job, step)
    if args["action"] == "artifact" or "format" in args:
        fmt = args.get("format")
        need(type(fmt) is str and fmt in EXPORTS and info["status"] in ("done","partial"), "artifact_unavailable")
        path, raw = from_result(store, job, step, EXPORTS[fmt])
        need(len(raw)<=10*1024*1024, "artifact_too_large")
        if args["action"]=="artifact":
            return dict(path=str(path), name=path.name, sha256=sha(raw), bytes=len(raw))
        # Read only a hash-verified artifact. This never selects it for delivery.
        need(fmt!="plot","no_extractable_text")
        doc = documents.read_data(raw,path.name,runtime(store))
        return dict(job=job,step=step,format=fmt,bytes=len(raw),sha256=sha(raw),
                    **page(doc["text"],args.get("offset",0)),
                    **{k:doc[k] for k in ("pages","sheets","read_sheet") if k in doc})
    _, raw = from_result(store, job,step,"result.json")
    return dict(**info, **page(raw.decode("utf8"), args.get("offset",0)))


def collect(directory, materials, check):
    items = []
    for i, (material, raw, _, meta) in enumerate(materials,1):
        ext = material.file.suffix.lower()
        kind = "数据" if ext in documents.TABLES else "代码" if ext in (".py",".ipynb",".r",".m") else "文献"
        target = mkdir(directory / kind)
        name = f"{i:02}-" + material.name
        if kind == "代码":
            name += ".txt"
        check()
        replace(target/name, raw)
        checked(target/name, digest=meta["sha256"])
        items.append(dict(**meta, group=kind, copy=name))
    need(items, "select_materials_first")
    return dict(copied=len(items), materials=items)


def number(value):
    if re.fullmatch(r"-?(?:0|[1-9]\d{0,13})(?:\.\d{1,12})?(?:[Ee][+-]?\d{1,2})?", value):
        n = int(value) if re.fullmatch(r"-?\d+",value) else float(value)
        if math.isfinite(n) and abs(n) < 1e15:
            return n
    return value


def table_rows(args, materials):
    rows = args.get("rows")
    if rows is not None:
        need(not args.get("ids") and type(rows) is list, "provide_one_table")
        return rows, []
    need(len(args.get("ids",[])) == 1,"select_one_table")
    _, _, data, info = next(materials)
    need(data["format"] in ("csv","tsv"),"select_one_table")
    rows = []
    for row in csv.reader(io.StringIO(data["text"]),delimiter="\t" if data["format"]=="tsv" else ","):
        if row:
            rows.append([number(s) for s in row])
            need(len(rows) <= 20000, "table_too_large")
    return rows, [info]


def use_office(store, app, directory, check, fit=False):
    from computer_office import verify
    check()
    try:
        details = verify(runtime(store),directory,app,check,fit=fit)
        return dict(application=app, verified=True, **details)
    except (LifeError, OSError) as e:
        check()
        return dict(application=app, verified=False, reason=e.code if isinstance(e,LifeError) else "office_unavailable")


def table_input(store, job, args, check):
    """Re-use only a completed workbook from this job. No path, new source or Python attachment."""
    need(not any(k in args for k in ("ids","source","subdir")), "provide_one_table")
    step = identifier(args["table_step"])
    _,row = latest(store,job,step)
    need(row["action"]=="table" and row["status"]=="done", "verified_table_required")
    check()
    path,raw = from_result(store,job,step,"table.xlsx")
    data = documents.read_data(raw,path.name,runtime(store))
    need(data.get("format")=="csv" and data.get("sheets")==1, "verified_table_required")
    check()
    yield None, raw, data, dict(name=path.name, step=step, bytes=len(raw), sha256=sha(raw))


def experiment(store, directory, materials, args, check, write):
    from computer_lab import run
    inputs, sources = [], []
    for _, _, data, meta in materials:
        inputs.append(data)
        sources.append(meta)
        need(sum(len(d["text"]) for d in inputs) <= 4000000, "experiment_too_large")
    params = args.get("params",{})
    need(type(params) is dict and len(json.dumps(params, allow_nan=False)) <= 48000,"invalid_params")
    code = args.get("code")
    need(type(code) is str and not documents.SECRET.search(code), "invalid_experiment")
    values, images = run(runtime(store), code, inputs, params, check)
    write("experiment.py.txt", code.encode("utf8"))
    for i, image in enumerate(images,1):
        write(f"figure-{i}.png",image)
    return dict(**values, figures=len(images), materials=sources, params=params)


def observations(values):
    names = {"slope":"斜率", "intercept":"截距", "mean":"均值", "n":"样本量", "r2":"决定系数",
             "p_value":"p 值", "accuracy":"准确率", "std":"标准差", "mean_y":"响应均值",
             "rmse":"均方根误差", "mse":"均方误差", "median":"中位数", "control":"对照组", "treatment":"实验组"}
    def display(value):
        if value is None:
            return "未提供"
        if isinstance(value, float):
            return format(value, ".8g")
        if isinstance(value, bool):
            return "是" if value else "否"
        if isinstance(value, dict):
            return "　·　".join(f"{names.get(k,k)} {display(v)}" for k,v in value.items())
        if isinstance(value,list):
            return "，".join(display(v) for v in value)
        return str(value)
    obj = values["result"]
    if obj is None:
        return values["stdout"].strip()
    if isinstance(obj,list) and obj and isinstance(obj[0],dict):
        return "\n".join(display(v) for v in obj)
    return display(obj)


def report(store, directory, request, args, job, check, write):
    title = small(args.get("title"), 112)
    body = small(args.get("body"), 30000)
    need("\n" not in title and not re.search(r"(?i)(?:[a-z]:[\\/]|file://|\\\\)", title+body), "no_local_links")
    sources = []
    ids = args.get("sources",[])
    need(type(ids) is list and len(ids)<=12, "invalid_sources")
    for sid in ids:
        source = next((s for s in request.get("references",[]) if s.get("id")==identifier(sid)), None)
        need(source, "unknown_source")
        sources.append(small(source["title"],220) + " · " + small(source["url"],2048))
    charts = []
    if args.get("experiment"):
        step = identifier(args["experiment"])
        job = identifier(args.get("job",job))
        _, row = latest(store,job,step)
        need(row["action"]=="experiment" and row["status"]=="done", "successful_experiment_required")
        _, raw = from_result(store,job,step,"result.json")
        values = json.loads(raw)
        for i in range(values["figures"]):
            charts.append(from_result(store,job,step,f"figure-{i+1}.png")[1])
        sources.extend(m["name"] for m in values["materials"])
        evidence = observations(values)
        if evidence:
            body += "\n\n## 实测数据\n" + evidence[:3000] + ("… 完整输出见结果文件" if len(evidence)>3000 else "")
    body = small(body, 34500)
    raw = documents.docx(title, body, sources, charts)
    need(title in documents.read_data(raw,"report.docx",runtime(store))["text"], "report_check_failed")
    write("report.docx", raw)
    md = "# " + title + "\n\n" + body
    for i, image in enumerate(charts,1):
        name = f"figure-{i}.png"
        write(name, image)
        md += f"\n\n![图 {i}]({name})"
    if sources:
        md += "\n\n## 资料来源\n" + "\n".join("- " + source for source in sources)
    write("report.md",(md+"\n").encode("utf8"))
    out = dict(title=title, figures=len(charts), sources=sources, experiment=args.get("experiment"),
               experiment_job=job if args.get("experiment") else None)
    if args.get("office"):
        out["office"] = use_office(store,"word",directory,check)
        if out["office"]["verified"]:
            write("report.pdf",checked(directory/"report.pdf"))
    return out


def mutate(store, request, args, check, revision):
    from computer_sky import operate
    action = args["action"]
    job, step = identifier(request["job"]), identifier(request["step"])
    destination = mkdir(jobs(store) / job)
    signature = sha(json.dumps(args, sort_keys=True, allow_nan=False).encode())
    rows = receipts(store, job)
    if any(r["step"]==step for r in rows):
        path, info = latest(store,job,step)
        meta = load(path/"receipt.json")
        need(meta.get("signature")==signature and action not in ("observe","press"), "step_already_used")
        return meta["value"]
    need(len(rows)<48, "task_step_limit")
    work = mkdir(destination / ("." + step + "-" + secrets.token_hex(5)))
    outputs = []
    def write(file, raw):
        check()
        outputs.append(document_result(work, file, raw))
    check()
    started = time.perf_counter()
    note(store,job,step,action,"running")
    try:
        materials = selected(store, request,args,check)
        if action == "experiment":
            if "table_step" in args:
                materials = table_input(store,job,args,check)
            details = experiment(store,work,materials,args,check,write)
        elif action == "collect":
            details = collect(work,materials,check)
        elif action == "table":
            rows, sources = table_rows(args,materials)
            raw = documents.xlsx(rows)
            documents.read_data(raw, "table.xlsx",runtime(store))
            write("table.xlsx",raw)
            details = dict(rows=len(rows), columns=max(map(len,rows)), materials=sources)
            if args.get("office") or args.get("fit"):
                details["office"] = use_office(store,"excel",work,check,fit=args.get("fit",False))
        elif action == "report":
            details = report(store,work,request,args,job,check,write)
        else:
            details = operate(store, revision, action, args.get("button"), check, app=args.get("app"),
                              job=job, proof=request.get("window_proof"), text=request.get("direct_text"),
                              expected_reading=request.get("control_reading"))
        # Only the current model turn receives the live reading. The computer
        # task files, receipts and panel must not retain a previous result.
        reading = details.pop("reading", None) if action in ("observe", "press") else None
        raw = json.dumps(details, ensure_ascii=False,allow_nan=False,indent=2).encode()
        write("result.json", raw)
        status = "done"
        if details.get("ok") is False:
            status = "failed"
        if details.get("office",{}).get("verified") is False:
            status = "partial"
        overview = dict(details)
        if action == "experiment":
            overview.pop("params")
            overview["stdout"] = details["stdout"][:3000]
            if len(json.dumps(overview["result"]))>4500:
                overview["result"] = json.dumps(details["result"],ensure_ascii=False)[:3000]+"…"
                overview["see_results"] = True
        value = dict(job=job, step=step, status=status, data=overview,
                     output=[o["name"] for o in outputs], untrusted=True)
        save(work/"receipt.json",dict(signature=signature,value=value))
        with locked(folder(store),"control"):
            check()
            need(not (destination/step).exists(), "step_already_used")
            work.rename(destination/step)
            note(store, job, step, action, status, outputs, started=started)
        if reading:
            overview["reading"] = reading
        return value
    except Exception as err:
        code = err.code if isinstance(err,LifeError) else "step_failed"
        note(store,job,step,action,"interrupted" if code in ("computer_stopped","computer_disabled") else "error",
             code=code,started=started)
        raise


def screen_request(store, request):
    """A fixed bridge-only protocol. Never expose the raw frame as a tool result.

    The job is keyed by the incoming message, not the model's call or a retry.
    Mark it consumed before showing the notice. A crash cannot authorize replay.
    """
    from computer_screen import primary
    need(set(request)=={"tool","cwd","agent_preset","conversation_key","job","screen_at","revision","args"}
         and set(request["args"])=={"action"}, "invalid_screen_request",403)
    job = identifier(request["job"])
    step = key("screen",job)
    action = request["args"]["action"]
    at = request["screen_at"]
    need(action in ("capture","authorize","accepted","uncertain","review") and type(at) is int, "invalid_screen_request",403)
    revision = request["revision"]
    need(type(revision) is int or action=="capture" and revision is None, "invalid_screen_request")

    def check():
        require(store, revision)
        current = state(store)
        enabled = current.get("screen_since")
        need(type(enabled) is int, "screen_off",403)
        age = int(time.time()*1000)-at
        need(enabled <= at and -3000 <= age <= (300000 if action=="review" else 45000), "screen_expired",403)
        since = current.get("vision_since")
        return type(since) is int and since <= at

    if action == "capture":
        revision = require(store,revision)
    with locked(folder(store),"task"):
        if action == "capture":
            check()
            need(not (jobs(store)/job).exists(), "screen_already_attempted",409)
            note(store,job,step,"screenshot","running")
            try:
                from computer_draft import screen_anchor
                armed = check() and type(state(store).get("window_since")) is int
                prior = screen_anchor(job) if armed else None
                data = primary(check)
                vision = check()
                extra = {}
                if vision and prior and prior == screen_anchor(job):
                    extra["draft_anchor"] = prior
                # Record only the stage. No image file, digest, desktop title
                # or conversation text is written to the computer workspace.
                note(store,job,step,"screenshot","captured")
                return dict(revision=revision, jpeg=base64.b64encode(data).decode("ascii"), vision=vision, **extra)
            except Exception as exc:
                code = exc.code if isinstance(exc, LifeError) else "screen_unavailable"
                note(store,job,step,"screenshot","error",code=code)
                raise LifeError(code) from exc

        previous = receipts(store,job)
        need(len(previous)==1 and previous[0]["step"]==step and previous[0]["action"]=="screenshot",
             "invalid_screen_request")
        if action=="review":
            # This read-only check cannot recapture or return any pixels.
            need(previous[0]["status"]=="accepted" and check(), "screen_review_unavailable",403)
        elif action=="authorize":
            check()
            need(previous[0]["status"]=="captured", "screen_already_attempted")
            note(store,job,step,"screenshot","unconfirmed")
            check()
        else:
            need(previous[0]["status"]=="unconfirmed", "screen_already_attempted")
            note(store,job,step,"screenshot","accepted" if action=="accepted" else "unconfirmed")
        return dict(revision=revision, stage=action)


def dispatch(store, request):
    args = request["args"]
    action = args.get("action")
    need(type(action) is str and action in ACTIONS and set(args)-{"action"} <= ACTIONS[action], "invalid_computer_action")
    for field in ("office","fit"):
        need(field not in args or type(args[field]) is bool)
    if "control_reading" in request:
        need(action=="press" and type(request["control_reading"]) is dict,"invalid_computer_action")
    if "window_proof" in request:
        need(action in ("observe","press") and type(request["window_proof"]) is dict, "invalid_computer_action")
    if action=="status":
        info = active_state(store)
        if info["enabled"] and info["status"] == "ready":
            try:
                from computer_bench import glance
                info.update(glance(store, info["revision"]))
            except (ImportError, OSError, LifeError, ValueError, KeyError, TypeError, AttributeError):
                pass  # A missing optional diagnostic must not block the primary task.
        return info
    revision = require(store,request.get("revision"))
    check = lambda: require(store,revision)
    if action=="list":
        value = catalogue(store,request,args)
    elif action=="read":
        need(len(args.get("ids",[]))==1, "select_one_material")
        _, _, data, metadata = next(selected(store,request,args,check))
        value = dict(**metadata, **page(data.pop("text"),args.get("offset",0)), **{k:v for k,v in data.items() if k!="name"})
    elif action in ("results","artifact"):
        value = result(store,identifier(args.get("job",request["job"])),args)
    else:
        with locked(folder(store),"task"):
            value = mutate(store,request,args,check,revision)
    check()
    return dict(revision=revision, **value)


def invoke(request):
    from project_conf import work_dir
    need(type(request) is dict and type(request.get("args")) is dict)
    need(Path(request["cwd"]).absolute()==Path(work_dir()).absolute(), "workspace_mismatch",403)
    if request["tool"]=="qq_public_web":
        from computer_web import browse
        need(set(request["args"]) <= {"action","query","url","offset"})
        return browse(request["args"],lambda:None)
    need(request["tool"] in ("qq_computer","qq_screen_transport","qq_window_release","qq_draft_transport") and type(request.get("conversation_key")) is str
         and type(request.get("agent_preset")) is str, "primary_private_scope_required",403)
    store = configured(workspace=request["cwd"],preset=request["agent_preset"],scope=request["conversation_key"])
    if request["tool"]=="qq_screen_transport":
        return screen_request(store, request)
    if request["tool"]=="qq_draft_transport":
        from computer_draft import dispatch as draft
        return draft(store, request)
    if request["tool"]=="qq_window_release":
        from computer_window import release
        # An interrupted first observation may have no revision receipt.
        # Release still requires the same actor, job and exact grant binding.
        need(not request["args"] and (type(request.get("revision")) is int or request["revision"] is None),
             "invalid_computer_action")
        revision = require(store,request["revision"])
        return release(store,revision,request["job"],request["window_proof"],request["direct_text"])
    return dispatch(store,request)


def main():
    try:
        need(sys.argv[1:]==["--stdin-json"])
        data = sys.stdin.buffer.read(512*1024+1)
        need(len(data)<=512*1024, "task_too_large")
        result = dict(ok=True, value=invoke(json.loads(data)))
    except Exception as err:
        code = err.code if isinstance(err,LifeError) else "material_not_found" if isinstance(err,FileNotFoundError) else "computer_task_failed"
        result = dict(ok=False, code=code)
    sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False,allow_nan=False).encode("utf8"))


if __name__ == "__main__":
    main()
