"""Model çağrısı yapmadan veri dizininden temel yönetim göstergelerini (KPI) hesaplar.

``export-intel kpi`` komutu bu modülü kullanır. Hesaplar MCP sunucularıyla aynı yardımcıları (``sales_with_costs``,
``margin_table``, ``open_receivables``) kullandığı için panodaki rakamlar ajan raporlarındaki rakamlarla tutarlıdır.

Karşılaştırma dönemi, analiz döneminin bir yıl öncesidir (ihracatta mevsimsellik nedeniyle yıllık karşılaştırma
ardışık dönem karşılaştırmasından daha anlamlıdır).
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from export_intel.data.filters import apply_sales_filters, as_list, collect_filter_notes, filter_dates, filter_values
from export_intel.data.metrics import margin_table, open_receivables, pct_change, sales_with_costs
from export_intel.data.periods import past_dates
from export_intel.data.store import DataStore

__all__ = ["KPI", "KPISnapshot", "compute_kpis", "resolve_period"]


def _num(value: Any) -> float | None:
    """Sayıyı JSON uyumlu ``float``'a çevirir; NaN, sonsuz ve boş değerler ``None`` olur."""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) or math.isinf(number) else number


@dataclass
class KPI:
    """Tek bir gösterge: bu dönemin ve önceki yılın aynı döneminin değeri."""

    key: str
    label: str
    group: str
    unit: str  # "USD", "%", "adet", "gün", "puan"
    value: float | None
    previous: float | None = None
    #: Artışın olumlu (True), olumsuz (False) ya da nötr (None) olduğu.
    higher_is_better: bool | None = True

    def __post_init__(self) -> None:
        self.value = _num(self.value)
        self.previous = _num(self.previous)

    @property
    def change(self) -> float | None:
        """Önceki döneme göre değişim: oran (%) göstergelerinde puan farkı, diğerlerinde yüzde değişim."""
        if self.value is None or self.previous is None:
            return None
        if self.unit == "%":
            return self.value - self.previous
        return pct_change(self.value, self.previous)

    @property
    def change_unit(self) -> str:
        return "puan" if self.unit == "%" else "%"

    @property
    def trend(self) -> str | None:
        """Değişimin yorumu: ``"olumlu"``, ``"olumsuz"`` veya ``None`` (nötr gösterge / değişim yok)."""
        change = self.change
        if change is None or abs(change) < 1e-9 or self.higher_is_better is None:
            return None
        return "olumlu" if (change > 0) == self.higher_is_better else "olumsuz"

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "group": self.group,
            "unit": self.unit,
            "value": self.value,
            "previous": self.previous,
            "change": _num(self.change),
            "change_unit": self.change_unit,
            "trend": self.trend,
        }


@dataclass
class KPISnapshot:
    """Bir dönemin gösterge panosu."""

    data_dir: str
    start_date: date
    end_date: date
    previous_start_date: date
    previous_end_date: date
    filters: dict[str, list[str]] = field(default_factory=dict)
    kpis: list[KPI] = field(default_factory=list)
    top_countries: list[dict[str, Any]] = field(default_factory=list)
    top_customers: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def kpi(self, key: str) -> KPI | None:
        return next((item for item in self.kpis if item.key == key), None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "data_dir": self.data_dir,
            "period": {"start_date": self.start_date.isoformat(), "end_date": self.end_date.isoformat()},
            "previous_period": {
                "start_date": self.previous_start_date.isoformat(),
                "end_date": self.previous_end_date.isoformat(),
            },
            "filters": self.filters,
            "kpis": [item.to_dict() for item in self.kpis],
            "top_countries": self.top_countries,
            "top_customers": self.top_customers,
            "notes": self.notes,
        }


def resolve_period(
    sales: pd.DataFrame, start_date: date | None, end_date: date | None, months: int = 12
) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Analiz dönemini belirler.

    Tarih verilmezse dönem, verideki son fatura tarihinde biter ve son ``months`` takvim ayını kapsar. Son ay
    kısmi olabilir; önceki yılın aynı dönemi de aynı gün sınırlarıyla alındığı için karşılaştırma adildir.
    """
    if (start_date is None) != (end_date is None):
        raise ValueError("Başlangıç ve bitiş tarihi birlikte verilmelidir.")
    if start_date is not None and end_date is not None:
        start, end = pd.Timestamp(start_date), pd.Timestamp(end_date)
        if start > end:
            raise ValueError("Başlangıç tarihi bitiş tarihinden sonra olamaz.")
        return start, end
    if not 1 <= months <= 120:
        raise ValueError("Ay sayısı 1 ile 120 arasında olmalıdır.")
    last = past_dates(sales["invoice_date"]).max()
    if pd.isna(last):
        raise ValueError("Seçilen filtrelerle tarihli satış bulunamadı.")
    end = last.normalize()
    start = (end.to_period("M") - (months - 1)).start_time
    return start, end


# ---------------------------------------------------------------------------
# Hesaplama blokları
# ---------------------------------------------------------------------------


def _iso(value: pd.Timestamp) -> str:
    return value.date().isoformat()


def _sales_figures(frame: pd.DataFrame) -> dict[str, float | None]:
    revenue = float(frame["net_amount_usd"].sum())
    invoices = int(frame["invoice_id"].nunique())
    figures: dict[str, float | None] = {
        "revenue_usd": revenue,
        "invoice_count": invoices,
        "active_customers": int(frame["customer_id"].nunique()),
        "avg_invoice_value_usd": revenue / invoices if invoices else None,
        "countries": int(frame["country"].nunique()),
        "discount_rate_pct": None,
    }
    if "discount_usd" in frame.columns:
        discount = float(frame["discount_usd"].fillna(0).sum())
        gross = revenue + discount
        figures["discount_rate_pct"] = discount / gross * 100 if gross else None
    return figures


def _concentration(frame: pd.DataFrame) -> dict[str, float | None]:
    totals = frame.groupby("customer_id")["net_amount_usd"].sum().sort_values(ascending=False)
    total = float(totals.sum())
    if total <= 0:
        return {"top5_customer_share_pct": None, "customer_hhi": None}
    shares = totals / total * 100
    return {"top5_customer_share_pct": float(shares.head(5).sum()), "customer_hhi": float((shares**2).sum())}


def _margins(store: DataStore, start: str, end: str, countries: list[str], categories: list[str]) -> dict[str, Any]:
    frame = sales_with_costs(store, start, end, countries, categories, include_logistics=store.has("shipments"))
    if frame.empty:
        return {}
    row = margin_table(frame, []).iloc[0]
    result: dict[str, Any] = {
        "gross_margin_usd": row["gross_margin_usd"],
        "gross_margin_pct": row["gross_margin_pct"],
        "lines_without_cost": int(row["lines_without_cost"]),
        "lines": len(frame),
    }
    if "contribution_margin_pct" in row.index:
        result["contribution_margin_pct"] = row["contribution_margin_pct"]
    return result


def _budget(
    store: DataStore,
    sales: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    countries: list[str],
    categories: list[str],
) -> tuple[dict[str, float] | None, str | None]:
    """Dönemin bütçe hedefi ve aynı günlere düşen gerçekleşen ciro.

    Dönem bir ayın yalnızca bir kısmını kapsıyorsa o ayın hedefi gün oranında alınır. Bütçesi olmayan aylar
    karşılaştırmaya katılmaz.
    """
    budget = store.table("budget")
    for column, wanted in (("country", countries), ("product_category", categories)):
        if wanted:
            if column not in budget.columns:
                return None, (
                    f"Bütçe tablosunda '{column}' sütunu olmadığı için filtreli bütçe gerçekleşmesi hesaplanamadı."
                )
            budget = filter_values(budget, column, wanted)

    target = actual = 0.0
    missing: list[str] = []
    for period in pd.period_range(start.to_period("M"), end.to_period("M"), freq="M"):
        rows = budget[budget["period"] == str(period)]
        if rows.empty:
            missing.append(str(period))
            continue
        window_start = max(period.start_time, start)
        window_end = min(period.end_time.normalize(), end)
        fraction = ((window_end - window_start).days + 1) / period.days_in_month
        target += float(rows["target_revenue_usd"].sum()) * fraction
        window_sales = filter_dates(sales, "invoice_date", _iso(window_start), _iso(window_end))
        actual += float(window_sales["net_amount_usd"].sum())
    if target <= 0:
        return None, None
    note = f"Bütçesi olmayan aylar karşılaştırmaya katılmadı: {', '.join(missing)}." if missing else None
    return {"target_usd": target, "actual_usd": actual, "achievement_pct": actual / target * 100}, note


def _receivables(receivables: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> dict[str, float | None]:
    open_items = open_receivables(receivables, end)
    total_open = float(open_items["open_usd"].sum())
    overdue = float(open_items.loc[open_items["days_overdue"] > 0, "open_usd"].sum())
    invoiced = float(filter_dates(receivables, "invoice_date", _iso(start), _iso(end))["amount_usd"].sum())
    days = (end - start).days + 1
    return {
        "open_receivables_usd": total_open,
        "overdue_ratio_pct": overdue / total_open * 100 if total_open else None,
        "overdue_90_usd": float(open_items.loc[open_items["days_overdue"] > 90, "open_usd"].sum()),
        "dso_days": total_open / invoiced * days if invoiced else None,
    }


def _top_entities(
    current: pd.DataFrame, previous: pd.DataFrame | None, column: str, labels: tuple[str, ...], top_n: int
) -> list[dict[str, Any]]:
    """En yüksek cirolu varlıklar; ``previous`` verilirse önceki yılın aynı dönemiyle karşılaştırılır."""
    totals = current.groupby(column)["net_amount_usd"].sum().sort_values(ascending=False)
    grand_total = float(totals.sum())
    previous_totals = previous.groupby(column)["net_amount_usd"].sum() if previous is not None else None
    rows = []
    for key, revenue in totals.head(top_n).items():
        row: dict[str, Any] = {column: str(key)}
        for label in labels:
            if label in current.columns:
                values = current.loc[current[column] == key, label].dropna()
                row[label] = str(values.iloc[0]) if not values.empty else None
        before = _num(previous_totals.get(key, 0.0)) if previous_totals is not None else None
        row.update(
            {
                "revenue_usd": _num(revenue),
                "share_pct": _num(revenue / grand_total * 100) if grand_total else None,
                "previous_revenue_usd": before,
                "change_pct": _num(pct_change(float(revenue), before)) if before else None,
            }
        )
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# Ana fonksiyon
# ---------------------------------------------------------------------------


def compute_kpis(
    data: DataStore | str | Path,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    months: int = 12,
    countries: Iterable[str] | str | None = None,
    product_categories: Iterable[str] | str | None = None,
    top_n: int = 5,
) -> KPISnapshot:
    """Veri dizininden (veya hazır bir ``DataStore``'dan) gösterge panosunu hesaplar.

    ``sales`` tablosu zorunludur; diğer tablolar (maliyet, sevkiyat, bütçe, alacak) yoksa ilgili göstergeler
    atlanır ve gerekiyorsa nedeni ``notes`` alanında belirtilir.

    Raises:
        LookupError: ``sales`` tablosu bulunamadığında (``DataNotAvailableError``).
        ValueError: Zorunlu sütun eksik, filtrelerle satış yok veya dönem geçersiz olduğunda.
    """
    store = data if isinstance(data, DataStore) else DataStore(Path(data))
    country_list, category_list = as_list(countries), as_list(product_categories)
    with collect_filter_notes() as unmatched:
        all_sales = apply_sales_filters(store.sales(), countries=country_list, product_categories=category_list)
    all_sales = all_sales[all_sales["invoice_date"].notna()]
    if all_sales.empty:
        raise ValueError(" ".join(["Seçilen filtrelerle satış bulunamadı.", *unmatched]))

    # Dönem sonu filtrelenmemiş veriden alınır: satışı durmuş bir ülkede dönem son satışa çekilirse durgunluk gizlenir.
    start, end = resolve_period(store.sales(), start_date, end_date, months)
    previous_start, previous_end = start - pd.DateOffset(years=1), end - pd.DateOffset(years=1)
    current = filter_dates(all_sales, "invoice_date", _iso(start), _iso(end))
    previous = filter_dates(all_sales, "invoice_date", _iso(previous_start), _iso(previous_end))

    snapshot = KPISnapshot(
        data_dir=str(store.data_dir),
        start_date=start.date(),
        end_date=end.date(),
        previous_start_date=previous_start.date(),
        previous_end_date=previous_end.date(),
        filters={"countries": country_list, "product_categories": category_list},
    )
    notes = snapshot.notes
    notes.extend(unmatched)
    data_start = all_sales["invoice_date"].min()
    has_previous = bool(data_start <= previous_end)
    if current.empty:
        notes.append("Seçilen dönemde satış yok.")
    if not has_previous:
        notes.append("Önceki yılın aynı dönemine ait satış verisi yok; karşılaştırma yapılamadı.")
    elif data_start > previous_start:
        notes.append(
            f"Satış verisi {data_start.date().isoformat()} tarihinde başlıyor; önceki dönem eksik olduğu için "
            "karşılaştırmalar dikkatle yorumlanmalı."
        )

    def add(
        key: str, label: str, group: str, unit: str, value: Any, prior: Any = None, better: bool | None = True
    ) -> None:
        snapshot.kpis.append(KPI(key, label, group, unit, value, prior if has_previous else None, better))

    # --- Satış
    sales_now, sales_before = _sales_figures(current), _sales_figures(previous)
    for key, label, unit in (
        ("revenue_usd", "Net satış", "USD"),
        ("invoice_count", "Fatura sayısı", "adet"),
        ("active_customers", "Aktif müşteri", "adet"),
    ):
        add(key, label, "Satış", unit, sales_now[key], sales_before[key])

    first_purchase = all_sales.groupby("customer_id")["invoice_date"].min()
    new_now: int | None = int(first_purchase.between(start, end + pd.Timedelta(days=1), inclusive="left").sum())
    new_before: int | None = int(
        first_purchase.between(previous_start, previous_end + pd.Timedelta(days=1), inclusive="left").sum()
    )
    if data_start >= start:
        notes.append("Dönem öncesine ait satış geçmişi olmadığı için yeni müşteri sayısı hesaplanamadı.")
        new_now = None
    if data_start >= previous_start:
        new_before = None
    add("new_customers", "Yeni müşteri", "Satış", "adet", new_now, new_before)

    for key, label, unit in (
        ("avg_invoice_value_usd", "Ortalama fatura tutarı", "USD"),
        ("countries", "Satış yapılan ülke", "adet"),
    ):
        add(key, label, "Satış", unit, sales_now[key], sales_before[key])
    if sales_now["discount_rate_pct"] is not None:
        add(
            "discount_rate_pct", "İskonto oranı", "Satış", "%",
            sales_now["discount_rate_pct"], sales_before["discount_rate_pct"], better=False,
        )

    # --- Kârlılık
    has_costs = store.has("product_costs") or "standard_cost_usd" in all_sales.columns
    if not has_costs:
        notes.append("Maliyet verisi (product_costs veya products.standard_cost_usd) olmadığı için marj hesaplanmadı.")
    elif not current.empty:
        margin_now = _margins(store, _iso(start), _iso(end), country_list, category_list)
        margin_before: dict[str, Any] = {}
        if has_previous and not previous.empty:
            margin_before = _margins(store, _iso(previous_start), _iso(previous_end), country_list, category_list)
        margin_items = [("gross_margin_usd", "Brüt kâr", "USD"), ("gross_margin_pct", "Brüt marj", "%")]
        if "contribution_margin_pct" in margin_now:
            margin_items.append(("contribution_margin_pct", "Katkı marjı (lojistik sonrası)", "%"))
        for key, label, unit in margin_items:
            add(key, label, "Kârlılık", unit, margin_now.get(key), margin_before.get(key))
        if margin_now.get("lines_without_cost"):
            notes.append(
                f"{margin_now['lines_without_cost']} / {margin_now['lines']} satış satırında birim maliyet yok; "
                "bu satırların maliyeti 0 sayıldığından marj olduğundan yüksek görünebilir."
            )

    # --- Bütçe
    if store.has("budget"):
        budget_now, note = _budget(store, current, start, end, country_list, category_list)
        budget_before: dict[str, float] = {}
        if has_previous:
            budget_before = _budget(store, previous, previous_start, previous_end, country_list, category_list)[0] or {}
        if note:
            notes.append(note)
        if budget_now is not None:
            add(
                "budget_target_usd", "Bütçe hedefi", "Bütçe", "USD",
                budget_now["target_usd"], budget_before.get("target_usd"), better=None,
            )
            add(
                "budget_achievement_pct", "Bütçe gerçekleşme", "Bütçe", "%",
                budget_now["achievement_pct"], budget_before.get("achievement_pct"),
            )
        elif note is None:
            notes.append("Analiz dönemi için bütçe hedefi bulunamadı.")

    # --- Alacak
    if store.has("receivables"):
        receivables = store.table("receivables")
        if country_list or category_list:
            receivables = receivables[receivables["invoice_id"].isin(all_sales["invoice_id"])]
            notes.append("Alacak göstergeleri, filtrelerle eşleşen satışların faturalarını kapsar.")
        receivables_now = _receivables(receivables, start, end)
        receivables_before = _receivables(receivables, previous_start, previous_end) if has_previous else {}
        for key, label, unit, better in (
            ("open_receivables_usd", "Açık alacak (dönem sonu)", "USD", None),
            ("overdue_ratio_pct", "Vadesi geçmiş oranı", "%", False),
            ("overdue_90_usd", "90+ gün gecikmiş alacak", "USD", False),
            ("dso_days", "DSO (gün satış alacağı)", "gün", False),
        ):
            add(key, label, "Alacak", unit, receivables_now[key], receivables_before.get(key), better=better)

    # --- Yoğunlaşma
    concentration_now, concentration_before = _concentration(current), _concentration(previous)
    for key, label, unit in (
        ("top5_customer_share_pct", "İlk 5 müşterinin payı", "%"),
        ("customer_hhi", "Müşteri yoğunlaşması (HHI)", "puan"),
    ):
        add(key, label, "Yoğunlaşma", unit, concentration_now[key], concentration_before[key], better=False)

    comparison = previous if has_previous else None
    notes.extend(store.reading_notes())
    snapshot.top_countries = _top_entities(current, comparison, "country", (), top_n)
    snapshot.top_customers = _top_entities(current, comparison, "customer_id", ("customer_name", "country"), top_n)
    return snapshot
