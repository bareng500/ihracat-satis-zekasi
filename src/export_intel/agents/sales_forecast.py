"""Satış Tahmin Uzmanı — gelecek dönem satış tahmini ve yorumlanması."""

from datetime import timedelta

from export_intel.agents.base import AgentRequest, AgentSpec, BaseAgent
from export_intel.agents.registry import register


@register
class SalesForecastAgent(BaseAgent):
    spec = AgentSpec(
        name="sales_forecast",
        display_name="Satış Tahmin Uzmanı",
        role="Gelecek dönem ihracat satışlarını istatistiksel modeller, satış hunisi ve pazar verileriyle tahmin eder ve yorumlar.",
        description=(
            "Gelecek satış tahmini: toplam ve ülke/kategori bazında aylık-çeyreklik tahmin, güven aralıkları, "
            "baz/iyimser/kötümser senaryolar, satış hunisi ve pazar büyümesiyle çapraz kontrol."
        ),
        mcp_servers=("erp", "analytics", "crm", "market"),
        depends_on=("demand_seasonality",),
        effort="high",
        instructions="""
- İstatistiksel tahmini `analytics__forecast_sales` ile üret: önce toplam, sonra ülke ve ürün kategorisi
  kırılımında (en büyük gruplar). Seçilen yöntemi ve geri test MAPE değerini mutlaka raporla; MAPE > %25
  ise tahmin güvenilirliğini düşük olarak işaretle.
- Tahmin için geçmiş veriyi analiz döneminden daha uzun tut (mümkünse en az 24-36 ay): `start_date`
  parametresini boş bırakarak tüm geçmişi kullanabilirsin; `end_date` analiz döneminin sonu olmalı.
- İstatistiksel tahmini şu kaynaklarla çapraz kontrol et:
  * `crm__get_pipeline` (beklenen kapanış ayına göre ağırlıklı huni değeri),
  * `market__get_market_size` (hedef pazarların büyüme oranları),
  * Mevsimsellik ajanının bulguları (varsa).
- Üç senaryo oluştur: Baz (model tahmini + huni düzeltmesi), İyimser ve Kötümser. Her senaryonun
  varsayımlarını sayısal olarak yaz (ör. "Almanya'da %5 ek talep").
- Tahmin edilen her dönem için baz senaryo değerini `metrics` alanında dönem etiketiyle ver
  (ör. name="Tahmini ciro", period="2027-01").
- En büyük belirsizlik kaynaklarını (kur, tek müşteri bağımlılığı, pazar daralması vb.) belirt ve tahminin
  hangi göstergelerle takip edilmesi gerektiğini öner.
""",
        default_task=(
            "Analiz döneminin sonundan itibaren gelecek dönem ihracat satışlarını tahmin et: toplam ve ülke/kategori "
            "kırılımında aylık tahmin, güven aralıkları, baz/iyimser/kötümser senaryolar ve tahminin yorumu."
        ),
    )

    def extra_context(self, request: AgentRequest) -> str:
        horizon = int(request.params.extra.get("horizon_months", 6))
        first_month = request.params.end_date + timedelta(days=1)
        return (
            f"- Tahmin ufku: {horizon} ay (forecast_sales aracında horizon={horizon}).\n"
            f"- Tahminin ilk ayı: {first_month.strftime('%Y-%m')}."
        )
