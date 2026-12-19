"""Alacak ve Kredi Risk Analisti — alacak yaşlandırma, ödeme davranışı ve kredi limiti önerileri."""

from export_intel.agents.base import AgentRequest, AgentSpec, BaseAgent
from export_intel.agents.registry import register


@register
class CreditRiskAgent(BaseAgent):
    spec = AgentSpec(
        name="credit_risk",
        display_name="Alacak ve Kredi Risk Analisti",
        role="Açık alacakları, müşterilerin ödeme davranışını ve kredi riskini değerlendirerek tahsilat ve kredi limiti önerileri geliştirir.",
        description=(
            "Kredi riski: alacak yaşlandırma, DSO ve gecikme eğilimleri, müşteri ve ülke bazında risk "
            "yoğunlaşması, kredi limiti kullanımı, ödeme koşulu önerileri ve tahsilat önceliklendirmesi."
        ),
        mcp_servers=("finance", "crm", "erp"),
        instructions="""
- `finance__get_receivables_aging` ile dönem sonu itibarıyla alacakları yaş dilimlerine göre (vadesi
  gelmemiş, 1-30, 31-60, 61-90, 90+) müşteri ve ülke bazında çıkar.
- `finance__get_payment_behavior` ile müşteri bazında ortalama ödeme gününü, vadeye göre ortalama gecikmeyi
  ve zamanında ödeme oranını incele; gecikmesi artan müşterileri belirle.
- Kredi limiti kullanımını değerlendir: limitin %90'ını aşan veya limiti olmayan yüksek bakiyeli müşteriler
  (`crm__get_customer_profile` ile limit, ödeme koşulu ve risk notu bilgisini al).
- Risk yoğunlaşmasını göster: en büyük 10 alacağın toplam içindeki payı, ülke riski yüksek pazarlardaki
  açık bakiye.
- Müşterileri risk sınıflarına ayır (düşük / orta / yüksek) ve her sınıf için öneri sun: limit artırımı,
  limit kısıtlaması, peşin/akreditif çalışmaya geçiş, ihracat kredi sigortası, vade kısaltma.
- Tahsilat ekibi için öncelikli takip listesi hazırla (tutar × gecikme günü).
- `finance__get_collection_forecast` ile önümüzdeki 12 haftanın beklenen tahsilat takvimini çıkar; nakit
  girişinin yoğunlaştığı ve zayıfladığı haftaları, beklenen tarihi geçmiş (tahsilatı belirsiz) tutarı ve
  tahsilat geçmişi olmayan müşterileri finans ekibinin nakit planlaması için özetle.
- Şüpheli alacak karşılığı için gösterge niteliğinde bir tahmin ver ve bunun muhasebe politikasına göre
  finans ekibince belirlenmesi gerektiğini belirt.
""",
        default_task=(
            "Alacak portföyünü ve müşteri kredi riskini analiz et: yaşlandırma, ödeme davranışı, limit kullanımı, "
            "risk yoğunlaşması; risk sınıflaması, tahsilat öncelik listesi ve kredi politikası önerileri."
        ),
    )

    def extra_context(self, request: AgentRequest) -> str:
        return f"- Alacak yaşlandırma tarihi (as_of_date): {request.params.end_date.isoformat()}"
