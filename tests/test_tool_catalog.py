"""MCP araç kataloğu, sunucu yapılandırması ve ajan talimatları arasındaki tutarlılık testleri."""

from __future__ import annotations

import asyncio
import importlib
import re
import sys

import jsonschema
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
import pytest
from conftest import CONFIG_DIR

from export_intel.agents.registry import AgentRegistry
from export_intel.config import load_config
from export_intel.data.store import DataNotAvailableError
from export_intel.mcp_servers._common import ExportMCPServer

#: Sunucu adı → (modül, beklenen araç sayısı)
SERVERS = {
    "erp": ("export_intel.mcp_servers.erp_server", 8),
    "finance": ("export_intel.mcp_servers.finance_server", 7),
    "crm": ("export_intel.mcp_servers.crm_server", 7),
    "fx": ("export_intel.mcp_servers.fx_server", 5),
    "logistics": ("export_intel.mcp_servers.logistics_server", 4),
    "trade": ("export_intel.mcp_servers.trade_regulation_server", 6),
    "market": ("export_intel.mcp_servers.market_intel_server", 5),
    "inventory": ("export_intel.mcp_servers.inventory_server", 4),
    "analytics": ("export_intel.mcp_servers.analytics_server", 7),
    "reports": ("export_intel.mcp_servers.report_store_server", 5),
}

TOOL_REFERENCE = re.compile(r"`([a-z]+)__([a-z_]+)`")
ANTHROPIC_TOOL_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def _tools(server: str) -> dict:
    module = importlib.import_module(SERVERS[server][0])
    return {tool.name: tool for tool in asyncio.run(module.mcp.list_tools())}


@pytest.fixture(scope="module")
def catalog() -> dict[str, dict]:
    return {server: _tools(server) for server in SERVERS}


def test_total_tool_count(catalog) -> None:
    assert sum(len(tools) for tools in catalog.values()) == 58


@pytest.mark.parametrize("server", sorted(SERVERS))
def test_server_tools_are_well_formed(catalog, server: str) -> None:
    tools = catalog[server]
    assert len(tools) == SERVERS[server][1]
    for name, tool in tools.items():
        assert ANTHROPIC_TOOL_NAME.match(f"{server}__{name}"), name
        assert (tool.description or "").strip(), f"{server}.{name} açıklaması boş"
        schema = tool.input_schema
        assert schema.get("type") == "object"
        jsonschema.Draft202012Validator.check_schema(schema)


def test_config_servers_match_modules() -> None:
    config = load_config(CONFIG_DIR)
    assert set(config.mcp_servers) == set(SERVERS)
    for name, server in config.mcp_servers.items():
        assert server.transport == "stdio"
        assert server.command == sys.executable
        assert server.args == ["-m", SERVERS[name][0]]
        module = importlib.import_module(SERVERS[name][0])
        assert callable(module.main)


def test_agent_instructions_reference_existing_tools(catalog) -> None:
    registry = AgentRegistry.default()
    problems = []
    for spec in registry.specs():
        for server, tool in TOOL_REFERENCE.findall(spec.instructions):
            if server not in spec.mcp_servers:
                problems.append(f"{spec.name}: '{server}' sunucusu ajana tanımlı değil ({server}__{tool})")
            elif tool not in catalog[server]:
                problems.append(f"{spec.name}: {server}__{tool} aracı yok")
    assert not problems, "\n".join(problems)


def test_every_agent_uses_known_servers() -> None:
    registry = AgentRegistry.default()
    for spec in registry.specs():
        assert spec.mcp_servers, spec.name
        assert set(spec.mcp_servers) <= set(SERVERS), spec.name


def test_anticipated_tool_errors_reach_the_model() -> None:
    """MCP SDK 2.x beklenmeyen hataların metnini gizler; parametre/veri hataları ise modele iletilmelidir."""
    server = ExportMCPServer("deneme")

    @server.tool()
    def boz(kind: str) -> dict:
        """Test aracı."""
        if kind == "value":
            raise ValueError("Geçersiz gruplama boyutu 'renk'")
        if kind == "lookup":
            raise DataNotAvailableError("'shipments' tablosu bulunamadı")
        raise RuntimeError("iç ayrıntı")

    async def call(kind: str) -> ToolError:
        with pytest.raises(ToolError) as info:
            await server.call_tool("boz", {"kind": kind})
        return info.value

    value_error = asyncio.run(call("value"))
    assert not isinstance(value_error, UnexpectedToolError)
    assert str(value_error) == "Error executing tool boz: Geçersiz gruplama boyutu 'renk'"
    assert "'shipments' tablosu bulunamadı" in str(asyncio.run(call("lookup")))

    crash = asyncio.run(call("runtime"))
    assert isinstance(crash, UnexpectedToolError)
    assert "iç ayrıntı" not in str(crash)
