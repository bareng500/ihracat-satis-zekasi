"""Lojistik MCP sunucusu: sevkiyatlar, navlun maliyetleri, hat performansı ve teslim şekilleri."""

import numpy as np
import pandas as pd
from mcp.server.mcpserver import MCPServer

from export_intel.data.metrics import LOGISTICS_COST_COLUMNS
from export_intel.mcp_servers._common import (
    envelope,
    filter_dates,
    filter_values,
    records,
    resolve_dimensions,
    run_server,
    safe_ratio,
    sort_frame,
    store,
)

mcp = MCPServer(
    "logistics",
    instructions=(
        "Sevkiyat ve lojistik verileri: navlun, sigorta, gümrük ve diğer lojistik maliyetleri; kg ve "
        "konteyner başına maliyet; liman/hat bazında transit süresi ve zamanında teslim oranı; "
        "teslim şekli (Incoterms) analizi. Tutarlar USD cinsindendir."
    ),
)

LOGISTICS_DIMENSIONS = {
    "destination_country": "destination_country",
    "country": "destination_country",
    "transport_mode": "transport_mode",
    "carrier": "carrier",
    "incoterm": "incoterm",
    "origin_port": "origin_port",
    "destination_port": "destination_port",
}

#: Ana taşıma bedelinin satıcıya ait olduğu teslim şekilleri (Incoterms 2020).
SELLER_PAYS_MAIN_CARRIAGE = {"CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP"}


def _shipments(
    start_date: str | None,
    end_date: str | None,
    countries: list[str] | None = None,
    transport_modes: list[str] | None = None,
    carriers: list[str] | None = None,
) -> pd.DataFrame:
    data_store = store()
    shipments = data_store.table("shipments")
    cost_columns = [column for column in LOGISTICS_COST_COLUMNS if column in shipments.columns]
    shipments["logistics_cost_usd"] = shipments[cost_columns].fillna(0).sum(axis=1)

    # Fatura cirosunu, aynı faturaya ait sevkiyatlara eşit olarak dağıt.
    if data_store.has("sales"):
        invoice_revenue = data_store.sales().groupby("invoice_id")["net_amount_usd"].sum()
        shipments_per_invoice = shipments.groupby("invoice_id")["shipment_id"].transform("count")
        shipments["revenue_usd"] = shipments["invoice_id"].map(invoice_revenue).fillna(0) / shipments_per_invoice

    shipments = filter_dates(shipments, "ship_date", start_date, end_date)
    shipments = filter_values(shipments, "destination_country", countries)
    shipments = filter_values(shipments, "transport_mode", transport_modes)
    shipments = filter_values(shipments, "carrier", carriers).copy()

    if "delivery_date" in shipments.columns:
        shipments["transit_days"] = (shipments["delivery_date"] - shipments["ship_date"]).dt.days
    if {"delivery_date", "planned_delivery_date"} <= set(shipments.columns):
        delivered = shipments["delivery_date"].notna() & shipments["planned_delivery_date"].notna()
        on_time = (shipments["delivery_date"] <= shipments["planned_delivery_date"]).astype(float)
        shipments["on_time"] = np.where(delivered, on_time, np.nan)
        delay = (shipments["delivery_date"] - shipments["planned_delivery_date"]).dt.days.clip(lower=0)
        shipments["delay_days"] = np.where(delivered, delay, np.nan)
    return shipments


def _aggregate(shipments: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    spec: dict[str, tuple[str, str]] = {
        "shipments": ("shipment_id", "nunique"),
        "logistics_cost_usd": ("logistics_cost_usd", "sum"),
        "freight_cost_usd": ("freight_cost_usd", "sum"),
    }
    optional = {
        "weight_kg": ("weight_kg", "sum"),
        "container_count": ("container_count", "sum"),
        "revenue_usd": ("revenue_usd", "sum"),
        "avg_transit_days": ("transit_days", "mean"),
        "on_time_rate": ("on_time", "mean"),
        "avg_delay_days": ("delay_days", "mean"),
    }
    for name, (column, func) in optional.items():
        if column in shipments.columns:
            spec[name] = (column, func)

    if columns:
        table = shipments.groupby(columns, dropna=False).agg(**spec).reset_index()
    else:
        table = shipments.assign(_scope="Toplam").groupby("_scope").agg(**spec).reset_index(drop=True)

    table["avg_cost_per_shipment_usd"] = safe_ratio(table["logistics_cost_usd"], table["shipments"])
    if "weight_kg" in table.columns:
        table["cost_per_kg_usd"] = safe_ratio(table["logistics_cost_usd"], table["weight_kg"])
    if "container_count" in table.columns:
        table["cost_per_container_usd"] = safe_ratio(table["logistics_cost_usd"], table["container_count"])
    if "revenue_usd" in table.columns:
        table["logistics_cost_pct_of_revenue"] = safe_ratio(table["logistics_cost_usd"], table["revenue_usd"]) * 100
    if "on_time_rate" in table.columns:
        table["on_time_rate_pct"] = table.pop("on_time_rate") * 100
    return table


@mcp.tool()
def get_shipments(
    start_date: str | None = None,
    end_date: str | None = None,
    countries: list[str] | None = None,
    transport_modes: list[str] | None = None,
    carriers: list[str] | None = None,
    limit: int = 200,
) -> dict:
    """Sevkiyat kayıtlarını (en yeni önce) maliyet kırılımı, transit süresi ve zamanında teslim
    bilgisiyle döndürür."""
    shipments = _shipments(start_date, end_date, countries, transport_modes, carriers)
    shipments = shipments.sort_values("ship_date", ascending=False)
    return envelope(records(shipments, limit), total_rows=len(shipments))


@mcp.tool()
def get_freight_cost_summary(
    start_date: str | None = None,
    end_date: str | None = None,
    group_by: list[str] | None = None,
    countries: list[str] | None = None,
    transport_modes: list[str] | None = None,
    sort_by: str = "logistics_cost_usd",
    limit: int = 100,
) -> dict:
    """Lojistik maliyet özeti: sevkiyat sayısı, toplam lojistik/navlun maliyeti, kg ve konteyner
    başına maliyet, ciroya oranı (%), ortalama transit süresi ve zamanında teslim oranı.

    group_by seçenekleri: destination_country, transport_mode, carrier, incoterm, origin_port,
    destination_port, month, quarter, year. Varsayılan ["destination_country"]."""
    shipments = _shipments(start_date, end_date, countries, transport_modes)
    shipments, columns = resolve_dimensions(
        shipments, group_by or ["destination_country"], "ship_date", allowed=LOGISTICS_DIMENSIONS
    )
    table = sort_frame(_aggregate(shipments, columns), sort_by)
    totals = records(_aggregate(shipments, []), 1)
    return envelope(
        {"totals": totals[0] if totals else {}, "rows": records(table, limit)},
        total_rows=len(table),
        group_by=columns,
    )


@mcp.tool()
def get_lane_performance(
    start_date: str | None = None,
    end_date: str | None = None,
    by_carrier: bool = False,
    min_shipments: int = 1,
    limit: int = 100,
) -> dict:
    """Hat (çıkış limanı → varış limanı, taşıma modu) bazında performans: sevkiyat sayısı, ortalama
    transit süresi, zamanında teslim oranı, ortalama gecikme, sevkiyat ve kg başına maliyet.
    by_carrier=true ile taşıyıcı kırılımı eklenir."""
    shipments = _shipments(start_date, end_date)
    columns = [c for c in ("origin_port", "destination_port", "transport_mode") if c in shipments.columns]
    if by_carrier and "carrier" in shipments.columns:
        columns.append("carrier")
    table = _aggregate(shipments, columns)
    table = table[table["shipments"] >= min_shipments].sort_values("shipments", ascending=False)
    return envelope(records(table, limit), total_rows=len(table), group_by=columns)


@mcp.tool()
def get_incoterm_analysis(start_date: str | None = None, end_date: str | None = None) -> dict:
    """Teslim şekli (Incoterms) analizi: her teslim şekli için sevkiyat sayısı, ciro, şirketin
    üstlendiği lojistik maliyeti ve ciroya oranı; ana taşıma bedelinin satıcıya ait olup olmadığı."""
    shipments = _shipments(start_date, end_date)
    if "incoterm" not in shipments.columns:
        raise ValueError("Sevkiyat tablosunda 'incoterm' sütunu bulunmuyor.")
    shipments = shipments.assign(incoterm=shipments["incoterm"].astype(str).str.upper())
    table = _aggregate(shipments, ["incoterm"])
    table["seller_pays_main_carriage"] = table["incoterm"].isin(SELLER_PAYS_MAIN_CARRIAGE)
    if "revenue_usd" in table.columns:
        total_revenue = table["revenue_usd"].sum()
        table["revenue_share_pct"] = table["revenue_usd"] / total_revenue * 100 if total_revenue else None
    table = table.sort_values("logistics_cost_usd", ascending=False)
    return envelope(records(table, None), total_rows=len(table))


def main() -> None:
    run_server(mcp)


if __name__ == "__main__":
    main()
