"""Gizlilik modu: MCP araç sonuçları Claude'a gönderilmeden önce kişisel verileri azaltır.

Üç bağımsız ayar vardır (``settings.yaml`` → ``privacy``; MCP sunucularına komut satırı bayrağı olarak iletilir):

- ``redact_contact_details`` (varsayılan: açık): serbest metin sütunlarındaki (CRM notları, açıklamalar) e-posta,
  telefon ve IBAN değerleri ``[e-posta]`` / ``[telefon]`` / ``[IBAN]`` ile değiştirilir. İletişim bilgisi taşıyan ek
  sütunlar (``email``, ``phone``, ``contact_name``, ``address``, ``tax_id`` …) tablolardan çıkarılır.
- ``pseudonymize_sales_reps``: satış temsilcisi adları ``Temsilci-1a2b3c4d`` biçiminde takma adlara dönüşür.
- ``pseudonymize_customers``: müşteri unvanları müşteri kimliğine dayalı takma adlara (``Müşteri C0007``) dönüşür.

Takma adlar kararlıdır: aynı ad her tabloda ve her çalıştırmada aynı takma ada dönüşür; gruplama ve dönemler arası
karşılaştırmalar bozulmaz. ``export-intel pseudonyms`` komutu takma ad → gerçek ad eşlemesini yalnızca bu
bilgisayarda gösterir. Takma adlar anahtarsız bir özetten üretilir: amaç adları modele göndermemektir; aday adları
bilen birine karşı güçlü bir anonimleştirme değildir.

Tablonun şemada tanımlı (zorunlu, kimlik, tarih, sayı) sütunları hiçbir zaman çıkarılmaz.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import pandas as pd

#: İletişim bilgisi taşıyan sütun adları (gizlilik modunda tablodan çıkarılır). Tek başına ``gsm`` tekstilde
#: gramaj anlamına geldiği için yalnızca ``gsm_no`` gibi adlar eşleşir.
CONTACT_COLUMN = re.compile(
    r"e[-_ ]?mail|e[-_ ]?posta|phone|telefon|gsm[-_ ]?(no|number|numara)|(^|_)(mobile|fax|faks|iban|tckn)($|_)|"
    r"contact[-_ ]?(name|person)|yetkili[-_ ]?(ad|kisi|kişi)|address|(^|_)adres|"
    r"tax[-_ ]?(id|no|number)|vergi[-_ ]?(no|numara)|passport|pasaport",
    re.IGNORECASE,
)

#: Serbest metin sütunları (içlerindeki e-posta, telefon ve IBAN değerleri maskelenir).
FREE_TEXT_COLUMN = re.compile(
    r"(^|_)(notes?|notlar|comments?|remarks?|descriptions?|aciklama|açıklama)($|_)", re.IGNORECASE
)

EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
#: Bitişik veya dörderli gruplar hâlinde yazılmış IBAN adayı.
_IBAN_CANDIDATE = re.compile(
    r"\b[A-Z]{2}\d{2}(?:[A-Z0-9]{11,30}|(?: [A-Z0-9]{4}){2,7}(?: [A-Z0-9]{1,3})?)(?![A-Za-z0-9])"
)
_IBAN_MIN_LENGTH = 15

_PHONES = (
    # Türkiye: +90 / 0090 / 0 önekli cep ve sabit hatlar; alan kodu parantezli olabilir, ayırıcılar isteğe bağlıdır.
    re.compile(
        r"(?<![\w.,+])(?:(?:\+|00)90[ .\-]?\(?0?\)?[ ]?|\(?0[ ]?)\(?[2-5]\d{2}\)?"
        r"[ .\-]?\d{3}[ .\-]?\d{2}[ .\-]?\d{2}(?!\d)"
    ),
    # Uluslararası: + veya 00 ile başlayan ülke kodlu numaralar.
    re.compile(
        r"(?<![\w.,+])(?:\+|00)[1-9]\d{0,2}[ .\-]?\(?\d{1,4}\)?(?:[ .\-]?\d{2,4}){2,4}(?!\d)"
    ),
    # Baştaki sıfır olmadan, ayırıcılı (3-3-2-2) yazım. Ayırıcısız 10 haneli sayılar sipariş/fatura numarası
    # olabileceği için telefon sayılmaz.
    re.compile(r"(?<![\w.,+\-])\(?[2-5]\d{2}\)?[ .\-]\d{3}[ .\-]\d{2}[ .\-]?\d{2}(?!\d)"),
)

EMAIL_MASK = "[e-posta]"
PHONE_MASK = "[telefon]"
IBAN_MASK = "[IBAN]"
SALES_REP_PREFIX = "Temsilci"
CUSTOMER_PREFIX = "Müşteri"


def _iban(match: re.Match[str]) -> str:
    text = match.group(0)
    return IBAN_MASK if len(text.replace(" ", "")) >= _IBAN_MIN_LENGTH else text


def redact_text(text: str) -> str:
    """Metindeki e-posta adreslerini, IBAN'ları ve telefon numaralarını maskeler."""
    text = EMAIL.sub(EMAIL_MASK, text)
    text = _IBAN_CANDIDATE.sub(_iban, text)
    for pattern in _PHONES:
        text = pattern.sub(PHONE_MASK, text)
    return text


def pseudonym(value: str, prefix: str = SALES_REP_PREFIX) -> str:
    """Değer için kararlı takma ad: ``<önek>-<SHA-256 özetinin ilk 8 hanesi>`` (büyük/küçük harf duyarsız)."""
    digest = hashlib.sha256(value.strip().casefold().encode("utf-8")).hexdigest()[:8]
    return f"{prefix}-{digest}"


def customer_alias(customer_id: Any, name: Any) -> Any:
    """Müşteri unvanının takma adı: kimlik varsa ``Müşteri <kimlik>``, yoksa unvanın özeti."""
    if pd.isna(name) or not str(name).strip():
        return name
    if not pd.isna(customer_id) and str(customer_id).strip():
        return f"{CUSTOMER_PREFIX} {str(customer_id).strip()}"
    return pseudonym(str(name), CUSTOMER_PREFIX)


def _map_text(values: pd.Series, func: Any) -> pd.Series:
    cache: dict[str, Any] = {}

    def convert(value: Any) -> Any:
        if pd.isna(value) or not str(value).strip():
            return value
        text = str(value)
        if text not in cache:
            cache[text] = func(text)
        return cache[text]

    return pd.Series([convert(value) for value in values], index=values.index, dtype=object)


@dataclass(frozen=True)
class PrivacyPolicy:
    """Veri deposunun tablo yüklerken uyguladığı gizlilik kuralları."""

    redact_contact_details: bool = False
    pseudonymize_sales_reps: bool = False
    pseudonymize_customers: bool = False

    @property
    def active(self) -> bool:
        return self.redact_contact_details or self.pseudonymize_sales_reps or self.pseudonymize_customers

    def apply(self, frame: pd.DataFrame, protected: Iterable[str] = ()) -> pd.DataFrame:
        """Kuralları uygular; girdi çerçevesi değiştirilmez. ``protected`` sütunları hiçbir zaman çıkarılmaz."""
        if not self.active:
            return frame
        protected_columns = set(protected)
        frame = frame.copy(deep=False)

        if self.redact_contact_details:
            contact = [
                column
                for column in frame.columns
                if column not in protected_columns and CONTACT_COLUMN.search(str(column))
            ]
            if contact:
                frame = frame.drop(columns=contact)
            for column in frame.columns:
                if column not in protected_columns and FREE_TEXT_COLUMN.search(str(column)):
                    frame[column] = _map_text(frame[column], redact_text)

        if self.pseudonymize_sales_reps and "sales_rep" in frame.columns:
            frame["sales_rep"] = _map_text(frame["sales_rep"], lambda text: pseudonym(text, SALES_REP_PREFIX))

        if self.pseudonymize_customers and "customer_name" in frame.columns:
            ids = frame["customer_id"] if "customer_id" in frame.columns else pd.Series(None, index=frame.index)
            frame["customer_name"] = pd.Series(
                [customer_alias(customer_id, name) for customer_id, name in zip(ids, frame["customer_name"])],
                index=frame.index,
                dtype=object,
            )
        return frame


def pseudonym_rows(sales: pd.DataFrame | None, customers: pd.DataFrame | None) -> list[dict[str, str]]:
    """Takma ad → gerçek ad eşlemesi (``export-intel pseudonyms``). Yalnızca yerelde gösterilmek içindir."""
    rows: list[dict[str, str]] = []
    if sales is not None and "sales_rep" in sales.columns:
        for name in sorted({str(value).strip() for value in sales["sales_rep"].dropna() if str(value).strip()}):
            rows.append({"kind": "sales_rep", "pseudonym": pseudonym(name, SALES_REP_PREFIX), "original": name})
    if customers is not None and {"customer_id", "customer_name"} <= set(customers.columns):
        pairs = customers[["customer_id", "customer_name"]].dropna(subset=["customer_name"]).drop_duplicates()
        for customer_id, name in sorted(pairs.itertuples(index=False), key=lambda pair: str(pair[0])):
            rows.append({"kind": "customer", "pseudonym": customer_alias(customer_id, name), "original": str(name)})
    return rows
