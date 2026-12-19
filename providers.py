"""Unified async model adapter for the GWT Attention Auction.

Every model is addressed as `provider:model_id` (anthropic | openrouter | ollama).
This module owns credentials, model discovery, structured-JSON calls, the
fallback extractor that keeps a noisy model from crashing a tick, and
latency / token / cost accounting.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

import anthropic
import httpx
import openai
from anthropic import AsyncAnthropic
from dotenv import load_dotenv
from openai import AsyncOpenAI
from pydantic import BaseModel

from prompts import STANCES

load_dotenv()

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OLLAMA_DISCOVERY_TIMEOUT = 1.0

PROVIDERS = ("anthropic", "openrouter", "ollama")
PROVIDER_LABELS = {"anthropic": "Anthropic", "openrouter": "OpenRouter", "ollama": "Ollama"}

# model id -> (label, input $/MTok, output $/MTok)
ANTHROPIC_MODELS = {
    "claude-haiku-5-5": ("Claude Haiku 5.5", 0.10, 0.50),
    "claude-sonnet-5-5": ("Claude Sonnet 5.5", 2.00, 10.00),
    "claude-opus-5-5": ("Claude Opus 5.5", 4.00, 20.00),
    "claude-fable-5-2": ("Claude Fable 5.2", 8.00, 40.00),
}
OPENROUTER_MODELS = {
    "meta-llama/llama-3.3-70b-instruct": ("Llama 3.3 70B", 0.59, 0.79),
    # google/gemini-2.5-flash was retired from OpenRouter; Flash Lite is the
    # surviving model of that generation.
    "google/gemini-2.5-flash-lite": ("Gemini 2.5 Flash Lite", 0.10, 0.40),
    "openai/gpt-4.1-mini": ("GPT-4.1 mini", 0.40, 1.60),
    "qwen/qwen-2.5-72b-instruct": ("Qwen 2.5 72B", 0.36, 0.40),
    # Flagship tier, billed to the OpenRouter key.
    "anthropic/claude-opus-5.5": ("Claude Opus 5.5 via OpenRouter", 4.00, 20.00),
    "anthropic/claude-fable-5.2": ("Claude Fable 5.2 via OpenRouter", 8.00, 40.00),
    "openai/gpt-6.3-astra": ("GPT-6.3 Astra", 8.00, 40.00),
    "google/gemini-4-carbon": ("Gemini 4 Carbon", 4.00, 20.00),
    "google/gemini-4-neon": ("Gemini 4 Neon", 3.00, 15.00),
    # Small 3B models, hosted: the size that runs on a laptop, without the wait.
    "meta-llama/llama-3.2-3b-instruct": ("Llama 3.2 3B", 0.05, 0.33),
    "mistralai/ministral-3b-2512": ("Ministral 3B", 0.10, 0.10),
}
UNKNOWN_MODEL_PRICE = (0.50, 1.50)  # rough guess for a custom OpenRouter id

# Thinking is always on for these, and a safety classifier can decline a
# request; server-side fallback re-runs a declined call on another model.
ANTHROPIC_FALLBACK_MODELS = {"claude-sonnet-5-5", "claude-opus-5-5", "claude-fable-5-2"}
ANTHROPIC_FALLBACK_BETA = "server-side-fallback-2026-07-01"

MAX_TOKENS = 1024  # room for adaptive thinking plus a short JSON reply
RETRY_MAX_TOKENS = 4096  # one retry if thinking still truncated the JSON
DEBRIEF_MAX_TOKENS = 6000  # the post-run analyst writes several paragraphs
LOCAL_QUALITY_FLOOR_BYTES = 1_500_000_000  # below this, local models garble JSON

DEFAULT_BID = 3  # a bid we could not read is treated as a routine observation
MAX_THOUGHT_CHARS = 420


class ProviderError(Exception):
    """A model call failed in a way the caller should show, not crash on."""


class ModuleProposal(BaseModel):
    thought: str
    bid: int
    bid_reason: str
    stance: Literal["advance", "caution", "challenge", "reframe"]


PROPOSAL_SCHEMA = {
    "type": "object",
    "properties": {
        "thought": {"type": "string"},
        "bid": {"type": "integer", "enum": list(range(1, 11))},
        "bid_reason": {"type": "string"},
        "stance": {"type": "string", "enum": list(STANCES)},
    },
    "required": ["thought", "bid", "bid_reason", "stance"],
    "additionalProperties": False,
}

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "plan": {"type": "array", "items": {"type": "string"}},
        "blind_spot": {"type": "string"},
    },
    "required": ["plan", "blind_spot"],
    "additionalProperties": False,
}


WORLD_SCHEMA = {
    "type": "object",
    "properties": {
        "event": {"type": "string"},
        "gauges": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "value": {"type": "string"},
                    "status": {"type": "string", "enum": ["ok", "watch", "critical"]},
                },
                "required": ["name", "value", "status"],
                "additionalProperties": False,
            },
        },
        "outcome": {"type": "string", "enum": ["ongoing", "success", "failure"]},
        "outcome_text": {"type": "string"},
    },
    "required": ["event", "gauges", "outcome", "outcome_text"],
    "additionalProperties": False,
}

_TITLED_TEXT = {
    "type": "object",
    "properties": {"title": {"type": "string"}, "text": {"type": "string"}},
    "required": ["title", "text"],
    "additionalProperties": False,
}
DEBRIEF_SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "story": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"ticks": {"type": "string"}, "title": {"type": "string"}, "text": {"type": "string"}},
                "required": ["ticks", "title", "text"],
                "additionalProperties": False,
            },
        },
        "asides": {"type": "array", "items": _TITLED_TEXT},
    },
    "required": ["headline", "story", "asides"],
    "additionalProperties": False,
}


# --------------------------------------------------------------- credentials

def _keychain(service: str) -> str:
    """Read a generic password from the macOS login Keychain ('' if absent)."""
    try:
        done = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-w"],
            capture_output=True, text=True, timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def _resolve_key(env_names: tuple[str, ...], keychain_service: str) -> tuple[str, str]:
    """(key, where it came from). The environment or .env wins; otherwise the
    one named Keychain entry is read. No other Keychain entry is touched."""
    for name in env_names:
        if os.getenv(name):
            return os.environ[name], f"env {name}"
    key = _keychain(keychain_service)
    return (key, f"Keychain {keychain_service}") if key else ("", "")


# The hackathon key was lent with a $100 budget, well under the $250 limit
# OpenRouter enforces on it. Once its usage reaches the cap, calls move to the
# Mercury key. The switch comes a dollar early so calls in flight between two
# checks cannot carry the hackathon key past $100.
HACKATHON_SPEND_CAP = 100.0
SPEND_HEADROOM = 1.0
SPEND_CHECK_SECONDS = 60
_hackathon_spend = {"usage": None, "checked": 0.0}  # as OpenRouter last reported it


@lru_cache(maxsize=None)
def _hackathon_key() -> tuple[str, str]:
    return _resolve_key(("OPENROUTER_API_KEY_HACKATHON", "OPENROUTER_API_KEY"), "OPENROUTER_API_KEY_HACKATHON")


@lru_cache(maxsize=None)
def _mercury_key() -> tuple[str, str]:
    return _resolve_key(("OPENROUTER_API_KEY_MERCURY",), "OPENROUTER_API_KEY_MERCURY")


def _fetch_openrouter_usage(key: str) -> float | None:
    """Dollars a key has spent in its lifetime, from OpenRouter (None if the check fails)."""
    try:
        reply = httpx.get(f"{OPENROUTER_BASE_URL}/key", headers={"Authorization": f"Bearer {key}"}, timeout=4.0)
        return float(reply.raise_for_status().json()["data"]["usage"])
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return None


def hackathon_spent() -> float | None:
    """The hackathon key's usage, checked at most once a minute. A failed
    check keeps the last figure, so a network blip does not flip the key."""
    key, source = _hackathon_key()
    if "HACKATHON" not in source:
        return None  # a different key, or none: the cap is not about it
    if time.monotonic() - _hackathon_spend["checked"] >= SPEND_CHECK_SECONDS or _hackathon_spend["usage"] is None:
        usage = _fetch_openrouter_usage(key)
        _hackathon_spend["checked"] = time.monotonic()
        if usage is not None:
            _hackathon_spend["usage"] = usage
    return _hackathon_spend["usage"]


def openrouter_key() -> tuple[str, str]:
    """(key, where it came from) for the next OpenRouter call: the hackathon
    key until it has spent its $100, then the Mercury key."""
    key, source = _hackathon_key()
    spent = hackathon_spent()
    if spent is None or spent < HACKATHON_SPEND_CAP - SPEND_HEADROOM:
        return (key, source) if key else _mercury_key()
    key, source = _mercury_key()
    return (key, f"{source} (the hackathon key has spent its ${HACKATHON_SPEND_CAP:.0f})") if key else ("", "")


@lru_cache(maxsize=None)
def anthropic_key() -> tuple[str, str]:
    return _resolve_key(("ANTHROPIC_API_KEY",), "ANTHROPIC_API_KEY")


def anthropic_ready() -> bool:
    return bool(anthropic_key()[0] or os.getenv("ANTHROPIC_AUTH_TOKEN"))


def parse_ref(ref: str) -> tuple[str, str]:
    provider, _, model = (ref or "").partition(":")
    if provider not in PROVIDERS or not model.strip():
        raise ValueError(f"model must look like provider:model_id with provider in {PROVIDERS}, got {ref!r}")
    return provider, model.strip()


def unavailable_reason(ref: str) -> str | None:
    """Why a model cannot be called right now, or None if it looks callable."""
    provider, _ = parse_ref(ref)
    if provider == "anthropic" and not anthropic_ready():
        return "ANTHROPIC_API_KEY is not set"
    if provider == "openrouter" and not openrouter_key()[0]:
        if _hackathon_key()[0]:
            return (f"the hackathon OpenRouter key has spent its ${HACKATHON_SPEND_CAP:.0f} "
                    "and OPENROUTER_API_KEY_MERCURY is not set")
        return "OPENROUTER_API_KEY_HACKATHON is not set"
    return None


@lru_cache(maxsize=None)
def _anthropic_client() -> AsyncAnthropic:
    key = anthropic_key()[0]  # empty: let the SDK resolve ANTHROPIC_AUTH_TOKEN or a profile
    return AsyncAnthropic(api_key=key, timeout=60.0) if key else AsyncAnthropic(timeout=60.0)


@lru_cache(maxsize=None)
def _openrouter_client(key: str) -> AsyncOpenAI:
    return AsyncOpenAI(base_url=OPENROUTER_BASE_URL, api_key=key, timeout=60.0, max_retries=1)


@lru_cache(maxsize=None)
def _ollama_client() -> AsyncOpenAI:
    # Local models may need to load into memory first, so allow a long wait.
    return AsyncOpenAI(base_url=f"{OLLAMA_BASE_URL}/v1", api_key="ollama", timeout=180.0, max_retries=0)


def _openai_client(provider: str) -> AsyncOpenAI:
    """The client for the next call. The OpenRouter key is looked up each
    time, so a run in progress moves to the Mercury key when the cap is hit."""
    return _openrouter_client(openrouter_key()[0]) if provider == "openrouter" else _ollama_client()


# ----------------------------------------------------------------- discovery

async def discover_ollama() -> tuple[bool, list[dict]]:
    """(online, chat models). Strict 1-second budget; silent if Ollama is down."""

    async def fetch() -> list[dict]:
        async with httpx.AsyncClient(timeout=OLLAMA_DISCOVERY_TIMEOUT) as client:
            response = await client.get(f"{OLLAMA_BASE_URL}/api/tags")
            response.raise_for_status()
            return response.json().get("models", [])

    try:
        tags = await asyncio.wait_for(fetch(), OLLAMA_DISCOVERY_TIMEOUT)
    except (httpx.HTTPError, asyncio.TimeoutError, ValueError, OSError):
        return False, []

    models = []
    for tag in tags:
        name = tag.get("name") or ""
        capabilities = tag.get("capabilities")
        can_chat = "completion" in capabilities if capabilities is not None else "embed" not in name
        if name and can_chat:
            models.append({"id": f"ollama:{name}", "label": name, "size": tag.get("size") or 0})
    return True, models


def fastest_local(models: list[dict]) -> str | None:
    """Smallest model that clears the quality floor; smallest overall otherwise."""
    if not models:
        return None
    by_size = sorted(models, key=lambda model: model["size"])
    capable = [model for model in by_size if model["size"] >= LOCAL_QUALITY_FLOOR_BYTES]
    return (capable or by_size)[0]["id"]


async def list_models() -> dict:
    online, local = await discover_ollama()
    key, key_source = openrouter_key()
    return {
        "anthropic": {
            "label": "Anthropic",
            "has_key": anthropic_ready(),
            "key_env": "ANTHROPIC_API_KEY",
            "key_source": anthropic_key()[1],
            "models": [
                {"id": f"anthropic:{model}", "label": label}
                for model, (label, *_) in ANTHROPIC_MODELS.items()
            ],
        },
        "openrouter": {
            "label": "OpenRouter",
            "has_key": bool(key),
            "key_env": "OPENROUTER_API_KEY_HACKATHON",
            "key_source": key_source,
            "models": [
                {"id": f"openrouter:{model}", "label": label}
                for model, (label, *_) in OPENROUTER_MODELS.items()
            ],
        },
        "ollama": {
            "label": "Ollama (local)",
            "ollama_online": online,
            "base_url": OLLAMA_BASE_URL,
            "models": local,
            "fastest": fastest_local(local),
        },
    }


def pick_defaults(catalog: dict) -> dict:
    """Starting lineup: the spec's Claude defaults when Anthropic is configured,
    otherwise the first provider that can actually answer."""
    fastest = catalog["ollama"]["fastest"]
    if catalog["anthropic"]["has_key"]:
        module, observer = "anthropic:claude-haiku-5-5", "anthropic:claude-sonnet-5-5"
    elif catalog["openrouter"]["has_key"]:
        module, observer = "openrouter:meta-llama/llama-3.3-70b-instruct", "openrouter:openai/gpt-4.1-mini"
    elif fastest:
        module = observer = fastest
    else:
        module, observer = "anthropic:claude-haiku-5-5", "anthropic:claude-sonnet-5-5"
    # The synthesizer and the world model both want the stronger of the two.
    return {"module": module, "synth": observer, "world": observer}


# ------------------------------------------------------------- JSON recovery

def extract_json(text: str) -> dict | None:
    """Best-effort: the reply itself, a fenced block, or the outermost braces."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    candidates = [text]
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        candidates.append(fenced.group(1).strip())
    braces = re.search(r"\{.*\}", text, re.S)
    if braces:
        candidates.append(braces.group(0))
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def clamp_bid(value) -> int:
    """Any bid-like value -> an integer in [1, 10]."""
    if isinstance(value, bool):
        value = None
    if isinstance(value, str):
        match = re.search(r"-?\d+(?:\.\d+)?", value)
        value = float(match.group(0)) if match else None
    try:
        bid = round(float(value))
    except (TypeError, ValueError, OverflowError):
        bid = DEFAULT_BID
    return max(1, min(10, bid))


def _salvage_fields(text: str) -> dict:
    """Pull fields out of malformed or truncated JSON, one regex at a time."""
    fields = {}
    for key in ("thought", "bid_reason", "stance"):
        match = re.search(rf'"?{key}"?\s*[:=]\s*"((?:[^"\\]|\\.)*)', text, re.S)
        if match:
            fields[key] = match.group(1).replace('\\"', '"').replace("\\n", " ")
    bid = re.search(r'"?bid"?\s*[:=]\s*"?(-?\d+(?:\.\d+)?)', text)
    if bid:
        fields["bid"] = bid.group(1)
    return fields


UNPARSEABLE = "Unparseable JSON response"


def normalize_proposal(text: str) -> ModuleProposal | None:
    """Turn a model's reply into a valid proposal, repairing what can be
    repaired: fenced or chatty JSON, a nested object, truncated JSON whose
    fields are still readable. Returns None when no thought field can be
    found, so plain prose never enters the auction. Never raises."""
    data = extract_json(text)
    if data is not None and "thought" not in data:
        nested = [value for value in data.values() if isinstance(value, dict) and "thought" in value]
        data = nested[0] if nested else data
    if not data:
        data = _salvage_fields(text or "")

    thought = " ".join(str(data.get("thought") or "").split())
    if not thought:
        return None
    if len(thought) > MAX_THOUGHT_CHARS:
        thought = thought[: MAX_THOUGHT_CHARS - 1].rstrip() + "…"

    stance = str(data.get("stance") or "").strip().lower()
    if stance not in STANCES:
        stance = next((known for known in STANCES if known in stance), "advance")

    return ModuleProposal(
        thought=thought,
        bid=clamp_bid(data.get("bid")),
        bid_reason=" ".join(str(data.get("bid_reason") or "").split())[:160],
        stance=stance,
    )


# --------------------------------------------------------------- model calls

@dataclass
class Completion:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    reported_cost: float | None = None
    truncated: bool = False


def price_per_mtok(provider: str, model: str) -> tuple[float, float]:
    """(input, output) dollars per million tokens. Local models are free."""
    if provider == "ollama":
        return (0.0, 0.0)
    table = ANTHROPIC_MODELS if provider == "anthropic" else OPENROUTER_MODELS
    return table.get(model, ("", *UNKNOWN_MODEL_PRICE))[1:]


def estimate_cost(provider: str, model: str, completion: Completion) -> float:
    if provider != "ollama" and completion.reported_cost is not None:
        return float(completion.reported_cost)
    input_price, output_price = price_per_mtok(provider, model)
    return (completion.input_tokens * input_price + completion.output_tokens * output_price) / 1_000_000


def _explain(provider: str, exc: Exception) -> str:
    sdk = anthropic if provider == "anthropic" else openai
    label = PROVIDER_LABELS[provider]
    if isinstance(exc, sdk.AuthenticationError):
        return f"{label} rejected the API key"
    if isinstance(exc, sdk.PermissionDeniedError):
        return f"{label} denied access to this model"
    if isinstance(exc, sdk.NotFoundError):
        return f"{label} does not know this model"
    if isinstance(exc, sdk.RateLimitError):
        return f"{label} rate limit reached"
    if isinstance(exc, sdk.BadRequestError):
        return f"{label} rejected the request: {getattr(exc, 'message', exc)}"[:240]
    if isinstance(exc, sdk.APITimeoutError):
        return f"{label} timed out"
    if isinstance(exc, sdk.APIConnectionError):
        if provider == "ollama":
            return f"cannot reach Ollama at {OLLAMA_BASE_URL}"
        return f"cannot reach {label}"
    if isinstance(exc, sdk.APIStatusError):
        return f"{label} returned HTTP {exc.status_code}"
    return f"{label} call failed: {exc}"[:240]


async def _call_anthropic(
    model: str, system: str, user: str, schema: dict, max_tokens: int, effort: str
) -> Completion:
    client = _anthropic_client()
    request = dict(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    )
    if model == "claude-haiku-5-5":
        # The only current model where thinking may be switched off.
        response = await client.messages.create(thinking={"type": "disabled"}, **request)
    elif model in ANTHROPIC_FALLBACK_MODELS:
        # Thinking is always on (never send a thinking config).
        response = await client.beta.messages.create(
            betas=[ANTHROPIC_FALLBACK_BETA], fallbacks="default", **request
        )
    else:
        response = await client.messages.create(**request)

    if response.stop_reason == "refusal":
        category = getattr(response.stop_details, "category", None)
        raise ProviderError("declined by Anthropic's safety classifier" + (f" ({category})" if category else ""))

    usage = response.usage
    return Completion(
        text="".join(block.text for block in response.content if block.type == "text"),
        input_tokens=(usage.input_tokens or 0)
        + (usage.cache_read_input_tokens or 0)
        + (usage.cache_creation_input_tokens or 0),
        output_tokens=usage.output_tokens or 0,
        truncated=response.stop_reason == "max_tokens",
    )


async def _call_openai_compatible(
    provider: str, model: str, system: str, user: str, max_tokens: int, effort: str
) -> Completion:
    client = _openai_client(provider)
    request = dict(
        model=model,
        max_tokens=max_tokens,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
    )
    if provider == "ollama":
        # Local thinking models otherwise spend the whole budget reasoning and
        # return empty content.
        extra_body = {"reasoning_effort": "none"}
    else:
        # Flagship models on OpenRouter reason at high effort by default, which
        # is slow and can use up max_tokens before any JSON appears. Models
        # that cannot reason ignore this.
        extra_body = {"reasoning": {"effort": effort}}
    try:
        response = await client.chat.completions.create(
            response_format={"type": "json_object"}, extra_body=extra_body, **request
        )
    except (openai.BadRequestError, openai.NotFoundError):
        # Some models reject JSON mode or the reasoning switch; ask plainly and
        # let the fallback extractor find the JSON.
        response = await client.chat.completions.create(**request)

    choices = response.choices or []
    if not choices:
        raise ProviderError(f"{PROVIDER_LABELS[provider]} returned no choices")
    message = choices[0].message
    text = message.content or getattr(message, "reasoning", None) or ""
    if not text.strip():
        raise ProviderError(f"{PROVIDER_LABELS[provider]} returned an empty message")

    usage = response.usage
    return Completion(
        text=text,
        input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
        output_tokens=getattr(usage, "completion_tokens", 0) or 0,
        reported_cost=getattr(usage, "cost", None) if provider == "openrouter" else None,
        truncated=choices[0].finish_reason == "length"
        or (getattr(usage, "completion_tokens", 0) or 0) >= max_tokens,
    )


async def _call(ref: str, system: str, user: str, schema: dict, max_tokens: int, effort: str) -> Completion:
    provider, model = parse_ref(ref)
    try:
        if provider == "anthropic":
            return await _call_anthropic(model, system, user, schema, max_tokens, effort)
        return await _call_openai_compatible(provider, model, system, user, max_tokens, effort)
    except (anthropic.APIError, openai.APIError, httpx.HTTPError) as exc:
        raise ProviderError(_explain(provider, exc)) from exc


async def complete(
    ref: str, system: str, user: str, schema: dict, *, max_tokens: int = MAX_TOKENS, effort: str = "low"
) -> tuple[str, dict]:
    """One JSON-producing call -> (text, metrics). Raises ProviderError."""
    try:
        provider, model = parse_ref(ref)
    except ValueError as exc:
        raise ProviderError(str(exc)) from exc
    reason = unavailable_reason(ref)
    if reason:
        raise ProviderError(reason)

    started = time.perf_counter()
    attempts = [await _call(ref, system, user, schema, max_tokens, effort)]
    if attempts[0].truncated and extract_json(attempts[0].text) is None:
        attempts.append(await _call(ref, system, user, schema, max(RETRY_MAX_TOKENS, max_tokens * 2), effort))

    metrics = {
        "model": ref,
        "latency_ms": round((time.perf_counter() - started) * 1000),
        "input_tokens": sum(attempt.input_tokens for attempt in attempts),
        "output_tokens": sum(attempt.output_tokens for attempt in attempts),
        "estimated_cost_usd": round(sum(estimate_cost(provider, model, attempt) for attempt in attempts), 6),
    }
    return attempts[-1].text, metrics


async def propose(ref: str, system: str, user: str) -> dict:
    """A module's proposal plus call metrics. Never raises on a provider or
    parsing failure: the module comes back with `error` set and sits out."""
    try:
        text, metrics = await complete(ref, system, user, PROPOSAL_SCHEMA)
    except ProviderError as exc:
        return {
            "thought": "", "bid": 0, "bid_reason": "", "stance": "", "error": str(exc),
            "model": ref, "latency_ms": 0, "input_tokens": 0, "output_tokens": 0,
            "estimated_cost_usd": 0.0,
        }
    proposal = normalize_proposal(text)
    if proposal is None:  # the call was paid for, but the module sits this tick out
        return {"thought": "", "bid": 0, "bid_reason": "", "stance": "", "error": UNPARSEABLE, **metrics}
    return {**proposal.model_dump(), "error": None, **metrics}


async def synthesize(ref: str, system: str, user: str) -> dict:
    """The Executive Synthesizer's plan plus call metrics. Raises ProviderError."""
    text, metrics = await complete(ref, system, user, PLAN_SCHEMA)
    data = extract_json(text) or {}
    plan = data.get("plan")
    if isinstance(plan, str):
        plan = plan.splitlines()
    bullets = [  # drop list markers ("- ", "1. ") but keep leading figures like "12 MW"
        re.sub(r"^(?:[-•*]|\d+[.)])\s+", "", " ".join(str(item).split()))
        for item in (plan if isinstance(plan, list) else [])
    ]
    bullets = [bullet for bullet in bullets if bullet][:3]
    if not bullets:
        raise ProviderError("the synthesizer returned no usable plan")
    return {
        "bullets": bullets,
        "blind_spot": " ".join(str(data.get("blind_spot") or "").split()),
        **metrics,
    }


def _titled(items, keys: tuple[str, ...]) -> list[dict]:
    """Keep the well-formed entries of a model-written list of small objects."""
    cleaned = []
    for item in items if isinstance(items, list) else []:
        text = " ".join(str(item.get("text") or "").split()) if isinstance(item, dict) else ""
        if len(text.split()) >= 5:  # models sometimes pad a list with "placeholder" or "..."
            cleaned.append({key: " ".join(str(item.get(key) or "").split()) for key in keys})
    return cleaned


async def debrief(ref: str, system: str, user: str) -> dict:
    """The post-run analyst's story and asides plus call metrics. Raises ProviderError."""
    text, metrics = await complete(
        ref, system, user, DEBRIEF_SCHEMA, max_tokens=DEBRIEF_MAX_TOKENS, effort="medium"
    )
    data = extract_json(text) or {}
    story = _titled(data.get("story"), ("ticks", "title", "text"))
    if not story:
        raise ProviderError("the analyst returned no usable debrief")
    return {
        "headline": " ".join(str(data.get("headline") or "").split()),
        "story": story,
        "asides": _titled(data.get("asides"), ("title", "text")),
        **metrics,
    }


async def simulate(ref: str, system: str, user: str) -> dict:
    """The world model's answer to one broadcast plus call metrics: what
    happened, the new gauge readings, and whether the scenario has ended.
    Raises ProviderError."""
    text, metrics = await complete(ref, system, user, WORLD_SCHEMA)
    data = extract_json(text) or {}
    event = " ".join(str(data.get("event") or "").split())[:500]
    gauges = data.get("gauges") if isinstance(data.get("gauges"), list) else []
    if not event and not gauges:
        raise ProviderError("the world model returned no usable answer")
    outcome = str(data.get("outcome") or "").strip().lower()
    outcome = outcome if outcome in ("success", "failure") else "ongoing"
    return {
        "event": event,
        "gauges": gauges,
        "outcome": outcome,
        "outcome_text": " ".join(str(data.get("outcome_text") or "").split())[:300] if outcome != "ongoing" else "",
        **metrics,
    }
