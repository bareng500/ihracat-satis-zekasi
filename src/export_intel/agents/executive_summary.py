"""Yönetici Özeti Sentez Ajanı — uzman ajanların bulgularını yönetim raporunda birleştirir."""

from export_intel.agents.base import AgentRequest, AgentSpec, BaseAgent
from export_intel.agents.registry import register


@register
class ExecutiveSummaryAgent(BaseAgent):
    spec = AgentSpec(
        name="executive_summary",
        display_name="Yönetici Özeti ve Sentez Ajanı",
        role="Uzman ajanların raporlarını tek, tutarlı ve önceliklendirilmiş bir yönetim raporunda birleştirir.",
        description=(
            "Sentez: tüm ajan bulgularının birleştirilmesi, çelişkilerin çözülmesi, ana rakamların doğrulanması, "
            "önceki raporlarla karşılaştırma ve önceliklendirilmiş yönetim aksiyon listesi."
        ),
        mcp_servers=("reports", "erp"),
        category="sentez",
        effort="high",
        max_tool_iterations=10,
        instructions="""
- Kullanıcı mesajındaki "Diğer ajanların bulguları" bölümü ana girdindir. Yeni ayrıntılı analiz yapma;
  bulguları birleştir, önceliklendir ve yönetim diline çevir.
- Bir kullanıcı sorusu varsa raporun ilk cümlesinde bu soruyu doğrudan yanıtla.
- Raporda kullanacağın ana rakamları (toplam ciro, büyüme, brüt/katkı marjı) `erp__get_sales_summary` ve
  `erp__compare_periods` ile doğrula. Ajanlar arasında çelişen rakamlar varsa hangisinin doğru olduğunu
  belirle ve açıkla.
- `reports__get_latest_agent_report` ile (agent="executive_summary", exclude_run_id = bu çalıştırma) bir
  önceki yönetim raporuna bak; önceki dönemde önerilen aksiyonların durumu ve ana göstergelerdeki değişim
  hakkında kısa bir karşılaştırma yap. Önceki raporun `meta.params` içindeki filtreleri (ülke, kategori, müşteri)
  bu çalıştırmadan farklıysa rakamları karşılaştırma. Önceki rapor yoksa bunu belirt.
- Ajanların önerilerini birleştir, tekrarları ayıkla ve en fazla 10 aksiyonluk önceliklendirilmiş bir liste
  oluştur (etki × aciliyet). Her aksiyonda sorumlu birim ve beklenen etki olsun.
- `key_findings` en önemli 5-7 bulguyu içersin; her bulgunun `evidence` alanında kaynak ajanı belirt.
- Başarısız olan veya veri eksikliği bildiren ajanları `data_gaps` alanında listele.
- `detailed_analysis_markdown` şu bölümleri içersin: Genel Görünüm, Satış ve Büyüme, Kârlılık, Pazarlar ve
  Müşteriler, Riskler, Gelecek Dönem Beklentisi, Öncelikli Aksiyonlar.
""",
        default_task=(
            "Uzman ajanların raporlarını birleştirerek yönetim kurulu düzeyinde bir yönetici özeti hazırla: ana "
            "göstergeler, en önemli bulgular, riskler, gelecek dönem beklentisi ve önceliklendirilmiş aksiyonlar."
        ),
    )

    def extra_context(self, request: AgentRequest) -> str:
        lines = []
        if request.run_id:
            lines.append(f"- Bu çalıştırmanın kimliği (exclude_run_id): {request.run_id}")
        if request.upstream:
            lines.append(f"- Sentezlenecek ajan raporu sayısı: {len(request.upstream)}")
        else:
            lines.append(
                "- Bu çalıştırmada başka ajan raporu yok. `reports__list_reports` ve `reports__get_report_summary` "
                "ile en güncel raporları bulup bunları sentezle."
            )
        return "\n".join(lines)
