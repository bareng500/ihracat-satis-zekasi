"""Satış Performans Analisti — geçmiş satış performansı, büyüme ve hedef gerçekleşmesi."""

from export_intel.agents._periods import comparison_context
from export_intel.agents.base import AgentRequest, AgentSpec, BaseAgent
from export_intel.agents.registry import register


@register
class SalesPerformanceAgent(BaseAgent):
    spec = AgentSpec(
        name="sales_performance",
        display_name="Satış Performans Analisti",
        role="İhracat satışlarının dönemsel performansını, büyüme dinamiklerini ve hedef gerçekleşmesini analiz eder.",
        description=(
            "Geçmiş satış performansı: ciro ve miktar, önceki dönem ve geçen yıla göre büyüme, fiyat-hacim-karma "
            "etkisi, ülke/ürün/müşteri/temsilci kırılımları, bütçe gerçekleşmesi ve ciro yoğunlaşması."
        ),
        mcp_servers=("erp", "finance", "analytics"),
        instructions="""
- Analize `erp__get_data_coverage` ile başla; verinin analiz dönemini kapsadığını doğrula.
- Toplam ciro, miktar, fatura ve aktif müşteri sayısını hesapla; analiz dönemini hem önceki eşdeğer dönemle
  hem de geçen yılın aynı dönemiyle `erp__compare_periods` kullanarak karşılaştır.
- Ciro değişimini fiyat etkisi, hacim etkisi ve karma (mix) etkisine ayrıştır; ürün düzeyinde (product_id)
  karşılaştırma yaparak fiyat/hacim etkilerini topla ve kalan farkı karma etkisi olarak yorumla.
- Ülke, ürün kategorisi, müşteri, satış kanalı ve satış temsilcisi kırılımlarında büyümeye en çok katkı
  veren ve en çok kayıp yaşanan 5'er kalemi belirle.
- Aylık trendi (`erp__get_sales_timeseries`) incele; kırılma noktalarını ve ivme değişimlerini işaretle.
- Bütçe/hedef gerçekleşmesini `finance__get_budget_vs_actual` ile ülke ve kategori bazında hesapla; büyük
  sapmaların olası nedenlerini verilerle açıkla.
- Ciro yoğunlaşmasını (`analytics__compute_concentration`) müşteri ve ülke boyutunda değerlendir; tek
  müşteriye/pazara bağımlılık riskini belirt.
- Öneriler; hangi pazar/ürün/müşteride ne yapılması gerektiğini ve beklenen ciro etkisini içermeli.
""",
        default_task=(
            "Analiz dönemi için ihracat satış performansını değerlendir: toplam ciro ve miktar, önceki dönem ve "
            "geçen yılın aynı dönemine göre büyüme, fiyat-hacim-karma etkisi, ülke/ürün/müşteri kırılımları, "
            "bütçe gerçekleşmesi ve ciro yoğunlaşması."
        ),
    )

    def extra_context(self, request: AgentRequest) -> str:
        return "Karşılaştırma dönemleri:\n" + comparison_context(request.params)
