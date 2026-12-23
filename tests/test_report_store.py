"""Rapor arşivi MCP sunucusu (``reports``) araçlarının testleri."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import make_outcome, make_result

from export_intel.mcp_servers import _common as common
from export_intel.mcp_servers import report_store_server as reports
from export_intel.reporting import ReportWriter

OLD, NEW = "20260101-000000-aaaaaa", "20260201-000000-bbbbbb"


@pytest.fixture
def archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "reports"
    writer = ReportWriter(directory)
    writer.write(
        make_outcome(
            OLD,
            [make_result("sales_performance", title="Ocak satış raporu")],
            synthesis=make_result("executive_summary", title="Ocak yönetici özeti"),
        )
    )
    writer.write(
        make_outcome(
            NEW,
            [make_result("sales_performance", title="Şubat satış raporu"), make_result("credit_risk", status="failed")],
            kind="question",
            question="Alacak riski nedir?",
        )
    )
    monkeypatch.setattr(common, "_REPORTS_DIR", directory)
    return directory


def data(result: dict):
    json.dumps(result, allow_nan=False)
    return result["data"]


def test_list_reports(archive: Path) -> None:
    items = data(reports.list_reports())
    assert [item["run_id"] for item in items] == [NEW, OLD]
    assert items[1]["agents"] == ["executive_summary", "sales_performance"]
    assert [item["run_id"] for item in data(reports.list_reports(kind="question"))] == [NEW]
    assert [item["run_id"] for item in data(reports.list_reports(workflow="monthly_review"))] == [OLD]
    assert len(data(reports.list_reports(limit=1))) == 1
    # Yerel klasör yolu (kullanıcı adını içerebilir) modele gönderilmez.
    assert str(archive) not in json.dumps(reports.list_reports())


def test_list_reports_on_missing_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(common, "_REPORTS_DIR", tmp_path / "yok")
    assert data(reports.list_reports()) == []


def test_report_summary_and_agent_report(archive: Path) -> None:
    summary = data(reports.get_report_summary(OLD))
    assert summary["run"]["run_id"] == OLD
    assert summary["summary_markdown"].startswith("# Test çalıştırması")

    agent = data(reports.get_agent_report(NEW, "sales_performance"))
    assert agent["report"]["title"] == "Şubat satış raporu"
    assert set(agent) == set(reports._AGENT_FIELDS)
    with pytest.raises(ValueError, match="raporu yok"):
        reports.get_agent_report(OLD, "credit_risk")
    with pytest.raises(ValueError, match="Rapor bulunamadı"):
        reports.get_report_summary("20991231-000000-zzzzzz")


def test_latest_agent_report_skips_failed_and_excluded_runs(archive: Path) -> None:
    latest = reports.get_latest_agent_report("sales_performance")
    assert latest["meta"]["run_id"] == NEW
    assert latest["meta"]["params"]["start_date"] == "2026-01-01"  # karşılaştırılabilirliği model görebilsin
    previous = reports.get_latest_agent_report("sales_performance", exclude_run_id=NEW)
    assert previous["data"]["report"]["title"] == "Ocak satış raporu"
    # Başarısız (raporsuz) sonuçlar atlanır.
    missing = reports.get_latest_agent_report("credit_risk")
    assert missing["data"] is None
    assert missing["meta"]["notes"]


def test_search_reports(archive: Path) -> None:
    matches = data(reports.search_reports("şubat"))
    assert matches and all(match["run_id"] == NEW for match in matches)
    assert {"run_id", "file", "line", "context"} <= set(matches[0])
    assert len(data(reports.search_reports("rapor", limit=2))) == 2
    assert data(reports.search_reports("bulunmayan-kelime")) == []


@pytest.mark.parametrize("name", ["..", ".", "../reports", "a/b", "..\\x", ".gizli", "", "a\n"])
def test_path_traversal_is_rejected(archive: Path, name: str) -> None:
    with pytest.raises(ValueError, match="Geçersiz"):
        reports.get_report_summary(name)
    with pytest.raises(ValueError, match="Geçersiz"):
        reports.get_agent_report(OLD, name)
    with pytest.raises(ValueError, match="Geçersiz"):
        reports.get_latest_agent_report(name)


@pytest.mark.parametrize("keyword", ["", "  ", "a", "x" * 201])
def test_search_requires_a_meaningful_keyword(archive: Path, keyword: str) -> None:
    with pytest.raises(ValueError, match="Anahtar kelime"):
        reports.search_reports(keyword)


def test_limits_are_clamped(archive: Path) -> None:
    assert len(data(reports.list_reports(limit=-5))) == 1
    assert len(data(reports.list_reports(limit=10**9))) == 2
    assert len(data(reports.search_reports("rapor", limit=0))) == 1


def test_broken_runs_do_not_break_the_archive(archive: Path) -> None:
    broken = archive / "20260301-000000-cccccc"
    (broken / "agents").mkdir(parents=True)
    (broken / "run.json").write_text("{bozuk", encoding="utf-8")
    (broken / "agents" / "sales_performance.json").write_text("{bozuk", encoding="utf-8")
    assert [item["run_id"] for item in data(reports.list_reports())] == [NEW, OLD]
    assert reports.get_latest_agent_report("sales_performance")["meta"]["run_id"] == NEW


def test_links_and_oversized_files_are_not_read(
    archive: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "disari"
    outside.mkdir()
    (outside / "run.json").write_text('{"run_id": "disari"}', encoding="utf-8")
    (outside / "not.md").write_text("arsiv-disi-icerik", encoding="utf-8")
    try:
        (archive / "20260401-000000-dddddd").symlink_to(outside, target_is_directory=True)
        (archive / NEW / "agents" / "baglanti.md").symlink_to(outside / "not.md")
    except OSError:
        pytest.skip("Bu ortamda sembolik bağlantı oluşturulamıyor")
    assert [item["run_id"] for item in data(reports.list_reports())] == [NEW, OLD]
    with pytest.raises(ValueError, match="Rapor bulunamadı"):
        reports.get_report_summary("20260401-000000-dddddd")
    assert data(reports.search_reports("arsiv-disi-icerik")) == []

    monkeypatch.setattr("export_intel.reporting.archive.MAX_REPORT_FILE_BYTES", 10)
    with pytest.raises(ValueError, match="çok büyük"):
        reports.get_report_summary(NEW)
