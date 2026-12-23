"""Şirket veri tablolarını dosyalardan okuyan ve önbellekleyen veri deposu."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np
import pandas as pd

from export_intel.data.schema import TABLES, TableSpec
from export_intel.privacy import PrivacyPolicy

logger = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = (".parquet", ".csv", ".xlsx")


class DataNotAvailableError(LookupError):
    """İstenen tablo veri dizininde bulunamadığında fırlatılır."""


class DataSchemaError(ValueError):
    """Tabloda zorunlu sütunlar eksik olduğunda fırlatılır."""


def to_datetimes(values: pd.Series) -> pd.Series:
    """Tarih sütununu ``datetime64`` türüne çevirir; okunamayan değerler NaT olur.

    pandas biçimi ilk satırdan çıkardığı için ``2026-01-31`` ile ``2026-01-31 18:00`` gibi aynı sütunda karışık
    yazılmış değerlerin bir kısmı sessizce boş kalabiliyordu. Önce tüm ISO 8601 yazımları (saatli/saatsiz) okunur,
    kalan değerler pandas'ın biçim çıkarımıyla ikinci kez denenir.
    """
    if pd.api.types.is_datetime64_any_dtype(values):
        return values
    parsed = pd.to_datetime(values, errors="coerce", format="ISO8601")
    retry = parsed.isna() & values.notna()
    if retry.any():
        fallback = pd.to_datetime(values.where(retry), errors="coerce")
        parsed = parsed.fillna(fallback)
    return parsed


def to_period_strings(values: pd.Series) -> pd.Series:
    """Dönem değerlerini ``YYYY-AA`` metnine çevirir; okunamayan değerler boş (NaN) olur.

    ``2026-01``, ``2026-01-01`` ve Excel tarih hücreleri aynı sütunda karışık olarak bulunabilir.
    """
    parsed = pd.to_datetime(values.astype(str).str.strip(), errors="coerce", format="mixed")
    return parsed.dt.to_period("M").astype(str).where(parsed.notna(), np.nan)


def normalize_table(frame: pd.DataFrame, spec: TableSpec, *, source: Path | None = None) -> pd.DataFrame:
    """Zorunlu sütunları denetler; tarih, dönem, kimlik ve sayı sütunlarını standart türlere çevirir.

    Okunamayan tarih ve sayılar boş değere (NaT/NaN) dönüşür. Girdi çerçevesi değiştirilmez.
    """
    missing = [column for column in spec.required_columns if column not in frame.columns]
    if missing:
        location = f" ({source})" if source else ""
        raise DataSchemaError(f"'{spec.name}' tablosunda zorunlu sütunlar eksik: {', '.join(missing)}{location}")

    frame = frame.copy(deep=False)
    for column in spec.date_columns:
        if column in frame.columns:
            frame[column] = to_datetimes(frame[column])
    for column in spec.period_columns:
        if column in frame.columns:
            frame[column] = to_period_strings(frame[column])
    for column in spec.id_columns:
        if column in frame.columns:
            frame[column] = frame[column].astype("string").str.strip().astype(object)
    for column in spec.numeric_columns:
        if column in frame.columns:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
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
        return {name: (str(path) if (path := self.path_for(name)) else None) for name in TABLES}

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
                f"'{name}' tablosu bulunamadı. Beklenen dosya: "
                f"{self.data_dir / spec.file_stem}(.parquet|.csv|.xlsx)"
            )

        logger.info("Tablo yükleniyor: %s (%s)", name, path)
        # Kimlik/kod sütunları CSV ve Excel'den metin olarak okunur. Sayı olarak okunursa GTİP kodundaki
        # baştaki sıfır kaybolur ("080222" → "80222", "08" öneki "8" olup 84xx kodlarıyla da eşleşir) ve
        # boş hücre içeren sütunda kodlar ondalıklı olur ("1001" → "1001.0"), tablolar arası eşleşme bozulur.
        id_dtypes = {column: str for column in spec.id_columns} or None
        if path.suffix == ".parquet":
            frame = pd.read_parquet(path)
        elif path.suffix == ".csv":
            frame = pd.read_csv(path, encoding="utf-8-sig", low_memory=False, dtype=id_dtypes)
        else:
            frame = pd.read_excel(path, dtype=id_dtypes)

        frame.columns = [str(column).strip() for column in frame.columns]
        return frame

    def _load(self, name: str) -> pd.DataFrame:
        spec = self._spec(name)
        frame = normalize_table(self.read_raw(name), spec, source=self.path_for(name))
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
