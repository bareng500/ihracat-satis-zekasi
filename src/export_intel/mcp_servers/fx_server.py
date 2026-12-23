"""Döviz MCP sunucusu: kurlar, volatilite, döviz pozisyonu ve kur etkisi analizi."""

from typing import Literal

import numpy as np
import pandas as pd

from export_intel.data.metrics import open_receivables
from export_intel.mcp_servers._common import (
    ExportMCPServer,
    add_period,
    apply_sales_filters,
    envelope,
    filter_dates,
    filter_values,
    parse_date,
    records,
    run_server,
    safe_ratio,
    store,
)

mcp = ExportMCPServer(
    "fx",
    instructions=(
        "Döviz kurları ve kur riski: dönemsel kurlar, yıllıklandırılmış volatilite, fatura ve alacak "
        "döviz pozisyonu, tutar çevirme ve kur farkının ciroya etkisi. Kurlar '1 birim döviz = X USD' "
        "biçimindedir."
    ),
)


#: Para birimi kodu boş satırların toplandığı ad.
UNKNOWN_CURRENCY = "Belirtilmemiş"


def _rates(currencies: list[str] | None, start_date: str | None, end_date: str | None) -> pd.DataFrame:
    rates = store().table("fx_rates")
    rates["currency"] = rates["currency"].astype(str).str.upper()
    rates = filter_values(rates, "currency", currencies)
    rates = filter_dates(rates, "date", start_date, end_date)
    return rates.sort_values("date")


def _with_currency(frame: pd.DataFrame, records_name: str, notes: list[str]) -> pd.DataFrame:
    """Para birimi kodlarını büyük harfe çevirir; sütun yoksa bütün tutarlar USD sayılır.

    Kodu boş satırlar gruplamada düşüp toplamı ve payları sessizce bozmasın diye ayrı bir adla gösterilir.
    """
    if "currency" not in frame.columns:
        return frame.assign(currency="USD")
    codes = frame["currency"].astype("string").str.strip().str.upper().fillna("").astype(object)
    blank = codes == ""
    if blank.any():
        notes.append(
            f"{int(blank.sum())} {records_name} para birimi yazılmamış; tutarları '{UNKNOWN_CURRENCY}' satırında."
        )
    return frame.assign(currency=codes.mask(blank, UNKNOWN_CURRENCY))


def _observations_per_year(dates: pd.Index) -> float:
    """Yıllıklandırma katsayısı: iş günü kurlarında 252, haftalık/aylık kurlarda gözlem aralığına göre."""
    gap = float(pd.Series(dates).diff().dt.days.median())
    return 252.0 if gap <= 4 else 365.25 / gap


def _rate_on(currency: str, on_date: pd.Timestamp | None) -> float:
    currency = currency.upper()
    if currency == "USD":
        return 1.0
    rates = _rates([currency], None, None)
    if on_date is not None:
        rates = rates[rates["date"] <= on_date]
    if rates.empty:
        raise ValueError(f"{currency} için {on_date.date() if on_date is not None else ''} tarihinde kur bulunamadı.")
    return float(rates.iloc[-1]["rate_to_usd"])


@mcp.tool()
def get_fx_rates(
    currencies: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    frequency: Literal["day", "week", "month", "quarter", "year"] = "month",
    limit: int = 500,
) -> dict:
    """Dönemsel ortalama, minimum, maksimum ve dönem sonu kurlarını döndürür (1 birim döviz = X USD)."""
    rates = _rates(currencies, start_date, end_date)
    rates = add_period(rates, "date", frequency)
    summary = (
        rates.groupby(["currency", "period"])
        .agg(
            avg_rate=("rate_to_usd", "mean"),
            min_rate=("rate_to_usd", "min"),
            max_rate=("rate_to_usd", "max"),
            close_rate=("rate_to_usd", "last"),
        )
        .reset_index()
    )
    return envelope(records(summary, limit), total_rows=len(summary), frequency=frequency)


@mcp.tool()
def get_fx_volatility(
    currencies: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict:
    """Her para birimi için dönem başı/sonu kur, dönem değişimi (%), yıllıklandırılmış volatilite (%),
    en büyük günlük düşüş/yükseliş ve min/max kur. Pozitif değişim, dövizin USD karşısında değer
    kazandığını gösterir."""
    rates = _rates(currencies, start_date, end_date)
    rows = []
    for currency, group in rates.groupby("currency"):
        series = group.set_index("date")["rate_to_usd"].dropna()
        if len(series) < 2:
            continue
        returns = series.pct_change().dropna()
        rows.append(
            {
                "currency": currency,
                "start_rate": series.iloc[0],
                "end_rate": series.iloc[-1],
                "period_change_pct": (series.iloc[-1] / series.iloc[0] - 1) * 100,
                "annualized_volatility_pct": returns.std() * np.sqrt(_observations_per_year(series.index)) * 100,
                "max_daily_drop_pct": returns.min() * 100,
                "max_daily_rise_pct": returns.max() * 100,
                "min_rate": series.min(),
                "max_rate": series.max(),
                "observations": len(series),
            }
        )
    frame = pd.DataFrame(rows)
    if not frame.empty:
        frame = frame.sort_values("annualized_volatility_pct", ascending=False)
    return envelope(records(frame, None), total_rows=len(frame))


@mcp.tool()
def get_currency_exposure(start_date: str | None = None, end_date: str | None = None) -> dict:
    """Döviz pozisyonu: fatura para birimine göre ciro (USD karşılığı ve pay) ile dönem sonunda açık
    alacakların para birimi dağılımı. Maliyetlerin yerel para biriminde oluştuğu varsayımıyla doğal
    korunma (natural hedge) değerlendirmesinde kullanılır."""
    data_store = store()
    notes: list[str] = []
    sales = _with_currency(apply_sales_filters(data_store.sales(), start_date, end_date), "satış satırında", notes)
    revenue = (
        sales.groupby("currency")
        .agg(
            revenue_usd=("net_amount_usd", "sum"),
            invoice_count=("invoice_id", "nunique"),
            customer_count=("customer_id", "nunique"),
        )
        .reset_index()
    )
    total = revenue["revenue_usd"].sum()
    revenue["revenue_share_pct"] = revenue["revenue_usd"] / total * 100 if total else np.nan
    revenue = revenue.sort_values("revenue_usd", ascending=False)

    receivables_rows: list[dict] = []
    as_of = parse_date(end_date, end=True) if end_date else pd.Timestamp.today().normalize()
    if data_store.has("receivables"):
        receivables = _with_currency(
            open_receivables(data_store.table("receivables"), as_of), "açık alacakta", notes
        )
        open_by_currency = (
            receivables.groupby("currency")["open_usd"]
            .sum()
            .reset_index()
            .sort_values("open_usd", ascending=False)
        )
        receivables_rows = records(open_by_currency, None)

    return envelope(
        {"revenue_by_currency": records(revenue, None), "open_receivables_by_currency": receivables_rows},
        period=f"{start_date or 'başlangıç'} → {end_date or 'son'}",
        receivables_as_of=as_of.date().isoformat(),
        notes=notes,
    )


@mcp.tool()
def convert_amount(amount: float, from_currency: str, to_currency: str, on_date: str | None = None) -> dict:
    """Bir tutarı, belirtilen tarihteki (veya öncesindeki en yakın) kurla başka bir para birimine çevirir."""
    when = parse_date(on_date, end=True) if on_date else None
    from_rate = _rate_on(from_currency, when)
    to_rate = _rate_on(to_currency, when)
    converted = amount * from_rate / to_rate
    return envelope(
        {
            "amount": amount,
            "from_currency": from_currency.upper(),
            "to_currency": to_currency.upper(),
            "converted_amount": converted,
            "cross_rate": from_rate / to_rate,
        },
        on_date=on_date or "son kur",
    )


@mcp.tool()
def get_fx_impact_on_revenue(
    start_date: str,
    end_date: str,
    base_start_date: str,
    base_end_date: str,
) -> dict:
    """Kur etkisi analizi: analiz dönemindeki döviz cinsi satışlar, baz dönemin ortalama kurlarıyla
    USD'ye çevrildiğinde oluşacak ciro ile fiili USD ciro karşılaştırılır. Fark = kur etkisi
    (pozitif: kur hareketleri USD ciroyu artırdı). Satış tablosunda 'currency' ve 'net_amount'
    (fatura para birimi cinsinden tutar) sütunları gerekir."""
    sales = apply_sales_filters(store().sales(), start_date, end_date)
    missing = [column for column in ("currency", "net_amount") if column not in sales.columns]
    if missing:
        raise ValueError(f"Kur etkisi analizi için satış tablosunda şu sütunlar gerekli: {', '.join(missing)}")

    notes: list[str] = []
    sales = _with_currency(sales, "satış satırında", notes)
    base_rates = _rates(None, base_start_date, base_end_date).groupby("currency")["rate_to_usd"].mean()
    base_rates.loc["USD"] = 1.0

    grouped = (
        sales.groupby("currency")
        .agg(revenue_local=("net_amount", "sum"), revenue_usd_actual=("net_amount_usd", "sum"))
        .reset_index()
    )
    grouped["base_rate"] = grouped["currency"].map(base_rates)
    grouped["actual_avg_rate"] = safe_ratio(grouped["revenue_usd_actual"], grouped["revenue_local"])
    grouped["revenue_usd_at_base_rates"] = grouped["revenue_local"] * grouped["base_rate"]
    grouped["fx_effect_usd"] = grouped["revenue_usd_actual"] - grouped["revenue_usd_at_base_rates"]
    grouped["fx_effect_pct"] = safe_ratio(grouped["fx_effect_usd"], grouped["revenue_usd_at_base_rates"]) * 100

    # Toplamlar yalnızca baz kuru bulunan para birimleri üzerinden hesaplanır; aksi halde fiili ciro
    # toplamı bu para birimlerini içerip baz kurlu toplam içermez ve aradaki fark kur etkisi sanılır.
    has_base = grouped["base_rate"].notna()
    comparable = grouped[has_base]
    totals = {
        "revenue_usd_actual": comparable["revenue_usd_actual"].sum(),
        "revenue_usd_at_base_rates": comparable["revenue_usd_at_base_rates"].sum(),
        "fx_effect_usd": comparable["fx_effect_usd"].sum(),
    }
    if not has_base.all():
        missing_currencies = grouped.loc[~has_base, "currency"].tolist()
        totals["revenue_usd_without_base_rate"] = grouped.loc[~has_base, "revenue_usd_actual"].sum()
        notes.append(
            "Baz dönemde kuru bulunmayan para birimleri toplamlara dahil edilmedi: "
            + ", ".join(missing_currencies)
        )
    return envelope(
        {"totals": totals, "rows": records(grouped.sort_values("fx_effect_usd"), None)},
        period=f"{start_date} → {end_date}",
        base_period=f"{base_start_date} → {base_end_date}",
        notes=notes,
    )


def main() -> None:
    run_server(mcp)


if __name__ == "__main__":
    main()
