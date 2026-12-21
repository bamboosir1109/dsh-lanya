"""Literal, bounded inputs and generated documents. Never open originals in Office."""
import csv
import io
import json
import math
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZIP_DEFLATED

from computer_runtime import PDF, PINNED, checked
from life_state import need, LifeError

EXTENSIONS = frozenset(".csv .tsv .txt .md .pdf .docx .xlsx .pptx .tex .py .ipynb .m .r".split())
TABLES = {".csv", ".tsv", ".xlsx"}
OFFICE = {".docx", ".xlsx", ".pptx"}
MAX_FILE = 12 * 1024 * 1024
MAX_TEXT = 2000000
MAX_CELLS = 160000
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
X = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
SECRET = re.compile(r"(?im)-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:api[ _-]?key|access[ _-]?token|secret|"
                    r"password|passwd|cookie|authorization|口令|密码|令牌|私钥)['\"]?\s*[:=：]\s*['\"]?\S{4,}|"
                    r"\b(?:sk-|gh[pousr]_)[A-Za-z0-9_-]{18,}")


def plain_text(raw):
    need(b"\0" not in raw, "binary_text")
    for charset in ("utf-8-sig", "gb18030"):
        try:
            value = raw.decode(charset)
            need(not re.search("[\x00-\x08\x0b\x0c\x0e-\x1f]", value), "binary_text")
            return value
        except UnicodeDecodeError:
            pass
    raise LifeError("unknown_text_encoding")


def xml_part(book, member):
    info = book.getinfo(member)
    need(info.file_size <= MAX_FILE and info.compress_type in (0, ZIP_DEFLATED), "unsupported_office")
    raw = book.read(member)
    need(b"\0" not in raw and b"<!DOCTYPE" not in raw.upper() and b"<!ENTITY" not in raw.upper(),
         "unsafe_markup")
    return ET.fromstring(raw.decode("utf-8-sig"))


def spreadsheet(book, names):
    shared = []
    if "xl/sharedStrings.xml" in names:
        shared = ["".join(it.itertext()) for it in xml_part(book, "xl/sharedStrings.xml")]
    sheets = sorted((n for n in names if re.fullmatch(r"xl/worksheets/sheet\d{1,4}\.xml", n)),
                    key=lambda n:int(re.search(r"(\d+)\.xml", n)[1]))
    need(0 < len(sheets) <= 64, "unsupported_workbook")
    output = []
    for sheet in sheets[:1]:
        cells = total = 0
        writer = csv.writer(buf := io.StringIO(), lineterminator="\n")
        for row in xml_part(book, sheet).iterfind(".//{*}sheetData/{*}row"):
            fields = []
            for c in row.findall("{*}c"):
                match = re.fullmatch(r"([A-Z]{1,3})\d{1,8}", c.get("r", ""))
                col = 0
                for char in match[1] if match else "":
                    col = col * 26 + ord(char) - 64
                need(col <= 512, "table_too_wide")
                fields.extend([""] * (col - len(fields) - 1))
                val = c.findtext("{*}v") or ""
                if c.get("t") == "s":
                    need(val.isdecimal() and int(val) < len(shared), "unsupported_workbook")
                    val = shared[int(val)]
                elif c.get("t") == "inlineStr":
                    val = "".join(v.text or "" for v in c.iterfind(".//{*}t"))
                elif not val and c.find("{*}f") is not None:
                    raise LifeError("uncached_formula")
                fields.append(val)
                total += len(val)
                need(total < MAX_TEXT, "table_too_large")
            cells += len(fields)
            need(cells <= MAX_CELLS and len(fields) <= 512, "table_too_large")
            writer.writerow(fields)
        output.append(buf.getvalue())
    return output[0], len(sheets)


def office_text(raw, ext):
    with ZipFile(io.BytesIO(raw)) as book:
        entries = book.infolist()
        names = {item.filename for item in entries}
        need(0 < len(entries) == len(names) <= 1200 and sum(i.file_size for i in entries) <= 48*1024*1024 and
             not any(re.search(r"(?i)vbaproject|/embeddings/|activex/|externallinks/", n) for n in names),
             "unsupported_office")
        if ext == ".xlsx":
            content, sheets = spreadsheet(book, names)
            return content, dict(sheets=sheets, read_sheet=1, format="csv")
        parts = ["word/document.xml"] if ext == ".docx" else sorted(
            [m for m in names if re.fullmatch(r"ppt/slides/slide\d{1,4}\.xml", m)],
            key=lambda m:int(re.search(r"(\d+)\.xml", m)[1]))
        need(0 < len(parts) <= 180, "unsupported_office")
        lines = []
        for part in parts:
            for p in xml_part(book, part).iterfind(".//{*}p"):
                line = "".join(t.text or "" for t in p.iterfind(".//{*}t"))
                if line.strip():
                    lines.append(line)
        return "\n".join(lines), dict(format="text")


def pdf_text(raw, runtime):
    wheel = runtime / PDF
    checked(wheel, digest=PINNED[PDF][1])
    sys.path.insert(0, str(wheel))
    try:
        from pypdf import PdfReader
        from pypdf._page import PageObject
        reader = PdfReader(io.BytesIO(raw), strict=False)
        need(not reader.is_encrypted and 0 < len(reader.pages) <= 600, "pdf_locked_or_large")
        chunks, total = [], 0
        for page in reader.pages:
            need(isinstance(page, PageObject), "unsupported_pdf")
            chunk = page.extract_text() or ""
            total += len(chunk)
            need(total <= MAX_TEXT, "text_too_large")
            chunks.append(chunk)
        return "\n".join(chunks), dict(format="text", pages=len(chunks))
    finally:
        sys.path.remove(str(wheel))


def read_data(raw, name, runtime):
    ext = Path(name).suffix.lower()
    need(ext in EXTENSIONS and 0 < len(raw) <= MAX_FILE, "unsupported_material")
    try:
        if ext in OFFICE:
            body, meta = office_text(raw, ext)
        elif ext == ".pdf":
            body, meta = pdf_text(raw, runtime)
        else:
            body, meta = plain_text(raw), dict(format=ext[1:])
            if ext == ".ipynb":
                cells = json.loads(body).get("cells", [])
                body = "\n\n".join("".join(c["source"]) for c in cells if c.get("cell_type") in ("code", "markdown"))
    except LifeError:
        raise
    except Exception as exc:
        raise LifeError("unreadable_material") from exc
    need(body.strip(), "no_extractable_text")
    need(len(body) <= MAX_TEXT, "text_too_large")
    need(not SECRET.search(body), "sensitive_material")
    return dict(name=name, text=body, **meta)


def text(s):
    need(isinstance(s, str) and not re.search("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", s),
         "invalid_text")
    return escape(s)


def archive(entries):
    buf = io.BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as zipped:
        for name, xml in entries.items():
            zipped.writestr(name, xml if isinstance(xml, bytes) else (XML + xml).encode("utf-8"))
    return buf.getvalue()


def package(main, kind, extra=""):
    return {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>'
        f'<Override PartName="/{main}" ContentType="application/vnd.openxmlformats-officedocument.{kind}.main+xml"/>'
        + extra + '</Types>',
        "_rels/.rels": f'<Relationships xmlns="{PKG}"><Relationship Id="rId1" Type="{REL}/officeDocument" '
        f'Target="{main}"/></Relationships>'}


def content_lines(title, body, sources):
    yield "title", title
    for line in body.splitlines():
        s = line.strip()
        if not s:
            continue
        heading = re.match(r"^#{1,4}\s+(.+)", s)
        yield ("heading", heading[1]) if heading else ("body", re.sub(r"^[-*]\s+", "• ", s))
    if sources:
        yield "heading", "资料来源"
        for i, source in enumerate(sources, 1):
            yield "source", f"[{i}] {source}"


def docx(title, body, sources, charts):
    entries = package("word/document.xml", "wordprocessingml.document")
    parts, images = [], []
    styles = {"title":(37, "17365C"), "heading":(28, "006B63"), "body":(22,"203247"), "source":(18, "456381")}
    # References follow the experimental figures, including when the figures
    # fill a page by themselves.
    sources_at = None
    for style, line in content_lines(title, body, sources):
        if style=="heading" and line=="资料来源" and sources:
            sources_at = len(parts)
        size, color = styles[style]
        heavy = "<w:b/>" if style in ("heading","title") else ""
        keep = "<w:keepNext/>" if heavy else ""
        parts.append(f'<w:p><w:pPr>{keep}<w:spacing w:before="{136 if heavy else 20}" w:after="88" '
                     f'w:line="296" w:lineRule="auto"/></w:pPr><w:r><w:rPr>'
                     f'<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Microsoft YaHei"/>'
                     f'{heavy}<w:color w:val="{color}"/><w:sz w:val="{size}"/></w:rPr>'
                     f'<w:t xml:space="preserve">{text(line)}</w:t></w:r></w:p>')
    references = [] if sources_at is None else parts[sources_at:]
    if references:
        parts = parts[:sources_at]
    for i, data in enumerate(charts, 1):
        from androidd import verify_png
        width, height = verify_png(data)
        scale = min(5050000/width, (3380000 if width>=height else 5210000)/height, 11000)
        size = f'cx="{int(width*scale)}" cy="{int(height*scale)}"'
        entries[f"word/media/chart{i}.png"] = data
        images.append(f'<Relationship Id="rId{i}" Type="{REL}/image" Target="media/chart{i}.png"/>')
        parts.append('<w:p><w:pPr><w:jc w:val="center"/><w:spacing w:before="60" w:after="60"/></w:pPr>'
                     f'<w:r><w:drawing><wp:inline><wp:extent {size}/><wp:docPr id="{i}" name="图 {i}"/>'
                     '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
                     f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{i}" name="图 {i}"/><pic:cNvPicPr/></pic:nvPicPr>'
                     f'<pic:blipFill><a:blip r:embed="rId{i}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
                     f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext {size}/></a:xfrm>'
                     '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
                     '</a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>')
    parts.extend(references)
    d = "http://schemas.openxmlformats.org/drawingml/2006/"
    entries["word/document.xml"] = (f'<w:document xmlns:w="{W}" xmlns:r="{REL}" xmlns:wp="{d}wordprocessingDrawing" '
        f'xmlns:a="{d}main" xmlns:pic="{d}picture"><w:body>' + "".join(parts) +
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1050" w:right="1340" '
        'w:bottom="1050" w:left="1340" w:header="760" w:footer="760" w:gutter="0"/></w:sectPr></w:body></w:document>')
    if images:
        entries["word/_rels/document.xml.rels"] = f'<Relationships xmlns="{PKG}">' + "".join(images) + '</Relationships>'
    return archive(entries)


def column(i):
    value = ""
    while i:
        i, part = divmod(i-1, 26)
        value = chr(65+part) + value
    return value


def xlsx(rows):
    need(type(rows) is list and 0 < len(rows) <= 20000, "empty_or_large_table")
    count, parts, widths = 0, [], {}
    for i, row in enumerate(rows, 1):
        need(type(row) is list and 0 < len(row) <= 128, "invalid_table")
        cells = []
        count += len(row)
        need(count <= MAX_CELLS, "table_too_large")
        for j, item in enumerate(row,1):
            where = f"{column(j)}{i}"
            numeric = type(item) in (int,float) and abs(item) < 1e15 and math.isfinite(item)
            val = "" if item is None else str(item)
            need(len(val)<=16000 and type(item) in (str,int,float,bool,type(None)), "invalid_table")
            widths[j] = min(55,max(widths.get(j,13),sum(2 if ord(c)>127 else 1 for c in val)+3))
            # Treat even user strings starting with =,+,-,@ as literal inline text.
            cells.append(f'<c r="{where}"><v>{val}</v></c>' if numeric else
                         f'<c r="{where}" t="inlineStr"><is><t xml:space="preserve">{text(val)}</t></is></c>')
        parts.append(f'<row r="{i}">' + "".join(cells) + "</row>")
    cols = "".join(f'<col min="{j}" max="{j}" width="{w}" customWidth="1"/>' for j,w in widths.items())
    entries = package("xl/workbook.xml", "spreadsheetml.sheet",
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
    entries["xl/workbook.xml"] = (f'<workbook xmlns="{X}" xmlns:r="{REL}"><sheets>'
                                  '<sheet name="数据" sheetId="1" r:id="rId1"/></sheets></workbook>')
    entries["xl/_rels/workbook.xml.rels"] = (f'<Relationships xmlns="{PKG}"><Relationship Id="rId1" Type="{REL}/worksheet" '
                                             'Target="worksheets/sheet1.xml"/></Relationships>')
    entries["xl/worksheets/sheet1.xml"] = (f'<worksheet xmlns="{X}"><sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
        f'<cols>{cols}</cols><sheetData>' + ''.join(parts) +
        f'</sheetData><autoFilter ref="A1:{column(len(widths))}{len(rows)}"/></worksheet>')
    return archive(entries)
