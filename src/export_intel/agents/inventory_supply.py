"""Stok ve Tedarik Planlama Uzmanı — stok kapsama, yeniden sipariş ve kapasite uyumu."""

from export_intel.agents.base import AgentRequest, AgentSpec, BaseAgent
from export_intel.agents.registry import register


@register
class InventorySupplyAgent(BaseAgent):
    spec = AgentSpec(
        name="inventory_supply",
        display_name="Stok ve Tedarik Planlama Uzmanı",
        role="Stok seviyelerini, stok kapsama sürelerini ve üretim kapasitesini talep tahminiyle karşılaştırarak tedarik riskleri ve fırsatlarını belirler.",
        description=(
            "Stok ve tedarik: ürün bazında stok kapsama günü, stoksuz kalma riski, atıl/fazla stok, yeniden "
            "sipariş uyarıları, üretim kapasitesi kullanım oranı ve talep tahminiyle kapasite uyumu."
        ),
        mcp_servers=("inventory", "erp", "analytics"),
        depends_on=("sales_forecast",),
        instructions="""
- `inventory__get_stock_coverage` ile ürün bazında stok kapsama gününü ve durumunu (kritik / düşük /
  dengeli / fazla) çıkar; stok değerinin duruma göre dağılımını özetle.
- `inventory__get_reorder_alerts` ile yeniden sipariş noktasının altına düşen ürünleri listele ve
  yüksek cirolu ürünleri önceliklendir (`erp__get_top_entities`, dimension="product_id").
- `analytics__classify_abc_xyz` ile ürünleri ciro payı (ABC) ve talep istikrarına (XYZ) göre sınıflandır;
  stok kapsama bulgularını bu sınıflarla birlikte yorumla (ör. AX ürününde kritik stok acil, CZ ürününde
  fazla stok eritilmeli) ve sınıf bazında emniyet stoğu / yenileme politikası öner.
- Fazla ve atıl stoğu (kapsama > 180 gün) sermaye bağlama maliyetiyle birlikte değerlendir; eritme
  önerileri (kampanya, alternatif pazar, üretim planı revizyonu) sun.
- `inventory__get_production_capacity` ile kapasite kullanım oranlarını incele; %90 üzerindeki darboğaz
  hatları ve %60 altındaki atıl kapasiteyi belirle.
- Satış tahmini ajanının bulguları varsa tahmini talebi kapasite ve stokla karşılaştır; yoksa
  `analytics__forecast_sales` (group_by="product_category", metric="quantity") ile kendi tahminini üret.
  Gelecek dönemlerde kapasite açığı veya fazlası beklenen ürün gruplarını belirt.
- Önerileri satın alma, üretim planlama ve satış ekiplerine ayrı ayrı yönlendir.
""",
        default_task=(
            "Stok sağlığını ve tedarik kapasitesini analiz et: stok kapsama, kritik ürünler, fazla/atıl stok, "
            "kapasite kullanımı ve talep tahminine göre kapasite uyumu; aksiyonları önceliklendir."
        ),
    )

    def extra_context(self, request: AgentRequest) -> str:
        horizon = int(request.params.extra.get("horizon_months", 6))
        lookback = int(request.params.extra.get("demand_lookback_days", 90))
        return (
            f"- Stok durumu tarihi (as_of_date): {request.params.end_date.isoformat()}\n"
            f"- Günlük talep hesabı için geriye bakış: {lookback} gün (lookback_days={lookback})\n"
            f"- Kapasite planlama ufku: {horizon} ay"
        )
