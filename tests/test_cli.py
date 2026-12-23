"""Komut satırı arayüzü testleri (Typer CliRunner ile, gerçek Claude/MCP bağlantısı olmadan)."""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
import typer
from conftest import CONFIG_DIR, make_outcome, make_result
from rich.console import Console
from typer.testing import CliRunner

import export_intel.orchestrator as orchestrator_package
from export_intel import __version__, cli
from export_intel.llm import LLMCredentialsError, LLMSetupError
from export_intel.orchestrator import PlanningError, PreflightError
from export_intel.reporting import ReportWriter

runner = CliRunner()


class Output:
    def __init__(self, result: Any, buffer: StringIO) -> None:
        self.exit_code = result.exit_code
        self.stdout = result.stdout
        self.console = buffer.getvalue()
        self.exception = result.exception

    @property
    def text(self) -> str:
        return self.console + self.stdout


@pytest.fixture
def invoke(monkeypatch: pytest.MonkeyPatch):
    def _invoke(*args: str) -> Output:
        buffer = StringIO()
        monkeypatch.setattr(cli, "console", Console(file=buffer, width=250, color_system=None, force_terminal=False))
        result = runner.invoke(cli.app, [str(arg) for arg in args])
        return Output(result, buffer)

    return _invoke


C = ("-c", str(CONFIG_DIR))


# ---------------------------------------------------------------------------
# Bilgi komutları
# ---------------------------------------------------------------------------


def test_version(invoke) -> None:
    output = invoke("--version")
    assert output.exit_code == 0
    assert f"export-intel {__version__}" in output.text


def test_agents_workflows_and_servers(invoke) -> None:
    output = invoke("agents", *C)
    assert output.exit_code == 0, output.text
    assert "Ajanlar (20)" in output.text and "scenario_simulation" in output.text

    output = invoke("workflows", *C)
    assert output.exit_code == 0
    assert "full_analysis" in output.text and "executive_summary" in output.text

    output = invoke("mcp-servers", *C)
    assert output.exit_code == 0
    assert "analytics" in output.text and "stdio" in output.text


def test_missing_config_dir_exits_with_2(invoke, tmp_path: Path) -> None:
    output = invoke("agents", "-c", tmp_path / "yok")
    assert output.exit_code == 2
    assert "Yapılandırma hatası" in output.text
    assert "export-intel init" in output.text


def test_init_command(invoke, tmp_path: Path) -> None:
    output = invoke("init", tmp_path / "proje")
    assert output.exit_code == 0, output.text
    assert (tmp_path / "proje" / "config" / "settings.yaml").is_file()
    assert output.text.count("Oluşturuldu:") == 4
    assert invoke("agents", "-c", tmp_path / "proje" / "config").exit_code == 0

    output = invoke("init", tmp_path / "proje")
    assert output.exit_code == 0
    assert "Oluşturuldu:" not in output.text and "değiştirilmedi" in output.text


def test_unknown_agent_in_settings_is_explained(invoke, tmp_path: Path) -> None:
    invoke("init", tmp_path)
    (tmp_path / "config" / "settings.yaml").write_text(
        "agents:\n  credit_rsk:\n    enabled: false\n", encoding="utf-8"
    )
    output = invoke("agents", "-c", tmp_path / "config")
    assert output.exit_code == 2
    assert "'credit_risk' mi demek istediniz" in output.text


# ---------------------------------------------------------------------------
# Veri komutları
# ---------------------------------------------------------------------------


def test_sample_data_and_validate(invoke, tmp_path: Path) -> None:
    target = tmp_path / "demo"
    output = invoke("sample-data", "--output", target, "--months", "12", "--end-month", "2026-06", "--seed", "3")
    assert output.exit_code == 0, output.text
    assert (target / "sales.csv").is_file()
    assert "2025-07 → 2026-06" in output.text
    assert "validate-data" in output.text

    output = invoke("sample-data", "--output", target)
    assert output.exit_code == 1
    assert "overwrite" in output.text.lower() or "mevcut" in output.text.lower()

    output = invoke("sample-data", "--output", target, "--months", "12", "--overwrite")
    assert output.exit_code == 0, output.text

    output = invoke("validate-data", "--data-dir", target, "--strict")
    assert output.exit_code == 0, output.text
    assert "Veri analize hazır." in output.text
    assert "0 hata" in output.text

    output = invoke("validate-data", "--data-dir", target, "--json")
    assert output.exit_code == 0
    payload = json.loads(output.stdout)
    assert payload["ok"] is True
    assert payload["error_count"] == 0
    assert len(payload["tables"]) == 18


@pytest.mark.parametrize(
    "args",
    [
        ("--format", "json"),
        ("--months", "3"),
        ("--end-month", "2026-13"),
    ],
)
def test_sample_data_parameter_errors(invoke, tmp_path: Path, args: tuple[str, ...]) -> None:
    output = invoke("sample-data", "--output", tmp_path / "x", *args)
    assert output.exit_code == 2


def test_validate_data_reports_problems(invoke, make_store, tmp_path: Path) -> None:
    store = make_store(
        {"sales": [{"invoice_id": "I1", "invoice_date": "2026-01-05", "customer_id": "C1", "product_id": "P1",
                    "country": "Almanya", "quantity": 0, "net_amount_usd": 100.0}]},
        activate=False,
    )
    output = invoke("validate-data", "--data-dir", store.data_dir)
    assert output.exit_code == 0, output.text  # yalnızca uyarı/bilgi
    assert "UYARI" in output.text
    output = invoke("validate-data", "--data-dir", store.data_dir, "--strict")
    assert output.exit_code == 1

    output = invoke("validate-data", "--data-dir", tmp_path / "olmayan")
    assert output.exit_code == 1
    assert "HATA" in output.text and "Veri dizini bulunamadı" in output.text


def test_kpi_command(invoke, sample_dir: Path) -> None:
    output = invoke("kpi", "--data-dir", sample_dir, "--top", "3")
    assert output.exit_code == 0, output.text
    for text in ("Gösterge panosu: 2025-12-01 →", "Net satış", "Brüt marj", "DSO", "En büyük pazarlar"):
        assert text in output.text
    assert "En büyük müşteriler" in output.text

    output = invoke(
        "kpi", "--data-dir", sample_dir, "--start", "2026-01-01", "--end", "2026-06-30", "--country", "Almanya", "--json"
    )
    assert output.exit_code == 0, output.text
    payload = json.loads(output.stdout)
    assert payload["period"] == {"start_date": "2026-01-01", "end_date": "2026-06-30"}
    assert payload["previous_period"] == {"start_date": "2025-01-01", "end_date": "2025-06-30"}
    assert payload["filters"]["countries"] == ["Almanya"]
    assert [row["country"] for row in payload["top_countries"]] == ["Almanya"]
    revenue = next(item for item in payload["kpis"] if item["key"] == "revenue_usd")
    assert revenue["value"] > 0 and revenue["unit"] == "USD"


@pytest.mark.parametrize(
    ("args", "exit_code"),
    [
        (("--start", "2026-01-01"), 2),
        (("--start", "2026-02-01", "--end", "2026-01-01"), 2),
        (("--start", "2026-13-01", "--end", "2026-12-31"), 2),
        (("--months", "0"), 2),
        (("--country", "Japonya"), 1),
    ],
)
def test_kpi_parameter_errors(invoke, sample_dir: Path, args: tuple[str, ...], exit_code: int) -> None:
    output = invoke("kpi", "--data-dir", sample_dir, *args)
    assert output.exit_code == exit_code, output.text


def test_kpi_without_sales_table(invoke, tmp_path: Path) -> None:
    output = invoke("kpi", "--data-dir", tmp_path)
    assert output.exit_code == 1
    assert "Göstergeler hesaplanamadı" in output.text and "sales" in output.text


# ---------------------------------------------------------------------------
# Rapor arşivi
# ---------------------------------------------------------------------------


def test_reports_command(invoke, tmp_path: Path) -> None:
    output = invoke("reports", "--reports-dir", tmp_path)
    assert output.exit_code == 0
    assert "Arşivde rapor yok" in output.text

    ReportWriter(tmp_path).write(
        make_outcome("20260101-000000-aaaaaa", [make_result("sales_performance")], title="[bold]Ocak[/bold] analizi")
    )
    output = invoke("reports", "--reports-dir", tmp_path)
    assert output.exit_code == 0, output.text
    assert "20260101-000000-aaaaaa" in output.text
    assert "[bold]Ocak[/bold] analizi" in output.text  # Rich işaretlemesi olarak yorumlanmaz
    assert "1 / 1" in output.text

    output = invoke("reports", "20260101-000000-aaaaaa", "--reports-dir", tmp_path)
    assert output.exit_code == 0
    assert "sales_performance raporu" in output.text

    output = invoke("reports", "../dışarı", "--reports-dir", tmp_path)
    assert output.exit_code == 1
    assert "Geçersiz" in output.text


# ---------------------------------------------------------------------------
# Analiz komutları (sahte orkestratör)
# ---------------------------------------------------------------------------


class FakeOrchestrator:
    calls: list[tuple[str, tuple, dict]] = []
    configs: list[Any] = []
    outcome: Any = None
    error: BaseException | None = None
    partial: Any = None

    def __init__(self, config: Any) -> None:
        FakeOrchestrator.configs.append(config)
        self.partial_outcome = FakeOrchestrator.partial

    async def __aenter__(self) -> FakeOrchestrator:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None

    async def _respond(self, method: str, *args: Any, **kwargs: Any) -> Any:
        FakeOrchestrator.calls.append((method, args, kwargs))
        if FakeOrchestrator.error is not None:
            raise FakeOrchestrator.error
        return FakeOrchestrator.outcome

    async def run_agent(self, *args: Any, **kwargs: Any) -> Any:
        return await self._respond("run_agent", *args, **kwargs)

    async def run_workflow(self, *args: Any, **kwargs: Any) -> Any:
        return await self._respond("run_workflow", *args, **kwargs)

    async def ask(self, *args: Any, **kwargs: Any) -> Any:
        return await self._respond("ask", *args, **kwargs)


@pytest.fixture
def fake_orchestrator(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    FakeOrchestrator.calls = []
    FakeOrchestrator.configs = []
    FakeOrchestrator.error = None
    FakeOrchestrator.partial = None
    FakeOrchestrator.outcome = make_outcome(
        "20260101-000000-aaaaaa",
        [make_result("sales_performance", title="Satış raporu")],
        kind="agent",
        output_dir=str(tmp_path / "out"),
    )
    monkeypatch.setattr(orchestrator_package, "Orchestrator", FakeOrchestrator)
    return FakeOrchestrator


def test_run_agent_passes_parameters(invoke, fake_orchestrator, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    output = invoke(
        "run", "sales_performance", *C,
        "--start", "2026-01-01", "--end", "2026-06-30",
        "--country", "Almanya", "--country", "Fransa",
        "--param", "horizon_months=12", "--param", "not=metin",
        "--task", "Özel görev", "--data-dir", "veri",
    )
    assert output.exit_code == 0, output.text
    method, args, kwargs = fake_orchestrator.calls[0]
    assert method == "run_agent"
    name, params = args
    assert name == "sales_performance"
    assert params.start_date.isoformat() == "2026-01-01"
    assert params.countries == ["Almanya", "Fransa"]
    assert params.extra == {"horizon_months": 12, "not": "metin"}
    assert kwargs == {"task": "Özel görev", "question": None}
    # Komut satırındaki göreli yollar çalışılan dizine göre çözülür.
    assert fake_orchestrator.configs[0].settings.data_dir == (tmp_path / "veri").resolve()
    assert "Satış raporu" in output.text
    assert "Tamamlandı" in output.text


def test_workflow_and_ask(invoke, fake_orchestrator) -> None:
    output = invoke("workflow", "monthly_review", *C)
    assert output.exit_code == 0, output.text
    method, args, _ = fake_orchestrator.calls[-1]
    assert method == "run_workflow" and args[0] == "monthly_review"
    months = (args[1].end_date.year - args[1].start_date.year) * 12 + args[1].end_date.month - args[1].start_date.month
    assert months == 11  # varsayılan: son 12 tam ay

    output = invoke("ask", "Satışlar neden düştü?", *C)
    assert output.exit_code == 0, output.text
    assert fake_orchestrator.calls[-1][0] == "ask"


@pytest.mark.parametrize(
    "args",
    [
        ("--start", "2026-01-01"),
        ("--start", "2026-13-01", "--end", "2026-12-31"),
        ("--start", "2026-06-01", "--end", "2026-01-01"),
        ("--param", "anahtarsiz"),
        ("--param", "=1"),
    ],
)
def test_run_parameter_errors(invoke, fake_orchestrator, args: tuple[str, ...]) -> None:
    output = invoke("run", "sales_performance", *C, *args)
    assert output.exit_code == 2
    assert fake_orchestrator.calls == []


def test_errors_are_reported(invoke, fake_orchestrator) -> None:
    fake_orchestrator.error = KeyError("Bilinmeyen veya devre dışı ajan: 'yok'")
    output = invoke("run", "yok", *C)
    assert output.exit_code == 2
    assert "Bilinmeyen veya devre dışı ajan" in output.text

    fake_orchestrator.error = PlanningError("Model isteği reddetti.")
    output = invoke("ask", "Soru", *C)
    assert output.exit_code == 1
    assert "Plan oluşturulamadı" in output.text


@pytest.mark.parametrize(
    ("error", "exit_code", "texts"),
    [
        (PreflightError("Veri dizininde tablo bulunamadı"), 2, ["Çalıştırma başlatılmadı", "tablo bulunamadı"]),
        (LLMCredentialsError("Kimlik bilgisi yok"), 1, ["Kimlik bilgisi yok", "ant auth login"]),
        (LLMSetupError("Bakiye yetersiz"), 1, ["Claude API hatası", "Bakiye yetersiz"]),
        (PermissionError("yazılamıyor"), 1, ["Dosya hatası", "yazılamıyor"]),
        (KeyboardInterrupt(), 130, ["İptal edildi"]),
    ],
)
def test_run_problems_are_explained(
    invoke, fake_orchestrator, error: BaseException, exit_code: int, texts: list[str]
) -> None:
    fake_orchestrator.error = error
    output = invoke("workflow", "monthly_review", *C)
    assert output.exit_code == exit_code, output.text
    for text in texts:
        assert text in output.text
    assert "raporu kaydedildi" not in output.text


def test_interrupted_run_points_to_the_saved_reports(invoke, fake_orchestrator, tmp_path: Path) -> None:
    fake_orchestrator.error = KeyboardInterrupt()
    fake_orchestrator.partial = make_outcome(
        "r",
        [make_result("sales_performance"), make_result("credit_risk", status="failed")],
        output_dir=str(tmp_path / "cikti"),
    )
    output = invoke("workflow", "monthly_review", *C)
    assert output.exit_code == 130
    assert "Tamamlanan 1 ajanın raporu kaydedildi" in output.text and "cikti" in output.text


def test_missing_synthesis_exits_with_1(invoke, fake_orchestrator) -> None:
    """Zamanlanmış betikler, yönetici raporunun üretilemediğini çıkış kodundan anlayabilmeli."""
    fake_orchestrator.outcome = make_outcome(
        "r",
        [make_result("sales_performance", title="Satış raporu")],
        synthesis=make_result("executive_summary", status="failed", error="Sentez yapılamadı"),
        warnings=["Harcama sınırı doldu"],
    )
    output = invoke("workflow", "monthly_review", *C)
    assert output.exit_code == 1
    assert "Satış raporu özeti." in output.text  # tamamlanan ajanların özetleri yine gösterilir
    assert "Uyarı: Harcama sınırı doldu" in output.text


def test_max_cost_option(invoke, fake_orchestrator) -> None:
    output = invoke("workflow", "monthly_review", *C, "--max-cost", "2.5")
    assert output.exit_code == 0, output.text
    assert fake_orchestrator.configs[0].settings.orchestrator.max_cost_usd == 2.5
    assert "Tahmini maliyet" in output.text
    assert invoke("workflow", "monthly_review", *C, "--max-cost", "0").exit_code == 2


def test_outcome_without_reports_exits_with_1(invoke, fake_orchestrator) -> None:
    fake_orchestrator.outcome = make_outcome(
        "r", [make_result("sales_performance", status="failed", error="[red]çöktü[/red]")], kind="agent"
    )
    output = invoke("run", "sales_performance", *C)
    assert output.exit_code == 1
    assert "[red]çöktü[/red]" in output.text  # hata metni kaçışlanarak yazdırılır


def test_question_and_titles_are_not_interpreted_as_markup(invoke, fake_orchestrator, tmp_path: Path) -> None:
    """Köşeli parantez içeren soru, analiz bittikten sonra çıktıyı çökertmemeli."""
    fake_orchestrator.outcome = make_outcome(
        "r",
        [make_result("sales_performance", title="Rapor [/] başlığı")],
        kind="question",
        title="Neden [/red] düştü?",
        output_dir=str(tmp_path / "[bold]cikti"),
    )
    output = invoke("ask", "Neden [/red] düştü?", *C)
    assert output.exit_code == 0, output.exception
    assert "Neden [/red] düştü?" in output.text
    assert "Rapor [/] başlığı" in output.text


# ---------------------------------------------------------------------------
# Güvenlik ve gizlilik
# ---------------------------------------------------------------------------


def _config_dir(tmp_path: Path, servers: str) -> Path:
    directory = tmp_path / "config"
    directory.mkdir()
    (directory / "settings.yaml").write_text("", encoding="utf-8")
    (directory / "workflows.yaml").write_text("", encoding="utf-8")
    (directory / "mcp_servers.yaml").write_text(servers, encoding="utf-8")
    return directory


def test_security_check(invoke, tmp_path: Path) -> None:
    paths = ("--data-dir", tmp_path / "veri", "--reports-dir", tmp_path / "rapor")
    output = invoke("security-check", *C, *paths, "--strict")
    assert output.exit_code == 0, output.text
    assert "0 hata, 0 uyarı" in output.text

    config = _config_dir(
        tmp_path,
        "servers:\n"
        "  uzak:\n"
        "    transport: http\n"
        "    url: http://mcp.example.com/mcp?token=degerbir\n"
        "    headers: {Authorization: Bearer degeriki}\n",
    )
    output = invoke("security-check", "-c", config, *paths)
    assert output.exit_code == 1
    assert "insecure-http" in output.text and "plaintext-secret" in output.text
    as_json = invoke("security-check", "-c", config, *paths, "--json")
    assert as_json.exit_code == 1
    assert json.loads(as_json.stdout)["error_count"] == 1
    listing = invoke("mcp-servers", "-c", config)
    for text in (output.text, as_json.text, listing.text):
        assert "degerbir" not in text and "degeriki" not in text  # gizli değerler yazdırılmaz


def test_create_token_command(invoke, tmp_path: Path) -> None:
    path = tmp_path / "erp.token"
    output = invoke("create-token", path)
    assert output.exit_code == 0, output.text
    token = path.read_text(encoding="utf-8").strip()
    assert len(token) > 30 and token not in output.text
    assert invoke("create-token", path).exit_code == 1
    assert path.read_text(encoding="utf-8").strip() == token


def test_pseudonyms_command(invoke, sample_dir: Path, tmp_path: Path) -> None:
    output = invoke("pseudonyms", "--data-dir", sample_dir)
    assert output.exit_code == 0, output.text
    assert "Temsilci-" in output.text
    rows = json.loads(invoke("pseudonyms", "--data-dir", sample_dir, "--json").stdout)
    assert {row["kind"] for row in rows} == {"sales_rep", "customer"}
    assert all(row["original"] for row in rows)

    output = invoke("pseudonyms", "--data-dir", tmp_path)
    assert output.exit_code == 0 and "bulunamadı" in output.text


def test_parse_extra() -> None:
    assert cli._parse_extra(["a=1", "b=[1, 2]", "c=metin", "d=", " e =true"]) == {
        "a": 1,
        "b": [1, 2],
        "c": "metin",
        "d": "",
        "e": True,
    }
    assert cli._parse_extra(None) == {}
    with pytest.raises(typer.BadParameter):
        cli._parse_extra(["x"])
