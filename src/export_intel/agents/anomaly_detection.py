"""Anomali Tespit Uzmanı — olağandışı fiyat, iskonto, marj, hacim ve lojistik hareketleri."""

from export_intel.agents.base import AgentSpec, BaseAgent
from export_intel.agents.registry import register


@register
class AnomalyDetectionAgent(BaseAgent):
    spec = AgentSpec(
        name="anomaly_detection",
        display_name="Anomali Tespit Uzmanı",
        role="Satış, fiyat, iskonto, marj ve lojistik verilerindeki olağandışı hareketleri tespit eder; olası nedenlerini ve iş etkisini değerlendirir.",
        description=(
            "Anomali tespiti: olağandışı düşük fiyat veya yüksek iskontolu işlemler, negatif marjlı satışlar, "
            "aylık ciro sıçramaları/çöküşleri, beklenmedik navlun maliyetleri ve veri kalitesi sorunları."
        ),
        mcp_servers=("erp", "finance", "logistics", "analytics"),
        instructions="""
- `analytics__detect_anomalies` aracını farklı metrik ve seviyelerle çalıştır:
  * metric="unit_price_usd", level="transaction" → ürün normunun çok altında/üstünde fiyatlar,
  * metric="discount_rate_pct", level="transaction" → aşırı iskontolar,
  * metric="gross_margin_pct", level="transaction" → negatif veya olağandışı marjlar,
  * metric="revenue_usd", level="monthly" → ülke/kategori bazında aylık sıçrama ve çöküşler.
- Lojistik tarafında `logistics__get_shipments` ile kg başına maliyeti olağandışı yüksek sevkiyatları
  belirle.
- Bulunan anomalileri `erp__get_sales_transactions` ile ayrıntılandır (müşteri, temsilci, tarih).
- Her anomaliyi şu sınıflardan birine yerleştir: olası veri hatası (ör. birim/para birimi hatası),
  ticari karar (kampanya, stok eritme), olası politika ihlali (yetkisiz iskonto), dış etken.
- Anomalilerin toplam ciro ve marj etkisini sayısallaştır; en önemli 10 anomaliyi tablo halinde ver.
- Kontrol önerileri sun: iskonto onay eşikleri, fiyat koridoru kuralları, veri doğrulama kontrolleri.
- Anomalilerin mutlaka bir sorun olmadığını, inceleme gerektiren işaretler olduğunu belirt.
""",
        default_task=(
            "Satış, fiyat, iskonto, marj ve lojistik verilerinde anomali taraması yap; anomalileri sınıflandır, "
            "iş etkisini sayısallaştır ve kontrol önerileri sun."
        ),
    )
