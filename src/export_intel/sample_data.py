"""Deneme ve test amaçlı sentetik ihracat veri seti üreticisi.

Üretilen veri gerçek bir şirkete ait değildir. Ajanları, MCP sunucularını ve iş akışlarını şirket
verisi olmadan denemek, eğitim vermek ve otomatik testler için kullanılır::

    export-intel sample-data --output data

Veri seti ``data/README.md`` dosyasındaki 18 tablonun tamamını içerir ve tablolar birbiriyle
tutarlıdır (satış ↔ müşteri ↔ ürün ↔ sevkiyat ↔ alacak). Analizlerde bulunabilecek tipik desenler
bilinçli olarak eklenmiştir:

- mevsimsellik (Ağustos dip, Ekim-Kasım zirve) ve yıllık ~%7 büyüme trendi,
- siparişi duran ve siparişi belirgin biçimde düşen müşteriler,
- vadesini düzenli olarak aşan müşteriler ve kısmi tahsilatlar,
- zarar eden ürünler, maliyet artışı ve son 12 ayda yükselen navlun maliyetleri,
- aşırı iskontolu (anomali) fatura satırları, kritik ve fazla stoklar, dar kapasiteli ürünler.

Mevzuat, teşvik, rakip ve pazar tablolarındaki oran ve tutarlar örnek amaçlıdır; gerçek değerleri
yansıtmaz.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd

from export_intel.data.schema import TABLES
from export_intel.data.store import SUPPORTED_EXTENSIONS

OutputFormat = Literal["csv", "parquet", "xlsx"]
OUTPUT_EXTENSIONS: dict[str, str] = {"csv": ".csv", "parquet": ".parquet", "xlsx": ".xlsx"}

MIN_MONTHS = 6
MAX_MONTHS = 120
CUSTOMER_COUNT = 60


@dataclass(frozen=True)
class _Country:
    name: str
    region: str
    currency: str
    weight: float  # müşteri sayısı ağırlığı
    distance: float  # navlun ve transit süresi çarpanı
    price_factor: float
    transport_mode: str
    port: str
    legal_suffix: str
    mfn_base: float  # örnek ortalama MFN gümrük vergisi (%)
    market_scale: float
    market_growth: float


@dataclass(frozen=True)
class _Category:
    name: str
    hs6: str
    base_price: float
    margin: float
    weight_kg: float
    base_quantity: float
    market_scale: float
    models: tuple[str, ...]


COUNTRIES: tuple[_Country, ...] = (
    _Country("Almanya", "Batı Avrupa", "EUR", 9, 1.0, 1.08, "kara", "Hamburg", "GmbH", 2.2, 1.0, 2.5),
    _Country("Fransa", "Batı Avrupa", "EUR", 5, 1.1, 1.06, "kara", "Marsilya", "SARL", 2.2, 0.7, 2.0),
    _Country("İtalya", "Güney Avrupa", "EUR", 5, 0.9, 1.02, "deniz", "Cenova", "S.r.l.", 2.2, 0.65, 1.5),
    _Country("İspanya", "Güney Avrupa", "EUR", 4, 1.2, 1.0, "deniz", "Valensiya", "S.L.", 2.2, 0.5, 3.0),
    _Country("Hollanda", "Batı Avrupa", "EUR", 4, 1.15, 1.07, "deniz", "Rotterdam", "B.V.", 2.2, 0.4, 2.5),
    _Country("Polonya", "Doğu Avrupa", "EUR", 4, 1.0, 0.95, "kara", "Gdańsk", "Sp. z o.o.", 2.2, 0.35, 5.5),
    _Country("Birleşik Krallık", "Batı Avrupa", "GBP", 5, 1.3, 1.1, "deniz", "Felixstowe", "Ltd", 2.5, 0.6, 1.0),
    _Country("ABD", "Kuzey Amerika", "USD", 5, 2.2, 1.15, "deniz", "Houston", "Inc.", 2.8, 2.2, 3.5),
    _Country("Birleşik Arap Emirlikleri", "MENA", "USD", 4, 1.4, 1.0, "deniz", "Cebel Ali", "LLC", 5.0, 0.3, 7.0),
    _Country("Suudi Arabistan", "MENA", "USD", 4, 1.5, 0.98, "deniz", "Cidde", "Co.", 5.0, 0.45, 8.0),
    _Country("Irak", "MENA", "USD", 4, 0.8, 0.9, "kara", "Erbil", "Co.", 6.5, 0.2, 9.0),
    _Country("Mısır", "MENA", "USD", 3, 1.0, 0.85, "deniz", "İskenderiye", "S.A.E.", 8.0, 0.25, 6.0),
)

#: Şirketin henüz satış yapmadığı, pazar verisinde yer alan "beyaz alan" ülkeler: (ad, ölçek, büyüme %).
WHITE_SPACE_MARKETS: tuple[tuple[str, float, float], ...] = (
    ("Kanada", 0.6, 4.0),
    ("Romanya", 0.3, 7.5),
    ("Fas", 0.2, 9.5),
)

CATEGORIES: tuple[_Category, ...] = (
    _Category(
        "Endüstriyel Vana", "848180", 420.0, 0.34, 12.0, 40, 900e6,
        ("Küresel Vana DN25", "Küresel Vana DN50", "Kelebek Vana DN100", "Çek Valf DN80", "Sürgülü Vana DN150"),
    ),
    _Category(
        "Pompa", "841370", 1850.0, 0.28, 45.0, 6, 1400e6,
        ("Santrifüj Pompa 5,5 kW", "Santrifüj Pompa 11 kW", "Dalgıç Pompa 3 kW", "Dişli Pompa 7,5 kW",
         "Hidrofor Seti 2x4 kW"),
    ),
    _Category(
        "Bağlantı Elemanı", "730719", 38.0, 0.38, 1.6, 600, 600e6,
        ("Dirsek 90 Derece 2 inç", "Te Parça 1 inç", "Redüksiyon 2-1 inç", "Kaynak Boyunlu Flanş DN50",
         "Rakor 3/4 inç"),
    ),
    _Category(
        "Hidrolik Hortum", "400931", 65.0, 0.30, 2.4, 250, 450e6,
        ("Hidrolik Hortum 1SN 1/2", "Hidrolik Hortum 2SN 3/4", "Spiral Hortum 4SP 1", "Termoplastik Hortum R7",
         "Yüksek Basınç Hortumu R13"),
    ),
    _Category(
        "Filtre", "842129", 140.0, 0.41, 3.5, 80, 500e6,
        ("Hidrolik Dönüş Filtresi", "Emiş Filtresi", "Basınç Filtresi 250 bar", "Endüstriyel Hava Filtresi",
         "Yağ Filtre Elemanı"),
    ),
)

#: Aylık mevsimsellik çarpanları (Ocak → Aralık).
SEASONALITY = (0.86, 0.92, 1.08, 1.10, 1.05, 0.98, 0.90, 0.70, 1.02, 1.14, 1.16, 1.06)
SEGMENT_DISCOUNT = {"stratejik": 0.08, "büyüme": 0.05, "standart": 0.02}
SALES_REPS = {
    "Batı Avrupa": "Elif Kaya",
    "Güney Avrupa": "Murat Yılmaz",
    "Doğu Avrupa": "Zeynep Arslan",
    "Kuzey Amerika": "Can Öztürk",
    "MENA": "Deniz Acar",
}
NAME_STEMS = ("Atlas", "Nord", "Delta", "Orion", "Vega", "Alfa", "Sigma", "Kappa", "Prime", "Terra", "Nova", "Helix")
NAME_WORDS = ("Flow", "Industrie", "Technik", "Hydraulics", "Fluid", "Systems", "Supply", "Engineering")
CUSTOMER_TYPES = ("distribütör", "üretici (OEM)", "proje firması", "perakendeci")
INCOTERMS_BY_MODE = {"kara": ("DAP", "FCA", "EXW"), "deniz": ("CIF", "FOB", "CFR")}
SELLER_PAYS_MAIN_CARRIAGE = {"CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP"}
CARRIERS = {
    "kara": ("Anadolu Lojistik", "Trakya Nakliyat"),
    "deniz": ("Mavi Hat Denizcilik", "Ege Konteyner Hatları"),
    "hava": ("Hızlı Kargo Havayolu",),
}
COMPETITORS = (("Rakip A (Almanya)", 1.12), ("Rakip B (İtalya)", 1.02), ("Rakip C (Çin)", 0.78))
WAREHOUSES = ("Gebze Ana Depo", "Mersin Liman Deposu")
ACTIVITY_TYPES = ("ziyaret", "toplantı", "teklif", "e-posta", "şikâyet", "fuar")
ACTIVITY_WEIGHTS = (0.18, 0.2, 0.2, 0.27, 0.06, 0.09)
ACTIVITY_NOTES = {
    "ziyaret": ("Tesis ziyareti yapıldı", "Yeni proje ihtiyaçları konuşuldu", "Yıllık değerlendirme ziyareti"),
    "toplantı": ("Fiyat görüşmesi", "Teslim planı toplantısı", "Çerçeve anlaşma görüşmesi"),
    "teklif": ("Yeni ürün grubu için teklif verildi", "Revize teklif gönderildi", "Proje teklifi hazırlandı"),
    "e-posta": ("Sipariş takibi", "Teknik doküman paylaşıldı", "Ödeme hatırlatması"),
    "şikâyet": ("Teslim gecikmesi şikâyeti", "Ambalaj hasarı bildirimi", "Rakip fiyatının daha düşük olduğu iletildi"),
    "fuar": ("Fuarda stant ziyareti", "Fuar sonrası görüşme"),
}
STAGES = (
    ("keşif", "açık", 15, 0.18),
    ("teklif", "açık", 35, 0.27),
    ("müzakere", "açık", 60, 0.2),
    ("kazanıldı", "kazanıldı", 100, 0.2),
    ("kaybedildi", "kaybedildi", 0, 0.15),
)


# ---------------------------------------------------------------------------
# Tarih yardımcıları
# ---------------------------------------------------------------------------


def _add_months(value: date, months: int) -> date:
    index = value.year * 12 + value.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def _month_end(value: date) -> date:
    return _add_months(value.replace(day=1), 1) - timedelta(days=1)


def _parse_end_month(end_month: str | date | None) -> date:
    if end_month is None:
        return _add_months(date.today().replace(day=1), -1)
    if isinstance(end_month, date):
        return end_month.replace(day=1)
    try:
        year, month = (int(part) for part in str(end_month).strip().split("-")[:2])
        return date(year, month, 1)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Geçersiz bitiş ayı: {end_month!r} (beklenen biçim YYYY-AA)") from exc


def _period(value: date) -> str:
    return f"{value.year:04d}-{value.month:02d}"


# ---------------------------------------------------------------------------
# Üretici
# ---------------------------------------------------------------------------


class _SampleBuilder:
    def __init__(self, months: int, end_month: date, seed: int) -> None:
        self.rng = np.random.default_rng(seed)
        self.end_month = end_month
        self.months = [_add_months(end_month, -offset) for offset in range(months - 1, -1, -1)]
        self.start = self.months[0]
        self.end = _month_end(end_month)
        self.countries = {country.name: country for country in COUNTRIES}
        self.tables: dict[str, pd.DataFrame] = {}

    # ------------------------------------------------------------------ yardımcılar

    def uniform(self, low: float, high: float) -> float:
        return float(self.rng.uniform(low, high))

    def integer(self, low: int, high: int) -> int:
        """[low, high) aralığında tam sayı."""
        return int(self.rng.integers(low, high))

    def choice(self, items: tuple | list, weights: tuple | list | None = None) -> Any:
        if weights is None:
            return items[self.integer(0, len(items))]
        probabilities = np.asarray(weights, dtype=float)
        return items[int(self.rng.choice(len(items), p=probabilities / probabilities.sum()))]

    def rate(self, currency: str, day: date) -> float:
        if currency == "USD":
            return 1.0
        series = self.fx[currency]
        value = series.asof(pd.Timestamp(day))
        return float(series.iloc[0] if pd.isna(value) else value)

    # ------------------------------------------------------------------ tablolar

    def build(self) -> dict[str, pd.DataFrame]:
        self.build_fx()
        self.build_products()
        self.build_customers()
        self.build_sales()
        self.build_product_costs()
        self.build_budget()
        self.build_opportunities()
        self.build_activities()
        self.build_trade_tables()
        self.build_competitor_prices()
        self.build_market_data()
        self.build_inventory()
        self.build_production_capacity()
        return {name: self.tables[name] for name in TABLES}

    def build_fx(self) -> None:
        days = pd.date_range(self.start, self.end, freq="D")
        settings = {"EUR": (1.08, 0.0, 0.0045), "GBP": (1.27, 0.0, 0.005), "TRY": (0.031, -0.0009, 0.004)}
        self.fx: dict[str, pd.Series] = {}
        rows = []
        for currency, (start_rate, drift, volatility) in settings.items():
            path = start_rate * np.exp(np.cumsum(self.rng.normal(drift, volatility, len(days))))
            series = pd.Series(np.round(path, 6), index=days)
            series = series[series.index.day_of_week < 5]
            self.fx[currency] = series
            rows += [
                {"date": day.date().isoformat(), "currency": currency, "rate_to_usd": float(rate)}
                for day, rate in series.items()
            ]
        self.tables["fx_rates"] = pd.DataFrame(rows)

    def build_products(self) -> None:
        self.products: list[dict[str, Any]] = []
        counter = 0
        for category_index, category in enumerate(CATEGORIES):
            for variant, model in enumerate(category.models):
                counter += 1
                price = round(category.base_price * self.uniform(0.6, 1.6), 2)
                margin = category.margin + float(self.rng.normal(0, 0.04))
                if variant == len(category.models) - 1 and category_index in (0, 3):
                    margin = -0.04  # zarar eden ürün
                launch = self.start - timedelta(days=self.integer(200, 2000))
                status = "aktif"
                if category_index == 4 and variant == 2:
                    launch = _add_months(self.end_month, -min(7, len(self.months) - 1))  # yeni ürün
                if category_index == 2 and variant == 3:
                    status = "pasif"  # son 6 ayda satılmayan ürün
                self.products.append(
                    {
                        "product_id": f"P{counter:03d}",
                        "product_name": model,
                        "product_category": category.name,
                        "hs_code": f"{category.hs6}{self.integer(10, 99):02d}",
                        "unit_weight_kg": round(category.weight_kg * self.uniform(0.7, 1.4), 2),
                        "list_price_usd": price,
                        "standard_cost_usd": round(price * 0.95 * (1 - margin), 2),
                        "launch_date": launch.isoformat(),
                        "status": status,
                        "_category": category,
                        "_popularity": self.uniform(0.5, 1.5),
                        "_launch": launch,
                    }
                )
        self.tables["products"] = pd.DataFrame(
            [{key: value for key, value in item.items() if not key.startswith("_")} for item in self.products]
        )

    def build_customers(self) -> None:
        month_count = len(self.months)
        weights = [country.weight for country in COUNTRIES]
        self.customers: list[dict[str, Any]] = []
        for index in range(1, CUSTOMER_COUNT + 1):
            country = self.choice(COUNTRIES, weights)
            size = float(self.rng.lognormal(0, 0.8))
            starts_later = self.rng.random() < 0.2 and month_count > 12
            start_index = self.integer(6, month_count - 6) if starts_later else 0
            first_order = (
                self.months[start_index] + timedelta(days=self.integer(0, 27))
                if starts_later
                else self.start - timedelta(days=self.integer(90, 1500))
            )
            mode = country.transport_mode
            incoterms = ("DDP", "CIF", "FOB") if country.name == "ABD" else INCOTERMS_BY_MODE[mode]
            self.customers.append(
                {
                    "customer_id": f"C{index:03d}",
                    "customer_name": (
                        f"{NAME_STEMS[(index - 1) % len(NAME_STEMS)]} "
                        f"{NAME_WORDS[((index - 1) // len(NAME_STEMS)) % len(NAME_WORDS)]} {country.legal_suffix}"
                    ),
                    "country": country.name,
                    "customer_type": self.choice(CUSTOMER_TYPES, (0.45, 0.25, 0.2, 0.1)),
                    "payment_terms_days": self.choice(
                        (30, 45, 60, 90), (0.2, 0.2, 0.4, 0.2) if country.region == "MENA" else (0.35, 0.3, 0.3, 0.05)
                    ),
                    "first_order_date": first_order.isoformat(),
                    "status": "aktif",
                    "_country": country,
                    "_size": size,
                    "_start": start_index,
                    "_stop": month_count,
                    "_declining": False,
                    "_late_mean": float(self.rng.normal(3, 4)),
                    "_categories": [
                        CATEGORIES[i] for i in self.rng.choice(len(CATEGORIES), size=2, replace=False)
                    ],
                    "_incoterm": self.choice(incoterms, (0.5, 0.3, 0.2)),
                }
            )

        ranked = sorted(self.customers, key=lambda item: item["_size"], reverse=True)
        for rank, customer in enumerate(ranked):
            share = rank / len(ranked)
            customer["segment"] = "stratejik" if share < 0.15 else ("büyüme" if share < 0.5 else "standart")
            customer["credit_limit_usd"] = float(max(20000, round(customer["_size"] * 60000, -3)))
            customer["_order_probability"] = 0.3 + 0.55 * min(customer["_size"] / 2.5, 1.0)

        established = [c for c in ranked[3:] if c["_start"] == 0]
        if month_count > 12 and len(established) >= 12:
            for customer in established[0:12:3]:  # siparişi duran müşteriler
                customer["_stop"] = month_count - self.integer(4, 8)
            for customer in established[1:12:3]:  # siparişi belirgin düşen müşteriler
                customer["_declining"] = True
            for customer in established[2:12:2]:  # vadesini düzenli aşan müşteriler
                customer["_late_mean"] = self.uniform(25, 55)

        columns = (
            "customer_id", "customer_name", "country", "segment", "customer_type", "credit_limit_usd",
            "payment_terms_days", "first_order_date", "status",
        )
        self.tables["customers"] = pd.DataFrame([{key: item[key] for key in columns} for item in self.customers])

    def _eligible_products(self, customer: dict[str, Any], day: date, month_index: int) -> list[dict[str, Any]]:
        categories = list(customer["_categories"])
        if self.rng.random() < 0.15:
            categories.append(self.choice(CATEGORIES))
        late = month_index >= len(self.months) - 6
        return [
            product
            for product in self.products
            if product["_category"] in categories
            and product["_launch"] <= day
            and not (late and product["status"] == "pasif")
        ]

    def build_sales(self) -> None:
        month_count = len(self.months)
        sales: list[dict[str, Any]] = []
        receivables: list[dict[str, Any]] = []
        shipments: list[dict[str, Any]] = []
        invoice_no = shipment_no = 0
        for month_index, month in enumerate(self.months):
            season = SEASONALITY[month.month - 1]
            years = month_index / 12
            month_days = _month_end(month).day
            freight_drift = 1 + 0.25 * max(0, month_index - (month_count - 12)) / 12
            for customer in self.customers:
                if not customer["_start"] <= month_index < customer["_stop"]:
                    continue
                declining = customer["_declining"] and month_index >= month_count - 6
                probability = customer["_order_probability"] * season * (0.45 if declining else 1.0)
                invoices = 1 if self.rng.random() < min(probability, 0.97) else 0
                if invoices and customer["segment"] == "stratejik" and self.rng.random() < 0.35:
                    invoices = 2
                for _ in range(invoices):
                    invoice_no += 1
                    day = month + timedelta(days=self.integer(0, month_days))
                    lines = self._invoice_lines(customer, day, month_index, years, season, declining, invoice_no)
                    if not lines:
                        invoice_no -= 1
                        continue
                    sales += lines
                    receivables.append(self._receivable(customer, lines, day))
                    for shipment in self._shipments(customer, lines, day, freight_drift):
                        shipment_no += 1
                        shipment["shipment_id"] = f"SHP-{shipment_no:06d}"
                        shipments.append(shipment)

        self.tables["sales"] = pd.DataFrame(
            [{key: value for key, value in row.items() if not key.startswith("_")} for row in sales]
        )
        self.tables["receivables"] = pd.DataFrame(receivables)
        shipment_columns = (
            "shipment_id", "invoice_id", "order_id", "ship_date", "destination_country", "transport_mode",
            "carrier", "incoterm", "origin_port", "destination_port", "weight_kg", "container_count",
            "freight_cost_usd", "insurance_cost_usd", "customs_cost_usd", "other_cost_usd",
            "planned_delivery_date", "delivery_date",
        )
        self.tables["shipments"] = pd.DataFrame([{key: item[key] for key in shipment_columns} for item in shipments])

    def _invoice_lines(
        self,
        customer: dict[str, Any],
        day: date,
        month_index: int,
        years: float,
        season: float,
        declining: bool,
        invoice_no: int,
    ) -> list[dict[str, Any]]:
        candidates = self._eligible_products(customer, day, month_index)
        if not candidates:
            return []
        country: _Country = customer["_country"]
        count = min(self.integer(1, 5), len(candidates))
        weights = np.array([product["_popularity"] for product in candidates])
        picks = self.rng.choice(len(candidates), size=count, replace=False, p=weights / weights.sum())
        currency = country.currency
        rate = self.rate(currency, day)
        invoice_id = f"INV-{day.year}{day.month:02d}-{invoice_no:05d}"
        lines = []
        for pick in sorted(int(i) for i in picks):
            product = candidates[pick]
            category: _Category = product["_category"]
            quantity = (
                category.base_quantity
                * customer["_size"] ** 0.7
                * 1.07**years
                * float(self.rng.lognormal(0, 0.35))
                * (0.7 if declining else 1.0)
                * (0.85 + 0.15 * season)
            )
            quantity = max(1, int(round(quantity)))
            unit_price = product["list_price_usd"] * country.price_factor * 1.03**years * self.uniform(0.97, 1.03)
            discount_rate = min(max(SEGMENT_DISCOUNT[customer["segment"]] + self.uniform(-0.01, 0.02), 0.0), 0.3)
            if self.rng.random() < 0.004:
                discount_rate = 0.45  # olağandışı iskonto (anomali)
            gross = quantity * unit_price
            discount = round(gross * discount_rate, 2)
            net_usd = round(gross - discount, 2)
            net_local = round(net_usd / rate, 2)
            lines.append(
                {
                    "invoice_id": invoice_id,
                    "invoice_date": day.isoformat(),
                    "order_id": f"SO-{invoice_no:05d}",
                    "customer_id": customer["customer_id"],
                    "product_id": product["product_id"],
                    "country": country.name,
                    "region": country.region,
                    "currency": currency,
                    "quantity": quantity,
                    "unit_price": round(net_local / quantity, 4),
                    "net_amount": net_local,
                    "net_amount_usd": net_usd,
                    "discount_usd": discount,
                    "fx_rate_to_usd": rate,
                    "channel": (
                        "distribütör"
                        if customer["customer_type"] == "distribütör"
                        else ("e-ihracat" if customer["_size"] < 0.5 else "doğrudan")
                    ),
                    "sales_rep": SALES_REPS[country.region],
                    "incoterm": customer["_incoterm"],
                    "_weight": quantity * product["unit_weight_kg"],
                }
            )
        for line in lines:
            line["_invoice_weight"] = sum(item["_weight"] for item in lines)
        return lines

    def _receivable(self, customer: dict[str, Any], lines: list[dict[str, Any]], day: date) -> dict[str, Any]:
        amount_usd = round(sum(line["net_amount_usd"] for line in lines), 2)
        amount_local = round(sum(line["net_amount"] for line in lines), 2)
        due = day + timedelta(days=int(customer["payment_terms_days"]))
        late_days = int(round(float(self.rng.normal(customer["_late_mean"], 6))))
        paid = max(due + timedelta(days=late_days), day + timedelta(days=3))
        paid_date: str | None = paid.isoformat()
        paid_amount: float | None = amount_usd
        if paid > self.end:
            paid_date, paid_amount = None, None
        elif self.rng.random() < 0.03:
            paid_amount = round(amount_usd * 0.5, 2)  # kısmi tahsilat
        return {
            "invoice_id": lines[0]["invoice_id"],
            "customer_id": customer["customer_id"],
            "invoice_date": day.isoformat(),
            "due_date": due.isoformat(),
            "currency": lines[0]["currency"],
            "amount": amount_local,
            "amount_usd": amount_usd,
            "paid_date": paid_date,
            "paid_amount_usd": paid_amount,
        }

    def _shipments(
        self, customer: dict[str, Any], lines: list[dict[str, Any]], day: date, freight_drift: float
    ) -> list[dict[str, Any]]:
        country: _Country = customer["_country"]
        invoice_value = sum(line["net_amount_usd"] for line in lines)
        weight = lines[0]["_invoice_weight"] * 1.08
        mode = country.transport_mode
        if weight < 1500 and self.rng.random() < 0.06:
            mode = "hava"
        parts = 2 if self.rng.random() < 0.08 else 1
        incoterm = customer["_incoterm"]
        result = []
        for _ in range(parts):
            part_weight = weight / parts
            containers = max(1, math.ceil(part_weight / 18000)) if mode == "deniz" else None
            if mode == "kara":
                freight = 0.16 * part_weight * country.distance + 300
                transit = self.integer(4, 9) + int(country.distance * 2)
                origin = "Habur" if country.name == "Irak" else "Kapıkule"
            elif mode == "deniz":
                freight = (containers or 1) * 1400 * country.distance + 0.02 * part_weight
                transit = 8 + int(country.distance * 12) + self.integer(0, 6)
                origin = self.choice(("Mersin", "Ambarlı"))
            else:
                freight = 2.6 * part_weight + 150
                transit = self.integer(2, 5)
                origin = "İstanbul Havalimanı"
            freight *= freight_drift * self.uniform(0.9, 1.1)
            if incoterm not in SELLER_PAYS_MAIN_CARRIAGE:
                freight *= 0.12  # yalnızca yükleme limanına/sınıra kadar olan taşıma
            customs = self.uniform(60, 180) + (invoice_value / parts * 0.028 if incoterm == "DDP" else 0.0)
            ship = min(day + timedelta(days=self.integer(0, 6)), self.end)
            planned = ship + timedelta(days=transit)
            delay = self.integer(-2, 1) if self.rng.random() < 0.72 else self.integer(1, 12)
            delivered = planned + timedelta(days=delay)
            result.append(
                {
                    "invoice_id": lines[0]["invoice_id"],
                    "order_id": lines[0]["order_id"],
                    "ship_date": ship.isoformat(),
                    "destination_country": country.name,
                    "transport_mode": mode,
                    "carrier": self.choice(CARRIERS[mode]),
                    "incoterm": incoterm,
                    "origin_port": origin,
                    "destination_port": f"{country.port} Havalimanı" if mode == "hava" else country.port,
                    "weight_kg": round(part_weight, 1),
                    "container_count": containers,
                    "freight_cost_usd": round(freight, 2),
                    "insurance_cost_usd": round(invoice_value / parts * 0.0035, 2) if incoterm in ("CIF", "CIP", "DDP") else 0.0,
                    "customs_cost_usd": round(customs, 2),
                    "other_cost_usd": round(self.uniform(10, 90), 2),
                    "planned_delivery_date": planned.isoformat(),
                    "delivery_date": delivered.isoformat() if delivered <= self.end else None,
                }
            )
        return result

    def build_product_costs(self) -> None:
        rows = []
        # Son ürünün aylık maliyet kaydı yoktur: maliyeti ürün kartındaki standart maliyetten gelir.
        for product in self.products[:-1]:
            for month_index, month in enumerate(self.months):
                years = month_index / 12
                unit_cost = product["standard_cost_usd"] * 1.045**years * self.uniform(0.985, 1.015)
                raw_share = 0.52 + 0.012 * years
                shares = {"raw": raw_share, "labor": 0.24, "overhead": 0.16}
                shares["packaging"] = 1 - sum(shares.values())
                rows.append(
                    {
                        "product_id": product["product_id"],
                        "period": _period(month),
                        "unit_cost_usd": round(unit_cost, 2),
                        "raw_material_cost_usd": round(unit_cost * shares["raw"], 2),
                        "labor_cost_usd": round(unit_cost * shares["labor"], 2),
                        "overhead_cost_usd": round(unit_cost * shares["overhead"], 2),
                        "packaging_cost_usd": round(unit_cost * shares["packaging"], 2),
                    }
                )
        self.tables["product_costs"] = pd.DataFrame(rows)

    def _sales_frame(self) -> pd.DataFrame:
        sales = self.tables["sales"].copy()
        sales["invoice_date"] = pd.to_datetime(sales["invoice_date"])
        sales["period"] = sales["invoice_date"].dt.strftime("%Y-%m")
        categories = {product["product_id"]: product["product_category"] for product in self.products}
        sales["product_category"] = sales["product_id"].map(categories)
        return sales

    def build_budget(self) -> None:
        sales = self._sales_frame()
        actual = sales.groupby(["period", "country", "product_category"])["net_amount_usd"].sum()
        rows = []
        targets = [*self.months[12:], *(_add_months(self.end_month, offset) for offset in range(1, 7))]
        for month in targets:
            prior = _period(_add_months(month, -12))
            if prior not in actual.index.get_level_values(0):
                continue
            for (country, category), value in actual.loc[prior].items():
                rows.append(
                    {
                        "period": _period(month),
                        "country": country,
                        "product_category": category,
                        "target_revenue_usd": round(float(value) * self.uniform(1.05, 1.2), 2),
                        "target_margin_pct": 30.0,
                    }
                )
        frame = pd.DataFrame(
            rows, columns=["period", "country", "product_category", "target_revenue_usd", "target_margin_pct"]
        )
        self.tables["budget"] = frame

    def build_opportunities(self) -> None:
        rows = []
        stage_weights = [stage[3] for stage in STAGES]
        leads = [
            {"customer_id": f"LEAD-{index:02d}", "country": name, "_size": self.uniform(0.5, 1.5)}
            for index, (name, _scale, _growth) in enumerate(WHITE_SPACE_MARKETS * 2, start=1)
        ]
        accounts = [*self.customers, *leads]
        for index in range(1, 91):
            account = self.choice(accounts)
            stage, status, probability, _weight = self.choice(STAGES, stage_weights)
            created = self.end - timedelta(days=self.integer(5, 270))
            close = created + timedelta(days=self.integer(30, 200))
            rows.append(
                {
                    "opportunity_id": f"OPP-{index:04d}",
                    "customer_id": account["customer_id"],
                    "country": account["country"],
                    "stage": stage,
                    "status": status,
                    "probability": probability,
                    "expected_value_usd": round(float(self.rng.lognormal(10.3, 0.6)) * account["_size"], -2),
                    "created_date": created.isoformat(),
                    "expected_close_date": close.isoformat(),
                    "product_category": self.choice(CATEGORIES).name,
                }
            )
        self.tables["opportunities"] = pd.DataFrame(rows)

    def build_activities(self) -> None:
        rows = []
        window_start = max(self.start, self.end - timedelta(days=540))
        span = (self.end - window_start).days + 1
        sizes = [customer["_size"] for customer in self.customers]
        for _ in range(450):
            customer = self.choice(self.customers, sizes)
            kind = self.choice(ACTIVITY_TYPES, ACTIVITY_WEIGHTS)
            rows.append(
                {
                    "customer_id": customer["customer_id"],
                    "activity_date": (window_start + timedelta(days=self.integer(0, span))).isoformat(),
                    "activity_type": kind,
                    "notes": self.choice(ACTIVITY_NOTES[kind]),
                }
            )
        # Siparişi duran müşterilerden, durmadan önceki aylarda şikâyet kayıtları.
        for customer in self.customers:
            if customer["_stop"] < len(self.months):
                stop_month = self.months[customer["_stop"]]
                for offset in (3, 2):
                    rows.append(
                        {
                            "customer_id": customer["customer_id"],
                            "activity_date": (_add_months(stop_month, -offset) + timedelta(days=self.integer(0, 25))).isoformat(),
                            "activity_type": "şikâyet",
                            "notes": self.choice(ACTIVITY_NOTES["şikâyet"]),
                        }
                    )
        rows.sort(key=lambda row: row["activity_date"])
        for index, row in enumerate(rows, start=1):
            row["activity_id"] = f"ACT-{index:05d}"
        columns = ("activity_id", "customer_id", "activity_date", "activity_type", "notes")
        self.tables["activities"] = pd.DataFrame([{key: row[key] for key in columns} for row in rows])

    def build_trade_tables(self) -> None:
        agreements = {
            "AB-Türkiye Gümrük Birliği": ("yürürlükte", "1996-01-01", "A.TR", 0.0),
            "Türkiye-Birleşik Krallık STA": ("yürürlükte", "2021-01-01", "EUR.1 / menşe beyanı", 0.0),
            "Türkiye-Mısır STA": ("yürürlükte", "2007-03-01", "EUR.1", 0.3),
            "Türkiye-BAE Kapsamlı Ekonomik Ortaklık Anlaşması": ("yürürlükte", "2023-09-01", "Menşe şahadetnamesi", 0.2),
            "Türkiye-Körfez İşbirliği Konseyi STA": ("müzakerede", None, None, None),
        }
        country_agreement = {
            **{country.name: "AB-Türkiye Gümrük Birliği" for country in COUNTRIES if country.currency == "EUR"},
            "Birleşik Krallık": "Türkiye-Birleşik Krallık STA",
            "Mısır": "Türkiye-Mısır STA",
            "Birleşik Arap Emirlikleri": "Türkiye-BAE Kapsamlı Ekonomik Ortaklık Anlaşması",
            "Suudi Arabistan": "Türkiye-Körfez İşbirliği Konseyi STA",
        }
        self.tables["trade_agreements"] = pd.DataFrame(
            [
                {
                    "country": country,
                    "agreement_name": name,
                    "status": agreements[name][0],
                    "effective_date": agreements[name][1],
                    "origin_document": agreements[name][2],
                }
                for country, name in country_agreement.items()
            ]
        )

        tariffs = []
        for country in COUNTRIES:
            agreement = country_agreement.get(country.name)
            status, _effective, _document, factor = agreements[agreement] if agreement else (None, None, None, None)
            for category in CATEGORIES:
                mfn = round(country.mfn_base * self.uniform(0.6, 1.5), 1)
                preferential = round(mfn * factor, 1) if status == "yürürlükte" and factor is not None else None
                tariffs.append(
                    {
                        "hs_code": category.hs6,
                        "destination_country": country.name,
                        "mfn_rate_pct": mfn,
                        "preferential_rate_pct": preferential,
                        "agreement_name": agreement if preferential is not None else None,
                        "effective_date": f"{self.start.year}-01-01",
                    }
                )
        self.tables["tariffs"] = pd.DataFrame(tariffs)

        self.tables["trade_restrictions"] = pd.DataFrame(
            [
                {"country": "Irak", "restriction_type": "lisans", "hs_code_prefix": "8413",
                 "description": "Pompa ve benzeri ekipmanlarda ithalat lisansı ve ön uygunluk belgesi gerekir.",
                 "effective_date": f"{self.start.year}-03-01"},
                {"country": "ABD", "restriction_type": "anti-damping", "hs_code_prefix": "730719",
                 "description": "Belirli dökme boru bağlantı parçalarına ek anti-damping vergisi uygulanır.",
                 "effective_date": f"{self.start.year}-06-01"},
                {"country": "Suudi Arabistan", "restriction_type": "teknik düzenleme", "hs_code_prefix": None,
                 "description": "Ürünler için çevrim içi ürün uygunluk sertifikası gerekir.",
                 "effective_date": f"{self.start.year}-01-01"},
                {"country": "Mısır", "restriction_type": "kayıt", "hs_code_prefix": "8481",
                 "description": "Vana grubunda üretici tesis kaydı zorunludur.",
                 "effective_date": f"{self.start.year}-01-01"},
                {"country": "Birleşik Krallık", "restriction_type": "teknik düzenleme", "hs_code_prefix": "8481",
                 "description": "Basınçlı ekipmanlarda ülkeye özgü uygunluk işaretlemesi gerekir.",
                 "effective_date": f"{self.start.year}-01-01"},
            ]
        )

        valid_until = _add_months(self.end_month, 18).isoformat()
        self.tables["export_incentives"] = pd.DataFrame(
            [
                {"program_id": "INC-01", "program_name": "Yurt Dışı Fuar Katılım Desteği", "category": "fuar",
                 "provider": "Ticaret Bakanlığı",
                 "description": "Yurt dışı sektörel fuarlarda stant kirası ve nakliye giderlerinin desteklenmesi.",
                 "eligibility": "İhracatçı birliği üyesi imalatçı ve ihracatçı şirketler",
                 "benefit": "%50 (öncelikli pazarlarda %70)", "max_amount_usd": 25000, "valid_until": valid_until},
                {"program_id": "INC-02", "program_name": "Pazara Giriş Belgeleri Desteği", "category": "pazara giriş",
                 "provider": "Ticaret Bakanlığı",
                 "description": "Hedef pazarda zorunlu ürün belgesi, test ve sertifika giderlerinin desteklenmesi.",
                 "eligibility": "Belge masrafı yapan imalatçı şirketler",
                 "benefit": "%60", "max_amount_usd": 50000, "valid_until": valid_until},
                {"program_id": "INC-03", "program_name": "E-İhracat Pazar Yeri Desteği", "category": "e-ihracat",
                 "provider": "Ticaret Bakanlığı",
                 "description": "Yurt dışı e-ticaret pazar yerlerine üyelik ve reklam giderlerinin desteklenmesi.",
                 "eligibility": "E-ihracat yapan veya yapmayı planlayan şirketler",
                 "benefit": "%80", "max_amount_usd": 20000, "valid_until": valid_until},
                {"program_id": "INC-04", "program_name": "Pazar Araştırması ve Rapor Desteği", "category": "tanıtım",
                 "provider": "Ticaret Bakanlığı",
                 "description": "Yeni pazar araştırması, sektör raporu ve pazar ziyareti giderlerinin desteklenmesi.",
                 "eligibility": "Yeni pazara girmeyi planlayan ihracatçılar",
                 "benefit": "%60", "max_amount_usd": 15000, "valid_until": valid_until},
                {"program_id": "INC-05", "program_name": "İhracat Kredi Sigortası", "category": "sigorta",
                 "provider": "İhracat kredi kuruluşu",
                 "description": "Vadeli ihracat alacaklarının ticari ve politik risklere karşı sigortalanması.",
                 "eligibility": "Vadeli satış yapan ihracatçılar",
                 "benefit": "Alacağın %90'ına kadar teminat", "max_amount_usd": None, "valid_until": valid_until},
                {"program_id": "INC-06", "program_name": "Sevk Öncesi İhracat Kredisi", "category": "finansman",
                 "provider": "İhracat kredi kuruluşu",
                 "description": "İhracat taahhüdü karşılığında uygun maliyetli işletme sermayesi finansmanı.",
                 "eligibility": "İhracat taahhüdü veren imalatçı-ihracatçılar",
                 "benefit": "Piyasa altı faiz oranı", "max_amount_usd": 2000000, "valid_until": valid_until},
            ]
        )

    def build_competitor_prices(self) -> None:
        rows = []
        quarters = sorted({(month.year, (month.month - 1) // 3) for month in self.months[-24:]})
        observed = [country for country in COUNTRIES if country.weight >= 4]
        for year, quarter in quarters:
            quarter_start = date(year, quarter * 3 + 1, 1)
            quarter_end = min(_month_end(_add_months(quarter_start, 2)), self.end)
            span = (quarter_end - quarter_start).days + 1
            years = max(0, (quarter_start - self.start).days) / 365
            for country in observed:
                for category in CATEGORIES:
                    our_price = category.base_price * country.price_factor * 0.95 * 1.03**years
                    for competitor, factor in COMPETITORS:
                        if self.rng.random() > 0.7:
                            continue
                        products = [p for p in self.products if p["_category"] is category]
                        rows.append(
                            {
                                "date": (quarter_start + timedelta(days=self.integer(0, span))).isoformat(),
                                "competitor": competitor,
                                "country": country.name,
                                "product_category": category.name,
                                "price_usd": round(our_price * factor * self.uniform(0.92, 1.08), 2),
                                "product_id": self.choice(products)["product_id"] if self.rng.random() < 0.5 else None,
                            }
                        )
        self.tables["competitor_prices"] = pd.DataFrame(rows)

    def build_market_data(self) -> None:
        rows = []
        years = sorted({month.year for month in self.months})
        markets = [(country.name, country.market_scale, country.market_growth) for country in COUNTRIES]
        for name, scale, growth in [*markets, *WHITE_SPACE_MARKETS]:
            for category in CATEGORIES:
                size = category.market_scale * scale * self.uniform(0.7, 1.3)
                for year in years:
                    growth_pct = round(float(self.rng.normal(growth, 2.5)), 1)
                    size *= 1 + growth_pct / 100
                    rows.append(
                        {
                            "year": year,
                            "country": name,
                            "product_category": category.name,
                            "market_size_usd": round(size, -3),
                            "market_growth_pct": growth_pct,
                            "import_value_usd": round(size * self.uniform(0.3, 0.75), -3),
                        }
                    )
        self.tables["market_data"] = pd.DataFrame(rows)

    def _daily_demand(self, sales: pd.DataFrame, as_of: pd.Timestamp, days: int = 90) -> pd.Series:
        window = sales[(sales["invoice_date"] > as_of - pd.Timedelta(days=days)) & (sales["invoice_date"] <= as_of)]
        return window.groupby("product_id")["quantity"].sum() / days

    def build_inventory(self) -> None:
        sales = self._sales_frame()
        cover_targets = (8, 20, 45, 60, 90, 150, 220)
        cover_by_product = {
            product["product_id"]: self.choice(cover_targets, (0.12, 0.13, 0.2, 0.2, 0.15, 0.12, 0.08))
            for product in self.products
        }
        rows = []
        for month in self.months[-6:]:
            as_of = pd.Timestamp(_month_end(month))
            demand = self._daily_demand(sales, as_of)
            for product in self.products:
                daily = float(demand.get(product["product_id"], 0.0))
                if daily == 0 and product["status"] != "pasif":
                    continue
                for warehouse, share in zip(WAREHOUSES, (0.65, 0.35)):
                    base = daily * share
                    on_hand = base * cover_by_product[product["product_id"]] * self.uniform(0.85, 1.15)
                    if product["status"] == "pasif":
                        on_hand = 40 * share
                    rows.append(
                        {
                            "snapshot_date": as_of.date().isoformat(),
                            "product_id": product["product_id"],
                            "warehouse": warehouse,
                            "on_hand_qty": int(round(on_hand)),
                            "reserved_qty": int(round(on_hand * self.uniform(0, 0.15))),
                            "in_transit_qty": int(round(base * self.uniform(5, 20))) if self.rng.random() < 0.3 else 0,
                            "reorder_point": int(round(base * 30)),
                            "safety_stock": int(round(base * 12)),
                        }
                    )
        self.tables["inventory"] = pd.DataFrame(rows)

    def build_production_capacity(self) -> None:
        sales = self._sales_frame()
        recent = sales[sales["invoice_date"] > pd.Timestamp(_add_months(self.end_month, -5))]
        monthly_demand = recent.groupby("product_id")["quantity"].sum() / 6
        periods = [*self.months[-12:], *(_add_months(self.end_month, offset) for offset in range(1, 7))]
        rows = []
        for index, product in enumerate(self.products):
            demand = float(monthly_demand.get(product["product_id"], 0.0))
            if demand <= 0:
                continue
            headroom = 0.92 if index % 9 == 0 else self.uniform(1.05, 1.5)  # bazı ürünlerde dar kapasite
            capacity = max(1, int(round(demand * headroom)))
            for month in periods:
                planned = int(round(demand * SEASONALITY[month.month - 1] * self.uniform(0.95, 1.08)))
                past = month <= self.end_month
                rows.append(
                    {
                        "period": _period(month),
                        "product_id": product["product_id"],
                        "capacity_units": capacity,
                        "planned_units": planned,
                        "actual_units": int(round(planned * self.uniform(0.9, 1.02))) if past else None,
                    }
                )
        self.tables["production_capacity"] = pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Genel arayüz
# ---------------------------------------------------------------------------


@dataclass
class SampleDataResult:
    output_dir: Path
    files: dict[str, Path]
    row_counts: dict[str, int]
    first_month: str
    last_month: str


def build_sample_tables(
    *, months: int = 36, end_month: str | date | None = None, seed: int = 42
) -> dict[str, pd.DataFrame]:
    """Örnek veri setini bellekte üretir: tablo adı → veri çerçevesi.

    ``end_month`` (YYYY-AA) verinin son ayıdır; verilmezse içinde bulunulan aydan önceki tam ay kullanılır.
    Aynı ``seed`` ve parametreler her zaman aynı veriyi üretir.
    """
    if not MIN_MONTHS <= months <= MAX_MONTHS:
        raise ValueError(f"Ay sayısı {MIN_MONTHS} ile {MAX_MONTHS} arasında olmalıdır (verilen: {months}).")
    return _SampleBuilder(months, _parse_end_month(end_month), seed).build()


def write_sample_data(
    output_dir: str | Path,
    *,
    months: int = 36,
    end_month: str | date | None = None,
    seed: int = 42,
    fmt: OutputFormat = "csv",
    overwrite: bool = False,
) -> SampleDataResult:
    """Örnek veri setini ``output_dir`` dizinine yazar.

    Dizinde aynı adlı bir tablo dosyası varsa (gerçek şirket verisinin üzerine yazmamak için) hata
    verilir. ``overwrite=True`` yalnızca aynı biçimdeki dosyaların üzerine yazar; başka uzantılı bir
    dosya (ör. ``sales.parquet``) okuma önceliğini bozacağından yine hata verilir.
    """
    if fmt not in OUTPUT_EXTENSIONS:
        raise ValueError(f"Geçersiz biçim: {fmt}. Seçenekler: {', '.join(OUTPUT_EXTENSIONS)}")
    output = Path(output_dir).expanduser()
    extension = OUTPUT_EXTENSIONS[fmt]

    conflicts = [
        output / f"{spec.file_stem}{suffix}"
        for spec in TABLES.values()
        for suffix in SUPPORTED_EXTENSIONS
        if (output / f"{spec.file_stem}{suffix}").exists() and (not overwrite or suffix != extension)
    ]
    if conflicts:
        names = ", ".join(path.name for path in conflicts[:6]) + (" ..." if len(conflicts) > 6 else "")
        raise FileExistsError(
            f"{output} dizininde mevcut veri dosyaları var: {names}. Başka bir dizin seçin"
            + ("." if overwrite else " veya aynı biçimdeki dosyaların üzerine yazmak için overwrite kullanın.")
        )

    tables = build_sample_tables(months=months, end_month=end_month, seed=seed)
    output.mkdir(parents=True, exist_ok=True)
    files: dict[str, Path] = {}
    for name, frame in tables.items():
        path = output / f"{TABLES[name].file_stem}{extension}"
        if fmt == "csv":
            frame.to_csv(path, index=False, encoding="utf-8")
        elif fmt == "parquet":
            frame.to_parquet(path, index=False)
        else:
            frame.to_excel(path, index=False)
        files[name] = path

    end = _parse_end_month(end_month)
    return SampleDataResult(
        output_dir=output,
        files=files,
        row_counts={name: len(frame) for name, frame in tables.items()},
        first_month=_period(_add_months(end, -(months - 1))),
        last_month=_period(end),
    )
