"""Veri deposu, filtreler ve kârlılık hesaplarının testleri."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from export_intel.data import DataNotAvailableError, DataSchemaError, DataStore
from export_intel.data.filters import (
    apply_sales_filters,
    as_list,
    collect_filter_notes,
    common_spellings,
    filter_dates,
    filter_values,
    match_key,
    unify_spellings,
)
from export_intel.data.metrics import (
    UNDATED_BUCKET,
    logistics_cost_by_invoice,
    margin_table,
    open_receivables,
    pct_change,
    safe_ratio,
    sales_with_costs,
    summarize_sales,
)
from export_intel.data.periods import complete_periods
from export_intel.data.store import to_datetimes, to_period_strings

# ---------------------------------------------------------------------------
# DataStore
# ---------------------------------------------------------------------------


def _write(path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def test_id_columns_are_read_as_text(tmp_path) -> None:
    _write(
        tmp_path / "products.csv",
        "product_id,product_name,product_category,hs_code\n"
        "001,Vana,Vana,080222\n"
        "002,Pompa,Pompa,\n"
        "003,Filtre,Filtre,1001\n",
    )
    products = DataStore(tmp_path).table("products")
    assert products["product_id"].tolist() == ["001", "002", "003"]
    assert products.loc[0, "hs_code"] == "080222"  # baştaki sıfır korunur
    assert products.loc[2, "hs_code"] == "1001"  # boş hücre yüzünden "1001.0" olmaz
    assert pd.isna(products.loc[1, "hs_code"])


def test_headers_are_trimmed_and_bom_is_ignored(tmp_path) -> None:
    (tmp_path / "customers.csv").write_bytes(
        "\ufeffcustomer_id , customer_name,country\n C1 ,Acme GmbH,Almanya\n".encode("utf-8")
    )
    customers = DataStore(tmp_path).table("customers")
    assert list(customers.columns) == ["customer_id", "customer_name", "country"]
    assert customers.loc[0, "customer_id"] == "C1"


def test_missing_required_column_raises(tmp_path) -> None:
    _write(tmp_path / "customers.csv", "customer_id,country\nC1,Almanya\n")
    with pytest.raises(DataSchemaError, match="customer_name"):
        DataStore(tmp_path).table("customers")


def test_missing_and_unknown_tables(tmp_path) -> None:
    data_store = DataStore(tmp_path)
    assert not data_store.has("sales")
    assert data_store.available_tables()["sales"] is None
    with pytest.raises(DataNotAvailableError):
        data_store.table("sales")
    with pytest.raises(KeyError, match="Bilinmeyen tablo"):
        data_store.table("olmayan_tablo")


def test_parquet_has_priority_over_csv(tmp_path) -> None:
    pd.DataFrame({"customer_id": ["P"], "customer_name": ["Parquet"], "country": ["X"]}).to_parquet(
        tmp_path / "customers.parquet"
    )
    _write(tmp_path / "customers.csv", "customer_id,customer_name,country\nC,Csv,Y\n")
    data_store = DataStore(tmp_path)
    assert data_store.path_for("customers").suffix == ".parquet"
    assert data_store.table("customers").loc[0, "customer_name"] == "Parquet"


def test_excel_files_are_supported(tmp_path) -> None:
    pd.DataFrame(
        {"product_id": ["007"], "product_name": ["X"], "product_category": ["Y"], "hs_code": ["0102"]}
    ).to_excel(tmp_path / "products.xlsx", index=False)
    products = DataStore(tmp_path).table("products")
    assert products.loc[0, "product_id"] == "007"
    assert products.loc[0, "hs_code"] == "0102"


def test_types_are_normalized(tmp_path) -> None:
    _write(
        tmp_path / "product_costs.csv",
        "product_id,period,unit_cost_usd\nP1,2026-01,10.5\nP1,2026-02-01,abc\nP1,olmayan,12\n",
    )
    costs = DataStore(tmp_path).table("product_costs")
    assert costs["period"].tolist()[:2] == ["2026-01", "2026-02"]
    assert pd.isna(costs.loc[2, "period"])  # okunamayan dönem "NaT" metni değil, boş değer olur
    assert costs.loc[0, "unit_cost_usd"] == 10.5
    assert pd.isna(costs.loc[1, "unit_cost_usd"])


def test_period_strings_accept_mixed_inputs() -> None:
    values = pd.Series(["2026-03", "2026-04-15", None, pd.Timestamp("2026-05-20"), ""], dtype=object)
    result = to_period_strings(values)
    assert result.iloc[0] == "2026-03"
    assert result.iloc[1] == "2026-04"
    assert pd.isna(result.iloc[2])
    assert result.iloc[3] == "2026-05"
    assert pd.isna(result.iloc[4])


def test_mixed_date_formats_are_not_lost(tmp_path) -> None:
    _write(
        tmp_path / "sales.csv",
        "invoice_id,invoice_date,customer_id,product_id,country,quantity,net_amount_usd\n"
        "I1,2026-01-05,C1,P1,Almanya,1,10\n"
        "I2,2026-01-31 18:00,C1,P1,Almanya,1,10\n"
        "I3,2026-02-01T08:30:00,C1,P1,Almanya,1,10\n"
        "I4,31/02/2026,C1,P1,Almanya,1,10\n",
    )
    dates = DataStore(tmp_path).table("sales")["invoice_date"]
    assert dates.iloc[:3].tolist() == [
        pd.Timestamp("2026-01-05"),
        pd.Timestamp("2026-01-31 18:00"),
        pd.Timestamp("2026-02-01 08:30"),
    ]
    assert pd.isna(dates.iloc[3])


def test_to_datetimes_reads_day_first_and_keeps_datetimes() -> None:
    values = pd.Series(["15.03.2026", "16.03.2026", None], dtype=object)
    assert to_datetimes(values).iloc[:2].tolist() == [pd.Timestamp("2026-03-15"), pd.Timestamp("2026-03-16")]
    already = pd.Series(pd.to_datetime(["2026-01-01"]))
    assert to_datetimes(already) is already


def test_table_returns_copy_that_does_not_leak_new_columns(tmp_path) -> None:
    _write(tmp_path / "customers.csv", "customer_id,customer_name,country\nC1,A,Almanya\n")
    data_store = DataStore(tmp_path)
    frame = data_store.table("customers")
    frame["yeni"] = 1
    assert "yeni" not in data_store.table("customers").columns


def test_enriched_sales_joins_master_data(make_store) -> None:
    data_store = make_store(
        {
            "sales": [
                {"invoice_id": "I1", "invoice_date": "2026-01-10", "customer_id": "C1", "product_id": "P1",
                 "country": "Almanya", "quantity": 4, "net_amount_usd": 100.0},
                {"invoice_id": "I2", "invoice_date": "2026-01-11", "customer_id": "C2", "product_id": "P9",
                 "country": "Fransa", "quantity": 0, "net_amount_usd": 50.0},
            ],
            "products": [{"product_id": "P1", "product_name": "Vana", "product_category": "Vana"}],
            "customers": [{"customer_id": "C1", "customer_name": "Acme", "country": "Almanya", "segment": "stratejik"}],
        },
        activate=False,
    )
    sales = data_store.sales()
    assert sales.loc[0, "product_name"] == "Vana"
    assert sales.loc[0, "customer_name"] == "Acme"
    assert sales.loc[0, "segment"] == "stratejik"
    assert sales.loc[0, "unit_price_usd"] == 25.0
    assert pd.isna(sales.loc[1, "unit_price_usd"])  # sıfır miktarda birim fiyat tanımsız
    assert pd.isna(sales.loc[1, "product_name"])  # katalogda olmayan ürün


def test_enriched_sales_without_products_gets_placeholder_category(make_store) -> None:
    data_store = make_store(
        {
            "sales": [
                {"invoice_id": "I1", "invoice_date": "2026-01-10", "customer_id": "C1", "product_id": "P1",
                 "country": "Almanya", "quantity": 1, "net_amount_usd": 10.0}
            ]
        },
        activate=False,
    )
    assert data_store.sales()["product_category"].tolist() == ["Belirtilmemiş"]


# ---------------------------------------------------------------------------
# Filtreler
# ---------------------------------------------------------------------------


def test_as_list() -> None:
    assert as_list(None) == []
    assert as_list("Almanya, Fransa ,") == ["Almanya", "Fransa"]
    assert as_list([" A ", "", 3]) == ["A", "3"]


def test_filter_dates_includes_end_day() -> None:
    frame = pd.DataFrame({"d": pd.to_datetime(["2026-01-01", "2026-01-31 18:00", "2026-02-01"], format="ISO8601")})
    assert len(filter_dates(frame, "d", "2026-01-01", "2026-01-31")) == 2
    assert len(filter_dates(frame, "d", "2026-02-01", None)) == 1
    assert len(filter_dates(frame, "olmayan", "2026-02-01", None)) == 3


def test_filter_values_is_case_insensitive() -> None:
    frame = pd.DataFrame({"country": ["Almanya", "FRANSA", "İtalya"]})
    assert filter_values(frame, "country", ["almanya", "fransa"])["country"].tolist() == ["Almanya", "FRANSA"]
    assert len(filter_values(frame, "country", None)) == 3


def test_filter_values_ignores_turkish_dotted_i_differences() -> None:
    frame = pd.DataFrame({"country": ["İtalya", "Irak", "İRAN", "Kıbrıs", None]})
    wanted = ["italya", "IRAK", "İran", "KIBRIS"]
    assert filter_values(frame, "country", wanted)["country"].tolist() == ["İtalya", "Irak", "İRAN", "Kıbrıs"]
    assert match_key(" Güney  Kore ") == match_key("GÜNEY KORE")
    assert match_key("İtalya") == match_key("ITALYA") == match_key("I\u0307talya")


def test_unmatched_filter_values_are_explained() -> None:
    frame = pd.DataFrame(
        {
            "invoice_date": pd.to_datetime(["2026-01-05", "2026-02-05"]),
            "country": ["Almanya", "Fransa"],
            "product_category": ["Vana", "Pompa"],
        }
    )
    with collect_filter_notes() as notes:
        result = apply_sales_filters(frame, countries=["Germany", "fransa"])
    assert result["country"].tolist() == ["Fransa"]
    assert len(notes) == 1
    assert "Germany" in notes[0] and "Almanya, Fransa" in notes[0]

    # Değer veride var ama seçilen tarihte satışı yok: "veride yok" denmez.
    with collect_filter_notes() as notes:
        assert apply_sales_filters(frame, "2026-02-01", None, countries=["Almanya"]).empty
        assert apply_sales_filters(frame, countries=["Almanya"], product_categories=["Pompa"]).empty
    assert notes == []

    many = pd.DataFrame({"product_id": [f"P{index:03d}" for index in range(100)]})
    with collect_filter_notes() as notes:
        filter_values(many, "product_id", ["P0077"])
    assert "Benzer değerler" in notes[0] and "P007" in notes[0]
    filter_values(frame, "country", ["Germany"])  # toplayıcı yokken not tutulmaz


def test_filter_on_a_missing_column_is_an_error() -> None:
    frame = pd.DataFrame({"customer_id": ["C1", "C2"]})
    with pytest.raises(ValueError, match="'country' sütunu yok"):
        filter_values(frame, "country", ["Almanya"])
    with pytest.raises(ValueError, match="'invoice_date' sütunu yok"):
        filter_dates(frame, "invoice_date", "2026-01-01")
    assert len(filter_values(frame, "country", None)) == len(filter_dates(frame, "invoice_date")) == 2


def test_spellings_are_unified_to_the_most_common_one() -> None:
    spellings = common_spellings(pd.Series(["ALMANYA", "Almanya", "Almanya", None, "İtalya"]))
    assert list(spellings.values()) == ["Almanya", "İtalya"]
    unified = unify_spellings(pd.Series(["almanya", "ITALYA", "Japonya", None]), spellings)
    assert unified.iloc[:3].tolist() == ["Almanya", "İtalya", "Japonya"] and pd.isna(unified.iloc[3])


def test_store_reports_numbers_read_by_assumption(tmp_path) -> None:
    _write(
        tmp_path / "sales.csv",
        "invoice_id;invoice_date;customer_id;product_id;country;quantity;net_amount_usd\n"
        "I1;2026-01-05;C1;P1;Almanya;1.234;500\n",
    )
    data_store = DataStore(tmp_path)
    assert data_store.reading_notes() == []
    assert data_store.sales()["quantity"].tolist() == [1234]
    (note,) = data_store.reading_notes()
    assert note.startswith("sales.quantity: 1 değerin") and "validate-data" in note


def test_apply_sales_filters_combines_conditions() -> None:
    frame = pd.DataFrame(
        {
            "invoice_date": pd.to_datetime(["2026-01-05", "2026-02-05", "2026-02-06"]),
            "country": ["Almanya", "Almanya", "Fransa"],
            "product_category": ["Vana", "Pompa", "Vana"],
            "product_id": ["P1", "P2", "P1"],
            "customer_id": ["C1", "C1", "C2"],
        }
    )
    result = apply_sales_filters(frame, "2026-02-01", "2026-02-28", countries=["Almanya"])
    assert result["product_id"].tolist() == ["P2"]
    assert apply_sales_filters(frame, product_categories="Vana", customer_ids=["C2"])["country"].tolist() == ["Fransa"]


# ---------------------------------------------------------------------------
# Metrikler ve marjlar
# ---------------------------------------------------------------------------


def test_safe_ratio_and_pct_change() -> None:
    assert math.isnan(safe_ratio(1.0, 0))
    assert safe_ratio(6.0, 3.0) == 2.0
    series = safe_ratio(pd.Series([1.0, 2.0]), pd.Series([0.0, 4.0]))
    assert math.isnan(series.iloc[0]) and series.iloc[1] == 0.5
    assert pct_change(110, 100) == pytest.approx(10.0)
    assert pct_change(-50, -100) == pytest.approx(50.0)
    assert pct_change(5, 0) is None
    assert pct_change(np.nan, 10) is None


@pytest.fixture
def margin_store(make_store):
    return make_store(
        {
            "sales": [
                {"invoice_id": "I1", "invoice_date": "2026-01-10", "customer_id": "C1", "product_id": "P1",
                 "country": "Almanya", "quantity": 10, "net_amount_usd": 1000.0, "discount_usd": 100.0},
                {"invoice_id": "I1", "invoice_date": "2026-01-10", "customer_id": "C1", "product_id": "P2",
                 "country": "Almanya", "quantity": 5, "net_amount_usd": 3000.0, "discount_usd": 0.0},
                {"invoice_id": "I2", "invoice_date": "2026-02-05", "customer_id": "C2", "product_id": "P1",
                 "country": "Fransa", "quantity": 20, "net_amount_usd": 1800.0, "discount_usd": 200.0},
            ],
            "products": [
                {"product_id": "P1", "product_name": "Vana", "product_category": "A", "standard_cost_usd": 60.0},
                {"product_id": "P2", "product_name": "Pompa", "product_category": "B", "standard_cost_usd": 400.0},
            ],
            "product_costs": [{"product_id": "P1", "period": "2026-01", "unit_cost_usd": 50.0}],
            "shipments": [
                {"shipment_id": "S1", "invoice_id": "I1", "ship_date": "2026-01-11", "destination_country": "Almanya",
                 "freight_cost_usd": 300.0, "insurance_cost_usd": 20.0, "customs_cost_usd": 50.0,
                 "other_cost_usd": 30.0},
                {"shipment_id": "S2", "invoice_id": "I2", "ship_date": "2026-02-06", "destination_country": "Fransa",
                 "freight_cost_usd": 100.0, "insurance_cost_usd": None, "customs_cost_usd": None,
                 "other_cost_usd": None},
            ],
        }
    )


def test_logistics_cost_by_invoice(margin_store) -> None:
    costs = logistics_cost_by_invoice(margin_store)
    assert costs.to_dict() == {"I1": 400.0, "I2": 100.0}


def test_sales_with_costs_allocates_logistics_and_uses_monthly_costs(margin_store) -> None:
    frame = sales_with_costs(margin_store).set_index(["invoice_id", "product_id"])
    # Lojistik maliyeti fatura içinde net tutar oranında dağıtılır.
    assert frame.loc[("I1", "P1"), "logistics_cost_usd"] == pytest.approx(100.0)
    assert frame.loc[("I1", "P2"), "logistics_cost_usd"] == pytest.approx(300.0)
    assert frame.loc[("I2", "P1"), "logistics_cost_usd"] == pytest.approx(100.0)
    # Ocak için aylık maliyet, Şubat için standart maliyet kullanılır.
    assert frame.loc[("I1", "P1"), "cogs_usd"] == pytest.approx(500.0)
    assert frame.loc[("I2", "P1"), "cogs_usd"] == pytest.approx(1200.0)
    assert frame.loc[("I1", "P2"), "cogs_usd"] == pytest.approx(2000.0)
    assert not frame["cost_source_missing"].any()


def test_logistics_allocation_uses_whole_invoice_before_filtering(margin_store) -> None:
    frame = sales_with_costs(margin_store, product_ids=["P1"], countries=["Almanya"])
    assert len(frame) == 1
    assert frame["logistics_cost_usd"].iloc[0] == pytest.approx(100.0)


def test_margin_table_by_product(margin_store) -> None:
    table = margin_table(sales_with_costs(margin_store), ["product_id"]).set_index("product_id")
    p1 = table.loc["P1"]
    assert p1["revenue_usd"] == pytest.approx(2800.0)
    assert p1["cogs_usd"] == pytest.approx(1700.0)
    assert p1["gross_margin_usd"] == pytest.approx(1100.0)
    assert p1["gross_margin_pct"] == pytest.approx(1100 / 2800 * 100)
    assert p1["logistics_cost_usd"] == pytest.approx(200.0)
    assert p1["contribution_margin_usd"] == pytest.approx(900.0)
    assert table["revenue_share_pct"].sum() == pytest.approx(100.0)

    total = margin_table(sales_with_costs(margin_store), [])
    assert len(total) == 1
    assert total.loc[0, "contribution_margin_usd"] == pytest.approx(900.0 + 700.0)


def test_missing_costs_are_flagged(make_store) -> None:
    data_store = make_store(
        {
            "sales": [
                {"invoice_id": "I1", "invoice_date": "2026-01-10", "customer_id": "C1", "product_id": "P1",
                 "country": "Almanya", "quantity": 2, "net_amount_usd": 100.0}
            ],
            "products": [{"product_id": "P1", "product_name": "Vana", "product_category": "A"}],
        }
    )
    frame = sales_with_costs(data_store)
    assert frame["cost_source_missing"].tolist() == [True]
    assert frame["cogs_usd"].tolist() == [0.0]
    assert frame["logistics_cost_usd"].tolist() == [0.0]  # sevkiyat tablosu yok


def test_last_known_monthly_cost_is_the_final_fallback(make_store) -> None:
    def sale(invoice: str, day: str, product: str) -> dict:
        return {"invoice_id": invoice, "invoice_date": day, "customer_id": "C1", "product_id": product,
                "country": "Almanya", "quantity": 1, "net_amount_usd": 100.0}

    data_store = make_store(
        {
            "sales": [
                sale("I1", "2025-12-10", "P1"),  # ilk maliyetten önce → bilinmiyor
                sale("I2", "2026-01-10", "P1"),  # ayın maliyeti
                sale("I3", "2026-04-10", "P1"),  # Şubat maliyeti taşınır
                sale("I4", "2026-04-10", "P2"),  # hiç maliyeti yok
            ],
            "product_costs": [
                {"product_id": "P1", "period": "2026-01", "unit_cost_usd": 50.0},
                {"product_id": "P1", "period": "2026-02", "unit_cost_usd": 55.0},
                {"product_id": "P1", "period": "2026-06", "unit_cost_usd": 70.0},
            ],
        }
    )
    frame = sales_with_costs(data_store).set_index("invoice_id")
    assert frame["cogs_usd"].to_dict() == {"I1": 0.0, "I2": 50.0, "I3": 55.0, "I4": 0.0}
    assert frame["cost_source_missing"].to_dict() == {"I1": True, "I2": False, "I3": False, "I4": True}


# ---------------------------------------------------------------------------
# Alacaklar
# ---------------------------------------------------------------------------


def _receivables(*rows: tuple) -> pd.DataFrame:
    frame = pd.DataFrame(rows, columns=["invoice_id", "due_date", "paid_date", "paid_amount_usd"])
    frame["due_date"], frame["paid_date"] = to_datetimes(frame["due_date"]), to_datetimes(frame["paid_date"])
    frame["paid_amount_usd"] = pd.to_numeric(frame["paid_amount_usd"])
    return frame.assign(invoice_date=pd.Timestamp("2026-01-01"), customer_id="C1", amount_usd=100.0)


def test_open_receivables_payment_rules() -> None:
    receivables = _receivables(
        ("tarih ve tutar", "2026-02-01", "2026-02-10", 100.0),
        ("yalnız tarih", "2026-02-01", "2026-02-10", None),  # tamamı ödenmiş sayılır
        ("kısmi", "2026-02-01", "2026-02-10", 40.0),
        ("tarihsiz kısmi", "2026-02-01", None, 30.0),
        ("sonradan ödenmiş", "2026-02-01", "2026-04-01", 100.0),
        ("açık", "2026-03-30", None, None),
        ("vadesiz", None, None, None),
    )
    result = open_receivables(receivables, pd.Timestamp("2026-03-15")).set_index("invoice_id")
    assert result["open_usd"].to_dict() == {
        "kısmi": 60.0, "tarihsiz kısmi": 70.0, "sonradan ödenmiş": 100.0, "açık": 100.0, "vadesiz": 100.0,
    }
    assert result.loc["açık", "aging_bucket"] == "Vadesi gelmemiş"
    assert result.loc["kısmi", "aging_bucket"] == "31-60"
    assert result.loc["vadesiz", "aging_bucket"] == UNDATED_BUCKET


def test_open_receivables_without_payment_amount_column() -> None:
    receivables = _receivables(("ödenmiş", "2026-02-01", "2026-02-10", None), ("açık", "2026-02-01", None, None))
    result = open_receivables(receivables.drop(columns=["paid_amount_usd"]), pd.Timestamp("2026-03-15"))
    assert result["invoice_id"].tolist() == ["açık"]
    result = open_receivables(receivables.drop(columns=["paid_date"]), pd.Timestamp("2026-03-15"))
    assert result["open_usd"].tolist() == [100.0, 100.0]


# ---------------------------------------------------------------------------
# Dönem tamlığı
# ---------------------------------------------------------------------------


def _daily(start: str, end: str) -> pd.Series:
    return pd.Series(pd.date_range(start, end, freq="D"))


def test_last_period_is_excluded_when_data_stops_mid_month() -> None:
    window = complete_periods(_daily("2025-01-01", "2026-03-12"), "M")
    assert str(window.last) == "2026-02" and str(window.partial) == "2026-03"
    assert "2026-03-12" in window.notes[0]
    assert str(complete_periods(_daily("2025-01-01", "2026-03-12"), "Q").last) == "2025Q4"

    # Ayın son günleri tatile denk gelmiş olabilir.
    assert str(complete_periods(_daily("2025-01-01", "2026-03-27"), "M").last) == "2026-03"


def test_first_period_is_excluded_when_data_starts_mid_month() -> None:
    dates = _daily("2025-01-20", "2026-03-31")
    window = complete_periods(dates, "M")
    assert str(window.first) == "2025-02" and "2025-01-20" in window.notes[0]
    assert str(complete_periods(dates, "Q").first) == "2025Q2"
    assert str(complete_periods(dates, "M", "2024-06-01").first) == "2025-02"
    assert str(complete_periods(dates, "M", "2025-06-01").first) == "2025-06"
    assert complete_periods(_daily("2025-01-03", "2026-03-31"), "M").first is None  # yılbaşı tatili
    assert complete_periods(_daily("2026-03-20", "2026-03-31"), "M").first is None  # tek dönem


def test_monthly_stamped_data_is_complete() -> None:
    dates = pd.Series(pd.date_range("2025-01-01", "2026-03-01", freq="MS"))
    window = complete_periods(dates, "M")
    assert str(window.last) == "2026-03" and window.partial is None


def test_requested_range_limits_periods() -> None:
    dates = _daily("2025-01-01", "2026-03-31")
    window = complete_periods(dates, "M", "2025-02-10", "2026-01-15")
    assert (str(window.first), str(window.last)) == ("2025-03", "2025-12")
    assert len(window.notes) == 2
    # Bitiş tarihi verinin sonundan ileride: olmayan aylar 0 satış sayılmaz.
    assert str(complete_periods(dates, "M", None, "2026-12-31").last) == "2026-03"


def test_future_dated_invoice_does_not_shift_the_window() -> None:
    dates = pd.concat([_daily("2025-01-01", "2026-03-31"), pd.Series([pd.Timestamp("2062-03-31")])])
    assert str(complete_periods(dates, "M").last) == "2026-03"
    with pytest.raises(ValueError, match="geçerli fatura tarihi"):
        complete_periods(pd.Series([pd.NaT]), "M")


def test_summarize_sales(margin_store) -> None:
    summary = summarize_sales(margin_store.sales(), ["country"]).set_index("country")
    assert summary.loc["Almanya", "revenue_usd"] == pytest.approx(4000.0)
    assert summary.loc["Almanya", "invoice_count"] == 1
    assert summary.loc["Fransa", "discount_rate_pct"] == pytest.approx(10.0)
    assert summary["revenue_share_pct"].sum() == pytest.approx(100.0)
    total = summarize_sales(margin_store.sales(), [])
    assert total.loc[0, "customer_count"] == 2
