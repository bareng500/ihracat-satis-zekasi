"""Tahmini maliyet ve harcama sınırı testleri."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from export_intel.config import LLMSettings
from export_intel.llm import FALLBACK_CAPABLE_MODELS
from export_intel.pricing import LIST_PRICES, ModelPrice, PriceBook, RunBudget, format_usd
from export_intel.schemas import UsageStats


def _usage(input_tokens: int = 0, output_tokens: int = 0, read: int = 0, write: int = 0, **extra: Any) -> SimpleNamespace:
    return SimpleNamespace(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_input_tokens=read,
        cache_creation_input_tokens=write,
        **extra,
    )


def test_cost_covers_every_token_type() -> None:
    book = PriceBook()
    million = 1_000_000
    assert book.cost(_usage(input_tokens=million), "claude-opus-5-5") == pytest.approx(4)
    assert book.cost(_usage(output_tokens=million), "claude-opus-5-5") == pytest.approx(20)
    assert book.cost(_usage(read=million), "claude-opus-5-5") == pytest.approx(0.20)
    assert book.cost(_usage(write=million), "claude-opus-5-5") == pytest.approx(5)
    assert book.cost(_usage(million, million, million, million), "claude-opus-5-5") == pytest.approx(29.20)


def test_dated_model_ids_and_unknown_models() -> None:
    book = PriceBook()
    assert book.price("claude-haiku-4-5-20251001") == LIST_PRICES["claude-haiku-4-5"]
    assert book.price("bilinmeyen-model") is None
    assert book.price(None) is None
    assert book.cost(_usage(10, 10), "bilinmeyen-model") is None


def test_long_prompts_use_the_higher_tier() -> None:
    book = PriceBook()
    assert book.cost(_usage(input_tokens=100_000), "claude-haiku-5-5") == pytest.approx(0.01)
    # Eşik, önbellekten okunanlar dahil istemin tamamına göre uygulanır.
    assert book.cost(_usage(input_tokens=1, read=100_000), "claude-haiku-5-5") == pytest.approx(0.005, rel=1e-3)


def test_every_supported_model_has_a_price() -> None:
    assert FALLBACK_CAPABLE_MODELS <= set(LIST_PRICES)
    assert LLMSettings().default_model in LIST_PRICES


def test_configured_prices_override_the_list() -> None:
    settings = LLMSettings(prices={"claude-opus-5-5": {"input": 1, "output": 2}, "özel": {"input": 3, "output": 4}})
    book = PriceBook(settings.prices)
    assert book.cost(_usage(1_000_000, 1_000_000), "claude-opus-5-5") == pytest.approx(3)
    assert book.cost(_usage(write=1_000_000, read=1_000_000), "özel") == pytest.approx(3 * 1.25 + 0.3)
    with pytest.raises(ValidationError):
        ModelPrice(input=-1, output=2)
    with pytest.raises(ValidationError):
        ModelPrice(input=1, output=2, cikti=3)  # type: ignore[call-arg]


def test_usage_stats_accumulate_cost() -> None:
    stats = UsageStats()
    cost = stats.add(_usage(1_000_000, 100_000), model="claude-opus-5-5")
    assert cost == pytest.approx(6)
    assert stats.add(_usage(10, 10), model="bilinmeyen") == 0
    assert (stats.requests, stats.unpriced_requests) == (2, 1)
    total = UsageStats()
    total.merge(stats)
    total.merge(stats)
    assert total.cost_usd == pytest.approx(12) and total.unpriced_requests == 2


def test_server_side_fallback_is_billed_per_attempt() -> None:
    """Yedek modele geçilen yanıtta üst düzey ``usage`` yalnızca son denemeyi içerir."""
    million = 1_000_000
    usage = _usage(
        million,
        million,
        iterations=[
            _usage(million, 0, type="message", model="claude-opus-5-5"),
            _usage(million, million, type="fallback_message", model="claude-opus-4-8"),
        ],
    )
    stats = UsageStats()
    assert stats.add(usage, model="claude-opus-5-5") == pytest.approx(4 + 5 + 25)
    assert stats.requests == 1 and stats.input_tokens == 2 * million

    # Listede olmayan yedek model istenen modelin fiyatıyla tahmin edilir.
    unknown = _usage(iterations=[_usage(million, 0, type="fallback_message", model="yeni-model")])
    assert UsageStats().add(unknown, model="claude-opus-5-5") == pytest.approx(4)

    # Olağan yanıttaki tek öğelik döküm toplamı değiştirmez.
    plain = _usage(million, 0, iterations=[_usage(million, 0, type="message", model="claude-opus-5-5")])
    stats = UsageStats()
    assert stats.add(plain, model="claude-opus-5-5") == pytest.approx(4)
    assert stats.input_tokens == million


def test_run_budget() -> None:
    unlimited = RunBudget()
    unlimited.add(1000)
    assert unlimited.exceeded is False and unlimited.spent_usd == 1000
    budget = RunBudget(2.0, spent_usd=0.5)
    budget.add(1.4)
    assert budget.exceeded is False
    budget.add(0.1)
    assert budget.exceeded is True
    assert budget.describe() == "Harcama sınırı (2.00 USD) doldu"


@pytest.mark.parametrize(("amount", "text"), [(0, "0.00 USD"), (0.004, "< 0.01 USD"), (1234.5, "1,234.50 USD")])
def test_format_usd(amount: float, text: str) -> None:
    assert format_usd(amount) == text
