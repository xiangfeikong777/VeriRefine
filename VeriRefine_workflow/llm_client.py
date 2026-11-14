from __future__ import annotations

import inspect

# --- Pricing table — USD per 1 million tokens ---

_PRICES: dict[str, dict[str, float]] = {
    "claude-sonnet-4-6": {
        "input": 1.50, "cache_write": 1.875, "cache_read": 0.15, "output": 7.50,
    },
    # Introductory pricing through 2026-08-31 ($2/$10); standard is $3/$15.
    "claude-sonnet-5": {
        "input": 2.00, "cache_write": 2.50, "cache_read": 0.20, "output": 10.00,
    },
}

_NO_SAMPLING_PARAMS: tuple[str, ...] = (
    "claude-sonnet-5", "claude-opus-4-7", "claude-opus-4-8", "claude-fable-5",
)

_DEFAULT_PRICES = _PRICES["claude-sonnet-4-6"]


def empty_usage() -> dict:
    """Return a zeroed token-usage dict."""
    return {
        "input_tokens": 0,
        "cache_write_tokens": 0,
        "cache_read_tokens": 0,
        "output_tokens": 0,
    }


def add_usage(a: dict, b: dict) -> dict:
    """Sum two token-usage dicts."""
    keys = ("input_tokens", "cache_write_tokens", "cache_read_tokens", "output_tokens")
    return {k: a.get(k, 0) + b.get(k, 0) for k in keys}


def compute_cost(usage: dict, model: str) -> float:
    """Compute API cost in USD for the given token-usage dict and model."""
    prices = _PRICES.get(model, _DEFAULT_PRICES)
    million = 1_000_000
    return (
        usage.get("input_tokens", 0) * prices["input"] / million
        + usage.get("cache_write_tokens", 0) * prices["cache_write"] / million
        + usage.get("cache_read_tokens", 0) * prices["cache_read"] / million
        + usage.get("output_tokens", 0) * prices["output"] / million
    )


def require_api_key(model: str) -> None:
    """Exit with a clear message when the Anthropic API key is missing."""
    import os
    import sys
    import config as cfg

    value = cfg.ANTHROPIC_API_KEY or os.environ.get("ANTHROPIC_API_KEY")
    if not value:
        sys.exit(f"ERROR: model '{model}' needs ANTHROPIC_API_KEY. Set it in the "
                 "environment or in .env at the repository root.")


def call_llm(
    messages: list[dict],
    model: str,
    max_tokens: int,
    temperature: float,
) -> tuple[str, dict]:
    """Call the Anthropic API and return (text, usage)."""
    import time
    import anthropic
    import config as cfg

    t0 = time.monotonic()
    api_key = cfg.ANTHROPIC_API_KEY or None
    client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()

    retry_delays = [15, 30, 60]
    for attempt, delay in enumerate([0] + retry_delays):
        if delay:
            print(f"  [anthropic] transient API error — retrying in {delay}s "
                  f"(attempt {attempt + 1}/{len(retry_delays) + 1})", flush=True)
            time.sleep(delay)
        try:
            kwargs = dict(model=model, max_tokens=max_tokens, messages=messages)
            if not model.startswith(_NO_SAMPLING_PARAMS):
                if "temperature" in inspect.signature(client.messages.create).parameters:
                    kwargs["temperature"] = temperature
                else:
                    kwargs["extra_body"] = {"temperature": temperature}
            response = client.messages.create(**kwargs)
            break
        except (anthropic.APIConnectionError,
                anthropic.RateLimitError,
                anthropic.InternalServerError):
            if attempt == len(retry_delays):
                raise

    latency_ms = round((time.monotonic() - t0) * 1000)
    usage_obj = response.usage
    usage = {
        "input_tokens": getattr(usage_obj, "input_tokens", 0) or 0,
        "cache_write_tokens": getattr(usage_obj, "cache_creation_input_tokens", 0) or 0,
        "cache_read_tokens": getattr(usage_obj, "cache_read_input_tokens", 0) or 0,
        "output_tokens": getattr(usage_obj, "output_tokens", 0) or 0,
        "latency_ms": latency_ms,
    }
    text = next((block.text for block in response.content if block.type == "text"), "")
    return text, usage
