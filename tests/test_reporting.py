"""Markdown raporlama, rapor yazıcı ve rapor arşivi testleri."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest
from conftest import make_outcome, make_result, report_dict

from export_intel.reporting import (
    ReportWriter,
    build_manifest,
    list_runs,
    read_run_summary,
    render_agent_markdown,
    render_report_body,
    render_summary_markdown,
    run_directory,
    status_counts,
)
from export_intel.reporting.markdown import cell, cost_text, format_number
from export_intel.schemas import AgentReport, UsageStats


def test_cell_escapes_table_syntax() -> None:
    assert cell(None) == ""
    assert cell("a|b\nc\r\\d") == "a\\|b<br>c \\\\d"
    assert cell(12) == "12"


@pytest.mark.parametrize(
    ("value", "expected"),
    [(float("nan"), "-"), (1234567.8, "1,234,568"), (-2500, "-2,500"), (12.0, "12"), (12.346, "12.35"), (0.5, "0.50")],
)
def test_format_number(value: float, expected: str) -> None:
    assert format_number(value) == expected


def test_report_body_sections_and_recommendation_order() -> None:
    data = report_dict(
        recommendations=[
            {"action": "Aksiyon-A", "rationale": "r", "priority": "low", "owner": "o", "expected_impact": "e"},
            {"action": "Aksiyon-B", "rationale": "r", "priority": "high", "owner": "o", "expected_impact": "e"},
            {"action": "Aksiyon-C", "rationale": "r|x", "priority": "medium", "owner": "o", "expected_impact": "e"},
        ],
        data_gaps=["Maliyet verisi eksik"],
    )
    body = render_report_body(AgentReport.model_validate(data))
    for heading in ("## Temel bulgular", "## Metrikler", "## Öneriler", "## Riskler", "## Veri eksiklikleri",
                    "## Ayrıntılı analiz"):
        assert heading in body
    assert body.index("Aksiyon-B") < body.index("Aksiyon-C") < body.index("Aksiyon-A")
    assert "r\\|x" in body
    assert "1,250,000" in body
    assert "_Güven düzeyi: Orta_" in body
    assert "### Temel bulgular" in render_report_body(AgentReport.model_validate(data), heading_level=3)


def test_minimal_report_body() -> None:
    body = render_report_body(AgentReport(title="T", executive_summary="Özet", confidence="low"))
    assert body == "Özet\n\n_Güven düzeyi: Düşük_"


def test_agent_markdown_with_error() -> None:
    result = make_result("credit_risk", status="failed", error="Zaman aşımı")
    text = render_agent_markdown(result)
    assert text.startswith("# Credit Risk\n")
    assert "**Durum:** Başarısız" in text
    assert "> **Hata:** Zaman aşımı" in text


def test_summary_with_synthesis() -> None:
    outcome = make_outcome(
        "20260101-000000-aaaaaa",
        [make_result("sales_performance"), make_result("credit_risk", status="failed", error="Hata")],
        synthesis=make_result("executive_summary", title="Yönetici özeti"),
        failed_servers={"market": "bağlantı reddedildi"},
        question="Satışlar neden düştü?",
    )
    text = render_summary_markdown(outcome)
    assert text.startswith("# Test çalıştırması\n")
    assert "`20260101-000000-aaaaaa` (İş akışı)" in text
    assert "**İş akışı:** `monthly_review`" in text
    assert "> **Soru:** Satışlar neden düştü?" in text
    assert "## Yönetici özeti" in text
    assert "[credit_risk.md](agents/credit_risk.md)" in text
    assert "## Ajan özetleri" not in text
    assert "- `market`: bağlantı reddedildi" in text


def test_summary_without_synthesis_lists_agent_summaries() -> None:
    outcome = make_outcome("r", [make_result("sales_performance"), make_result("credit_risk")])
    text = render_summary_markdown(outcome)
    assert "## Ajan özetleri" in text
    assert "### Sales Performance" in text and "### Credit Risk" in text


def test_summary_of_an_incomplete_run() -> None:
    outcome = make_outcome(
        "r",
        [make_result("sales_performance"), make_result("credit_risk", status="failed", error="Hata")],
        synthesis=make_result("executive_summary", status="failed", error="Sentez yapılamadı"),
        interrupted="Çalıştırma iptal edildi.",
        warnings=["Harcama sınırı doldu"],
    )
    text = render_summary_markdown(outcome)
    assert "> **Bu çalıştırma yarıda kaldı:** Çalıştırma iptal edildi." in text
    assert "> **Uyarı:** Harcama sınırı doldu" in text
    assert "Sentez yapılamadı" in text
    assert "## Ajan özetleri" in text and "### Sales Performance" in text


def test_cost_text() -> None:
    assert cost_text(UsageStats(requests=2, cost_usd=1.5)) == "1.50 USD"
    assert "2 isteğin fiyatı bilinmiyor" in cost_text(UsageStats(requests=3, cost_usd=1.5, unpriced_requests=2))
    assert cost_text(UsageStats(requests=2, unpriced_requests=2)).startswith("hesaplanamadı")
    assert "- Tahmini maliyet: 0.00 USD" in render_summary_markdown(make_outcome("r", [make_result("credit_risk")]))


def test_writer_discards_only_empty_runs(tmp_path: Path) -> None:
    writer = ReportWriter(tmp_path / "reports")
    outcome = make_outcome("20260101-000000-aaaaaa", [])
    run_dir = writer.start(outcome)
    writer.discard(outcome)
    assert not run_dir.exists() and outcome.output_dir is None

    writer.start(outcome)
    writer.write_agent(outcome, make_result("sales_performance"))
    writer.discard(outcome)
    assert (run_dir / "agents" / "sales_performance.md").is_file()
    assert list_runs(tmp_path / "reports") == []  # run.json olmadan arşivde görünmez


def test_writer_creates_archive(tmp_path: Path) -> None:
    result = make_result("sales_performance", usage=UsageStats(requests=3, input_tokens=10))
    outcome = make_outcome("20260101-000000-aaaaaa", [result], kind="agent", connected_servers=["erp"])
    run_dir = ReportWriter(tmp_path).write(outcome)

    assert run_dir == tmp_path / outcome.run_id
    assert outcome.output_dir == str(run_dir)
    manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert manifest == json.loads(json.dumps(build_manifest(outcome), default=str))
    assert manifest["kind"] == "agent"
    assert manifest["params"]["start_date"] == "2026-01-01"
    assert manifest["agents"]["sales_performance"]["status"] == "completed"
    assert manifest["usage"]["requests"] == 3
    saved = json.loads((run_dir / "agents" / "sales_performance.json").read_text(encoding="utf-8"))
    assert saved["report"]["title"] == "sales_performance raporu"
    assert (run_dir / "agents" / "sales_performance.md").read_text(encoding="utf-8").startswith("# sales_performance")


def _write_runs(directory: Path) -> None:
    writer = ReportWriter(directory)
    writer.write(make_outcome("20260101-000000-aaaaaa", [make_result("sales_performance")], kind="agent"))
    writer.write(
        make_outcome(
            "20260201-000000-bbbbbb",
            [make_result("sales_performance"), make_result("credit_risk", status="failed")],
            synthesis=make_result("executive_summary"),
        )
    )


def test_list_runs_newest_first(tmp_path: Path) -> None:
    _write_runs(tmp_path)
    (tmp_path / "yarim").mkdir()  # run.json olmayan (tamamlanmamış) çalıştırma
    broken = tmp_path / "20260301-000000-cccccc"
    broken.mkdir()
    (broken / "run.json").write_text("{bozuk", encoding="utf-8")

    runs = list_runs(tmp_path)
    assert [run["run_id"] for run in runs] == ["20260201-000000-bbbbbb", "20260101-000000-aaaaaa"]
    assert runs[0]["path"] == str(tmp_path / "20260201-000000-bbbbbb")
    assert status_counts(runs[0]) == {"completed": 2, "failed": 1}
    assert [run["run_id"] for run in list_runs(tmp_path, limit=1)] == ["20260201-000000-bbbbbb"]
    assert list_runs(tmp_path / "olmayan") == []


def test_read_run_summary_and_validation(tmp_path: Path) -> None:
    _write_runs(tmp_path)
    assert read_run_summary(tmp_path, "20260101-000000-aaaaaa").startswith("# Test çalıştırması")
    assert run_directory(tmp_path, "20260101-000000-aaaaaa") == tmp_path / "20260101-000000-aaaaaa"
    for bad in ("..", "../x", "a/b", ".gizli", "a\\b", ""):
        with pytest.raises(ValueError, match="Geçersiz"):
            run_directory(tmp_path, bad)
    with pytest.raises(ValueError, match="Arşivde böyle bir çalıştırma yok"):
        read_run_summary(tmp_path, "20991231-000000-zzzzzz")
    (tmp_path / "20260101-000000-aaaaaa" / "summary.md").unlink()
    with pytest.raises(ValueError, match="summary.md"):
        read_run_summary(tmp_path, "20260101-000000-aaaaaa")


def test_status_counts_handles_missing_data() -> None:
    assert status_counts({}) == {}
    assert status_counts({"agents": {"a": None, "b": {"status": "completed"}}}) == {"unknown": 1, "completed": 1}


def test_writer_uses_private_permissions_and_leaves_no_temporary_files(tmp_path: Path) -> None:
    outcome = make_outcome("20260101-000000-aaaaaa", [make_result("sales_performance")])
    run_dir = ReportWriter(tmp_path / "reports").write(outcome)
    ReportWriter(tmp_path / "reports").write(outcome)  # aynı çalıştırma yeniden yazılabilir

    files = [path for path in run_dir.rglob("*") if path.is_file()]
    assert sorted(path.name for path in files) == [
        "run.json", "sales_performance.json", "sales_performance.md", "summary.md",
    ]
    if os.name != "nt":
        assert {stat.S_IMODE(path.stat().st_mode) for path in files} == {0o600}
        assert {stat.S_IMODE(path.stat().st_mode) for path in (run_dir, run_dir / "agents")} == {0o700}


@pytest.mark.parametrize("run_id", ["../disari", "..", "a/b", ""])
def test_writer_rejects_unsafe_names(tmp_path: Path, run_id: str) -> None:
    with pytest.raises(ValueError, match="Geçersiz"):
        ReportWriter(tmp_path / "reports").write(make_outcome(run_id, [make_result("sales_performance")]))
    assert list(tmp_path.iterdir()) == []
