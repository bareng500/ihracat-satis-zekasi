"""Müşteri Segmentasyon Uzmanı — RFM segmentasyonu ve segment stratejileri."""

from export_intel.agents.base import AgentRequest, AgentSpec, BaseAgent
from export_intel.agents.registry import register


@register
class CustomerSegmentationAgent(BaseAgent):
    spec = AgentSpec(
        name="customer_segmentation",
        display_name="Müşteri Segmentasyon Uzmanı",
        role="Müşteri tabanını satın alma davranışına göre segmentlere ayırır ve her segment için strateji önerir.",
        description=(
            "Müşteri segmentasyonu: RFM skorları ve segmentleri, segment büyüklükleri ve ciro payları, segment "
            "profilleri (ülke, ürün karması, kanal), segmentler arası geçişler ve segmente özel aksiyonlar."
        ),
        mcp_servers=("crm", "erp", "analytics"),
        instructions="""
- `crm__get_rfm_metrics` ile analiz dönemi sonundaki RFM skorlarını ve segmentleri hesapla. Segment bazında
  müşteri sayısı, ciro payı, ortalama yenilik ve sıklığı raporla.
- Aynı aracı analiz dönemi başı için de çalıştırarak (as_of_date = dönem başı) segmentler arası geçişleri
  karşılaştır: hangi müşteriler "Şampiyonlar"dan "Risk Altında"ya düştü, hangileri yükseldi?
- Her segmentin profilini çıkar: ağırlıklı ülkeler, ürün kategorisi karması, satış kanalı ve müşteri tipi
  (`erp__get_sales_summary`, customer_ids filtresi ile).
- Ciro yoğunlaşmasını (`analytics__compute_concentration`, dimension="customer") değerlendir.
- `crm__get_cohort_retention` ile ilk sipariş dönemine göre kohortların elde tutma eğrisini çıkar: yeni
  kazanılan müşteriler kaçıncı dönemde düşüyor, son kohortlar eskilere göre daha mı iyi tutunuyor?
- Her segment için somut ve ölçülebilir bir strateji öner: Şampiyonlar → sadakat ve çapraz satış;
  Risk Altında / Kaybedilmemesi Gerekenler → proaktif ziyaret ve özel teklif; Yeni / Gelişen → onboarding;
  Kayıp / Uykuda → geri kazanım kampanyası veya kaynak ayırmama kararı.
- Segment başına sorumlu ekip ve takip edilecek KPI öner.
""",
        default_task=(
            "Müşteri tabanını RFM yöntemiyle segmentlere ayır; segment büyüklüklerini, profillerini ve dönem içi "
            "segment geçişlerini analiz et ve her segment için strateji öner."
        ),
    )

    def extra_context(self, request: AgentRequest) -> str:
        return (
            f"- RFM için dönem sonu (as_of_date): {request.params.end_date.isoformat()}\n"
            f"- Segment geçişi karşılaştırması için dönem başı: {request.params.start_date.isoformat()}"
        )
