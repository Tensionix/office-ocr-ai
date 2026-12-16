"""Standard short-context Responses API rates in USD per million tokens.
https://developers.openai.com/api/docs/pricing (2026-12-16)
"""
from __future__ import annotations

DEFAULT_MODEL = "gpt-6.1-terra"
RATES = {
    DEFAULT_MODEL: (1.0, 5.0, .05),
    "gpt-6-luna": (.10, .50, .01),
    "gpt-6.2-sol": (2.0, 10.0, .10),
    "gpt-6.3-astra": (8.0, 40.0, .40),
}


def price(model: str, usage: dict, tier: str = "default") -> float | None:
    rates = RATES.get(model.lower())
    if not rates or tier not in {"default", "standard"}:
        return None
    if not usage.get("input_tokens") or "output_tokens" not in usage:
        return None
    inp, out, cached = rates
    read = usage.get("cached_tokens", 0)
    short = usage.get("ttl_30m_tokens", 0)
    long = usage.get("ttl_12h_tokens", 0)
    plain = usage["input_tokens"] - read - short - long
    if (usage["input_tokens"] > 272000 or min(plain, read, short, long, usage["output_tokens"]) < 0
            or usage.get("cache_write_tokens", short + long) != short + long):
        return None
    # Output already includes reasoning. A cached read and a write never overlap.
    return round(((plain + short * 1.25 + long * 2.5) * inp + read * cached
                  + usage["output_tokens"] * out) / 1_000_000, 10)


def estimate(model: str, input_tokens: int, output_tokens: int) -> float | None:
    return price(model, {"input_tokens": input_tokens, "ttl_30m_tokens": input_tokens,
                         "output_tokens": output_tokens})
