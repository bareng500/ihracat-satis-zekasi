"""Analitik motoru MCP sunucusu: satış tahmini, mevsimsellik, anomali tespiti, fiyat esnekliği,
senaryo simülasyonu, yoğunlaşma (konsantrasyon) analizi ve ABC-XYZ portföy sınıflaması."""

import warnings
from typing import Literal

import numpy as np
import pandas as pd
from statsmodels.tsa.holtwinters import ExponentialSmoothing

from export_intel.mcp_servers._common import (
    ExportMCPServer,
    PeriodWindow,
    apply_sales_filters,
    as_list,
    common_spellings,
    complete_periods,
    envelope,
    match_key,
    match_keys,
    note_unmatched,
    past_dates,
    records,
    run_server,
    safe_ratio,
    sales_with_costs,
    store,
)

mcp = ExportMCPServer(
    "analytics",
    instructions=(
        "İstatistiksel analiz araçları: Holt-Winters tabanlı satış tahmini (%80 güven aralığı ve geri test "
        "MAPE), aylık mevsimsellik endeksleri, robust z-skoru ile anomali tespiti, log-log regresyonla "
        "fiyat esnekliği, fiyat/hacim/maliyet/navlun/kur şoku senaryoları, HHI yoğunlaşma analizi ve "
        "ürün portföyünün ABC-XYZ (ciro payı × talep istikrarı) sınıflaması."
    ),
)

SEASON_LENGTH = {"month": 12, "quarter": 4}
FREQ_CODE = {"month": "M", "quarter": "Q"}
METRIC_COLUMN = {"revenue_usd": "net_amount_usd", "quantity": "quantity"}
GROUP_COLUMNS = {
    "country": "country",
    "region": "region",
    "product_category": "product_category",
    "product_id": "product_id",
    "customer_id": "customer_id",
    "channel": "channel",
}
MONTHS_TR = [
    "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
    "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık",
]
Z_80 = 1.2816


# ---------------------------------------------------------------------------
# Zaman serisi yardımcıları
# ---------------------------------------------------------------------------


def _window(frequency: str, start_date: str | None, end_date: str | None) -> PeriodWindow:
    """Seçilen aralığın tam dönemleri; tüm satışların tarihlerine göre belirlenir."""
    return complete_periods(store().sales()["invoice_date"], FREQ_CODE[frequency], start_date, end_date)


def _period_series(frame: pd.DataFrame, value_column: str, frequency: str, window: PeriodWindow) -> pd.Series:
    """Dönemsel toplam serisi; ilk satıştan son tam döneme kadar boş dönemler 0 ile doldurulur."""
    code = FREQ_CODE[frequency]
    frame = frame[frame["invoice_date"].notna()]
    if frame.empty:
        return pd.Series(dtype=float)
    series = frame.groupby(frame["invoice_date"].dt.to_period(code))[value_column].sum()
    first = series.index.min()
    if window.first is not None:
        first = max(first, window.first)
    if first > window.last:
        return pd.Series(dtype=float)
    return series.reindex(pd.period_range(first, window.last, freq=code), fill_value=0.0).astype(float)


def _choose_method(length: int, season: int, requested: str) -> str:
    if requested != "auto":
        return requested
    if length >= 2 * season:
        return "holt_winters"
    if length >= 6:
        return "holt"
    if length >= season:
        return "seasonal_naive"
    return "naive"


def _fit_forecast(values: np.ndarray, horizon: int, season: int, method: str) -> tuple[np.ndarray, np.ndarray, str]:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            if method == "holt_winters":
                seasonal = "mul" if np.all(values > 0) else "add"
                fitted = ExponentialSmoothing(
                    values,
                    trend="add",
                    damped_trend=True,
                    seasonal=seasonal,
                    seasonal_periods=season,
                    initialization_method="estimated",
                ).fit()
                return np.asarray(fitted.forecast(horizon), dtype=float), np.asarray(fitted.resid, dtype=float), method
            if method == "holt":
                fitted = ExponentialSmoothing(
                    values, trend="add", damped_trend=True, initialization_method="estimated"
                ).fit()
                return np.asarray(fitted.forecast(horizon), dtype=float), np.asarray(fitted.resid, dtype=float), method
    except Exception:  # noqa: BLE001 - model kurulamazsa basit yönteme düşülür
        method = "seasonal_naive"

    if method == "seasonal_naive" and len(values) >= season:
        base = values[-season:]
        forecast = np.array([base[i % season] for i in range(horizon)], dtype=float)
        residuals = values[season:] - values[:-season] if len(values) > season else np.diff(values)
        return forecast, residuals, "seasonal_naive"

    window = values[-min(3, len(values)):] if len(values) else np.zeros(1)
    forecast = np.repeat(float(window.mean()), horizon)
    residuals = np.diff(values) if len(values) > 1 else np.zeros(1)
    return forecast, residuals, "naive"


def _forecast_one(series: pd.Series, horizon: int, season: int, method: str, code: str) -> dict:
    values = series.to_numpy(dtype=float)
    forecast, residuals, used = _fit_forecast(values, horizon, season, _choose_method(len(values), season, method))
    forecast = np.clip(forecast, 0, None)
    sigma = float(np.nanstd(residuals)) if len(residuals) else 0.0
    steps = np.arange(1, horizon + 1)
    lower = np.clip(forecast - Z_80 * sigma * np.sqrt(steps), 0, None)
    upper = forecast + Z_80 * sigma * np.sqrt(steps)
    future = pd.period_range(series.index[-1] + 1, periods=horizon, freq=code)

    mape = None
    holdout = min(horizon, len(values) // 5)
    if holdout >= 2 and len(values) - holdout >= 6:
        train, test = values[:-holdout], values[-holdout:]
        predicted, _, _ = _fit_forecast(train, holdout, season, _choose_method(len(train), season, method))
        mask = test != 0
        if mask.any():
            mape = float(np.mean(np.abs((test[mask] - predicted[mask]) / test[mask])) * 100)

    recent = values[-horizon:]
    recent_total = float(recent.sum())
    return {
        "method": used,
        "history_periods": len(values),
        "backtest_mape_pct": mape,
        "last_actual_period": str(series.index[-1]),
        "recent_actual_total": recent_total,
        "forecast_total": float(forecast.sum()),
        "forecast_vs_recent_pct": (float(forecast.sum()) / recent_total - 1) * 100 if recent_total else None,
        "history": [{"period": str(p), "value": float(v)} for p, v in series.tail(24).items()],
        "forecast": [
            {"period": str(p), "forecast": float(f), "lower_80": float(lo), "upper_80": float(hi)}
            for p, f, lo, hi in zip(future, forecast, lower, upper)
        ],
    }


def _groups(
    frame: pd.DataFrame, column: str, value_column: str, group_values: list[str] | None, max_groups: int
) -> list[tuple[str, pd.DataFrame]]:
    """Analiz edilecek gruplar ve satırları. İstenen bir ad, verideki bütün yazımlarıyla (`Almanya` / `ALMANYA`) alınır."""
    wanted = {match_key(item): item for item in as_list(group_values)}
    if wanted:
        keys = match_keys(frame[column])
        spellings = common_spellings(frame[column])
        note_unmatched(column, [item for key, item in wanted.items() if key not in spellings], spellings.values())
        return [(str(spellings[key]), frame[keys == key]) for key in wanted if key in spellings]
    totals = frame.groupby(column)[value_column].sum().sort_values(ascending=False)
    return [(str(name), frame[frame[column] == name]) for name in totals.head(max_groups).index]


def _seasonal_indices(series: pd.Series) -> tuple[list[dict], str]:
    months = series.index.month
    if len(series) >= 24:
        moving = series.rolling(12, center=True).mean().rolling(2).mean().shift(-1)  # 2×12 merkezî HO
        ratio = series / moving.replace(0, np.nan)
        method = "ratio_to_moving_average"
    else:
        mean = series.mean()
        ratio = series / mean if mean else series * np.nan
        method = "ratio_to_mean"
    by_month = ratio.groupby(months).mean().reindex(range(1, 13))
    by_month = by_month / by_month.mean()
    indices = [
        {"month": month, "month_name": MONTHS_TR[month - 1], "seasonal_index": None if pd.isna(value) else float(value)}
        for month, value in by_month.items()
    ]
    return indices, method


# ---------------------------------------------------------------------------
# Araçlar
# ---------------------------------------------------------------------------


@mcp.tool()
def forecast_sales(
    horizon: int = 6,
    frequency: Literal["month", "quarter"] = "month",
    metric: Literal["revenue_usd", "quantity"] = "revenue_usd",
    group_by: Literal["total", "country", "region", "product_category", "product_id", "customer_id", "channel"] = "total",
    group_values: list[str] | None = None,
    max_groups: int = 10,
    start_date: str | None = None,
    end_date: str | None = None,
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
    method: Literal["auto", "holt_winters", "holt", "seasonal_naive", "naive"] = "auto",
) -> dict:
    """Satış tahmini üretir. Yöntem 'auto' iken veri uzunluğuna göre Holt-Winters (≥2 sezon),
    sönümlü Holt trendi (≥6 dönem), mevsimsel naif veya naif yöntem seçilir. Her grup için son 24
    dönemlik geçmiş, dönem bazında tahmin, %80 güven aralığı, geri test MAPE ve son eşdeğer döneme
    göre değişim döner. group_by='total' dışındaki seçeneklerde en yüksek cirolu max_groups grup
    (veya group_values) tahmin edilir. Tamamlanmamış son dönem geçmişe katılmaz; tahmin o dönemden başlar."""
    frame = apply_sales_filters(store().sales(), start_date, end_date, countries, product_categories)
    if frame.empty:
        return envelope([], notes=["Seçilen filtrelerle satış verisi bulunamadı."])
    value_column = METRIC_COLUMN[metric]
    season, code = SEASON_LENGTH[frequency], FREQ_CODE[frequency]
    horizon = max(1, min(int(horizon), 36))
    window = _window(frequency, start_date, end_date)

    results: list[dict] = []
    if group_by == "total":
        series = _period_series(frame, value_column, frequency, window)
        if series.empty:
            return envelope([], notes=["Seçilen aralıkta tamamlanmış dönem yok.", *window.notes])
        results.append({"group": "Toplam", **_forecast_one(series, horizon, season, method, code)})
    else:
        column = GROUP_COLUMNS[group_by]
        if column not in frame.columns:
            raise ValueError(f"Satış verisinde '{column}' sütunu yok.")
        for group, subset in _groups(frame, column, value_column, group_values, max_groups):
            series = _period_series(subset, value_column, frequency, window)
            if len(series) < 3:
                results.append({"group": group, "skipped": "Yetersiz geçmiş veri (<3 dönem)"})
                continue
            results.append({"group": group, **_forecast_one(series, horizon, season, method, code)})

    return envelope(
        results,
        metric=metric,
        frequency=frequency,
        horizon=horizon,
        group_by=group_by,
        notes=[
            "Güven aralıkları artıkların standart sapmasından türetilmiştir; yapısal kırılmaları yansıtmaz.",
            *window.notes,
        ],
    )


@mcp.tool()
def analyze_seasonality(
    metric: Literal["revenue_usd", "quantity"] = "revenue_usd",
    group_by: Literal["total", "country", "region", "product_category", "product_id"] = "total",
    group_values: list[str] | None = None,
    max_groups: int = 10,
    start_date: str | None = None,
    end_date: str | None = None,
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
) -> dict:
    """Aylık mevsimsellik analizi: her ay için mevsimsellik endeksi (1,00 = ortalama ay), zirve ve dip
    aylar, dönem başına trend eğimi, değişkenlik katsayısı (%) ve (≥24 ay veride) yıllık büyüme.
    ≥24 ay veride 2×12 merkezî hareketli ortalama oranı, daha kısa veride ortalamaya oran kullanılır."""
    frame = apply_sales_filters(store().sales(), start_date, end_date, countries, product_categories)
    if frame.empty:
        return envelope([], notes=["Seçilen filtrelerle satış verisi bulunamadı."])
    value_column = METRIC_COLUMN[metric]

    if group_by == "total":
        targets = [("Toplam", frame)]
    else:
        column = GROUP_COLUMNS[group_by]
        targets = _groups(frame, column, value_column, group_values, max_groups)

    window = _window("month", start_date, end_date)
    results = []
    for group, subset in targets:
        series = _period_series(subset, value_column, "month", window)
        if len(series) < 6:
            results.append({"group": group, "skipped": "Yetersiz geçmiş veri (<6 ay)"})
            continue
        indices, method = _seasonal_indices(series)
        valid = [item for item in indices if item["seasonal_index"] is not None]
        ordered = sorted(valid, key=lambda item: item["seasonal_index"], reverse=True)
        mean = float(series.mean())
        slope = float(np.polyfit(np.arange(len(series)), series.to_numpy(dtype=float), 1)[0])
        yoy = None
        if len(series) >= 24:
            last_12, prior_12 = series.iloc[-12:].sum(), series.iloc[-24:-12].sum()
            yoy = float((last_12 / prior_12 - 1) * 100) if prior_12 else None
        results.append(
            {
                "group": group,
                "method": method,
                "months_of_history": len(series),
                "seasonal_indices": indices,
                "peak_months": [item["month_name"] for item in ordered[:3]],
                "trough_months": [item["month_name"] for item in ordered[-3:]],
                "trend_slope_per_month": slope,
                "trend_slope_pct_of_mean": slope / mean * 100 if mean else None,
                "coefficient_of_variation_pct": float(series.std() / mean * 100) if mean else None,
                "yoy_growth_last_12m_pct": yoy,
            }
        )
    return envelope(results, metric=metric, group_by=group_by, notes=window.notes)


@mcp.tool()
def detect_anomalies(
    metric: Literal["revenue_usd", "quantity", "unit_price_usd", "discount_rate_pct", "gross_margin_pct"] = "unit_price_usd",
    level: Literal["transaction", "daily", "monthly"] = "transaction",
    start_date: str | None = None,
    end_date: str | None = None,
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
    z_threshold: float = 3.5,
    limit: int = 100,
) -> dict:
    """Robust z-skoru (medyan ve MAD) ile anomali tespiti. level='transaction' iken her satır kendi
    ürününün dağılımına göre değerlendirilir (ör. olağandışı düşük fiyat, aşırı iskonto, negatif marj);
    'daily' / 'monthly' seviyelerinde toplam seri üzerinde olağandışı dönemler bulunur; aylık seviyede
    tamamlanmamış son ay değerlendirilmez, satış olmayan aylar ciro ve miktarda 0 sayılır."""
    if metric == "gross_margin_pct":
        frame = sales_with_costs(store(), start_date, end_date, countries, product_categories, include_logistics=False)
    else:
        frame = apply_sales_filters(store().sales(), start_date, end_date, countries, product_categories).copy()
    if frame.empty:
        return envelope([], notes=["Seçilen filtrelerle satış verisi bulunamadı."])

    if metric == "discount_rate_pct":
        if "discount_usd" not in frame.columns:
            raise ValueError("İskonto analizi için satış tablosunda 'discount_usd' sütunu gerekli.")
        frame["discount_rate_pct"] = safe_ratio(frame["discount_usd"], frame["net_amount_usd"] + frame["discount_usd"]) * 100
    if metric == "gross_margin_pct":
        frame["gross_margin_pct"] = safe_ratio(frame["net_amount_usd"] - frame["cogs_usd"], frame["net_amount_usd"]) * 100
    value_column = {"revenue_usd": "net_amount_usd"}.get(metric, metric)

    if level == "transaction":
        values = frame[value_column]
        median = values.groupby(frame["product_id"]).transform("median")
        mad = (values - median).abs().groupby(frame["product_id"]).transform("median")
        frame["expected_value"] = median
        frame["robust_z"] = 0.6745 * (values - median) / mad.replace(0, np.nan)
        flagged = frame[frame["robust_z"].abs() >= z_threshold].copy()
        flagged["direction"] = np.where(flagged["robust_z"] > 0, "Yüksek", "Düşük")
        flagged = flagged.reindex(flagged["robust_z"].abs().sort_values(ascending=False).index)
        columns = [
            c
            for c in (
                "invoice_id", "invoice_date", "customer_id", "customer_name", "country", "product_id",
                "product_name", "quantity", "net_amount_usd", value_column, "expected_value", "robust_z", "direction",
            )
            if c in flagged.columns
        ]
        summary = {
            "evaluated_rows": len(frame),
            "anomalies": len(flagged),
            "high": int((flagged["direction"] == "Yüksek").sum()),
            "low": int((flagged["direction"] == "Düşük").sum()),
            "flagged_revenue_usd": flagged["net_amount_usd"].sum(),
        }
        return envelope(
            {"summary": summary, "rows": records(flagged[list(dict.fromkeys(columns))], limit)},
            total_rows=len(flagged),
            metric=metric,
            level=level,
            z_threshold=z_threshold,
        )

    frame = frame[frame["invoice_date"].notna()]
    periods = frame["invoice_date"].dt.to_period("D" if level == "daily" else "M")
    spec: dict[str, tuple[str, str]] = {"revenue": ("net_amount_usd", "sum"), "quantity": ("quantity", "sum")}
    if "discount_usd" in frame.columns:
        spec["discount"] = ("discount_usd", "sum")
    if "cogs_usd" in frame.columns:
        spec["cogs"] = ("cogs_usd", "sum")
    aggregated = frame.groupby(periods).agg(**spec)
    notes: list[str] = []
    if level == "monthly":
        window = _window("month", start_date, end_date)
        notes = window.notes
        aggregated = aggregated[window.select(aggregated.index)]
        if metric in METRIC_COLUMN and len(aggregated):
            months = pd.period_range(aggregated.index.min(), window.last, freq="M")
            aggregated = aggregated.reindex(months, fill_value=0.0)
    if metric == "revenue_usd":
        series = aggregated["revenue"]
    elif metric == "quantity":
        series = aggregated["quantity"]
    elif metric == "unit_price_usd":
        series = safe_ratio(aggregated["revenue"], aggregated["quantity"])
    elif metric == "discount_rate_pct":
        series = safe_ratio(aggregated["discount"], aggregated["revenue"] + aggregated["discount"]) * 100
    else:
        series = safe_ratio(aggregated["revenue"] - aggregated["cogs"], aggregated["revenue"]) * 100

    median = series.median()
    mad = (series - median).abs().median()
    z_scores = 0.6745 * (series - median) / mad if mad else series * np.nan
    result = pd.DataFrame({"period": series.index.astype(str), "value": series.values, "robust_z": z_scores.values})
    result["expected_value"] = median
    flagged = result[result["robust_z"].abs() >= z_threshold].copy()
    flagged["direction"] = np.where(flagged["robust_z"] > 0, "Yüksek", "Düşük")
    flagged = flagged.sort_values("robust_z", key=lambda s: s.abs(), ascending=False)
    return envelope(
        {"summary": {"evaluated_periods": len(result), "anomalies": len(flagged)}, "rows": records(flagged, limit)},
        total_rows=len(flagged),
        notes=notes,
        metric=metric,
        level=level,
        z_threshold=z_threshold,
    )


@mcp.tool()
def estimate_price_elasticity(
    product_ids: list[str] | None = None,
    product_categories: list[str] | None = None,
    countries: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    min_periods: int = 6,
    limit: int = 50,
) -> dict:
    """Ürün bazında fiyat esnekliği tahmini: aylık ortalama fiyat ve miktar üzerinden log-log regresyon
    (eğim = esneklik), R², gözlem sayısı ve yorum. Esneklik < -1 elastik, -1..0 inelastik talep;
    pozitif veya düşük R²'li sonuçlar fiyat dışı etkenlerin baskın olduğunu gösterir."""
    frame = apply_sales_filters(store().sales(), start_date, end_date, countries, product_categories, product_ids)
    if frame.empty:
        return envelope([], notes=["Seçilen filtrelerle satış verisi bulunamadı."])
    frame = frame.assign(period=frame["invoice_date"].dt.to_period("M"))
    monthly = (
        frame.groupby(["product_id", "period"])
        .agg(revenue=("net_amount_usd", "sum"), quantity=("quantity", "sum"))
        .reset_index()
    )
    monthly["price"] = safe_ratio(monthly["revenue"], monthly["quantity"])

    label_spec: dict[str, tuple[str, str]] = {"total_revenue_usd": ("net_amount_usd", "sum")}
    for column in ("product_name", "product_category"):
        if column in frame.columns:
            label_spec[column] = (column, "first")
    labels = frame.groupby("product_id").agg(**label_spec).reset_index()

    rows = []
    for product_id, group in monthly.groupby("product_id"):
        group = group[(group["quantity"] > 0) & (group["price"] > 0)]
        if len(group) < min_periods or group["price"].nunique() < 3:
            rows.append({"product_id": product_id, "observations": len(group), "status": "Yetersiz veri veya fiyat değişkenliği"})
            continue
        x = np.log(group["price"].to_numpy(dtype=float))
        y = np.log(group["quantity"].to_numpy(dtype=float))
        slope, intercept = np.polyfit(x, y, 1)
        predicted = slope * x + intercept
        ss_total = float(((y - y.mean()) ** 2).sum())
        r_squared = 1 - float(((y - predicted) ** 2).sum()) / ss_total if ss_total > 0 else None
        if slope < -1:
            interpretation = "Elastik: fiyat artışı ciroyu düşürür"
        elif slope < 0:
            interpretation = "İnelastik: sınırlı fiyat artışı ciroyu artırabilir"
        else:
            interpretation = "Pozitif/anlamsız ilişki: fiyat dışı etkenler baskın"
        if r_squared is not None and r_squared < 0.3:
            interpretation += " (düşük güvenilirlik)"
        rows.append(
            {
                "product_id": product_id,
                "observations": len(group),
                "elasticity": float(slope),
                "r_squared": r_squared,
                "avg_price_usd": float(group["price"].mean()),
                "price_cv_pct": float(group["price"].std() / group["price"].mean() * 100),
                "status": "Tahmin edildi",
                "interpretation": interpretation,
            }
        )
    result = pd.DataFrame(rows).merge(labels, on="product_id", how="left").sort_values("total_revenue_usd", ascending=False)
    return envelope(records(result, limit), total_rows=len(result))


@mcp.tool()
def run_scenario(
    scenario_name: str = "Senaryo",
    start_date: str | None = None,
    end_date: str | None = None,
    price_change_pct: float = 0.0,
    volume_change_pct: float = 0.0,
    price_elasticity: float | None = None,
    unit_cost_change_pct: float = 0.0,
    logistics_cost_change_pct: float = 0.0,
    fx_shocks_pct: dict[str, float] | None = None,
    group_by: Literal["total", "product_category", "country", "product_id", "customer_id"] = "product_category",
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
    limit: int = 100,
) -> dict:
    """Ne-olur-eğer (what-if) senaryosu: seçilen dönemin gerçekleşen satış, SMM ve lojistik maliyetleri
    baz alınarak fiyat değişimi, hacim değişimi (veya price_elasticity ile fiyattan türetilen hacim),
    birim maliyet değişimi, lojistik maliyet değişimi ve para birimi bazında kur şokları
    (ör. {"EUR": -10} = EUR'nun USD karşısında %10 değer kaybı) uygulanır. Baz ve senaryo için ciro,
    maliyetler, katkı payı ve marj ile farklar döner."""
    frame = sales_with_costs(store(), start_date, end_date, countries, product_categories)
    if frame.empty:
        return envelope({}, notes=["Seçilen filtrelerle satış verisi bulunamadı."])

    assumptions: list[str] = []
    price = price_change_pct / 100
    volume = volume_change_pct / 100
    if price_elasticity is not None and volume_change_pct == 0 and price_change_pct != 0:
        volume = price_elasticity * price
        assumptions.append(
            f"Hacim değişimi esneklikten türetildi: {price_elasticity:.2f} × %{price_change_pct:.1f} = %{volume * 100:.1f}"
        )
    shocks = {str(key).upper(): float(value) / 100 for key, value in (fx_shocks_pct or {}).items()}
    if shocks and "currency" in frame.columns:
        fx = frame["currency"].astype(str).str.upper().map(shocks).fillna(0.0)
        assumptions.append("Kur şokları ilgili para birimiyle faturalanan satışların USD karşılığına uygulandı.")
    else:
        fx = 0.0
        if shocks:
            assumptions.append("Satış verisinde 'currency' sütunu olmadığından kur şokları uygulanamadı.")
    assumptions.append("Birim maliyetler USD cinsinden kabul edildi; yerel para birimi etkisi unit_cost_change_pct ile modellenir.")

    frame["scn_revenue_usd"] = frame["net_amount_usd"] * (1 + price) * (1 + volume) * (1 + fx)
    frame["scn_cogs_usd"] = frame["cogs_usd"] * (1 + volume) * (1 + unit_cost_change_pct / 100)
    frame["scn_logistics_usd"] = frame["logistics_cost_usd"] * (1 + volume) * (1 + logistics_cost_change_pct / 100)

    spec = {
        "base_revenue_usd": ("net_amount_usd", "sum"),
        "base_cogs_usd": ("cogs_usd", "sum"),
        "base_logistics_usd": ("logistics_cost_usd", "sum"),
        "scenario_revenue_usd": ("scn_revenue_usd", "sum"),
        "scenario_cogs_usd": ("scn_cogs_usd", "sum"),
        "scenario_logistics_usd": ("scn_logistics_usd", "sum"),
    }

    def _summarize(columns: list[str]) -> pd.DataFrame:
        if columns:
            table = frame.groupby(columns, dropna=False).agg(**spec).reset_index()
        else:
            table = frame.assign(_scope="Toplam").groupby("_scope").agg(**spec).reset_index(drop=True)
        for prefix in ("base", "scenario"):
            table[f"{prefix}_contribution_usd"] = (
                table[f"{prefix}_revenue_usd"] - table[f"{prefix}_cogs_usd"] - table[f"{prefix}_logistics_usd"]
            )
            table[f"{prefix}_margin_pct"] = safe_ratio(table[f"{prefix}_contribution_usd"], table[f"{prefix}_revenue_usd"]) * 100
        table["revenue_change_usd"] = table["scenario_revenue_usd"] - table["base_revenue_usd"]
        table["contribution_change_usd"] = table["scenario_contribution_usd"] - table["base_contribution_usd"]
        table["contribution_change_pct"] = (
            safe_ratio(table["contribution_change_usd"], table["base_contribution_usd"].abs()) * 100
        )
        table["margin_change_pts"] = table["scenario_margin_pct"] - table["base_margin_pct"]
        return table

    group_columns = [] if group_by == "total" else [group_by]
    if group_by == "product_id" and "product_name" in frame.columns:
        group_columns.append("product_name")
    totals = records(_summarize([]), 1)
    rows = _summarize(group_columns).sort_values("contribution_change_usd") if group_columns else pd.DataFrame()
    return envelope(
        {
            "scenario": {
                "name": scenario_name,
                "price_change_pct": price_change_pct,
                "volume_change_pct": volume * 100,
                "unit_cost_change_pct": unit_cost_change_pct,
                "logistics_cost_change_pct": logistics_cost_change_pct,
                "fx_shocks_pct": fx_shocks_pct or {},
            },
            "totals": totals[0] if totals else {},
            "rows": records(rows, limit),
            "assumptions": assumptions,
        },
        period=f"{start_date or 'başlangıç'} → {end_date or 'son'}",
    )


@mcp.tool()
def compute_concentration(
    dimension: Literal["customer", "country", "product", "product_category"] = "customer",
    start_date: str | None = None,
    end_date: str | None = None,
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
    top_n: int = 20,
) -> dict:
    """Ciro yoğunlaşması: Herfindahl-Hirschman Endeksi (HHI; <1500 düşük, 1500-2500 orta, >2500 yüksek),
    en büyük 1/5/10 varlığın payı, cironun %80'ini oluşturan varlık sayısı ve kümülatif pay tablosu."""
    column = {"customer": "customer_id", "country": "country", "product": "product_id", "product_category": "product_category"}[dimension]
    frame = apply_sales_filters(store().sales(), start_date, end_date, countries, product_categories)
    totals = frame.groupby(column)["net_amount_usd"].sum().sort_values(ascending=False)
    grand_total = float(totals.sum())
    if grand_total <= 0:
        return envelope({}, notes=["Seçilen filtrelerle pozitif ciro bulunamadı."])

    shares = totals / grand_total
    cumulative = shares.cumsum()
    hhi = float(((shares * 100) ** 2).sum())
    table = pd.DataFrame(
        {
            column: totals.index.astype(str),
            "revenue_usd": totals.to_numpy(),
            "share_pct": shares.to_numpy() * 100,
            "cumulative_share_pct": cumulative.to_numpy() * 100,
        }
    )
    label = {"customer_id": "customer_name", "product_id": "product_name"}.get(column)
    if label and label in frame.columns:
        names = frame.groupby(column)[label].first()
        names.index = names.index.astype(str)
        table.insert(1, label, table[column].map(names))

    summary = {
        "entity_count": len(totals),
        "hhi": hhi,
        "concentration_level": "Düşük" if hhi < 1500 else ("Orta" if hhi < 2500 else "Yüksek"),
        "top1_share_pct": float(shares.head(1).sum() * 100),
        "top5_share_pct": float(shares.head(5).sum() * 100),
        "top10_share_pct": float(shares.head(10).sum() * 100),
        "entities_for_80pct_revenue": int((cumulative < 0.8).sum() + 1),
    }
    return envelope({"summary": summary, "rows": records(table, top_n)}, dimension=dimension)


#: ABC-XYZ sınıflarına göre önerilen stok ve tedarik politikaları.
ABC_XYZ_POLICIES: dict[str, str] = {
    "AX": "Sürekli stok ve otomatik yenileme; düşük emniyet stoğu yeterli, stoksuz kalmaya izin verilmemeli.",
    "AY": "Tahmine dayalı planlama, orta emniyet stoğu; mevsimsellik ve kampanya etkisi yakından izlenmeli.",
    "AZ": "Müşteriyle ortak talep planı veya siparişe göre üretim; stok tutulacaksa yüksek emniyet stoğu.",
    "BX": "Periyodik (ör. haftalık) yenileme, standart emniyet stoğu.",
    "BY": "Periyodik gözden geçirme ve tahmine dayalı orta emniyet stoğu.",
    "BZ": "Siparişe göre tedarik; stok tutmadan önce talep teyidi alınmalı.",
    "CX": "Düşük stok, ekonomik sipariş miktarıyla toplu ve seyrek tedarik.",
    "CY": "Minimum stok, seyrek gözden geçirme.",
    "CZ": "Siparişe göre tedarik; portföyden çıkarma, minimum sipariş miktarı veya fiyat artışı değerlendirilmeli.",
}


@mcp.tool()
def classify_abc_xyz(
    start_date: str | None = None,
    end_date: str | None = None,
    countries: list[str] | None = None,
    product_categories: list[str] | None = None,
    abc_metric: Literal["revenue_usd", "quantity"] = "revenue_usd",
    a_threshold_pct: float = 80.0,
    b_threshold_pct: float = 95.0,
    x_max_cv: float = 0.5,
    y_max_cv: float = 1.0,
    limit: int = 200,
) -> dict:
    """Ürün portföyünün ABC-XYZ sınıflaması. ABC: ürünler ciroya (veya miktara) göre büyükten küçüğe sıralanır;
    kümülatif payın ilk a_threshold_pct'lik (varsayılan %80) kısmını oluşturan ürünler A, b_threshold_pct'ye
    (%95) kadar olanlar B, kalanlar C. XYZ: aylık satış miktarının değişim katsayısı (CV = standart sapma /
    ortalama; satış olmayan aylar 0 sayılır, tamamlanmamış aylar katılmaz): CV ≤ x_max_cv X (istikrarlı), ≤ y_max_cv Y (dalgalı), üstü Z
    (düzensiz). Sınıf matrisi (ürün sayısı, ciro payı ve önerilen stok/tedarik politikası) ile ürün listesi döner.
    Stok politikası, emniyet stoğu ve portföy sadeleştirme kararları için kullanılır; XYZ için en az 3 ay gerekir."""
    if not 0 < a_threshold_pct < b_threshold_pct <= 100:
        raise ValueError("Eşikler 0 < a_threshold_pct < b_threshold_pct ≤ 100 olmalıdır.")
    if not 0 < x_max_cv < y_max_cv:
        raise ValueError("Eşikler 0 < x_max_cv < y_max_cv olmalıdır.")
    if abc_metric not in METRIC_COLUMN:
        raise ValueError(f"Geçersiz abc_metric. Seçenekler: {', '.join(METRIC_COLUMN)}")

    frame = apply_sales_filters(store().sales(), start_date, end_date, countries, product_categories)
    frame = frame[frame["invoice_date"].notna()]
    data_dates = past_dates(store().sales()["invoice_date"])
    if not end_date:
        # Yanlış yazılmış ileri tarihli tek bir fatura (ör. 2062) döneme yüzlerce satışsız ay eklemesin.
        frame = frame[frame["invoice_date"] <= data_dates.max()]
    if frame.empty:
        return envelope({"summary": {}, "matrix": [], "rows": []}, notes=["Seçilen filtrelerle satış bulunamadı."])

    # Aylık değişkenlik yalnızca verinin kapsadığı tam aylarla ölçülür; veri dışındaki aylar 0 satış sayılmaz.
    window = _window("month", start_date, end_date)
    first = (data_dates if start_date else frame["invoice_date"]).min().to_period("M")
    if window.first is not None:
        first = max(first, window.first)
    last = max(window.last, first)
    months = [str(period) for period in pd.period_range(first, last, freq="M")]
    monthly = (
        frame.assign(_month=frame["invoice_date"].dt.to_period("M").astype(str))
        .pivot_table(index="product_id", columns="_month", values="quantity", aggfunc="sum", fill_value=0)
        .reindex(columns=months, fill_value=0)
    )

    table = frame.groupby("product_id").agg(revenue_usd=("net_amount_usd", "sum"), quantity=("quantity", "sum"))
    for label in ("product_name", "product_category"):
        if label in frame.columns:
            table.insert(0 if label == "product_name" else 1, label, frame.groupby("product_id")[label].first())
    value = table[abc_metric].clip(lower=0)
    grand_total = float(value.sum())
    if grand_total <= 0:
        return envelope({"summary": {}, "matrix": [], "rows": []}, notes=["Seçilen filtrelerle pozitif satış bulunamadı."])

    table = table.assign(_value=value).sort_values("_value", ascending=False)
    share = table["_value"] * 100 / grand_total
    previous = share.cumsum() - share
    table["share_pct"] = share
    table["cumulative_share_pct"] = share.cumsum()
    table["abc_class"] = np.select(
        [table["_value"] <= 0, previous < a_threshold_pct - 1e-9, previous < b_threshold_pct - 1e-9],
        ["C", "A", "B"],
        default="C",
    )

    quantities = monthly.reindex(table.index, fill_value=0)
    mean = quantities.mean(axis=1)
    table["avg_monthly_qty"] = mean
    table["demand_cv"] = quantities.std(axis=1, ddof=0) / mean.where(mean > 0)
    table["active_months"] = (quantities > 0).sum(axis=1)
    notes = [f"Dönem: {months[0]} → {months[-1]} ({len(months)} ay); CV hesabında satış olmayan aylar 0 sayıldı.", *window.notes]
    if len(months) >= 3:
        table["xyz_class"] = np.select(
            [table["demand_cv"].isna(), table["demand_cv"] <= x_max_cv, table["demand_cv"] <= y_max_cv],
            ["Z", "X", "Y"],
            default="Z",
        )
        table["class"] = table["abc_class"] + table["xyz_class"]
    else:
        table["xyz_class"] = None
        table["class"] = table["abc_class"]
        notes.append("XYZ sınıflaması için en az 3 aylık dönem gerekir; yalnızca ABC sınıfı verildi.")

    matrix = (
        table.groupby("class")
        .agg(products=("_value", "size"), revenue_usd=("revenue_usd", "sum"), quantity=("quantity", "sum"))
        .reset_index()
    )
    total_revenue = table["revenue_usd"].sum()
    matrix["revenue_share_pct"] = matrix["revenue_usd"] / total_revenue * 100 if total_revenue else np.nan
    matrix["policy"] = matrix["class"].map(ABC_XYZ_POLICIES)
    matrix = matrix.sort_values("class")

    counts = table["abc_class"].value_counts()
    summary = {
        "months": len(months),
        "products": len(table),
        "abc_metric": abc_metric,
        "a_products": int(counts.get("A", 0)),
        "b_products": int(counts.get("B", 0)),
        "c_products": int(counts.get("C", 0)),
        "thresholds": {"a_pct": a_threshold_pct, "b_pct": b_threshold_pct, "x_max_cv": x_max_cv, "y_max_cv": y_max_cv},
    }
    rows = table.drop(columns=["_value"]).reset_index()
    return envelope(
        {"summary": summary, "matrix": records(matrix, None), "rows": records(rows, limit)},
        total_rows=len(rows),
        notes=notes,
        period=f"{months[0]} → {months[-1]}",
    )


def main() -> None:
    run_server(mcp)


if __name__ == "__main__":
    main()
