"""Gizlilik modu testleri: maskeleme, takma adlar ve MCP araç sonuçlarına etkisi.

Testlerdeki tüm kişi, firma, telefon ve IBAN değerleri uydurmadır (numaralar sıfırlardan oluşur).
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from export_intel.config import PRIVACY_FLAGS, PrivacySettings
from export_intel.data import store as store_module
from export_intel.data.store import DataStore
from export_intel.mcp_servers import crm_server, erp_server
from export_intel.privacy import PrivacyPolicy, customer_alias, pseudonym, pseudonym_rows, redact_text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Yaz: satinalma@example.com, acil", "Yaz: [e-posta], acil"),
        ("Ara: +90 212 000 00 00 yarın", "Ara: [telefon] yarın"),
        ("Ofis (0212) 000 00 00.", "Ofis [telefon]."),
        ("02120000000", "[telefon]"),
        ("0212 000 00 00 0216 000 00 00", "[telefon] [telefon]"),
        ("0212 000 00 00 2026-01-31", "[telefon] 2026-01-31"),
        ("Berlin +49 30 000000", "Berlin [telefon]"),
        ("IBAN TR00 0000 0000 0000 0000 0000 00 olarak", "IBAN [IBAN] olarak"),
        ("TR000000000000000000000000", "[IBAN]"),
    ],
)
def test_contact_details_are_masked(text: str, expected: str) -> None:
    assert redact_text(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Teklif 2026-01-31, revize 03.02.2026 10:30",
        "1.250.000 adet, 125.000,00 USD",
        "Sipariş PO2026000123 / 4000012345",
        "SO-2026-000123-40",
        "GTİP 8421.23.00.00.11",
        "Fatura 2026/000123 toplam 240 000 USD",
        "EU27 2024 2026 plan",
        "2026-03-01 - 2026-04-10",
        "",
    ],
)
def test_business_values_are_not_masked(text: str) -> None:
    assert redact_text(text) == text


def test_pseudonyms_are_stable() -> None:
    alias = pseudonym("Temsilci Bir")
    assert alias == pseudonym(" temsilci bir ") != pseudonym("Temsilci İki")
    assert alias.startswith("Temsilci-") and "Bir" not in alias
    assert customer_alias("C0007", "Örnek GmbH") == "Müşteri C0007"
    assert customer_alias(None, "Örnek GmbH").startswith("Müşteri-")
    assert customer_alias("C0007", None) is None


def test_policy_changes_only_requested_columns() -> None:
    frame = pd.DataFrame(
        {
            "customer_id": ["C1", "C2"],
            "customer_name": ["Örnek GmbH", None],
            "sales_rep": ["Temsilci Bir", None],
            "contact_email": ["a@example.com", "b@example.com"],
            "tax_id": ["1", "2"],
            "gsm": [120, 180],  # kumaş gramajı
            "notes": ["a@example.com ile görüş", None],
        }
    )
    original = frame.copy(deep=True)

    assert PrivacyPolicy().apply(frame) is frame
    redacted = PrivacyPolicy(redact_contact_details=True).apply(frame)
    assert list(redacted.columns) == ["customer_id", "customer_name", "sales_rep", "gsm", "notes"]
    assert redacted["notes"][0] == "[e-posta] ile görüş" and pd.isna(redacted["notes"][1])
    assert redacted["sales_rep"][0] == "Temsilci Bir"
    # Şemada tanımlı sütunlar hiçbir zaman çıkarılmaz.
    assert "tax_id" in PrivacyPolicy(redact_contact_details=True).apply(frame, protected=["tax_id"]).columns

    aliased = PrivacyPolicy(pseudonymize_sales_reps=True, pseudonymize_customers=True).apply(frame)
    assert aliased["customer_name"][0] == "Müşteri C1" and pd.isna(aliased["customer_name"][1])
    assert aliased["sales_rep"][0] == pseudonym("Temsilci Bir") and pd.isna(aliased["sales_rep"][1])
    assert "contact_email" in aliased.columns
    pd.testing.assert_frame_equal(frame, original)  # girdi değişmez


def test_settings_map_to_server_flags() -> None:
    assert PrivacySettings().server_args() == ["--redact-contact-details"]
    everything = PrivacySettings(pseudonymize_sales_reps=True, pseudonymize_customers=True)
    assert everything.server_args() == list(PRIVACY_FLAGS.values())
    assert set(PRIVACY_FLAGS) == set(PrivacySettings.model_fields) == set(PrivacyPolicy.__dataclass_fields__)


def test_tool_results_contain_no_personal_data(make_store, monkeypatch: pytest.MonkeyPatch) -> None:
    plain = make_store(
        {
            "sales": [
                {
                    "invoice_id": "F1", "invoice_date": "2026-01-05", "customer_id": "C1", "product_id": "P1",
                    "country": "Almanya", "quantity": 10, "net_amount_usd": 1000, "sales_rep": "Temsilci Bir",
                }
            ],
            "customers": [
                {
                    "customer_id": "C1", "customer_name": "Örnek GmbH", "country": "Almanya",
                    "contact_name": "Yetkili Kişi", "phone": "+49 30 000000",
                }
            ],
            "activities": [
                {
                    "activity_id": "A1", "customer_id": "C1", "activity_date": "2026-01-10",
                    "activity_type": "toplantı", "notes": "Teyit yetkili@example.com adresinden gelecek",
                }
            ],
        }
    )
    policy = PrivacyPolicy(redact_contact_details=True, pseudonymize_sales_reps=True, pseudonymize_customers=True)
    monkeypatch.setattr(store_module, "_STORE", DataStore(plain.data_dir, privacy=policy))

    results = [
        crm_server.get_customer_activity(),
        crm_server.get_customer_profile("C1"),
        erp_server.get_sales_summary(group_by=["sales_rep"]),
        erp_server.get_sales_summary(group_by=["customer_name"]),
    ]
    text = json.dumps(results, ensure_ascii=False)
    for value in ("Temsilci Bir", "Örnek GmbH", "Yetkili Kişi", "yetkili@example.com", "+49 30"):
        assert value not in text
    for value in ("[e-posta]", pseudonym("Temsilci Bir"), "Müşteri C1"):
        assert value in text

    # Yerel eşleme gerçek adları gösterir.
    assert pseudonym_rows(plain.table("sales"), plain.table("customers")) == [
        {"kind": "sales_rep", "pseudonym": pseudonym("Temsilci Bir"), "original": "Temsilci Bir"},
        {"kind": "customer", "pseudonym": "Müşteri C1", "original": "Örnek GmbH"},
    ]


def test_masking_does_not_change_figures(sample_dir: Path) -> None:
    policy = PrivacyPolicy(redact_contact_details=True, pseudonymize_sales_reps=True, pseudonymize_customers=True)
    plain, masked = DataStore(sample_dir).sales(), DataStore(sample_dir, privacy=policy).sales()
    assert len(plain) == len(masked)
    # Unvanı aynı olan müşteriler takma adla ayrışabileceği için müşteriler kimlikle karşılaştırılır.
    assert set(masked["customer_name"]) == {f"Müşteri {customer_id}" for customer_id in plain["customer_id"]}
    before = plain.groupby("sales_rep")["net_amount_usd"].sum().sort_values().tolist()
    after = masked.groupby("sales_rep")["net_amount_usd"].sum().sort_values().tolist()
    assert after == pytest.approx(before)
    assert pseudonym_rows(None, None) == []
