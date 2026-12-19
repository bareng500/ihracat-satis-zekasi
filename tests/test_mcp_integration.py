"""Gerçek MCP sunucularını alt süreç olarak (stdio ve streamable HTTP) başlatan entegrasyon testleri.

Claude API'si kullanılmaz; yalnızca MCP istemci-sunucu yolu ve örnek veri üzerindeki araç çağrıları sınanır.
Yalnızca bu testleri atlamak için: ``pytest -m "not integration"``.
"""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import CONFIG_DIR, binding, make_outcome, make_result

from export_intel.agents.base import validate_arguments
from export_intel.config import MCPServerConfig, load_config
from export_intel.mcp_client.manager import MCPConnectionManager
from export_intel.reporting import ReportWriter

pytestmark = pytest.mark.integration


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for_port(port: int, process: subprocess.Popen, log: Path, timeout: float = 90.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            pytest.fail(f"HTTP sunucusu kapandı (kod {process.returncode}):\n{log.read_text(errors='replace')}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return
        except OSError:
            time.sleep(0.25)
    pytest.fail(f"HTTP sunucusu {timeout} saniyede açılmadı:\n{log.read_text(errors='replace')}")


def test_streamable_http_server_end_to_end(sample_dir: Path, tmp_path: Path) -> None:
    """``--transport streamable-http`` ile başlatılan sunucuya HTTP üzerinden (başlıklarla) bağlanılır."""
    port = _free_port()
    log = tmp_path / "server.log"
    with log.open("w", encoding="utf-8") as stderr:
        process = subprocess.Popen(
            [
                sys.executable, "-m", "export_intel.mcp_servers.erp_server",
                "--transport", "streamable-http", "--port", str(port), "--data-dir", str(sample_dir),
            ],
            stdout=subprocess.DEVNULL,
            stderr=stderr,
        )
        try:
            _wait_for_port(port, process, log)
            server = MCPServerConfig(
                name="erp_http",
                transport="http",
                url=f"http://127.0.0.1:{port}/mcp",
                headers={"X-Test": "1"},
                pass_data_paths=False,
            )

            async def scenario():
                async with MCPConnectionManager({"erp_http": server}) as mcp:
                    await mcp.connect(["erp_http"])
                    if not mcp.connected_servers:
                        return mcp.failed_servers, None, None
                    coverage = await mcp.call_tool("erp_http__get_data_coverage", {})
                    error = await mcp.call_tool("erp_http__get_sales_summary", {"group_by": ["renk"]})
                    return mcp.failed_servers, coverage, error

            failed, coverage, error = asyncio.run(asyncio.wait_for(scenario(), timeout=120))
        finally:
            process.terminate()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:  # pragma: no cover
                process.kill()

    assert coverage is not None, f"Bağlanılamadı: {failed}\n{log.read_text(errors='replace')}"
    assert not coverage.is_error
    assert json.loads(coverage.text)["data"]["line_count"] > 0
    assert error.is_error and "renk" in error.text


def test_stdio_servers_end_to_end(sample_dir: Path, tmp_path: Path) -> None:
    config = load_config(CONFIG_DIR)
    reports_dir = tmp_path / "reports"
    ReportWriter(reports_dir).write(make_outcome("20260101-000000-aaaaaa", [make_result("sales_performance")]))

    async def scenario() -> dict:
        async with MCPConnectionManager(
            config.mcp_servers, data_dir=sample_dir, reports_dir=reports_dir, max_result_chars=200000
        ) as mcp:
            await mcp.connect(["erp", "reports", "olmayan"])
            coverage = await mcp.call_tool("erp__get_data_coverage", {})
            summary = await mcp.call_tool(
                "erp__get_sales_summary",
                {"start_date": "2026-01-01", "end_date": "2026-06-30", "group_by": ["country"]},
            )
            listing = await mcp.call_tool("reports__list_reports", {})
            traversal = await mcp.call_tool("reports__get_report_summary", {"run_id": ".."})
            bad_argument = await mcp.call_tool("erp__get_sales_summary", {"group_by": ["renk"]})
            return {
                "connected": mcp.connected_servers,
                "failed": mcp.failed_servers,
                "bindings": mcp.bindings(),
                "coverage": coverage,
                "summary": summary,
                "listing": listing,
                "traversal": traversal,
                "bad_argument": bad_argument,
            }

    result = asyncio.run(asyncio.wait_for(scenario(), timeout=180))

    assert result["connected"] == ["erp", "reports"]
    assert "olmayan" in result["failed"]
    names = {item.qualified_name for item in result["bindings"]}
    assert len([name for name in names if name.startswith("erp__")]) == 8
    assert len([name for name in names if name.startswith("reports__")]) == 5

    coverage = json.loads(result["coverage"].text)
    assert set(coverage) == {"meta", "data"}
    assert not result["coverage"].is_error

    summary = json.loads(result["summary"].text)
    assert summary["data"], "örnek veride 2026 ilk yarısı satışları olmalı"
    assert all("country" in row for row in summary["data"])

    listing = json.loads(result["listing"].text)
    assert [item["run_id"] for item in listing["data"]] == ["20260101-000000-aaaaaa"]

    assert result["traversal"].is_error
    assert result["bad_argument"].is_error
    assert "renk" in result["bad_argument"].text


def test_server_schemas_validate_agent_arguments(sample_dir: Path) -> None:
    """Sunucunun yayınladığı girdi şeması, ajan tarafındaki doğrulamada kullanılabilir olmalı."""
    config = load_config(CONFIG_DIR)

    async def scenario():
        async with MCPConnectionManager(config.mcp_servers, data_dir=sample_dir) as mcp:
            await mcp.connect(["analytics"])
            return {item.qualified_name: item for item in mcp.bindings()}

    bindings = asyncio.run(asyncio.wait_for(scenario(), timeout=180))
    forecast = bindings["analytics__forecast_sales"]
    assert validate_arguments({"horizon": 6, "end_date": "2026-11-30"}, forecast.input_schema) is None
    assert validate_arguments({"horizon": "altı"}, forecast.input_schema) is not None
    assert binding("analytics", "forecast_sales").to_anthropic()["eager_input_streaming"] is True
