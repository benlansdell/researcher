"""What one run used from the OpenAI API, and an estimate of what that cost.

The estimate is token counts and web-search calls multiplied by the prices in
`PricingConfig`. It is not read from OpenAI's billing, so it can differ from the
invoice: the prices may be out of date, and discounts or other service tiers
are not modelled.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re

from .config import ModelPrice, PricingConfig


@dataclass
class ModelUsage:
    requests: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    web_searches: int = 0
    cost: float = 0.0
    priced: bool = True


@dataclass
class UsageTracker:
    models: dict[str, ModelUsage] = field(default_factory=dict)

    def record(self, response, requested_model: str, pricing: PricingConfig) -> None:
        """Add one API response. Responses that carry no usage are counted as a request only."""
        usage = getattr(response, "usage", None)
        input_tokens = _count(usage, "input_tokens")
        output_tokens = _count(usage, "output_tokens")
        details = getattr(usage, "input_tokens_details", None)
        cached = _count(details, "cached_tokens")
        cache_write = _count(details, "cache_write_tokens")
        cache_write_12h = _count(
            getattr(details, "cache_write_tokens_details", None), "ttl_12h_tokens"
        )
        searches = _web_searches(response)

        model = getattr(response, "model", None)
        model = model if isinstance(model, str) and model else requested_model
        price = find_price(model, pricing) or find_price(requested_model, pricing)

        entry = self.models.setdefault(model, ModelUsage())
        entry.requests += 1
        entry.input_tokens += input_tokens
        entry.cached_tokens += cached
        entry.output_tokens += output_tokens
        entry.web_searches += searches
        if price is None:
            entry.priced = False
        else:
            entry.cost += request_cost(
                price,
                pricing,
                input_tokens,
                cached,
                cache_write,
                output_tokens,
                searches,
                cache_write_12h_tokens=cache_write_12h,
            )

    def reset(self) -> None:
        self.models.clear()

    def describe(self) -> str | None:
        """One line for the end of a run, or None when no API call was made."""
        if not self.models:
            return None
        usage = "; ".join(
            f"{model}: {_describe_model(entry)}" for model, entry in self.models.items()
        )
        unpriced = [model for model, entry in self.models.items() if not entry.priced]
        total = sum(entry.cost for entry in self.models.values() if entry.priced)
        if not unpriced:
            amount = _dollars(total)
        elif len(unpriced) == len(self.models):
            amount = f"unknown, no price is configured for {', '.join(unpriced)}"
        else:
            amount = f"at least {_dollars(total)}, no price is configured for {', '.join(unpriced)}"
        return f"Estimated API cost: {amount} ({usage})"


# One tracker per process: a CLI invocation is one run.
tracker = UsageTracker()


def find_price(model: str, pricing: PricingConfig) -> ModelPrice | None:
    """The price for a model name, or for the model a dated snapshot name belongs to.

    Only a date suffix is stripped: `gpt-5.6-2026-08-01` matches `gpt-5.6`, but
    `gpt-5.6-luna` does not, because a sibling model has its own price.
    """
    if model in pricing.models:
        return pricing.models[model]
    base = re.sub(r"-\d{4}-\d{2}-\d{2}$", "", model)
    return pricing.models.get(base)


def request_cost(
    price: ModelPrice,
    pricing: PricingConfig,
    input_tokens: int,
    cached_tokens: int,
    cache_write_tokens: int,
    output_tokens: int,
    web_searches: int,
    *,
    cache_write_12h_tokens: int = 0,
) -> float:
    """Dollars for one request.

    Cached and cache-write tokens are counted within the input tokens, and the
    12-hour cache writes within the cache-write tokens.
    """
    fresh = max(input_tokens - cached_tokens - cache_write_tokens, 0)
    write_12h = min(cache_write_12h_tokens, cache_write_tokens)
    write_30m = cache_write_tokens - write_12h
    long = pricing.long_context_over is not None and input_tokens > pricing.long_context_over
    input_factor = pricing.long_input_factor if long else 1.0
    output_factor = pricing.long_output_factor if long else 1.0
    input_cost = (
        fresh * price.input
        + cached_tokens * price.cached_input
        + write_30m * price.cache_write
        + write_12h * price.cache_write * pricing.cache_write_12h_factor
    ) * input_factor
    output_cost = output_tokens * price.output * output_factor
    return (input_cost + output_cost) / 1_000_000 + (
        web_searches * pricing.web_search_per_1k_calls / 1_000
    )


def _web_searches(response) -> int:
    """Searches the model ran. Opening or scanning a page it already found is not a new search."""
    count = 0
    for item in getattr(response, "output", None) or []:
        if getattr(item, "type", None) != "web_search_call":
            continue
        action = getattr(getattr(item, "action", None), "type", None)
        if action in (None, "search"):
            count += 1
    return count


def _count(source, name: str) -> int:
    value = getattr(source, name, None)
    return value if isinstance(value, int) else 0


def _describe_model(entry: ModelUsage) -> str:
    parts = [
        f"{entry.requests} request{'' if entry.requests == 1 else 's'}",
        f"{entry.input_tokens:,} input tokens"
        + (f" of which {entry.cached_tokens:,} cached" if entry.cached_tokens else ""),
        f"{entry.output_tokens:,} output tokens",
    ]
    if entry.web_searches:
        parts.append(
            f"{entry.web_searches} web search{'' if entry.web_searches == 1 else 'es'}"
        )
    return ", ".join(parts)


def _dollars(amount: float) -> str:
    return f"${amount:.2f}" if amount >= 0.01 else f"${amount:.4f}"
