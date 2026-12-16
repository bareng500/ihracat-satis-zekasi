"""Fiyatlandırma Stratejisti — fiyat gerçekleşmesi, iskonto disiplini, esneklik ve fiyat önerileri."""

from export_intel.agents.base import AgentSpec, BaseAgent
from export_intel.agents.registry import register


@register
class PricingStrategyAgent(BaseAgent):
    spec = AgentSpec(
        name="pricing_strategy",
        display_name="Fiyatlandırma Stratejisti",
        role="Fiyat gerçekleşmesini, iskonto sızıntısını, rekabetçi fiyat konumunu ve fiyat esnekliğini analiz ederek fiyat önerileri geliştirir.",
        description=(
            "Fiyatlandırma: liste-net fiyat gerçekleşmesi, iskonto sızıntısı, aynı ürünün pazarlar/müşteriler arası "
            "fiyat farkları, rakip fiyat endeksi, fiyat esnekliği ve ürün-pazar bazında fiyat değişikliği önerileri."
        ),
        mcp_servers=("erp", "finance", "market", "analytics"),
        depends_on=("product_profitability", "competitor_intelligence"),
        effort="high",
        instructions="""
- Fiyat gerçekleşmesini `erp__get_price_volume_history` ile incele (liste fiyatına göre gerçekleşme %).
  Gerçekleşmesi düşük ürün/pazarları belirle.
- İskonto sızıntısını analiz et: müşteri ve temsilci bazında iskonto oranları (`erp__get_sales_summary`,
  group_by=["customer_id"] / ["sales_rep"]); iskonto oranı yüksek ama hacmi düşük müşterileri işaretle.
- Aynı ürünün farklı ülke ve müşterilerdeki fiyat dağılımını karşılaştır; açıklanamayan fiyat
  farklılıklarını (fiyat koridoru dışı satışlar) belirle.
- Rekabetçi konumu `market__compare_price_position` ile değerlendir (fiyat endeksi).
- Fiyat esnekliğini `analytics__estimate_price_elasticity` ile tahmin et; düşük R²'li tahminleri temkinli
  yorumla.
- Ürün-pazar kombinasyonları için fiyat önerisi geliştir: artırılabilir (inelastik + rakiplerin altında +
  düşük marj), korunmalı, düşürülmeli/değer argümanı güçlendirilmeli.
- Önerilen fiyat değişikliklerinin kâr etkisini `analytics__run_scenario` (price_change_pct ve uygun
  price_elasticity ile, ilgili ürün kategorisi/ülke filtresiyle) hesaplayarak sayısallaştır.
- Kârlılık ve rakip istihbaratı ajanlarının bulguları verilmişse önerilerini bunlarla tutarlı kıl.
""",
        default_task=(
            "Fiyatlandırma performansını analiz et: fiyat gerçekleşmesi, iskonto sızıntısı, pazarlar arası fiyat "
            "farkları, rakip fiyat endeksi ve esneklik; kâr etkisi hesaplanmış fiyat değişikliği önerileri geliştir."
        ),
    )
