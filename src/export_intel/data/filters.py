"""Veri çerçeveleri için ortak filtreleme yardımcıları."""

from __future__ import annotations

import difflib
import unicodedata
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import pandas as pd

from export_intel.data.parsing import parse_date

#: Eşleşmeyen filtre değerinin notunda gösterilecek en fazla seçenek sayısı.
MAX_SUGGESTIONS = 25

_DOTTED = str.maketrans({"İ": "i", "I": "i", "ı": "i", "\u0307": None})
_filter_notes: ContextVar[list[str] | None] = ContextVar("export_intel_filter_notes", default=None)


def as_list(values: Iterable[str] | str | None) -> list[str]:
    """Liste ya da virgülle ayrılmış metni temiz bir metin listesine çevirir."""
    if values is None:
        return []
    if isinstance(values, str):
        return [item.strip() for item in values.split(",") if item.strip()]
    return [str(item).strip() for item in values if str(item).strip()]


# ---------------------------------------------------------------------------
# Metin eşleştirme
# ---------------------------------------------------------------------------


def match_key(value: Any) -> str:
    """Karşılaştırma anahtarı: büyük/küçük harf, Türkçe i/ı ve fazladan boşluk farkları yok sayılır.

    ``str.casefold`` tek başına yetmez: ``İtalya`` ile ``italya`` / ``ITALYA``, ``Işık`` ile ``IŞIK`` eşleşmez.
    """
    text = unicodedata.normalize("NFC", str(value)).translate(_DOTTED)
    return " ".join(text.casefold().split())


def match_keys(values: pd.Series) -> pd.Series:
    """Sütunun karşılaştırma anahtarları (boş hücreler boş metin olur)."""
    filled = values.notna()
    keys = {value: match_key(value) for value in pd.unique(values[filled])}
    return values.map(keys).astype(object).where(filled, "")


def common_spellings(values: pd.Series) -> dict[str, Any]:
    """Karşılaştırma anahtarı → sütunda en çok kullanılan yazım (`Almanya` / `ALMANYA` → `Almanya`)."""
    spellings: dict[str, Any] = {}
    for value in values.dropna().value_counts().index:
        spellings.setdefault(match_key(value), value)
    return spellings


def unify_spellings(values: pd.Series, spellings: dict[str, Any]) -> pd.Series:
    """Değerleri ``common_spellings`` sonucundaki yazımla değiştirir; bilinmeyen ve boş değerler aynı kalır."""
    replacements = {value: spellings.get(match_key(value), value) for value in pd.unique(values.dropna())}
    return values.map(replacements).astype(object)


@contextmanager
def collect_filter_notes() -> Iterator[list[str]]:
    """Blok içinde uygulanan filtrelerde veriyle eşleşmeyen değerlerin notlarını toplar.

    Araç yanıtı aksi halde yalnızca boş (ya da eksik) sonuç döner; model ``Germany`` yazdığında verideki adın
    ``Almanya`` olduğunu anlayamaz ve "bu ülkede satış yok" sonucuna varabilir.
    """
    notes: list[str] = []
    token = _filter_notes.set(notes)
    try:
        yield notes
    finally:
        _filter_notes.reset(token)


def current_filter_notes() -> list[str]:
    return list(_filter_notes.get() or [])


def note_unmatched(column: str, unmatched: list[str], available: Iterable[Any]) -> None:
    """Veride bulunmayan filtre değerlerini, varsa benzer veya geçerli değerlerle birlikte not eder."""
    notes = _filter_notes.get()
    if notes is None or not unmatched:
        return
    options = {match_key(value): str(value) for value in available if not pd.isna(value) and str(value).strip()}
    if len(options) <= MAX_SUGGESTIONS:
        listed, label = sorted(options.values()), "Verideki değerler"
    else:
        close = [key for value in unmatched for key in difflib.get_close_matches(match_key(value), options, n=5)]
        listed, label = [options[key] for key in dict.fromkeys(close)], "Benzer değerler"
    message = f"'{column}' filtresindeki şu değerler seçilen verilerde yok: {', '.join(unmatched)}."
    if listed:
        message += f" {label}: {', '.join(listed)}."
    if message not in notes:
        notes.append(message)


# ---------------------------------------------------------------------------
# Filtreler
# ---------------------------------------------------------------------------


def _require_column(frame: pd.DataFrame, column: str) -> None:
    """Filtre istenen sütun yoksa hata verir: filtreyi yok saymak, tüm veriyi istenen ülkenin sonucu gibi gösterirdi."""
    if column not in frame.columns:
        raise ValueError(f"'{column}' filtresi uygulanamıyor: bu veride '{column}' sütunu yok. Filtre olmadan deneyin.")


def filter_dates(
    frame: pd.DataFrame, column: str, start: str | None = None, end: str | None = None
) -> pd.DataFrame:
    """``start`` ≤ tarih ≤ ``end`` (bitiş günü dahil) filtresi uygular."""
    if start or end:
        _require_column(frame, column)
    if start:
        frame = frame[frame[column] >= parse_date(start)]
    if end:
        frame = frame[frame[column] < parse_date(end, end=True).normalize() + pd.Timedelta(days=1)]
    return frame


def _value_mask(frame: pd.DataFrame, column: str, values: Iterable[str] | str | None) -> pd.Series | None:
    """İstenen değerlere uyan satırlar; uygulanacak filtre yoksa None. Eşleşmeyen değerler not edilir."""
    wanted = {match_key(item): item for item in as_list(values)}
    if not wanted:
        return None
    _require_column(frame, column)
    keys = match_keys(frame[column])
    # Tablo önceki bir filtreyle zaten boşaldıysa değerin veride olup olmadığı bilinemez.
    if len(frame):
        known = set(keys.unique())
        note_unmatched(column, [item for key, item in wanted.items() if key not in known], frame[column].unique())
    return keys.isin(list(wanted))


def filter_values(frame: pd.DataFrame, column: str, values: Iterable[str] | str | None) -> pd.DataFrame:
    """Büyük/küçük harf ve Türkçe i/ı duyarsız üyelik filtresi."""
    mask = _value_mask(frame, column, values)
    return frame if mask is None else frame[mask]


def apply_sales_filters(
    frame: pd.DataFrame,
    start_date: str | None = None,
    end_date: str | None = None,
    countries: Iterable[str] | str | None = None,
    product_categories: Iterable[str] | str | None = None,
    product_ids: Iterable[str] | str | None = None,
    customer_ids: Iterable[str] | str | None = None,
    date_column: str = "invoice_date",
) -> pd.DataFrame:
    """Satış filtreleri. Her değer filtresi tablonun tamamına göre değerlendirilir; böylece "veride yok" notu,
    değerin yalnızca seçilen tarihte veya ülkede satışı olmadığı durumda yazılmaz."""
    selected = pd.Series(True, index=frame.index)
    for column, values in (
        ("country", countries),
        ("product_category", product_categories),
        ("product_id", product_ids),
        ("customer_id", customer_ids),
    ):
        mask = _value_mask(frame, column, values)
        if mask is not None:
            selected &= mask
    return filter_dates(frame[selected], date_column, start_date, end_date)
