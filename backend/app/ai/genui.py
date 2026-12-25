"""Generative UI: the model picks UI blocks that fit the request; this module validates them.

The model returns data, never markup or code to execute. Each block is checked on its own, so one
bad block is dropped instead of losing the answer. The browser renders the known block types only.

Where the numbers come from is decided here, not by the model. Every block with figures gets an `origin`:
  query     values are the executed rows of a database query (the model only names the columns)
  provided  every figure appears in what the user wrote or in the retrieved evidence
  ai        at least one figure was calculated, estimated or recalled by the model
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter, ValidationError, field_validator, model_validator

from app.ai.charts import bind_chart

MAX_BLOCKS = 4
Cell = str | int | float | bool | None
Tone = Literal["neutral", "good", "bad", "warn"]


class ChartBlock(BaseModel):
    type: Literal["chart"]
    title: str = Field(max_length=200)
    chart: Literal["bar", "line", "area", "pie", "scatter", "radar", "funnel", "heatmap", "histogram"]
    source: str | None = Field(default=None, description="Query label such as Q1 to chart that query's rows. Then leave rows empty.")
    x: str = Field(description="Column for the axis or slice names")
    y: list[str] = Field(min_length=1, max_length=6, description="Numeric column(s)")
    series: str | None = Field(default=None, description="Optional column that splits the data into series")
    stacked: bool = False
    columns: list[str] = Field(default_factory=list, max_length=12)
    rows: list[list[Cell]] = Field(default_factory=list, max_length=200, description="Plain numbers, no units or separators")


class DiagramBlock(BaseModel):
    type: Literal["diagram"]
    title: str = Field(max_length=200)
    code: str = Field(min_length=5, max_length=8000, description="Mermaid source")


class Stat(BaseModel):
    label: str = Field(max_length=120)
    value: str | int | float
    detail: str = Field(default="", max_length=200)
    tone: Tone = "neutral"


class StatsBlock(BaseModel):
    type: Literal["stats"]
    title: str = Field(default="", max_length=200)
    items: list[Stat] = Field(min_length=1, max_length=8)


class TableBlock(BaseModel):
    type: Literal["table"]
    title: str = Field(default="", max_length=200)
    columns: list[str] = Field(min_length=1, max_length=12)
    rows: list[list[Cell]] = Field(min_length=1, max_length=100)


class TimelineItem(BaseModel):
    when: str = Field(max_length=80)
    title: str = Field(max_length=200)
    detail: str = Field(default="", max_length=600)


class TimelineBlock(BaseModel):
    type: Literal["timeline"]
    title: str = Field(default="", max_length=200)
    items: list[TimelineItem] = Field(min_length=1, max_length=20)


class Card(BaseModel):
    title: str = Field(max_length=160)
    subtitle: str = Field(default="", max_length=300)
    points: list[str] = Field(default_factory=list, max_length=8)
    tone: Tone = "neutral"


class CardsBlock(BaseModel):
    type: Literal["cards"]
    title: str = Field(default="", max_length=200)
    items: list[Card] = Field(min_length=1, max_length=8)


class Task(BaseModel):
    title: str = Field(max_length=200)
    detail: str = Field(default="", max_length=600)


class ChecklistBlock(BaseModel):
    type: Literal["checklist"]
    title: str = Field(default="", max_length=200)
    items: list[Task] = Field(min_length=1, max_length=20)


class FormField(BaseModel):
    label: str = Field(max_length=120)
    kind: Literal["text", "textarea", "number", "range", "select", "multiselect", "date"] = "text"
    options: list[str] = Field(default_factory=list, max_length=20)
    placeholder: str = Field(default="", max_length=120)
    value: str | int | float | None = Field(default=None, description="Starting value, when there is a sensible one")
    min: float | None = None
    max: float | None = None
    step: float | None = Field(default=None, gt=0)
    required: bool = True

    @model_validator(mode="after")
    def _usable(self):
        if self.kind in ("select", "multiselect") and not self.options:
            self.kind = "text"  # nothing to pick from: let the user type
        if self.kind == "range" and (self.min is None or self.max is None or self.min >= self.max):
            self.kind = "number"
        return self


class FormBlock(BaseModel):
    type: Literal["form"]
    title: str = Field(max_length=200)
    fields: list[FormField] = Field(min_length=1, max_length=8)
    submit_label: str = Field(default="Continue", max_length=40)


Block = Annotated[
    ChartBlock | DiagramBlock | StatsBlock | TableBlock | TimelineBlock | CardsBlock | ChecklistBlock | FormBlock,
    Field(discriminator="type"),
]
_BLOCK = TypeAdapter(Block)


class UISpec(BaseModel):
    blocks: list[Block] = Field(default_factory=list)

    @field_validator("blocks", mode="before")
    @classmethod
    def _keep_valid(cls, v: Any) -> Any:
        if not isinstance(v, list):
            return v
        good, first_error = [], None
        for b in v[:MAX_BLOCKS]:
            try:
                good.append(_BLOCK.validate_python(b))
            except ValidationError as e:
                first_error = first_error or e
        if first_error and not good:  # nothing usable: let the gateway ask the model to correct it
            raise ValueError(str(first_error)[:400])
        return good


def make_form(title: str, fields: list[dict], submit_label: str = "Continue") -> dict | None:
    """A form block from the planner's fields; badly described fields are left out."""
    good = []
    for f in fields[:6]:
        try:
            good.append(FormField.model_validate(f))
        except ValidationError:
            continue
    return {"id": "U1", **FormBlock(type="form", title=title, fields=good, submit_label=submit_label).model_dump()} if good else None


# ---------------- request detection ----------------

_VISUAL = re.compile(
    r"\b(charts?|graphs?|pie|donut|doughnut|histograms?|heat\s?maps?|scatter|radar|funnel|diagrams?|flow\s?charts?|"
    r"mind\s?maps?|timelines?|gantt|roadmaps?|checklists?|infographics?|visuali[sz]e|visuals?|visuali[sz]ations?|widgets?)\b", re.I)


def asks_for_visual(question: str) -> bool:
    """Backstop for the planner: these words always mean the user wants something drawn."""
    return bool(_VISUAL.search(question))


# ---------------- validation of block contents ----------------

_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
_DIAGRAMS = re.compile(
    r"^(flowchart|graph|sequenceDiagram|classDiagram|stateDiagram(-v2)?|erDiagram|gantt|mindmap|timeline|journey|"
    r"gitGraph|quadrantChart|C4Context)\b")


def _numbers(text: str) -> set[float]:
    return {float(n.replace(",", "")) for n in _NUM.findall(text)}


def _values(cells) -> set[float]:
    out: set[float] = set()
    for c in cells:
        if isinstance(c, bool) or c is None:
            continue
        out |= {abs(float(c))} if isinstance(c, (int, float)) else _numbers(c)
    return out


def _origin(cells, grounding: set[float]) -> str | None:
    vals = _values(cells)
    if not vals:
        return None
    return "provided" if vals <= grounding else "ai"


def clean_mermaid(code: str) -> str | None:
    """Mermaid source without fences, config directives or link handlers; None when it is not a known diagram."""
    code = re.sub(r"^\s*```\w*\s*|\s*```\s*$", "", code)
    code = re.sub(r"%%\{.*?\}%%", "", code, flags=re.S)
    code = re.sub(r"\A\s*---\s*\n.*?\n---\s*\n", "", code, flags=re.S)
    lines = [ln for ln in code.splitlines() if not re.match(r"\s*(click|links?|callback)\s", ln)]
    code = "\n".join(lines).strip()
    return code if _DIAGRAMS.match(code) else None


def _chart(b: ChartBlock, queries: dict[str, Any], grounding: set[float]) -> dict | None:
    src = (b.source or "").strip("[] ")
    if src:
        q = queries.get(src)
        if q is None:
            return None
        columns, rows, origin = q.columns, q.rows, "query"
    else:
        columns = b.columns
        rows = [r for r in b.rows if len(r) == len(columns)]
        if not columns or not rows:
            return None
        idx = [i for i, c in enumerate(columns) if c in b.y]
        origin = _origin((r[i] for r in rows for i in idx), grounding)
        if queries and origin == "ai":
            return None  # real query results exist, so a chart may not show figures the model made up
    spec, note = bind_chart(b.chart, columns, rows, b.x, b.y, b.series, b.title, stacked=b.stacked)
    return {"type": "chart", "title": b.title, "source": src or None, "origin": origin, "spec": spec, "note": note}


def build_blocks(spec: UISpec, queries: dict[str, Any], grounding_text: str) -> list[dict]:
    """Turn the model's blocks into renderable payloads, dropping any that cannot be trusted or drawn."""
    grounding = _numbers(grounding_text)
    out: list[dict] = []
    for b in spec.blocks:
        if isinstance(b, ChartBlock):
            d = _chart(b, queries, grounding)
        elif isinstance(b, DiagramBlock):
            code = clean_mermaid(b.code)
            d = {"type": "diagram", "title": b.title, "code": code} if code else None
        elif isinstance(b, StatsBlock):
            d = b.model_dump() | {"origin": _origin((i.value for i in b.items), grounding)}
        elif isinstance(b, TableBlock):
            rows = [r for r in b.rows if len(r) == len(b.columns)]
            d = b.model_dump() | {"rows": rows, "origin": _origin((c for r in rows for c in r), grounding)} if rows else None
        else:
            d = b.model_dump()
        if d:
            out.append({"id": f"U{len(out) + 1}", **d})
    return out


def for_history(blocks: list[dict]) -> str:
    """Compact copy of earlier blocks, so "make that a pie chart" has something to work from."""
    out = []
    for b in blocks:
        b = {k: v for k, v in b.items() if k not in ("id", "note", "origin")}
        if b["type"] == "chart":
            s = b.pop("spec")
            b |= {"chart": s["type"], "x": s.get("x"), "y": s.get("y"), "series": s.get("series")}
            if not b["source"]:
                b |= {"columns": s["columns"], "rows": [[d.get(c) for c in s["columns"]] for d in s["data"]]}
        out.append(b)
    return json.dumps(out, default=str, ensure_ascii=False)
