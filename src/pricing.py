"""API prices and the dollar cost of logged calls.

PRICES: $ per 1M tokens (input, cached input, output), standard tier, checked
on 2026-12-01 at https://developers.openai.com/api/docs/pricing. Edit this
table when prices change; a model not listed has no known price (None).
Local models (the ollama backend) cost $0.
"""
from __future__ import annotations

import re

PRICES: dict[str, tuple[float, float, float]] = {
    # name: (input, cached input, output)  $ per 1M tokens
    "gpt-5-nano": (0.05, 0.005, 0.40),      # pilot model; launch price, no longer on the pricing page
    "gpt-6-luna": (0.05, 0.005, 0.25),
    "gpt-6.1-terra": (0.50, 0.025, 2.50),
    "gpt-6.2-sol": (2.00, 0.10, 10.00),
}
_DATE = re.compile(r"-\d{4}-\d{2}-\d{2}$")


def short_name(model: str | None) -> str:
    """'gpt-5-nano-2025-08-07' -> 'gpt-5-nano' (drops a trailing release date)."""
    return _DATE.sub("", model or "")


def price(model: str | None) -> tuple[float, float, float] | None:
    """(input, cached input, output) $/1M for a model id; dated ids match their base name."""
    name = short_name(model)
    if name in PRICES:
        return PRICES[name]
    # longest listed name that the id starts with, e.g. a future "gpt-6-luna-preview"
    hits = [k for k in PRICES if name.startswith(k)]
    return PRICES[max(hits, key=len)] if hits else None


def cost_usd(model: str | None, tokens_in, tokens_out, tokens_cached=None, backend: str = "api") -> float | None:
    """Dollar cost of one call or record. tokens_cached is part of tokens_in.

    Returns 0.0 for local/mock backends and None when the model has no price.
    """
    if backend != "api":
        return 0.0
    p = price(model)
    if p is None:
        return None
    tin, tout, tc = tokens_in or 0, tokens_out or 0, min(tokens_cached or 0, tokens_in or 0)
    return ((tin - tc) * p[0] + tc * p[1] + tout * p[2]) / 1e6


def model_slug(model: str) -> str:
    """Model name as it appears in run ids and file names: 'gpt-oss:20b' -> 'gpt-oss-20b'."""
    return re.sub(r"[^A-Za-z0-9.]+", "-", model).strip("-")
