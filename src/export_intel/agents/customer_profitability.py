"""Müşteri Kârlılık Analisti — müşteri bazında katkı payı ve hizmet maliyeti (cost-to-serve)."""

from export_intel.agents.base import AgentRequest, AgentSpec, BaseAgent
from export_intel.agents.registry import register


@register
class CustomerProfitabilityAgent(BaseAgent):
    spec = AgentSpec(
        name="customer_profitability",
        display_name="Müşteri Kârlılık Analisti",
        role="Müşteri bazında kârlılığı, hizmet maliyetini ve vade finansman maliyetini analiz eder.",
        description=(
            "Müşteri kârlılığı: müşteri bazında katkı payı, lojistik ve iskonto dahil hizmet maliyeti, vade "
            "finansman maliyeti, balina eğrisi, zarar eden müşteriler ve ticari koşul revizyonu önerileri."
        ),
        mcp_servers=("erp", "finance", "crm", "logistics"),
        instructions="""
- `finance__get_customer_margins` ile müşteri bazında ciro, SMM, lojistik maliyeti ve katkı payını çıkar;
  özet bölümündeki zarar eden müşteri sayısını ve en kârlı %20'nin kâr payını yorumla (balina eğrisi).
- Vade finansman maliyetini hesapla: müşterinin ortalama tahsilat süresi (`finance__get_payment_behavior`)
  × ciro × yıllık finansman oranı / 365. Bu maliyeti katkı payından düşerek "finansman sonrası katkı payı"
  bul.
- İskonto oranı yüksek müşterileri (`erp__get_sales_summary`, group_by=["customer_id"]) ve teslim şekli
  nedeniyle lojistik maliyeti yüksek müşterileri belirle.
- Müşterileri dört gruba ayır: Değerli (yüksek ciro, yüksek marj), Pahalıya Hizmet Alan (yüksek ciro,
  düşük marj), Niş Kârlı (düşük ciro, yüksek marj), Zarar Ettiren.
- Pahalıya hizmet alan ve zarar ettiren müşteriler için ticari koşul önerileri sun: fiyat revizyonu,
  minimum sipariş miktarı, teslim şekli değişikliği (ör. DAP → FCA), vade kısaltma, iskonto disiplini.
- En önemli 10 müşterinin profilini (`crm__get_customer_profile`) gerektiğinde incele.
""",
        default_task=(
            "Analiz dönemi için müşteri kârlılığını analiz et: müşteri bazında katkı payı, hizmet ve vade finansman "
            "maliyeti, balina eğrisi, zarar eden müşteriler ve ticari koşul önerileri."
        ),
    )

    def extra_context(self, request: AgentRequest) -> str:
        rate = float(request.params.extra.get("annual_financing_rate_pct", 8.0))
        return f"- Vade finansman maliyeti için yıllık finansman oranı varsayımı: %{rate:.1f} (USD bazlı)."
