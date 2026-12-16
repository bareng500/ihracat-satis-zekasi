"""Veri çerçeveleri için ortak filtreleme yardımcıları."""

from __future__ import annotations

from collections.abc import Iterable

import pandas as pd


def as_list(values: Iterable[str] | str | None) -> list[str]:
    """Liste ya da virgülle ayrılmış metni temiz bir metin listesine çevirir."""
    if values is None:
        return []
    if isinstance(values, str):
        return [item.strip() for item in values.split(",") if item.strip()]
    return [str(item).strip() for item in values if str(item).strip()]


def filter_dates(
    frame: pd.DataFrame, column: str, start: str | None = None, end: str | None = None
) -> pd.DataFrame:
    """``start`` ≤ tarih ≤ ``end`` (bitiş günü dahil) filtresi uygular."""
    if column not in frame.columns:
        return frame
    if start:
        frame = frame[frame[column] >= pd.Timestamp(start)]
    if end:
        frame = frame[frame[column] < pd.Timestamp(end) + pd.Timedelta(days=1)]
    return frame


def filter_values(frame: pd.DataFrame, column: str, values: Iterable[str] | str | None) -> pd.DataFrame:
    """Büyük/küçük harf duyarsız üyelik filtresi."""
    wanted = {item.casefold() for item in as_list(values)}
    if not wanted or column not in frame.columns:
        return frame
    return frame[frame[column].astype(str).str.casefold().isin(wanted)]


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
    frame = filter_dates(frame, date_column, start_date, end_date)
    frame = filter_values(frame, "country", countries)
    frame = filter_values(frame, "product_category", product_categories)
    frame = filter_values(frame, "product_id", product_ids)
    frame = filter_values(frame, "customer_id", customer_ids)
    return frame
