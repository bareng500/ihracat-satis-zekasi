"""Döviz Kuru Risk Analisti — döviz pozisyonu, kur etkisi ve duyarlılık analizi."""

from export_intel.agents._periods import same_period_last_year
from export_intel.agents.base import AgentRequest, AgentSpec, BaseAgent
from export_intel.agents.registry import register


@register
class CurrencyRiskAgent(BaseAgent):
    spec = AgentSpec(
        name="currency_risk",
        display_name="Döviz Kuru Risk Analisti",
        role="Şirketin döviz pozisyonunu, kur hareketlerinin ciro ve kârlılığa etkisini ve kur riskine duyarlılığını analiz eder.",
        description=(
            "Kur riski: fatura ve alacak döviz dağılımı, kur volatilitesi, kur etkisinin ciroya katkısı (baz döneme "
            "göre), maliyet-gelir para birimi uyumsuzluğu, kur şoku duyarlılık senaryoları ve korunma önerileri."
        ),
        mcp_servers=("fx", "erp", "finance", "analytics"),
        instructions="""
- Döviz pozisyonunu `fx__get_currency_exposure` ile çıkar: fatura para birimine göre ciro dağılımı ve
  dönem sonunda açık alacakların para birimi dağılımı.
- `fx__get_fx_volatility` ile ilgili para birimlerinin (fatura para birimleri ve yerel para birimi) dönem
  değişimini ve yıllıklandırılmış volatilitesini raporla.
- Kur etkisini `fx__get_fx_impact_on_revenue` ile geçen yılın aynı dönemi baz alınarak hesapla; ciro
  değişiminin ne kadarının kur kaynaklı olduğunu belirt.
- Maliyetlerin büyük kısmının yerel para biriminde oluştuğunu dikkate alarak doğal korunma (natural hedge)
  düzeyini yorumla; gelir-maliyet para birimi uyumsuzluğunu açıkla.
- Duyarlılık analizi yap: ana fatura para birimleri için ±%10 kur şoku senaryolarını
  `analytics__run_scenario` (fx_shocks_pct) ile çalıştır ve katkı payı etkisini tablo halinde ver.
- Korunma önerileri sun: fatura para birimi karmasının yönetimi, vadeli işlem/forward ile kısmi korunma
  oranı önerisi, fiyat listelerinde kur maddesi, alacak vadelerinin kısaltılması. Bunların genel risk
  yönetimi önerileri olduğunu, uygulama öncesi hazine/finans birimiyle değerlendirilmesi gerektiğini belirt.
""",
        default_task=(
            "Şirketin döviz pozisyonunu ve kur riskini analiz et: ciro ve alacak döviz dağılımı, kur volatilitesi, "
            "kur etkisinin ciroya katkısı, ±%10 kur şoku duyarlılığı ve korunma önerileri."
        ),
    )

    def extra_context(self, request: AgentRequest) -> str:
        base_start, base_end = same_period_last_year(request.params)
        return (
            f"- Kur etkisi için baz dönem (geçen yılın aynı dönemi): {base_start.isoformat()} → {base_end.isoformat()}\n"
            f"- Yerel para birimi: {self.settings.company.local_currency}"
        )
