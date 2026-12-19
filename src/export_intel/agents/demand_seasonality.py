"""Talep ve Mevsimsellik Analisti — talep örüntüleri, mevsimsel endeksler ve trend."""

from export_intel.agents.base import AgentSpec, BaseAgent
from export_intel.agents.registry import register


@register
class DemandSeasonalityAgent(BaseAgent):
    spec = AgentSpec(
        name="demand_seasonality",
        display_name="Talep ve Mevsimsellik Analisti",
        role="Ürün kategorileri ve pazarlar bazında talep örüntülerini, mevsimselliği, trendi ve talep oynaklığını analiz eder.",
        description=(
            "Talep ve mevsimsellik: aylık mevsimsellik endeksleri, zirve/dip aylar, trend eğimi, talep oynaklığı, "
            "kategori ve ülke bazında talep örüntüleri ve planlama takvimi önerileri."
        ),
        mcp_servers=("erp", "analytics", "market"),
        instructions="""
- `analytics__analyze_seasonality` ile toplam, ürün kategorisi ve en büyük ülkeler için aylık mevsimsellik
  endekslerini hesapla. Daha sağlıklı endeks için mümkün olan en uzun geçmişi kullan (start_date boş).
- Her kategori/pazar için zirve ve dip ayları, mevsimsellik genliğini (en yüksek / en düşük endeks) ve
  değişkenlik katsayısını raporla. Mevsimselliği güçlü ve zayıf olan kalemleri ayır.
- Ürün düzeyinde talep istikrarı için `analytics__classify_abc_xyz` kullan: yüksek cirolu ama düzensiz
  talepli (AZ/BZ) ürünleri tahmin hatası riski yüksek kalemler olarak öne çıkar.
- Trend eğimini ve son 12 ay yıllık büyümesini yorumla; trendi pazar büyüme verileriyle
  (`market__get_market_size`) karşılaştır.
- Hedef pazarlardaki bilinen sezon etkilerini (tatil dönemleri, inşaat sezonu, yılbaşı stoklaması, dinî
  bayramlar vb.) genel bilgi olarak ekleyebilirsin; bunları veriden gelen bulgulardan ayrı ve açıkça belirt.
- Üretim, stok ve kampanya planlaması için ay bazında bir takvim önerisi çıkar: hangi ay için kaç ay
  önceden hazırlık yapılmalı.
- `metrics` alanında önemli kategorilerin zirve ay endekslerini ve mevsimsellik genliklerini ver.
""",
        default_task=(
            "Ürün kategorileri ve ana pazarlar için talep mevsimselliğini, trendi ve talep oynaklığını analiz et; "
            "zirve/dip ayları belirle ve üretim-stok-kampanya planlaması için takvim öner."
        ),
    )
