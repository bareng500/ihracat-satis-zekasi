"""Zaman serilerinde dönem tamlığı.

ERP çıktısı çoğunlukla ay ortasında alınır. O ayın yarım cirosu tam bir dönem sayılırsa tahmin modelleri satışların
çöktüğünü öğrenir, anomali tespiti var olmayan bir düşüş bildirir. Bu modül serinin hangi dönemlerinin
karşılaştırılabilir olduğunu tüm satışların tarihlerine bakarak belirler; böylece tek bir ülke veya ürün için
kurulan seriler de aynı dönemde biter ve satışı kesilmiş bir grubun son ayları 0 olarak görünür.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from export_intel.data.parsing import parse_date

#: Son fatura ile dönem sonu arasında, dönemin yine de tamamlanmış sayılacağı asgari gün sayısı (hafta sonu, tatil).
MIN_GAP_DAYS = 5


@dataclass(frozen=True)
class PeriodWindow:
    """Karşılaştırılabilir (tam) dönemlerin aralığı. ``first`` None ise başlangıç sınırı yoktur."""

    first: pd.Period | None
    last: pd.Period
    #: Verisi eksik olduğu için dışarıda bırakılan son dönem.
    partial: pd.Period | None = None
    notes: list[str] = field(default_factory=list)

    def select(self, periods: pd.Series | pd.PeriodIndex) -> pd.Series:
        """Aralığa giren dönemlerin maskesi."""
        mask = periods <= self.last
        return mask if self.first is None else mask & (periods >= self.first)


def past_dates(dates: pd.Series) -> pd.Series:
    """Bugüne kadarki tarihler. Yanlış yazılmış ileri tarihli tek bir fatura (ör. 2062) veri sonunu ve bütün
    dönemleri kaydırmasın diye yok sayılır; tablodaki her tarih gelecekteyse olduğu gibi döner."""
    dates = dates.dropna()
    past = dates[dates < pd.Timestamp.today().normalize() + pd.Timedelta(days=1)]
    return past if len(past) else dates


def _usual_gap_days(dates: pd.Series) -> float:
    """Ardışık fatura günleri arasındaki olağan boşluk (90. yüzdelik): seyrek satış yapan şirketlerde büyür."""
    days = dates.dt.normalize().drop_duplicates().sort_values()
    gaps = days.diff().dt.days.dropna()
    return float(gaps.quantile(0.9)) if len(gaps) else 0.0


def complete_periods(
    dates: pd.Series, code: str, start_date: str | None = None, end_date: str | None = None
) -> PeriodWindow:
    """Seçilen aralıktaki tam dönemleri bulur.

    ``dates`` filtrelenmemiş satış tarihleridir. Son dönem, analiz dönem bitmeden kesiliyorsa ya da veri dönem
    sonundan olağandan uzun bir süre önce bitiyorsa eksik sayılır ve dışarıda bırakılır. Verinin ilk dönemi de veri
    dönem ortasında başlıyorsa aynı şekilde dışarıda kalır.
    """
    dates = past_dates(dates)
    if dates.empty:
        raise ValueError("Satış tablosunda geçerli fatura tarihi yok.")
    data_start, data_end = dates.min().normalize(), dates.max().normalize()
    allowed_gap = max(MIN_GAP_DAYS, _usual_gap_days(dates))
    requested_end = parse_date(end_date, end=True) if end_date else None
    end = min(data_end, requested_end) if requested_end is not None else data_end

    last = end.to_period(code)
    period_end = last.end_time.normalize()
    if requested_end is not None and requested_end < period_end:
        complete = False
    else:
        complete = (period_end - data_end).days <= allowed_gap

    notes: list[str] = []
    partial = None
    if not complete:
        partial, last = last, last - 1
        notes.append(f"Son dönem ({partial}) tamamlanmadığı için hesaba katılmadı (veri sonu: {end.date().isoformat()}).")

    first = None
    if start_date:
        start = parse_date(start_date)
        first = start.to_period(code)
        if start.normalize() > first.start_time and dates.min() < start:
            notes.append(f"İlk dönem ({first}) ortasından başladığı için hesaba katılmadı.")
            first += 1
    opening = data_start.to_period(code)
    starts_late = (data_start - opening.start_time).days > allowed_gap
    if starts_late and opening < last and (first is None or first <= opening):
        notes.append(f"Veri {data_start.date().isoformat()} tarihinde başladığı için ilk dönem ({opening}) hesaba katılmadı.")
        first = opening + 1
    return PeriodWindow(first, last, partial, notes)
