"""Claude API istemcisi.

Tüm ajanlar ve orkestratör Claude'a bu sınıf üzerinden erişir. Sorumlulukları:

- Akışlı (streaming) istek gönderip nihai mesajı döndürmek (uzun yanıtlarda zaman aşımını önler)
- `output_config` ile efor seviyesi ve JSON şeması (structured outputs) ayarlamak
- Prompt caching ve sunucu tarafı reddetme yedeği (server-side fallback) eklemek
- Yedek modele geçilen yanıtları geçmişe doğru biçimde geri eklemek
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

import anthropic

from export_intel.config import LLMSettings

logger = logging.getLogger(__name__)

SERVER_SIDE_FALLBACK_BETA = "server-side-fallback-2026-07-01"

#: Sunucu tarafı `fallbacks` parametresini destekleyen modeller.
FALLBACK_CAPABLE_MODELS = frozenset(
    {
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-sonnet-5-5",
        "claude-fable-5-2",
        "claude-fable-5-1",
    }
)

MAX_OUTPUT_TOKENS = 128_000


class LLMError(RuntimeError):
    """Claude yanıtı alınamadığında veya işlenemediğinde fırlatılır."""


class ClaudeClient:
    """Anthropic Python SDK etrafında ince, asenkron bir sarmalayıcı."""

    def __init__(self, settings: LLMSettings, client: anthropic.AsyncAnthropic | None = None) -> None:
        self.settings = settings
        self._client = client or anthropic.AsyncAnthropic(
            timeout=settings.request_timeout_seconds,
            max_retries=settings.max_retries,
        )

    async def close(self) -> None:
        await self._client.close()

    def build_request(
        self,
        *,
        model: str,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        effort: str | None = None,
        output_schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        tool_choice: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        request: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens or self.settings.max_tokens,
            "system": system,
            "messages": messages,
        }

        output_config: dict[str, Any] = {}
        if effort:
            output_config["effort"] = effort
        if output_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": output_schema}
        if output_config:
            request["output_config"] = output_config

        if tools:
            request["tools"] = tools
            if tool_choice:
                request["tool_choice"] = tool_choice

        if self.settings.prompt_caching:
            # Otomatik önbellekleme: son önbelleklenebilir bloğa kadar olan önek (araçlar,
            # sistem istemi, konuşma geçmişi) her turda yeniden kullanılır.
            request["cache_control"] = {"type": "ephemeral"}

        betas: list[str] = []
        if self.settings.refusal_fallback and model in FALLBACK_CAPABLE_MODELS:
            betas.append(SERVER_SIDE_FALLBACK_BETA)
            request["fallbacks"] = "default"
        if betas:
            request["betas"] = betas

        return request

    async def create(
        self,
        *,
        model: str,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        effort: str | None = None,
        output_schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        tool_choice: dict[str, Any] | None = None,
        malformed_retry_limit: int = 2,
    ) -> Any:
        """Tek bir Claude isteği gönderir ve tamamlanmış mesajı döndürür."""
        request = self.build_request(
            model=model,
            system=system,
            messages=messages,
            tools=tools,
            effort=effort,
            output_schema=output_schema,
            max_tokens=max_tokens,
            tool_choice=tool_choice,
        )

        last_error: Exception | None = None
        for attempt in range(malformed_retry_limit + 1):
            try:
                async with self._client.beta.messages.stream(**request) as stream:
                    return await stream.get_final_message()
            except anthropic.AnthropicError:
                # Kimlik doğrulama, hız sınırı vb. tipli API hataları olduğu gibi yükseltilir.
                raise
            except ValueError as exc:
                # Akış sırasında ayrıştırılamayan araç girdisi (eager input streaming).
                last_error = exc
                logger.warning(
                    "Model yanıtı ayrıştırılamadı (deneme %s/%s): %s",
                    attempt + 1,
                    malformed_retry_limit + 1,
                    exc,
                )
        raise LLMError(f"Model yanıtı ayrıştırılamadı: {last_error}") from last_error


# ---------------------------------------------------------------------------
# Yanıt yardımcıları
# ---------------------------------------------------------------------------


def _block_type(block: Any) -> str | None:
    return getattr(block, "type", None)


def echo_content(content: Iterable[Any]) -> list[Any]:
    """Asistan içeriğini konuşma geçmişine geri eklemeye hazırlar.

    Yanıt sırasında yedek modele geçildiyse (``fallback`` bloğu), son ``fallback``
    bloğundan önceki düşünme ve araç çağrısı blokları geri gönderilmez; metin blokları
    ve ``fallback`` bloğunun kendisi yerinde korunur.
    """
    blocks = list(content)
    boundary = max((i for i, block in enumerate(blocks) if _block_type(block) == "fallback"), default=None)
    if boundary is None:
        return blocks
    return [
        block
        for index, block in enumerate(blocks)
        if index >= boundary or _block_type(block) in {"text", "fallback"}
    ]


def text_of(content: Iterable[Any]) -> str:
    return "".join(getattr(block, "text", "") for block in content if _block_type(block) == "text")


def tool_uses(content: Iterable[Any]) -> list[Any]:
    return [block for block in content if _block_type(block) == "tool_use"]


def refusal_details(message: Any) -> str:
    details = getattr(message, "stop_details", None)
    if details is None:
        return "Model isteği reddetti."
    category = getattr(details, "category", None) or "belirtilmedi"
    explanation = getattr(details, "explanation", None) or ""
    return f"Model isteği reddetti (kategori: {category}). {explanation}".strip()
