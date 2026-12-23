"""MCP sunucuları için ortak yardımcılar: başlatma, JSON dönüşümü, gruplama boyutları."""

from __future__ import annotations

import argparse
import json
import logging
import math
from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError

from export_intel.config import PRIVACY_FLAGS
from export_intel.data.filters import (
    apply_sales_filters,
    as_list,
    collect_filter_notes,
    common_spellings,
    current_filter_notes,
    filter_dates,
    filter_values,
    match_key,
    match_keys,
    note_unmatched,
    unify_spellings,
)
from export_intel.data.metrics import margin_table, pct_change, safe_ratio, sales_with_costs, summarize_sales
from export_intel.data.parsing import parse_date
from export_intel.data.periods import PeriodWindow, complete_periods, past_dates
from export_intel.data.store import DataStore, configure_store, get_store
from export_intel.privacy import PrivacyPolicy
from export_intel.security import MIN_TOKEN_LENGTH

__all__ = [
    "ANTICIPATED_ERRORS",
    "DEFAULT_LIMIT",
    "PERIOD_FREQUENCIES",
    "SALES_DIMENSIONS",
    "ExportMCPServer",
    "PeriodWindow",
    "add_period",
    "apply_sales_filters",
    "as_list",
    "attach_labels",
    "clean",
    "common_spellings",
    "complete_periods",
    "envelope",
    "filter_dates",
    "filter_values",
    "margin_table",
    "match_key",
    "match_keys",
    "note_unmatched",
    "parse_date",
    "past_dates",
    "pct_change",
    "records",
    "reports_dir",
    "resolve_dimensions",
    "run_server",
    "safe_ratio",
    "sales_with_costs",
    "store",
    "summarize_sales",
    "unify_spellings",
]

logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 200
MAX_LIMIT = 2000

PERIOD_FREQUENCIES: dict[str, str] = {"day": "D", "week": "W", "month": "M", "quarter": "Q", "year": "Y"}

#: Satış verisinde gruplanabilecek boyutlar → sütun adları.
SALES_DIMENSIONS: dict[str, str] = {
    "country": "country",
    "region": "region",
    "product": "product_id",
    "product_id": "product_id",
    "product_name": "product_name",
    "product_category": "product_category",
    "customer": "customer_id",
    "customer_id": "customer_id",
    "customer_name": "customer_name",
    "segment": "segment",
    "channel": "channel",
    "sales_rep": "sales_rep",
    "incoterm": "incoterm",
    "currency": "currency",
}

_REPORTS_DIR = Path("reports")

#: Araçların bilerek fırlattığı ve modelin okuyup düzeltebileceği hatalar: geçersiz parametre, bilinmeyen
#: boyut/para birimi, eksik tablo veya sütun (``DataSchemaError`` / ``DataNotAvailableError`` dahil).
ANTICIPATED_ERRORS: tuple[type[Exception], ...] = (ValueError, LookupError)


class ExportMCPServer(MCPServer):
    """Projenin MCP sunucuları için ``MCPServer``.

    MCP SDK 2.x, araçtan ``ToolError`` dışında yükselen hataların metnini istemciye göndermez; model yalnızca
    ``Error executing tool <ad>`` görür. Araçlarımızdaki ``ValueError`` / ``LookupError`` mesajları ise modelin
    parametresini düzeltmesi için yazılmış yönlendirmelerdir (ör. geçerli gruplama seçenekleri). Bu sınıf bu
    hataları beklenen hata (``ToolError``) olarak iletir; diğer beklenmeyen hataların ayrıntısı sunucuda kalır.

    Her çağrıda, veriyle eşleşmeyen filtre değerleri toplanır ve ``envelope`` bunları yanıtın notlarına ekler.
    """

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Context | None = None) -> Any:
        with collect_filter_notes():
            try:
                return await super().call_tool(name, arguments, context)
            except UnexpectedToolError as exc:
                cause = exc.__cause__
                if isinstance(cause, ANTICIPATED_ERRORS):
                    raise ToolError(f"{exc}: {cause}") from cause
                raise


# ---------------------------------------------------------------------------
# Başlatma
# ---------------------------------------------------------------------------


def store() -> DataStore:
    return get_store()


def reports_dir() -> Path:
    return _REPORTS_DIR


def attach_labels(frame: pd.DataFrame, table: str, key: str, columns: Iterable[str]) -> pd.DataFrame:
    """Ana tablodaki ad, ülke, kategori gibi sütunları ``key`` üzerinden ekler; tablo yoksa çerçeve aynı kalır.

    Çerçevede aynı adda bir sütun varsa ana tablodaki geçerli olur. Çakışan sütunlar birleştirmede ``country_x`` gibi
    adlar alır ve sonraki filtre ve gruplamalar sütunu bulamazdı.
    """
    if not store().has(table):
        return frame
    source = store().table(table)
    present = [column for column in columns if column in source.columns]
    frame = frame.drop(columns=[column for column in present if column in frame.columns])
    return frame.merge(source[[key, *present]].drop_duplicates(key), on=key, how="left")


def build_parser(name: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=f"{name} MCP sunucusu")
    parser.add_argument("--data-dir", default="data", help="Şirket veri dosyalarının dizini")
    parser.add_argument("--reports-dir", default="reports", help="Rapor arşivi dizini")
    parser.add_argument(
        "--transport",
        default="stdio",
        choices=["stdio", "streamable-http", "sse"],
        help="MCP taşıma katmanı",
    )
    parser.add_argument("--host", default="127.0.0.1", help="HTTP taşımada dinlenecek adres")
    parser.add_argument("--port", type=int, default=8100, help="HTTP taşımada dinlenecek port")
    parser.add_argument(
        "--auth-token-file",
        help="HTTP taşımada istemcilerin 'Authorization: Bearer <token>' ile göndermesi gereken token'ın dosyası "
        f"(tek satır, en az {MIN_TOKEN_LENGTH} karakter). Ağa açık adreslerde zorunludur.",
    )
    parser.add_argument(
        "--allow-insecure-no-auth",
        action="store_true",
        help="Ağa açık bir adresi token olmadan dinlemeye izin verir (kimlik doğrulamayı ters vekil yapıyorsa).",
    )
    parser.add_argument("--tls-cert", help="HTTPS için sertifika dosyası (PEM); --tls-key ile birlikte verilir.")
    parser.add_argument("--tls-key", help="HTTPS için özel anahtar dosyası (PEM).")
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        metavar="HOST[:PORT]",
        help="DNS rebinding koruması için kabul edilecek Host başlığı (tekrarlanabilir; ör. mcp.sirket.local:*).",
    )
    for setting, flag in PRIVACY_FLAGS.items():
        parser.add_argument(flag, dest=setting, action="store_true", help=f"Gizlilik modu: {setting}")
    parser.add_argument("--log-level", default="WARNING")
    return parser


def run_server(mcp: MCPServer, argv: list[str] | None = None) -> None:
    """Komut satırı argümanlarını okuyup MCP sunucusunu başlatır."""
    global _REPORTS_DIR

    parser = build_parser(mcp.name)
    args, unknown = parser.parse_known_args(argv)
    if unknown and args.transport != "stdio":
        # Yanlış yazılmış bir güvenlik seçeneği (ör. --auth-token-file) sessizce yok sayılıp sunucu korumasız açılmasın.
        parser.error(f"bilinmeyen seçenekler: {' '.join(unknown)}")

    # stdio taşımasında stdout protokol kanalıdır; günlükler stderr'e yazılır.
    logging.basicConfig(level=args.log_level.upper(), format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if unknown:
        logger.warning("Bilinmeyen seçenekler yok sayıldı: %s", " ".join(unknown))

    privacy = PrivacyPolicy(**{setting: getattr(args, setting) for setting in PRIVACY_FLAGS})
    configure_store(Path(args.data_dir).expanduser().resolve(), privacy=privacy)
    _REPORTS_DIR = Path(args.reports_dir).expanduser().resolve()

    if args.transport == "stdio":
        mcp.run(transport="stdio")
        return

    from export_intel.mcp_servers._http import HTTPSecurityError, load_auth_token, serve_http

    try:
        token = load_auth_token(args.auth_token_file)
        serve_http(
            mcp,
            args.transport,
            host=args.host,
            port=args.port,
            token=token,
            allowed_hosts=args.allowed_host,
            allow_insecure_no_auth=args.allow_insecure_no_auth,
            tls_cert=args.tls_cert,
            tls_key=args.tls_key,
            log_level=args.log_level,
        )
    except HTTPSecurityError as exc:
        parser.error(str(exc))


# ---------------------------------------------------------------------------
# JSON dönüşümü
# ---------------------------------------------------------------------------


def clean(value: Any) -> Any:
    """numpy/pandas değerlerini JSON uyumlu Python değerlerine dönüştürür."""
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, dict):
        return {str(key): clean(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [clean(item) for item in value]
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (np.floating, float)):
        number = float(value)
        return None if (math.isnan(number) or math.isinf(number)) else round(number, 4)
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat()
    if isinstance(value, pd.Period):
        return str(value)
    if value is pd.NA:
        return None
    return value


def records(frame: pd.DataFrame, limit: int | None = DEFAULT_LIMIT) -> list[dict[str, Any]]:
    """Veri çerçevesini JSON uyumlu kayıt listesine çevirir."""
    if limit is not None:
        frame = frame.head(max(0, min(int(limit), MAX_LIMIT)))
    return json.loads(frame.to_json(orient="records", date_format="iso", double_precision=4, force_ascii=False))


def envelope(data: Any, *, total_rows: int | None = None, notes: list[str] | None = None, **meta: Any) -> dict:
    """Tüm araçların ortak yanıt biçimi: ``{"meta": {...}, "data": ...}``."""
    header: dict[str, Any] = {key: value for key, value in meta.items() if value is not None}
    if total_rows is not None:
        header["total_rows"] = int(total_rows)
    if isinstance(data, list):
        header["returned_rows"] = len(data)
        if total_rows is not None and total_rows > len(data):
            header["truncated"] = True
    if all_notes := [*(notes or []), *current_filter_notes()]:
        header["notes"] = all_notes
    return clean({"meta": header, "data": data})


# ---------------------------------------------------------------------------
# Gruplama boyutları
# ---------------------------------------------------------------------------


def add_period(frame: pd.DataFrame, date_column: str, frequency: str = "month", name: str = "period") -> pd.DataFrame:
    code = PERIOD_FREQUENCIES.get(frequency)
    if code is None:
        raise ValueError(f"Geçersiz periyot '{frequency}'. Seçenekler: {', '.join(PERIOD_FREQUENCIES)}")
    frame = frame.copy()
    frame[name] = frame[date_column].dt.to_period(code).astype(str)
    return frame


def resolve_dimensions(
    frame: pd.DataFrame,
    dimensions: Iterable[str] | str | None,
    date_column: str,
    allowed: dict[str, str] = SALES_DIMENSIONS,
) -> tuple[pd.DataFrame, list[str]]:
    """Boyut adlarını sütunlara çevirir; dönem boyutları (month, quarter, …) için sütun üretir."""
    columns: list[str] = []
    for dimension in as_list(dimensions):
        if dimension in PERIOD_FREQUENCIES:
            frame = add_period(frame, date_column, dimension, name=dimension)
            columns.append(dimension)
        elif dimension in allowed:
            column = allowed[dimension]
            if column not in frame.columns:
                raise ValueError(f"'{dimension}' boyutu için veri sütunu bulunamadı: {column}")
            columns.append(column)
        else:
            options = ", ".join(sorted({*allowed, *PERIOD_FREQUENCIES}))
            raise ValueError(f"Geçersiz gruplama boyutu '{dimension}'. Seçenekler: {options}")
    return frame, list(dict.fromkeys(columns))


def sort_frame(frame: pd.DataFrame, sort_by: str | None, ascending: bool = False) -> pd.DataFrame:
    if sort_by and sort_by in frame.columns:
        return frame.sort_values(sort_by, ascending=ascending, na_position="last")
    return frame
