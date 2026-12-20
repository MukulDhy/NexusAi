"""Embedding providers.

"hash": offline feature-hashing embedder (word unigrams + bigrams, signed hashing,
L2-normalised). It needs no API key so the demo works anywhere; it captures lexical rather
than deep semantic similarity, which is why retrieval is hybrid (vector + full-text + RRF).
"openai:<model>" / "compat:<model>": OpenAI-compatible /embeddings endpoints
(OpenAI, Ollama, vLLM...). Switching models requires re-indexing (chunks record the model).
"""

from __future__ import annotations

import hashlib
import math
import re
from functools import lru_cache

import httpx

from app.config import get_settings

_WORD = re.compile(r"[a-z0-9]+")
_STOP = set("a an the and or of to in on for with by is are was were be been it its this that as at from "
            "our your we you they their what which who how do does did can could would should".split())


def _stem(w: str) -> str:
    for suf in ("ing", "edly", "ed", "es", "s"):
        if len(w) > 4 and w.endswith(suf):
            return w[: -len(suf)]
    return w


class HashEmbedder:
    def __init__(self, dim: int = 768):
        self.dim = dim
        self.name = f"hash-{dim}"

    def _features(self, text: str) -> list[str]:
        words = [_stem(w) for w in _WORD.findall(text.lower()) if w not in _STOP]
        return words + [f"{a}_{b}" for a, b in zip(words, words[1:])]

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            v = [0.0] * self.dim
            for f in self._features(t):
                h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
                v[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


class OpenAICompatEmbedder:
    def __init__(self, base_url: str, api_key: str, model: str, name: str):
        self.base_url, self.api_key, self.model, self.name = base_url.rstrip("/"), api_key, model, name

    def embed(self, texts: list[str]) -> list[list[float]]:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        out: list[list[float]] = []
        with httpx.Client(timeout=60) as c:
            for i in range(0, len(texts), 64):
                r = c.post(f"{self.base_url}/embeddings", json={"model": self.model, "input": texts[i:i + 64]},
                           headers=headers)
                r.raise_for_status()
                out += [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
        return out


@lru_cache
def get_embedder():
    s = get_settings()
    spec = s.embedding_model
    if spec.startswith("openai:"):
        return OpenAICompatEmbedder(s.openai_base_url, s.openai_api_key, spec[7:], spec)
    if spec.startswith("compat:"):
        return OpenAICompatEmbedder(s.compat_base_url, s.compat_api_key, spec[7:], spec)
    return HashEmbedder()
