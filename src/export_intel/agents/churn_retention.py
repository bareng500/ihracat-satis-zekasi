"""Müşteri Kayıp ve Elde Tutma Analisti — kayıp riski sinyalleri ve elde tutma aksiyonları."""

from export_intel.agents.base import AgentRequest, AgentSpec, BaseAgent
from export_intel.agents.registry import register


@register
class ChurnRetentionAgent(BaseAgent):
    spec = AgentSpec(
        name="churn_retention",
        display_name="Müşteri Kayıp ve Elde Tutma Analisti",
        role="Sipariş düşüşü, aktivite azalması ve ödeme davranışı sinyalleriyle müşteri kayıp riskini tespit eder ve elde tutma planı önerir.",
        description=(
            "Kayıp riski: sipariş trendi düşen veya duran müşteriler, risk altındaki ciro, ilişki aktivitesi "
            "azalan hesaplar, kayıp nedenleri hipotezleri ve müşteri bazında elde tutma aksiyonları."
        ),
        mcp_servers=("crm", "erp", "analytics"),
        depends_on=("customer_segmentation",),
        instructions="""
- `crm__get_order_trend_signals` ile son pencere ile önceki pencere arasında siparişi düşen, duran veya
  kaybolan müşterileri belirle; risk altındaki yıllık ciroyu hesapla.
- Riskli müşterilerin son ilişki aktivitelerini `crm__get_customer_activity` ile kontrol et: son ziyaret,
  şikâyet veya teklif kaybı kayıtları var mı?
- Riskli müşterilerin ürün karmasındaki değişimi (`erp__compare_periods`, customer_ids filtresiyle)
  inceleyerek kaybın tüm hesapta mı yoksa belirli ürünlerde mi olduğunu ayırt et (rakibe kısmi kayıp).
- Müşteri segmentasyonu ajanının bulguları varsa "Risk Altında" ve "Kaybedilmemesi Gerekenler"
  segmentleriyle çapraz kontrol yap.
- Yapısal kaybı ölçmek için `crm__get_cohort_retention` ile kohort bazında müşteri ve ciro elde tutma
  oranlarını incele; kaybın belirli bir kazanım dönemine (kohort) veya ilk yıla yoğunlaşıp yoğunlaşmadığını
  belirt. Ortalama eğriden (summary.average_curve) dönemsel kayıp oranını türet.
- Kayıp nedenleri için veriyle desteklenen hipotezler kur (fiyat, teslim performansı, kalite şikâyeti,
  müşterinin kendi pazarında daralma) ve hangisinin hangi müşteri için olası olduğunu belirt.
- En yüksek riskli ciroya sahip 10-15 müşteri için sorumlu temsilci, aksiyon ve son tarih içeren elde
  tutma planı öner. Aylık kayıp oranı ve elde tutma oranını KPI olarak ver.
""",
        default_task=(
            "Müşteri kayıp riskini analiz et: siparişi düşen/duran müşteriler, risk altındaki ciro, ilişki "
            "aktivitesi, olası kayıp nedenleri ve müşteri bazında elde tutma planı."
        ),
    )

    def extra_context(self, request: AgentRequest) -> str:
        window = int(request.params.extra.get("window_months", 6))
        return (
            f"- Sinyal tarihi (as_of_date): {request.params.end_date.isoformat()}\n"
            f"- Karşılaştırma penceresi: {window} ay (window_months={window})"
        )
