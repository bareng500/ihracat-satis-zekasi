"""MCP bağlantı yöneticisi.

Yapılandırmadaki MCP sunucularını (stdio alt süreçleri veya HTTP uç noktaları) başlatır, araç
listelerini toplar, araçları Claude'un anlayacağı tanımlara dönüştürür ve ajanlardan gelen araç
çağrılarını doğru sunucuya yönlendirir.

Araç adları sunucular arasında çakışmasın diye Claude'a ``<sunucu>__<araç>`` biçiminde sunulur.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anyio
import httpx2
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from export_intel.config import MCPServerConfig
from export_intel.security import SecretFileError, check_http_url, read_secret_file

logger = logging.getLogger(__name__)

TOOL_NAME_SEPARATOR = "__"

#: HTTP sunucuları için zaman aşımları (saniye). Uzun süre açık kalan SSE akışı için okuma süresi daha uzundur;
#: MCP SDK 1.x'teki ``streamablehttp_client`` varsayılanlarıyla aynıdır.
HTTP_TIMEOUT_SECONDS = 30.0
HTTP_READ_TIMEOUT_SECONDS = 300.0


@dataclass(frozen=True)
class MCPToolBinding:
    server: str
    tool: str
    qualified_name: str
    description: str
    input_schema: dict[str, Any]

    def to_anthropic(self) -> dict[str, Any]:
        """Claude Messages API araç tanımı.

        Akışlı isteklerde araç girdileri parça parça gelsin diye ``eager_input_streaming`` açıktır;
        girdiler çalıştırılmadan önce ajan tarafında şemaya göre doğrulanır.
        """
        return {
            "name": self.qualified_name,
            "description": f"[{self.server}] {self.description}".strip(),
            "input_schema": self.input_schema,
            "eager_input_streaming": True,
        }


@dataclass
class ToolCallOutcome:
    text: str
    is_error: bool


class MCPConnectionError(RuntimeError):
    """Bir MCP sunucusuna bağlanılamadığında fırlatılır."""


class MCPConnectionManager:
    """Birden fazla MCP sunucusuyla oturumları yöneten asenkron bağlam yöneticisi.

    Kullanım::

        async with MCPConnectionManager(servers, data_dir=..., reports_dir=...) as mcp:
            await mcp.connect(["erp", "finance"])
            tools = mcp.tools_for(["erp"])
            outcome = await mcp.call_tool("erp__get_sales_summary", {...})

    Tüm bağlantılar aynı asenkron görev içinde açılıp kapatılmalıdır (orkestratör bunu sağlar);
    araç çağrıları ise eşzamanlı görevlerden güvenle yapılabilir.
    """

    def __init__(
        self,
        servers: dict[str, MCPServerConfig],
        *,
        data_dir: Path | None = None,
        reports_dir: Path | None = None,
        max_result_chars: int = 60000,
        privacy_args: Sequence[str] = (),
    ) -> None:
        self._configs = servers
        self._data_dir = data_dir
        self._reports_dir = reports_dir
        self._max_result_chars = max_result_chars
        self._privacy_args = list(privacy_args)
        self._stack = AsyncExitStack()
        self._sessions: dict[str, ClientSession] = {}
        self._bindings: dict[str, MCPToolBinding] = {}
        self._failed: dict[str, str] = {}

    async def __aenter__(self) -> MCPConnectionManager:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    # ------------------------------------------------------------------ durum

    @property
    def connected_servers(self) -> list[str]:
        return sorted(self._sessions)

    @property
    def failed_servers(self) -> dict[str, str]:
        return dict(self._failed)

    def binding(self, qualified_name: str) -> MCPToolBinding | None:
        return self._bindings.get(qualified_name)

    def bindings(self) -> list[MCPToolBinding]:
        return [self._bindings[name] for name in sorted(self._bindings)]

    def tools_for(self, servers: Iterable[str]) -> list[dict[str, Any]]:
        """Belirtilen sunucuların araç tanımlarını deterministik sırayla döndürür.

        Sabit sıralama, istemler arasında araç listesinin bayt bayt aynı kalmasını ve prompt
        caching önekinin korunmasını sağlar.
        """
        wanted = set(servers)
        return [binding.to_anthropic() for binding in self.bindings() if binding.server in wanted]

    # ------------------------------------------------------------------ bağlantı

    async def connect(self, names: Iterable[str] | None = None) -> None:
        """Sunuculara bağlanır. Bağlanamayan sunucular kaydedilir; çalışma devam eder."""
        targets = list(names) if names is not None else [name for name, cfg in self._configs.items() if cfg.enabled]
        for name in targets:
            if name in self._sessions or name in self._failed:
                continue
            config = self._configs.get(name)
            if config is None:
                self._failed[name] = "mcp_servers.yaml içinde tanımlı değil"
                logger.warning("MCP sunucusu tanımlı değil: %s", name)
                continue
            if not config.enabled:
                self._failed[name] = "devre dışı"
                continue
            try:
                await self._connect_one(config)
                logger.info("MCP sunucusuna bağlanıldı: %s", name)
            except Exception as exc:  # noqa: BLE001 - bir sunucunun hatası diğerlerini durdurmamalı
                self._failed[name] = f"{type(exc).__name__}: {exc}"
                logger.error("MCP sunucusuna bağlanılamadı (%s): %s", name, exc)

    def _server_args(self, config: MCPServerConfig) -> list[str]:
        args = list(config.args)
        if config.pass_data_paths:
            if self._data_dir is not None and "--data-dir" not in args:
                args += ["--data-dir", str(self._data_dir)]
            if self._reports_dir is not None and "--reports-dir" not in args:
                args += ["--reports-dir", str(self._reports_dir)]
            # Gizlilik modu: sunucu, tabloları Claude'a göndermeden önce maskeler.
            args += [flag for flag in self._privacy_args if flag not in args]
        return args

    @staticmethod
    def http_headers(config: MCPServerConfig) -> dict[str, str]:
        """HTTP sunucusuna gönderilecek başlıklar; ``bearer_token_file`` varsa ``Authorization`` başlığı eklenir.

        Adres güvenli değilse (uzak sunucuya şifresiz HTTP) token okunmadan ``MCPConnectionError`` fırlatılır.
        """
        if not config.url:
            raise MCPConnectionError("http sunucusu için 'url' zorunludur")
        try:
            check_http_url(config.url, allow_insecure_http=config.allow_insecure_http)
        except ValueError as exc:
            raise MCPConnectionError(str(exc)) from exc
        headers = dict(config.headers)
        if config.bearer_token_file:
            try:
                token = read_secret_file(config.bearer_token_file)
            except SecretFileError as exc:
                raise MCPConnectionError(str(exc)) from exc
            headers = {name: value for name, value in headers.items() if name.lower() != "authorization"}
            headers["Authorization"] = f"Bearer {token}"
        return headers

    async def _connect_one(self, config: MCPServerConfig) -> None:
        stack = AsyncExitStack()
        try:
            if config.transport == "stdio":
                if not config.command:
                    raise MCPConnectionError("stdio sunucusu için 'command' zorunludur")
                params = StdioServerParameters(
                    command=config.command,
                    args=self._server_args(config),
                    env=dict(config.env) or None,
                    cwd=config.cwd,
                )
                read, write = await stack.enter_async_context(stdio_client(params))
            else:
                headers = self.http_headers(config)
                # Başlıklar ve zaman aşımları SDK 2.x'te HTTP istemcisinde tanımlanır. Yönlendirmeler izlenmez
                # (httpx varsayılanı); SDK yalnızca aynı kaynağa yönlendirmelere izin verir, token başka bir
                # sunucuya gönderilmez.
                http_client = await stack.enter_async_context(
                    httpx2.AsyncClient(
                        headers=headers or None,
                        timeout=httpx2.Timeout(HTTP_TIMEOUT_SECONDS, read=HTTP_READ_TIMEOUT_SECONDS),
                    )
                )
                read, write = await stack.enter_async_context(
                    streamable_http_client(config.url, http_client=http_client)
                )

            session = await stack.enter_async_context(ClientSession(read, write))
            with anyio.fail_after(config.startup_timeout_seconds):
                await session.initialize()
                listing = await session.list_tools()
        except BaseException:
            await stack.aclose()
            raise

        self._stack.push_async_callback(stack.aclose)
        self._sessions[config.name] = session
        for tool in listing.tools:
            qualified = f"{config.name}{TOOL_NAME_SEPARATOR}{tool.name}"
            self._bindings[qualified] = MCPToolBinding(
                server=config.name,
                tool=tool.name,
                qualified_name=qualified,
                description=(tool.description or "").strip(),
                input_schema=tool.input_schema or {"type": "object", "properties": {}},
            )

    async def close(self) -> None:
        await self._stack.aclose()
        self._sessions.clear()
        self._bindings.clear()

    # ------------------------------------------------------------------ araç çağrısı

    async def call_tool(self, qualified_name: str, arguments: dict[str, Any]) -> ToolCallOutcome:
        binding = self._bindings.get(qualified_name)
        if binding is None:
            return ToolCallOutcome(text=f"Bilinmeyen araç: {qualified_name}", is_error=True)
        session = self._sessions.get(binding.server)
        if session is None:
            return ToolCallOutcome(text=f"'{binding.server}' sunucusuna bağlı değil.", is_error=True)

        timeout = self._configs[binding.server].tool_timeout_seconds
        try:
            with anyio.fail_after(timeout):
                result = await session.call_tool(binding.tool, arguments=arguments)
        except TimeoutError:
            return ToolCallOutcome(
                text=f"'{binding.tool}' aracı {timeout:g} saniyede yanıt vermedi. Daha dar filtrelerle yeniden deneyin.",
                is_error=True,
            )
        parts: list[str] = []
        for item in result.content:
            if getattr(item, "type", None) == "text":
                parts.append(item.text)
        text = "\n".join(parts).strip()
        structured = getattr(result, "structured_content", None)
        if not text and structured is not None:
            text = json.dumps(structured, ensure_ascii=False, default=str)
        text = text or "(araç boş sonuç döndürdü)"

        original_length = len(text)
        if original_length > self._max_result_chars:
            text = (
                text[: self._max_result_chars]
                + f"\n\n[NOT: Sonuç {original_length} karakter olduğu için ilk {self._max_result_chars} karakteri "
                "gösterildi. Daha dar filtreler, gruplama veya daha küçük bir 'limit' değeriyle tekrar sorgulayın.]"
            )
        return ToolCallOutcome(text=text, is_error=bool(getattr(result, "is_error", False)))
