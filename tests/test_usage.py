from types import SimpleNamespace

import pytest

from research_wiki.config import ModelPrice, PricingConfig
from research_wiki.usage import UsageTracker, find_price, request_cost


PRICE = ModelPrice(input=5.00, cached_input=0.50, cache_write=6.25, output=30.00)
PRICING = PricingConfig(models={"gpt-test": PRICE})


def _response(model, input_tokens, output_tokens, *, cached=0, cache_write=0, actions=()):
    return SimpleNamespace(
        model=model,
        usage=SimpleNamespace(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            input_tokens_details=SimpleNamespace(
                cached_tokens=cached, cache_write_tokens=cache_write
            ),
        ),
        output=[
            SimpleNamespace(type="web_search_call", action=SimpleNamespace(type=action))
            for action in actions
        ]
        + [SimpleNamespace(type="message", content=[])],
    )


def test_request_cost_prices_each_kind_of_token_and_each_search():
    # 700k fresh + 200k cached + 100k cache-write input, 100k output, 3 searches
    cost = request_cost(PRICE, PricingConfig(long_context_over=None), 1_000_000, 200_000, 100_000, 100_000, 3)

    assert cost == pytest.approx(0.7 * 5.00 + 0.2 * 0.50 + 0.1 * 6.25 + 0.1 * 30.00 + 0.03)


def test_request_cost_charges_twelve_hour_cache_writes_at_double_the_rate():
    cost = request_cost(PRICE, PRICING, 100_000, 0, 100_000, 0, 0, cache_write_12h_tokens=40_000)

    assert cost == pytest.approx((60_000 * 6.25 + 40_000 * 6.25 * 2.0) / 1e6)


def test_tracker_matches_a_real_response_from_the_api():
    # Usage exactly as returned by gpt-5.6-sol for one small web-search request.
    response = SimpleNamespace(
        model="gpt-5.6-sol",
        usage=SimpleNamespace(
            input_tokens=8542,
            output_tokens=362,
            input_tokens_details=SimpleNamespace(
                cached_tokens=0,
                cache_write_tokens=4648,
                cache_write_tokens_details=SimpleNamespace(
                    ttl_12h_tokens=0, ttl_30m_tokens=4648
                ),
            ),
        ),
        output=[
            SimpleNamespace(type="reasoning"),
            SimpleNamespace(type="web_search_call", action=SimpleNamespace(type="search")),
            SimpleNamespace(type="message", content=[]),
        ],
    )
    tracker = UsageTracker()

    tracker.record(response, "gpt-5.6", PricingConfig())

    # 3,894 fresh at $5, 4,648 written to cache at $6.25, 362 out at $30, one search at $0.01
    assert tracker.models["gpt-5.6-sol"].cost == pytest.approx(
        (3894 * 5.00 + 4648 * 6.25 + 362 * 30.00) / 1e6 + 0.01
    )
    assert tracker.describe() == (
        "Estimated API cost: $0.07 (gpt-5.6-sol: 1 request, "
        "8,542 input tokens, 362 output tokens, 1 web search)"
    )


def test_request_cost_applies_long_context_rates_to_the_whole_request():
    short = request_cost(PRICE, PRICING, 272_000, 0, 0, 10_000, 0)
    long = request_cost(PRICE, PRICING, 272_001, 0, 0, 10_000, 0)

    assert short == pytest.approx(0.272 * 5.00 + 0.01 * 30.00)
    assert long == pytest.approx(0.272001 * 5.00 * 2.0 + 0.01 * 30.00 * 1.5)


def test_find_price_accepts_a_dated_snapshot_but_not_a_sibling_model():
    assert find_price("gpt-test", PRICING) is PRICE
    assert find_price("gpt-test-2026-08-01", PRICING) is PRICE
    assert find_price("gpt-test-luna", PRICING) is None


def test_default_prices_cover_the_default_model_and_its_alias():
    pricing = PricingConfig()

    assert find_price("gpt-5.6", pricing) == find_price("gpt-5.6-sol", pricing)
    assert find_price("gpt-5.6", pricing).output == 30.00
    assert find_price("gpt-5.6-luna", pricing) is None


def test_tracker_totals_a_run_and_describes_it_on_one_line():
    tracker = UsageTracker()
    assert tracker.describe() is None

    tracker.record(_response("gpt-test", 100_000, 10_000, cached=40_000), "gpt-test", PRICING)
    tracker.record(
        _response("gpt-test", 200_000, 20_000, actions=("search", "open_page", "search")),
        "gpt-test",
        PRICING,
    )

    # (60k fresh + 40k cached + 200k fresh) input, 30k output, 2 searches
    expected = (260_000 * 5.00 + 40_000 * 0.50 + 30_000 * 30.00) / 1e6 + 0.02
    assert tracker.models["gpt-test"].cost == pytest.approx(expected)
    assert tracker.describe() == (
        "Estimated API cost: $2.24 (gpt-test: 2 requests, "
        "300,000 input tokens of which 40,000 cached, 30,000 output tokens, 2 web searches)"
    )


def test_tracker_prices_by_the_requested_model_when_the_response_names_another():
    tracker = UsageTracker()

    tracker.record(_response("gpt-test-preview", 200_000, 0), "gpt-test", PRICING)

    assert tracker.describe().startswith("Estimated API cost: $1.00 (gpt-test-preview: 1 request, ")


def test_tracker_says_so_when_a_model_has_no_price():
    tracker = UsageTracker()
    tracker.record(_response("mystery", 1_000, 100), "mystery", PRICING)
    assert tracker.describe() == (
        "Estimated API cost: unknown, no price is configured for mystery "
        "(mystery: 1 request, 1,000 input tokens, 100 output tokens)"
    )

    tracker.record(_response("gpt-test", 200_000, 0), "gpt-test", PRICING)
    assert tracker.describe().startswith(
        "Estimated API cost: at least $1.00, no price is configured for mystery ("
    )


def test_tracker_counts_a_response_without_usage_as_a_request():
    tracker = UsageTracker()

    tracker.record(SimpleNamespace(output=[]), "gpt-test", PRICING)

    assert tracker.describe() == (
        "Estimated API cost: $0.0000 (gpt-test: 1 request, 0 input tokens, 0 output tokens)"
    )
