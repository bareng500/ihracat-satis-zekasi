"""Pazar ve Ülke Analisti — ülke performansı, pazar payı ve pazar önceliklendirmesi."""

from export_intel.agents._periods import comparison_context
from export_intel.agents.base import AgentRequest, AgentSpec, BaseAgent
from export_intel.agents.registry import register


@register
class MarketCountryAgent(BaseAgent):
    spec = AgentSpec(
        name="market_country",
        display_name="Pazar ve Ülke Analisti",
        role="İhracat pazarlarının performansını, pazar payını, cazibesini ve risklerini değerlendirerek pazar önceliklendirmesi yapar.",
        description=(
            "Ülke/pazar analizi: ülke bazında ciro ve büyüme, pazar büyüklüğü ve payı, pazar cazibesi skoru, "
            "tarife ve anlaşma durumu, pazar portföyü sınıflaması (Koru / Büyüt / Seçici Ol / Yeniden Değerlendir)."
        ),
        mcp_servers=("erp", "market", "trade"),
        instructions="""
- Ülke bazında ciro, büyüme (önceki dönem ve geçen yıl), müşteri sayısı ve ortalama fiyatı çıkar
  (`erp__compare_periods`, group_by=["country"]).
- `market__get_market_share_estimate` ile ülke × kategori pazar payını, `market__get_market_size` ile pazar
  büyüklüğü ve büyüme oranını getir. Pazardan hızlı büyüdüğümüz (pay kazandığımız) ve pazarın gerisinde
  kaldığımız (pay kaybettiğimiz) ülkeleri ayır.
- `market__get_market_attractiveness` skorunu kendi performansımızla birleştirerek her pazarı şu gruplara
  yerleştir:
  * Koru: cazip pazar, güçlü konum,
  * Büyüt: cazip pazar, zayıf/orta konum,
  * Seçici Ol: orta cazibe,
  * Yeniden Değerlendir: düşük cazibe ve zayıf performans.
- Pazar erişim koşullarını `trade__get_tariff_rates` ve `trade__get_trade_agreements` ile değerlendir;
  tarife avantajı/dezavantajı olan pazarları belirt.
- Her pazar grubu için kaynak tahsisi (satış ekibi, pazarlama bütçesi, fuar katılımı) önerisi sun.
""",
        default_task=(
            "İhracat pazarlarını değerlendir: ülke bazında performans ve büyüme, pazar büyüklüğü ve payı, pazar cazibesi, "
            "erişim koşulları ve pazar portföyü sınıflaması ile kaynak tahsisi önerileri."
        ),
    )

    def extra_context(self, request: AgentRequest) -> str:
        return "Karşılaştırma dönemleri:\n" + comparison_context(request.params)
