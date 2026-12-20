"""Section-aware chunking. Chunks never cross section boundaries, carry page and section
metadata for citations, and overlap slightly so facts at boundaries stay retrievable."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.ingestion.parsers import Segment


@dataclass
class ChunkDraft:
    text: str
    page: int | None
    section: str
    kind: str


def _split_long(text: str, size: int, overlap: int) -> list[str]:
    if len(text) <= size:
        return [text]
    sentences = re.split(r"(?<=[.!?])\s+|\n+", text)
    parts, cur = [], ""
    for s in sentences:
        if len(cur) + len(s) + 1 > size and cur:
            parts.append(cur.strip())
            cur = cur[-overlap:] + " " + s
        else:
            cur = f"{cur} {s}" if cur else s
        while len(cur) > size * 1.5:  # pathological single sentence
            parts.append(cur[:size])
            cur = cur[size - overlap:]
    if cur.strip():
        parts.append(cur.strip())
    return parts


def chunk_segments(segments: list[Segment], size: int = 1100, overlap: int = 150) -> list[ChunkDraft]:
    out: list[ChunkDraft] = []
    buf: list[Segment] = []

    def flush():
        if not buf:
            return
        text = "\n".join(s.text for s in buf)
        for part in _split_long(text, size, overlap):
            out.append(ChunkDraft(part, buf[0].page, buf[0].section, "text"))
        buf.clear()

    for seg in segments:
        if seg.kind == "table":
            flush()
            for part in _split_long(seg.text, size * 2, 0):
                out.append(ChunkDraft(part, seg.page, seg.section, "table"))
            continue
        if buf and (seg.section != buf[0].section or seg.page != buf[-1].page and sum(len(s.text) for s in buf) > size // 2):
            flush()
        buf.append(seg)
        if sum(len(s.text) for s in buf) >= size:
            flush()
    flush()
    return [c for c in out if c.text.strip()]
