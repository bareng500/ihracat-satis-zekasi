"""MCP sunucu araçlarının örnek veri ve küçük el yapımı veri setleri üzerindeki testleri.

Araç fonksiyonları doğrudan çağrılır (FastMCP ``@mcp.tool()`` dekoratörü fonksiyonu değiştirmez).
"""

from __future__ import annotations

import json
from typing import Any

import pandas as pd
import pytest

from export_intel.mcp_servers import _common as common
from export_intel.mcp_servers import (
    analytics_server as analytics,
)
from export_intel.mcp_servers import (
    crm_server as crm,
)
from export_intel.mcp_servers import (
    erp_server as erp,
)
from export_intel.mcp_servers import (
    finance_server as finance,
)
from export_intel.mcp_servers import (
    fx_server as fx,
)
from export_intel.mcp_servers import (
    inventory_server as inventory,
)
from export_intel.mcp_servers import (
    logistics_server as logistics,
)
from export_intel.mcp_servers import (
    market_intel_server as market,
)
from export_intel.mcp_servers import (
    trade_regulation_server as trade,
)

START, END = "2025-12-01", "2026-11-30"
PREV_START, PREV_END = "2024-12-01", "2025-11-30"


def unwrap(result: dict[str, Any]) -> Any:
    """Ortak yanıt zarfını doğrular ve ``data`` alanını döndürür."""
    assert set(result) == {"meta", "data"}
    json.dumps(result, allow_nan=False)  # NaN / Infinity modele sızmamalı
    return result["data"]


# ---------------------------------------------------------------------------
# Tüm araçlar için duman testi (örnek veri)
# ---------------------------------------------------------------------------

TOOL_CALLS = {
    "erp.get_data_coverage": lambda: erp.get_data_coverage(),
    "erp.get_sales_summary": lambda: erp.get_sales_summary(START, END, group_by=["product_category", "quarter"]),
    "erp.get_sales_timeseries": lambda: erp.get_sales_timeseries("month", start_date=START, end_date=END, split_by="country"),
    "erp.compare_periods": lambda: erp.compare_periods(START, END, PREV_START, PREV_END, group_by=["product_id"]),
    "erp.get_top_entities": lambda: erp.get_top_entities("customer", START, END, n=5),
    "erp.get_sales_transactions": lambda: erp.get_sales_transactions(START, END, min_amount_usd=1000, limit=20),
    "erp.get_product_catalog": lambda: erp.get_product_catalog(),
    "erp.get_price_volume_history": lambda: erp.get_price_volume_history(product_categories=["Pompa"], by_country=True),
    "finance.get_product_margins": lambda: finance.get_product_margins(START, END, group_by=["product_category"]),
    "finance.get_customer_margins": lambda: finance.get_customer_margins(START, END),
    "finance.get_cost_structure": lambda: finance.get_cost_structure(start_period="2025-12", end_period="2026-11"),
    "finance.get_budget_vs_actual": lambda: finance.get_budget_vs_actual(START, END, group_by=["country", "quarter"]),
    "finance.get_receivables_aging": lambda: finance.get_receivables_aging(as_of_date=END),
    "finance.get_payment_behavior": lambda: finance.get_payment_behavior(START, END),
    "finance.get_collection_forecast": lambda: finance.get_collection_forecast(as_of_date=END),
    "crm.get_customers": lambda: crm.get_customers(countries=["Almanya"]),
    "crm.get_customer_profile": lambda: crm.get_customer_profile("C001"),
    "crm.get_rfm_metrics": lambda: crm.get_rfm_metrics(as_of_date=END),
    "crm.get_pipeline": lambda: crm.get_pipeline(group_by="stage"),
    "crm.get_customer_activity": lambda: crm.get_customer_activity(start_date=START, end_date=END),
    "crm.get_order_trend_signals": lambda: crm.get_order_trend_signals(as_of_date=END, window_months=6),
    "crm.get_cohort_retention": lambda: crm.get_cohort_retention(as_of_date=END),
    "fx.get_fx_rates": lambda: fx.get_fx_rates(["EUR", "GBP"], START, END),
    "fx.get_fx_volatility": lambda: fx.get_fx_volatility(start_date=START, end_date=END),
    "fx.get_currency_exposure": lambda: fx.get_currency_exposure(START, END),
    "fx.convert_amount": lambda: fx.convert_amount(1000, "EUR", "GBP", on_date="2026-06-15"),
    "fx.get_fx_impact_on_revenue": lambda: fx.get_fx_impact_on_revenue(START, END, PREV_START, PREV_END),
    "logistics.get_shipments": lambda: logistics.get_shipments(START, END, limit=10),
    "logistics.get_freight_cost_summary": lambda: logistics.get_freight_cost_summary(
        START, END, group_by=["transport_mode", "quarter"]
    ),
    "logistics.get_lane_performance": lambda: logistics.get_lane_performance(START, END, by_carrier=True),
    "logistics.get_incoterm_analysis": lambda: logistics.get_incoterm_analysis(START, END),
    "trade.get_product_hs_codes": lambda: trade.get_product_hs_codes(),
    "trade.get_tariff_rates": lambda: trade.get_tariff_rates(countries=["ABD"]),
    "trade.get_trade_agreements": lambda: trade.get_trade_agreements(),
    "trade.check_trade_restrictions": lambda: trade.check_trade_restrictions(
        countries=["ABD", "Suudi Arabistan"], product_ids=["P011"]
    ),
    "trade.get_export_incentives": lambda: trade.get_export_incentives(keyword="fuar"),
    "trade.get_tariff_exposure": lambda: trade.get_tariff_exposure(START, END),
    "market.get_competitor_prices": lambda: market.get_competitor_prices(countries=["Almanya"]),
    "market.compare_price_position": lambda: market.compare_price_position(START, END),
    "market.get_market_size": lambda: market.get_market_size(countries=["Almanya"]),
    "market.get_market_share_estimate": lambda: market.get_market_share_estimate(),
    "market.get_market_attractiveness": lambda: market.get_market_attractiveness(),
    "inventory.get_inventory_levels": lambda: inventory.get_inventory_levels(),
    "inventory.get_stock_coverage": lambda: inventory.get_stock_coverage(),
    "inventory.get_reorder_alerts": lambda: inventory.get_reorder_alerts(),
    "inventory.get_production_capacity": lambda: inventory.get_production_capacity(start_period="2026-01"),
    "analytics.forecast_sales": lambda: analytics.forecast_sales(horizon=6, end_date=END),
    "analytics.analyze_seasonality": lambda: analytics.analyze_seasonality(end_date=END),
    "analytics.detect_anomalies": lambda: analytics.detect_anomalies("discount_rate_pct", start_date=START, end_date=END),
    "analytics.estimate_price_elasticity": lambda: analytics.estimate_price_elasticity(start_date=PREV_START, end_date=END),
    "analytics.run_scenario": lambda: analytics.run_scenario(
        "EUR -%10", START, END, fx_shocks_pct={"EUR": -10}, logistics_cost_change_pct=25
    ),
    "analytics.compute_concentration": lambda: analytics.compute_concentration("customer", START, END),
    "analytics.classify_abc_xyz": lambda: analytics.classify_abc_xyz(START, END),
}


@pytest.mark.parametrize("name", sorted(TOOL_CALLS))
def test_tool_returns_json_safe_non_empty_envelope(sample_store, name: str) -> None:
    data = unwrap(TOOL_CALLS[name]())
    assert data not in (None, [], {}), name
    if isinstance(data, dict) and "rows" in data:
        assert data["rows"], name


# ---------------------------------------------------------------------------
# Örnek veri üzerinde tutarlılık kontrolleri
# ---------------------------------------------------------------------------


def _raw_sales(sample_store, start: str = START, end: str = END) -> pd.DataFrame:
    sales = sample_store.table("sales")
    return sales[(sales["invoice_date"] >= start) & (sales["invoice_date"] <= pd.Timestamp(end) + pd.Timedelta(days=1))]


def test_sales_summary_total_matches_raw_data(sample_store) -> None:
    data = unwrap(erp.get_sales_summary(START, END))
    assert len(data) == 1
    assert data[0]["revenue_usd"] == pytest.approx(_raw_sales(sample_store)["net_amount_usd"].sum(), rel=1e-6)


def test_timeseries_has_every_month(sample_store) -> None:
    data = unwrap(erp.get_sales_timeseries("month", start_date=START, end_date=END))
    assert [row["period"] for row in data] == [str(p) for p in pd.period_range("2025-12", "2026-11", freq="M")]


def test_compare_periods_totals(sample_store) -> None:
    data = unwrap(erp.compare_periods(START, END, PREV_START, PREV_END))
    totals = data["totals"]
    current = _raw_sales(sample_store)["net_amount_usd"].sum()
    previous = _raw_sales(sample_store, PREV_START, PREV_END)["net_amount_usd"].sum()
    assert totals["revenue_current_usd"] == pytest.approx(current, rel=1e-6)
    assert totals["revenue_change_pct"] == pytest.approx((current - previous) / previous * 100, rel=1e-4)


def test_product_margin_rows_add_up_to_totals(sample_store) -> None:
    data = unwrap(finance.get_product_margins(START, END, limit=1000))
    revenue = sum(row["revenue_usd"] for row in data["rows"])
    assert revenue == pytest.approx(data["totals"]["revenue_usd"], rel=1e-6)
    loss_makers = [row for row in data["rows"] if row["gross_margin_usd"] < 0]
    assert loss_makers, "örnek veride zarar eden ürün olmalı"


def test_receivables_aging_buckets_sum_to_total(sample_store) -> None:
    data = unwrap(finance.get_receivables_aging(as_of_date=END, limit=1000))
    buckets = data["totals_by_bucket"]
    bucket_sum = sum(value for key, value in buckets.items() if key != "total_open_usd")
    assert bucket_sum == pytest.approx(buckets["total_open_usd"], rel=1e-6)
    assert buckets["90+"] > 0, "vadesini aşan müşteriler 90+ dilimde görünmeli"


def test_rfm_segments_cover_every_customer(sample_store) -> None:
    result = crm.get_rfm_metrics(as_of_date=END, limit=1000)
    data = unwrap(result)
    assert sum(segment["customers"] for segment in data["segments"]) == result["meta"]["total_rows"]
    assert all(1 <= row["r_score"] <= 5 for row in data["customers"])


def test_order_trend_signals_flag_stopped_customers(sample_store) -> None:
    data = unwrap(crm.get_order_trend_signals(as_of_date=END, window_months=6, limit=1000))
    assert data["summary"]["flagged_customers"] > 0
    assert any("Sipariş durdu" in row["flags"] for row in data["rows"])


def test_forecast_produces_requested_horizon(sample_store) -> None:
    data = unwrap(analytics.forecast_sales(horizon=6, end_date=END))
    result = data[0]
    assert result["method"] == "holt_winters"  # 30 aylık geçmiş ≥ 2 sezon
    assert [row["period"] for row in result["forecast"]] == [
        "2026-12", "2027-01", "2027-02", "2027-03", "2027-04", "2027-05"
    ]
    for row in result["forecast"]:
        assert 0 <= row["lower_80"] <= row["forecast"] <= row["upper_80"]
    assert result["backtest_mape_pct"] is not None


def test_forecast_by_group_and_short_history(sample_store) -> None:
    data = unwrap(analytics.forecast_sales(horizon=3, group_by="country", max_groups=3, end_date=END))
    assert len(data) == 3
    short = unwrap(analytics.forecast_sales(horizon=3, start_date="2026-09-01", end_date=END))
    assert short[0]["method"] == "naive"


def test_seasonality_finds_august_trough(sample_store) -> None:
    data = unwrap(analytics.analyze_seasonality(end_date=END))
    assert data[0]["method"] == "ratio_to_moving_average"
    assert "Ağustos" in data[0]["trough_months"]


def test_anomaly_detection_finds_extreme_discounts(sample_store) -> None:
    data = unwrap(analytics.detect_anomalies("discount_rate_pct", start_date=PREV_START, end_date=END))
    assert data["summary"]["high"] > 0
    monthly = unwrap(analytics.detect_anomalies("revenue_usd", level="monthly", end_date=END))
    assert monthly["summary"]["evaluated_periods"] == 30


def test_concentration_shares_are_consistent(sample_store) -> None:
    data = unwrap(analytics.compute_concentration("customer", START, END, top_n=500))
    shares = [row["share_pct"] for row in data["rows"]]
    assert sum(shares) == pytest.approx(100.0, abs=0.01)
    assert data["summary"]["entities_for_80pct_revenue"] <= data["summary"]["entity_count"]
    assert "customer_name" in data["rows"][0]


def test_stock_coverage_classifies_products(sample_store) -> None:
    data = unwrap(inventory.get_stock_coverage())
    statuses = {row["status"] for row in data["summary"]}
    assert "Kritik (<15 gün)" in statuses or "Düşük (15-30 gün)" in statuses
    assert "Fazla stok (>120 gün)" in statuses


def test_tariff_exposure_matches_sample_tariffs(sample_store) -> None:
    data = unwrap(trade.get_tariff_exposure(START, END))
    assert not data["unmatched_revenue_by_country"]
    by_country = {row["country"]: row for row in data["by_country"]}
    # AB Gümrük Birliği ülkelerinde tercihli oran 0 → vergi yükü 0, tercih avantajı pozitif.
    assert by_country["Almanya"]["estimated_duty_usd"] == 0
    assert by_country["Almanya"]["preference_benefit_usd"] > 0
    assert by_country["ABD"]["estimated_duty_usd"] > 0


def test_market_attractiveness_marks_white_space(sample_store) -> None:
    data = unwrap(market.get_market_attractiveness(limit=500))
    absent = {row["country"] for row in data if not row["present"]}
    assert {"Kanada", "Romanya", "Fas"} <= absent
    assert all(0 <= row["attractiveness_score"] <= 100 for row in data)


def test_collection_forecast_reconciles_with_aging(sample_store) -> None:
    data = unwrap(finance.get_collection_forecast(as_of_date=END, horizon_periods=12))
    summary, schedule = data["summary"], data["schedule"]
    assert len(schedule) == 12
    assert schedule[0]["start_date"] == "2026-12-01"
    scheduled = sum(row["expected_collection_usd"] for row in schedule)
    assert scheduled == pytest.approx(summary["expected_in_horizon_usd"], rel=1e-6)
    assert schedule[-1]["cumulative_usd"] == pytest.approx(scheduled, rel=1e-6)
    parts = (
        summary["expected_in_horizon_usd"]
        + summary["beyond_horizon_usd"]
        + summary["past_expected_date_usd"]
        + summary["undated_usd"]
    )
    assert parts == pytest.approx(summary["total_open_usd"], rel=1e-6)
    aging = unwrap(finance.get_receivables_aging(as_of_date=END, limit=1000))
    assert summary["total_open_usd"] == pytest.approx(aging["totals_by_bucket"]["total_open_usd"], rel=1e-6)
    # Örnek veride ödemeleri geciken müşteriler var: beklenen tarihi geçmiş alacak oluşmalı.
    assert summary["past_expected_date_usd"] > 0


def test_cohort_retention_covers_every_customer(sample_store) -> None:
    data = unwrap(crm.get_cohort_retention(as_of_date=END, max_periods=6))
    cohorts = data["cohorts"]
    assert cohorts and all(row["customer_retention_pct"][0] == 100 for row in cohorts)
    assert all(row["revenue_retention_pct"][0] == 100 for row in cohorts)
    sales = sample_store.table("sales")
    assert sum(row["customers"] for row in cohorts) == sales.loc[sales["invoice_date"] <= END, "customer_id"].nunique()
    for row in cohorts:  # gözlemlenemeyen (gelecek) dönemler null olmalı
        observed = row["observed_periods"]
        assert None not in row["customer_retention_pct"][:observed]
        assert row["customer_retention_pct"][observed:] == [None] * (6 - observed)
    assert cohorts[0]["observed_periods"] == 6 and cohorts[0]["cohort"] == "2024Q2"
    assert cohorts[-1]["observed_periods"] == min(row["observed_periods"] for row in cohorts)
    curve = data["summary"]["average_curve"]
    assert curve and all(0 <= point["customer_retention_pct"] <= 100 for point in curve)


def test_abc_xyz_classes_are_consistent(sample_store) -> None:
    data = unwrap(analytics.classify_abc_xyz(START, END, limit=1000))
    rows = data["rows"]
    assert data["summary"]["months"] == 12
    assert sum(item["products"] for item in data["matrix"]) == len(rows) == data["summary"]["products"]
    a_share = sum(row["share_pct"] for row in rows if row["abc_class"] == "A")
    assert a_share >= 80 - 0.01
    assert {row["abc_class"] for row in rows} <= {"A", "B", "C"}
    assert {row["xyz_class"] for row in rows} <= {"X", "Y", "Z"}
    assert all(item["policy"] for item in data["matrix"])
    assert sum(item["revenue_share_pct"] for item in data["matrix"]) == pytest.approx(100.0, abs=0.01)


# ---------------------------------------------------------------------------
# El yapımı küçük veri setleriyle hesap doğrulamaları
# ---------------------------------------------------------------------------


def _sale(invoice: str, day: str, customer: str, product: str, quantity: float, amount: float, **extra) -> dict:
    return {
        "invoice_id": invoice,
        "invoice_date": day,
        "customer_id": customer,
        "product_id": product,
        "country": extra.pop("country", "Almanya"),
        "quantity": quantity,
        "net_amount_usd": amount,
        **extra,
    }


def test_compare_periods_price_volume_decomposition(make_store) -> None:
    make_store(
        {
            "sales": [
                _sale("I1", "2025-01-10", "C1", "P1", 10, 100.0),  # önceki: fiyat 10
                _sale("I2", "2026-01-10", "C1", "P1", 12, 144.0),  # cari: fiyat 12
            ]
        }
    )
    data = unwrap(erp.compare_periods("2026-01-01", "2026-01-31", "2025-01-01", "2025-01-31", group_by=["product_id"]))
    row = data["rows"][0]
    assert row["price_effect_usd"] == pytest.approx((12 - 10) * 12)
    assert row["volume_effect_usd"] == pytest.approx((12 - 10) * 10)
    assert row["revenue_change_usd"] == pytest.approx(44.0)
    assert data["totals"]["revenue_change_pct"] == pytest.approx(44.0)


def test_fx_impact_excludes_currencies_without_base_rate(make_store) -> None:
    make_store(
        {
            "sales": [
                _sale("I1", "2026-02-10", "C1", "P1", 1, 120.0, currency="EUR", net_amount=100.0),
                _sale("I2", "2026-02-11", "C1", "P1", 1, 50.0, currency="XYZ", net_amount=500.0),
                _sale("I3", "2026-02-12", "C1", "P1", 1, 30.0, currency="USD", net_amount=30.0),
            ],
            "fx_rates": [
                {"date": "2026-01-05", "currency": "EUR", "rate_to_usd": 1.0},
                {"date": "2026-01-06", "currency": "EUR", "rate_to_usd": 1.1},
            ],
        }
    )
    result = fx.get_fx_impact_on_revenue("2026-02-01", "2026-02-28", "2026-01-01", "2026-01-31")
    data = unwrap(result)
    totals = data["totals"]
    # EUR: 100 × 1,05 (baz ortalama) = 105 → kur etkisi 120 - 105 = 15; USD etkisi 0.
    assert totals["fx_effect_usd"] == pytest.approx(15.0)
    assert totals["revenue_usd_actual"] == pytest.approx(150.0)
    assert totals["revenue_usd_without_base_rate"] == pytest.approx(50.0)
    assert any("XYZ" in note for note in result["meta"]["notes"])


def test_convert_amount_uses_latest_rate_on_or_before_date(make_store) -> None:
    make_store(
        {
            "sales": [_sale("I1", "2026-01-01", "C1", "P1", 1, 1.0)],
            "fx_rates": [
                {"date": "2026-01-01", "currency": "EUR", "rate_to_usd": 1.10},
                {"date": "2026-01-10", "currency": "EUR", "rate_to_usd": 1.20},
                {"date": "2026-01-01", "currency": "GBP", "rate_to_usd": 1.25},
            ],
        }
    )
    data = unwrap(fx.convert_amount(100, "eur", "USD", on_date="2026-01-05"))
    assert data["converted_amount"] == pytest.approx(110.0)
    data = unwrap(fx.convert_amount(100, "EUR", "GBP"))
    assert data["converted_amount"] == pytest.approx(100 * 1.20 / 1.25)
    with pytest.raises(ValueError, match="CHF"):
        fx.convert_amount(1, "CHF", "USD")


def test_tariff_matching_keeps_leading_zeros(make_store) -> None:
    make_store(
        {
            "sales": [
                _sale("I1", "2026-03-01", "C1", "P1", 1, 1000.0, country="Almanya"),
                _sale("I2", "2026-03-02", "C1", "P2", 1, 500.0, country="Almanya"),
            ],
            "products": [
                {"product_id": "P1", "product_name": "Fındık", "product_category": "Gıda", "hs_code": "080222"},
                {"product_id": "P2", "product_name": "Makine", "product_category": "Makine", "hs_code": "84818099"},
            ],
            "tariffs": [
                {"hs_code": "080222", "destination_country": "almanya", "mfn_rate_pct": 3.0, "preferential_rate_pct": 0.0},
                {"hs_code": "802220", "destination_country": "Almanya", "mfn_rate_pct": 99.0},
            ],
        }
    )
    data = unwrap(trade.get_tariff_exposure("2026-03-01", "2026-03-31"))
    detail = {row["hs6"]: row for row in data["detail"]}
    assert detail["080222"]["applied_rate_pct"] == 0.0
    assert detail["080222"]["duty_at_mfn_usd"] == pytest.approx(30.0)
    assert data["unmatched_revenue_by_country"] == [{"country": "Almanya", "revenue_usd": 500.0}]


def test_trade_restrictions_prefix_matching(make_store) -> None:
    make_store(
        {
            "products": [
                {"product_id": "P1", "product_name": "Vana", "product_category": "Vana", "hs_code": "84818099"},
            ],
            "trade_restrictions": [
                {"country": "Irak", "restriction_type": "lisans", "description": "Vana lisansı", "hs_code_prefix": "8481"},
                {"country": "Irak", "restriction_type": "kota", "description": "Pompa kotası", "hs_code_prefix": "8413"},
                {"country": "Irak", "restriction_type": "yaptırım", "description": "Genel", "hs_code_prefix": None},
            ],
        }
    )
    data = unwrap(trade.check_trade_restrictions(countries=["Irak"], product_ids=["P1"]))
    assert {row["restriction_type"] for row in data} == {"lisans", "yaptırım"}


def test_concentration_hhi(make_store) -> None:
    make_store(
        {
            "sales": [
                _sale("I1", "2026-01-01", "C1", "P1", 1, 500.0),
                _sale("I2", "2026-01-02", "C2", "P1", 1, 300.0),
                _sale("I3", "2026-01-03", "C3", "P1", 1, 200.0),
            ]
        }
    )
    summary = unwrap(analytics.compute_concentration("customer"))["summary"]
    assert summary["hhi"] == pytest.approx(50**2 + 30**2 + 20**2)
    assert summary["concentration_level"] == "Yüksek"
    assert summary["top1_share_pct"] == pytest.approx(50.0)
    assert summary["entities_for_80pct_revenue"] == 2


def test_run_scenario_applies_price_volume_and_cost_changes(make_store) -> None:
    make_store(
        {
            "sales": [_sale("I1", "2026-01-10", "C1", "P1", 10, 1000.0, currency="EUR")],
            "products": [{"product_id": "P1", "product_name": "Vana", "product_category": "A", "standard_cost_usd": 60.0}],
            "shipments": [
                {"shipment_id": "S1", "invoice_id": "I1", "ship_date": "2026-01-11",
                 "destination_country": "Almanya", "freight_cost_usd": 100.0}
            ],
        }
    )
    totals = unwrap(
        analytics.run_scenario(
            "Kombine",
            price_change_pct=10,
            volume_change_pct=-20,
            unit_cost_change_pct=5,
            logistics_cost_change_pct=50,
            fx_shocks_pct={"eur": -10},
            group_by="total",
        )
    )["totals"]
    assert totals["base_revenue_usd"] == pytest.approx(1000.0)
    assert totals["scenario_revenue_usd"] == pytest.approx(1000 * 1.1 * 0.8 * 0.9)
    assert totals["scenario_cogs_usd"] == pytest.approx(600 * 0.8 * 1.05)
    assert totals["scenario_logistics_usd"] == pytest.approx(100 * 0.8 * 1.5)
    assert totals["base_contribution_usd"] == pytest.approx(300.0)


def test_run_scenario_derives_volume_from_elasticity(make_store) -> None:
    make_store({"sales": [_sale("I1", "2026-01-10", "C1", "P1", 10, 1000.0)]})
    data = unwrap(analytics.run_scenario(price_change_pct=10, price_elasticity=-1.5, group_by="total"))
    assert data["scenario"]["volume_change_pct"] == pytest.approx(-15.0)
    assert data["totals"]["scenario_revenue_usd"] == pytest.approx(1000 * 1.1 * 0.85)


def test_budget_vs_actual(make_store) -> None:
    make_store(
        {
            "sales": [
                _sale("I1", "2026-01-10", "C1", "P1", 1, 900.0),
                _sale("I2", "2026-02-10", "C1", "P1", 1, 1200.0),
            ],
            "budget": [
                {"period": "2026-01", "target_revenue_usd": 1000.0},
                {"period": "2026-02", "target_revenue_usd": 1000.0},
            ],
        }
    )
    data = unwrap(finance.get_budget_vs_actual("2026-01-01", "2026-02-28", group_by=["month"]))
    rows = {row["period"]: row for row in data["rows"]}
    assert rows["2026-01"]["achievement_pct"] == pytest.approx(90.0)
    assert rows["2026-02"]["variance_usd"] == pytest.approx(200.0)
    assert data["totals"]["achievement_pct"] == pytest.approx(105.0)


def test_receivables_aging_buckets(make_store) -> None:
    make_store(
        {
            "receivables": [
                {"invoice_id": "I1", "customer_id": "C1", "invoice_date": "2026-01-01", "due_date": "2026-03-10",
                 "amount_usd": 100.0},
                {"invoice_id": "I2", "customer_id": "C1", "invoice_date": "2026-01-01", "due_date": "2026-02-15",
                 "amount_usd": 200.0},
                {"invoice_id": "I3", "customer_id": "C1", "invoice_date": "2025-10-01", "due_date": "2025-11-01",
                 "amount_usd": 300.0, "paid_amount_usd": 100.0, "paid_date": "2026-01-15"},
                {"invoice_id": "I4", "customer_id": "C1", "invoice_date": "2025-10-01", "due_date": "2025-11-01",
                 "amount_usd": 50.0, "paid_amount_usd": 50.0, "paid_date": "2025-11-02"},
            ],
            "customers": [{"customer_id": "C1", "customer_name": "Acme", "country": "Almanya", "credit_limit_usd": 1000}],
        }
    )
    data = unwrap(finance.get_receivables_aging(as_of_date="2026-03-01"))
    buckets = data["totals_by_bucket"]
    assert buckets["Vadesi gelmemiş"] == pytest.approx(100.0)
    assert buckets["1-30"] == pytest.approx(200.0)
    assert buckets["90+"] == pytest.approx(200.0)  # 300 - 100 kısmi tahsilat; I4 tamamen kapanmış
    row = data["rows"][0]
    assert row["credit_utilization_pct"] == pytest.approx(50.0)
    assert row["max_days_overdue"] == 120


def test_inventory_coverage_math(make_store) -> None:
    make_store(
        {
            "sales": [_sale("I1", "2026-03-15", "C1", "P1", 90, 900.0)],
            "inventory": [
                {"snapshot_date": "2026-02-28", "product_id": "P1", "warehouse": "A", "on_hand_qty": 999},
                {"snapshot_date": "2026-03-31", "product_id": "P1", "warehouse": "A", "on_hand_qty": 20,
                 "reserved_qty": 5, "in_transit_qty": 5, "reorder_point": 30, "safety_stock": 10},
            ],
        }
    )
    data = unwrap(inventory.get_stock_coverage(as_of_date="2026-03-31", lookback_days=90))
    row = data["rows"][0]
    assert row["avg_daily_sales_qty"] == pytest.approx(1.0)
    assert row["days_of_cover"] == pytest.approx(20.0)  # (20 - 5 + 5) / 1
    assert row["status"] == "Düşük (15-30 gün)"
    alerts = unwrap(inventory.get_reorder_alerts(as_of_date="2026-03-31"))
    assert alerts[0]["product_id"] == "P1"


def _receivable(invoice: str, customer: str, invoice_date: str, due: str, amount: float, **paid) -> dict:
    return {
        "invoice_id": invoice,
        "customer_id": customer,
        "invoice_date": invoice_date,
        "due_date": due,
        "amount_usd": amount,
        "paid_date": paid.get("paid_date"),
        "paid_amount_usd": paid.get("paid_amount_usd"),
    }


@pytest.fixture
def collection_store(make_store):
    return make_store(
        {
            "receivables": [
                # C1 geçmişte vadeden 10 gün sonra ödedi → ortalama gecikme 10 gün.
                _receivable("I0", "C1", "2025-12-01", "2026-01-10", 100.0, paid_date="2026-01-20", paid_amount_usd=100.0),
                _receivable("I2", "C1", "2026-02-01", "2026-03-05", 200.0),  # beklenen 15 Mart → 2. hafta
                _receivable("I3", "C1", "2026-01-01", "2026-02-01", 300.0),  # beklenen 11 Şubat → tarihi geçmiş
                _receivable("I4", "C2", "2026-02-15", "2026-05-30", 50.0),  # geçmişi yok → 30 Mayıs → ufuk sonrası
                # as_of'tan sonra tahsil edilmiş: as_of günü açık sayılmalı ve geçmiş olarak kullanılmamalı.
                _receivable("I5", "C2", "2026-02-20", "2026-03-02", 80.0, paid_date="2026-03-05", paid_amount_usd=80.0),
            ],
            "customers": [
                {"customer_id": "C1", "customer_name": "Acme", "country": "Almanya"},
                {"customer_id": "C2", "customer_name": "Globex", "country": "Fransa"},
            ],
        }
    )


def test_collection_forecast_weekly_schedule(collection_store) -> None:
    result = finance.get_collection_forecast(as_of_date="2026-03-01", horizon_periods=4)
    data = unwrap(result)
    assert [row["expected_collection_usd"] for row in data["schedule"]] == [80.0, 200.0, 0.0, 0.0]
    assert data["schedule"][1] == {
        "period": "Hafta 2",
        "start_date": "2026-03-09",
        "end_date": "2026-03-15",
        "expected_collection_usd": 200.0,
        "invoice_count": 1,
        "cumulative_usd": 280.0,
    }
    assert data["summary"] == {
        "total_open_usd": 630.0,
        "expected_in_horizon_usd": 280.0,
        "beyond_horizon_usd": 50.0,
        "past_expected_date_usd": 300.0,
        "undated_usd": 0.0,
        "customers": 2,
        "customers_without_payment_history": 1,
    }
    customers = {row["customer_id"]: row for row in data["customers"]}
    assert customers["C1"]["avg_delay_days"] == pytest.approx(10.0)
    assert customers["C1"]["past_expected_date_usd"] == pytest.approx(300.0)
    assert customers["C2"]["has_payment_history"] is False
    assert any("tahsilat geçmişi yok" in note for note in result["meta"]["notes"])


def test_collection_forecast_monthly_and_filters(collection_store) -> None:
    data = unwrap(finance.get_collection_forecast(as_of_date="2026-03-01", frequency="month", horizon_periods=3))
    assert [row["period"] for row in data["schedule"]] == ["2026-03", "2026-04", "2026-05"]
    assert data["schedule"][0]["start_date"] == "2026-03-02"
    assert [row["expected_collection_usd"] for row in data["schedule"]] == [280.0, 0.0, 50.0]

    only_france = unwrap(finance.get_collection_forecast(as_of_date="2026-03-01", countries=["Fransa"]))
    assert only_france["summary"]["total_open_usd"] == pytest.approx(130.0)
    with pytest.raises(ValueError, match="horizon_periods"):
        finance.get_collection_forecast(horizon_periods=0)


def test_cohort_retention_math(make_store) -> None:
    make_store(
        {
            "sales": [
                _sale("I1", "2025-01-15", "C1", "P1", 1, 100.0),
                _sale("I2", "2025-02-15", "C2", "P1", 1, 100.0),
                _sale("I3", "2025-05-10", "C1", "P1", 1, 50.0),
                _sale("I4", "2025-04-20", "C3", "P1", 1, 200.0),
                _sale("I5", "2025-08-01", "C3", "P1", 1, 200.0),
                _sale("I6", "2025-11-15", "C1", "P1", 1, 100.0),
            ]
        }
    )
    result = crm.get_cohort_retention(max_periods=5)
    data = unwrap(result)
    assert result["meta"]["as_of"] == "2025-11-15"
    first, second = data["cohorts"]
    assert first["cohort"] == "2025Q1" and first["customers"] == 2
    assert first["customer_retention_pct"] == [100.0, 50.0, 0.0, 50.0, None]
    assert first["revenue_retention_pct"] == [100.0, 25.0, 0.0, 50.0, None]
    assert second["cohort"] == "2025Q2" and second["observed_periods"] == 3
    assert second["customer_retention_pct"] == [100.0, 100.0, 0.0, None, None]
    curve = data["summary"]["average_curve"]
    assert [point["period_offset"] for point in curve] == [1, 2, 3]
    assert curve[0]["customer_retention_pct"] == pytest.approx(200 / 3)  # (1 + 1) / (2 + 1)
    assert curve[0]["revenue_retention_pct"] == pytest.approx(62.5)  # (50 + 200) / (200 + 200)
    assert curve[2] == {"period_offset": 3, "cohorts": 1, "customer_retention_pct": 50.0, "revenue_retention_pct": 50.0}

    yearly = unwrap(crm.get_cohort_retention(cohort_frequency="year", min_cohort_size=5))
    assert yearly["cohorts"] == []
    with pytest.raises(ValueError, match="max_periods"):
        crm.get_cohort_retention(max_periods=1)


def test_abc_xyz_classification(make_store) -> None:
    sales = []
    monthly_quantities = {  # ürün → (aylık miktarlar, toplam ciro)
        "P1": ([10, 10, 10, 10], 600.0),  # A, CV 0 → X
        "P2": ([10, 0, 10, 10], 250.0),  # A (kümülatif %80'i geçen ürün), CV 0,58 → Y
        "P3": ([0, 0, 0, 20], 110.0),  # B, CV 1,73 → Z
        "P4": ([5, 5, 5, 5], 40.0),  # C, X
    }
    for product, (quantities, revenue) in monthly_quantities.items():
        active = [month for month, quantity in enumerate(quantities) if quantity]
        for month in active:
            day = f"2026-{month + 1:02d}-10"
            sales.append(_sale(f"{product}-{month}", day, "C1", product, quantities[month], revenue / len(active)))
    make_store({"sales": sales})

    data = unwrap(analytics.classify_abc_xyz("2026-01-01", "2026-04-30"))
    rows = {row["product_id"]: row for row in data["rows"]}
    assert {product: row["class"] for product, row in rows.items()} == {"P1": "AX", "P2": "AY", "P3": "BZ", "P4": "CX"}
    assert rows["P2"]["demand_cv"] == pytest.approx(0.5774, abs=1e-4)
    assert rows["P3"]["active_months"] == 1
    assert rows["P1"]["cumulative_share_pct"] == pytest.approx(60.0)
    assert data["summary"]["a_products"] == 2 and data["summary"]["c_products"] == 1
    matrix = {item["class"]: item for item in data["matrix"]}
    assert matrix["AX"]["revenue_share_pct"] == pytest.approx(60.0)
    assert "Siparişe göre" in matrix["BZ"]["policy"]

    by_quantity = unwrap(analytics.classify_abc_xyz("2026-01-01", "2026-04-30", abc_metric="quantity"))
    assert {row["product_id"]: row["abc_class"] for row in by_quantity["rows"]}["P1"] == "A"

    short = analytics.classify_abc_xyz("2026-03-01", "2026-04-30")
    assert unwrap(short)["rows"][0]["xyz_class"] is None
    assert any("en az 3" in note for note in short["meta"]["notes"])
    with pytest.raises(ValueError, match="a_threshold_pct"):
        analytics.classify_abc_xyz(a_threshold_pct=95, b_threshold_pct=80)


def _monthly_sales(product: str, start: str, months: int, country: str = "Almanya") -> list[dict]:
    """Her ayın 5'i, 15'i ve 25'inde 100 USD satış."""
    rows = []
    for period in pd.period_range(start, periods=months, freq="M"):
        for day in (5, 15, 25):
            rows.append(_sale(f"{product}-{period}-{day}", f"{period}-{day:02d}", "C1", product, 10, 100.0, country=country))
    return rows


def test_forecast_ignores_the_unfinished_month(make_store) -> None:
    sales = [*_monthly_sales("P1", "2024-01", 26), _sale("son", "2026-03-04", "C1", "P1", 1, 10.0)]
    make_store({"sales": sales})
    result = analytics.forecast_sales(horizon=2)
    row = unwrap(result)[0]
    assert row["last_actual_period"] == "2026-02"
    assert [item["period"] for item in row["forecast"]] == ["2026-03", "2026-04"]
    assert row["forecast"][0]["forecast"] == pytest.approx(300.0, rel=0.05)  # yarım ay tahmini aşağı çekmez
    assert any("2026-03" in note and "tamamlanmadığı" in note for note in result["meta"]["notes"])

    monthly = analytics.detect_anomalies("revenue_usd", level="monthly")
    assert unwrap(monthly)["summary"] == {"evaluated_periods": 26, "anomalies": 0}


def test_series_of_a_stopped_country_continues_with_zeros(make_store) -> None:
    make_store({"sales": [*_monthly_sales("P1", "2025-01", 12), *_monthly_sales("P2", "2025-01", 6, country="Fransa")]})
    data = unwrap(analytics.forecast_sales(horizon=1, group_by="country", group_values=["FRANSA", "Japan"]))
    assert [row["group"] for row in data] == ["Fransa"]
    assert data[0]["last_actual_period"] == "2025-12" and data[0]["history_periods"] == 12

    series = unwrap(erp.get_sales_timeseries("month", countries=["Fransa"]))
    assert [row["revenue_usd"] for row in series] == [300.0] * 6 + [0.0] * 6

    # Ülke filtresi analiz tarihini geriye çekmez: müşteri 6 aydır sipariş vermiyor.
    signals = crm.get_order_trend_signals(countries=["Fransa"])
    assert signals["meta"]["as_of"] == "2025-12-25"
    assert "Sipariş durdu" in unwrap(signals)["rows"][0]["flags"]


def test_customer_tools_without_dated_sales(make_store) -> None:
    make_store({"sales": [_sale("I1", "tarih yok", "C1", "P1", 1, 1.0)]})
    for tool in (crm.get_rfm_metrics, crm.get_order_trend_signals, crm.get_cohort_retention):
        with pytest.raises(ValueError, match="geçerli fatura tarihi yok"):
            tool()


def test_market_share_year_and_partial_coverage(make_store) -> None:
    market_rows = [
        {"year": year, "country": "ALMANYA", "product_category": "Vana", "market_size_usd": 1000.0}
        for year in (2024, 2025, 2027)
    ]
    make_store(
        {
            "sales": _monthly_sales("P1", "2025-01", 6),
            "products": [{"product_id": "P1", "product_name": "Vana", "product_category": "vana"}],
            "market_data": market_rows,
        }
    )
    result = market.get_market_share_estimate()
    assert result["meta"]["year"] == 2025  # 2027 tahmin yılının satışı yok
    assert unwrap(result)[0]["market_share_pct"] == pytest.approx(180.0)
    assert any("yalnızca 2025-01-05 → 2025-06-25" in note for note in result["meta"]["notes"])
    empty = market.get_market_share_estimate(year=2024)
    assert any("satış verisi yok" in note for note in empty["meta"]["notes"])


def test_budget_matches_spelling_and_notes_incomplete_months(make_store) -> None:
    make_store(
        {
            "sales": [*_monthly_sales("P1", "2026-01", 2), _sale("son", "2026-03-03", "C1", "P1", 1, 10.0)],
            "budget": [
                {"period": f"2026-{month:02d}", "country": "ALMANYA", "target_revenue_usd": 300.0} for month in (1, 2, 3, 4)
            ],
        }
    )
    result = finance.get_budget_vs_actual("2026-01-01", "2026-04-30", group_by=["country"])
    rows = unwrap(result)["rows"]
    assert len(rows) == 1 and rows[0]["country"] == "Almanya"
    assert any("2026-03, 2026-04" in note for note in result["meta"]["notes"])
    complete = finance.get_budget_vs_actual("2026-01-01", "2026-02-28")
    assert "notes" not in complete["meta"]


def test_receivable_tools_share_the_same_rules(make_store) -> None:
    row = {"customer_id": "C1", "invoice_date": "2026-01-01", "due_date": "2026-02-01", "amount_usd": 100.0}
    make_store(
        {
            "sales": [_sale("I1", "2026-01-01", "C1", "P1", 1, 100.0)],
            "receivables": [
                {"invoice_id": "I1", **row, "paid_date": "2026-02-03", "paid_amount_usd": None},  # tamamı ödenmiş
                {"invoice_id": "I2", **row, "paid_date": None, "paid_amount_usd": 25.0},
                {"invoice_id": "I3", **row, "due_date": None, "paid_date": None, "paid_amount_usd": None},
            ],
        }
    )
    aging = unwrap(finance.get_receivables_aging())
    assert aging["totals_by_bucket"]["total_open_usd"] == pytest.approx(175.0)
    assert aging["totals_by_bucket"]["Vade tarihi yok"] == pytest.approx(100.0)
    # Müşteri ana verisinde olmayan müşteri de satırlarda görünür.
    assert aging["rows"][0]["customer_id"] == "C1" and aging["rows"][0]["total_open_usd"] == pytest.approx(175.0)
    assert unwrap(crm.get_customer_profile("C1"))["open_receivables_usd"] == pytest.approx(175.0)
    exposure = unwrap(fx.get_currency_exposure())
    assert exposure["open_receivables_by_currency"] == [{"currency": "USD", "open_usd": 175.0}]


def test_unknown_customer_profile_is_explained(make_store) -> None:
    make_store({"sales": [_sale("I1", "2026-01-01", "C1", "P1", 1, 100.0)]})
    assert any("C404" in note for note in crm.get_customer_profile("C404")["meta"]["notes"])


def test_products_missing_from_the_last_snapshot_are_out_of_stock(make_store) -> None:
    make_store(
        {
            "sales": [_sale("I1", "2026-03-15", "C1", "P1", 90, 900.0)],
            "inventory": [
                {"snapshot_date": "2026-02-28", "product_id": "P1", "warehouse": "A", "on_hand_qty": 50},
                {"snapshot_date": "2026-02-28", "product_id": "P2", "warehouse": "A", "on_hand_qty": 70},
                {"snapshot_date": "2026-03-31", "product_id": "P1", "warehouse": "A", "on_hand_qty": 20},
                {"snapshot_date": "2026-02-28", "product_id": "P3", "warehouse": "B", "on_hand_qty": 5},
            ],
        }
    )
    result = inventory.get_inventory_levels()
    assert {row["product_id"]: row["on_hand_qty"] for row in unwrap(result)} == {"P1": 20, "P3": 5}
    assert any("1 ürün-depo kaydı" in note for note in result["meta"]["notes"])


def test_last_snapshot_ignores_future_dates_and_same_day_repeats(make_store) -> None:
    make_store(
        {
            "sales": [_sale("I1", "2026-03-15", "C1", "P1", 90, 900.0)],
            "inventory": [
                {"snapshot_date": "2026-03-31 08:00", "product_id": "P1", "warehouse": "A", "on_hand_qty": 20},
                {"snapshot_date": "2026-03-31 18:00", "product_id": "P1", "warehouse": "A", "on_hand_qty": 12},
                {"snapshot_date": "2026-03-31 08:00", "product_id": "P2", "warehouse": "A", "on_hand_qty": 7},
                {"snapshot_date": "2062-03-31 08:00", "product_id": "P1", "warehouse": "A", "on_hand_qty": 999},
            ],
        }
    )
    stock = unwrap(inventory.get_inventory_levels())
    assert {row["product_id"]: row["on_hand_qty"] for row in stock} == {"P1": 12, "P2": 7}
    coverage = {row["product_id"]: row for row in unwrap(inventory.get_stock_coverage(lookback_days=90))["rows"]}
    assert coverage["P1"]["avg_daily_sales_qty"] == pytest.approx(1.0)


def test_receivable_filter_uses_the_customer_country(make_store) -> None:
    row = {"invoice_date": "2026-01-01", "due_date": "2026-02-01", "amount_usd": 100.0}
    receivables = [
        {"invoice_id": "I1", "customer_id": "C1", "country": "DE", **row},
        {"invoice_id": "I2", "customer_id": "C2", "country": "FR", **row},
    ]
    customers = [
        {"customer_id": "C1", "customer_name": "Acme", "country": "Almanya"},
        {"customer_id": "C2", "customer_name": "Globex", "country": "Fransa"},
    ]
    make_store({"receivables": receivables, "customers": customers})
    aging = unwrap(finance.get_receivables_aging(countries=["Almanya"]))
    assert aging["totals_by_bucket"]["total_open_usd"] == pytest.approx(100.0)

    # Ülke bilgisi hiçbir yerde yoksa filtre sessizce yok sayılmaz.
    make_store({"receivables": [{"invoice_id": "I1", "customer_id": "C1", **row}]})
    with pytest.raises(ValueError, match="'country' filtresi uygulanamıyor"):
        finance.get_receivables_aging(countries=["Almanya"])


def test_pipeline_country_comes_from_customers(make_store) -> None:
    make_store(
        {
            "opportunities": [
                {"opportunity_id": "O1", "customer_id": "C1", "stage": "teklif", "expected_value_usd": 100.0},
                {"opportunity_id": "O2", "customer_id": "C2", "stage": "teklif", "expected_value_usd": 900.0},
            ],
            "customers": [
                {"customer_id": "C1", "customer_name": "Acme", "country": "Almanya"},
                {"customer_id": "C2", "customer_name": "Globex", "country": "Fransa"},
            ],
        }
    )
    totals = unwrap(crm.get_pipeline(countries=["Almanya"]))["totals"]
    assert totals["open_opportunities"] == 1 and totals["pipeline_value_usd"] == pytest.approx(100.0)


def test_months_without_a_budget_are_left_out(make_store) -> None:
    make_store(
        {
            "sales": [
                _sale("I0", "2025-12-10", "C1", "P1", 1, 500.0),
                _sale("I1", "2026-01-10", "C1", "P1", 1, 900.0),
                _sale("I2", "2026-02-10", "C1", "P1", 1, 1200.0),
            ],
            "budget": [{"period": f"2026-0{month}", "target_revenue_usd": 1000.0} for month in (1, 2)],
        }
    )
    result = finance.get_budget_vs_actual("2025-12-01", "2026-02-28", group_by=["month"])
    data = unwrap(result)
    assert data["totals"]["achievement_pct"] == pytest.approx(105.0)
    assert {row["period"] for row in data["rows"]} == {"2026-01", "2026-02"}
    (note,) = result["meta"]["notes"]
    assert "2025-12" in note and "500 USD" in note

    empty = finance.get_budget_vs_actual("2025-12-01", "2025-12-31")
    assert unwrap(empty) == {
        "totals": {"target_revenue_usd": None, "actual_revenue_usd": 500.0, "achievement_pct": None}, "rows": [],
    }


def test_requested_group_includes_every_spelling(make_store) -> None:
    make_store(
        {
            "sales": [
                *_monthly_sales("P1", "2025-01", 12),
                _sale("fark", "2025-12-28", "C1", "P1", 1, 60.0, country="ALMANYA"),
            ]
        }
    )
    (row,) = unwrap(analytics.forecast_sales(horizon=1, group_by="country", group_values=["almanya"], method="naive"))
    assert row["group"] == "Almanya" and row["history_periods"] == 12
    assert row["history"][-1]["value"] == pytest.approx(360.0)
    (seasonality,) = unwrap(analytics.analyze_seasonality(group_by="country", group_values=["ALMANYA"]))
    assert seasonality["months_of_history"] == 12


def test_abc_xyz_months_follow_the_data(make_store) -> None:
    sales = [_sale(f"I{month}", f"2026-{month:02d}-10", "C1", "P1", 10, 100.0) for month in (1, 2, 3, 4)]
    make_store({"sales": [*sales, _sale("hatalı", "2062-01-10", "C1", "P1", 10, 100.0)]})
    for arguments in ({}, {"start_date": "2025", "end_date": "2026"}):
        data = unwrap(analytics.classify_abc_xyz(**arguments))
        assert data["summary"]["months"] == 4, arguments
        assert data["rows"][0]["class"] == "AX" and data["rows"][0]["avg_monthly_qty"] == pytest.approx(10.0)
        assert data["rows"][0]["revenue_usd"] == pytest.approx(400.0)


def test_cost_structure_accepts_dates_and_years(make_store) -> None:
    periods = {"2024-12": 5.0, "2025-01": 10.0, "2025-12": 12.0, "2026-01": 50.0}
    make_store(
        {
            "product_costs": [
                {"product_id": "P1", "product_name": "eski ad", "period": period, "unit_cost_usd": cost}
                for period, cost in periods.items()
            ],
            "products": [{"product_id": "P1", "product_name": "Vana", "product_category": "Vana"}],
        }
    )
    (row,) = unwrap(finance.get_cost_structure(start_period="2025-01-01", end_period="2025", product_categories=["vana"]))
    assert (row["first_period"], row["last_period"]) == ("2025-01", "2025-12")
    assert row["product_name"] == "Vana" and row["unit_cost_change_pct"] == pytest.approx(20.0)


def test_cost_column_in_the_sales_file_does_not_collide(make_store) -> None:
    make_store(
        {
            "sales": [_sale("I1", "2026-01-10", "C1", "P1", 2, 200.0, unit_cost_usd=1.0)],
            "product_costs": [{"product_id": "P1", "period": "2026-01", "unit_cost_usd": 60.0}],
        }
    )
    totals = unwrap(finance.get_product_margins())["totals"]
    assert totals["cogs_usd"] == pytest.approx(120.0)


def test_blank_currencies_stay_in_the_totals(make_store) -> None:
    make_store(
        {
            "sales": [
                _sale("I1", "2026-01-10", "C1", "P1", 1, 100.0, currency="eur", net_amount=90.0),
                _sale("I2", "2026-01-11", "C1", "P1", 1, 300.0, currency=None, net_amount=300.0),
            ],
            "fx_rates": [{"date": "2025-01-10", "currency": "EUR", "rate_to_usd": 1.0}],
        }
    )
    result = fx.get_currency_exposure()
    shares = {row["currency"]: row["revenue_share_pct"] for row in unwrap(result)["revenue_by_currency"]}
    assert shares == {"Belirtilmemiş": 75.0, "EUR": 25.0}
    assert any("1 satış satırında para birimi yazılmamış" in note for note in result["meta"]["notes"])
    impact = unwrap(fx.get_fx_impact_on_revenue("2026-01-01", "2026-01-31", "2025-01-01", "2025-01-31"))
    assert impact["totals"]["revenue_usd_without_base_rate"] == pytest.approx(300.0)


def test_product_without_hs_code_does_not_match_everything(make_store) -> None:
    make_store(
        {
            "products": [
                {"product_id": "P1", "product_name": "Vana", "product_category": "Vana", "hs_code": "84818099"},
                {"product_id": "P9", "product_name": "Yeni", "product_category": "Vana", "hs_code": None},
            ],
            "tariffs": [{"hs_code": "848180", "destination_country": "Irak", "mfn_rate_pct": 5.0}],
            "trade_restrictions": [
                {"country": "Irak", "restriction_type": "lisans", "description": "Vana lisansı", "hs_code_prefix": "8481"},
                {"country": "Irak", "restriction_type": "yaptırım", "description": "Genel", "hs_code_prefix": None},
            ],
        }
    )
    tariffs = trade.get_tariff_rates(product_ids=["P9"])
    assert unwrap(tariffs) == [] and "P9" in tariffs["meta"]["notes"][0]
    restrictions = trade.check_trade_restrictions(countries=["Irak"], product_ids=["P9"])
    assert [row["restriction_type"] for row in unwrap(restrictions)] == ["yaptırım"]
    assert any("P9" in note for note in restrictions["meta"]["notes"])
    assert len(unwrap(trade.get_tariff_rates())) == 1


def test_volatility_is_annualized_by_observation_frequency(make_store) -> None:
    rates = [1.0, 1.1, 1.0, 1.1, 1.0, 1.1]
    days = pd.date_range("2026-01-31", periods=6, freq="ME")
    make_store(
        {
            "sales": [_sale("I1", "2026-01-01", "C1", "P1", 1, 1.0)],
            "fx_rates": [
                {"date": day.date().isoformat(), "currency": "EUR", "rate_to_usd": rate} for day, rate in zip(days, rates)
            ],
        }
    )
    deviation = pd.Series(rates).pct_change().dropna().std()
    row = unwrap(fx.get_fx_volatility())[0]
    # Aylık kurda √12 civarı; günlük kabul edilseydi √252 ile çarpılırdı.
    assert row["annualized_volatility_pct"] == pytest.approx(deviation * 12**0.5 * 100, rel=0.03)


def test_missing_table_raises_clear_error(make_store) -> None:
    make_store({"sales": [_sale("I1", "2026-01-01", "C1", "P1", 1, 1.0)]})
    with pytest.raises(LookupError, match="shipments"):
        logistics.get_shipments()


# ---------------------------------------------------------------------------
# Ortak yardımcılar
# ---------------------------------------------------------------------------


def test_clean_converts_numpy_and_pandas_values() -> None:
    import numpy as np

    value = common.clean(
        {
            "a": np.int64(3),
            "b": np.float64("nan"),
            "c": float("inf"),
            "d": pd.Timestamp("2026-01-02"),
            "e": pd.NaT,
            "f": np.bool_(True),
            "g": [pd.Period("2026-01", freq="M"), pd.NA],
            "h": 1.234567,
        }
    )
    assert value == {
        "a": 3,
        "b": None,
        "c": None,
        "d": "2026-01-02T00:00:00",
        "e": None,
        "f": True,
        "g": ["2026-01", None],
        "h": 1.2346,
    }


def test_records_limit_and_envelope_truncation_flag() -> None:
    frame = pd.DataFrame({"x": range(5)})
    rows = common.records(frame, 2)
    assert rows == [{"x": 0}, {"x": 1}]
    meta = common.envelope(rows, total_rows=5)["meta"]
    assert meta == {"total_rows": 5, "returned_rows": 2, "truncated": True}


def test_resolve_dimensions_validation() -> None:
    frame = pd.DataFrame({"invoice_date": pd.to_datetime(["2026-01-15"]), "country": ["Almanya"]})
    result, columns = common.resolve_dimensions(frame, ["country", "quarter", "country"], "invoice_date")
    assert columns == ["country", "quarter"]
    assert result["quarter"].tolist() == ["2026Q1"]
    with pytest.raises(ValueError, match="Geçersiz gruplama"):
        common.resolve_dimensions(frame, ["renk"], "invoice_date")
    with pytest.raises(ValueError, match="veri sütunu bulunamadı"):
        common.resolve_dimensions(frame, ["channel"], "invoice_date")
