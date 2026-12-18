"""Veri doğrulama (validate-data) testleri."""

from __future__ import annotations

import json

import pandas as pd

from export_intel.data.validation import validate_data


def _messages(report, severity: str | None = None, table: str | None = None) -> list[str]:
    return [
        issue.message
        for issue in report.issues
        if (severity is None or issue.severity == severity) and (table is None or issue.table == table)
    ]


def _write(directory, name: str, rows: list[dict]) -> None:
    pd.DataFrame(rows).to_csv(directory / f"{name}.csv", index=False, encoding="utf-8")


def test_sample_data_is_clean(sample_dir) -> None:
    report = validate_data(sample_dir)
    assert report.ok, _messages(report, "error")
    assert not report.warnings, _messages(report, "warning")
    assert report.sales_months == 30
    assert report.sales_last_date == "2026-11-30" or report.sales_last_date.startswith("2026-11")
    assert all(check.status == "ok" for check in report.tables)


def test_missing_directory_and_sales_are_errors(tmp_path) -> None:
    report = validate_data(tmp_path / "olmayan")
    assert not report.ok
    assert any("Veri dizini bulunamadı" in message for message in _messages(report, "error"))
    assert any("sales" in message for message in _messages(report, "error", "sales"))

    empty = validate_data(tmp_path)
    assert not empty.ok
    assert {check.status for check in empty.tables} == {"missing"}


def test_detects_common_data_problems(tmp_path) -> None:
    _write(
        tmp_path,
        "sales",
        [
            {"invoice_id": "I1", "invoice_date": "2026-01-05", "customer_id": "C1", "product_id": "P1",
             "country": "Almanya", "quantity": "10", "net_amount_usd": 100},
            {"invoice_id": "I2", "invoice_date": "2026-01-20", "customer_id": "C1", "product_id": "P2",
             "country": "Almanya", "quantity": "abc", "net_amount_usd": 50},
            {"invoice_id": "I3", "invoice_date": "31/02/2026", "customer_id": "C9", "product_id": "P9",
             "country": "Fransa", "quantity": "0", "net_amount_usd": 75},
            {"invoice_id": "I4", "invoice_date": "2026-02-10", "customer_id": "C1", "product_id": "P1",
             "country": "Almanya", "quantity": "5", "net_amount_usd": -20},
        ],
    )
    _write(
        tmp_path,
        "customers",
        [
            {"customer_id": "C1", "customer_name": "Acme", "country": "Almanya"},
            {"customer_id": "C1", "customer_name": "Acme (kopya)", "country": "Almanya"},
        ],
    )
    _write(
        tmp_path,
        "products",
        [
            {"product_id": "P1", "product_name": "Vana", "product_category": "A", "standard_cost_usd": 5},
            {"product_id": "P2", "product_name": "Pompa", "product_category": "B", "standard_cost_usd": None},
        ],
    )
    # Zorunlu freight_cost_usd sütunu eksik → tablo kullanılamaz.
    _write(
        tmp_path,
        "shipments",
        [{"shipment_id": "S1", "invoice_id": "I1", "ship_date": "2026-01-06", "destination_country": "Almanya"}],
    )

    report = validate_data(tmp_path)
    statuses = {check.name: check.status for check in report.tables}
    assert statuses["sales"] == "ok"
    assert statuses["shipments"] == "invalid"
    assert statuses["fx_rates"] == "missing"
    assert not report.ok

    errors = " | ".join(_messages(report, "error"))
    assert "freight_cost_usd" in errors

    sales_warnings = " | ".join(_messages(report, "warning", "sales"))
    assert "'invoice_date' sütununda 1 değer" in sales_warnings
    assert "'quantity' sütununda 1 değer" in sales_warnings
    assert "miktar sıfır veya negatif" in sales_warnings
    assert "sales.customer_id" in sales_warnings and "sales.product_id" in sales_warnings

    assert any("net tutar negatif" in message for message in _messages(report, "info", "sales"))
    assert any("Birincil anahtar (customer_id)" in message for message in _messages(report, "warning", "customers"))
    assert any("birim maliyet bulunamadı" in message for message in _messages(report, "warning", "product_costs"))
    assert any("Bulunmayan isteğe bağlı tablolar" in message for message in _messages(report, "info"))

    reference = next(issue for issue in report.issues if "sales.customer_id" in issue.message)
    assert reference.examples == ["C9"]

    # Hatalar önce sıralanır.
    severities = [issue.severity for issue in report.issues]
    assert severities == sorted(severities, key={"error": 0, "warning": 1, "info": 2}.get)


def test_unreadable_required_column_is_error(tmp_path) -> None:
    _write(
        tmp_path,
        "sales",
        [
            {"invoice_id": "I1", "invoice_date": "tarih yok", "customer_id": "C1", "product_id": "P1",
             "country": "Almanya", "quantity": 1, "net_amount_usd": 10},
        ],
    )
    report = validate_data(tmp_path)
    assert not report.ok
    assert any("invoice_date" in message for message in _messages(report, "error", "sales"))


def test_short_history_and_unrated_currency(tmp_path) -> None:
    _write(
        tmp_path,
        "sales",
        [
            {"invoice_id": f"I{index}", "invoice_date": f"2026-0{index}-10", "customer_id": "C1", "product_id": "P1",
             "country": "Almanya", "quantity": 1, "net_amount_usd": 10, "currency": "CHF"}
            for index in range(1, 4)
        ],
    )
    _write(tmp_path, "fx_rates", [{"date": "2026-01-02", "currency": "EUR", "rate_to_usd": 1.1}])
    report = validate_data(tmp_path)
    assert report.ok
    assert report.sales_months == 3
    infos = " | ".join(_messages(report, "info"))
    assert "Satış geçmişi 3 ay" in infos
    assert "net_amount" in infos
    fx_warning = next(issue for issue in report.issues if issue.table == "fx_rates")
    assert fx_warning.examples == ["CHF"]
    assert any("Maliyet verisi yok" in message for message in _messages(report, "warning"))


def test_report_serializes_to_json(sample_dir) -> None:
    data = json.loads(json.dumps(validate_data(sample_dir).to_dict(), ensure_ascii=False))
    assert data["ok"] is True
    assert data["error_count"] == 0
    assert len(data["tables"]) == 18
