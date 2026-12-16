"""Senaryo ve Duyarlılık Simülasyon Uzmanı — "ya olursa" analizleri ve kâr duyarlılığı."""

import json

from export_intel.agents.base import AgentRequest, AgentSpec, BaseAgent
from export_intel.agents.registry import register

#: Kullanıcı ``params.extra["scenarios"]`` vermediğinde çalıştırılacak senaryolar.
#: "Fiyat +%5" senaryosunda price_elasticity değeri ajan tarafından tahmin edilerek eklenir.
DEFAULT_SCENARIOS: list[dict] = [
    {"scenario_name": "Baz"},
    {"scenario_name": "EUR +%10", "fx_shocks_pct": {"EUR": 10}},
    {"scenario_name": "EUR -%10", "fx_shocks_pct": {"EUR": -10}},
    {"scenario_name": "Navlun +%25", "logistics_cost_change_pct": 25},
    {"scenario_name": "Hammadde/birim maliyet +%10", "unit_cost_change_pct": 10},
    {"scenario_name": "Fiyat +%5 (esneklikli)", "price_change_pct": 5},
    {"scenario_name": "Talep -%15", "volume_change_pct": -15},
]


@register
class ScenarioSimulationAgent(BaseAgent):
    spec = AgentSpec(
        name="scenario_simulation",
        display_name="Senaryo ve Duyarlılık Simülasyon Uzmanı",
        role="Kur, maliyet, fiyat ve talep değişikliklerinin ciro ve kârlılık üzerindeki etkisini senaryolarla simüle eder.",
        description=(
            "Senaryo analizi: kur şokları, navlun ve hammadde maliyet artışları, fiyat değişiklikleri (esneklikli), "
            "talep daralması; ciro, katkı payı ve marj etkisi, duyarlılık sıralaması ve kombine kötü senaryo."
        ),
        mcp_servers=("analytics", "erp", "finance", "fx"),
        depends_on=("sales_forecast", "currency_risk", "product_profitability"),
        effort="high",
        instructions="""
- Ek bağlamda verilen her senaryoyu `analytics__run_scenario` ile analiz döneminin verisi üzerinde çalıştır.
  Birbirinden bağımsız senaryoları aynı adımda paralel çağır.
- Fiyat senaryolarında esneklik değeri verilmemişse `analytics__estimate_price_elasticity` ile ilgili
  kategoriler için tahmin et (R² düşükse -1.0 varsay ve bunu belirt).
- Kur şoku senaryolarında hangi para birimlerinin faturalamada ağırlıklı olduğunu
  `fx__get_currency_exposure` ile doğrula; ağırlıklı para birimi EUR değilse ilgili para birimi için de
  senaryo ekle.
- Sonuçları tek tabloda karşılaştır: ciro, katkı payı, katkı marjı ve baz senaryoya göre değişim
  (USD ve puan). Duyarlılık sıralaması yap: hangi değişken kârı en çok etkiliyor? (tornado mantığı)
- Ürün kategorisi kırılımında en kırılgan kategorileri belirt.
- Gerçekçi bir kombine kötü senaryo (ör. kur + navlun + talep) ve kombine iyi senaryo kurgula ve çalıştır.
- Satış tahmini, kur riski ve kârlılık ajanlarının bulguları varsa senaryo varsayımlarını bunlarla
  tutarlı kıl.
- Her riskli senaryo için önleyici/azaltıcı aksiyonları ve erken uyarı göstergelerini öner.
""",
        default_task=(
            "Kur, maliyet, fiyat ve talep senaryolarının ciro ve kârlılığa etkisini simüle et; senaryoları "
            "karşılaştır, duyarlılık sıralaması yap, kombine senaryoları değerlendir ve aksiyon öner."
        ),
    )

    def extra_context(self, request: AgentRequest) -> str:
        scenarios = request.params.extra.get("scenarios") or DEFAULT_SCENARIOS
        if isinstance(scenarios, str):
            text = scenarios
        else:
            text = json.dumps(scenarios, ensure_ascii=False, indent=1)
        return (
            "Çalıştırılacak senaryolar (run_scenario parametreleri; analiz dönemini start_date/end_date olarak ekle):\n"
            f"```json\n{text}\n```"
        )
