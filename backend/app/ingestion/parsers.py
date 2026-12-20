"""Text extraction with structure: pages, headings/sections and tables."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass


@dataclass
class Segment:
    text: str
    page: int | None = None
    section: str = ""
    kind: str = "text"  # text | table


class ParseError(Exception):
    pass


SUPPORTED = {
    "application/pdf": "pdf", ".pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx", ".docx": "docx",
    "text/plain": "txt", ".txt": "txt", "text/markdown": "md", ".md": "md",
    "text/csv": "csv", ".csv": "csv",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx", ".xlsx": "xlsx",
}


def detect_kind(filename: str, mime: str) -> str | None:
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return SUPPORTED.get(ext) or SUPPORTED.get(mime)


def _looks_like_heading(line: str) -> bool:
    s = line.strip()
    if not s or len(s) > 90 or s.endswith((".", ",", ";", ":")) and not re.match(r"^\d+(\.\d+)*\.?\s", s):
        return False
    if re.match(r"^(\d+(\.\d+)*\.?|[IVX]+\.)\s+\S", s):
        return True
    words = s.split()
    return 1 <= len(words) <= 10 and (s.isupper() or sum(w[0].isupper() for w in words if w[0].isalpha()) >= max(1, len(words) - 1))


def parse_markdown(text: str) -> list[Segment]:
    segs: list[Segment] = []
    section, buf, in_table, table_buf = "", [], False, []

    def flush():
        if buf and "".join(buf).strip():
            segs.append(Segment("\n".join(buf).strip(), None, section))
        buf.clear()

    for line in text.splitlines():
        if line.strip().startswith("|"):
            if not in_table:
                flush()
                in_table = True
            table_buf.append(line)
            continue
        if in_table:
            segs.append(Segment("\n".join(table_buf), None, section, "table"))
            table_buf, in_table = [], False
        m = re.match(r"^(#{1,6})\s+(.*)", line)
        if m:
            flush()
            section = m.group(2).strip()
            continue
        buf.append(line)
    if in_table:
        segs.append(Segment("\n".join(table_buf), None, section, "table"))
    flush()
    return segs


def parse_text(text: str) -> list[Segment]:
    segs, section, buf = [], "", []
    for line in text.splitlines():
        if _looks_like_heading(line) and len(line.strip()) > 2:
            if buf and "".join(buf).strip():
                segs.append(Segment("\n".join(buf).strip(), None, section))
            buf, section = [], line.strip()
        else:
            buf.append(line)
    if buf and "".join(buf).strip():
        segs.append(Segment("\n".join(buf).strip(), None, section))
    return segs


def parse_pdf(data: bytes) -> tuple[list[Segment], int]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ParseError("The PDF is password protected.")
    except ParseError:
        raise
    except Exception as e:
        raise ParseError("The PDF could not be read.") from e
    segs: list[Segment] = []
    section = ""
    for i, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        buf: list[str] = []
        for line in text.splitlines():
            if _looks_like_heading(line):
                if buf and "".join(buf).strip():
                    segs.append(Segment("\n".join(buf).strip(), i, section))
                buf, section = [], line.strip()
            else:
                buf.append(line)
        if buf and "".join(buf).strip():
            segs.append(Segment("\n".join(buf).strip(), i, section))
    if not segs:
        raise ParseError("No extractable text found. Scanned PDFs need OCR, which is not enabled yet.")
    return segs, len(reader.pages)


def parse_docx(data: bytes) -> list[Segment]:
    import docx

    try:
        d = docx.Document(io.BytesIO(data))
    except Exception as e:
        raise ParseError("The Word document could not be read.") from e
    segs, section, buf = [], "", []
    body = d.element.body
    tables = iter(d.tables)
    paras = iter(d.paragraphs)
    for child in body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = next(paras)
            style = (p.style.name or "").lower() if p.style is not None else ""
            if style.startswith("heading") or style == "title":
                if buf:
                    segs.append(Segment("\n".join(buf), None, section))
                buf, section = [], p.text.strip()
            elif p.text.strip():
                buf.append(p.text.strip())
        elif tag == "tbl":
            t = next(tables)
            if buf:
                segs.append(Segment("\n".join(buf), None, section))
                buf = []
            rows = [" | ".join(c.text.strip() for c in r.cells) for r in t.rows]
            segs.append(Segment("\n".join(rows), None, section, "table"))
    if buf:
        segs.append(Segment("\n".join(buf), None, section))
    return segs


def _rows_to_segments(rows: list[list[str]], section: str) -> list[Segment]:
    if not rows:
        return []
    header, body = rows[0], rows[1:]
    segs = []
    for i in range(0, max(1, len(body)), 25):
        block = body[i:i + 25]
        lines = ["; ".join(f"{h}: {v}" for h, v in zip(header, r) if str(v).strip()) for r in block]
        segs.append(Segment(f"Columns: {', '.join(map(str, header))}\n" + "\n".join(lines), None,
                            f"{section} rows {i + 1}-{i + len(block)}", "table"))
    return segs


def parse_csv(data: bytes) -> list[Segment]:
    text = data.decode("utf-8-sig", errors="replace")
    rows = list(csv.reader(io.StringIO(text)))
    return _rows_to_segments(rows, "CSV")


def parse_xlsx(data: bytes) -> list[Segment]:
    import openpyxl

    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:
        raise ParseError("The spreadsheet could not be read.") from e
    segs = []
    for ws in wb.worksheets:
        rows = [["" if v is None else str(v) for v in r] for r in ws.iter_rows(values_only=True)]
        rows = [r for r in rows if any(c.strip() for c in r)][:5000]
        segs += _rows_to_segments(rows, f"Sheet {ws.title}")
    return segs


def parse(kind: str, data: bytes) -> tuple[list[Segment], int | None]:
    if kind == "pdf":
        return parse_pdf(data)
    if kind == "docx":
        return parse_docx(data), None
    if kind == "md":
        return parse_markdown(data.decode("utf-8", errors="replace")), None
    if kind == "txt":
        return parse_text(data.decode("utf-8", errors="replace")), None
    if kind == "csv":
        return parse_csv(data), None
    if kind == "xlsx":
        return parse_xlsx(data), None
    raise ParseError("Unsupported file type.")
