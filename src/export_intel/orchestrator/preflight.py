"""Ajanlar başlamadan, yani para harcanmadan önce yapılan veri denetimi.

Veri dizini boşsa, satış tablosu okunamıyorsa veya seçilen dönemde hiç satış yoksa ajanlar yine çalışır, dakikalar
sonra "veri bulunamadı" diyen ücretli raporlar üretir. Bu durumlar burada saniyeler içinde yakalanır.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path

from export_intel.config import MCPServerConfig
from export_intel.schemas import AnalysisParams

SERVER_MODULE_PREFIX = "export_intel.mcp_servers."


class PreflightError(ValueError):
    """Çalıştırma başlatılmadan önce fark edilen ve sonucu anlamsız kılacak sorun."""


def reads_local_data(server: MCPServerConfig | None) -> bool:
    """Sunucu, bu projenin veri dizinini okuyan yerel (stdio) sunucularından biri mi?

    Uzak veya şirkete özel sunucuların verisi buradan görülemez; onlar denetlenmez.
    """
    return (
        server is not None
        and server.enabled
        and server.transport == "stdio"
        and server.pass_data_paths
        and "--data-dir" not in server.args
        and any(arg.startswith(SERVER_MODULE_PREFIX) for arg in server.args)
    )


def check_data(
    data_dir: Path, servers: Mapping[str, MCPServerConfig], required: Iterable[str], params: AnalysisParams
) -> list[str]:
    """Verinin analize uygunluğunu denetler; engel varsa ``PreflightError`` fırlatır, uyarıları döndürür."""
    local = {name for name in required if name != "reports" and reads_local_data(servers.get(name))}
    if not local:
        return []

    from export_intel.data.filters import apply_sales_filters, collect_filter_notes
    from export_intel.data.store import DataStore

    store = DataStore(data_dir)
    if not any(store.available_tables().values()):
        raise PreflightError(
            f"Veri dizininde tablo bulunamadı: {data_dir}. Dosyalarınızı bu dizine koyun, --data-dir ile başka bir "
            "dizin verin ya da denemek için `export-intel sample-data` ile örnek veri üretin."
        )
    if "erp" not in local:
        return []
    if not store.has("sales"):
        raise PreflightError(
            f"Satış tablosu (sales) bulunamadı: {data_dir}. Bu analiz satış verisi olmadan yapılamaz; beklenen "
            "dosya sales.csv, sales.parquet veya sales.xlsx."
        )
    try:
        sales = store.sales()
    except Exception as exc:  # noqa: BLE001 - bozuk dosya, biçime göre çok farklı türde hatalar verebilir
        raise PreflightError(f"Veri okunamadı: {exc}. Ayrıntı için `export-intel validate-data` çalıştırın.") from exc

    dates = sales["invoice_date"].dropna()
    if dates.empty:
        raise PreflightError("Satış tablosunda tarihi okunabilen satır yok. `export-intel validate-data` çalıştırın.")
    start, end = params.start_date.isoformat(), params.end_date.isoformat()
    if apply_sales_filters(sales, start_date=start, end_date=end).empty:
        raise PreflightError(
            f"Seçilen dönemde ({start} → {end}) satış kaydı yok. Verideki satışlar {dates.min():%Y-%m-%d} → "
            f"{dates.max():%Y-%m-%d} arasında; dönemi --start ve --end ile verin."
        )

    with collect_filter_notes() as notes:
        try:
            filtered = apply_sales_filters(
                sales,
                start_date=start,
                end_date=end,
                countries=params.countries,
                product_categories=params.product_categories,
                customer_ids=params.customer_ids,
            )
        except ValueError as exc:
            raise PreflightError(str(exc)) from exc
    warnings = [*store.reading_notes(), *notes]
    if filtered.empty:
        warnings.append("Seçilen dönem ve filtrelerle eşleşen satış kaydı yok.")
    return warnings
