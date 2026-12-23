"""Dış ticaret mevzuatı MCP sunucusu: GTİP kodları, gümrük vergileri, ticaret anlaşmaları,
kısıtlamalar ve ihracat teşvikleri."""

import re

import numpy as np
import pandas as pd

from export_intel.mcp_servers._common import (
    ExportMCPServer,
    apply_sales_filters,
    as_list,
    envelope,
    filter_values,
    match_key,
    match_keys,
    records,
    run_server,
    safe_ratio,
    store,
)

mcp = ExportMCPServer(
    "trade",
    instructions=(
        "Dış ticaret mevzuatı verileri: ürünlerin GTİP (HS) kodları, hedef ülke gümrük vergileri "
        "(MFN ve tercihli oranlar), serbest ticaret anlaşmaları, ülke/ürün bazlı kısıtlamalar ve "
        "ihracat teşvik programları. HS eşleştirmesi ilk 6 hane üzerinden yapılır."
    ),
)


def _digits(value: object) -> str:
    return re.sub(r"\D", "", str(value)) if value is not None and not pd.isna(value) else ""


def _hs6(series: pd.Series) -> pd.Series:
    return series.map(lambda value: _digits(value)[:6])


def _product_hs_codes(product_ids: list[str] | None, product_categories: list[str] | None) -> pd.DataFrame:
    products = store().table("products")
    products = filter_values(products, "product_id", product_ids)
    products = filter_values(products, "product_category", product_categories)
    if "hs_code" not in products.columns:
        raise ValueError("Ürün kataloğunda 'hs_code' sütunu bulunmuyor.")
    return products


def _requested_hs6(hs_codes: list[str] | None, product_ids: list[str] | None) -> tuple[set[str] | None, list[str]]:
    """İstenen HS alt başlıkları ve notlar. Kod veya ürün istenmediyse None (filtre yok).

    GTİP kodu olmayan bir ürün istendiğinde küme boş kalır; bu "filtre yok" sayılırsa bütün kayıtlar o ürüne aitmiş
    gibi görünürdü.
    """
    requested_codes, requested_products = as_list(hs_codes), as_list(product_ids)
    if not requested_codes and not requested_products:
        return None, []
    codes = {_digits(code)[:6] for code in requested_codes if _digits(code)}
    notes = []
    if requested_products:
        products = _product_hs_codes(requested_products, None)
        product_codes = _hs6(products["hs_code"])
        codes |= {code for code in product_codes if code}
        if without := products.loc[product_codes == "", "product_id"].astype(str).tolist():
            notes.append(f"GTİP kodu olmadığı için ürüne özel kayıtları kontrol edilemeyen ürünler: {', '.join(without)}.")
    return codes, notes


@mcp.tool()
def get_product_hs_codes(
    product_ids: list[str] | None = None,
    product_categories: list[str] | None = None,
    limit: int = 500,
) -> dict:
    """Ürünlerin GTİP (HS) kodlarını ve 6 haneli HS alt başlıklarını listeler."""
    products = _product_hs_codes(product_ids, product_categories)
    columns = [c for c in ("product_id", "product_name", "product_category", "hs_code") if c in products.columns]
    result = products[columns].copy()
    result["hs6"] = _hs6(result["hs_code"])
    return envelope(records(result, limit), total_rows=len(result))


@mcp.tool()
def get_tariff_rates(
    countries: list[str] | None = None,
    hs_codes: list[str] | None = None,
    product_ids: list[str] | None = None,
    limit: int = 300,
) -> dict:
    """Hedef ülke gümrük vergisi oranları: MFN oranı, tercihli oran (varsa), uygulanabilir anlaşma ve
    tercihli oran avantajı (puan). hs_codes veya product_ids verilmezse ülkenin tüm oranları döner."""
    tariffs = store().table("tariffs")
    tariffs = filter_values(tariffs, "destination_country", countries).copy()
    tariffs["hs6"] = _hs6(tariffs["hs_code"])
    wanted, notes = _requested_hs6(hs_codes, product_ids)
    if wanted is not None:
        tariffs = tariffs[tariffs["hs6"].isin(wanted)].copy()
    if "preferential_rate_pct" in tariffs.columns:
        tariffs["effective_rate_pct"] = tariffs["preferential_rate_pct"].fillna(tariffs["mfn_rate_pct"])
        tariffs["preference_margin_pts"] = tariffs["mfn_rate_pct"] - tariffs["effective_rate_pct"]
    else:
        tariffs["effective_rate_pct"] = tariffs["mfn_rate_pct"]
    tariffs = tariffs.sort_values(["destination_country", "hs6"])
    return envelope(records(tariffs, limit), total_rows=len(tariffs), notes=notes)


@mcp.tool()
def get_trade_agreements(countries: list[str] | None = None, status: str | None = None) -> dict:
    """Ülkelerle yürürlükteki veya müzakere aşamasındaki serbest ticaret / tercihli ticaret
    anlaşmaları, menşe kuralları ve notlar."""
    agreements = store().table("trade_agreements")
    agreements = filter_values(agreements, "country", countries)
    if status:
        agreements = filter_values(agreements, "status", [status])
    return envelope(records(agreements, None), total_rows=len(agreements))


@mcp.tool()
def check_trade_restrictions(
    countries: list[str] | None = None,
    hs_codes: list[str] | None = None,
    product_ids: list[str] | None = None,
) -> dict:
    """Ülke ve ürün bazında ihracat kısıtlamalarını, yaptırımları, lisans/sertifika gerekliliklerini
    ve anti-damping gibi özel düzenlemeleri kontrol eder. HS kodu öneki boş olan kayıtlar ülkenin
    tüm ürünleri için geçerlidir."""
    restrictions = store().table("trade_restrictions")
    restrictions = filter_values(restrictions, "country", countries).copy()
    wanted, notes = _requested_hs6(hs_codes, product_ids)
    if wanted is not None and "hs_code_prefix" in restrictions.columns:
        prefixes = restrictions["hs_code_prefix"].map(_digits)

        def _applies(prefix: str) -> bool:
            return not prefix or any(code.startswith(prefix) or prefix.startswith(code) for code in wanted)

        restrictions = restrictions[prefixes.map(_applies).astype(bool)]
    return envelope(
        records(restrictions, None),
        total_rows=len(restrictions),
        notes=[
            "Mevzuat bilgileri veri setindeki kayıtlara dayanır; işlem öncesi güncel resmî kaynaklarla teyit edilmelidir.",
            *notes,
        ],
    )


@mcp.tool()
def get_export_incentives(keyword: str | None = None, category: str | None = None, limit: int = 100) -> dict:
    """İhracat teşvik ve destek programlarını listeler (pazara giriş, fuar, tanıtım, finansman, sigorta
    vb.). keyword ile program adı, açıklama ve uygunluk koşullarında arama yapılır."""
    incentives = store().table("export_incentives")
    if category and "category" in incentives.columns:
        incentives = filter_values(incentives, "category", [category])
    if keyword:
        needle = match_key(keyword)
        text_columns = [c for c in ("program_name", "description", "eligibility", "benefit", "provider") if c in incentives.columns]
        haystack = incentives[text_columns].fillna("").astype(str).agg(" ".join, axis=1).map(match_key)
        incentives = incentives[haystack.map(lambda text: needle in text).astype(bool)]
    return envelope(records(incentives, limit), total_rows=len(incentives))


@mcp.tool()
def get_tariff_exposure(
    start_date: str | None = None,
    end_date: str | None = None,
    countries: list[str] | None = None,
    limit: int = 100,
) -> dict:
    """Gümrük vergisi yükü analizi: satışlar (ülke × HS6) gümrük tarifeleriyle eşleştirilir; tahmini
    vergi yükü (ciro × uygulanabilir oran), ağırlıklı ortalama tarife ve tercihli oran kullanılırsa
    oluşabilecek potansiyel avantaj ülke bazında hesaplanır. Tarifesi bulunamayan satışlar ayrıca raporlanır."""
    data_store = store()
    sales = apply_sales_filters(data_store.sales(), start_date, end_date, countries)
    if "hs_code" not in sales.columns:
        raise ValueError("Satış verisinde ürün HS kodu bulunamadı (ürün kataloğunda 'hs_code' gerekli).")
    sales = sales.assign(hs6=_hs6(sales["hs_code"]), country_key=match_keys(sales["country"]))
    flows = sales.groupby(["country", "country_key", "hs6"]).agg(revenue_usd=("net_amount_usd", "sum")).reset_index()

    tariffs = data_store.table("tariffs")
    tariffs = tariffs.assign(hs6=_hs6(tariffs["hs_code"]), country_key=match_keys(tariffs["destination_country"]))
    rate_columns = ["mfn_rate_pct"] + (["preferential_rate_pct"] if "preferential_rate_pct" in tariffs.columns else [])
    rates = tariffs.groupby(["country_key", "hs6"])[rate_columns].min().reset_index()
    merged = flows.merge(rates, on=["country_key", "hs6"], how="left")

    if "preferential_rate_pct" not in merged.columns:
        merged["preferential_rate_pct"] = np.nan
    merged["applied_rate_pct"] = merged["preferential_rate_pct"].fillna(merged["mfn_rate_pct"])
    merged["estimated_duty_usd"] = merged["revenue_usd"] * merged["applied_rate_pct"] / 100
    merged["duty_at_mfn_usd"] = merged["revenue_usd"] * merged["mfn_rate_pct"] / 100
    merged["matched"] = merged["mfn_rate_pct"].notna()

    matched = merged[merged["matched"]]
    by_country = (
        matched.groupby("country")
        .agg(
            revenue_usd=("revenue_usd", "sum"),
            estimated_duty_usd=("estimated_duty_usd", "sum"),
            duty_at_mfn_usd=("duty_at_mfn_usd", "sum"),
        )
        .reset_index()
    )
    by_country["weighted_avg_tariff_pct"] = safe_ratio(by_country["estimated_duty_usd"], by_country["revenue_usd"]) * 100
    by_country["preference_benefit_usd"] = by_country["duty_at_mfn_usd"] - by_country["estimated_duty_usd"]
    by_country = by_country.sort_values("estimated_duty_usd", ascending=False)

    unmatched = merged[~merged["matched"]].groupby("country")["revenue_usd"].sum().reset_index()
    return envelope(
        {
            "by_country": records(by_country, limit),
            "unmatched_revenue_by_country": records(unmatched, None),
            "detail": records(merged.sort_values("estimated_duty_usd", ascending=False), limit),
        },
        total_rows=len(merged),
        notes=["Vergi yükü, teslim şekline göre alıcı veya satıcı tarafından üstlenilir; DDP'de satıcıya aittir."],
    )


def main() -> None:
    run_server(mcp)


if __name__ == "__main__":
    main()
