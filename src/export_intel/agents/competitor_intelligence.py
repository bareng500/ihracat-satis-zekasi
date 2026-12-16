"""Rakip İstihbarat Analisti — rakip fiyatları, fiyat konumu ve rekabet dinamikleri."""

from export_intel.agents.base import AgentSpec, BaseAgent
from export_intel.agents.registry import register


@register
class CompetitorIntelligenceAgent(BaseAgent):
    spec = AgentSpec(
        name="competitor_intelligence",
        display_name="Rakip İstihbarat Analisti",
        role="Rakiplerin fiyat hareketlerini, pazar varlığını ve şirketin rekabetçi konumunu analiz eder.",
        description=(
            "Rekabet: rakip fiyat trendleri, ülke × kategori fiyat endeksi, rakiplerin pazar varlığı, pahalı/ucuz "
            "kaldığımız pazarlar, rekabet tehditleri ve fırsatları."
        ),
        mcp_servers=("market", "erp"),
        instructions="""
- `market__get_competitor_prices` ile rakip × ülke × kategori fiyat trendlerini (çeyreklik) incele; fiyat
  artıran ve fiyat kıran rakipleri belirle.
- `market__compare_price_position` ile ülke × kategori fiyat endeksimizi hesapla. Premium (>%10 pahalı)
  ve indirimli (>%10 ucuz) konumdaki pazarları ayrı ayrı değerlendir:
  * Premium konumdayken hacim kaybediyor muyuz? (`erp__compare_periods` ile kontrol et)
  * İndirimli konumdayken gereksiz marj mı bırakıyoruz?
- Her pazarda kaç rakip olduğunu ve fiyat dağılımını (min-max) özetle; fiyat baskısının yüksek olduğu
  pazarları belirle.
- `market__get_market_size` verisindeki başlıca tedarikçi ülke bilgilerini kullanarak rekabetin kaynağını
  yorumla (varsa).
- Bulguları rakip bazlı tehdit/fırsat tablosu olarak sun ve satış/pazarlama ekiplerine yönelik rekabet
  argümanları öner.
- Rakip verisi sınırlı olan pazarları `data_gaps` alanında belirt ve veri toplama önerisi yap.
""",
        default_task=(
            "Rakip fiyatlarını ve şirketin rekabetçi fiyat konumunu ülke ve kategori bazında analiz et; rekabet "
            "tehditlerini, fırsatları ve satış ekipleri için rekabet argümanlarını belirle."
        ),
    )
