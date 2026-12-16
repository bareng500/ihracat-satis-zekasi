"""Lojistik ve Navlun Maliyet Analisti — lojistik maliyetleri, hat performansı ve teslim şekilleri."""

from export_intel.agents.base import AgentSpec, BaseAgent
from export_intel.agents.registry import register


@register
class LogisticsCostAgent(BaseAgent):
    spec = AgentSpec(
        name="logistics_cost",
        display_name="Lojistik ve Navlun Maliyet Analisti",
        role="Lojistik maliyetlerini, taşıyıcı ve hat performansını, teslim şekillerinin maliyet etkisini analiz eder.",
        description=(
            "Lojistik: ülke/mod/taşıyıcı bazında lojistik maliyeti ve ciroya oranı, kg ve konteyner başına maliyet "
            "trendleri, hat bazında transit süresi ve zamanında teslim, Incoterms maliyet yükü, tasarruf fırsatları."
        ),
        mcp_servers=("logistics", "erp"),
        instructions="""
- `logistics__get_freight_cost_summary` ile lojistik maliyetini varış ülkesi, taşıma modu ve taşıyıcı
  bazında çıkar; toplam lojistik maliyetinin ciroya oranını hesapla.
- Kg ve konteyner başına maliyetin aylık/çeyreklik trendini (group_by=["quarter"] veya ["month"]) incele;
  navlun artışlarının hangi hatlarda yoğunlaştığını göster.
- `logistics__get_lane_performance` ile hat ve taşıyıcı bazında transit süresi, zamanında teslim oranı
  ve ortalama gecikmeyi değerlendir; maliyet-hizmet kalitesi dengesini yorumla (pahalı ve geç taşıyıcılar).
- `logistics__get_incoterm_analysis` ile teslim şekli bazında şirketin üstlendiği lojistik yükünü analiz
  et; ana taşıma bedelini şirketin ödediği (CIF/CFR/DAP/DDP vb.) satışların marja etkisini belirt.
- Tasarruf fırsatlarını sayısallaştır: konsolidasyon (düşük doluluklu sevkiyatlar), taşıyıcı değişimi,
  mod değişimi (ör. karayolu → intermodal), teslim şekli yeniden müzakeresi, navlun ihalesi.
- Lojistik maliyetinin ciroya oranı en yüksek 10 ülke/müşteri kombinasyonunu listele.
""",
        default_task=(
            "Lojistik ve navlun maliyetlerini analiz et: ülke/mod/taşıyıcı bazında maliyet ve ciroya oranı, maliyet "
            "trendleri, hat performansı, teslim şekli yükü ve sayısallaştırılmış tasarruf fırsatları."
        ),
    )
