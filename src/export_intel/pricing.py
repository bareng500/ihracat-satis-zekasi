"""Claude API kullanımının tahmini maliyeti ve çalıştırma bazında harcama sınırı.

Fiyatlar Anthropic'in liste fiyatlarıdır (USD / milyon token) ve zamanla değişebilir; güncel değerler veya anlaşmalı
fiyatlar ``settings.yaml`` içindeki ``llm.prices`` ile verilebilir. Hesaplanan tutar tahmindir, fatura yerine geçmez.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

PER_MILLION = 1_000_000

#: Fiyatı ayrıca verilmediğinde önbellek yazma (5 dakika) ve okuma için girdi fiyatının katı.
CACHE_WRITE_RATIO = 1.25
CACHE_READ_RATIO = 0.1


class ModelPrice(BaseModel):
    """Bir modelin milyon token başına fiyatı (USD)."""

    model_config = ConfigDict(extra="forbid")

    input: float = Field(ge=0)
    output: float = Field(ge=0)
    cache_write: float | None = Field(default=None, ge=0)
    cache_read: float | None = Field(default=None, ge=0)

    def cost(self, *, input_tokens: int, output_tokens: int, cache_write_tokens: int, cache_read_tokens: int) -> float:
        cache_write = self.input * CACHE_WRITE_RATIO if self.cache_write is None else self.cache_write
        cache_read = self.input * CACHE_READ_RATIO if self.cache_read is None else self.cache_read
        return (
            input_tokens * self.input
            + output_tokens * self.output
            + cache_write_tokens * cache_write
            + cache_read_tokens * cache_read
        ) / PER_MILLION


def _price(input: float, output: float, cache_read: float) -> ModelPrice:  # noqa: A002 - fiyat tablosu okunaklı kalsın
    return ModelPrice(input=input, output=output, cache_read=cache_read)


#: Liste fiyatları (Aralık 2026).
LIST_PRICES: dict[str, ModelPrice] = {
    "claude-fable-5-2": _price(8, 40, 0.20),
    "claude-fable-5-1": _price(10, 50, 0.25),
    "claude-fable-5": _price(10, 50, 1),
    "claude-opus-5-6": _price(4, 20, 0.20),
    "claude-opus-5-5": _price(4, 20, 0.20),
    "claude-opus-5": _price(5, 25, 0.50),
    "claude-opus-4-8": _price(5, 25, 0.50),
    "claude-opus-4-7": _price(5, 25, 0.50),
    "claude-opus-4-6": _price(5, 25, 0.50),
    "claude-sonnet-5-6": _price(2, 10, 0.10),
    "claude-sonnet-5-5": _price(2, 10, 0.10),
    "claude-sonnet-5": _price(2, 10, 0.20),
    "claude-sonnet-4-6": _price(3, 15, 0.30),
    "claude-haiku-5-5": _price(0.10, 0.50, 0.01),
    "claude-haiku-4-5": _price(1, 5, 0.10),
}

#: Uzun istemlerde fiyatı artan modeller: (istemdeki token eşiği, eşik üstündeki fiyat).
LONG_PROMPT_PRICES: dict[str, tuple[int, ModelPrice]] = {
    "claude-haiku-5-5": (100_000, _price(0.50, 2.50, 0.05)),
}

_DATE_SUFFIX = re.compile(r"-\d{8}$")


def _tokens(usage: Any, field: str) -> int:
    return int(getattr(usage, field, 0) or 0)


class PriceBook:
    """Model fiyatları: liste fiyatları ve ``llm.prices`` ile verilen değerler."""

    def __init__(self, overrides: Mapping[str, ModelPrice] | None = None) -> None:
        self._overrides = dict(overrides or {})

    def price(self, model: str | None, prompt_tokens: int = 0) -> ModelPrice | None:
        """Modelin fiyatı; bilinmiyorsa None."""
        for name in (model or "", _DATE_SUFFIX.sub("", model or "")):
            if name in self._overrides:
                return self._overrides[name]
            if name in LONG_PROMPT_PRICES and prompt_tokens > LONG_PROMPT_PRICES[name][0]:
                return LONG_PROMPT_PRICES[name][1]
            if name in LIST_PRICES:
                return LIST_PRICES[name]
        return None

    def cost(self, usage: Any, model: str | None) -> float | None:
        """Tek bir istek denemesinin (``usage`` veya ``usage.iterations`` öğesi) tutarı; fiyat bilinmiyorsa None."""
        input_tokens = _tokens(usage, "input_tokens")
        cache_write = _tokens(usage, "cache_creation_input_tokens")
        cache_read = _tokens(usage, "cache_read_input_tokens")
        price = self.price(model, input_tokens + cache_write + cache_read)
        if price is None:
            return None
        return price.cost(
            input_tokens=input_tokens,
            output_tokens=_tokens(usage, "output_tokens"),
            cache_write_tokens=cache_write,
            cache_read_tokens=cache_read,
        )


class BudgetError(ValueError):
    """Harcama sınırı uygulanamadığında (ör. fiyatı bilinmeyen model) fırlatılır."""


class RunBudget:
    """Bir çalıştırmadaki tüm ajanların paylaştığı harcama sayacı ve (isteğe bağlı) sınırı.

    Sınır yumuşaktır: başlamış istekler yarıda kesilmez, toplanan veriler boşa gitmesin diye çalışan ajanların
    raporlarını tamamlamasına izin verilir. Gerçek tutar bu yüzden sınırı bir miktar aşabilir.
    """

    def __init__(self, limit_usd: float | None = None, spent_usd: float = 0.0) -> None:
        self.limit_usd = limit_usd
        self.spent_usd = spent_usd

    def add(self, amount_usd: float) -> None:
        self.spent_usd += amount_usd

    @property
    def exceeded(self) -> bool:
        return self.limit_usd is not None and self.spent_usd >= self.limit_usd

    def describe(self) -> str:
        return f"Harcama sınırı ({self.limit_usd or 0:.2f} USD) doldu"


def format_usd(amount: float) -> str:
    """Tutarı okunur biçimde yazar; bir sentten küçük tutarlar sıfır görünmez."""
    if 0 < amount < 0.01:
        return "< 0.01 USD"
    return f"{amount:,.2f} USD"
