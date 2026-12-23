"""Claude API istemcisi.

Tüm ajanlar ve orkestratör Claude'a bu sınıf üzerinden erişir. Sorumlulukları:

- Akışlı (streaming) istek gönderip nihai mesajı döndürmek (uzun yanıtlarda zaman aşımını önler)
- `output_config` ile efor seviyesi ve JSON şeması (structured outputs) ayarlamak
- Prompt caching ve sunucu tarafı reddetme yedeği (server-side fallback) eklemek
- Yedek modele geçilen yanıtları geçmişe doğru biçimde geri eklemek
- Akış ortasında kopan istekleri yeniden denemek (SDK yalnızca akış başlamadan önceki hataları yeniden dener)
- Kimlik, bakiye ve yetki hatalarını anlaşılır bir mesajla tek bir hata türünde (``LLMSetupError``) toplamak
"""

from __future__ import annotations

import asyncio
import json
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
        "claude-opus-5-6",
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-sonnet-5-6",
        "claude-sonnet-5-5",
        "claude-fable-5-2",
        "claude-fable-5-1",
    }
)

MAX_OUTPUT_TOKENS = 128_000

#: Yanıtın kullanılmadan atılıp aynı isteğin yeniden gönderildiği durma nedenleri: çıktı şemaya uydurulamadı veya
#: sunucu üretimi yarıda bıraktı. İçerik eksik olabilir; içindeki araç çağrıları çalıştırılmaz.
DISCARD_STOP_REASONS = frozenset({"schema_enforcement_failed", "server_timeout"})
MAX_DISCARDED_RESPONSES = 2

#: Akış başladıktan sonra gelen ve yeniden denemeyle geçebilecek hata türleri.
TRANSIENT_ERROR_TYPES = frozenset({"overloaded_error", "api_error", "timeout_error", "rate_limit_error"})


class LLMError(RuntimeError):
    """Claude yanıtı alınamadığında veya işlenemediğinde fırlatılır."""


class LLMSetupError(LLMError):
    """Kimlik, bakiye, yetki veya model adı sorunu. Yeniden denemek işe yaramaz ve bütün ajanları etkiler."""


class LLMCredentialsError(LLMSetupError):
    """Kimlik bilgisi yok, okunamıyor veya geçersiz."""


_BILLING_MESSAGE = "Claude API hesabında ödeme sorunu var veya bakiye yetersiz (platform.claude.com → Billing)."


def setup_error(exc: Exception, model: str) -> LLMSetupError | None:
    """Hata tüm çalıştırmayı etkileyen bir kurulum sorunuysa anlaşılır bir ``LLMSetupError``, değilse None."""
    if isinstance(exc, TypeError) and "authentication method" in str(exc):
        # SDK, hiçbir kimlik bilgisi bulamadığında istek göndermeden TypeError fırlatır.
        return LLMCredentialsError("Claude API kimlik bilgisi bulunamadı.")
    if isinstance(exc, anthropic.CredentialsError):
        return LLMCredentialsError(f"Claude API kimlik bilgisi okunamadı: {exc}")
    if not isinstance(exc, anthropic.APIStatusError):
        return None
    detail = getattr(exc, "api_message", None) or exc.message
    if exc.status_code == 401:
        return LLMCredentialsError(f"Claude API kimlik bilgisi geçersiz veya süresi dolmuş. {detail}")
    if exc.status_code == 402 or (exc.status_code == 400 and "credit balance" in str(detail).lower()):
        return LLMSetupError(f"{_BILLING_MESSAGE} {detail}")
    if exc.status_code == 403:
        return LLMSetupError(f"Claude API hesabının bu işlem veya '{model}' modeli için yetkisi yok. {detail}")
    if exc.status_code == 404:
        return LLMSetupError(f"'{model}' modeli bulunamadı veya bu hesaba açık değil. {detail}")
    return None


def _is_transient(exc: Exception) -> bool:
    if isinstance(exc, (anthropic.APIConnectionError, anthropic.InternalServerError, anthropic.RateLimitError)):
        return True
    return isinstance(exc, anthropic.APIStatusError) and getattr(exc, "type", None) in TRANSIENT_ERROR_TYPES


class ClaudeClient:
    """Anthropic Python SDK etrafında ince, asenkron bir sarmalayıcı."""

    #: Akış ortasında kopan isteğin yeniden denenmesinden önce beklenen süre; her denemede ikiye katlanır.
    retry_delay_seconds = 2.0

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
        retry_limit: int = 2,
    ) -> Any:
        """Tek bir Claude isteği gönderir ve tamamlanmış mesajı döndürür.

        Akış başladıktan sonra oluşan geçici hatalar (kopan bağlantı, aşırı yük) ve ayrıştırılamayan yanıtlar en fazla
        ``retry_limit`` kez yeniden denenir. Kimlik, bakiye, yetki ve model hataları ``LLMSetupError`` olarak yükselir.
        """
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

        for attempt in range(retry_limit + 1):
            streaming = False
            try:
                async with self._client.beta.messages.stream(**request) as stream:
                    streaming = True
                    return await stream.get_final_message()
            except anthropic.AnthropicError as exc:
                if (problem := setup_error(exc, model)) is not None:
                    raise problem from exc
                # Akış başlamadan oluşan hataları SDK zaten max_retries kadar denemiştir.
                if not streaming or not _is_transient(exc) or attempt == retry_limit:
                    raise
                logger.warning("Claude akışı kesildi (deneme %s/%s): %s", attempt + 1, retry_limit + 1, exc)
                await asyncio.sleep(self.retry_delay_seconds * 2**attempt)
            except TypeError as exc:
                if (problem := setup_error(exc, model)) is not None:
                    raise problem from exc
                raise
            except ValueError as exc:
                # Akış sırasında ayrıştırılamayan araç girdisi (eager input streaming).
                if attempt == retry_limit:
                    raise LLMError(f"Model yanıtı ayrıştırılamadı: {exc}") from exc
                logger.warning("Model yanıtı ayrıştırılamadı (deneme %s/%s): %s", attempt + 1, retry_limit + 1, exc)
        raise AssertionError("ulaşılamaz")  # pragma: no cover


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


def structured_text(content: Iterable[Any]) -> str:
    """Yapılandırılmış (JSON şemalı) yanıtın JSON metni.

    JSON son metin bloğundadır; önünde kısa bir açıklama bloğu bulunabilir. Yanıtın ortasında yedek modele
    geçildiyse JSON birden fazla bloğa bölünmüş olabilir. Geçerli bir JSON nesnesi bulunamazsa tüm metin döner.
    """
    blocks = list(content)
    boundary = max((i for i, block in enumerate(blocks) if _block_type(block) == "fallback"), default=-1)
    everything = text_of(blocks)
    last = next((block.text for block in reversed(blocks) if _block_type(block) == "text"), "")
    for candidate in (last, text_of(blocks[boundary + 1 :]), everything):
        try:
            if isinstance(json.loads(candidate), dict):
                return candidate
        except ValueError:
            continue
    return everything


def tool_uses(content: Iterable[Any]) -> list[Any]:
    return [block for block in content if _block_type(block) == "tool_use"]


def refusal_details(message: Any) -> str:
    details = getattr(message, "stop_details", None)
    if details is None:
        return "Model isteği reddetti."
    category = getattr(details, "category", None) or "belirtilmedi"
    explanation = getattr(details, "explanation", None) or ""
    return f"Model isteği reddetti (kategori: {category}). {explanation}".strip()
