"""Örnek veri üreticisinin testleri."""

from __future__ import annotations

import pandas as pd
import pytest

from export_intel.data import TABLES, DataStore
from export_intel.data.validation import validate_data
from export_intel.sample_data import build_sample_tables, write_sample_data


def test_builds_every_table_with_required_columns() -> None:
    tables = build_sample_tables(months=18, end_month="2026-06", seed=1)
    assert set(tables) == set(TABLES)
    for name, frame in tables.items():
        spec = TABLES[name]
        missing = [column for column in spec.required_columns if column not in frame.columns]
        assert not missing, (name, missing)
        assert not [column for column in frame.columns if str(column).startswith("_")], name
        assert len(frame) > 0, name


def test_same_seed_gives_same_data() -> None:
    first = build_sample_tables(months=12, end_month="2026-06", seed=3)
    second = build_sample_tables(months=12, end_month="2026-06", seed=3)
    for name in first:
        pd.testing.assert_frame_equal(first[name], second[name])
    other = build_sample_tables(months=12, end_month="2026-06", seed=4)
    assert not first["sales"].equals(other["sales"])


def test_sales_cover_requested_window() -> None:
    tables = build_sample_tables(months=24, end_month="2026-11", seed=5)
    dates = pd.to_datetime(tables["sales"]["invoice_date"])
    assert dates.min() >= pd.Timestamp("2024-12-01")
    assert dates.max() <= pd.Timestamp("2026-11-30")
    assert dates.dt.to_period("M").nunique() == 24


def test_tables_are_consistent_with_each_other() -> None:
    tables = build_sample_tables(months=24, end_month="2026-11", seed=5)
    sales = tables["sales"]
    assert set(sales["customer_id"]) <= set(tables["customers"]["customer_id"])
    assert set(sales["product_id"]) <= set(tables["products"]["product_id"])
    assert set(tables["shipments"]["invoice_id"]) <= set(sales["invoice_id"])
    assert (sales["quantity"] > 0).all()
    assert (sales["discount_usd"] >= 0).all()

    receivables = tables["receivables"].set_index("invoice_id")
    assert receivables.index.is_unique
    invoice_totals = sales.groupby("invoice_id")["net_amount_usd"].sum()
    difference = (receivables["amount_usd"] - invoice_totals.reindex(receivables.index)).abs()
    assert difference.max() < 0.05

    # Döviz cinsi tutar × kur ≈ USD tutarı
    converted = sales["net_amount"] * sales["fx_rate_to_usd"]
    assert ((converted - sales["net_amount_usd"]).abs() <= 0.02 + sales["net_amount_usd"] * 1e-6).all()


def test_contains_patterns_the_agents_should_find() -> None:
    tables = build_sample_tables(months=30, end_month="2026-11", seed=7)
    sales = tables["sales"].assign(invoice_date=lambda frame: pd.to_datetime(frame["invoice_date"]))

    early_customers = set(sales.loc[sales["invoice_date"] < "2025-06-01", "customer_id"])
    recent_customers = set(sales.loc[sales["invoice_date"] >= "2026-09-01", "customer_id"])
    assert early_customers - recent_customers, "siparişi duran müşteri bulunmalı"

    products = tables["products"]
    assert (products["standard_cost_usd"] > products["list_price_usd"] * 0.95).any(), "zarar eden ürün bulunmalı"
    assert tables["receivables"]["paid_date"].isna().any(), "açık alacak bulunmalı"

    gross = sales["net_amount_usd"] + sales["discount_usd"]
    assert (sales["discount_usd"] / gross > 0.4).any(), "aşırı iskontolu satır bulunmalı"

    per_period = sales.groupby(sales["invoice_date"].dt.to_period("M"))["net_amount_usd"].sum()
    by_month = per_period.groupby(per_period.index.month).mean()
    assert 8 in by_month.nsmallest(2).index, "Ağustos en düşük aylardan biri olmalı"
    assert by_month[8] < 0.85 * by_month.mean()


def test_rejects_invalid_parameters() -> None:
    with pytest.raises(ValueError, match="Ay sayısı"):
        build_sample_tables(months=3)
    with pytest.raises(ValueError, match="bitiş ayı"):
        build_sample_tables(months=12, end_month="2026")
    with pytest.raises(ValueError, match="bitiş ayı"):
        build_sample_tables(months=12, end_month="2026-13")


def test_write_refuses_to_overwrite_existing_data(tmp_path) -> None:
    (tmp_path / "sales.parquet").write_text("gerçek veri", encoding="utf-8")
    with pytest.raises(FileExistsError, match="sales.parquet"):
        write_sample_data(tmp_path, months=6, end_month="2026-06")
    # Farklı uzantılı dosya okuma önceliğini bozacağı için overwrite ile de yazılmaz.
    with pytest.raises(FileExistsError):
        write_sample_data(tmp_path, months=6, end_month="2026-06", overwrite=True)
    assert (tmp_path / "sales.parquet").read_text(encoding="utf-8") == "gerçek veri"


def test_write_overwrites_same_format_only_when_asked(tmp_path) -> None:
    write_sample_data(tmp_path, months=6, end_month="2026-06", seed=1)
    with pytest.raises(FileExistsError):
        write_sample_data(tmp_path, months=6, end_month="2026-06", seed=1)
    result = write_sample_data(tmp_path, months=6, end_month="2026-06", seed=2, overwrite=True)
    assert result.files["sales"].exists()


@pytest.mark.parametrize("fmt", ["csv", "parquet", "xlsx"])
def test_written_files_load_and_pass_validation(tmp_path, fmt: str) -> None:
    result = write_sample_data(tmp_path, months=13, end_month="2026-06", seed=11, fmt=fmt)
    assert (result.first_month, result.last_month) == ("2025-06", "2026-06")
    assert all(path.suffix == f".{fmt}" for path in result.files.values())

    data_store = DataStore(tmp_path)
    for name in TABLES:
        assert len(data_store.table(name)) == result.row_counts[name], name

    report = validate_data(tmp_path)
    assert report.ok, [issue.message for issue in report.errors]
    assert not report.warnings, [issue.message for issue in report.warnings]
