"""Beklenen veri tablolarının tanımları.

Her tablo veri dizininde ``<file_stem>.parquet``, ``<file_stem>.csv`` veya
``<file_stem>.xlsx`` olarak aranır (bu öncelik sırasıyla). Ayrıntılı sütun sözlüğü
için ``data/README.md`` dosyasına bakın.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TableSpec:
    name: str
    file_stem: str
    description: str
    required_columns: tuple[str, ...]
    date_columns: tuple[str, ...] = ()
    period_columns: tuple[str, ...] = ()
    id_columns: tuple[str, ...] = ()
    numeric_columns: tuple[str, ...] = ()
    #: Bir satırı tekil olarak tanımlaması beklenen sütunlar (veri doğrulamasında tekrar kontrolü için).
    primary_key: tuple[str, ...] = ()

    @property
    def schema_columns(self) -> frozenset[str]:
        """Şemada tanımlı tüm sütunlar (gizlilik modunda tablodan hiçbir zaman çıkarılmaz)."""
        return frozenset(
            (
                *self.required_columns,
                *self.date_columns,
                *self.period_columns,
                *self.id_columns,
                *self.numeric_columns,
                *self.primary_key,
            )
        )


@dataclass(frozen=True)
class Reference:
    """Tablolar arası referans: ``table.column`` değerleri ``ref_table.ref_column`` içinde bulunmalıdır."""

    table: str
    column: str
    ref_table: str
    ref_column: str


TABLES: dict[str, TableSpec] = {
    spec.name: spec
    for spec in (
        TableSpec(
            name="sales",
            file_stem="sales",
            description="Fatura satırı düzeyinde ihracat satışları",
            required_columns=(
                "invoice_id",
                "invoice_date",
                "customer_id",
                "product_id",
                "country",
                "quantity",
                "net_amount_usd",
            ),
            date_columns=("invoice_date",),
            id_columns=("invoice_id", "order_id", "customer_id", "product_id"),
            numeric_columns=("quantity", "unit_price", "net_amount", "net_amount_usd", "discount_usd", "fx_rate_to_usd"),
        ),
        TableSpec(
            name="products",
            file_stem="products",
            description="Ürün kataloğu",
            required_columns=("product_id", "product_name", "product_category"),
            date_columns=("launch_date",),
            id_columns=("product_id", "hs_code"),
            numeric_columns=("unit_weight_kg", "list_price_usd", "standard_cost_usd"),
            primary_key=("product_id",),
        ),
        TableSpec(
            name="product_costs",
            file_stem="product_costs",
            description="Aylık ürün birim maliyetleri",
            required_columns=("product_id", "period", "unit_cost_usd"),
            period_columns=("period",),
            id_columns=("product_id",),
            numeric_columns=(
                "raw_material_cost_usd",
                "labor_cost_usd",
                "overhead_cost_usd",
                "packaging_cost_usd",
                "unit_cost_usd",
            ),
            primary_key=("product_id", "period"),
        ),
        TableSpec(
            name="customers",
            file_stem="customers",
            description="Müşteri ana verisi",
            required_columns=("customer_id", "customer_name", "country"),
            date_columns=("first_order_date",),
            id_columns=("customer_id",),
            numeric_columns=("credit_limit_usd", "payment_terms_days"),
            primary_key=("customer_id",),
        ),
        TableSpec(
            name="receivables",
            file_stem="receivables",
            description="Fatura bazında alacaklar ve tahsilatlar",
            required_columns=("invoice_id", "customer_id", "invoice_date", "due_date", "amount_usd"),
            date_columns=("invoice_date", "due_date", "paid_date"),
            id_columns=("invoice_id", "customer_id"),
            numeric_columns=("amount", "amount_usd", "paid_amount_usd"),
            primary_key=("invoice_id",),
        ),
        TableSpec(
            name="budget",
            file_stem="budget",
            description="Aylık satış bütçesi / hedefleri",
            required_columns=("period", "target_revenue_usd"),
            period_columns=("period",),
            numeric_columns=("target_revenue_usd", "target_quantity", "target_margin_pct"),
        ),
        TableSpec(
            name="opportunities",
            file_stem="opportunities",
            description="CRM satış fırsatları (huni)",
            required_columns=("opportunity_id", "customer_id", "stage", "expected_value_usd"),
            date_columns=("created_date", "expected_close_date"),
            id_columns=("opportunity_id", "customer_id", "product_id"),
            numeric_columns=("expected_value_usd", "probability"),
            primary_key=("opportunity_id",),
        ),
        TableSpec(
            name="activities",
            file_stem="activities",
            description="CRM müşteri etkileşimleri",
            required_columns=("activity_id", "customer_id", "activity_date", "activity_type"),
            date_columns=("activity_date",),
            id_columns=("activity_id", "customer_id"),
            primary_key=("activity_id",),
        ),
        TableSpec(
            name="shipments",
            file_stem="shipments",
            description="Sevkiyatlar ve lojistik maliyetleri",
            required_columns=("shipment_id", "invoice_id", "ship_date", "destination_country", "freight_cost_usd"),
            date_columns=("ship_date", "delivery_date", "planned_delivery_date"),
            id_columns=("shipment_id", "invoice_id", "order_id"),
            numeric_columns=(
                "freight_cost_usd",
                "insurance_cost_usd",
                "customs_cost_usd",
                "other_cost_usd",
                "weight_kg",
                "container_count",
            ),
            primary_key=("shipment_id",),
        ),
        TableSpec(
            name="fx_rates",
            file_stem="fx_rates",
            description="Günlük döviz kurları (1 birim döviz = X USD)",
            required_columns=("date", "currency", "rate_to_usd"),
            date_columns=("date",),
            numeric_columns=("rate_to_usd",),
            primary_key=("date", "currency"),
        ),
        TableSpec(
            name="tariffs",
            file_stem="tariffs",
            description="Hedef ülke gümrük vergisi oranları",
            required_columns=("hs_code", "destination_country", "mfn_rate_pct"),
            date_columns=("effective_date",),
            id_columns=("hs_code",),
            numeric_columns=("mfn_rate_pct", "preferential_rate_pct"),
        ),
        TableSpec(
            name="trade_agreements",
            file_stem="trade_agreements",
            description="Serbest ticaret ve tercihli ticaret anlaşmaları",
            required_columns=("country", "agreement_name", "status"),
            date_columns=("effective_date",),
        ),
        TableSpec(
            name="trade_restrictions",
            file_stem="trade_restrictions",
            description="İhracat kısıtlamaları, yaptırımlar ve özel düzenlemeler",
            required_columns=("country", "restriction_type", "description"),
            date_columns=("effective_date",),
            id_columns=("hs_code_prefix",),
        ),
        TableSpec(
            name="export_incentives",
            file_stem="export_incentives",
            description="İhracat teşvik ve destek programları",
            required_columns=("program_id", "program_name", "description"),
            date_columns=("valid_until",),
            id_columns=("program_id",),
            numeric_columns=("max_amount_usd",),
            primary_key=("program_id",),
        ),
        TableSpec(
            name="competitor_prices",
            file_stem="competitor_prices",
            description="Rakip fiyat gözlemleri",
            required_columns=("date", "competitor", "country", "product_category", "price_usd"),
            date_columns=("date",),
            numeric_columns=("price_usd",),
        ),
        TableSpec(
            name="market_data",
            file_stem="market_data",
            description="Ülke × kategori pazar büyüklüğü ve büyüme verileri",
            required_columns=("year", "country", "product_category", "market_size_usd"),
            numeric_columns=("year", "market_size_usd", "market_growth_pct", "import_value_usd"),
            primary_key=("year", "country", "product_category"),
        ),
        TableSpec(
            name="inventory",
            file_stem="inventory",
            description="Depo bazında stok anlık görüntüleri",
            required_columns=("snapshot_date", "product_id", "on_hand_qty"),
            date_columns=("snapshot_date",),
            id_columns=("product_id",),
            numeric_columns=("on_hand_qty", "reserved_qty", "in_transit_qty", "reorder_point", "safety_stock"),
        ),
        TableSpec(
            name="production_capacity",
            file_stem="production_capacity",
            description="Aylık üretim kapasitesi ve planı",
            required_columns=("period", "product_id", "capacity_units"),
            period_columns=("period",),
            id_columns=("product_id",),
            numeric_columns=("capacity_units", "planned_units", "actual_units"),
            primary_key=("period", "product_id"),
        ),
    )
}

#: Veri doğrulamasında kontrol edilen tablolar arası referanslar.
REFERENCES: tuple[Reference, ...] = (
    Reference("sales", "customer_id", "customers", "customer_id"),
    Reference("sales", "product_id", "products", "product_id"),
    Reference("product_costs", "product_id", "products", "product_id"),
    Reference("receivables", "customer_id", "customers", "customer_id"),
    Reference("receivables", "invoice_id", "sales", "invoice_id"),
    Reference("shipments", "invoice_id", "sales", "invoice_id"),
    Reference("activities", "customer_id", "customers", "customer_id"),
    Reference("inventory", "product_id", "products", "product_id"),
    Reference("production_capacity", "product_id", "products", "product_id"),
    Reference("competitor_prices", "product_id", "products", "product_id"),
)
