"""Satış, maliyet ve marj hesaplamaları (birden fazla MCP sunucusu tarafından kullanılır)."""

from __future__ import annotations

from collections.abc import Iterable

import numpy as np
import pandas as pd

from export_intel.data.filters import apply_sales_filters
from export_intel.data.store import DataStore

LOGISTICS_COST_COLUMNS = ("freight_cost_usd", "insurance_cost_usd", "customs_cost_usd", "other_cost_usd")

#: Alacak yaşlandırma dilimleri (vadeyi aşan gün sayısına göre).
AGING_BUCKETS = ["Vadesi gelmemiş", "1-30", "31-60", "61-90", "90+"]


def safe_ratio(numerator: pd.Series | float, denominator: pd.Series | float) -> pd.Series | float:
    """Sıfıra bölmede NaN döndüren bölme."""
    if isinstance(denominator, pd.Series):
        return numerator / denominator.replace(0, np.nan)
    if denominator in (0, None) or (isinstance(denominator, float) and np.isnan(denominator)):
        return np.nan
    return numerator / denominator


def pct_change(current: float, previous: float) -> float | None:
    if previous in (0, None) or pd.isna(previous) or pd.isna(current):
        return None
    return float((current - previous) / abs(previous) * 100)


def summarize_sales(frame: pd.DataFrame, group_columns: list[str]) -> pd.DataFrame:
    """Ciro, miktar, fatura/müşteri sayısı, ortalama fiyat ve pay hesaplar."""
    spec: dict[str, tuple[str, str]] = {
        "revenue_usd": ("net_amount_usd", "sum"),
        "quantity": ("quantity", "sum"),
        "invoice_count": ("invoice_id", "nunique"),
        "customer_count": ("customer_id", "nunique"),
    }
    if "discount_usd" in frame.columns:
        spec["discount_usd"] = ("discount_usd", "sum")

    if group_columns:
        summary = frame.groupby(group_columns, dropna=False).agg(**spec).reset_index()
    else:
        summary = frame.assign(_scope="Toplam").groupby("_scope").agg(**spec).reset_index(drop=True)

    summary["avg_unit_price_usd"] = safe_ratio(summary["revenue_usd"], summary["quantity"])
    total = summary["revenue_usd"].sum()
    summary["revenue_share_pct"] = summary["revenue_usd"] / total * 100 if total else np.nan
    if "discount_usd" in summary.columns:
        gross = summary["revenue_usd"] + summary["discount_usd"]
        summary["discount_rate_pct"] = safe_ratio(summary["discount_usd"], gross) * 100
    return summary


def open_receivables(receivables: pd.DataFrame, as_of: pd.Timestamp) -> pd.DataFrame:
    """``as_of`` tarihinde açık (tamamen tahsil edilmemiş) faturalar.

    ``as_of`` tarihinden sonra yapılan tahsilatlar yok sayılır; böylece geçmiş bir tarih için de doğru bakiye
    bulunur. Dönen çerçeveye ``open_usd``, ``days_overdue`` ve ``aging_bucket`` sütunları eklenir.
    """
    receivables = receivables[receivables["invoice_date"] <= as_of].copy()
    paid = receivables["paid_amount_usd"].fillna(0) if "paid_amount_usd" in receivables.columns else 0.0
    if "paid_date" in receivables.columns and isinstance(paid, pd.Series):
        paid = paid.where(receivables["paid_date"].notna() & (receivables["paid_date"] <= as_of), 0.0)
    receivables["open_usd"] = (receivables["amount_usd"] - paid).clip(lower=0)
    receivables = receivables[receivables["open_usd"] > 0.01].copy()
    receivables["days_overdue"] = (as_of - receivables["due_date"]).dt.days
    receivables["aging_bucket"] = pd.cut(
        receivables["days_overdue"],
        bins=[-np.inf, 0, 30, 60, 90, np.inf],
        labels=AGING_BUCKETS,
    ).astype(str)
    return receivables


def payment_delays(receivables: pd.DataFrame, as_of: pd.Timestamp, history_months: int = 12) -> pd.Series:
    """Müşteri bazında tutar ağırlıklı ortalama ödeme gecikmesi (gün; erken ödeme negatif).

    Yalnızca ``as_of`` tarihine kadar ve son ``history_months`` ay içinde tahsil edilen faturalar kullanılır.
    Tahsilat geçmişi olmayan müşteriler sonuçta yer almaz.
    """
    if "paid_date" not in receivables.columns:
        return pd.Series(dtype=float)
    window_start = as_of - pd.DateOffset(months=history_months)
    paid = receivables[
        receivables["paid_date"].notna() & (receivables["paid_date"] <= as_of) & (receivables["paid_date"] > window_start)
    ]
    paid = paid.assign(_delay=(paid["paid_date"] - paid["due_date"]).dt.days).dropna(subset=["_delay", "amount_usd"])
    if paid.empty:
        return pd.Series(dtype=float)
    weights = paid["amount_usd"].clip(lower=0)
    weighted = (paid["_delay"] * weights).groupby(paid["customer_id"]).sum()
    return (weighted / weights.groupby(paid["customer_id"]).sum().replace(0, np.nan)).dropna()


def logistics_cost_by_invoice(store: DataStore) -> pd.Series:
    """Fatura başına toplam lojistik maliyeti (navlun + sigorta + gümrük + diğer)."""
    if not store.has("shipments"):
        return pd.Series(dtype=float)
    shipments = store.table("shipments")
    cost_columns = [column for column in LOGISTICS_COST_COLUMNS if column in shipments.columns]
    shipments["logistics_cost_usd"] = shipments[cost_columns].fillna(0).sum(axis=1) if cost_columns else 0.0
    return shipments.groupby("invoice_id")["logistics_cost_usd"].sum()


def sales_with_costs(
    store: DataStore,
    start_date: str | None = None,
    end_date: str | None = None,
    countries: Iterable[str] | str | None = None,
    product_categories: Iterable[str] | str | None = None,
    product_ids: Iterable[str] | str | None = None,
    customer_ids: Iterable[str] | str | None = None,
    include_logistics: bool = True,
) -> pd.DataFrame:
    """Satış satırlarına birim maliyet, SMM (COGS) ve dağıtılmış lojistik maliyeti ekler.

    - Birim maliyet: ``product_costs`` tablosundaki ilgili ayın maliyeti; yoksa
      ürün kartındaki ``standard_cost_usd``.
    - Lojistik maliyeti: faturanın toplam lojistik maliyeti, fatura satırlarına
      net tutar oranında dağıtılır (filtrelemeden önce, tüm fatura üzerinden).
    """
    frame = store.sales()
    frame["period_month"] = frame["invoice_date"].dt.to_period("M").astype(str)

    if include_logistics:
        per_invoice = logistics_cost_by_invoice(store)
        invoice_revenue = frame.groupby("invoice_id")["net_amount_usd"].transform("sum")
        share = safe_ratio(frame["net_amount_usd"], invoice_revenue).fillna(0)
        frame["logistics_cost_usd"] = frame["invoice_id"].map(per_invoice).fillna(0) * share

    frame = apply_sales_filters(
        frame, start_date, end_date, countries, product_categories, product_ids, customer_ids
    ).copy()

    if store.has("product_costs"):
        costs = store.table("product_costs")[["product_id", "period", "unit_cost_usd"]]
        costs = costs.drop_duplicates(["product_id", "period"]).rename(columns={"period": "period_month"})
        frame = frame.merge(costs, on=["product_id", "period_month"], how="left")
    else:
        frame["unit_cost_usd"] = np.nan

    if "standard_cost_usd" in frame.columns:
        frame["unit_cost_usd"] = frame["unit_cost_usd"].fillna(frame["standard_cost_usd"])
    frame["cost_source_missing"] = frame["unit_cost_usd"].isna()
    frame["cogs_usd"] = frame["quantity"] * frame["unit_cost_usd"].fillna(0)
    return frame


def margin_table(frame: pd.DataFrame, group_columns: list[str]) -> pd.DataFrame:
    """Gruplara göre ciro, SMM, brüt kâr ve katkı payı tablosu."""
    spec: dict[str, tuple[str, str]] = {
        "revenue_usd": ("net_amount_usd", "sum"),
        "quantity": ("quantity", "sum"),
        "cogs_usd": ("cogs_usd", "sum"),
        "lines_without_cost": ("cost_source_missing", "sum"),
    }
    has_logistics = "logistics_cost_usd" in frame.columns
    if has_logistics:
        spec["logistics_cost_usd"] = ("logistics_cost_usd", "sum")
    if "discount_usd" in frame.columns:
        spec["discount_usd"] = ("discount_usd", "sum")

    if group_columns:
        table = frame.groupby(group_columns, dropna=False).agg(**spec).reset_index()
    else:
        table = frame.assign(_scope="Toplam").groupby("_scope").agg(**spec).reset_index(drop=True)

    table["gross_margin_usd"] = table["revenue_usd"] - table["cogs_usd"]
    table["gross_margin_pct"] = safe_ratio(table["gross_margin_usd"], table["revenue_usd"]) * 100
    if has_logistics:
        table["contribution_margin_usd"] = table["gross_margin_usd"] - table["logistics_cost_usd"]
        table["contribution_margin_pct"] = safe_ratio(table["contribution_margin_usd"], table["revenue_usd"]) * 100
        table["logistics_cost_pct"] = safe_ratio(table["logistics_cost_usd"], table["revenue_usd"]) * 100
    table["avg_unit_price_usd"] = safe_ratio(table["revenue_usd"], table["quantity"])
    table["avg_unit_cost_usd"] = safe_ratio(table["cogs_usd"], table["quantity"])
    total = table["revenue_usd"].sum()
    table["revenue_share_pct"] = table["revenue_usd"] / total * 100 if total else np.nan
    return table
