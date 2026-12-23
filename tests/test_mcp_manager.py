"""MCP bağlantı yöneticisi testleri (alt süreç başlatmadan)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from conftest import binding

from export_intel.config import MCPServerConfig
from export_intel.mcp_client.manager import MCPConnectionManager


def server(name: str, **fields: Any) -> MCPServerConfig:
    return MCPServerConfig(name=name, **fields)


class FakeSession:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.calls: list[tuple[str, dict]] = []

    async def call_tool(self, name: str, arguments: dict) -> Any:
        self.calls.append((name, arguments))
        return self.result


def manager_with_session(result: Any, *, max_result_chars: int = 60000) -> tuple[MCPConnectionManager, FakeSession]:
    manager = MCPConnectionManager({"erp": server("erp")}, max_result_chars=max_result_chars)
    session = FakeSession(result)
    manager._sessions["erp"] = session  # type: ignore[assignment]
    item = binding("erp", "get_sales_summary")
    manager._bindings[item.qualified_name] = item
    return manager, session


def tool_result(*texts: str, structured: Any = None, is_error: bool = False) -> SimpleNamespace:
    content = [SimpleNamespace(type="text", text=text) for text in texts]
    return SimpleNamespace(content=content, structured_content=structured, is_error=is_error)


def call(manager: MCPConnectionManager, name: str = "erp__get_sales_summary", arguments: dict | None = None):
    return asyncio.run(manager.call_tool(name, arguments or {}))


def test_server_args_add_data_paths() -> None:
    manager = MCPConnectionManager({}, data_dir=Path("veri"), reports_dir=Path("raporlar"))
    config = server("erp", command="python", args=["-m", "paket"])
    assert manager._server_args(config) == ["-m", "paket", "--data-dir", "veri", "--reports-dir", "raporlar"]
    explicit = server("erp", command="python", args=["--data-dir", "ozel"])
    assert manager._server_args(explicit) == ["--data-dir", "ozel", "--reports-dir", "raporlar"]
    remote = server("erp", command="python", args=["-m", "paket"], pass_data_paths=False)
    assert manager._server_args(remote) == ["-m", "paket"]
    assert config.args == ["-m", "paket"]  # yapılandırma değiştirilmez


def test_server_args_add_privacy_flags_once() -> None:
    flag = "--redact-contact-details"
    manager = MCPConnectionManager({}, privacy_args=[flag])
    assert manager._server_args(server("erp", command="python")) == [flag]
    assert manager._server_args(server("erp", command="python", args=[flag])) == [flag]
    assert manager._server_args(server("erp", command="python", pass_data_paths=False)) == []


def test_connect_records_failures_without_stopping() -> None:
    configs = {
        "kapali": server("kapali", command="python", enabled=False),
        "komutsuz": server("komutsuz"),
        "adressiz": server("adressiz", transport="http"),
    }

    async def scenario() -> MCPConnectionManager:
        async with MCPConnectionManager(configs) as manager:
            await manager.connect(["kapali", "komutsuz", "adressiz", "tanimsiz", "kapali"])
            return manager

    manager = asyncio.run(scenario())
    failed = manager.failed_servers
    assert manager.connected_servers == []
    assert failed["kapali"] == "devre dışı"
    assert failed["tanimsiz"] == "mcp_servers.yaml içinde tanımlı değil"
    assert "MCPConnectionError" in failed["komutsuz"] and "command" in failed["komutsuz"]
    assert "MCPConnectionError" in failed["adressiz"] and "url" in failed["adressiz"]


def test_connect_without_names_uses_enabled_servers() -> None:
    configs = {"a": server("a"), "b": server("b", enabled=False)}

    async def scenario() -> dict[str, str]:
        manager = MCPConnectionManager(configs)
        await manager.connect()
        await manager.close()
        return manager.failed_servers

    assert list(asyncio.run(scenario())) == ["a"]


def test_call_tool_returns_text() -> None:
    manager, session = manager_with_session(tool_result('{"a": 1}', "ikinci"))
    outcome = call(manager, arguments={"limit": 5})
    assert outcome.text == '{"a": 1}\nikinci'
    assert outcome.is_error is False
    assert session.calls == [("get_sales_summary", {"limit": 5})]


def test_call_tool_uses_structured_content_and_errors() -> None:
    manager, _ = manager_with_session(tool_result(structured={"sonuç": 1}))
    assert call(manager).text == '{"sonuç": 1}'

    manager, _ = manager_with_session(tool_result())
    assert call(manager).text == "(araç boş sonuç döndürdü)"

    manager, _ = manager_with_session(tool_result("Hata: geçersiz tarih", is_error=True))
    outcome = call(manager)
    assert outcome.is_error is True and "geçersiz tarih" in outcome.text


def test_unresponsive_tool_times_out() -> None:
    manager, session = manager_with_session(None)
    manager._configs["erp"].tool_timeout_seconds = 0.01

    async def hang(name: str, arguments: dict) -> Any:
        await asyncio.sleep(30)

    session.call_tool = hang  # type: ignore[method-assign]
    outcome = call(manager)
    assert outcome.is_error is True
    assert "0.01 saniyede yanıt vermedi" in outcome.text


def test_call_tool_truncates_long_results() -> None:
    manager, _ = manager_with_session(tool_result("x" * 5000), max_result_chars=1000)
    text = call(manager).text
    assert text.startswith("x" * 1000)
    assert "[NOT: Sonuç 5000 karakter" in text
    assert "x" * 1001 not in text


def test_unknown_tool_and_disconnected_server() -> None:
    manager, _ = manager_with_session(tool_result("ok"))
    outcome = call(manager, "erp__olmayan")
    assert outcome.is_error and "Bilinmeyen araç" in outcome.text

    manager._sessions.clear()
    outcome = call(manager)
    assert outcome.is_error and "'erp' sunucusuna bağlı değil" in outcome.text


def test_tool_definitions_are_sorted_and_filtered() -> None:
    manager = MCPConnectionManager({})
    for item in (binding("fx", "b"), binding("erp", "z"), binding("erp", "a")):
        manager._bindings[item.qualified_name] = item
    tools = manager.tools_for(["erp"])
    assert [tool["name"] for tool in tools] == ["erp__a", "erp__z"]
    assert tools[0] == {
        "name": "erp__a",
        "description": "[erp] a açıklaması",
        "input_schema": {"type": "object", "properties": {}},
        "eager_input_streaming": True,
    }
    assert manager.binding("fx__b").server == "fx"
    assert manager.binding("yok") is None
