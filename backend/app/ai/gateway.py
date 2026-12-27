"""Provider-agnostic model gateway.

- Providers are pluggable adapters (Anthropic via the official SDK; OpenAI and any
  OpenAI-compatible server via httpx). None is enabled unless configured.
- Task routing: "fast" tasks (routing, grading, query rewriting, titles, suggestions) go to
  a cheaper model; "smart" tasks (SQL generation, synthesis, reports) to a stronger one.
  Workspaces can override either within the set of configured models.
- Every call is metered (tokens, estimated cost, latency) into model_calls and the run.
- Structured outputs are requested as JSON and validated with Pydantic; invalid output is
  retried once with the validation error, then fails loudly (never silently accepted).
- On a transient provider failure the gateway falls back to the other configured model.
"""

from __future__ import annotations

import json
from urllib.parse import urlparse
import logging
import re
import threading
import time
import types
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol, TypeVar, Union, get_args, get_origin

import httpx
from pydantic import BaseModel, ValidationError

from app.ai.trace import Trace
from app.config import get_settings

log = logging.getLogger("nexus.gateway")

T = TypeVar("T", bound=BaseModel)

# USD per 1M tokens (input, output). Unknown models are tracked with cost 0 and flagged.
PRICES: dict[str, tuple[float, float]] = {
    "claude-fable-5-2": (8.0, 40.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.0, 5.0),
}

# Models where Anthropic's server-side refusal fallback is enabled by default.
_ANTHROPIC_FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}

# Tasks routed to the stronger model; everything else uses the fast one.
SMART_TASKS = ("sql", "synthesis", "report", "smart", "analysis", "general", "ui")

# Output token limit for every model call.
MAX_TOKENS = 8000


class GatewayError(Exception):
    """Safe-to-show model failure. `transient` allows fallback/retry."""

    def __init__(self, message: str, transient: bool = False):
        super().__init__(message)
        self.transient = transient


class NoModelConfigured(GatewayError):
    def __init__(self):
        super().__init__(
            "No AI model is set up for you yet. Add your API key (Claude, OpenAI, Gemini, Groq, OpenRouter or Ollama) "
            "in Settings → AI keys."
        )


class Cancelled(Exception):
    pass


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    ttft_ms: int | None = None
    stop_reason: str = ""

    @property
    def cost_usd(self) -> float:
        p = PRICES.get(self.model)
        if not p:
            return 0.0
        return (self.tokens_in * p[0] + self.tokens_out * p[1]) / 1_000_000


Msg = dict  # {"role": "user"|"assistant", "content": str}


class Provider(Protocol):
    name: str

    def complete(
        self,
        model: str,
        system: str,
        messages: list[Msg],
        *,
        max_tokens: int,
        effort: str,
        json_mode: bool,
        on_text: Callable[[str], None] | None,
        cancel: threading.Event | None,
    ) -> LLMResult: ...


# --------------------------------------------------------------------------------------
# Adapters
# --------------------------------------------------------------------------------------


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str, timeout: float):
        import anthropic  # imported lazily so the dependency is optional

        self._anthropic = anthropic
        self.client = anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=2)

    def complete(self, model, system, messages, *, max_tokens, effort, json_mode, on_text, cancel) -> LLMResult:
        a = self._anthropic
        start = time.perf_counter()
        ttft = None
        chunks: list[str] = []
        kwargs = dict(model=model, max_tokens=max_tokens, system=system, messages=messages,
                      output_config={"effort": effort})
        use_beta = model in _ANTHROPIC_FALLBACK_MODELS
        try:
            if use_beta:
                cm = self.client.beta.messages.stream(
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs
                )
            else:
                cm = self.client.messages.stream(**kwargs)
            with cm as stream:
                for text in stream.text_stream:
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    if ttft is None:
                        ttft = int((time.perf_counter() - start) * 1000)
                    chunks.append(text)
                    if on_text:
                        on_text(text)
                final = stream.get_final_message()
        except Cancelled:
            raise
        except a.RateLimitError as e:
            raise GatewayError("The AI provider is rate limiting requests.", transient=True) from e
        except a.APIConnectionError as e:
            raise GatewayError("Could not reach the AI provider.", transient=True) from e
        except a.APIStatusError as e:
            raise GatewayError(f"The AI provider returned an error ({e.status_code}).",
                               transient=e.status_code >= 500) from e
        if final.stop_reason == "refusal":
            raise GatewayError("The model declined this request.")
        return LLMResult(
            text="".join(chunks),
            provider=self.name,
            model=model,
            tokens_in=final.usage.input_tokens or 0,
            tokens_out=final.usage.output_tokens or 0,
            latency_ms=int((time.perf_counter() - start) * 1000),
            ttft_ms=ttft,
            stop_reason=final.stop_reason or "",
        )


class OpenAICompatProvider:
    """OpenAI Chat Completions wire format: OpenAI itself, Ollama, vLLM, LM Studio, Groq..."""

    def __init__(self, name: str, base_url: str, api_key: str, timeout: float, *,
                 usage_in_stream: bool = True, json_format: bool = True, extra_headers: dict | None = None):
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.headers.update(extra_headers or {})
        self.timeout = timeout
        self.usage_in_stream = usage_in_stream
        self.json_format = json_format

    @property
    def label(self) -> str:
        return PROVIDER_CATALOG.get(self.name, {}).get("label", "The AI provider")

    @property
    def uses_max_completion_tokens(self) -> bool:
        # Groq accepts both and has deprecated max_tokens.
        return urlparse(self.base_url).hostname in ("api.openai.com", "api.groq.com")

    def complete(self, model, system, messages, *, max_tokens, effort, json_mode, on_text, cancel) -> LLMResult:
        body = {
            "model": model,
            "messages": [{"role": "system", "content": system}, *messages],
            "stream": True,
        }
        # OpenAI's newer (reasoning) models reject max_tokens; compatible servers still expect it.
        body["max_completion_tokens" if self.uses_max_completion_tokens else "max_tokens"] = max_tokens
        if self.usage_in_stream:
            body["stream_options"] = {"include_usage": True}
        if json_mode and self.json_format:
            body["response_format"] = {"type": "json_object"}
        start = time.perf_counter()
        ttft = None
        chunks: list[str] = []
        usage = {}
        try:
            with httpx.Client(timeout=self.timeout) as c:
                with c.stream("POST", f"{self.base_url}/chat/completions", json=body, headers=self.headers) as r:
                    if r.status_code >= 400:
                        r.read()
                        if r.status_code == 402 or (r.status_code == 429 and re.search(r"insufficient_quota|credit_balance|billing_hard_limit", r.text)):
                            raise GatewayError(f"The {self.label} account of this key has no credit left. Add credit there, or switch to another "
                                               "AI key. Waiting does not help.", transient=True)
                        if r.status_code == 429:
                            raise GatewayError(f"{self.label} is rate limiting this key (requests or tokens per minute). "
                                               "Wait a minute and try again, or raise the limit on your plan.", transient=True)
                        if r.status_code == 413:
                            raise GatewayError(f"This request is larger than {self.label} allows for this model or plan.", transient=True)
                        raise GatewayError(f"The AI provider returned an error ({r.status_code}).",
                                           transient=r.status_code >= 500)
                    for line in r.iter_lines():
                        if cancel is not None and cancel.is_set():
                            raise Cancelled()
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            evt = json.loads(data)
                        except ValueError:
                            continue  # keep-alive or non-JSON line from a compatible server
                        # Groq may put stream usage under its own x_groq field.
                        usage = evt.get("usage") or (evt.get("x_groq") or {}).get("usage") or usage
                        for ch in evt.get("choices") or []:
                            delta = (ch.get("delta") or {}).get("content")
                            if delta:
                                if ttft is None:
                                    ttft = int((time.perf_counter() - start) * 1000)
                                chunks.append(delta)
                                if on_text:
                                    on_text(delta)
        except httpx.HTTPError as e:
            raise GatewayError("Could not reach the AI provider.", transient=True) from e
        return LLMResult(
            text="".join(chunks),
            provider=self.name,
            model=model,
            tokens_in=usage.get("prompt_tokens", 0),
            tokens_out=usage.get("completion_tokens", 0),
            latency_ms=int((time.perf_counter() - start) * 1000),
            ttft_ms=ttft,
        )


# --------------------------------------------------------------------------------------
# Per-user provider keys
# --------------------------------------------------------------------------------------

# Providers a user can add a key for in the dashboard. Suggested models are only defaults for the form;
# any model id the provider accepts can be used.
PROVIDER_CATALOG: dict[str, dict] = {
    "anthropic": {"label": "Claude (Anthropic)", "needs_key": True, "base_url": "https://api.anthropic.com",
                  "custom_base_url": False, "fast": "claude-haiku-5-5", "smart": "claude-opus-5-5",
                  "key_url": "https://console.anthropic.com/settings/keys"},
    "openai": {"label": "OpenAI", "needs_key": True, "base_url": "https://api.openai.com/v1",
               "custom_base_url": False, "fast": "", "smart": "", "key_url": "https://platform.openai.com/api-keys"},
    "gemini": {"label": "Google Gemini", "needs_key": True,
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "custom_base_url": False, "fast": "", "smart": "", "key_url": "https://aistudio.google.com/apikey"},
    "groq": {"label": "Groq", "needs_key": True, "base_url": "https://api.groq.com/openai/v1",
             "custom_base_url": False, "fast": "openai/gpt-oss-20b", "smart": "openai/gpt-oss-120b",
             "key_url": "https://console.groq.com/keys"},
    "openrouter": {"label": "OpenRouter", "needs_key": True, "base_url": "https://openrouter.ai/api/v1",
                   "custom_base_url": False, "fast": "", "smart": "", "key_url": "https://openrouter.ai/keys"},
    "ollama": {"label": "Ollama (self-hosted)", "needs_key": False, "base_url": "http://localhost:11434/v1",
               "custom_base_url": True, "fast": "", "smart": "", "key_url": "https://ollama.com/download"},
}


def build_provider(provider: str, api_key: str, base_url: str = "", timeout: float | None = None) -> Provider:
    """Create a provider adapter from a user's saved settings."""
    info = PROVIDER_CATALOG.get(provider)
    if not info:
        raise GatewayError(f"Unknown AI provider '{provider}'.")
    timeout = timeout or get_settings().llm_timeout_s
    url = (base_url if info["custom_base_url"] and base_url else info["base_url"]).rstrip("/")
    if provider == "anthropic":
        return AnthropicProvider(api_key, timeout)
    if provider == "gemini":
        return OpenAICompatProvider("gemini", url, api_key, timeout, usage_in_stream=False, json_format=False)
    if provider == "groq":
        # Groq documents no streaming for structured outputs; the schema is in the prompt and the reply is validated.
        return OpenAICompatProvider("groq", url, api_key, timeout, json_format=False)
    if provider == "openrouter":
        return OpenAICompatProvider("openrouter", url, api_key, timeout, extra_headers={"X-Title": "NexusAI"})
    return OpenAICompatProvider(provider, url, api_key, timeout)


def list_provider_models(provider: str, api_key: str, base_url: str = "") -> list[str]:
    """Ask the provider which models this key can use. Doubles as a key check (raises GatewayError)."""
    info = PROVIDER_CATALOG.get(provider)
    if not info:
        raise GatewayError(f"Unknown AI provider '{provider}'.")
    url = (base_url if info["custom_base_url"] and base_url else info["base_url"]).rstrip("/")
    try:
        if provider == "anthropic":
            r = httpx.get(f"{url}/v1/models", params={"limit": 100}, timeout=15,
                          headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"})
        else:
            r = httpx.get(f"{url}/models", timeout=15, headers={"Authorization": f"Bearer {api_key}"} if api_key else {})
    except httpx.HTTPError:
        raise GatewayError("Could not reach the AI provider. Check the address and your network.", transient=True) from None
    if r.status_code in (401, 403):
        raise GatewayError("The provider rejected this API key.")
    if r.status_code >= 400:
        raise GatewayError(f"The AI provider returned an error ({r.status_code}).")
    try:
        data = r.json().get("data") or r.json().get("models") or []
    except ValueError:
        raise GatewayError("The provider's reply was not understood. Check the address.") from None
    ids = []
    for m in data:
        mid = str(m.get("id") or m.get("name") or "") if isinstance(m, dict) else ""
        mid = mid.removeprefix("models/")
        if mid and len(mid) <= 200:
            ids.append(mid)
    return sorted(set(ids))[:500]


@dataclass
class UserRoute:
    provider: Provider
    fast: str
    smart: str


def load_user_route(user_id: uuid.UUID | None) -> UserRoute | None:
    """The user's active personal provider, if they saved one. Keys never leave this process."""
    if user_id is None:
        return None
    from sqlalchemy import select

    from app.db import session_scope
    from app.models import UserAIKey
    from app.security.crypto import decrypt_secret

    with session_scope() as db:
        row = db.scalar(select(UserAIKey).where(UserAIKey.user_id == user_id, UserAIKey.is_active.is_(True)))
        if not row or not (row.model_smart or row.model_fast):
            return None
        key = decrypt_secret(row.secret_encrypted).get("api_key", "")
        smart = row.model_smart or row.model_fast
        fast = row.model_fast or row.model_smart
        return UserRoute(build_provider(row.provider, key, row.base_url), fast, smart)


# --------------------------------------------------------------------------------------
# Run context (metering, cancellation) and the gateway
# --------------------------------------------------------------------------------------


@dataclass
class RunContext:
    org_id: uuid.UUID
    run_id: uuid.UUID | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    org_ai_settings: dict = field(default_factory=dict)
    # The person the work is done for. Their own provider key, if saved, is used for every call.
    user_id: uuid.UUID | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    model_calls: int = 0
    max_model_calls: int = 16  # execution budget per run
    trace: Trace = field(default_factory=Trace)  # records nothing unless the caller turns it on
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _route: object = None  # UserRoute | False (looked up, none) | None (not looked up yet)

    def user_route(self) -> UserRoute | None:
        if self._route is None:
            self._route = load_user_route(self.user_id) or False
        return self._route or None

    def check_cancel(self) -> None:
        if self.cancel.is_set():
            raise Cancelled()


def _extract_json(text: str) -> dict:
    t = text.strip()
    # Whole object first: a string value may itself contain a code fence (diagram source does).
    i, j = t.find("{"), t.rfind("}")
    if 0 <= i < j:
        try:
            return json.loads(t[i : j + 1])
        except ValueError:
            pass
    fence = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if fence:
        t = fence.group(1).strip()
    if not t.startswith("{"):
        i, j = t.find("{"), t.rfind("}")
        if i >= 0 and j > i:
            t = t[i : j + 1]
    return json.loads(t)


def _tidy(data, schema: type[BaseModel]):
    """Accept harmless slips in a reply: "" or null for an optional field that was left empty, and one value where a
    list belongs. The meaning is clear, and small models repeat the slip when asked again. Real mistakes still fail."""
    if not isinstance(data, dict):
        return data
    out = dict(data)
    for name, info in schema.model_fields.items():
        if name not in out:
            continue
        kinds = [info.annotation]
        if get_origin(info.annotation) in (Union, types.UnionType):
            kinds = [k for k in get_args(info.annotation) if k is not type(None)]
        value = out[name]
        items = next((k for k in kinds if get_origin(k) is list), None)
        model = next((k for k in kinds if isinstance(k, type) and issubclass(k, BaseModel)), None)
        blank = value is None or (isinstance(value, str) and not value.strip())
        if blank and not info.is_required() and (value is None or str not in kinds):
            del out[name]
        elif items:
            values = value if isinstance(value, list) else [] if blank or value == {} else [value]
            item, = get_args(items) or (object,)
            if isinstance(item, type) and issubclass(item, BaseModel):
                # An item with none of the fields is a stray fragment, such as {"visual": true} among the tasks.
                values = [_tidy(v, item) for v in values if not isinstance(v, dict) or item.model_fields.keys() & v.keys()]
            elif item is str or get_origin(item) is Literal:
                values = [v for v in values if v is not None and v != ""]
            out[name] = values
        elif model:
            out[name] = _tidy(value, model)
    return out


def _without_bad_extras(data, error: ValidationError, schema: type[T]) -> T | None:
    """The last resort after a second bad reply: leave out optional details that are invalid and cut lists that are too long.
    None if something required is wrong, because then the reply cannot be used."""
    try:
        for e in sorted(error.errors(), key=lambda e: tuple(map(str, e["loc"])), reverse=True):
            *path, last = e["loc"]
            node = data
            for key in path:
                node = node[key]
            if e["type"] in ("too_long", "string_too_long"):
                node[last] = node[last][:e["ctx"]["max_length"]]
            elif e["type"] in ("missing", "model_type"):
                return None
            else:
                del node[last]
        return schema.model_validate(data)
    except (ValidationError, KeyError, IndexError, TypeError, ValueError):
        return None


class Gateway:
    def __init__(self):
        self.providers: dict[str, Provider] = {}
        self._models: list[str] = []
        self.defaults: dict[str, str] = {}
        self._configure()

    def _configure(self) -> None:
        s = get_settings()
        if s.anthropic_api_key:
            self.providers["anthropic"] = AnthropicProvider(s.anthropic_api_key, s.llm_timeout_s)
            self._models += ["anthropic:claude-opus-5-5", "anthropic:claude-sonnet-5-5", "anthropic:claude-haiku-5-5"]
        if s.openai_api_key:
            self.providers["openai"] = OpenAICompatProvider("openai", s.openai_base_url, s.openai_api_key, s.llm_timeout_s)
        if s.compat_base_url:
            self.providers["compat"] = OpenAICompatProvider("compat", s.compat_base_url, s.compat_api_key, s.llm_timeout_s)
            self._models += [f"compat:{m}" for m in s.compat_models]
        for task, value in (("fast", s.model_fast), ("smart", s.model_smart)):
            if value:
                self.defaults[task] = value
                if value not in self._models:
                    self._models.append(value)
        if "anthropic" in self.providers:
            self.defaults.setdefault("smart", "anthropic:claude-opus-5-5")
            self.defaults.setdefault("fast", "anthropic:claude-haiku-5-5")
        if "smart" in self.defaults and "fast" not in self.defaults:
            self.defaults["fast"] = self.defaults["smart"]
        if "fast" in self.defaults and "smart" not in self.defaults:
            self.defaults["smart"] = self.defaults["fast"]

    def register(self, provider: Provider, models: list[str], fast: str, smart: str) -> None:
        """Used by tests and evaluation harnesses to plug in deterministic providers."""
        self.providers[provider.name] = provider
        self._models = list(dict.fromkeys(self._models + models))
        self.defaults = {"fast": fast, "smart": smart}

    @property
    def enabled(self) -> bool:
        return bool(self.defaults) and bool(self.providers)

    def enabled_for(self, ctx: "RunContext | None") -> bool:
        return (ctx is not None and ctx.user_route() is not None) or self.enabled

    def available_models(self) -> list[str]:
        return list(self._models)

    def resolve(self, task: str, ai_settings: dict | None = None) -> tuple[Provider, str, str]:
        if not self.enabled:
            raise NoModelConfigured()
        tier = "smart" if task in SMART_TASKS else "fast"
        choice = (ai_settings or {}).get(f"model_{tier}") or self.defaults[tier]
        if choice not in self._models:
            choice = self.defaults[tier]
        prov_name, _, model = choice.partition(":")
        prov = self.providers.get(prov_name)
        if not prov:
            raise NoModelConfigured()
        return prov, model, choice

    def _fallback_for(self, choice: str) -> str | None:
        for v in (self.defaults.get("smart"), self.defaults.get("fast")):
            if v and v != choice:
                return v
        return None

    def complete(
        self,
        ctx: RunContext,
        task: str,
        system: str,
        messages: list[Msg],
        *,
        max_tokens: int = MAX_TOKENS,
        json_mode: bool = False,
        on_text: Callable[[str], None] | None = None,
        prompt_version: str = "",
    ) -> LLMResult:
        ctx.check_cancel()
        with ctx._lock:
            if ctx.model_calls >= ctx.max_model_calls:
                raise GatewayError("This request exceeded its model-call budget.")
            ctx.model_calls += 1
        effort = "low" if task not in ("sql", "synthesis", "report", "analysis") else "medium"
        route = ctx.user_route()
        if route is not None:
            # The user's own key: the chosen tier first, then their other model on a transient failure.
            smart_task = task in SMART_TASKS
            first, second = (route.smart, route.fast) if smart_task else (route.fast, route.smart)
            attempts = [(route.provider, first, f"{route.provider.name}:{first}")]
            if second != first:
                attempts.append((route.provider, second, f"{route.provider.name}:{second}"))
        else:
            prov, model, choice = self.resolve(task, ctx.org_ai_settings)
            attempts = [(prov, model, choice)]
            fb = self._fallback_for(choice)
            if fb:
                p2, _, m2 = fb.partition(":")
                if p2 in self.providers:
                    attempts.append((self.providers[p2], m2, fb))
        last: GatewayError | None = None
        for i, (p, m, label) in enumerate(attempts):
            tid = ctx.trace.start("ai", f"{task} → {label}", {
                "task": task, "model": label, "prompt_version": prompt_version, "max_tokens": max_tokens, "effort": effort,
                "json": json_mode, "system": system, "messages": messages})
            try:
                res = p.complete(m, system, messages, max_tokens=max_tokens, effort=effort,
                                 json_mode=json_mode, on_text=on_text, cancel=ctx.cancel)
                self._meter(ctx, task, res, prompt_version, ok=True)
                ctx.trace.end(tid, {"text": res.text, "tokens_in": res.tokens_in, "tokens_out": res.tokens_out,
                                    "cost_usd": round(res.cost_usd, 6), "first_token_ms": res.ttft_ms, "stop_reason": res.stop_reason})
                return res
            except Cancelled:
                ctx.trace.end(tid, status="cancelled")
                raise
            except GatewayError as e:
                last = e
                ctx.trace.end(tid, {"error": str(e), "will_retry": e.transient and i + 1 < len(attempts)}, "error")
                self._meter(ctx, task, LLMResult("", p.name, m), prompt_version, ok=False, error=str(e))
                if not e.transient:
                    raise
                log.warning("model %s failed (%s); trying fallback if available", label, e)
        assert last is not None
        raise last

    def structured(
        self,
        ctx: RunContext,
        task: str,
        system: str,
        messages: list[Msg],
        schema: type[T],
        *,
        max_tokens: int = MAX_TOKENS,
        prompt_version: str = "",
    ) -> T:
        sys = (
            system
            + "\n\nRespond with a single JSON object only, no prose, matching this JSON schema:\n"
            + json.dumps(schema.model_json_schema())
        )
        msgs = list(messages)
        for attempt in range(2):
            res = self.complete(ctx, task, sys, msgs, max_tokens=max_tokens, json_mode=True,
                                prompt_version=prompt_version)
            data = None
            try:
                data = _tidy(_extract_json(res.text), schema)
                return schema.model_validate(data)
            except (ValueError, ValidationError) as e:
                ctx.trace.add("step", "Model reply did not match the expected format" + ("" if attempt else ", asking again"),
                              response={"error": str(e)[:2000]}, status="error")
                if attempt == 1:
                    if isinstance(e, ValidationError) and (usable := _without_bad_extras(data, e, schema)) is not None:
                        ctx.trace.add("step", "Used the reply without its invalid details")
                        return usable
                    raise GatewayError("The model returned an invalid structured response.") from e
                msgs = msgs + [
                    {"role": "assistant", "content": res.text[:4000]},
                    {"role": "user", "content": f"That was not valid JSON for the schema: {str(e)[:500]}. "
                                                "Return only the corrected JSON object."},
                ]
        raise AssertionError("unreachable")

    def _meter(self, ctx: RunContext, task: str, res: LLMResult, prompt_version: str, ok: bool,
               error: str | None = None) -> None:
        from app.db import session_scope
        from app.models import ModelCall

        with ctx._lock:
            ctx.tokens_in += res.tokens_in
            ctx.tokens_out += res.tokens_out
            ctx.cost_usd += res.cost_usd
        try:
            with session_scope() as db:
                db.add(ModelCall(
                    org_id=ctx.org_id, run_id=ctx.run_id, task=task, provider=res.provider, model=res.model,
                    prompt_version=prompt_version, tokens_in=res.tokens_in, tokens_out=res.tokens_out,
                    cost_usd=res.cost_usd, latency_ms=res.latency_ms, ok=ok, error=error,
                ))
        except Exception:  # metering must never break the user request
            log.exception("failed to record model call")


_gateway: Gateway | None = None


def get_gateway() -> Gateway:
    global _gateway
    if _gateway is None:
        _gateway = Gateway()
    return _gateway


def set_gateway(g: Gateway | None) -> None:
    global _gateway
    _gateway = g
