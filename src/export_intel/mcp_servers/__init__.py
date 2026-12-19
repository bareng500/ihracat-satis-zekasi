"""Ajanların kullandığı özel MCP (Model Context Protocol) sunucuları.

Her modül bağımsız bir MCPServer (MCP Python SDK 2.x) sunucusudur ve şu şekilde başlatılır::

    python -m export_intel.mcp_servers.<modül> --data-dir ./data [--reports-dir ./reports]

Varsayılan taşıma katmanı ``stdio``'dur; ``--transport streamable-http`` ile ağ
üzerinden de yayınlanabilir.
"""

SERVER_MODULES = {
    "erp": "export_intel.mcp_servers.erp_server",
    "finance": "export_intel.mcp_servers.finance_server",
    "crm": "export_intel.mcp_servers.crm_server",
    "fx": "export_intel.mcp_servers.fx_server",
    "logistics": "export_intel.mcp_servers.logistics_server",
    "trade": "export_intel.mcp_servers.trade_regulation_server",
    "market": "export_intel.mcp_servers.market_intel_server",
    "inventory": "export_intel.mcp_servers.inventory_server",
    "analytics": "export_intel.mcp_servers.analytics_server",
    "reports": "export_intel.mcp_servers.report_store_server",
}
