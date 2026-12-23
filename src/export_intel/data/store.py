"""Şirket veri tablolarını dosyalardan okuyan ve önbellekleyen veri deposu."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np
import pandas as pd

from export_intel.data.parsing import (
    TableFormatError,
    months_come_first,
    parse_numbers,
    read_csv,
    to_datetimes,
    to_period_strings,
)
from export_intel.data.schema import TABLES, TableSpec
from export_intel.privacy import PrivacyPolicy

logger = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = (".parquet", ".csv", ".xlsx")


class DataNotAvailableError(LookupError):
    """İstenen tablo veri dizininde bulunamadığında fırlatılır."""


class DataSchemaError(ValueError):
    """Tabloda zorunlu sütunlar eksik olduğunda fırlatılır."""


#: Ondalık ayırıcısı varsayılan sütunların ``DataFrame.attrs`` içindeki anahtarı: sütun → (değer sayısı, ayırıcı).
ASSUMED_DECIMALS_ATTR = "assumed_decimals"


def _id_text(values: pd.Series) -> pd.Series:
    """Kimlik sütununu metne çevirir; ondalıklı saklanmış tam sayılar (``1001.0``) ``1001`` olarak yazılır."""
    if pd.api.types.is_float_dtype(values) and (values.dropna() % 1 == 0).all():
        values = values.astype("Int64")
    return values.astype("string").str.strip().astype(object)


def normalize_table(frame: pd.DataFrame, spec: TableSpec, *, source: Path | None = None) -> pd.DataFrame:
    """Zorunlu sütunları denetler; tarih, dönem, kimlik ve sayı sütunlarını standart türlere çevirir.

    Okunamayan tarih ve sayılar boş değere (NaT/NaN) dönüşür. Girdi çerçevesi değiştirilmez. Yazım kuralları için
    ``export_intel.data.parsing`` modülüne bakın.
    """
    missing = [column for column in spec.required_columns if column not in frame.columns]
    if missing:
        location = f" ({source})" if source else ""
        raise DataSchemaError(f"'{spec.name}' tablosunda zorunlu sütunlar eksik: {', '.join(missing)}{location}")

    frame = frame.copy(deep=False)
    month_first = months_come_first(frame, spec.date_columns)
    for column in spec.date_columns:
        if column in frame.columns:
            frame[column] = to_datetimes(frame[column], month_first=month_first)
    for column in spec.period_columns:
        if column in frame.columns:
            frame[column] = to_period_strings(frame[column])
    for column in spec.id_columns:
        if column in frame.columns:
            frame[column] = _id_text(frame[column])
    numeric = [column for column in spec.numeric_columns if column in frame.columns]
    assumed: dict[str, tuple[int, str]] = {}
    for column, parsed in parse_numbers(frame, numeric).items():
        frame[column] = parsed.values
        if count := int(parsed.unclear.sum()):
            assumed[column] = (count, parsed.decimal)
    frame.attrs[ASSUMED_DECIMALS_ATTR] = assumed
    return frame


class DataStore:
    """Veri dizinindeki tabloları tembel yükleyen ve bellekte tutan depo.

    ``privacy`` verilirse tablolar yüklenirken gizlilik kuralları (kişisel verilerin maskelenmesi ve takma adlar)
    uygulanır; MCP sunucuları bu sayede Claude'a yalnızca maskelenmiş veriyi gönderir. ``read_raw`` ve veri
    doğrulaması ham veriyle çalışır.
    """

    def __init__(self, data_dir: Path, privacy: PrivacyPolicy | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.privacy = privacy or PrivacyPolicy()
        self._cache: dict[str, pd.DataFrame] = {}
        self._enriched_sales: pd.DataFrame | None = None
        self._reading_notes: dict[str, list[str]] = {}
        # MCP SDK 2.x senkron araçları iş parçacıklarında eşzamanlı çalıştırır; ilk yükleme tek seferde yapılır.
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ dosyalar

    def path_for(self, name: str) -> Path | None:
        spec = self._spec(name)
        for extension in SUPPORTED_EXTENSIONS:
            candidate = self.data_dir / f"{spec.file_stem}{extension}"
            if candidate.exists():
                return candidate
        return None

    def has(self, name: str) -> bool:
        return name in self._cache or self.path_for(name) is not None

    def available_tables(self) -> dict[str, str | None]:
        """Tablo adı → dosya adı (dosya yoksa None). Yerel klasör yolu bilerek verilmez: yanıt Claude'a gider."""
        return {name: (path.name if (path := self.path_for(name)) else None) for name in TABLES}

    # ------------------------------------------------------------------ okuma

    def table(self, name: str) -> pd.DataFrame:
        """Tabloyu döndürür. Dönen çerçeve üzerinde yeni sütun eklemek önbelleği etkilemez."""
        with self._lock:
            if name not in self._cache:
                self._cache[name] = self._load(name)
            frame = self._cache[name]
        return frame.copy(deep=False)

    def preload(self, name: str, frame: pd.DataFrame) -> None:
        """Önceden okunup normalleştirilmiş bir tabloyu önbelleğe koyar (dosya yeniden okunmaz)."""
        self._spec(name)
        with self._lock:
            self._cache[name] = frame
            self._enriched_sales = None

    def sales(self) -> pd.DataFrame:
        """Ürün ve müşteri nitelikleriyle zenginleştirilmiş satış tablosu."""
        with self._lock:
            if self._enriched_sales is None:
                self._enriched_sales = self._build_enriched_sales()
            frame = self._enriched_sales
        return frame.copy(deep=False)

    def reading_notes(self) -> list[str]:
        """Şimdiye kadar okunan tablolarda varsayımla yorumlanan sayıların uyarıları."""
        with self._lock:
            return [note for name in sorted(self._reading_notes) for note in self._reading_notes[name]]

    def _spec(self, name: str) -> TableSpec:
        try:
            return TABLES[name]
        except KeyError as exc:
            raise KeyError(f"Bilinmeyen tablo: {name}. Tanımlı tablolar: {', '.join(TABLES)}") from exc

    def read_raw(self, name: str) -> pd.DataFrame:
        """Tabloyu dosyadan tür dönüşümü yapmadan okur (yalnızca sütun adları temizlenir).

        Veri doğrulaması, dönüşüm sırasında okunamayan (boşa düşen) değerleri bulmak için kullanır.
        """
        spec = self._spec(name)
        path = self.path_for(name)
        if path is None:
            raise DataNotAvailableError(
                f"'{name}' tablosu veri dizininde bulunamadı. Beklenen dosya: {spec.file_stem}(.parquet|.csv|.xlsx)"
            )

        logger.info("Tablo yükleniyor: %s (%s)", name, path)
        # Kimlik/kod sütunları CSV ve Excel'den metin olarak okunur. Sayı olarak okunursa GTİP kodundaki
        # baştaki sıfır kaybolur ("080222" → "80222", "08" öneki "8" olup 84xx kodlarıyla da eşleşir) ve
        # boş hücre içeren sütunda kodlar ondalıklı olur ("1001" → "1001.0"), tablolar arası eşleşme bozulur.
        # CSV'de tarih ve sayılar da metin okunur; yazımlarını pandas'ın tahmini değil normalize_table yorumlar.
        if path.suffix == ".parquet":
            frame = pd.read_parquet(path)
        elif path.suffix == ".csv":
            typed = {*spec.id_columns, *spec.date_columns, *spec.period_columns, *spec.numeric_columns}
            frame = read_csv(path, known_columns=spec.schema_columns, text_columns=typed)
        else:
            with pd.ExcelFile(path) as workbook:
                header = pd.read_excel(workbook, nrows=0).columns
                id_dtypes = {column: str for column in header if str(column).strip() in spec.id_columns}
                frame = pd.read_excel(workbook, dtype=id_dtypes or None)

        frame.columns = [str(column).strip() for column in frame.columns]
        repeated = sorted({column for column in frame.columns[frame.columns.duplicated()] if column in spec.schema_columns})
        if repeated:
            raise TableFormatError(f"'{name}' tablosunda aynı sütun birden fazla kez var: {', '.join(repeated)}")
        return frame

    def _load(self, name: str) -> pd.DataFrame:
        spec = self._spec(name)
        frame = normalize_table(self.read_raw(name), spec)
        self._reading_notes[name] = [
            f"{name}.{column}: {count} değerin binlik mi ondalık mı yazıldığı belirsiz; ondalık ayırıcı '{decimal}' "
            "varsayıldı. Rakamları kullanmadan önce `export-intel validate-data` çıktısını inceleyin."
            for column, (count, decimal) in frame.attrs.pop(ASSUMED_DECIMALS_ATTR, {}).items()
        ]
        if self.privacy.active:
            frame = self.privacy.apply(frame, protected=spec.schema_columns)
        return frame

    def _build_enriched_sales(self) -> pd.DataFrame:
        sales = self.table("sales")

        if self.has("products"):
            products = self.table("products")
            product_columns = [
                column
                for column in (
                    "product_id",
                    "product_name",
                    "product_category",
                    "hs_code",
                    "unit_weight_kg",
                    "list_price_usd",
                    "standard_cost_usd",
                )
                if column in products.columns
            ]
            sales = sales.merge(
                products[product_columns].drop_duplicates("product_id"),
                on="product_id",
                how="left",
                suffixes=("", "_product"),
            )

        if self.has("customers"):
            customers = self.table("customers")
            customer_columns = [
                column
                for column in ("customer_id", "customer_name", "segment", "customer_type")
                if column in customers.columns
            ]
            sales = sales.merge(
                customers[customer_columns].drop_duplicates("customer_id"),
                on="customer_id",
                how="left",
                suffixes=("", "_customer"),
            )

        if "unit_price_usd" not in sales.columns:
            quantity = sales["quantity"].replace(0, np.nan)
            sales["unit_price_usd"] = sales["net_amount_usd"] / quantity
        if "product_category" not in sales.columns:
            sales["product_category"] = "Belirtilmemiş"
        return sales


_STORE: DataStore | None = None


def configure_store(data_dir: str | Path, privacy: PrivacyPolicy | None = None) -> DataStore:
    """Süreç genelinde kullanılacak veri deposunu ayarlar (MCP sunucuları başlarken çağırır)."""
    global _STORE
    _STORE = DataStore(Path(data_dir), privacy=privacy)
    return _STORE


def get_store() -> DataStore:
    global _STORE
    if _STORE is None:
        _STORE = DataStore(Path("data"))
    return _STORE
