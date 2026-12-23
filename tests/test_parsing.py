"""Tarih, sayı ve CSV yazımlarının okunması: farklı ülke ve program ayarlarıyla alınmış dosyalar."""

from __future__ import annotations

import pandas as pd
import pytest

from export_intel.data import DataStore
from export_intel.data.parsing import (
    TableFormatError,
    date_order,
    months_come_first,
    parse_date,
    parse_numbers,
    to_datetimes,
    to_period_strings,
)

SALES_COLUMNS = ("invoice_id", "invoice_date", "customer_id", "product_id", "country", "quantity", "net_amount_usd")


def _dates(*values: object) -> list[str | None]:
    parsed = to_datetimes(pd.Series(list(values), dtype=object))
    return [None if pd.isna(value) else pd.Timestamp(value).strftime("%Y-%m-%d") for value in parsed]


def _numbers(*values: object, **options: str) -> list[float | None]:
    parsed = parse_numbers(pd.DataFrame({"x": pd.Series(list(values), dtype=object)}), ["x"], **options)["x"]
    return [None if pd.isna(value) else float(value) for value in parsed.values]


def _sales(path, text: str, encoding: str = "utf-8") -> pd.DataFrame:
    (path / "sales.csv").write_bytes(text.encode(encoding))
    return DataStore(path).table("sales")


# ---------------------------------------------------------------------------
# Tarih
# ---------------------------------------------------------------------------


def test_day_comes_first_when_year_is_last() -> None:
    # 5 Mart ve 3 Nisan; pandas'ın kendi tahmini ilkini 3 Mayıs, ikincisini 4 Mart okurdu.
    assert _dates("05.03.2026", "03.04.2026") == ["2026-03-05", "2026-04-03"]
    assert _dates("05/03/2026", "25/03/2026") == ["2026-03-05", "2026-03-25"]
    assert _dates("5-3-2026") == ["2026-03-05"]


def test_month_first_requires_evidence_in_the_column() -> None:
    assert _dates("03/05/2026", "03/25/2026") == ["2026-03-05", "2026-03-25"]
    # Kanıt çelişkiliyse gün önce okunur, uymayan değer boş kalır.
    assert _dates("25/03/2026", "03/25/2026") == ["2026-03-25", None]
    # Noktalı yazımda ay hiçbir zaman önce gelmez.
    assert _dates("03.25.2026") == [None]


def test_mixed_date_spellings_in_one_column() -> None:
    assert _dates(
        "2026-03-05", "2026/3/5", "05.03.2026 14:30", "2026-03-05T23:30:00+03:00", "5 Mart 2026", "05-Mar-2026",
        "March 5, 2026", "20260305", pd.Timestamp("2026-03-05 10:00"), "3 ŞUBAT 2026", "15 EKİM 2026",
    ) == ["2026-03-05"] * 9 + ["2026-02-03", "2026-10-15"]


def test_unreadable_dates_stay_empty() -> None:
    assert _dates("31.02.2026", "05.03.26", "2026", "yok", "", None, "46086") == [None] * 7


def test_time_of_day_and_numeric_dates() -> None:
    parsed = to_datetimes(pd.Series(["05.03.2026 14:30:15", "2026-03-05 08:00"]))
    assert parsed.tolist() == [pd.Timestamp("2026-03-05 14:30:15"), pd.Timestamp("2026-03-05 08:00")]
    numeric = to_datetimes(pd.Series([20260305, 46086]))
    assert numeric.iloc[0] == pd.Timestamp("2026-03-05")
    assert pd.isna(numeric.iloc[1])  # Excel seri numarası tarih sanılmaz


def test_timezone_is_dropped_without_shifting_the_day() -> None:
    aware = pd.Series(pd.to_datetime(["2026-01-31 23:30"]).tz_localize("Europe/Istanbul"))
    assert to_datetimes(aware).tolist() == [pd.Timestamp("2026-01-31 23:30")]


def test_date_order_is_reported() -> None:
    assert date_order(pd.Series(["05.03.2026"])) == "GG.AA.YYYY"
    assert date_order(pd.Series(["03/25/2026", "03/05/2026"])) == "AA/GG/YYYY"
    assert date_order(pd.Series(["2026-03-05"])) is None
    assert date_order(pd.Series([1.0])) is None


def test_date_order_is_shared_between_columns() -> None:
    frame = pd.DataFrame({"invoice_date": ["03/25/2026", "03/05/2026"], "paid_date": ["04/05/2026", None]})
    assert months_come_first(frame, ["invoice_date", "paid_date", "yok"])
    paid = to_datetimes(frame["paid_date"], month_first=True)
    assert paid.iloc[0] == pd.Timestamp("2026-04-05")  # tek başına okunsaydı 4 Mayıs olurdu
    assert date_order(frame["paid_date"], month_first=True) == "AA/GG/YYYY"
    # Sütunun kendi kanıtı ve noktalı yazım diğer sütunlardan önce gelir.
    assert to_datetimes(pd.Series(["25/04/2026"]), month_first=True).iloc[0] == pd.Timestamp("2026-04-25")
    assert to_datetimes(pd.Series(["04.05.2026"]), month_first=True).iloc[0] == pd.Timestamp("2026-05-04")
    # Sütunlar birbiriyle çelişiyorsa sıra taşınmaz.
    frame["due_date"] = ["25/04/2026", None]
    assert not months_come_first(frame, ["invoice_date", "paid_date", "due_date"])


def test_store_reads_all_dates_of_a_file_in_the_same_order(tmp_path) -> None:
    (tmp_path / "receivables.csv").write_text(
        "invoice_id,customer_id,invoice_date,due_date,amount_usd,paid_date\n"
        "I1,C1,03/25/2026,05/04/2026,100.0,04/05/2026\n",
        encoding="utf-8",
    )
    row = DataStore(tmp_path).table("receivables").iloc[0]
    assert (row["due_date"], row["paid_date"]) == (pd.Timestamp("2026-05-04"), pd.Timestamp("2026-04-05"))


def test_period_spellings() -> None:
    values = pd.Series(["2026-3", "03.2026", "202603", "Mart 2026", "Mar-2026", "05.03.2026", "2026", "13.2026"])
    result = to_period_strings(values)
    assert result.iloc[:6].tolist() == ["2026-03"] * 6
    assert result.iloc[6:].isna().all()
    assert to_period_strings(pd.Series([202601, 202612])).tolist() == ["2026-01", "2026-12"]


def test_parse_date_argument() -> None:
    assert parse_date("2026-03-05") == pd.Timestamp("2026-03-05")
    assert parse_date("05.03.2026") == pd.Timestamp("2026-03-05")
    assert parse_date("2026-02") == pd.Timestamp("2026-02-01")
    assert parse_date("2026-02", end=True) == pd.Timestamp("2026-02-28")
    assert parse_date("2026", end=True) == pd.Timestamp("2026-12-31")
    with pytest.raises(ValueError, match="Geçersiz tarih"):
        parse_date("geçen ay")
    with pytest.raises(ValueError, match="Geçersiz tarih"):
        parse_date("2026-13")


# ---------------------------------------------------------------------------
# Sayı
# ---------------------------------------------------------------------------


def test_plain_numbers_are_unchanged() -> None:
    assert _numbers("10", "10.5", "-3", "1e3", "0.125", None, "") == [10, 10.5, -3, 1000, 0.125, None, None]
    whole = parse_numbers(pd.DataFrame({"x": ["1", "2"]}), ["x"])["x"]
    assert pd.api.types.is_integer_dtype(whole.values)


def test_thousands_and_decimal_separators() -> None:
    assert _numbers("1.234,56", "1.234", "12,5") == [1234.56, 1234, 12.5]  # virgül ondalık
    assert _numbers("1,234.56", "1,234", "12.5") == [1234.56, 1234, 12.5]  # nokta ondalık
    assert _numbers("1.234.567", "1.234") == [1234567, 1234]
    assert _numbers("1,234,567", "1,234") == [1234567, 1234]


def test_number_decorations() -> None:
    assert _numbers("1 234,50", "$ 12,50", "USD 7,5", "%12,5", "(1.234,50)", "99,90-", "1'234,5") == [
        1234.5, 12.5, 7.5, 12.5, -1234.5, -99.9, 1234.5,
    ]
    # USD beklenen sütunda başka para birimi okunmuş sayılmaz; veri doğrulaması bunu gösterir.
    assert _numbers("1.000 €", "50 TL") == [None, None]


def _parsed(column: str, default: str = ".", **columns: list[str]):
    return parse_numbers(pd.DataFrame(columns), list(columns), default)[column]


def test_conflicting_separators_follow_the_majority_and_are_flagged() -> None:
    parsed = _parsed("x", x=["10,5", "7,25", "0.5", "1.234"])
    assert parsed.values.tolist() == [10.5, 7.25, 0.5, 1234]
    assert parsed.unclear.tolist() == [False, False, False, True]
    tie = _parsed("x", x=["12,5", "12.5", "1.234"], y=["3,5", "", ""])
    assert tie.values.tolist() == [12.5, 12.5, 1234] and tie.unclear.any()


def test_one_stray_value_does_not_change_the_whole_column() -> None:
    quantities = [*["1.234"] * 20, "2.5"]
    amounts = ["12.345,60"] * 21
    for parsed in (_parsed("quantity", quantity=quantities, amount=amounts), _parsed("quantity", ",", quantity=quantities)):
        assert parsed.values.tolist() == [1234.0] * 20 + [2.5]
        assert int(parsed.unclear.sum()) == 20
    # Az sayıda değerde hangisinin hata olduğu bilinemez: sütunun yazımı korunur ama uyarı verilir.
    few = _parsed("quantity", quantity=["1.234", "12.500", "2.5"], amount=["12.345,60"] * 3)
    assert few.values.tolist() == [1.234, 12.5, 2.5] and int(few.unclear.sum()) == 2


def test_column_with_its_own_clear_format_is_not_flagged() -> None:
    parsed = _parsed("rate", rate=["1.0834", "1.083", "0.92"], amount=["1.234,56"] * 3)
    assert parsed.values.tolist() == [1.0834, 1.083, 0.92] and not parsed.unclear.any()


def test_separator_evidence_is_shared_between_columns() -> None:
    frame = pd.DataFrame({"quantity": ["1.234", "2.500"], "amount": ["10,5", "20,25"]})
    parsed = parse_numbers(frame, ["quantity", "amount"])
    assert parsed["quantity"].values.tolist() == [1234, 2500]
    assert not parsed["quantity"].unclear.any()


def test_values_without_evidence_are_flagged() -> None:
    frame = pd.DataFrame({"x": ["1.234", "500"]})
    assert parse_numbers(frame, ["x"], ".")["x"].values.tolist() == [1.234, 500]
    comma = parse_numbers(frame, ["x"], ",")["x"]
    assert comma.values.tolist() == [1234, 500]
    assert comma.unclear.tolist() == [True, False]


def test_native_numbers_in_mixed_excel_columns_are_kept() -> None:
    assert _numbers(1.234, 5, "1.234,5", "2.000") == [1.234, 5, 1234.5, 2000]


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------


def test_turkish_excel_export(tmp_path) -> None:
    text = (
        "invoice_id;invoice_date;customer_id;product_id;country;quantity;net_amount_usd\r\n"
        "001;05.03.2026;C1;P1;İtalya;1.234;12.345,60\r\n"
        "002;06.03.2026;C2;P1;Şili;500;1.000,00\r\n"
    )
    for encoding in ("cp1254", "utf-8", "utf-8-sig", "utf-16"):
        sales = _sales(tmp_path, text, encoding)
        assert sales["invoice_id"].tolist() == ["001", "002"], encoding
        assert sales["invoice_date"].tolist() == [pd.Timestamp("2026-03-05"), pd.Timestamp("2026-03-06")]
        assert sales["country"].tolist() == ["İtalya", "Şili"]
        assert sales["quantity"].tolist() == [1234, 500]
        assert sales["net_amount_usd"].tolist() == [12345.6, 1000.0]


@pytest.mark.parametrize("prefix", ["", "sep=;\n", "\n"])
def test_separator_declaration_and_blank_first_line(tmp_path, prefix: str) -> None:
    sales = _sales(tmp_path, prefix + ";".join(SALES_COLUMNS) + "\n01;2026-03-05;C1;P1;Almanya;1;10,5\n")
    assert sales.loc[0, "invoice_id"] == "01"
    assert sales.loc[0, "net_amount_usd"] == 10.5


@pytest.mark.parametrize("separator", ["\t", "|"])
def test_other_separators(tmp_path, separator: str) -> None:
    row = ("I1", "2026-03-05", "C1", "P1", "Almanya", "1", "10,5")
    sales = _sales(tmp_path, separator.join(SALES_COLUMNS) + "\n" + separator.join(row) + "\n")
    assert sales.loc[0, "net_amount_usd"] == 10.5


def test_unquoted_decimal_commas_are_rejected(tmp_path) -> None:
    # Sütunlar kayacağı için sessizce yanlış veri okumak yerine açıklayıcı hata verilir.
    with pytest.raises(TableFormatError, match="fazla sütun"):
        _sales(tmp_path, ",".join(SALES_COLUMNS) + "\nI1,2026-03-05,C1,P1,Almanya,1,10,5\n")


def test_trailing_separator_is_harmless(tmp_path) -> None:
    sales = _sales(tmp_path, ",".join(SALES_COLUMNS) + "\n007,2026-03-05,C1,P1,Almanya,1,10.5,\n")
    assert sales.loc[0, "invoice_id"] == "007"
    assert sales.loc[0, "net_amount_usd"] == 10.5


def test_empty_file_and_repeated_columns(tmp_path) -> None:
    with pytest.raises(TableFormatError, match="boş"):
        _sales(tmp_path, "\n\n")
    with pytest.raises(TableFormatError, match="birden fazla"):
        _sales(tmp_path, "country , country,invoice_id\nA,B,1\n")


def test_header_only_file_gives_empty_table(tmp_path) -> None:
    sales = _sales(tmp_path, ",".join(SALES_COLUMNS) + "\n")
    assert sales.empty and set(SALES_COLUMNS) <= set(sales.columns)


def test_whole_number_ids_from_parquet_and_excel(tmp_path) -> None:
    row = {"invoice_date": "05.03.2026", "customer_id": 1001.0, "product_id": "P1", "country": "A", "quantity": 1}
    frame = pd.DataFrame([{"invoice_id": 7.0, **row, "net_amount_usd": "1.234,5"}, {"invoice_id": None, **row}])
    frame.to_parquet(tmp_path / "sales.parquet")
    sales = DataStore(tmp_path).table("sales")
    assert sales.loc[0, "invoice_id"] == "7" and pd.isna(sales.loc[1, "invoice_id"])
    assert sales["customer_id"].tolist() == ["1001", "1001"]

    (tmp_path / "excel").mkdir()
    frame.rename(columns={"customer_id": "customer_id "}).to_excel(tmp_path / "excel" / "sales.xlsx", index=False)
    excel = DataStore(tmp_path / "excel").table("sales")
    assert excel["customer_id"].tolist() == ["1001", "1001"]
    assert excel.loc[0, "net_amount_usd"] == 1234.5
    assert excel.loc[0, "invoice_date"] == pd.Timestamp("2026-03-05")
