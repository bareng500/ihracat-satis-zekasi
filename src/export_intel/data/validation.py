"""Veri dizinindeki tabloların denetimi.

Ajanlar çalıştırılmadan önce şirket verisinin analizlere uygun olup olmadığını kontrol eder:

- tablo dosyalarının varlığı ve okunabilirliği, zorunlu sütunlar,
- tarih, dönem ve sayı sütunlarında okunamayan (boşa düşen) değerler,
- ondalık ayırıcısı belirsiz sayılar (``1.234``) ve gün/ay sırasının nasıl yorumlandığı,
- zorunlu sütunlarda boş değerler, birincil anahtar tekrarları ve birebir aynı satış satırları,
- aynı ülke veya kategorinin farklı yazılmış biçimleri (``Almanya`` / ``ALMANYA``),
- alan kuralları (ör. sıfır/negatif miktar, ileri tarihli fatura, ters yazılmış kur),
- tablolar arası referanslar (ör. satışta olup müşteri ana verisinde olmayan müşteriler),
- satış geçmişinin uzunluğu ve maliyet verisinin kapsamı.

Sonuç, ``export-intel validate-data`` komutuyla tablo halinde veya JSON olarak gösterilir.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal

import pandas as pd

from export_intel.data.filters import match_keys
from export_intel.data.metrics import sales_with_costs
from export_intel.data.parsing import TableFormatError, date_order, months_come_first, parse_numbers
from export_intel.data.schema import REFERENCES, TABLES, TableSpec
from export_intel.data.store import DataSchemaError, DataStore, normalize_table

Severity = Literal["error", "warning", "info"]
TableState = Literal["ok", "missing", "invalid"]

#: Mevsimsel modeller (Holt-Winters, 2×12 hareketli ortalama) için önerilen asgari satış geçmişi.
MIN_HISTORY_MONTHS = 24
EXAMPLE_LIMIT = 5
SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}

#: Gruplama ve filtrelerde kullanılan, yazım farkları denetlenen metin sütunları.
LABEL_COLUMNS = ("country", "destination_country", "product_category", "region", "channel", "segment")

#: Kurun yönünü (1 birim döviz = X USD) denetlemek için geniş tutulmuş makul aralıklar.
PLAUSIBLE_RATES = {
    "EUR": (0.5, 2.0),
    "GBP": (0.7, 2.5),
    "CHF": (0.5, 2.5),
    "TRY": (0.0, 1.0),
    "CNY": (0.05, 0.5),
    "JPY": (0.0, 0.1),
}


@dataclass
class ValidationIssue:
    severity: Severity
    table: str | None
    message: str
    count: int | None = None
    examples: list[str] = field(default_factory=list)


@dataclass
class TableCheck:
    name: str
    description: str
    status: TableState
    path: str | None = None
    rows: int | None = None
    columns: int | None = None


@dataclass
class ValidationReport:
    data_dir: str
    tables: list[TableCheck]
    issues: list[ValidationIssue]
    sales_first_date: str | None = None
    sales_last_date: str | None = None
    sales_months: int | None = None

    @property
    def errors(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity == "error"]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity == "warning"]

    @property
    def ok(self) -> bool:
        """Hata (error) düzeyinde sorun yoksa True. Uyarılar analizleri engellemez."""
        return not self.errors

    def issues_for(self, table: str) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.table == table]

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["ok"] = self.ok
        data["error_count"] = len(self.errors)
        data["warning_count"] = len(self.warnings)
        return data


# ---------------------------------------------------------------------------
# Yardımcılar
# ---------------------------------------------------------------------------


def _examples(values: pd.Series) -> list[str]:
    unique = pd.unique(values.astype(str))
    return [str(value) for value in unique[:EXAMPLE_LIMIT]]


def _present(raw: pd.Series) -> pd.Series:
    """Ham dosyada dolu (boş metin olmayan) hücreler."""
    text = raw.astype("string").str.strip()
    return (text.notna() & (text != "")).fillna(False).astype(bool)


def _lost_in_conversion(raw: pd.Series, converted: pd.Series) -> pd.Series:
    """Ham değeri dolu olduğu halde tür dönüşümünden sonra boş kalan hücreler."""
    return _present(raw) & converted.isna().to_numpy()


def _column_checks(spec: TableSpec, raw: pd.DataFrame, frame: pd.DataFrame) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    kinds = (
        (spec.date_columns, "tarih (YYYY-AA-GG)"),
        (spec.period_columns, "dönem (YYYY-AA)"),
        (spec.numeric_columns, "sayı"),
    )
    for columns, label in kinds:
        for column in columns:
            if column not in frame.columns:
                continue
            lost = _lost_in_conversion(raw[column], frame[column])
            count = int(lost.sum())
            if not count:
                continue
            # Zorunlu bir sütunun hiçbir değeri okunamıyorsa tablo kullanılamaz.
            all_lost = column in spec.required_columns and count == int(_present(raw[column]).sum())
            issues.append(
                ValidationIssue(
                    "error" if all_lost else "warning",
                    spec.name,
                    f"'{column}' sütununda {count} değer {label} olarak okunamadı; bu değerler boş kabul edilir.",
                    count=count,
                    examples=_examples(raw.loc[lost, column]),
                )
            )

    month_first = months_come_first(raw, spec.date_columns)
    for column in spec.date_columns:
        if column in raw.columns and (order := date_order(raw[column], month_first=month_first)):
            issues.append(
                ValidationIssue("info", spec.name, f"'{column}' sütunundaki yılı sonda yazılmış tarihler {order} okundu.")
            )
    numeric = [column for column in spec.numeric_columns if column in raw.columns]
    for column, parsed in parse_numbers(raw, numeric).items():
        count = int(parsed.unclear.sum())
        if not count:
            continue
        examples = [
            f"{text} → {value:g}"
            for text, value in zip(raw.loc[parsed.unclear, column], parsed.values[parsed.unclear])
        ]
        issues.append(
            ValidationIssue(
                "warning",
                spec.name,
                f"'{column}' sütununda {count} değerin binlik mi ondalık mı yazıldığı belirsiz; ondalık ayırıcı "
                f"'{parsed.decimal}' varsayıldı. Yanlışsa dosyayı binlik ayırıcı olmadan dışa aktarın.",
                count=count,
                examples=list(dict.fromkeys(examples))[:EXAMPLE_LIMIT],
            )
        )

    for column in spec.required_columns:
        # Yalnızca dosyada zaten boş olan hücreler sayılır; okunamayan değerler yukarıda raporlandı.
        empty = int((~_present(raw[column])).sum())
        if empty:
            issues.append(
                ValidationIssue(
                    "warning",
                    spec.name,
                    f"Zorunlu '{column}' sütununda {empty} boş değer var.",
                    count=empty,
                )
            )
    return issues


def _key_checks(spec: TableSpec, frame: pd.DataFrame) -> list[ValidationIssue]:
    key = list(spec.primary_key)
    if not key or any(column not in frame.columns for column in key):
        return []
    duplicated = frame[frame.duplicated(key, keep=False)]
    if duplicated.empty:
        return []
    labels = duplicated[key].astype(str).agg(" / ".join, axis=1)
    return [
        ValidationIssue(
            "warning",
            spec.name,
            f"Birincil anahtar ({', '.join(key)}) {labels.nunique()} kayıtta tekrar ediyor "
            f"({len(duplicated)} satır). Tekrarlar toplamları şişirebilir.",
            count=len(duplicated),
            examples=_examples(labels),
        )
    ]


def _label_checks(spec: TableSpec, frame: pd.DataFrame) -> list[ValidationIssue]:
    """Yalnızca büyük/küçük harf, i/ı veya boşlukla ayrılan adlar ayrı gruplar oluşturur ve toplamları böler."""
    issues: list[ValidationIssue] = []
    for column in LABEL_COLUMNS:
        if column not in frame.columns:
            continue
        names = frame[column].dropna().astype(str).drop_duplicates()
        spellings = names.groupby(match_keys(names)).agg(list)
        variants = [" / ".join(repr(name) for name in group) for group in spellings if len(group) > 1]
        if variants:
            issues.append(
                ValidationIssue(
                    "warning",
                    spec.name,
                    f"'{column}' sütununda {len(variants)} değer birden fazla biçimde yazılmış; raporlarda ayrı "
                    "gruplar olarak görünür.",
                    count=len(variants),
                    examples=variants[:EXAMPLE_LIMIT],
                )
            )
    return issues


def _rule(
    frame: pd.DataFrame,
    table: str,
    mask: pd.Series,
    severity: Severity,
    message: str,
    example_column: str | None = None,
) -> list[ValidationIssue]:
    mask = mask.fillna(False).astype(bool)
    count = int(mask.sum())
    if not count:
        return []
    examples = _examples(frame.loc[mask, example_column]) if example_column in frame.columns else []
    return [ValidationIssue(severity, table, message.format(count=count), count=count, examples=examples)]


def _value_checks(name: str, frame: pd.DataFrame, today: pd.Timestamp) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    columns = set(frame.columns)
    if name == "sales":
        issues += _rule(
            frame, name, frame["quantity"] <= 0, "warning",
            "{count} satış satırında miktar sıfır veya negatif (iade/düzeltme olabilir); birim fiyat "
            "hesaplarını etkiler.",
            "invoice_id",
        )
        issues += _rule(
            frame, name, frame["net_amount_usd"] < 0, "info",
            "{count} satış satırında net tutar negatif (iade/kredi notu olarak değerlendirilir).",
            "invoice_id",
        )
        issues += _rule(
            frame, name, frame.duplicated(), "warning",
            "{count} satış satırı başka bir satırın birebir aynısı (mükerrer dışa aktarım olabilir); toplamları "
            "şişirir.",
            "invoice_id",
        )
        issues += _rule(
            frame, name, frame["invoice_date"] >= today + pd.Timedelta(days=1), "warning",
            "{count} satış satırının fatura tarihi gelecekte; dönem sonu ve tahminler bu tarihe göre kayar.",
            "invoice_id",
        )
    elif name == "fx_rates":
        issues += _rule(
            frame, name, frame["rate_to_usd"] <= 0, "error",
            "{count} kur kaydında rate_to_usd sıfır veya negatif.", "currency",
        )
        codes = frame["currency"].astype(str).str.strip().str.upper()
        low = codes.map({code: limits[0] for code, limits in PLAUSIBLE_RATES.items()})
        high = codes.map({code: limits[1] for code, limits in PLAUSIBLE_RATES.items()})
        issues += _rule(
            frame, name, (frame["rate_to_usd"] > 0) & ((frame["rate_to_usd"] < low) | (frame["rate_to_usd"] > high)),
            "warning",
            "{count} kur kaydı beklenen aralığın dışında; kur ters yazılmış olabilir (beklenen: 1 birim döviz = X USD).",
            "currency",
        )
    elif name == "receivables":
        issues += _rule(
            frame, name, frame["due_date"] < frame["invoice_date"], "warning",
            "{count} alacakta vade tarihi fatura tarihinden önce.", "invoice_id",
        )
        if "paid_amount_usd" in columns:
            issues += _rule(
                frame, name, frame["paid_amount_usd"] > frame["amount_usd"] * 1.01, "info",
                "{count} alacakta tahsil edilen tutar fatura tutarını aşıyor.", "invoice_id",
            )
            if "paid_date" in columns:
                issues += _rule(
                    frame, name, frame["paid_date"].isna() & (frame["paid_amount_usd"] > 0), "info",
                    "{count} alacakta tahsil edilen tutar var ama tahsilat tarihi yok; tutar açık bakiyeden düşülür.",
                    "invoice_id",
                )
                issues += _rule(
                    frame, name, frame["paid_date"].notna() & (frame["paid_amount_usd"] == 0), "warning",
                    "{count} alacakta tahsilat tarihi var ama tahsil edilen tutar 0; bu faturalar açık sayılır.",
                    "invoice_id",
                )
    elif name == "shipments":
        if "delivery_date" in columns:
            issues += _rule(
                frame, name, frame["delivery_date"] < frame["ship_date"], "warning",
                "{count} sevkiyatta teslim tarihi yükleme tarihinden önce.", "shipment_id",
            )
        cost_columns = [c for c in ("freight_cost_usd", "insurance_cost_usd", "customs_cost_usd", "other_cost_usd") if c in columns]
        negative = (frame[cost_columns] < 0).any(axis=1)
        issues += _rule(frame, name, negative, "warning", "{count} sevkiyatta negatif lojistik maliyeti var.", "shipment_id")
    elif name == "opportunities" and "probability" in columns:
        issues += _rule(
            frame, name, (frame["probability"] < 0) | (frame["probability"] > 100), "warning",
            "{count} fırsatta olasılık 0-1 veya 0-100 aralığı dışında.", "opportunity_id",
        )
    elif name == "product_costs":
        issues += _rule(
            frame, name, frame["unit_cost_usd"] <= 0, "warning",
            "{count} maliyet kaydında birim maliyet sıfır veya negatif.", "product_id",
        )
    elif name == "inventory":
        issues += _rule(
            frame, name, frame["on_hand_qty"] < 0, "warning",
            "{count} stok kaydında eldeki miktar negatif.", "product_id",
        )
    return issues


def _reference_checks(loaded: dict[str, pd.DataFrame]) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for ref in REFERENCES:
        child, parent = loaded.get(ref.table), loaded.get(ref.ref_table)
        if child is None or parent is None or ref.column not in child.columns or ref.ref_column not in parent.columns:
            continue
        values = child[ref.column].dropna().astype(str)
        values = values[values.str.strip() != ""]
        known = set(parent[ref.ref_column].dropna().astype(str))
        orphans = values[~values.isin(known)]
        if orphans.empty:
            continue
        unique = sorted(orphans.unique())
        issues.append(
            ValidationIssue(
                "warning",
                ref.table,
                f"{ref.table}.{ref.column} sütunundaki {len(unique)} değer {ref.ref_table}.{ref.ref_column} "
                f"içinde bulunamadı ({len(orphans)} satır). Bu kayıtlar eşleştirmelerde ad/kategori/maliyet "
                "bilgisi olmadan kalır.",
                count=len(orphans),
                examples=[str(value) for value in unique[:EXAMPLE_LIMIT]],
            )
        )
    return issues


def _months_between(first: pd.Timestamp, last: pd.Timestamp) -> int:
    return (last.year - first.year) * 12 + (last.month - first.month) + 1


def _sales_checks(report: ValidationReport, store: DataStore, loaded: dict[str, pd.DataFrame]) -> None:
    sales = loaded["sales"]
    dates = sales["invoice_date"].dropna()
    if dates.empty:
        report.issues.append(ValidationIssue("error", "sales", "Satış tablosunda geçerli fatura tarihi yok."))
        return

    first, last = dates.min(), dates.max()
    report.sales_first_date = first.date().isoformat()
    report.sales_last_date = last.date().isoformat()
    report.sales_months = _months_between(first, last)
    if report.sales_months < MIN_HISTORY_MONTHS:
        report.issues.append(
            ValidationIssue(
                "info",
                "sales",
                f"Satış geçmişi {report.sales_months} ay. Mevsimsel tahmin (Holt-Winters) ve mevsimsellik "
                f"endeksleri için en az {MIN_HISTORY_MONTHS} ay önerilir; daha kısa geçmişte basit yöntemler kullanılır.",
            )
        )

    has_cost_source = "product_costs" in loaded or (
        "products" in loaded and "standard_cost_usd" in loaded["products"].columns
    )
    if not has_cost_source:
        report.issues.append(
            ValidationIssue(
                "warning",
                "product_costs",
                "Maliyet verisi yok (product_costs tablosu veya products.standard_cost_usd). Kârlılık "
                "analizlerinde SMM 0 kabul edilir.",
            )
        )
    else:
        for name, frame in loaded.items():
            store.preload(name, frame)
        costed = sales_with_costs(store, include_logistics=False)
        missing = costed[costed["cost_source_missing"]]
        if not missing.empty:
            report.issues.append(
                ValidationIssue(
                    "warning",
                    "product_costs",
                    f"{len(missing)} satış satırı ({missing['product_id'].nunique()} ürün) için birim maliyet "
                    "bulunamadı; bu satırların SMM'si 0 kabul edilir ve marjlar olduğundan yüksek görünür.",
                    count=len(missing),
                    examples=_examples(missing["product_id"]),
                )
            )

    if "currency" in sales.columns:
        currencies = set(sales["currency"].dropna().astype(str).str.upper()) - {"USD"}
        if currencies and "net_amount" not in sales.columns:
            report.issues.append(
                ValidationIssue(
                    "info",
                    "sales",
                    "Satışlarda döviz faturalar var ancak 'net_amount' (fatura para birimi tutarı) sütunu yok; "
                    "kur etkisi analizi yapılamaz.",
                )
            )
        if currencies and "fx_rates" in loaded:
            rated = set(loaded["fx_rates"]["currency"].dropna().astype(str).str.upper())
            unrated = sorted(currencies - rated)
            if unrated:
                report.issues.append(
                    ValidationIssue(
                        "warning",
                        "fx_rates",
                        f"Satışlarda kullanılan {len(unrated)} para biriminin kuru fx_rates tablosunda yok.",
                        count=len(unrated),
                        examples=unrated[:EXAMPLE_LIMIT],
                    )
                )


# ---------------------------------------------------------------------------
# Giriş noktası
# ---------------------------------------------------------------------------


def validate_data(data_dir: str | Path, *, today: date | None = None) -> ValidationReport:
    """Veri dizinindeki tüm tabloları denetler ve bir ``ValidationReport`` döndürür."""
    current_day = pd.Timestamp(today or date.today())
    store = DataStore(Path(data_dir).expanduser())
    report = ValidationReport(data_dir=str(store.data_dir), tables=[], issues=[])
    loaded: dict[str, pd.DataFrame] = {}

    if not store.data_dir.is_dir():
        report.issues.append(ValidationIssue("error", None, f"Veri dizini bulunamadı: {store.data_dir}"))

    missing_optional: list[str] = []
    for name, spec in TABLES.items():
        path = store.path_for(name)
        if path is None:
            report.tables.append(TableCheck(name, spec.description, "missing"))
            if name == "sales":
                report.issues.append(
                    ValidationIssue("error", name, "Ana satış tablosu (sales) bulunamadı; analizler çalışamaz.")
                )
            else:
                missing_optional.append(name)
            continue

        try:
            raw = store.read_raw(name)
            frame = normalize_table(raw, spec, source=path)
        except (DataSchemaError, TableFormatError) as exc:
            report.tables.append(TableCheck(name, spec.description, "invalid", str(path)))
            report.issues.append(ValidationIssue("error", name, str(exc)))
            continue
        except Exception as exc:  # noqa: BLE001 - bozuk dosya diğer tabloların denetimini durdurmamalı
            report.tables.append(TableCheck(name, spec.description, "invalid", str(path)))
            report.issues.append(ValidationIssue("error", name, f"Dosya okunamadı: {type(exc).__name__}: {exc}"))
            continue

        loaded[name] = frame
        report.tables.append(TableCheck(name, spec.description, "ok", str(path), len(frame), len(frame.columns)))
        if frame.empty:
            report.issues.append(
                ValidationIssue("error" if name == "sales" else "warning", name, "Tablo boş (hiç satır yok).")
            )
            continue
        report.issues += _column_checks(spec, raw, frame)
        report.issues += _key_checks(spec, frame)
        report.issues += _label_checks(spec, frame)
        report.issues += _value_checks(name, frame, current_day)

    if missing_optional and store.data_dir.is_dir():
        report.issues.append(
            ValidationIssue(
                "info",
                None,
                "Bulunmayan isteğe bağlı tablolar: " + ", ".join(missing_optional) + ". Bu tablolara dayanan MCP "
                "araçları 'veri yok' yanıtı döner; ajanlar bunu raporlarında veri eksikliği olarak belirtir.",
                count=len(missing_optional),
            )
        )

    report.issues += _reference_checks(loaded)
    if "sales" in loaded and not loaded["sales"].empty:
        _sales_checks(report, store, loaded)

    report.issues.sort(key=lambda issue: (SEVERITY_ORDER[issue.severity], issue.table or ""))
    return report
