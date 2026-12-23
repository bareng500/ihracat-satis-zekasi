"""Finans MCP sunucusu: ürün/müşteri marjları, maliyet yapısı, bütçe, alacaklar ve tahsilat tahmini."""

from typing import Literal

import numpy as np
import pandas as pd

from export_intel.data.metrics import AGING_BUCKETS, UNDATED_BUCKET, open_receivables, payment_delays
from export_intel.mcp_servers._common import (
    ExportMCPServer,
    apply_sales_filters,
    attach_labels,
    common_spellings,
    complete_periods,
    envelope,
    filter_values,
    margin_table,
    parse_date,
    records,
    resolve_dimensions,
    run_server,
    safe_ratio,
    sales_with_costs,
    sort_frame,
    store,
    unify_spellings,
)

mcp = ExportMCPServer(
    "finance",
    instructions=(
        "Finans ve maliyet muhasebesi verileri: ürün ve müşteri bazında brüt kâr ve katkı payı "
        "(lojistik dahil), birim maliyet yapısı, bütçe-gerçekleşme, alacak/tahsilat analizleri ve "
        "müşteri ödeme alışkanlığına dayalı tahsilat (nakit girişi) tahmini. Tutarlar USD cinsindendir."
    ),
)


def _with_labels(frame: pd.DataFrame, columns: list[str]) -> list[str]:
    """product_id / customer_id gruplamalarına okunabilir ad sütunlarını ekler."""
    extra = {
        "product_id": ["product_name", "product_category"],
        "customer_id": ["customer_name"],
    }
    result = list(columns)
    for key, labels in extra.items():
        if key in result:
            for label in labels:
                if label in frame.columns and label not in result:
                    result.insert(result.index(key) + 1, label)
    return result


def _first_row(frame: pd.DataFrame) -> dict:
    rows = records(frame, 1)
    return rows[0] if rows else {}


def _open_receivables(as_of: pd.Timestamp) -> pd.DataFrame:
    """``as_of`` tarihinde açık (tamamen tahsil edilmemiş) faturalar."""
    return open_receivables(store().table("receivables"), as_of)


def _as_of(value: str | None) -> pd.Timestamp:
    """Alacak analizinin tarihi; verilmezse bugün."""
    return parse_date(value, end=True).normalize() if value else pd.Timestamp.today().normalize()


def _attach_customers(frame: pd.DataFrame, countries: list[str] | None) -> pd.DataFrame:
    columns = ("customer_name", "country", "credit_limit_usd", "payment_terms_days")
    frame = attach_labels(frame, "customers", "customer_id", columns)
    return filter_values(frame, "country", countries)


@mcp.tool()
def get_product_margins(
    start_date: str | None = None,
    end_date: str | None = None,
    group_by: list[str] | None = None,
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
    product_ids: list[str] | None = None,
    include_logistics: bool = True,
    sort_by: str = "revenue_usd",
    ascending: bool = False,
    limit: int = 100,
) -> dict:
    """Ürün kârlılığı: ciro, SMM (COGS), brüt kâr ve marj %, lojistik maliyeti, katkı payı ve marj %,
    ortalama birim fiyat/maliyet, ciro payı.

    group_by varsayılanı ["product_id"]. Diğer seçenekler: product_category, country, customer_id,
    channel, incoterm, month, quarter, year (ör. ["product_category", "country"])."""
    frame = sales_with_costs(
        store(), start_date, end_date, countries, product_categories, product_ids, include_logistics=include_logistics
    )
    frame, columns = resolve_dimensions(frame, group_by or ["product_id"], "invoice_date")
    columns = _with_labels(frame, columns)
    table = sort_frame(margin_table(frame, columns), sort_by, ascending)

    notes: list[str] = []
    missing = int(frame["cost_source_missing"].sum()) if len(frame) else 0
    if missing:
        notes.append(f"{missing} satış satırında birim maliyet bulunamadı; bu satırların SMM'si 0 kabul edildi.")
    if include_logistics and not store().has("shipments"):
        notes.append("Sevkiyat tablosu bulunamadığı için lojistik maliyeti 0 kabul edildi.")

    return envelope(
        {"totals": _first_row(margin_table(frame, [])), "rows": records(table, limit)},
        total_rows=len(table),
        group_by=columns,
        notes=notes,
    )


@mcp.tool()
def get_customer_margins(
    start_date: str | None = None,
    end_date: str | None = None,
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
    sort_by: str = "contribution_margin_usd",
    ascending: bool = False,
    limit: int = 100,
) -> dict:
    """Müşteri kârlılığı (cost-to-serve dahil): müşteri bazında ciro, SMM, lojistik maliyeti,
    katkı payı, fatura sayısı ve kümülatif kâr katkısı (balina eğrisi). Özet bölümünde zarar eden
    müşteri sayısı ve en kârlı %20 müşterinin kâr payı yer alır."""
    frame = sales_with_costs(store(), start_date, end_date, countries, product_categories)
    columns = [c for c in ("customer_id", "customer_name", "country", "segment") if c in frame.columns]
    table = margin_table(frame, columns)
    invoices = frame.groupby("customer_id")["invoice_id"].nunique().rename("invoice_count")
    table = table.merge(invoices, left_on="customer_id", right_index=True, how="left")

    profit_column = "contribution_margin_usd" if "contribution_margin_usd" in table.columns else "gross_margin_usd"
    ranked = table.sort_values(profit_column, ascending=False).reset_index(drop=True)
    total_profit = ranked[profit_column].sum()
    ranked["cumulative_profit_pct"] = ranked[profit_column].cumsum() / total_profit * 100 if total_profit else np.nan
    top_n = max(1, int(np.ceil(len(ranked) * 0.2))) if len(ranked) else 0

    summary = {
        "customer_count": len(ranked),
        "loss_making_customers": int((ranked[profit_column] < 0).sum()),
        "loss_from_unprofitable_customers_usd": ranked.loc[ranked[profit_column] < 0, profit_column].sum(),
        "top_20pct_customer_profit_share_pct": (
            ranked[profit_column].head(top_n).sum() / total_profit * 100 if total_profit else None
        ),
        "peak_cumulative_profit_pct": ranked["cumulative_profit_pct"].max() if len(ranked) else None,
    }
    table = sort_frame(ranked, sort_by, ascending)
    return envelope({"summary": summary, "rows": records(table, limit)}, total_rows=len(table))


@mcp.tool()
def get_cost_structure(
    product_ids: list[str] | None = None,
    product_categories: list[str] | None = None,
    start_period: str | None = None,
    end_period: str | None = None,
    limit: int = 200,
) -> dict:
    """Ürün birim maliyet yapısı: hammadde, işçilik, genel üretim gideri ve ambalaj bileşenlerinin
    ortalama değerleri ve payları; dönem başı ile dönem sonu arasındaki birim maliyet değişimi.
    Dönemler YYYY-MM biçimindedir."""
    costs = store().table("product_costs")
    if start_period:
        costs = costs[costs["period"] >= str(parse_date(start_period).to_period("M"))]
    if end_period:
        costs = costs[costs["period"] <= str(parse_date(end_period, end=True).to_period("M"))]
    costs = attach_labels(costs, "products", "product_id", ("product_name", "product_category"))
    costs = filter_values(costs, "product_id", product_ids)
    costs = filter_values(costs, "product_category", product_categories)
    if costs.empty:
        return envelope([], total_rows=0, notes=["Seçilen filtrelerle maliyet kaydı bulunamadı."])

    components = [
        c
        for c in ("raw_material_cost_usd", "labor_cost_usd", "overhead_cost_usd", "packaging_cost_usd")
        if c in costs.columns
    ]
    label_columns = [c for c in ("product_id", "product_name", "product_category") if c in costs.columns]
    summary = costs.groupby(label_columns, dropna=False)[["unit_cost_usd", *components]].mean().reset_index()
    for component in components:
        summary[f"{component.replace('_usd', '')}_share_pct"] = (
            safe_ratio(summary[component], summary["unit_cost_usd"]) * 100
        )

    ordered = costs.sort_values("period")
    first = ordered.groupby("product_id").agg(first_period=("period", "first"), first_unit_cost_usd=("unit_cost_usd", "first"))
    last = ordered.groupby("product_id").agg(last_period=("period", "last"), last_unit_cost_usd=("unit_cost_usd", "last"))
    summary = summary.merge(first, left_on="product_id", right_index=True).merge(
        last, left_on="product_id", right_index=True
    )
    summary["unit_cost_change_pct"] = (
        safe_ratio(summary["last_unit_cost_usd"] - summary["first_unit_cost_usd"], summary["first_unit_cost_usd"]) * 100
    )
    summary = summary.sort_values("unit_cost_change_pct", ascending=False)
    return envelope(records(summary, limit), total_rows=len(summary), components=components)


@mcp.tool()
def get_budget_vs_actual(
    start_date: str,
    end_date: str,
    group_by: list[Literal["country", "product_category", "month", "quarter"]] | None = None,
    limit: int = 200,
) -> dict:
    """Bütçe/hedef ile gerçekleşen satışları karşılaştırır: hedef ciro, gerçekleşen ciro, sapma (USD ve %),
    gerçekleşme oranı; bütçede hedef marj varsa gerçekleşen brüt marj ile karşılaştırma. Bütçesi olmayan aylar
    karşılaştırmaya katılmaz ve notlarda belirtilir."""
    data_store = store()
    budget = data_store.table("budget")
    start, end = parse_date(start_date).normalize(), parse_date(end_date, end=True).normalize()
    start_month, end_month = start.to_period("M"), end.to_period("M")
    budget = budget[(budget["period"] >= str(start_month)) & (budget["period"] <= str(end_month))].copy()

    actual = sales_with_costs(data_store, start_date, end_date, include_logistics=False)
    actual["period"] = actual["period_month"]
    sales = data_store.sales()
    for column in ("country", "product_category"):
        # Bütçede 'ALMANYA', satışta 'Almanya' yazılması aynı pazarı iki satıra bölmesin.
        if column in budget.columns and column in sales.columns:
            spellings = common_spellings(sales[column])
            budget[column] = unify_spellings(budget[column], spellings)
            actual[column] = unify_spellings(actual[column], spellings)

    # Bütçesi olmayan ayın satışı toplamda kalırsa gerçekleşme oranı olduğundan yüksek çıkar (kpi ile aynı kural).
    budget_months = set(budget["period"].dropna())
    unbudgeted = actual[~actual["period"].isin(budget_months)]
    if not budget_months:
        totals = {
            "target_revenue_usd": None,
            "actual_revenue_usd": unbudgeted["net_amount_usd"].sum(),
            "achievement_pct": None,
        }
        return envelope(
            {"totals": totals, "rows": []}, total_rows=0, notes=["Seçilen dönem için bütçe hedefi bulunamadı."]
        )
    actual = actual[actual["period"].isin(budget_months)].copy()

    # Bütçe tam aylar için yazılır; satışların tam kapsamadığı aylar gerçekleşmeyi olduğundan düşük gösterir.
    last_complete = complete_periods(sales["invoice_date"], "M", None, end_date).last
    incomplete = [start_month] if start > start_month.start_time else []
    incomplete += [month for month in pd.period_range(last_complete + 1, end_month, freq="M") if month not in incomplete]
    incomplete = [month for month in incomplete if str(month) in budget_months]
    notes: list[str] = []
    months = pd.period_range(start_month, end_month, freq="M").astype(str)
    if missing := [month for month in months if month not in budget_months]:
        notes.append(
            f"Bütçesi olmayan aylar karşılaştırmaya katılmadı: {', '.join(missing)} "
            f"(bu aylardaki satış: {unbudgeted['net_amount_usd'].sum():,.0f} USD)."
        )
    if incomplete:
        notes.append(
            f"Satış verisi şu ayları tam kapsamıyor: {', '.join(str(month) for month in incomplete)}. Bütçe tam ay "
            "olduğundan bu aylarda gerçekleşme oranı olduğundan düşük görünür."
        )

    dimensions: list[str] = []
    for item in group_by or []:
        if item == "month":
            dimensions.append("period")
        elif item == "quarter":
            for frame in (budget, actual):
                frame["quarter"] = pd.PeriodIndex(frame["period"], freq="M").asfreq("Q").astype(str)
            dimensions.append("quarter")
        else:
            if item not in budget.columns:
                raise ValueError(f"Bütçe tablosunda '{item}' sütunu yok; bu boyutta karşılaştırma yapılamaz.")
            dimensions.append(item)

    if "target_margin_pct" in budget.columns:
        budget["_target_margin_value"] = budget["target_revenue_usd"] * budget["target_margin_pct"] / 100

    def _group(frame: pd.DataFrame, spec: dict[str, tuple[str, str]]) -> pd.DataFrame:
        if dimensions:
            return frame.groupby(dimensions, dropna=False).agg(**spec).reset_index()
        return frame.assign(_scope="Toplam").groupby("_scope").agg(**spec).reset_index(drop=True)

    budget_spec = {"target_revenue_usd": ("target_revenue_usd", "sum")}
    if "_target_margin_value" in budget.columns:
        budget_spec["target_margin_value_usd"] = ("_target_margin_value", "sum")
    budget_grouped = _group(budget, budget_spec)
    actual_grouped = _group(actual, {"actual_revenue_usd": ("net_amount_usd", "sum"), "actual_cogs_usd": ("cogs_usd", "sum")})

    if dimensions:
        merged = budget_grouped.merge(actual_grouped, on=dimensions, how="outer")
    else:
        merged = pd.concat([budget_grouped, actual_grouped], axis=1)
    merged = merged.fillna({"target_revenue_usd": 0, "actual_revenue_usd": 0, "actual_cogs_usd": 0})

    merged["variance_usd"] = merged["actual_revenue_usd"] - merged["target_revenue_usd"]
    merged["achievement_pct"] = safe_ratio(merged["actual_revenue_usd"], merged["target_revenue_usd"]) * 100
    merged["actual_gross_margin_pct"] = (
        safe_ratio(merged["actual_revenue_usd"] - merged["actual_cogs_usd"], merged["actual_revenue_usd"]) * 100
    )
    if "target_margin_value_usd" in merged.columns:
        merged["target_margin_pct"] = safe_ratio(merged["target_margin_value_usd"], merged["target_revenue_usd"]) * 100
        merged = merged.drop(columns=["target_margin_value_usd"])
    merged = merged.drop(columns=["actual_cogs_usd"]).sort_values("variance_usd")

    totals = {
        "target_revenue_usd": merged["target_revenue_usd"].sum(),
        "actual_revenue_usd": merged["actual_revenue_usd"].sum(),
    }
    totals["achievement_pct"] = (
        totals["actual_revenue_usd"] / totals["target_revenue_usd"] * 100 if totals["target_revenue_usd"] else None
    )
    return envelope(
        {"totals": totals, "rows": records(merged, limit)}, total_rows=len(merged), group_by=dimensions, notes=notes
    )


@mcp.tool()
def get_receivables_aging(
    as_of_date: str | None = None,
    customer_ids: list[str] | None = None,
    countries: list[str] | None = None,
    limit: int = 100,
) -> dict:
    """Alacak yaşlandırma raporu: belirtilen tarihte açık alacakların vade dilimlerine
    (vadesi gelmemiş, 1-30, 31-60, 61-90, 90+ gün) göre müşteri bazında dağılımı, vadesi geçmiş tutar
    ve kredi limiti kullanım oranı. as_of_date verilmezse bugün kullanılır."""
    as_of = _as_of(as_of_date)
    receivables = _open_receivables(as_of)
    receivables = filter_values(receivables, "customer_id", customer_ids)
    receivables = _attach_customers(receivables, countries)
    if receivables.empty:
        return envelope({"totals_by_bucket": {}, "rows": []}, total_rows=0, as_of=as_of.date().isoformat())

    pivot = receivables.pivot_table(
        index="customer_id", columns="aging_bucket", values="open_usd", aggfunc="sum", fill_value=0
    )
    has_undated = bool((receivables["aging_bucket"] == UNDATED_BUCKET).any())
    buckets = [*AGING_BUCKETS, UNDATED_BUCKET] if has_undated else AGING_BUCKETS
    pivot = pivot.reindex(columns=buckets, fill_value=0).reset_index()
    # Ad ve ülke sonradan eklenir; gruplama anahtarı olsalardı müşteri ana verisinde bulunmayan müşteriler düşerdi.
    for position, label in enumerate(("customer_name", "country"), start=1):
        if label in receivables.columns:
            labels = receivables.groupby("customer_id")[label].first()
            pivot.insert(min(position, len(pivot.columns)), label, pivot["customer_id"].map(labels))
    pivot["total_open_usd"] = pivot[buckets].sum(axis=1)
    pivot["overdue_usd"] = pivot[AGING_BUCKETS[1:]].sum(axis=1)
    pivot["overdue_ratio_pct"] = safe_ratio(pivot["overdue_usd"], pivot["total_open_usd"]) * 100
    max_overdue = receivables.groupby("customer_id")["days_overdue"].max().rename("max_days_overdue")
    pivot = pivot.merge(max_overdue, left_on="customer_id", right_index=True, how="left")
    if "credit_limit_usd" in receivables.columns:
        limits = receivables.groupby("customer_id")["credit_limit_usd"].first()
        pivot["credit_limit_usd"] = pivot["customer_id"].map(limits)
        pivot["credit_utilization_pct"] = safe_ratio(pivot["total_open_usd"], pivot["credit_limit_usd"]) * 100
    pivot = pivot.sort_values("overdue_usd", ascending=False)

    totals = receivables.groupby("aging_bucket")["open_usd"].sum().reindex(buckets, fill_value=0).to_dict()
    totals["total_open_usd"] = float(receivables["open_usd"].sum())
    return envelope(
        {"totals_by_bucket": totals, "rows": records(pivot, limit)},
        total_rows=len(pivot),
        as_of=as_of.date().isoformat(),
    )


@mcp.tool()
def get_payment_behavior(
    start_date: str | None = None,
    end_date: str | None = None,
    customer_ids: list[str] | None = None,
    countries: list[str] | None = None,
    limit: int = 100,
) -> dict:
    """Tahsilat davranışı: müşteri bazında ortalama ödeme süresi, ortalama gecikme günü, geç ödeme
    oranı, en uzun gecikme; dönem için yaklaşık DSO (gün satış alacağı)."""
    receivables = store().table("receivables")
    receivables = filter_values(receivables, "customer_id", customer_ids)
    receivables = _attach_customers(receivables, countries)
    period = apply_sales_filters(receivables, start_date, end_date)

    paid = period[period["paid_date"].notna()].copy() if "paid_date" in period.columns else period.iloc[0:0].copy()
    if not paid.empty:
        paid["days_to_pay"] = (paid["paid_date"] - paid["invoice_date"]).dt.days
        paid["days_late"] = (paid["paid_date"] - paid["due_date"]).dt.days.clip(lower=0)
        paid["is_late"] = paid["paid_date"] > paid["due_date"]
        label_columns = [c for c in ("customer_id", "customer_name", "country", "payment_terms_days") if c in paid.columns]
        behavior = (
            paid.groupby(label_columns, dropna=False)
            .agg(
                paid_invoices=("invoice_id", "nunique"),
                paid_amount_usd=("amount_usd", "sum"),
                avg_days_to_pay=("days_to_pay", "mean"),
                avg_days_late=("days_late", "mean"),
                max_days_late=("days_late", "max"),
                late_ratio=("is_late", "mean"),
            )
            .reset_index()
        )
        behavior["late_ratio_pct"] = behavior.pop("late_ratio") * 100
        behavior = behavior.sort_values("avg_days_late", ascending=False)
    else:
        behavior = pd.DataFrame()

    dso = None
    if end_date and start_date and not period.empty:
        end = parse_date(end_date, end=True).normalize()
        open_at_end = _open_receivables(end)
        open_at_end = open_at_end[open_at_end["invoice_id"].isin(receivables["invoice_id"])]
        invoiced = period["amount_usd"].sum()
        days = max((end - parse_date(start_date).normalize()).days + 1, 1)
        dso = float(open_at_end["open_usd"].sum() / invoiced * days) if invoiced else None

    return envelope(
        {"dso_days": dso, "rows": records(behavior, limit)},
        total_rows=len(behavior),
        period=f"{start_date or 'başlangıç'} → {end_date or 'son'}",
    )


def _collection_periods(
    as_of: pd.Timestamp, frequency: str, horizon: int
) -> tuple[list[str], list[pd.Timestamp], list[pd.Timestamp]]:
    """Tahsilat takviminin dönem etiketleri ile başlangıç/bitiş tarihleri (``as_of`` ertesi günden itibaren)."""
    first_day = as_of + pd.Timedelta(days=1)
    if frequency == "week":
        starts = [first_day + pd.Timedelta(days=7 * i) for i in range(horizon)]
        ends = [as_of + pd.Timedelta(days=7 * (i + 1)) for i in range(horizon)]
        return [f"Hafta {i + 1}" for i in range(horizon)], starts, ends
    periods = [first_day.to_period("M") + i for i in range(horizon)]
    starts = [max(period.start_time, first_day) for period in periods]
    ends = [period.end_time.normalize() for period in periods]
    return [str(period) for period in periods], starts, ends


def _collection_bucket(expected: pd.Series, as_of: pd.Timestamp, frequency: str) -> pd.Series:
    """Beklenen tahsilat tarihinin takvimdeki dönem sırası (0'dan başlar); tarihi geçmişse veya yoksa NaN."""
    days_ahead = (expected - as_of).dt.days
    if frequency == "week":
        index = np.ceil(days_ahead / 7) - 1
    else:
        first_month = (as_of + pd.Timedelta(days=1)).to_period("M")
        index = (expected.dt.year - first_month.year) * 12 + (expected.dt.month - first_month.month)
    return index.where(days_ahead > 0)


@mcp.tool()
def get_collection_forecast(
    as_of_date: str | None = None,
    frequency: Literal["week", "month"] = "week",
    horizon_periods: int = 12,
    history_months: int = 12,
    customer_ids: list[str] | None = None,
    countries: list[str] | None = None,
    limit: int = 50,
) -> dict:
    """Tahsilat (nakit girişi) tahmini: as_of_date itibarıyla açık alacakların ne zaman tahsil edileceğini
    müşterinin geçmiş ödeme alışkanlığına göre öngörür. Beklenen tarih = vade tarihi + müşterinin son
    history_months ayda tahsil edilen faturalarındaki tutar ağırlıklı ortalama gecikmesi (erken ödeme negatif;
    tahsilat geçmişi olmayan müşteride 0 gün). Haftalık (as_of_date ertesi günden itibaren 7 günlük dilimler)
    veya aylık takvim, müşteri bazında beklenen tahsilatlar ve özet döner. Beklenen tarihi geçtiği hâlde tahsil
    edilmemiş alacaklar takvime alınmaz, 'Beklenen tarihi geçmiş' olarak ayrıca raporlanır (tahsilatı belirsiz).
    as_of_date verilmezse bugün kullanılır."""
    if frequency not in ("week", "month"):
        raise ValueError("Geçersiz frequency. Seçenekler: week, month")
    if not 1 <= horizon_periods <= 104:
        raise ValueError("horizon_periods 1 ile 104 arasında olmalıdır.")
    if history_months < 1:
        raise ValueError("history_months en az 1 olmalıdır.")

    as_of = _as_of(as_of_date)
    labels, starts, ends = _collection_periods(as_of, frequency, horizon_periods)
    open_items = filter_values(_open_receivables(as_of), "customer_id", customer_ids)
    open_items = _attach_customers(open_items, countries)

    delays = payment_delays(store().table("receivables"), as_of, history_months)
    open_items["avg_delay_days"] = open_items["customer_id"].map(delays)
    open_items["has_payment_history"] = open_items["avg_delay_days"].notna()
    open_items["avg_delay_days"] = open_items["avg_delay_days"].fillna(0.0)
    open_items["expected_date"] = open_items["due_date"] + pd.to_timedelta(open_items["avg_delay_days"].round(), unit="D")
    bucket = _collection_bucket(open_items["expected_date"], as_of, frequency)
    open_items["collection_status"] = np.select(
        [open_items["expected_date"].isna(), bucket.isna(), bucket < horizon_periods],
        ["Tarihsiz", "Beklenen tarihi geçmiş", "Ufuk içinde"],
        default="Ufuk sonrası",
    )

    in_horizon = open_items[open_items["collection_status"] == "Ufuk içinde"]
    in_horizon_bucket = bucket.loc[in_horizon.index].astype(int)
    amounts = in_horizon["open_usd"].groupby(in_horizon_bucket).sum()
    counts = in_horizon["invoice_id"].groupby(in_horizon_bucket).nunique()
    schedule = pd.DataFrame(
        {
            "period": labels,
            "start_date": [day.date().isoformat() for day in starts],
            "end_date": [day.date().isoformat() for day in ends],
            "expected_collection_usd": [float(amounts.get(i, 0.0)) for i in range(horizon_periods)],
            "invoice_count": [int(counts.get(i, 0)) for i in range(horizon_periods)],
        }
    )
    schedule["cumulative_usd"] = schedule["expected_collection_usd"].cumsum()

    by_status = open_items.groupby("collection_status")["open_usd"].sum()
    summary = {
        "total_open_usd": float(open_items["open_usd"].sum()),
        "expected_in_horizon_usd": float(by_status.get("Ufuk içinde", 0.0)),
        "beyond_horizon_usd": float(by_status.get("Ufuk sonrası", 0.0)),
        "past_expected_date_usd": float(by_status.get("Beklenen tarihi geçmiş", 0.0)),
        "undated_usd": float(by_status.get("Tarihsiz", 0.0)),
        "customers": int(open_items["customer_id"].nunique()),
        "customers_without_payment_history": int(
            open_items.loc[~open_items["has_payment_history"], "customer_id"].nunique()
        ),
    }

    customers = pd.DataFrame()
    if not open_items.empty:
        for status_name, column in (
            ("Ufuk içinde", "expected_in_horizon_usd"),
            ("Beklenen tarihi geçmiş", "past_expected_date_usd"),
        ):
            open_items[column] = open_items["open_usd"].where(open_items["collection_status"] == status_name, 0.0)
        label_columns = [c for c in ("customer_id", "customer_name", "country") if c in open_items.columns]
        customers = (
            open_items.groupby(label_columns, dropna=False)
            .agg(
                open_usd=("open_usd", "sum"),
                expected_in_horizon_usd=("expected_in_horizon_usd", "sum"),
                past_expected_date_usd=("past_expected_date_usd", "sum"),
                avg_delay_days=("avg_delay_days", "first"),
                has_payment_history=("has_payment_history", "first"),
                earliest_expected_date=("expected_date", "min"),
            )
            .reset_index()
            .sort_values("open_usd", ascending=False)
        )

    notes = ["Beklenen tarih = vade tarihi + müşterinin tutar ağırlıklı ortalama ödeme gecikmesi."]
    if summary["customers_without_payment_history"]:
        notes.append(
            f"{summary['customers_without_payment_history']} müşterinin son {history_months} ayda tahsilat "
            "geçmişi yok; bu müşterilerin vade tarihinde ödeyeceği varsayıldı."
        )
    if summary["past_expected_date_usd"] > 0:
        notes.append("Beklenen tarihi geçmiş alacaklar takvime alınmadı; tahsilatları belirsizdir.")
    return envelope(
        {"summary": summary, "schedule": records(schedule, None), "customers": records(customers, limit)},
        total_rows=len(customers),
        notes=notes,
        as_of=as_of.date().isoformat(),
        frequency=frequency,
        history_months=history_months,
    )


def main() -> None:
    run_server(mcp)


if __name__ == "__main__":
    main()
