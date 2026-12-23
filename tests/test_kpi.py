"""``export_intel.kpi`` gösterge panosu hesaplarının testleri (model çağrısı yapılmaz)."""

from __future__ import annotations

import json
from datetime import date

import pandas as pd
import pytest

from export_intel.data.store import DataStore
from export_intel.kpi import KPI, compute_kpis, resolve_period


def _sale(invoice: str, day: str, customer: str, product: str, quantity: float, amount: float, country: str) -> dict:
    return {
        "invoice_id": invoice,
        "invoice_date": day,
        "customer_id": customer,
        "product_id": product,
        "country": country,
        "quantity": quantity,
        "net_amount_usd": amount,
    }


def _receivable(invoice: str, customer: str, invoice_date: str, due: str, amount: float, paid: str | None = None) -> dict:
    return {
        "invoice_id": invoice,
        "customer_id": customer,
        "invoice_date": invoice_date,
        "due_date": due,
        "amount_usd": amount,
        "paid_date": paid,
        "paid_amount_usd": amount if paid else None,
    }


@pytest.fixture
def kpi_store(make_store) -> DataStore:
    """Önceki yıl: 2025-01/02 (1.500 USD), bu yıl: 2026-01/02 (2.200 USD)."""
    return make_store(
        {
            "sales": [
                _sale("I1", "2025-01-10", "C1", "P1", 10, 1000.0, "Almanya"),
                _sale("I2", "2025-02-10", "C2", "P1", 5, 500.0, "Fransa"),
                _sale("I3", "2026-01-10", "C1", "P1", 12, 1200.0, "Almanya"),
                _sale("I4", "2026-02-10", "C3", "P2", 4, 800.0, "Fransa"),
                _sale("I5", "2026-02-20", "C1", "P2", 1, 200.0, "Almanya"),
            ],
            "products": [
                {"product_id": "P1", "product_name": "Vana", "product_category": "Vana", "standard_cost_usd": 60.0},
                {"product_id": "P2", "product_name": "Pompa", "product_category": "Pompa", "standard_cost_usd": 150.0},
            ],
            "customers": [
                {"customer_id": "C1", "customer_name": "Acme", "country": "Almanya"},
                {"customer_id": "C2", "customer_name": "Globex", "country": "Fransa"},
                {"customer_id": "C3", "customer_name": "Initech", "country": "Fransa"},
            ],
            "budget": [
                {"period": "2026-01", "target_revenue_usd": 1000.0},
                {"period": "2026-02", "target_revenue_usd": 1000.0},
            ],
            "receivables": [
                _receivable("I1", "C1", "2025-01-10", "2025-02-09", 1000.0, paid="2025-02-05"),
                _receivable("I2", "C2", "2025-02-10", "2025-03-12", 500.0),  # hiç ödenmedi → 2026'da 90+
                _receivable("I3", "C1", "2026-01-10", "2026-02-09", 1200.0, paid="2026-02-20"),
                _receivable("I4", "C3", "2026-02-10", "2026-03-12", 800.0),  # vadesi gelmemiş
                _receivable("I5", "C1", "2026-02-20", "2026-02-25", 200.0),  # 3 gün gecikmiş
            ],
        },
        activate=False,
    )


def test_default_period_ends_with_the_company_data(kpi_store) -> None:
    # Fransa'nın son satışı 10 Şubat; dönem yine de şirket verisinin sonuna kadar sürer.
    assert compute_kpis(kpi_store, countries=["Fransa"]).end_date == date(2026, 2, 20)


def test_numbers_read_by_assumption_are_noted(make_store) -> None:
    sale = _sale("I1", "2026-01-10", "C1", "P1", 1, 100.0, "Almanya") | {"quantity": "1.234", "net_amount_usd": 100}
    data_store = make_store({"sales": [sale]}, activate=False)
    assert any(note.startswith("sales.quantity: 1 değerin") for note in compute_kpis(data_store).notes)


def test_resolve_period() -> None:
    sales = pd.DataFrame({"invoice_date": pd.to_datetime(["2026-03-05", "2026-11-17"])})
    start, end = resolve_period(sales, None, None, months=12)
    assert (start, end) == (pd.Timestamp("2025-12-01"), pd.Timestamp("2026-11-17"))
    assert resolve_period(sales, date(2026, 1, 1), date(2026, 1, 31))[0] == pd.Timestamp("2026-01-01")
    with pytest.raises(ValueError, match="birlikte"):
        resolve_period(sales, date(2026, 1, 1), None)
    with pytest.raises(ValueError, match="sonra olamaz"):
        resolve_period(sales, date(2026, 2, 1), date(2026, 1, 1))


def test_kpi_change_and_trend() -> None:
    assert KPI("a", "A", "G", "USD", 110, 100).change == pytest.approx(10.0)
    rate = KPI("b", "B", "G", "%", 12.5, 10.0, higher_is_better=False)
    assert rate.change == pytest.approx(2.5) and rate.change_unit == "puan" and rate.trend == "olumsuz"
    assert KPI("c", "C", "G", "USD", 5, 0).change is None  # sıfırdan değişim tanımsız
    assert KPI("d", "D", "G", "USD", float("nan"), None).to_dict()["value"] is None
    assert KPI("e", "E", "G", "USD", 90, 100, higher_is_better=None).trend is None


def test_compute_kpis_hand_made_data(kpi_store) -> None:
    snapshot = compute_kpis(kpi_store, start_date=date(2026, 1, 1), end_date=date(2026, 2, 28))
    assert (snapshot.previous_start_date, snapshot.previous_end_date) == (date(2025, 1, 1), date(2025, 2, 28))

    revenue = snapshot.kpi("revenue_usd")
    assert (revenue.value, revenue.previous) == (2200.0, 1500.0)
    assert revenue.change == pytest.approx(700 / 1500 * 100) and revenue.trend == "olumlu"
    assert snapshot.kpi("invoice_count").value == 3
    assert snapshot.kpi("active_customers").value == 2
    assert snapshot.kpi("avg_invoice_value_usd").value == pytest.approx(2200 / 3)
    new_customers = snapshot.kpi("new_customers")
    assert new_customers.value == 1 and new_customers.previous is None  # 2025 öncesi geçmiş yok

    margin = snapshot.kpi("gross_margin_pct")
    assert margin.value == pytest.approx((2200 - 12 * 60 - 5 * 150) / 2200 * 100)
    assert margin.previous == pytest.approx(40.0)
    assert margin.trend == "olumsuz"
    assert snapshot.kpi("contribution_margin_pct") is None  # sevkiyat verisi yok

    budget = snapshot.kpi("budget_achievement_pct")
    assert budget.value == pytest.approx(110.0) and budget.previous is None
    assert snapshot.kpi("budget_target_usd").value == pytest.approx(2000.0)

    assert snapshot.kpi("open_receivables_usd").value == pytest.approx(1500.0)
    assert snapshot.kpi("open_receivables_usd").previous == pytest.approx(500.0)
    overdue = snapshot.kpi("overdue_ratio_pct")
    assert overdue.value == pytest.approx(700 / 1500 * 100) and overdue.previous == pytest.approx(0.0)
    assert overdue.trend == "olumsuz"
    assert snapshot.kpi("overdue_90_usd").value == pytest.approx(500.0)
    assert snapshot.kpi("dso_days").value == pytest.approx(1500 / 2200 * 59)
    assert snapshot.kpi("dso_days").previous == pytest.approx(500 / 1500 * 59)

    assert snapshot.kpi("top5_customer_share_pct").value == pytest.approx(100.0)
    assert snapshot.kpi("customer_hhi").value == pytest.approx((1400 / 22) ** 2 + (800 / 22) ** 2)

    assert snapshot.top_countries[0] == {
        "country": "Almanya",
        "revenue_usd": 1400.0,
        "share_pct": pytest.approx(1400 / 22),
        "previous_revenue_usd": 1000.0,
        "change_pct": pytest.approx(40.0),
    }
    assert snapshot.top_customers[0]["customer_name"] == "Acme"
    assert snapshot.top_customers[1]["customer_id"] == "C3"
    assert snapshot.top_customers[1]["previous_revenue_usd"] == 0.0 and snapshot.top_customers[1]["change_pct"] is None
    assert any("2025-01-10 tarihinde başlıyor" in note for note in snapshot.notes)
    json.dumps(snapshot.to_dict(), allow_nan=False)


def test_default_period_ends_at_last_invoice(kpi_store) -> None:
    snapshot = compute_kpis(kpi_store, months=2)
    assert (snapshot.start_date, snapshot.end_date) == (date(2026, 1, 1), date(2026, 2, 20))
    assert snapshot.kpi("revenue_usd").previous == pytest.approx(1500.0)


def test_budget_target_is_prorated_for_partial_months(kpi_store) -> None:
    snapshot = compute_kpis(kpi_store, start_date=date(2026, 1, 1), end_date=date(2026, 2, 14))
    assert snapshot.kpi("budget_target_usd").value == pytest.approx(1000 + 1000 * 14 / 28)
    assert snapshot.kpi("budget_achievement_pct").value == pytest.approx(2000 / 1500 * 100)


def test_filters_apply_to_sales_and_receivables(kpi_store) -> None:
    snapshot = compute_kpis(kpi_store, start_date=date(2026, 1, 1), end_date=date(2026, 2, 28), countries=["fransa"])
    assert snapshot.kpi("revenue_usd").value == pytest.approx(800.0)
    assert snapshot.kpi("budget_achievement_pct") is None  # bütçede ülke kırılımı yok
    assert any("'country' sütunu" in note for note in snapshot.notes)
    assert snapshot.kpi("open_receivables_usd").value == pytest.approx(1300.0)  # I2 + I4
    assert snapshot.filters == {"countries": ["fransa"], "product_categories": []}


def test_minimal_data_skips_optional_blocks(make_store) -> None:
    data_store = make_store({"sales": [_sale("I1", "2026-05-10", "C1", "P1", 1, 100.0, "Almanya")]}, activate=False)
    snapshot = compute_kpis(data_store, months=3)
    groups = {item.group for item in snapshot.kpis}
    assert groups == {"Satış", "Yoğunlaşma"}
    assert all(item.previous is None for item in snapshot.kpis)
    assert snapshot.kpi("new_customers").value is None
    assert any("Maliyet verisi" in note for note in snapshot.notes)
    assert any("karşılaştırma yapılamadı" in note for note in snapshot.notes)


def test_errors(make_store, tmp_path) -> None:
    with pytest.raises(LookupError, match="sales"):
        compute_kpis(tmp_path)
    data_store = make_store({"sales": [_sale("I1", "2026-05-10", "C1", "P1", 1, 100.0, "Almanya")]}, activate=False)
    with pytest.raises(ValueError, match="satış bulunamadı"):
        compute_kpis(data_store, countries=["Japonya"])


def test_sample_data_snapshot(sample_dir, _shared_sample_store) -> None:
    snapshot = compute_kpis(sample_dir)
    assert snapshot.start_date == date(2025, 12, 1)
    assert snapshot.end_date.strftime("%Y-%m") == "2026-11"
    assert {item.group for item in snapshot.kpis} == {"Satış", "Kârlılık", "Bütçe", "Alacak", "Yoğunlaşma"}
    sales = _shared_sample_store.table("sales")
    in_period = sales[(sales["invoice_date"] >= "2025-12-01") & (sales["invoice_date"] <= pd.Timestamp(snapshot.end_date))]
    assert snapshot.kpi("revenue_usd").value == pytest.approx(in_period["net_amount_usd"].sum(), rel=1e-9)
    assert snapshot.kpi("contribution_margin_pct").value < snapshot.kpi("gross_margin_pct").value
    assert len(snapshot.top_countries) == 5 and len(snapshot.top_customers) == 5
    assert all(item.previous is not None for item in snapshot.kpis if item.key != "new_customers")
    json.dumps(snapshot.to_dict(), allow_nan=False)
