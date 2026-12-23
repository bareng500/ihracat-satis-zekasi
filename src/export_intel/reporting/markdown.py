"""Ajan sonuçlarını ve çalıştırma özetlerini Markdown'a dönüştürür."""

from __future__ import annotations

from export_intel.pricing import format_usd
from export_intel.schemas import AgentReport, AgentResult, RunOutcome, UsageStats

LEVEL_LABELS = {"high": "Yüksek", "medium": "Orta", "low": "Düşük"}
STATUS_LABELS = {
    "pending": "Bekliyor",
    "completed": "Tamamlandı",
    "unstructured": "Yapılandırılmamış yanıt",
    "max_iterations": "Araç bütçesi doldu",
    "budget_exceeded": "Harcama sınırı doldu",
    "refused": "Reddedildi",
    "failed": "Başarısız",
}
KIND_LABELS = {"agent": "Tek ajan", "workflow": "İş akışı", "question": "Soru"}


def cell(value: object) -> str:
    """Markdown tablo hücresi için metni güvenli hale getirir."""
    text = "" if value is None else str(value)
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", "<br>")


def format_number(value: float) -> str:
    if value != value:  # NaN
        return "-"
    if abs(value) >= 1000:
        return f"{value:,.0f}"
    if float(value).is_integer():
        return f"{value:.0f}"
    return f"{value:,.2f}"


def level(value: str) -> str:
    return LEVEL_LABELS.get(value, value)


def status(value: str) -> str:
    return STATUS_LABELS.get(value, value)


def cost_text(usage: UsageStats) -> str:
    """Tahmini maliyet; fiyatı bilinmeyen modeller varsa bunu belirtir."""
    if usage.unpriced_requests == 0:
        return format_usd(usage.cost_usd)
    missing = f"{usage.unpriced_requests} isteğin fiyatı bilinmiyor"
    if usage.unpriced_requests >= usage.requests:
        return f"hesaplanamadı ({missing}; llm.prices ile tanımlayın)"
    return f"{format_usd(usage.cost_usd)} + {missing} (llm.prices ile tanımlayın)"


def _table(headers: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(cell(item) for item in row) + " |" for row in rows]
    return "\n".join(lines)


def render_report_body(report: AgentReport, *, heading_level: int = 2) -> str:
    """Bir ajan raporunun gövdesi (başlık hariç)."""
    h = "#" * heading_level
    parts: list[str] = [report.executive_summary.strip()]

    if report.key_findings:
        parts.append(f"{h} Temel bulgular")
        parts.append(
            _table(
                ["Bulgu", "Kanıt", "Etki"],
                [[item.finding, item.evidence, level(item.impact)] for item in report.key_findings],
            )
        )

    if report.metrics:
        parts.append(f"{h} Metrikler")
        parts.append(
            _table(
                ["Metrik", "Değer", "Birim", "Dönem", "Yorum"],
                [
                    [item.name, format_number(item.value), item.unit, item.period, item.comment]
                    for item in report.metrics
                ],
            )
        )

    if report.recommendations:
        parts.append(f"{h} Öneriler")
        order = {"high": 0, "medium": 1, "low": 2}
        recommendations = sorted(report.recommendations, key=lambda item: order.get(item.priority, 3))
        parts.append(
            _table(
                ["Öncelik", "Aksiyon", "Gerekçe", "Sorumlu", "Beklenen etki"],
                [
                    [level(item.priority), item.action, item.rationale, item.owner, item.expected_impact]
                    for item in recommendations
                ],
            )
        )

    if report.risks:
        parts.append(f"{h} Riskler")
        parts.append("\n".join(f"- {risk}" for risk in report.risks))

    if report.data_gaps:
        parts.append(f"{h} Veri eksiklikleri")
        parts.append("\n".join(f"- {gap}" for gap in report.data_gaps))

    parts.append(f"_Güven düzeyi: {level(report.confidence)}_")

    if report.detailed_analysis_markdown.strip():
        parts.append(f"{h} Ayrıntılı analiz")
        parts.append(report.detailed_analysis_markdown.strip())

    return "\n\n".join(part for part in parts if part)


def render_agent_markdown(result: AgentResult) -> str:
    """Tek bir ajan sonucunun tam Markdown raporu."""
    title = result.report.title if result.report else result.display_name
    meta = [
        f"**Ajan:** {result.display_name} (`{result.agent}`)",
        f"**Durum:** {status(result.status)}",
        f"**Model:** {result.model}",
        f"**Tur / araç çağrısı:** {result.iterations} / {len(result.tool_calls)}",
    ]
    parts = [f"# {title}", "  \n".join(meta), f"**Görev:** {result.task}"]
    if result.error:
        parts.append(f"> **Hata:** {result.error}")
    if result.report:
        parts.append(render_report_body(result.report))
    return "\n\n".join(parts) + "\n"


def render_summary_markdown(outcome: RunOutcome) -> str:
    """Çalıştırmanın özet raporu (summary.md)."""
    params = outcome.params
    parts: list[str] = [f"# {outcome.title}"]

    info = [
        f"**Çalıştırma:** `{outcome.run_id}` ({KIND_LABELS.get(outcome.kind, outcome.kind)})",
        f"**Analiz dönemi:** {params.start_date.isoformat()} → {params.end_date.isoformat()}",
    ]
    if outcome.workflow:
        info.append(f"**İş akışı:** `{outcome.workflow}`")
    if params.countries:
        info.append(f"**Ülkeler:** {', '.join(params.countries)}")
    if params.product_categories:
        info.append(f"**Ürün kategorileri:** {', '.join(params.product_categories)}")
    if params.customer_ids:
        info.append(f"**Müşteriler:** {', '.join(params.customer_ids)}")
    parts.append("  \n".join(info))

    if outcome.question:
        parts.append(f"> **Soru:** {outcome.question}")
    if outcome.plan and outcome.plan.reasoning:
        parts.append(f"**Plan gerekçesi:** {outcome.plan.reasoning}")
    if outcome.interrupted:
        parts.append(f"> **Bu çalıştırma yarıda kaldı:** {outcome.interrupted}")
    if outcome.warnings:
        parts.append("\n".join(f"> **Uyarı:** {warning}  " for warning in outcome.warnings))

    final = outcome.final_result()
    if final is not None and final.report is not None:
        parts.append(f"## {final.report.title}")
        parts.append(render_report_body(final.report, heading_level=3))
    elif final is not None and final.error:
        parts.append(f"> **{final.display_name}:** {final.error}")

    parts.append("## Ajan durumları")
    parts.append(
        _table(
            ["Ajan", "Durum", "Tur", "Araç çağrısı", "Güven", "Rapor"],
            [
                [
                    f"{result.display_name} (`{result.agent}`)",
                    status(result.status),
                    result.iterations,
                    len(result.tool_calls),
                    level(result.report.confidence) if result.report else "-",
                    f"[{result.agent}.md](agents/{result.agent}.md)",
                ]
                for result in outcome.all_results()
            ],
        )
    )

    if final is None or final is not outcome.synthesis or final.report is None:
        # Sentez yoksa veya üretilemediyse her ajanın yönetici özetini listele.
        summaries = [
            f"### {result.display_name}\n\n{result.report.executive_summary.strip()}"
            for result in outcome.results.values()
            if result.report is not None and result is not final
        ]
        if summaries:
            parts.append("## Ajan özetleri")
            parts.extend(summaries)

    if outcome.failed_servers:
        parts.append("## Erişilemeyen MCP sunucuları")
        parts.append("\n".join(f"- `{name}`: {reason}" for name, reason in sorted(outcome.failed_servers.items())))

    usage = outcome.total_usage()
    parts.append(
        "## Kullanım\n\n"
        f"- İstek sayısı: {usage.requests}\n"
        f"- Girdi token: {usage.input_tokens:,} (önbellekten okunan: {usage.cache_read_input_tokens:,}, "
        f"önbelleğe yazılan: {usage.cache_creation_input_tokens:,})\n"
        f"- Çıktı token: {usage.output_tokens:,}\n"
        f"- Tahmini maliyet: {cost_text(usage)}"
    )
    return "\n\n".join(parts) + "\n"
