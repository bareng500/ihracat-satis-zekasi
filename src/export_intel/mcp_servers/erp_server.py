"""ERP MCP sunucusu: fatura satırları, ürün kataloğu ve satış zaman serileri."""

from typing import Literal

import pandas as pd

from export_intel.mcp_servers._common import (
    ExportMCPServer,
    PERIOD_FREQUENCIES,
    add_period,
    apply_sales_filters,
    complete_periods,
    envelope,
    filter_values,
    parse_date,
    past_dates,
    pct_change,
    records,
    resolve_dimensions,
    run_server,
    safe_ratio,
    sort_frame,
    store,
    summarize_sales,
)

mcp = ExportMCPServer(
    "erp",
    instructions=(
        "Şirketin ERP sistemindeki ihracat satış faturası satırlarına, ürün kataloğuna ve satış "
        "zaman serilerine erişim sağlar. Tutarlar USD cinsindendir; tarihler YYYY-MM-DD biçimindedir."
    ),
)


def _sales(
    start_date: str | None,
    end_date: str | None,
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
    product_ids: list[str] | None = None,
    customer_ids: list[str] | None = None,
) -> pd.DataFrame:
    return apply_sales_filters(
        store().sales(), start_date, end_date, countries, product_categories, product_ids, customer_ids
    )


@mcp.tool()
def get_data_coverage() -> dict:
    """Satış verisinin kapsamını döndürür: tarih aralığı, satır sayısı, ülke/ürün/müşteri sayıları
    ve veri dizininde bulunan tablolar. Analize başlamadan önce veri kapsamını doğrulamak için kullanın."""
    data_store = store()
    sales = data_store.sales()
    coverage = {
        "first_invoice_date": sales["invoice_date"].min(),
        "last_invoice_date": sales["invoice_date"].max(),
        "line_count": len(sales),
        "invoice_count": sales["invoice_id"].nunique(),
        "country_count": sales["country"].nunique(),
        "product_count": sales["product_id"].nunique(),
        "customer_count": sales["customer_id"].nunique(),
        "total_revenue_usd": sales["net_amount_usd"].sum(),
        "countries": sorted(sales["country"].dropna().astype(str).unique().tolist()),
        "product_categories": sorted(sales["product_category"].dropna().astype(str).unique().tolist()),
        "available_tables": data_store.available_tables(),
    }
    return envelope(coverage, source="sales")


@mcp.tool()
def get_sales_summary(
    start_date: str | None = None,
    end_date: str | None = None,
    group_by: list[str] | None = None,
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
    product_ids: list[str] | None = None,
    customer_ids: list[str] | None = None,
    sort_by: str = "revenue_usd",
    limit: int = 100,
) -> dict:
    """Satışları seçilen boyutlara göre özetler: ciro (USD), miktar, fatura ve müşteri sayısı,
    iskonto, ortalama birim fiyat ve ciro payı.

    group_by seçenekleri: country, region, product_id, product_name, product_category, customer_id,
    customer_name, segment, channel, sales_rep, incoterm, currency, day, week, month, quarter, year.
    Örnek: ["product_category", "quarter"]. Boş bırakılırsa toplam döner.
    """
    frame = _sales(start_date, end_date, countries, product_categories, product_ids, customer_ids)
    frame, columns = resolve_dimensions(frame, group_by, "invoice_date")
    summary = sort_frame(summarize_sales(frame, columns), sort_by)
    return envelope(
        records(summary, limit),
        total_rows=len(summary),
        period=f"{start_date or 'başlangıç'} → {end_date or 'son'}",
        group_by=columns,
    )


@mcp.tool()
def get_sales_timeseries(
    frequency: Literal["day", "week", "month", "quarter", "year"] = "month",
    metric: Literal["revenue_usd", "quantity", "invoice_count", "customer_count"] = "revenue_usd",
    start_date: str | None = None,
    end_date: str | None = None,
    split_by: str | None = None,
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
    product_ids: list[str] | None = None,
    customer_ids: list[str] | None = None,
    limit: int = 500,
) -> dict:
    """Seçilen metriğin dönemsel zaman serisini döndürür. split_by ile (ör. country,
    product_category) her dönem ayrıca kırılabilir. Ay ve daha uzun dönemlerde, istenen aralığın satış verisi
    olan bölümündeki boş dönemler 0 ile doldurulur; son dönem tamamlanmamışsa notlarda belirtilir."""
    frame = _sales(start_date, end_date, countries, product_categories, product_ids, customer_ids)
    frame = frame[frame["invoice_date"].notna()]
    frame = add_period(frame, "invoice_date", frequency)
    frame, split_columns = resolve_dimensions(frame, [split_by] if split_by else None, "invoice_date")
    summary = summarize_sales(frame, ["period", *split_columns])[["period", *split_columns, metric]]

    if frame.empty:
        return envelope([], total_rows=0, metric=metric, frequency=frequency)

    code = PERIOD_FREQUENCIES[frequency]
    notes: list[str] = []
    if frequency in {"month", "quarter", "year"}:
        # Aralık tüm satışların kapsamına göre belirlenir; aksi halde satışı kesilen bir ülkenin serisi son
        # satışında biter ve sıfıra düştüğü görülmez.
        dates = past_dates(store().sales()["invoice_date"])
        first, last = frame["invoice_date"].min(), dates.max()
        if start_date:
            first = max(parse_date(start_date), dates.min())
        if end_date:
            last = min(parse_date(end_date, end=True), last)
        if first > last:
            return envelope([], total_rows=0, metric=metric, frequency=frequency)
        full_index = pd.period_range(first.to_period(code), last.to_period(code), freq=code).astype(str)
        if partial := complete_periods(dates, code, None, end_date).partial:
            notes.append(f"Son dönem ({partial}) tamamlanmadı; önceki dönemlerle doğrudan karşılaştırmayın.")
        if split_columns:
            pivot = summary.pivot_table(index="period", columns=split_columns, values=metric, aggfunc="sum")
            pivot = pivot.reindex(full_index, fill_value=0).fillna(0)
            pivot.index.name = "period"
            summary = pivot.stack(list(range(pivot.columns.nlevels))).rename(metric).reset_index()
        else:
            summary = summary.set_index("period").reindex(full_index, fill_value=0).rename_axis("period").reset_index()

    summary = summary.sort_values(["period", *split_columns])
    return envelope(records(summary, limit), total_rows=len(summary), metric=metric, frequency=frequency, notes=notes)


@mcp.tool()
def compare_periods(
    current_start: str,
    current_end: str,
    previous_start: str,
    previous_end: str,
    group_by: list[str] | None = None,
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
    limit: int = 100,
) -> dict:
    """İki dönemi karşılaştırır (ör. bu çeyrek vs geçen yılın aynı çeyreği). Her grup için ciro,
    miktar ve ortalama fiyattaki mutlak ve yüzde değişimi ile fiyat/hacim etkisi ayrıştırmasını verir.

    Fiyat etkisi = (fiyat_cari - fiyat_önceki) × miktar_cari; hacim etkisi = (miktar_cari - miktar_önceki)
    × fiyat_önceki. Bu ayrıştırma aynı birimdeki ürünler için anlamlıdır (product_id kırılımı önerilir)."""
    current = _sales(current_start, current_end, countries, product_categories)
    previous = _sales(previous_start, previous_end, countries, product_categories)
    current, columns = resolve_dimensions(current, group_by, "invoice_date")
    previous, _ = resolve_dimensions(previous, group_by, "invoice_date")

    metrics = ["revenue_usd", "quantity", "avg_unit_price_usd", "invoice_count", "customer_count"]
    cur = summarize_sales(current, columns)[[*columns, *metrics]]
    prev = summarize_sales(previous, columns)[[*columns, *metrics]]

    if columns:
        merged = cur.merge(prev, on=columns, how="outer", suffixes=("_current", "_previous"))
    else:
        merged = pd.concat([cur.add_suffix("_current"), prev.add_suffix("_previous")], axis=1)
    merged = merged.fillna({f"{m}_{s}": 0 for m in ("revenue_usd", "quantity") for s in ("current", "previous")})

    merged["revenue_change_usd"] = merged["revenue_usd_current"] - merged["revenue_usd_previous"]
    merged["revenue_change_pct"] = safe_ratio(merged["revenue_change_usd"], merged["revenue_usd_previous"].abs()) * 100
    merged["quantity_change_pct"] = (
        safe_ratio(merged["quantity_current"] - merged["quantity_previous"], merged["quantity_previous"].abs()) * 100
    )
    merged["price_effect_usd"] = (
        merged["avg_unit_price_usd_current"] - merged["avg_unit_price_usd_previous"]
    ) * merged["quantity_current"]
    merged["volume_effect_usd"] = (merged["quantity_current"] - merged["quantity_previous"]) * merged[
        "avg_unit_price_usd_previous"
    ]
    merged = merged.sort_values("revenue_change_usd", key=lambda s: s.abs(), ascending=False)

    totals = {
        "revenue_current_usd": cur["revenue_usd"].sum(),
        "revenue_previous_usd": prev["revenue_usd"].sum(),
        "revenue_change_pct": pct_change(cur["revenue_usd"].sum(), prev["revenue_usd"].sum()),
        "quantity_change_pct": pct_change(cur["quantity"].sum(), prev["quantity"].sum()),
    }
    return envelope(
        {"totals": totals, "rows": records(merged, limit)},
        total_rows=len(merged),
        current=f"{current_start} → {current_end}",
        previous=f"{previous_start} → {previous_end}",
        group_by=columns,
    )


@mcp.tool()
def get_top_entities(
    entity: Literal["product", "customer", "country", "product_category", "sales_rep", "channel"] = "product",
    start_date: str | None = None,
    end_date: str | None = None,
    metric: Literal["revenue_usd", "quantity", "invoice_count"] = "revenue_usd",
    n: int = 10,
    bottom: bool = False,
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
) -> dict:
    """Seçilen metriğe göre en yüksek (veya bottom=true ile en düşük) N ürün / müşteri / ülke /
    kategori / temsilci / kanalı listeler."""
    dimension_map = {
        "product": ["product_id", "product_name"],
        "customer": ["customer_id", "customer_name"],
        "country": ["country"],
        "product_category": ["product_category"],
        "sales_rep": ["sales_rep"],
        "channel": ["channel"],
    }
    frame = _sales(start_date, end_date, countries, product_categories)
    columns = [column for column in dimension_map[entity] if column in frame.columns]
    if not columns:
        raise ValueError(f"'{entity}' için veri sütunu bulunamadı.")
    summary = summarize_sales(frame, columns).sort_values(metric, ascending=bottom)
    return envelope(records(summary, n), total_rows=len(summary), entity=entity, metric=metric, bottom=bottom)


@mcp.tool()
def get_sales_transactions(
    start_date: str | None = None,
    end_date: str | None = None,
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
    product_ids: list[str] | None = None,
    customer_ids: list[str] | None = None,
    min_amount_usd: float | None = None,
    limit: int = 200,
) -> dict:
    """Fatura satırı düzeyinde ham satış kayıtlarını döndürür (en yeni önce). Büyük sorgularda
    önce get_sales_summary kullanın; bu araç ayrıntı incelemesi içindir."""
    frame = _sales(start_date, end_date, countries, product_categories, product_ids, customer_ids)
    if min_amount_usd is not None:
        frame = frame[frame["net_amount_usd"] >= min_amount_usd]
    frame = frame.sort_values("invoice_date", ascending=False)
    return envelope(records(frame, limit), total_rows=len(frame))


@mcp.tool()
def get_product_catalog(
    product_categories: list[str] | None = None,
    status: str | None = None,
    limit: int = 500,
) -> dict:
    """Ürün kataloğunu döndürür: ürün adı, kategori, GTİP (HS) kodu, birim ağırlık, liste fiyatı,
    standart maliyet."""
    products = store().table("products")
    products = filter_values(products, "product_category", product_categories)
    if status and "status" in products.columns:
        products = filter_values(products, "status", [status])
    return envelope(records(products, limit), total_rows=len(products))


@mcp.tool()
def get_price_volume_history(
    product_ids: list[str] | None = None,
    product_categories: list[str] | None = None,
    countries: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    frequency: Literal["month", "quarter"] = "month",
    by_country: bool = False,
    limit: int = 1000,
) -> dict:
    """Ürün bazında dönemsel ortalama birim fiyat (USD), satış miktarı ve ciro geçmişini verir.
    Fiyat esnekliği ve fiyat gerçekleşmesi analizleri için kullanılır."""
    frame = _sales(start_date, end_date, countries, product_categories, product_ids)
    frame = add_period(frame, "invoice_date", frequency)
    keys = ["product_id", "period"] + (["country"] if by_country else [])
    history = (
        frame.groupby(keys, dropna=False)
        .agg(revenue_usd=("net_amount_usd", "sum"), quantity=("quantity", "sum"))
        .reset_index()
    )
    history["avg_unit_price_usd"] = safe_ratio(history["revenue_usd"], history["quantity"])
    if "list_price_usd" in frame.columns:
        list_prices = frame.groupby("product_id")["list_price_usd"].first()
        history["list_price_usd"] = history["product_id"].map(list_prices)
        history["price_realization_pct"] = safe_ratio(history["avg_unit_price_usd"], history["list_price_usd"]) * 100
    history = history.sort_values(keys)
    return envelope(records(history, limit), total_rows=len(history), frequency=frequency)


def main() -> None:
    run_server(mcp)


if __name__ == "__main__":
    main()
