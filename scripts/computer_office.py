"""Verify only the freshly generated literal OOXML copy in an isolated Office instance."""
import json
import os
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from computer_documents import read_data
from computer_runtime import COM, PINNED, checked, sha
from computer_sky import locate, process
from life_state import LifeError, need, ordinary


def verify(root, directory, app, check, *, fit=False):
    binary = locate(root, app, check)
    name = "table.xlsx" if app == "excel" else "report.docx"
    target = directory / name
    digest = sha(checked(target))
    request = dict(root=str(root), directory=str(directory), binary=str(binary),
                   app=app, digest=digest, fit=bool(fit))
    # Let an in-flight COM call unwind and close its own hidden instance on
    # cancellation. The next confirmation will see EOF and refuse further work.
    result = process([sys.executable, "-I", "-S", "-B", Path(__file__)], request, check, 45,
                     cleanup_timeout=16)
    checked(target, digest=digest)
    if app == "word":
        raw = checked(directory / "report.pdf")
        pdf = read_data(raw, "report.pdf", root)
        need(len(raw) > 256 and pdf["pages"] == result["pages"], "pdf_verification_failed")
    return result


def permission():
    print('{"guard":true}', flush=True)
    need(sys.stdin.buffer.readline(32) == b"continue\n", "computer_stopped")


def calculate(app, docs, source, fit):
    app.EnableEvents = False
    book = docs.Open(str(source), 0, True)
    try:
        permission()
        sheet = book.Worksheets.Item(1)
        area = sheet.UsedRange
        n = int(area.Rows.Count)
        out = dict(rows=n, columns=int(area.Columns.Count))
        if fit:
            need(n >= 3 and out["columns"] >= 2, "invalid_fit_range")
            x, y = sheet.Range[f"A2:A{n}"], sheet.Range[f"B2:B{n}"]
            fn = app.WorksheetFunction
            need(fn.Count(x) == fn.Count(y) == n-1, "non_numeric_fit")
            out["fit"] = dict(slope=fn.Slope(y, x), intercept=fn.Intercept(y, x),
                              mean_y=fn.Average(y), n=n-1)
        return out
    finally:
        book.Close(False)


def publish(docs, source):
    target = source.with_suffix(".pdf")
    need(not ordinary(target, missing=True), "pdf_already_exists")
    doc = docs.Open(str(source), False, True, False)
    try:
        pages = int(doc.ComputeStatistics(2))
        # Disable opening the PDF and exporting personal document properties.
        permission()
        doc.ExportAsFixedFormat(str(target), 17, False, 0, 0, 1, 1, 0, False, False)
        return dict(pages=pages)
    finally:
        doc.Close(0)


def office(req):
    root, directory, binary = map(Path, (req["root"], req["directory"], req["binary"]))
    checked(root / COM, digest=PINNED[COM][1])
    sys.path.insert(0, str(root / COM))
    from comtypes.client import CreateObject
    excel = req["app"] == "excel"
    source = directory / ("table.xlsx" if excel else "report.docx")
    checked(source, digest=req["digest"])
    permission()
    app = CreateObject("Excel.Application" if excel else "Word.Application", dynamic=True)
    docs = app.Workbooks if excel else app.Documents
    # Never attach to a document the user is working on, or quit their instance.
    need(not app.Visible and not docs.Count, "office_instance_busy")
    try:
        need(Path(app.Path) == binary.parent, "office_path_mismatch")
        app.AutomationSecurity = 3
        app.DisplayAlerts = 0
        checked(source, digest=req["digest"])
        permission()
        if excel:
            return calculate(app, docs, source, req["fit"])
        return publish(docs, source)
    finally:
        if not docs.Count and not app.Visible:
            app.Quit()


if __name__ == "__main__":
    try:
        print(json.dumps({"result": office(json.loads(sys.stdin.buffer.readline(8192)))},
                         ensure_ascii=True, allow_nan=False))
    except Exception as error:
        print(json.dumps({"error": error.code if isinstance(error, LifeError) else "office_unavailable"}))
