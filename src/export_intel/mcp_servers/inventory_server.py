"""Stok ve üretim MCP sunucusu: stok seviyeleri, stok gün sayısı, yeniden sipariş uyarıları ve
üretim kapasitesi kullanımı."""

import numpy as np
import pandas as pd

from export_intel.mcp_servers._common import (
    ExportMCPServer,
    attach_labels,
    envelope,
    filter_values,
    parse_date,
    past_dates,
    records,
    run_server,
    safe_ratio,
    store,
)

mcp = ExportMCPServer(
    "inventory",
    instructions=(
        "Stok ve üretim verileri: depo bazında eldeki/rezerve/yoldaki stok, satış hızına göre stok gün "
        "sayısı, yeniden sipariş ve emniyet stoğu uyarıları, aylık üretim kapasitesi ve kullanım oranı."
    ),
)


def _latest_snapshot(as_of_date: str | None) -> tuple[pd.DataFrame, pd.Timestamp, list[str]]:
    """Her deponun ``as_of`` tarihindeki son stok görüntüsü.

    Görüntüler tam sayılır: deponun son görüntüsünde yer almayan ürün o depoda stoksuzdur. Ürünün daha eski bir
    görüntüdeki miktarı kullanılsaydı tükenmiş ürünler stokta görünürdü. Aynı gün birden fazla kayıt alınmışsa ürünün
    en son saatteki kaydı geçerlidir; stok iki kez sayılmaz.
    """
    inventory = store().table("inventory")
    as_of = parse_date(as_of_date, end=True) if as_of_date else past_dates(inventory["snapshot_date"]).max()
    if pd.isna(as_of):
        raise ValueError("Stok tablosunda geçerli görüntü tarihi yok.")
    inventory = inventory[inventory["snapshot_date"] < as_of.normalize() + pd.Timedelta(days=1)]
    if inventory.empty:
        return inventory, as_of, []
    dates = inventory["snapshot_date"].dt.normalize()
    if "warehouse" in inventory.columns:
        warehouse = inventory["warehouse"].fillna("").astype(str)
        latest_date = dates.groupby(warehouse).transform("max")
        keys = inventory["product_id"].astype(str) + "\0" + warehouse
    else:
        latest_date = pd.Series(dates.max(), index=inventory.index)
        keys = inventory["product_id"].astype(str)
    latest = inventory[dates == latest_date]
    moments = latest["snapshot_date"]
    latest = latest[moments == moments.groupby(keys.loc[latest.index]).transform("max")].copy()
    reserved = latest["reserved_qty"].fillna(0) if "reserved_qty" in latest.columns else 0
    latest["available_qty"] = latest["on_hand_qty"].fillna(0) - reserved

    notes = []
    dropped = keys.nunique() - keys.loc[latest.index].nunique()
    if dropped:
        notes.append(f"{dropped} ürün-depo kaydı deponun son stok görüntüsünde yok; bu ürünler stoksuz kabul edildi.")
    return latest, as_of, notes


def _product_labels(frame: pd.DataFrame) -> pd.DataFrame:
    return attach_labels(frame, "products", "product_id", ("product_name", "product_category"))


def _daily_demand(as_of: pd.Timestamp, lookback_days: int) -> pd.Series:
    sales = store().sales()
    window = sales[(sales["invoice_date"] > as_of - pd.Timedelta(days=lookback_days)) & (sales["invoice_date"] <= as_of)]
    return window.groupby("product_id")["quantity"].sum() / max(lookback_days, 1)


def _coverage_status(days: float) -> str:
    if pd.isna(days):
        return "Satış yok"
    if days < 15:
        return "Kritik (<15 gün)"
    if days < 30:
        return "Düşük (15-30 gün)"
    if days <= 120:
        return "Normal"
    return "Fazla stok (>120 gün)"


@mcp.tool()
def get_inventory_levels(
    as_of_date: str | None = None,
    product_ids: list[str] | None = None,
    warehouses: list[str] | None = None,
    limit: int = 500,
) -> dict:
    """Belirtilen tarihteki (veya öncesindeki en son) stok anlık görüntüsü: depo bazında eldeki,
    rezerve, kullanılabilir ve yoldaki miktar, yeniden sipariş noktası ve emniyet stoğu."""
    latest, as_of, notes = _latest_snapshot(as_of_date)
    latest = filter_values(latest, "product_id", product_ids)
    latest = filter_values(latest, "warehouse", warehouses)
    latest = _product_labels(latest).sort_values("available_qty", ascending=False)
    return envelope(records(latest, limit), total_rows=len(latest), as_of=as_of, notes=notes)


@mcp.tool()
def get_stock_coverage(
    as_of_date: str | None = None,
    lookback_days: int = 90,
    product_categories: list[str] | None = None,
    limit: int = 300,
) -> dict:
    """Ürün bazında stok gün sayısı: (kullanılabilir + yoldaki stok) / son N günün ortalama günlük satış
    miktarı. Durum sınıfları: Kritik (<15 gün), Düşük (15-30), Normal (30-120), Fazla stok (>120),
    Satış yok. Ayrıca durum bazında özet döner."""
    latest, as_of, notes = _latest_snapshot(as_of_date)
    if latest.empty:
        return envelope({"summary": [], "rows": []}, total_rows=0, as_of=as_of)

    spec: dict[str, tuple[str, str]] = {"available_qty": ("available_qty", "sum"), "on_hand_qty": ("on_hand_qty", "sum")}
    if "in_transit_qty" in latest.columns:
        spec["in_transit_qty"] = ("in_transit_qty", "sum")
    stock = latest.groupby("product_id").agg(**spec)
    demand = _daily_demand(as_of, lookback_days)
    stock["avg_daily_sales_qty"] = demand.reindex(stock.index).fillna(0)
    pipeline = stock["available_qty"] + (stock["in_transit_qty"].fillna(0) if "in_transit_qty" in stock.columns else 0)
    stock["days_of_cover"] = safe_ratio(pipeline, stock["avg_daily_sales_qty"])
    stock["status"] = stock["days_of_cover"].map(_coverage_status)
    stock = _product_labels(stock.reset_index())
    stock = filter_values(stock, "product_category", product_categories)

    if store().has("products"):
        products = store().table("products")
        if "standard_cost_usd" in products.columns:
            costs = products.drop_duplicates("product_id").set_index("product_id")["standard_cost_usd"]
            stock["stock_value_usd"] = stock["on_hand_qty"] * stock["product_id"].map(costs)

    summary = stock.groupby("status").agg(products=("product_id", "nunique")).reset_index()
    stock = stock.sort_values("days_of_cover", na_position="last")
    return envelope(
        {"summary": records(summary, None), "rows": records(stock, limit)},
        total_rows=len(stock),
        notes=notes,
        as_of=as_of,
        lookback_days=lookback_days,
    )


@mcp.tool()
def get_reorder_alerts(as_of_date: str | None = None, lookback_days: int = 90, limit: int = 200) -> dict:
    """Kullanılabilir stoğu yeniden sipariş noktasının veya emniyet stoğunun altına düşen ürün-depo
    kombinasyonlarını, tahmini stok gün sayısıyla birlikte listeler."""
    latest, as_of, notes = _latest_snapshot(as_of_date)
    if latest.empty:
        return envelope([], total_rows=0, as_of=as_of)
    conditions = pd.Series(False, index=latest.index)
    if "reorder_point" in latest.columns:
        conditions |= latest["available_qty"] <= latest["reorder_point"]
    if "safety_stock" in latest.columns:
        conditions |= latest["available_qty"] < latest["safety_stock"]
    alerts = latest[conditions].copy()
    demand = _daily_demand(as_of, lookback_days)
    alerts["avg_daily_sales_qty"] = alerts["product_id"].map(demand).fillna(0)
    alerts["days_of_cover"] = safe_ratio(alerts["available_qty"], alerts["avg_daily_sales_qty"])
    if "safety_stock" in alerts.columns:
        alerts["below_safety_stock"] = alerts["available_qty"] < alerts["safety_stock"]
    alerts = _product_labels(alerts).sort_values("days_of_cover", na_position="last")
    return envelope(records(alerts, limit), total_rows=len(alerts), as_of=as_of, notes=notes)


@mcp.tool()
def get_production_capacity(
    start_period: str | None = None,
    end_period: str | None = None,
    product_ids: list[str] | None = None,
    limit: int = 300,
) -> dict:
    """Aylık üretim kapasitesi, planlanan ve gerçekleşen üretim; planlı ve fiili kapasite kullanım
    oranları (%). Dönemler YYYY-MM biçimindedir. Ürün bazında özet ve dönem detayı döner."""
    capacity = store().table("production_capacity")
    if start_period:
        capacity = capacity[capacity["period"] >= str(parse_date(start_period).to_period("M"))]
    if end_period:
        capacity = capacity[capacity["period"] <= str(parse_date(end_period, end=True).to_period("M"))]
    capacity = filter_values(capacity, "product_id", product_ids).copy()
    if capacity.empty:
        return envelope({"by_product": [], "detail": []}, total_rows=0)

    for column in ("planned_units", "actual_units"):
        if column not in capacity.columns:
            capacity[column] = np.nan
    capacity["planned_utilization_pct"] = safe_ratio(capacity["planned_units"], capacity["capacity_units"]) * 100
    capacity["actual_utilization_pct"] = safe_ratio(capacity["actual_units"], capacity["capacity_units"]) * 100

    by_product = (
        capacity.groupby("product_id")
        .agg(
            capacity_units=("capacity_units", "sum"),
            planned_units=("planned_units", "sum"),
            actual_units=("actual_units", "sum"),
            peak_planned_utilization_pct=("planned_utilization_pct", "max"),
        )
        .reset_index()
    )
    by_product["planned_utilization_pct"] = safe_ratio(by_product["planned_units"], by_product["capacity_units"]) * 100
    by_product["actual_utilization_pct"] = safe_ratio(by_product["actual_units"], by_product["capacity_units"]) * 100
    by_product["spare_capacity_units"] = by_product["capacity_units"] - by_product["planned_units"]
    by_product = _product_labels(by_product).sort_values("planned_utilization_pct", ascending=False)
    detail = capacity.sort_values(["product_id", "period"])
    return envelope(
        {"by_product": records(by_product, limit), "detail": records(detail, limit)}, total_rows=len(detail)
    )


def main() -> None:
    run_server(mcp)


if __name__ == "__main__":
    main()
