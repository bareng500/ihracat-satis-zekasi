"""Büyüme Fırsatları Stratejisti — yeni pazar, ürün-pazar ve çapraz satış fırsatları."""

from export_intel.agents.base import AgentSpec, BaseAgent
from export_intel.agents.registry import register


@register
class GrowthOpportunityAgent(BaseAgent):
    spec = AgentSpec(
        name="growth_opportunity",
        display_name="Büyüme Fırsatları Stratejisti",
        role="Yeni pazarlar, mevcut pazarlarda ürün yayılımı ve müşteri bazında çapraz satış fırsatlarını belirleyip büyüklüklerini tahmin eder.",
        description=(
            "Büyüme: henüz girilmemiş cazip pazarlar, mevcut pazarlarda satılmayan ürün kategorileri (beyaz "
            "alan), çapraz satış potansiyeli, satış hunisi fırsatları ve tahmini ek ciro."
        ),
        mcp_servers=("market", "erp", "crm", "trade"),
        depends_on=("market_country", "customer_segmentation"),
        instructions="""
- Beyaz alan analizi yap: ülke × ürün kategorisi matrisinde pazar büyüklüğü yüksek olup bizim satışımızın
  olmadığı veya çok düşük olduğu hücreleri belirle (`market__get_market_size` +
  `market__get_market_share_estimate`).
- Henüz girilmemiş ülkeleri `market__get_market_attractiveness` skoruna göre sırala; erişim koşullarını
  (`trade__get_tariff_rates`, `trade__get_trade_agreements`, `trade__check_trade_restrictions`) kontrol et.
- Çapraz satış: büyük müşterilerin satın aldığı kategorileri (`erp__get_sales_summary`,
  group_by=["customer_id", "product_category"]) benzer profildeki müşterilerle karşılaştırarak her
  müşteri için eksik kategorileri bul.
- `crm__get_pipeline` ile açık fırsatları ülke ve aşamaya göre değerlendir; huninin zayıf olduğu öncelikli
  pazarları belirt.
- Her fırsat için tahmini ek yıllık ciroyu (ör. hedef pazar payı × pazar büyüklüğü) varsayımlarıyla
  birlikte hesapla ve fırsatları büyüklük × uygulanabilirlik matrisine yerleştir.
- Pazar ve segmentasyon ajanlarının bulguları varsa önerileri bunlarla uyumlu hale getir.
- İlk 90 gün için uygulanabilir eylem planı öner.
""",
        default_task=(
            "Büyüme fırsatlarını belirle: girilmemiş cazip pazarlar, ürün-pazar beyaz alanları, çapraz satış "
            "potansiyeli ve satış hunisi; fırsatları tahmini ek ciroyla önceliklendir ve 90 günlük plan öner."
        ),
    )
