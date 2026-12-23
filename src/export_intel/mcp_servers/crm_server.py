"""CRM MCP sunucusu: müşteri ana verisi, RFM, satış hunisi, aktiviteler, sipariş trendleri ve kohort analizi."""

from typing import Literal

import numpy as np
import pandas as pd

from export_intel.data.metrics import open_receivables
from export_intel.mcp_servers._common import (
    ExportMCPServer,
    envelope,
    filter_dates,
    filter_values,
    match_key,
    match_keys,
    parse_date,
    past_dates,
    records,
    run_server,
    safe_ratio,
    store,
)

mcp = ExportMCPServer(
    "crm",
    instructions=(
        "CRM verileri: müşteri ana kartları, RFM (yenilik-sıklık-parasal değer) skorları, açık satış "
        "fırsatları (huni), müşteri etkileşimleri, müşteri bazında sipariş trendi sinyalleri ve ilk sipariş "
        "dönemine göre müşteri kohortlarının elde tutma oranları."
    ),
)


#: Kapanmış fırsat durumları (karşılaştırma anahtarı olarak).
CLOSED_STATUSES = frozenset(
    match_key(status)
    for status in (
        "won", "lost", "closed", "closed won", "closed lost", "cancelled",
        "kazanıldı", "kaybedildi", "kapandı", "kapatıldı", "iptal", "iptal edildi",
    )
)


def _as_of(value: str | None) -> pd.Timestamp:
    """Analiz tarihinin gün sonu. Verilmezse (ülke filtresinden bağımsız) satış verisindeki son fatura günü:
    filtrelenmiş satışların son günü alınsaydı, satışı tamamen kesilmiş bir ülkede hiçbir müşteri riskli görünmezdi."""
    day = parse_date(value, end=True) if value else past_dates(store().sales()["invoice_date"]).max()
    if pd.isna(day):
        raise ValueError("Satış tablosunda geçerli fatura tarihi yok.")
    return day.normalize() + pd.Timedelta(days=1) - pd.Timedelta(microseconds=1)


def _score(series: pd.Series, higher_is_better: bool = True) -> pd.Series:
    """1-5 arası beşli (quintile) skor; az sayıda gözlemde de çalışır."""
    if series.empty:
        return series.astype(int)
    pct = series.rank(method="average", pct=True, ascending=higher_is_better)
    return np.ceil(pct * 5).clip(1, 5).astype(int)


def _rfm_segment(r: int, f: int) -> str:
    if r >= 4 and f >= 4:
        return "Şampiyonlar"
    if r >= 3 and f >= 3:
        return "Sadık Müşteriler"
    if r >= 4 and f <= 2:
        return "Yeni / Gelişen"
    if r == 3:
        return "Potansiyel"
    if r <= 2 and f >= 4:
        return "Kaybedilmemesi Gerekenler"
    if r <= 2 and f >= 2:
        return "Risk Altında"
    return "Kayıp / Uykuda"


def _customer_labels(frame: pd.DataFrame) -> pd.DataFrame:
    data_store = store()
    if not data_store.has("customers"):
        return frame
    customers = data_store.table("customers")
    columns = [c for c in ("customer_id", "customer_name", "country", "segment") if c in customers.columns]
    existing = [c for c in columns if c != "customer_id" and c in frame.columns]
    frame = frame.drop(columns=existing)
    return frame.merge(customers[columns].drop_duplicates("customer_id"), on="customer_id", how="left")


@mcp.tool()
def get_customers(
    countries: list[str] | None = None,
    segments: list[str] | None = None,
    status: str | None = None,
    limit: int = 500,
) -> dict:
    """Müşteri ana kartlarını listeler: ad, ülke, bölge, segment, müşteri tipi, kredi limiti,
    ödeme vadesi, ilk sipariş tarihi, müşteri temsilcisi."""
    customers = store().table("customers")
    customers = filter_values(customers, "country", countries)
    customers = filter_values(customers, "segment", segments)
    if status:
        customers = filter_values(customers, "status", [status])
    return envelope(records(customers, limit), total_rows=len(customers))


@mcp.tool()
def get_customer_profile(customer_id: str) -> dict:
    """Tek bir müşterinin 360° profili: ana kart, yaşam boyu ve son 12 ay satışları, en çok aldığı
    ürünler, fırsatlar, son etkileşimler ve bugün itibarıyla açık alacak toplamı."""
    data_store = store()
    customer_id = str(customer_id).strip()
    profile: dict = {}

    if data_store.has("customers"):
        customers = data_store.table("customers")
        match = customers[customers["customer_id"].astype(str) == str(customer_id)]
        profile["master"] = records(match, 1)[0] if not match.empty else None

    sales = data_store.sales()
    own = sales[sales["customer_id"].astype(str) == str(customer_id)]
    if own.empty:
        profile["sales"] = None
    else:
        last_date = own["invoice_date"].max()
        last_12m = own[own["invoice_date"] > last_date - pd.DateOffset(months=12)]
        top_products = (
            own.groupby(
                [c for c in ("product_id", "product_name", "product_category") if c in own.columns], dropna=False
            )
            .agg(revenue_usd=("net_amount_usd", "sum"), quantity=("quantity", "sum"))
            .reset_index()
            .sort_values("revenue_usd", ascending=False)
        )
        profile["sales"] = {
            "first_invoice_date": own["invoice_date"].min(),
            "last_invoice_date": last_date,
            "lifetime_revenue_usd": own["net_amount_usd"].sum(),
            "lifetime_invoices": own["invoice_id"].nunique(),
            "last_12m_revenue_usd": last_12m["net_amount_usd"].sum(),
            "last_12m_invoices": last_12m["invoice_id"].nunique(),
            "top_products": records(top_products, 5),
            "categories": sorted(own["product_category"].dropna().astype(str).unique().tolist()),
        }

    if data_store.has("opportunities"):
        opportunities = data_store.table("opportunities")
        own_opps = opportunities[opportunities["customer_id"].astype(str) == str(customer_id)]
        profile["opportunities"] = records(own_opps, 20)

    if data_store.has("activities"):
        activities = data_store.table("activities")
        own_acts = activities[activities["customer_id"].astype(str) == str(customer_id)]
        profile["recent_activities"] = records(own_acts.sort_values("activity_date", ascending=False), 10)

    if data_store.has("receivables"):
        receivables = data_store.table("receivables")
        own_rec = receivables[receivables["customer_id"].astype(str) == str(customer_id)]
        open_items = open_receivables(own_rec, pd.Timestamp.today().normalize())
        profile["open_receivables_usd"] = float(open_items["open_usd"].sum())
        profile["overdue_receivables_usd"] = float(open_items.loc[open_items["days_overdue"] > 0, "open_usd"].sum())

    notes = []
    if not profile.get("master") and not profile["sales"]:
        notes.append(f"'{customer_id}' kimlikli müşteri ne müşteri ana verisinde ne de satışlarda bulundu.")
    return envelope(profile, customer_id=customer_id, notes=notes)


@mcp.tool()
def get_rfm_metrics(
    as_of_date: str | None = None,
    lookback_months: int = 24,
    countries: list[str] | None = None,
    limit: int = 500,
) -> dict:
    """Müşteri bazında RFM analizi: yenilik (son siparişten bu yana gün), sıklık (fatura sayısı),
    parasal değer (USD), 1-5 R/F/M skorları ve RFM segmenti (Şampiyonlar, Sadık Müşteriler,
    Yeni / Gelişen, Potansiyel, Kaybedilmemesi Gerekenler, Risk Altında, Kayıp / Uykuda).
    Ayrıca segment bazında özet döner."""
    sales = store().sales()
    as_of = _as_of(as_of_date)
    window = sales[
        (sales["invoice_date"] > as_of - pd.DateOffset(months=lookback_months)) & (sales["invoice_date"] <= as_of)
    ]
    window = filter_values(window, "country", countries)
    if window.empty:
        return envelope({"segments": [], "customers": []}, total_rows=0, as_of=as_of.date().isoformat())

    rfm = (
        window.groupby("customer_id")
        .agg(
            last_invoice_date=("invoice_date", "max"),
            frequency=("invoice_id", "nunique"),
            monetary_usd=("net_amount_usd", "sum"),
        )
        .reset_index()
    )
    rfm["recency_days"] = (as_of - rfm["last_invoice_date"]).dt.days
    rfm["r_score"] = _score(rfm["recency_days"], higher_is_better=False)
    rfm["f_score"] = _score(rfm["frequency"])
    rfm["m_score"] = _score(rfm["monetary_usd"])
    rfm["rfm_code"] = rfm["r_score"].astype(str) + rfm["f_score"].astype(str) + rfm["m_score"].astype(str)
    rfm["rfm_segment"] = [_rfm_segment(r, f) for r, f in zip(rfm["r_score"], rfm["f_score"])]
    rfm = _customer_labels(rfm)

    segments = (
        rfm.groupby("rfm_segment")
        .agg(
            customers=("customer_id", "nunique"),
            revenue_usd=("monetary_usd", "sum"),
            avg_recency_days=("recency_days", "mean"),
            avg_frequency=("frequency", "mean"),
        )
        .reset_index()
    )
    segments["revenue_share_pct"] = segments["revenue_usd"] / segments["revenue_usd"].sum() * 100
    segments = segments.sort_values("revenue_usd", ascending=False)
    rfm = rfm.sort_values("monetary_usd", ascending=False)
    return envelope(
        {"segments": records(segments, None), "customers": records(rfm, limit)},
        total_rows=len(rfm),
        as_of=as_of.date().isoformat(),
        lookback_months=lookback_months,
    )


@mcp.tool()
def get_pipeline(
    stages: list[str] | None = None,
    countries: list[str] | None = None,
    close_start: str | None = None,
    close_end: str | None = None,
    group_by: str | None = None,
    include_closed: bool = False,
    limit: int = 200,
) -> dict:
    """Satış hunisi: açık fırsatlar, beklenen değer ve olasılık ağırlıklı değer (USD).
    group_by seçenekleri: stage, country, product_category, customer_id, expected_close_month."""
    opportunities = store().table("opportunities")
    if not include_closed and "status" in opportunities.columns:
        opportunities = opportunities[~match_keys(opportunities["status"]).isin(CLOSED_STATUSES)]
    opportunities = filter_values(opportunities, "stage", stages)
    opportunities = filter_values(opportunities, "country", countries)
    opportunities = filter_dates(opportunities, "expected_close_date", close_start, close_end).copy()

    probability = opportunities["probability"] if "probability" in opportunities.columns else pd.Series(0.5, index=opportunities.index)
    if len(probability) and probability.max() > 1:
        probability = probability / 100
    opportunities["probability_ratio"] = probability.fillna(0)
    opportunities["weighted_value_usd"] = opportunities["expected_value_usd"] * opportunities["probability_ratio"]
    if "expected_close_date" in opportunities.columns:
        opportunities["expected_close_month"] = opportunities["expected_close_date"].dt.to_period("M").astype(str)

    totals = {
        "open_opportunities": len(opportunities),
        "pipeline_value_usd": opportunities["expected_value_usd"].sum(),
        "weighted_pipeline_usd": opportunities["weighted_value_usd"].sum(),
    }
    if group_by:
        if group_by not in opportunities.columns:
            raise ValueError(f"'{group_by}' sütunu fırsat tablosunda yok.")
        grouped = (
            opportunities.groupby(group_by, dropna=False)
            .agg(
                opportunities=("opportunity_id", "nunique"),
                pipeline_value_usd=("expected_value_usd", "sum"),
                weighted_value_usd=("weighted_value_usd", "sum"),
                avg_probability=("probability_ratio", "mean"),
            )
            .reset_index()
            .sort_values("weighted_value_usd", ascending=False)
        )
        return envelope({"totals": totals, "rows": records(grouped, limit)}, total_rows=len(grouped), group_by=group_by)

    opportunities = opportunities.sort_values("weighted_value_usd", ascending=False)
    return envelope({"totals": totals, "rows": records(opportunities, limit)}, total_rows=len(opportunities))


@mcp.tool()
def get_customer_activity(
    customer_ids: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    activity_types: list[str] | None = None,
    limit: int = 200,
) -> dict:
    """Müşteri etkileşim kayıtları (ziyaret, toplantı, e-posta, şikâyet, teklif vb.), en yeni önce."""
    activities = store().table("activities")
    activities = filter_values(activities, "customer_id", customer_ids)
    activities = filter_values(activities, "activity_type", activity_types)
    activities = filter_dates(activities, "activity_date", start_date, end_date)
    activities = activities.sort_values("activity_date", ascending=False)
    summary = activities.groupby("activity_type").size().rename("count").reset_index()
    return envelope(
        {"by_type": records(summary, None), "rows": records(activities, limit)}, total_rows=len(activities)
    )


@mcp.tool()
def get_order_trend_signals(
    as_of_date: str | None = None,
    window_months: int = 6,
    min_previous_revenue_usd: float = 0.0,
    countries: list[str] | None = None,
    limit: int = 200,
) -> dict:
    """Müşteri kaybı (churn) erken uyarı sinyalleri: son N ay ile önceki N ayın ciro karşılaştırması,
    son siparişten bu yana geçen gün, ortalama sipariş aralığı ve gecikme oranı.
    İşaretler: 'Sipariş durdu', 'Belirgin düşüş (≥%30)', 'Gecikmiş yeniden sipariş'.
    Sonuçlar risk altındaki ciroya göre sıralanır."""
    sales = filter_values(store().sales(), "country", countries)
    as_of = _as_of(as_of_date)
    current_start = as_of - pd.DateOffset(months=window_months)
    previous_start = as_of - pd.DateOffset(months=2 * window_months)
    history = sales[sales["invoice_date"] <= as_of]

    current = history[history["invoice_date"] > current_start].groupby("customer_id")["net_amount_usd"].sum()
    previous = history[
        (history["invoice_date"] > previous_start) & (history["invoice_date"] <= current_start)
    ].groupby("customer_id")["net_amount_usd"].sum()

    signals = pd.DataFrame({"revenue_current_usd": current, "revenue_previous_usd": previous}).fillna(0)
    signals = signals[signals["revenue_previous_usd"] >= min_previous_revenue_usd]
    if signals.empty:
        return envelope([], total_rows=0, as_of=as_of.date().isoformat())

    last_order = history.groupby("customer_id")["invoice_date"].max()
    intervals = history.groupby("customer_id")["invoice_date"].apply(
        lambda dates: dates.drop_duplicates().sort_values().diff().dt.days.mean()
    )
    signals["last_invoice_date"] = last_order
    signals["days_since_last_order"] = (as_of - signals["last_invoice_date"]).dt.days
    signals["avg_order_interval_days"] = intervals
    signals["reorder_delay_ratio"] = safe_ratio(signals["days_since_last_order"], signals["avg_order_interval_days"])
    signals["revenue_change_pct"] = (
        safe_ratio(signals["revenue_current_usd"] - signals["revenue_previous_usd"], signals["revenue_previous_usd"]) * 100
    )
    signals["revenue_at_risk_usd"] = (signals["revenue_previous_usd"] - signals["revenue_current_usd"]).clip(lower=0)

    def _flags(row: pd.Series) -> str:
        flags = []
        if row["revenue_current_usd"] == 0 and row["revenue_previous_usd"] > 0:
            flags.append("Sipariş durdu")
        elif pd.notna(row["revenue_change_pct"]) and row["revenue_change_pct"] <= -30:
            flags.append("Belirgin düşüş (≥%30)")
        if pd.notna(row["reorder_delay_ratio"]) and row["reorder_delay_ratio"] >= 1.5:
            flags.append("Gecikmiş yeniden sipariş")
        return ", ".join(flags)

    signals["flags"] = signals.apply(_flags, axis=1)
    signals = _customer_labels(signals.rename_axis("customer_id").reset_index())
    signals = signals.sort_values("revenue_at_risk_usd", ascending=False)
    flagged = signals[signals["flags"] != ""]
    return envelope(
        {
            "summary": {
                "customers_evaluated": len(signals),
                "flagged_customers": len(flagged),
                "revenue_at_risk_usd": flagged["revenue_at_risk_usd"].sum(),
            },
            "rows": records(signals, limit),
        },
        total_rows=len(signals),
        as_of=as_of.date().isoformat(),
        window_months=window_months,
    )


def _period_number(dates: pd.Series, frequency: str) -> pd.Series:
    """Tarihleri ardışık tamsayı dönem numarasına çevirir (çeyrek: yıl×4 + çeyrek-1, yıl: yıl)."""
    if frequency == "quarter":
        return dates.dt.year * 4 + dates.dt.quarter - 1
    return dates.dt.year


def _period_label(number: int, frequency: str) -> str:
    return f"{number // 4}Q{number % 4 + 1}" if frequency == "quarter" else str(number)


@mcp.tool()
def get_cohort_retention(
    cohort_frequency: Literal["quarter", "year"] = "quarter",
    max_periods: int = 8,
    as_of_date: str | None = None,
    countries: list[str] | None = None,
    min_cohort_size: int = 1,
) -> dict:
    """Müşteri kohort analizi: müşteriler ilk sipariş dönemlerine (çeyrek veya yıl) göre kohortlara ayrılır.
    Her kohort için sonraki dönemlerde sipariş veren müşteri oranı (logo elde tutma, customer_retention_pct) ve
    kohortun ilk dönem cirosuna göre ciro oranı (net ciro elde tutma, revenue_retention_pct) döner. Listelerin
    i. elemanı kohortun i. dönemidir (0 = ilk sipariş dönemi = %100); henüz gözlemlenemeyen dönemler null'dır.
    Özet, kohort büyüklüğüyle ağırlıklı ortalama elde tutma eğrisini verir. Yeni müşteri kazanımının ve
    müşteri kaybının zaman içindeki değişimini ölçmek için kullanılır."""
    if cohort_frequency not in ("quarter", "year"):
        raise ValueError("Geçersiz cohort_frequency. Seçenekler: quarter, year")
    if not 2 <= max_periods <= 40:
        raise ValueError("max_periods 2 ile 40 arasında olmalıdır.")

    sales = filter_values(store().sales(), "country", countries)
    as_of = _as_of(as_of_date)
    sales = sales[(sales["invoice_date"] <= as_of) & sales["invoice_date"].notna()]
    if sales.empty:
        return envelope({"summary": {}, "cohorts": []}, total_rows=0, notes=["Seçilen filtrelerle satış bulunamadı."])

    number = _period_number(sales["invoice_date"], cohort_frequency)
    cohort = number.groupby(sales["customer_id"]).transform("min")
    frame = pd.DataFrame(
        {
            "customer_id": sales["customer_id"],
            "cohort": cohort,
            "offset": number - cohort,
            "revenue_usd": sales["net_amount_usd"],
        }
    )
    frame = frame[frame["offset"] < max_periods]
    active = frame.groupby(["cohort", "offset"])["customer_id"].nunique().unstack(fill_value=0)
    revenue = frame.groupby(["cohort", "offset"])["revenue_usd"].sum().unstack(fill_value=0.0)
    active = active.reindex(columns=range(max_periods), fill_value=0)
    revenue = revenue.reindex(columns=range(max_periods), fill_value=0.0)
    current = int(_period_number(pd.Series([as_of]), cohort_frequency).iloc[0])

    rows = []
    for cohort_number in active.index:
        size = int(active.at[cohort_number, 0])
        if size < min_cohort_size:
            continue
        observable = current - int(cohort_number)  # gözlemlenebilen son dönem (son dönem kısmi olabilir)
        base_revenue = float(revenue.at[cohort_number, 0])
        customer_retention: list[float | None] = []
        revenue_retention: list[float | None] = []
        for offset in range(max_periods):
            if offset > observable:
                customer_retention.append(None)
                revenue_retention.append(None)
                continue
            customer_retention.append(active.at[cohort_number, offset] / size * 100)
            revenue_retention.append(revenue.at[cohort_number, offset] / base_revenue * 100 if base_revenue > 0 else None)
        rows.append(
            {
                "cohort": _period_label(int(cohort_number), cohort_frequency),
                "customers": size,
                "first_period_revenue_usd": base_revenue,
                "observed_periods": min(observable, max_periods - 1) + 1,
                "customer_retention_pct": customer_retention,
                "revenue_retention_pct": revenue_retention,
            }
        )

    curve = []
    for offset in range(1, max_periods):
        cohorts = [row for row in rows if row["customer_retention_pct"][offset] is not None]
        if not cohorts:
            break
        customers = sum(row["customers"] for row in cohorts)
        retained = sum(row["customer_retention_pct"][offset] * row["customers"] / 100 for row in cohorts)
        base = sum(row["first_period_revenue_usd"] for row in cohorts)
        kept = sum(
            (row["revenue_retention_pct"][offset] or 0.0) * row["first_period_revenue_usd"] / 100 for row in cohorts
        )
        curve.append(
            {
                "period_offset": offset,
                "cohorts": len(cohorts),
                "customer_retention_pct": retained / customers * 100 if customers else None,
                "revenue_retention_pct": kept / base * 100 if base > 0 else None,
            }
        )

    unit = "çeyrek" if cohort_frequency == "quarter" else "yıl"
    summary = {
        "cohorts": len(rows),
        "customers": sum(row["customers"] for row in rows),
        "average_curve": curve,
    }
    notes = [
        f"Dönem birimi: {unit}. Son dönem ({_period_label(current, cohort_frequency)}) kısmi olabilir.",
        "İlk kohort, veri başlangıcından önce de müşteri olan firmaları içerebilir (sol sansür).",
    ]
    return envelope(
        {"summary": summary, "cohorts": rows},
        total_rows=len(rows),
        notes=notes,
        as_of=as_of.date().isoformat(),
        cohort_frequency=cohort_frequency,
    )


def main() -> None:
    run_server(mcp)


if __name__ == "__main__":
    main()
