"""Pazar istihbaratı MCP sunucusu: rakip fiyatları, fiyat konumu, pazar büyüklüğü, pazar payı ve
pazar cazibesi skoru."""

from typing import Literal

import numpy as np
import pandas as pd

from export_intel.mcp_servers._common import (
    ExportMCPServer,
    add_period,
    apply_sales_filters,
    envelope,
    filter_dates,
    filter_values,
    match_keys,
    past_dates,
    records,
    run_server,
    safe_ratio,
    store,
)

mcp = ExportMCPServer(
    "market",
    instructions=(
        "Pazar ve rakip verileri: rakip fiyat gözlemleri, şirketin fiyat konumu (fiyat endeksi), ülke × "
        "kategori pazar büyüklüğü ve büyüme oranları, tahmini pazar payı ve pazar cazibesi skoru."
    ),
)


#: Yıl başında/sonunda satış olmamasının veri eksikliği sayılmadığı gün sayısı.
YEAR_EDGE_DAYS = 15


def _keys(frame: pd.DataFrame) -> pd.DataFrame:
    return frame.assign(
        country_key=match_keys(frame["country"]),
        category_key=match_keys(frame["product_category"]),
    )


def _analysis_year(market: pd.DataFrame, year: int | None) -> tuple[int, list[str]]:
    """Analiz yılı ve satış verisinin o yılı tam kapsamadığına dair not.

    Yıl verilmezse pazar verisi ile satış verisinin ikisinde de bulunan son yıl seçilir: henüz satışı olmayan bir
    tahmin yılı seçilseydi pazar payı her yerde 0 görünürdü.
    """
    dates = past_dates(store().sales()["invoice_date"])
    if year is None:
        years = sorted({int(value) for value in market["year"].dropna()})
        if not years:
            raise ValueError("Pazar verisinde geçerli yıl yok.")
        with_sales = set(dates.dt.year)
        year = next((value for value in reversed(years) if value in with_sales), years[-1])
    year = int(year)
    start, end = pd.Timestamp(year, 1, 1), pd.Timestamp(year, 12, 31)
    notes: list[str] = []
    if dates.empty or dates.max() < start or dates.min() >= end + pd.Timedelta(days=1):
        notes.append(f"{year} yılına ait satış verisi yok; pazar payı 0 görünür.")
    else:
        covered_from, covered_to = max(dates.min().normalize(), start), min(dates.max().normalize(), end)
        if (covered_from - start).days > YEAR_EDGE_DAYS or (end - covered_to).days > YEAR_EDGE_DAYS:
            notes.append(
                f"Satış verisi {year} yılının yalnızca {covered_from.date()} → {covered_to.date()} bölümünü kapsıyor; "
                "pazar büyüklüğü tam yıl olduğu için pazar payları olduğundan düşük görünür."
            )
    return year, notes


def _our_revenue_by_year(year: int, countries: list[str] | None, product_categories: list[str] | None) -> pd.DataFrame:
    sales = apply_sales_filters(
        store().sales(), f"{year}-01-01", f"{year}-12-31", countries, product_categories
    )
    sales = _keys(sales)
    return (
        sales.groupby(["country_key", "category_key"])
        .agg(our_revenue_usd=("net_amount_usd", "sum"))
        .reset_index()
    )


@mcp.tool()
def get_competitor_prices(
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
    competitors: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    frequency: Literal["month", "quarter", "year"] = "quarter",
    limit: int = 300,
) -> dict:
    """Rakip fiyat gözlemlerini rakip × ülke × kategori × dönem bazında özetler: ortalama, en düşük ve
    en yüksek fiyat (USD), gözlem sayısı."""
    prices = store().table("competitor_prices")
    prices = filter_values(prices, "country", countries)
    prices = filter_values(prices, "product_category", product_categories)
    prices = filter_values(prices, "competitor", competitors)
    prices = filter_dates(prices, "date", start_date, end_date)
    prices = add_period(prices, "date", frequency)
    summary = (
        prices.groupby(["competitor", "country", "product_category", "period"])
        .agg(
            avg_price_usd=("price_usd", "mean"),
            min_price_usd=("price_usd", "min"),
            max_price_usd=("price_usd", "max"),
            observations=("price_usd", "size"),
        )
        .reset_index()
        .sort_values(["country", "product_category", "period", "competitor"])
    )
    return envelope(records(summary, limit), total_rows=len(summary), frequency=frequency)


@mcp.tool()
def compare_price_position(
    start_date: str | None = None,
    end_date: str | None = None,
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
    limit: int = 200,
) -> dict:
    """Şirketin ülke × kategori bazında ortalama birim satış fiyatını rakiplerin ortalama fiyatıyla
    karşılaştırır. Fiyat endeksi = bizim fiyat / rakip ortalaması × 100 (100'ün üstü: rakiplerden
    pahalı). Ürün birimlerinin kategori içinde karşılaştırılabilir olduğu varsayılır."""
    sales = _keys(apply_sales_filters(store().sales(), start_date, end_date, countries, product_categories))
    ours = (
        sales.groupby(["country_key", "category_key"])
        .agg(
            country=("country", "first"),
            product_category=("product_category", "first"),
            revenue_usd=("net_amount_usd", "sum"),
            quantity=("quantity", "sum"),
        )
        .reset_index()
    )
    ours["our_avg_price_usd"] = safe_ratio(ours["revenue_usd"], ours["quantity"])

    prices = filter_dates(store().table("competitor_prices"), "date", start_date, end_date)
    prices = _keys(prices)
    theirs = (
        prices.groupby(["country_key", "category_key"])
        .agg(
            competitor_avg_price_usd=("price_usd", "mean"),
            competitor_min_price_usd=("price_usd", "min"),
            competitor_max_price_usd=("price_usd", "max"),
            competitor_count=("competitor", "nunique"),
        )
        .reset_index()
    )
    merged = ours.merge(theirs, on=["country_key", "category_key"], how="left")
    merged["price_index"] = safe_ratio(merged["our_avg_price_usd"], merged["competitor_avg_price_usd"]) * 100
    merged["position"] = np.select(
        [merged["price_index"] > 110, merged["price_index"] < 90, merged["price_index"].notna()],
        ["Premium (>%10 pahalı)", "İndirimli (>%10 ucuz)", "Rakiplerle uyumlu"],
        default="Rakip verisi yok",
    )
    merged = merged.drop(columns=["country_key", "category_key"]).sort_values("revenue_usd", ascending=False)
    return envelope(records(merged, limit), total_rows=len(merged))


@mcp.tool()
def get_market_size(
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
    years: list[int] | None = None,
    limit: int = 500,
) -> dict:
    """Ülke × ürün kategorisi pazar büyüklüğü (USD), yıllık büyüme (%), ithalat değeri ve başlıca
    tedarikçi ülkeler."""
    market = store().table("market_data")
    market = filter_values(market, "country", countries)
    market = filter_values(market, "product_category", product_categories)
    if years:
        market = market[market["year"].isin([int(year) for year in years])]
    market = market.sort_values(["country", "product_category", "year"])
    return envelope(records(market, limit), total_rows=len(market))


@mcp.tool()
def get_market_share_estimate(
    year: int | None = None,
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
    limit: int = 200,
) -> dict:
    """Seçilen yıl için tahmini pazar payı: şirketin ülke × kategori cirosu / pazar büyüklüğü.
    year verilmezse hem pazar hem satış verisi bulunan son yıl kullanılır."""
    market = store().table("market_data")
    year, notes = _analysis_year(market, year)
    market = filter_values(market[market["year"] == year], "country", countries)
    market = _keys(filter_values(market, "product_category", product_categories))
    ours = _our_revenue_by_year(year, countries, product_categories)
    merged = market.merge(ours, on=["country_key", "category_key"], how="left").fillna({"our_revenue_usd": 0})
    merged["market_share_pct"] = safe_ratio(merged["our_revenue_usd"], merged["market_size_usd"]) * 100
    merged = merged.drop(columns=["country_key", "category_key"]).sort_values("market_size_usd", ascending=False)
    return envelope(records(merged, limit), total_rows=len(merged), year=year, notes=notes)


@mcp.tool()
def get_market_attractiveness(
    product_categories: list[str] | None = None,
    year: int | None = None,
    limit: int = 50,
) -> dict:
    """Pazar cazibesi skoru (0-100): pazar büyüklüğü (%40), pazar büyümesi (%40) ve büyüme alanı
    (düşük mevcut pay, %20) bileşenlerinin yüzdelik sıralamalarından hesaplanır. Şirketin mevcut
    olmadığı pazarlar 'present=false' olarak işaretlenir. year verilmezse hem pazar hem satış verisi bulunan son
    yıl kullanılır."""
    market = store().table("market_data")
    year, notes = _analysis_year(market, year)
    market = _keys(filter_values(market[market["year"] == year], "product_category", product_categories))
    if market.empty:
        return envelope([], total_rows=0, year=year)

    ours = _our_revenue_by_year(year, None, product_categories)
    merged = market.merge(ours, on=["country_key", "category_key"], how="left").fillna({"our_revenue_usd": 0})
    merged["market_share_pct"] = safe_ratio(merged["our_revenue_usd"], merged["market_size_usd"]) * 100

    growth = merged["market_growth_pct"] if "market_growth_pct" in merged.columns else pd.Series(0.0, index=merged.index)
    size_score = merged["market_size_usd"].rank(pct=True)
    growth_score = growth.rank(pct=True)
    headroom_score = 1 - merged["market_share_pct"].fillna(0).rank(pct=True) + (1 / max(len(merged), 1))
    merged["attractiveness_score"] = (0.4 * size_score + 0.4 * growth_score + 0.2 * headroom_score.clip(0, 1)) * 100
    merged["present"] = merged["our_revenue_usd"] > 0
    merged = merged.drop(columns=["country_key", "category_key"]).sort_values("attractiveness_score", ascending=False)
    return envelope(records(merged, limit), total_rows=len(merged), year=year, notes=notes)


def main() -> None:
    run_server(mcp)


if __name__ == "__main__":
    main()
