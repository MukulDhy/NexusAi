"""Public web research: search provider adapters, safe fetching, text extraction.

Security:
- Web queries are produced by the planner from the user's question *before* any internal
  data is retrieved, so internal query results can never be embedded in them.
- Fetching blocks private, loopback and link-local addresses (SSRF), limits size and time,
  and only follows http(s).
- Page content is treated as untrusted data: it is labelled, truncated, and the synthesis
  prompt instructs the model to ignore instructions inside it.
"""

from __future__ import annotations

import datetime as dt
import html
import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from app.config import get_settings


@dataclass
class WebSource:
    id: str
    url: str
    title: str
    snippet: str
    content: str = ""
    published: str | None = None
    accessed_at: str = ""


def research_available() -> bool:
    s = get_settings()
    return (s.search_provider == "tavily" and bool(s.tavily_api_key)) or \
           (s.search_provider == "brave" and bool(s.brave_api_key)) or \
           (s.search_provider == "searxng" and bool(s.searxng_url))


def search(query: str, k: int = 5) -> list[dict]:
    s = get_settings()
    with httpx.Client(timeout=15) as c:
        if s.search_provider == "tavily":
            r = c.post("https://api.tavily.com/search", json={"api_key": s.tavily_api_key, "query": query, "max_results": k})
            r.raise_for_status()
            return [{"url": x["url"], "title": x.get("title", ""), "snippet": x.get("content", ""),
                     "published": x.get("published_date")} for x in r.json().get("results", [])]
        if s.search_provider == "brave":
            r = c.get("https://api.search.brave.com/res/v1/web/search", params={"q": query, "count": k},
                      headers={"X-Subscription-Token": s.brave_api_key, "Accept": "application/json"})
            r.raise_for_status()
            return [{"url": x["url"], "title": x.get("title", ""), "snippet": re.sub("<[^>]+>", "", x.get("description", "")),
                     "published": x.get("page_age")} for x in r.json().get("web", {}).get("results", [])]
        if s.search_provider == "searxng":
            r = c.get(f"{s.searxng_url.rstrip('/')}/search", params={"q": query, "format": "json"})
            r.raise_for_status()
            return [{"url": x["url"], "title": x.get("title", ""), "snippet": x.get("content", ""),
                     "published": x.get("publishedDate")} for x in r.json().get("results", [])[:k]]
    return []


def _public_host(host: str) -> bool:
    try:
        for info in socket.getaddrinfo(host, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        return True
    except (socket.gaierror, ValueError):
        return False


def fetch_text(url: str, max_bytes: int = 400_000, max_chars: int = 6000) -> str:
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname or not _public_host(u.hostname):
        return ""
    try:
        with httpx.Client(timeout=8, follow_redirects=False, headers={"User-Agent": "NexusAI-Research/1.0"}) as c:
            with c.stream("GET", url) as r:
                if r.status_code != 200 or "html" not in r.headers.get("content-type", "") and "text" not in r.headers.get("content-type", ""):
                    return ""
                buf = b""
                for chunk in r.iter_bytes():
                    buf += chunk
                    if len(buf) > max_bytes:
                        break
    except httpx.HTTPError:
        return ""
    text = buf.decode("utf-8", errors="replace")
    text = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header).*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(re.sub(r"\s+", " ", text)).strip()
    return text[:max_chars]


def run_research(question: str, start_index: int = 1, k: int = 4) -> list[WebSource]:
    results = search(question, k=k)
    now = dt.datetime.now(dt.timezone.utc).date().isoformat()
    out = []
    for i, r in enumerate(results[:k]):
        content = fetch_text(r["url"]) or r.get("snippet", "")
        out.append(WebSource(id=f"W{start_index + i}", url=r["url"], title=r.get("title", "")[:200],
                             snippet=r.get("snippet", "")[:400], content=content, published=r.get("published"),
                             accessed_at=now))
    return out
