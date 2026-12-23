"""Dosyalardaki tarih, dönem ve sayı yazımlarının okunması.

ERP ve Excel dışa aktarımları aynı değeri farklı yazar: ``05.03.2026`` ile ``2026-03-05``, ``1.234,56`` ile
``1234.56``. Yanlış yorumlanan bir değer hata vermez, yalnızca analizi bozar (5 Mart yerine 3 Mayıs, 1.234 adet
yerine 1,234 adet). Bu modülün kuralları bu yüzden tahmine değil, dosyadaki kanıta dayanır:

- **Tarih:** ISO 8601 her zaman geçerlidir. Yılı sonda olan yazımlar gün önce okunur (``05.03.2026`` → 5 Mart).
  ``/`` veya ``-`` ile ayrılmış bir sütunda ikinci sayı 12'yi aşıyor, birinci hiç aşmıyorsa (``03/25/2026``) sütunun
  tamamı ay önce okunur; aynı dosyada kendi kanıtı olmayan tarih sütunları da bu sırayı izler. Tanınmayan yazımlar
  boş kalır.
- **Sayı:** Ondalık ayırıcı önce sütundaki, sonra dosyadaki tartışmasız değerlerden (``10,5``, ``1.234,56``)
  çıkarılır. Kanıt yoksa, zayıfsa veya çelişiyorsa ``1.234`` gibi değerler en olası yazımla okunur ve
  ``unclear`` olarak işaretlenir; veri doğrulaması, gösterge panosu ve ajan çalıştırmaları bunu uyarı olarak
  gösterir.
- **CSV:** Ayırıcı (``,`` ``;`` sekme ``|``) başlık satırından, karakter kodlaması (UTF-8, UTF-16, Windows-1254)
  dosya içeriğinden bulunur.
"""

from __future__ import annotations

import codecs
import csv
import re
import warnings
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from numbers import Number
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

#: Okunan CSV'nin varsayılan ondalık ayırıcısının ``DataFrame.attrs`` içindeki anahtarı.
DEFAULT_DECIMAL_ATTR = "default_decimal"


class TableFormatError(ValueError):
    """Dosyanın satır/sütun yapısı güvenle okunamadığında fırlatılır."""


def _text(values: pd.Series) -> pd.Series:
    """Hücreleri kırpılmış metne çevirir; boş hücreler NaN olur (``object`` türünde)."""
    text = values.astype("string").str.strip()
    filled = (text.notna() & (text != "")).fillna(False).astype(bool)
    return text.astype(object).where(filled, np.nan)


def _matches(text: pd.Series, pattern: str) -> pd.Series:
    return text.str.fullmatch(pattern, na=False).astype(bool)


# ---------------------------------------------------------------------------
# Tarih ve dönem
# ---------------------------------------------------------------------------

_TIME = r"(?:[ T]+(?P<hour>\d{1,2}):(?P<minute>\d{2})(?::(?P<second>\d{2})(?:[.,]\d+)?)?(?P<ampm>\s*[AaPp]\.?[Mm]\.?)?)?"
_YEAR_LAST = r"^(?P<first>\d{1,2})(?P<separator>[./-])(?P<second_part>\d{1,2})[./-](?P<year>\d{4})" + _TIME + "$"
_YEAR_FIRST = r"^(?P<year>\d{4})(?P<separator>[./-])(?P<second_part>\d{1,2})[./-](?P<first>\d{1,2})" + _TIME + "$"
_NAMED_DAY_FIRST = r"^(?P<day>\d{1,2})[ .\-/]+(?P<name>[^\W\d_]{3,})\.?,?[ .\-/]+(?P<year>\d{4})$"
_NAMED_MONTH_FIRST = r"^(?P<name>[^\W\d_]{3,})\.?[ .\-/]+(?P<day>\d{1,2}),?[ .\-/]+(?P<year>\d{4})$"
_NAMED_PERIOD = r"^(?P<name>[^\W\d_]{3,})\.?[ .\-/]+(?P<year>\d{4})$"
_TIMEZONE = r"^(.*\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)\s*(?:Z|[+-]\d{2}(?::?\d{2})?)$"

#: Türkçe ve İngilizce ay adlarının ilk üç harfi → ay numarası.
_MONTHS = {
    "oca": 1, "şub": 2, "mar": 3, "nis": 4, "may": 5, "haz": 6,
    "tem": 7, "ağu": 8, "eyl": 9, "eki": 10, "kas": 11, "ara": 12,
    "jan": 1, "feb": 2, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    "sub": 2, "agu": 8,  # Türkçe karaktersiz yazım
}


def _month_numbers(names: pd.Series) -> pd.Series:
    lowered = names.str.replace("İ", "i", regex=False).str.lower().str.slice(0, 3)
    return lowered.map(_MONTHS)


def _pad(values: pd.Series) -> pd.Series:
    """Sayıları iki haneli metne çevirir (``5`` → ``05``); boşlar NaN kalır."""
    return values.map(lambda value: f"{int(value):02d}" if pd.notna(value) else np.nan).astype(object)


def _digits(values: pd.Series) -> pd.Series:
    """Sayı olarak saklanan ``20260131`` / ``202601`` değerlerini metne çevirir; kesirli değerler boş kalır."""
    whole = values.where(values % 1 == 0)
    return _text(whole.astype("Int64"))


def _is_number(values: pd.Series) -> bool:
    return bool(pd.api.types.is_numeric_dtype(values) and not pd.api.types.is_bool_dtype(values))


def _month_first_evidence(parts: pd.DataFrame) -> bool | None:
    """``/`` veya ``-`` ile yazılmış, yılı sonda olan tarihlerin sırası: True ay önce, False gün önce, None belirsiz."""
    flexible = parts["separator"].isin(["/", "-"])
    first = pd.to_numeric(parts["first"].where(flexible), errors="coerce")
    second = pd.to_numeric(parts["second_part"].where(flexible), errors="coerce")
    if (first > 12).any():
        return False
    return True if (second > 12).any() else None


def months_come_first(frame: pd.DataFrame, columns: Iterable[str]) -> bool:
    """Tablonun bir tarih sütunu ayın önce yazıldığını kanıtlıyor ve hiçbiri tersini göstermiyorsa True.

    Aynı dosyadaki tarihler aynı ayarla yazılır: kendi içinde kanıt bulunmayan sütun (ör. yalnızca ``04/05/2026``)
    diğer sütunların sırasıyla okunmalıdır.
    """
    evidence = set()
    for column in columns:
        if column not in frame.columns:
            continue
        values = frame[column]
        if _is_number(values) or pd.api.types.is_datetime64_any_dtype(values):
            continue
        parts = _text(values.drop_duplicates()).str.extract(_YEAR_LAST)
        evidence.add(_month_first_evidence(parts))
    return True in evidence and False not in evidence


def _iso_dates(text: pd.Series, month_first: bool) -> pd.Series:
    """Yılı başta/sonda olan ve ay adı içeren yazımları ISO 8601 metnine çevirir; diğerleri olduğu gibi kalır."""
    result = text.copy()

    year_last = text.str.extract(_YEAR_LAST)
    year_first = text.str.extract(_YEAR_FIRST)
    evidence = _month_first_evidence(year_last)
    swap = year_last["separator"].isin(["/", "-"]) & (month_first if evidence is None else evidence)
    for parts, day, month in (
        (
            year_last,
            year_last["second_part"].where(swap, year_last["first"]),
            year_last["first"].where(swap, year_last["second_part"]),
        ),
        (year_first, year_first["first"], year_first["second_part"]),
    ):
        matched = parts["year"].notna()
        if not matched.any():
            continue
        iso = parts["year"] + "-" + _pad(month) + "-" + _pad(day)
        # Öğleden önce/sonra yazılmış saatler atlanır: analizlerin tamamı gün düzeyindedir.
        timed = parts["hour"].notna() & parts["ampm"].isna()
        clock = "T" + _pad(parts["hour"]) + ":" + parts["minute"] + ":" + parts["second"].where(parts["second"].notna(), "00")
        result = result.where(~matched, iso.where(~timed, iso + clock))

    for pattern in (_NAMED_DAY_FIRST, _NAMED_MONTH_FIRST):
        parts = text.str.extract(pattern)
        month = _month_numbers(parts["name"])
        matched = month.notna()
        if matched.any():
            result = result.where(~matched, parts["year"] + "-" + _pad(month) + "-" + _pad(parts["day"].where(matched)))
    return result


def to_datetimes(values: pd.Series, *, month_first: bool = False) -> pd.Series:
    """Tarih sütununu saat dilimsiz ``datetime64`` türüne çevirir; okunamayan değerler ve yalın yıllar NaT olur.

    ``month_first``, sütunun kendisinde gün/ay sırasına ilişkin kanıt yoksa geçerlidir (``months_come_first``).

    Saat dilimi bilgisi yerel saat korunarak atılır (``2026-01-31T23:30+03:00`` → 31 Ocak): fatura günü değişmez.
    """
    if pd.api.types.is_datetime64_any_dtype(values):
        return values.dt.tz_localize(None) if values.dt.tz is not None else values
    text = _digits(values) if _is_number(values) else _text(values)
    if text.str.contains(":", regex=False, na=False).any():
        text = text.str.replace(_TIMEZONE, r"\1", regex=True)
    text = text.where(~_matches(text, r"\d{4}"), np.nan)
    return pd.to_datetime(_iso_dates(text, month_first), errors="coerce", format="ISO8601")


def parse_date(value: Any, *, end: bool = False) -> pd.Timestamp:
    """Araç parametresi veya komut satırı seçeneği olarak verilen tek bir tarihi okur.

    ``YYYY`` ve ``YYYY-AA`` de kabul edilir: başlangıçta ilk gün, ``end=True`` iken dönemin son günü anlaşılır.
    Okunamayan değerlerde ``ValueError`` fırlatılır.
    """
    text = str(value).strip()
    if match := re.fullmatch(r"(\d{4})(?:-(\d{1,2}))?", text):
        year, month = match.groups()
        if month is None or 1 <= int(month) <= 12:
            period = pd.Period(year=int(year), month=int(month), freq="M") if month else pd.Period(year=int(year), freq="Y")
            return (period.end_time if end else period.start_time).normalize()
    parsed = to_datetimes(pd.Series([value])).iloc[0]
    if pd.isna(parsed):
        raise ValueError(f"Geçersiz tarih: '{text}'. Beklenen biçim YYYY-AA-GG (ör. 2026-03-31).")
    return pd.Timestamp(parsed)


def date_order(values: pd.Series, *, month_first: bool = False) -> str | None:
    """Yılı sonda yazılmış tarihlerin okunduğu sıra (``GG.AA.YYYY`` / ``AA/GG/YYYY``); böyle bir yazım yoksa None."""
    if _is_number(values) or pd.api.types.is_datetime64_any_dtype(values):
        return None
    parts = _text(values).str.extract(_YEAR_LAST)
    if not parts["year"].notna().any():
        return None
    separator = str(parts["separator"].dropna().iloc[0])
    evidence = _month_first_evidence(parts)
    # Noktalı yazımda ay hiçbir zaman önce gelmez.
    swapped = separator in "/-" and (month_first if evidence is None else evidence)
    order = ("AA", "GG", "YYYY") if swapped else ("GG", "AA", "YYYY")
    return separator.join(order)


def to_period_strings(values: pd.Series) -> pd.Series:
    """Dönem değerlerini ``YYYY-AA`` metnine çevirir; okunamayan değerler boş (NaN) olur.

    ``2026-01``, ``01.2026``, ``202601``, ``Ocak 2026``, tam tarihler ve Excel tarih hücreleri aynı sütunda karışık
    olarak bulunabilir. Yalnızca yıl içeren değerler hangi ay olduğu belli olmadığı için boş kalır.
    """
    if pd.api.types.is_datetime64_any_dtype(values):
        parsed = to_datetimes(values)
    else:
        text = _digits(values) if _is_number(values) else _text(values)
        year_first = text.str.extract(r"^(?P<year>\d{4})(?:[-./ ](?P<month>\d{1,2})|(?P<compact>\d{2}))$")
        year_last = text.str.extract(r"^(?P<month>\d{1,2})[-./ ](?P<year>\d{4})$")
        named = text.str.extract(_NAMED_PERIOD)
        dates = text.where(~_matches(text, r"\d{4}"), np.nan)
        for year, month in (
            (year_first["year"], year_first["month"].where(year_first["month"].notna(), year_first["compact"])),
            (year_last["year"], year_last["month"]),
            (named["year"], _month_numbers(named["name"])),
        ):
            matched = year.notna() & month.notna()
            if matched.any():
                dates = dates.where(~matched, year + "-" + _pad(month.where(matched)) + "-01")
        parsed = to_datetimes(dates)
    return parsed.dt.to_period("M").astype(str).where(parsed.notna(), np.nan)


# ---------------------------------------------------------------------------
# Sayılar
# ---------------------------------------------------------------------------

_SIGN = r"[+-]?"
#: Binlik mi ondalık mı olduğu tek başına anlaşılamayan yazımlar (``1.234`` / ``1,234``).
_UNCLEAR_POINT = _SIGN + r"[1-9]\d{0,2}\.\d{3}"
_UNCLEAR_COMMA = _SIGN + r"[1-9]\d{0,2},\d{3}"
#: Ondalık ayırıcısı kesin olarak nokta / virgül olan yazımlar.
_POINT_DECIMAL = _SIGN + r"(?:\d*\.\d+|\d{1,3}(?:,\d{3})+\.\d+|\d{1,3}(?:,\d{3}){2,})"
_COMMA_DECIMAL = _SIGN + r"(?:\d*,\d+|\d{1,3}(?:\.\d{3})+,\d+|\d{1,3}(?:\.\d{3}){2,})"


@dataclass(frozen=True)
class ParsedNumbers:
    """Sayıya çevrilmiş sütun. ``unclear``: ayırıcısı kesin kanıt olmadan, varsayımla yorumlanan hücreler."""

    values: pd.Series
    unclear: pd.Series
    decimal: str


@dataclass
class _NumberScan:
    native: pd.Series | None  # hücrede zaten sayı olarak duran değerler (Excel, Parquet)
    text: pd.Series
    direct: pd.Series
    point: pd.Series
    comma: pd.Series
    unclear: pd.Series


def _clean_numbers(text: pd.Series) -> pd.Series:
    """Boşluk, ``$``/``USD``, ``%``, parantezli ve sonda eksi yazımlarını sadeleştirir.

    Diğer para birimi simgeleri bilerek bırakılır: USD beklenen sütunda ``1.000 €`` okunamayan değer sayılmalıdır.
    """
    text = text.str.replace(r"\s|['’]|(?i:us)?\$|(?i:usd)|%", "", regex=True).str.replace("−", "-", regex=False)
    text = text.str.replace(r"^\((.+)\)$", r"-\1", regex=True)
    return text.str.replace(r"^([\d.,]+)-$", r"-\1", regex=True)


def _scan(values: pd.Series) -> _NumberScan:
    native: pd.Series | None = None
    if values.dtype == object:
        is_number = values.map(lambda value: isinstance(value, Number) and not isinstance(value, bool)).astype(bool)
        if is_number.any():
            native = values.map(lambda value: float(value) if isinstance(value, Number) else np.nan).astype(float)
            native = native.where(is_number)
            values = values.where(~is_number, np.nan)

    text = _text(values)
    direct = pd.to_numeric(text, errors="coerce")
    unread = direct.isna() & text.notna()
    if unread.any():
        text = text.where(~unread, _clean_numbers(text.where(unread)))
        direct = pd.to_numeric(text, errors="coerce")

    unclear_point = _matches(text, _UNCLEAR_POINT)
    point = direct.notna() & text.str.contains(".", regex=False, na=False).astype(bool) & ~unclear_point
    comma = pd.Series(False, index=text.index)
    unclear = unclear_point
    unread = direct.isna() & text.notna()
    if unread.any():
        rest = text.where(unread)
        unclear_comma = _matches(rest, _UNCLEAR_COMMA)
        point = point | (_matches(rest, _POINT_DECIMAL) & ~unclear_comma)
        comma = _matches(rest, _COMMA_DECIMAL) & ~unclear_comma
        unclear = unclear | unclear_comma
    return _NumberScan(native, text, direct, point, comma, unclear)


def _as_point(text: pd.Series) -> pd.Series:
    return text.str.replace(",", "", regex=False)


def _as_comma(text: pd.Series) -> pd.Series:
    return text.str.replace(".", "", regex=False).str.replace(",", ".", regex=False)


#: Sütundaki kesin değerler dosyanın geri kalanıyla çelişiyorsa ve belirsiz değerlerin onda birinden azsa
#: (binlerce ``1.234`` arasında tek bir ``2.5``) bunlar yazım hatası sayılır, dosyanın yazımı geçerli olur.
MIN_EVIDENCE_SHARE = 0.1


def _decimal_for(scan: _NumberScan, rest: str | None, default: str) -> tuple[str, bool]:
    """Sütundaki belirsiz değerlerin ondalık ayırıcısı ve bunun bir varsayım olup olmadığı.

    ``rest``: dosyanın diğer sütunlarının tek yönlü kanıtı (yoksa veya karışıksa None).
    """
    point, comma, unclear = int(scan.point.sum()), int(scan.comma.sum()), int(scan.unclear.sum())
    if point and comma:
        if point == comma:
            return rest or default, True
        return ("." if point > comma else ","), True
    if not point and not comma:
        return (rest, False) if rest else (default, True)

    own = "." if point else ","
    # ';' ile ayrılmış dosya ondalık virgül kullanan bir ayarla yazılmıştır; ',' ayırıcısı böyle bir ipucu vermez.
    other = rest or ("," if default == "," else own)
    evidence = point + comma
    if other == own or evidence >= unclear:
        return own, False
    return (other if evidence < unclear * MIN_EVIDENCE_SHARE else own), True


def parse_numbers(
    frame: pd.DataFrame, columns: Iterable[str], default_decimal: str | None = None
) -> dict[str, ParsedNumbers]:
    """Sayı sütunlarını okur. Ondalık ayırıcı sütunun, yoksa dosyanın diğer sütunlarının kanıtıyla belirlenir.

    Aynı sütunda iki yazım birden varsa tartışmasız değerler kendi yazımlarıyla, ``1.234`` gibi belirsiz olanlar
    çoğunluğun yazımıyla okunur ve ``unclear`` olarak işaretlenir (kurallar: ``_decimal_for``).
    """
    default = default_decimal or frame.attrs.get(DEFAULT_DECIMAL_ATTR, ".")
    result: dict[str, ParsedNumbers] = {}
    scans: dict[str, _NumberScan] = {}
    for column in columns:
        if _is_number(frame[column]):
            nothing = pd.Series(False, index=frame.index)
            result[column] = ParsedNumbers(pd.to_numeric(frame[column], errors="coerce"), nothing, ".")
        else:
            scans[column] = _scan(frame[column])

    has_point = {column: bool(scan.point.any()) for column, scan in scans.items()}
    has_comma = {column: bool(scan.comma.any()) for column, scan in scans.items()}
    for column, scan in scans.items():
        rest_point = any(found for other, found in has_point.items() if other != column)
        rest_comma = any(found for other, found in has_comma.items() if other != column)
        rest = None if rest_point == rest_comma else ("." if rest_point else ",")
        decimal, assumed = _decimal_for(scan, rest, default)

        text = scan.text
        as_point, as_comma = scan.point, scan.comma
        if decimal == ".":
            as_point = as_point | scan.unclear
        else:
            as_comma = as_comma | scan.unclear
        if as_comma.any():
            text = text.where(~as_comma, _as_comma(text.where(as_comma)))
        if as_point.any():
            text = text.where(~as_point, _as_point(text.where(as_point)))
        numbers = pd.to_numeric(text, errors="coerce")
        if scan.native is not None:
            numbers = numbers.astype(float).where(scan.native.isna(), scan.native)
        unclear = scan.unclear if assumed else pd.Series(False, index=text.index)
        result[column] = ParsedNumbers(numbers, unclear, decimal)
    return result


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------

_SEPARATORS = (",", ";", "\t", "|")


def _header(sample: str, known: Collection[str]) -> tuple[str, int, list[str]]:
    """Örnek metinden ayırıcıyı, atlanacak satır sayısını ve ham başlıkları bulur."""
    lines = sample.splitlines()
    skip = 0
    while skip < len(lines) and not lines[skip].strip():
        skip += 1
    if skip >= len(lines):
        return ",", 0, []
    declared = lines[skip].strip(' "')
    if declared.lower().startswith("sep=") and len(declared) == 5:  # Excel'in ayırıcı bildirimi
        separator = declared[4]
        skip += 1
        fields = next(csv.reader(lines[skip : skip + 1], delimiter=separator), [])
        return separator, skip, fields

    candidates = []
    for separator in _SEPARATORS:
        fields = next(csv.reader([lines[skip]], delimiter=separator), [])
        recognized = len({field.strip() for field in fields} & set(known))
        candidates.append((recognized, len(fields), separator, fields))
    _, _, separator, fields = max(candidates, key=lambda item: (item[0], item[1]))
    return separator, skip, fields


def read_csv(path: Path, *, known_columns: Collection[str], text_columns: Collection[str]) -> pd.DataFrame:
    """CSV dosyasını ayırıcısını ve kodlamasını bularak okur.

    ``text_columns`` metin olarak okunur: kimliklerdeki baştaki sıfırlar korunur, tarih ve sayılar kendi kurallarıyla
    çevrilir. Satırlarda başlıktan fazla dolu alan varsa (ör. tırnaksız ondalık virgül) sütunlar sessizce kaymasın
    diye ``TableFormatError`` fırlatılır.
    """
    with path.open("rb") as handle:
        head = handle.read(65536)
    if not head.strip(codecs.BOM_UTF8 + b" \t\r\n"):
        raise TableFormatError("Dosya boş.")
    utf16 = head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
    encodings = ("utf-16",) if utf16 else ("utf-8-sig", "cp1254")

    for position, encoding in enumerate(encodings):
        separator, skip, header = _header(head.decode(encoding, errors="ignore"), known_columns)
        options: dict[str, Any] = {
            "encoding": encoding,
            "sep": separator,
            "skiprows": skip,
            "low_memory": False,
            "dtype": {field: str for field in header if field.strip() in text_columns},
        }
        try:
            frame = pd.read_csv(path, **options)
        except UnicodeDecodeError:
            if position == len(encodings) - 1:
                raise
            continue
        break

    if not isinstance(frame.index, pd.RangeIndex):
        # pandas fazla alanları indekse kaydırır. Fazlalık yalnızca satır sonu ayırıcısıysa son sütunlar boştur.
        if frame.iloc[:, -frame.index.nlevels :].notna().any(axis=None):
            raise TableFormatError(
                "Satırlarda başlıktan fazla sütun var. Ondalık virgüllü sayılar tırnak içinde olmalı "
                "veya sütunlar ';' ile ayrılmalıdır."
            )
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", pd.errors.ParserWarning)
            frame = pd.read_csv(path, index_col=False, **options)
    frame.attrs[DEFAULT_DECIMAL_ATTR] = "," if separator == ";" else "."
    return frame
