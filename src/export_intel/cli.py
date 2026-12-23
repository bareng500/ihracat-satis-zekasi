"""Komut satırı arayüzü: ``export-intel``.

Örnekler::

    export-intel init
    export-intel sample-data --output data
    export-intel validate-data
    export-intel kpi --months 12
    export-intel agents
    export-intel run product_profitability --start 2026-01-01 --end 2026-06-30
    export-intel workflow monthly_review --country Almanya --country Fransa
    export-intel ask "Gelecek çeyrekte hangi ürünlerde marj baskısı bekleniyor?"
    export-intel reports
    export-intel security-check
"""

import asyncio
import json
import logging
import sys
from collections.abc import Awaitable, Callable
from datetime import date
from pathlib import Path
from typing import Annotated, Any, List, Optional

import anthropic
import typer
from rich.console import Console
from rich.logging import RichHandler
from rich.markdown import Markdown
from rich.markup import escape
from rich.table import Table

from export_intel import __version__
from export_intel.config import AppConfig, ConfigError, load_config
from export_intel.llm import LLMCredentialsError, LLMError
from export_intel.pricing import BudgetError
from export_intel.schemas import AgentResult, AnalysisParams, RunOutcome
from export_intel.security import redact_url

app = typer.Typer(
    name="export-intel",
    help="İhracat Satış Zekâsı — satış, kârlılık, tahmin ve pazar analizi yapan çoklu yapay zekâ ajanı platformu.",
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode="rich",
)
console = Console()

STATUS_STYLES = {
    "completed": "green",
    "unstructured": "yellow",
    "max_iterations": "yellow",
    "budget_exceeded": "yellow",
    "refused": "red",
    "failed": "red",
    "pending": "dim",
}

# ---------------------------------------------------------------------------
# Ortak seçenekler
# ---------------------------------------------------------------------------

ConfigDirOption = Annotated[
    Path,
    typer.Option("--config-dir", "-c", help="Yapılandırma dizini (settings.yaml, mcp_servers.yaml, workflows.yaml)."),
]
DataDirOption = Annotated[
    Optional[Path], typer.Option("--data-dir", help="Veri dizini; settings.yaml'daki data_dir değerinin yerine geçer.")
]
ReportsDirOption = Annotated[
    Optional[Path],
    typer.Option("--reports-dir", help="Rapor dizini; settings.yaml'daki reports_dir değerinin yerine geçer."),
]
StartOption = Annotated[Optional[str], typer.Option("--start", "-s", help="Analiz başlangıç tarihi (YYYY-AA-GG).")]
EndOption = Annotated[Optional[str], typer.Option("--end", "-e", help="Analiz bitiş tarihi (YYYY-AA-GG).")]
CountryOption = Annotated[Optional[List[str]], typer.Option("--country", help="Ülke filtresi (tekrarlanabilir).")]
CategoryOption = Annotated[
    Optional[List[str]], typer.Option("--category", help="Ürün kategorisi filtresi (tekrarlanabilir).")
]
CustomerOption = Annotated[
    Optional[List[str]], typer.Option("--customer", help="Müşteri kimliği filtresi (tekrarlanabilir).")
]
ParamOption = Annotated[
    Optional[List[str]],
    typer.Option(
        "--param",
        "-p",
        help="Ajanlara ek parametre: anahtar=değer. Değer JSON olarak yorumlanır (ör. horizon_months=12). Tekrarlanabilir.",
    ),
]
MaxCostOption = Annotated[
    Optional[float],
    typer.Option(
        "--max-cost",
        help="Bu çalıştırma için tahmini harcama sınırı (USD); settings.yaml'daki orchestrator.max_cost_usd yerine geçer.",
    ),
]
VerboseOption = Annotated[bool, typer.Option("--verbose", "-v", help="Ayrıntılı günlük çıktısı.")]


CREDENTIALS_HINT = (
    "`ant auth login` ile oturum açın veya ANTHROPIC_API_KEY değişkenini tanımlayın "
    "(kurulum: README → Kurulum)."
)

# ---------------------------------------------------------------------------
# Yardımcılar
# ---------------------------------------------------------------------------


def _setup_logging(level: str, verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else getattr(logging, level.upper(), logging.INFO),
        format="%(message)s",
        handlers=[RichHandler(console=console, rich_tracebacks=True, show_path=False)],
        force=True,
    )
    for noisy in ("httpx", "httpx2", "httpcore", "anthropic", "mcp"):
        logging.getLogger(noisy).setLevel(logging.INFO if verbose else logging.WARNING)


def _ensure_utf8_output() -> None:
    """Çıktı UTF-8 değilse (ör. Windows'ta dosyaya yönlendirme) Türkçe karakterlerde hata almamak için
    standart çıktıları UTF-8'e çevirir."""
    for stream in (sys.stdout, sys.stderr):
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        if encoding != "utf8" and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):  # pragma: no cover - yeniden yapılandırılamayan akışlar
                pass


def _cli_path(path: Optional[Path]) -> Optional[Path]:
    """Komut satırında verilen göreli yolları, yapılandırma dizinine değil çalışılan dizine göre çözer."""
    return path.expanduser().resolve() if path is not None else None


def _load(config_dir: Path, data_dir: Optional[Path], reports_dir: Optional[Path], verbose: bool = False) -> AppConfig:
    try:
        config = load_config(config_dir, data_dir=_cli_path(data_dir), reports_dir=_cli_path(reports_dir))
    except (FileNotFoundError, ValueError) as exc:
        console.print(f"[red]Yapılandırma hatası:[/red] {escape(str(exc))}")
        raise typer.Exit(2) from exc
    _setup_logging(config.settings.log_level, verbose)
    return config


def _parse_date(value: str, option: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise typer.BadParameter(f"Geçersiz tarih: {value!r} (beklenen biçim YYYY-AA-GG)", param_hint=option) from exc


def _parse_extra(items: Optional[List[str]]) -> dict:
    extra: dict = {}
    for item in items or []:
        key, sep, raw = item.partition("=")
        if not sep or not key.strip():
            raise typer.BadParameter(f"Geçersiz parametre: {item!r} (beklenen biçim anahtar=değer)", param_hint="--param")
        try:
            extra[key.strip()] = json.loads(raw)
        except json.JSONDecodeError:
            extra[key.strip()] = raw
    return extra


def _limit_cost(config: AppConfig, max_cost: Optional[float]) -> None:
    if max_cost is None:
        return
    if not max_cost > 0:
        raise typer.BadParameter("Harcama sınırı sıfırdan büyük olmalıdır.", param_hint="--max-cost")
    config.settings.orchestrator.max_cost_usd = max_cost


def _build_params(
    config: AppConfig,
    start: Optional[str],
    end: Optional[str],
    countries: Optional[List[str]],
    categories: Optional[List[str]],
    customers: Optional[List[str]],
    params: Optional[List[str]],
) -> AnalysisParams:
    filters = {
        "countries": list(countries or []),
        "product_categories": list(categories or []),
        "customer_ids": list(customers or []),
        "extra": _parse_extra(params),
    }
    if start is None and end is None:
        return AnalysisParams.last_months(config.settings.orchestrator.default_lookback_months, **filters)
    if start is None or end is None:
        raise typer.BadParameter("--start ve --end birlikte verilmelidir.", param_hint="--start/--end")
    start_date, end_date = _parse_date(start, "--start"), _parse_date(end, "--end")
    if start_date > end_date:
        raise typer.BadParameter("Başlangıç tarihi bitiş tarihinden sonra olamaz.", param_hint="--start/--end")
    return AnalysisParams(start_date=start_date, end_date=end_date, **filters)


def _execute(config: AppConfig, runner: Callable[[Any], Awaitable[RunOutcome]]) -> RunOutcome:
    """Orkestratörü açar, ``runner(orchestrator)`` çağrısını yürütür ve hataları kullanıcıya uygun biçimde raporlar."""
    from export_intel.mcp_client.manager import MCPConnectionError
    from export_intel.orchestrator import Orchestrator, PlanningError, PreflightError

    created: list[Any] = []

    async def main() -> RunOutcome:
        async with Orchestrator(config) as orchestrator:
            created.append(orchestrator)
            return await runner(orchestrator)

    def fail(message: str, code: int = 1) -> typer.Exit:
        console.print(message)
        partial = getattr(created[0], "partial_outcome", None) if created else None
        if partial is not None:
            if count := sum(1 for result in partial.all_results() if result.has_report):
                console.print(f"Tamamlanan {count} ajanın raporu kaydedildi: [bold]{escape(str(partial.output_dir))}[/bold]")
            if partial.total_usage().requests:
                console.print(f"O ana kadarki kullanım: {_usage_text(partial)}")
        return typer.Exit(code)

    try:
        with console.status("[bold]Ajanlar çalışıyor...[/bold]", spinner="dots"):
            return asyncio.run(main())
    except KeyError as exc:
        raise fail(f"[red]{escape(str(exc.args[0] if exc.args else exc))}[/red]", 2) from exc
    except (ConfigError, PreflightError, BudgetError) as exc:
        raise fail(f"[red]Çalıştırma başlatılmadı:[/red] {escape(str(exc))}", 2) from exc
    except PlanningError as exc:
        raise fail(f"[red]Plan oluşturulamadı:[/red] {escape(str(exc))}") from exc
    except LLMCredentialsError as exc:
        raise fail(f"[red]{escape(str(exc))}[/red]\n{CREDENTIALS_HINT}") from exc
    except (LLMError, anthropic.AnthropicError) as exc:
        raise fail(f"[red]Claude API hatası:[/red] {escape(str(exc))}") from exc
    except MCPConnectionError as exc:
        raise fail(f"[red]Veri sunucularına bağlanılamadı:[/red] {escape(str(exc))}") from exc
    except OSError as exc:
        raise fail(f"[red]Dosya hatası:[/red] {escape(str(exc))}") from exc
    except (KeyboardInterrupt, asyncio.CancelledError) as exc:
        raise fail("[yellow]İptal edildi.[/yellow]", 130) from exc


def _usage_text(outcome: RunOutcome) -> str:
    from export_intel.reporting.markdown import cost_text

    usage = outcome.total_usage()
    return (
        f"İstek: {usage.requests} · Girdi token: {usage.input_tokens:,} "
        f"(önbellek: {usage.cache_read_input_tokens:,}) · Çıktı token: {usage.output_tokens:,} · "
        f"Tahmini maliyet: {escape(cost_text(usage))}"
    )


def _duration(result: AgentResult) -> str:
    if result.started_at is None or result.finished_at is None:
        return "-"
    seconds = int((result.finished_at - result.started_at).total_seconds())
    return f"{seconds // 60}:{seconds % 60:02d}"


def _print_outcome(outcome: RunOutcome) -> None:
    from export_intel.reporting.markdown import level, render_report_body, status

    table = Table(title=f"{escape(outcome.title)}  [dim]({escape(outcome.run_id)})[/dim]", show_lines=False)
    table.add_column("Ajan")
    table.add_column("Durum")
    table.add_column("Tur", justify="right")
    table.add_column("Araç çağrısı", justify="right")
    table.add_column("Güven")
    table.add_column("Süre", justify="right")
    for result in outcome.all_results():
        style = STATUS_STYLES.get(result.status, "")
        table.add_row(
            escape(result.display_name),
            f"[{style}]{status(result.status)}[/{style}]" if style else status(result.status),
            str(result.iterations),
            str(len(result.tool_calls)),
            level(result.report.confidence) if result.report else "-",
            _duration(result),
        )
    console.print(table)

    if outcome.interrupted:
        console.print(f"[red]Çalıştırma yarıda kaldı:[/red] {escape(outcome.interrupted)}")
    for warning in outcome.warnings:
        console.print(f"[yellow]Uyarı:[/yellow] {escape(warning)}")
    for name, reason in sorted(outcome.failed_servers.items()):
        console.print(f"[yellow]Uyarı:[/yellow] '{escape(name)}' MCP sunucusuna bağlanılamadı: {escape(reason)}")
    for result in outcome.all_results():
        if result.error:
            console.print(f"[red]{escape(result.display_name)}:[/red] {escape(result.error)}")

    final = outcome.final_result()
    if final is not None and final.report is not None:
        console.rule(escape(final.report.title))
        console.print(Markdown(render_report_body(final.report)))
    else:
        for result in outcome.results.values():
            if result.report is not None:
                console.rule(escape(result.display_name))
                console.print(Markdown(result.report.executive_summary))

    console.rule()
    console.print(_usage_text(outcome))
    console.print(f"Raporlar: [bold]{escape(str(outcome.output_dir))}[/bold]")

    # Beklenen ana sonuç (sentez veya tek ajanın raporu) yoksa betikler bunu çıkış kodundan anlayabilmeli.
    if outcome.interrupted or not outcome.has_reports or (final is not None and final.report is None):
        raise typer.Exit(1)


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"export-intel {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        Optional[bool],
        typer.Option("--version", callback=_version_callback, is_eager=True, help="Sürümü gösterir."),
    ] = None,
) -> None:
    """İhracat Satış Zekâsı komut satırı arayüzü."""
    _ensure_utf8_output()


# ---------------------------------------------------------------------------
# Bilgi komutları
# ---------------------------------------------------------------------------


@app.command("agents")
def list_agents(config_dir: ConfigDirOption = Path("config")) -> None:
    """Kullanılabilir ajanları listeler."""
    from export_intel.agents.registry import AgentRegistry

    config = _load(config_dir, None, None)
    try:
        registry = AgentRegistry.default(config.settings)
    except ConfigError as exc:
        console.print(f"[red]Yapılandırma hatası:[/red] {escape(str(exc))}")
        raise typer.Exit(2) from exc
    table = Table(title=f"Ajanlar ({len(registry)})")
    table.add_column("Ad", style="bold cyan")
    table.add_column("Görünen ad")
    table.add_column("MCP sunucuları")
    table.add_column("Bağımlılıklar")
    table.add_column("Kategori")
    for spec in registry.specs():
        table.add_row(
            spec.name,
            spec.display_name,
            ", ".join(spec.mcp_servers),
            ", ".join(spec.depends_on) or "-",
            spec.category,
        )
    console.print(table)


@app.command("workflows")
def list_workflows(config_dir: ConfigDirOption = Path("config")) -> None:
    """Hazır iş akışlarını listeler."""
    config = _load(config_dir, None, None)
    table = Table(title="İş akışları")
    table.add_column("Ad", style="bold cyan")
    table.add_column("Başlık")
    table.add_column("Ajanlar")
    table.add_column("Sentez")
    for workflow in config.workflows.values():
        table.add_row(
            workflow.name,
            workflow.title,
            ", ".join(step.agent for step in workflow.steps),
            workflow.synthesizer or "-",
        )
    console.print(table)


@app.command("mcp-servers")
def list_mcp_servers(config_dir: ConfigDirOption = Path("config")) -> None:
    """Yapılandırılmış MCP sunucularını listeler."""
    config = _load(config_dir, None, None)
    table = Table(title="MCP sunucuları")
    table.add_column("Ad", style="bold cyan")
    table.add_column("Aktarım")
    table.add_column("Başlatma / adres")
    table.add_column("Etkin")
    table.add_column("Açıklama")
    for server in config.mcp_servers.values():
        if server.transport == "http":
            target = redact_url(server.url or "")  # sorgu parametrelerindeki olası gizli bilgiler gösterilmez
        else:
            target = " ".join([server.command or "", *server.args])
        table.add_row(
            escape(server.name),
            server.transport,
            escape(target),
            "evet" if server.enabled else "hayır",
            escape(server.description),
        )
    console.print(table)


@app.command("mcp-tools")
def list_mcp_tools(
    server: Annotated[Optional[List[str]], typer.Option("--server", help="Yalnızca bu sunucu(lar).")] = None,
    config_dir: ConfigDirOption = Path("config"),
    data_dir: DataDirOption = None,
    reports_dir: ReportsDirOption = None,
    verbose: VerboseOption = False,
) -> None:
    """MCP sunucularına bağlanır ve ajanların kullanabileceği araçları listeler."""
    from export_intel.mcp_client.manager import MCPConnectionManager

    config = _load(config_dir, data_dir, reports_dir, verbose)
    settings = config.settings

    async def collect() -> tuple[list, dict[str, str]]:
        async with MCPConnectionManager(
            config.mcp_servers,
            data_dir=settings.data_dir,
            reports_dir=settings.reports_dir,
            max_result_chars=settings.agent_defaults.max_tool_result_chars,
            privacy_args=settings.privacy.server_args(),
        ) as mcp:
            await mcp.connect(server or None)
            return mcp.bindings(), mcp.failed_servers

    with console.status("MCP sunucularına bağlanılıyor..."):
        bindings, failed = asyncio.run(collect())

    table = Table(title=f"MCP araçları ({len(bindings)})")
    table.add_column("Sunucu", style="bold cyan")
    table.add_column("Araç (ajanların gördüğü ad)")
    table.add_column("Açıklama")
    for binding in bindings:
        summary = (binding.description or "").strip().splitlines()
        table.add_row(escape(binding.server), escape(binding.qualified_name), escape(summary[0]) if summary else "")
    console.print(table)
    for name, reason in sorted(failed.items()):
        console.print(f"[yellow]Uyarı:[/yellow] '{escape(name)}' sunucusuna bağlanılamadı: {escape(reason)}")


# ---------------------------------------------------------------------------
# Analiz komutları
# ---------------------------------------------------------------------------


@app.command("run")
def run_agent(
    agent: Annotated[str, typer.Argument(help="Çalıştırılacak ajanın adı (bkz. `export-intel agents`).")],
    task: Annotated[Optional[str], typer.Option("--task", "-t", help="Ajanın varsayılan görevinin yerine geçer.")] = None,
    question: Annotated[Optional[str], typer.Option("--question", "-q", help="Ajanın yanıtlaması istenen soru.")] = None,
    start: StartOption = None,
    end: EndOption = None,
    country: CountryOption = None,
    category: CategoryOption = None,
    customer: CustomerOption = None,
    param: ParamOption = None,
    config_dir: ConfigDirOption = Path("config"),
    data_dir: DataDirOption = None,
    reports_dir: ReportsDirOption = None,
    max_cost: MaxCostOption = None,
    verbose: VerboseOption = False,
) -> None:
    """Tek bir uzman ajanı çalıştırır."""
    config = _load(config_dir, data_dir, reports_dir, verbose)
    _limit_cost(config, max_cost)
    params = _build_params(config, start, end, country, category, customer, param)
    outcome = _execute(config, lambda orchestrator: orchestrator.run_agent(agent, params, task=task, question=question))
    _print_outcome(outcome)


@app.command("workflow")
def run_workflow(
    name: Annotated[str, typer.Argument(help="İş akışının adı (bkz. `export-intel workflows`).")],
    start: StartOption = None,
    end: EndOption = None,
    country: CountryOption = None,
    category: CategoryOption = None,
    customer: CustomerOption = None,
    param: ParamOption = None,
    config_dir: ConfigDirOption = Path("config"),
    data_dir: DataDirOption = None,
    reports_dir: ReportsDirOption = None,
    max_cost: MaxCostOption = None,
    verbose: VerboseOption = False,
) -> None:
    """Hazır bir iş akışını (birden fazla ajan + sentez) çalıştırır."""
    config = _load(config_dir, data_dir, reports_dir, verbose)
    _limit_cost(config, max_cost)
    params = _build_params(config, start, end, country, category, customer, param)
    outcome = _execute(config, lambda orchestrator: orchestrator.run_workflow(name, params))
    _print_outcome(outcome)


@app.command("ask")
def ask(
    question: Annotated[str, typer.Argument(help="Serbest metin soru.")],
    start: StartOption = None,
    end: EndOption = None,
    country: CountryOption = None,
    category: CategoryOption = None,
    customer: CustomerOption = None,
    param: ParamOption = None,
    config_dir: ConfigDirOption = Path("config"),
    data_dir: DataDirOption = None,
    reports_dir: ReportsDirOption = None,
    max_cost: MaxCostOption = None,
    verbose: VerboseOption = False,
) -> None:
    """Bir soruyu yanıtlar: orkestratör uygun ajanları seçer, çalıştırır ve sonuçları sentezler."""
    config = _load(config_dir, data_dir, reports_dir, verbose)
    _limit_cost(config, max_cost)
    params = _build_params(config, start, end, country, category, customer, param)
    outcome = _execute(config, lambda orchestrator: orchestrator.ask(question, params))
    if outcome.plan is not None and outcome.plan.reasoning:
        console.print(f"[dim]Plan: {escape(outcome.plan.reasoning)}[/dim]")
    _print_outcome(outcome)


# ---------------------------------------------------------------------------
# Veri komutları
# ---------------------------------------------------------------------------

SEVERITY_LABELS = {"error": ("HATA", "red"), "warning": ("UYARI", "yellow"), "info": ("BİLGİ", "cyan")}
TABLE_STATE_LABELS = {"ok": ("var", "green"), "missing": ("yok", "dim"), "invalid": ("hatalı", "red")}


@app.command("init")
def init_project(
    directory: Annotated[Path, typer.Argument(help="Çalışma dizini; yoksa oluşturulur.")] = Path("."),
) -> None:
    """Çalışma dizinine varsayılan yapılandırma dosyalarını (config/) ve veri sözlüğünü (data/README.md) yazar."""
    from export_intel.scaffold import write_defaults

    try:
        written, kept = write_defaults(directory)
    except OSError as exc:
        console.print(f"[red]Dosyalar yazılamadı:[/red] {escape(str(exc))}")
        raise typer.Exit(1) from exc
    for path in written:
        console.print(f"[green]Oluşturuldu:[/green] {escape(str(path))}")
    for path in kept:
        console.print(f"[dim]Zaten var, değiştirilmedi: {escape(str(path))}[/dim]")
    console.print(
        "Sonraki adımlar: config/settings.yaml içindeki şirket bilgilerini düzenleyin, veri dosyalarını data/ dizinine "
        "koyun ve [bold]export-intel validate-data[/bold] çalıştırın. Denemek için: [bold]export-intel sample-data[/bold]"
    )


@app.command("sample-data")
def sample_data(
    output: Annotated[
        Optional[Path],
        typer.Option("--output", "-o", help="Çıktı dizini; verilmezse settings.yaml'daki data_dir kullanılır."),
    ] = None,
    months: Annotated[int, typer.Option("--months", "-m", min=6, max=120, help="Üretilecek satış geçmişi (ay).")] = 36,
    end_month: Annotated[
        Optional[str], typer.Option("--end-month", help="Verinin son ayı (YYYY-AA); varsayılan: geçen ay.")
    ] = None,
    seed: Annotated[int, typer.Option("--seed", help="Rastgelelik tohumu; aynı tohum aynı veriyi üretir.")] = 42,
    fmt: Annotated[str, typer.Option("--format", "-f", help="Dosya biçimi: csv, parquet veya xlsx.")] = "csv",
    overwrite: Annotated[
        bool, typer.Option("--overwrite", help="Dizindeki aynı biçimli örnek dosyaların üzerine yazar.")
    ] = False,
    config_dir: ConfigDirOption = Path("config"),
) -> None:
    """Ajanları denemek için tutarlı, sentetik bir ihracat veri seti (18 tablo) üretir."""
    from export_intel.sample_data import OUTPUT_EXTENSIONS, write_sample_data

    if fmt not in OUTPUT_EXTENSIONS:
        raise typer.BadParameter(f"Geçersiz biçim: {fmt!r}. Seçenekler: {', '.join(OUTPUT_EXTENSIONS)}", param_hint="--format")
    target = output if output is not None else _load(config_dir, None, None).settings.data_dir

    try:
        with console.status("Örnek veri üretiliyor..."):
            result = write_sample_data(
                target, months=months, end_month=end_month, seed=seed, fmt=fmt, overwrite=overwrite
            )
    except FileExistsError as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(1) from exc
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--end-month") from exc

    table = Table(title=f"Örnek veri seti ({result.first_month} → {result.last_month})")
    table.add_column("Tablo", style="bold cyan")
    table.add_column("Satır", justify="right")
    table.add_column("Dosya")
    for name, path in result.files.items():
        table.add_row(name, f"{result.row_counts[name]:,}", escape(str(path)))
    console.print(table)
    console.print(
        "[dim]Veriler sentetiktir; mevzuat, teşvik, rakip ve pazar tablolarındaki oranlar örnek amaçlıdır.[/dim]\n"
        f"Sonraki adım: [bold]export-intel validate-data --data-dir {escape(str(result.output_dir))}[/bold]"
    )


def _print_validation(report: Any) -> None:
    table = Table(title=f"Veri denetimi: {escape(report.data_dir)}")
    table.add_column("Tablo", style="bold cyan")
    table.add_column("Durum")
    table.add_column("Satır", justify="right")
    table.add_column("Sütun", justify="right")
    table.add_column("Hata / uyarı", justify="right")
    for check in report.tables:
        label, style = TABLE_STATE_LABELS.get(check.status, (check.status, ""))
        issues = report.issues_for(check.name)
        errors = sum(1 for issue in issues if issue.severity == "error")
        warnings = sum(1 for issue in issues if issue.severity == "warning")
        table.add_row(
            check.name,
            f"[{style}]{label}[/{style}]" if style else label,
            f"{check.rows:,}" if check.rows is not None else "-",
            str(check.columns) if check.columns is not None else "-",
            f"{errors} / {warnings}" if (errors or warnings) else "-",
        )
    console.print(table)

    for issue in report.issues:
        label, style = SEVERITY_LABELS.get(issue.severity, (issue.severity, ""))
        scope = f"[bold]{escape(issue.table)}[/bold]: " if issue.table else ""
        line = f"[{style}]{label}[/{style}] {scope}{escape(issue.message)}"
        if issue.examples:
            line += f" [dim](örnek: {escape(', '.join(issue.examples))})[/dim]"
        console.print(line)

    if report.sales_first_date:
        console.print(
            f"Satış geçmişi: {report.sales_first_date} → {report.sales_last_date} ({report.sales_months} ay)"
        )
    verdict = "[green]Veri analize hazır.[/green]" if report.ok else "[red]Analizden önce hataları giderin.[/red]"
    console.print(f"Sonuç: {len(report.errors)} hata, {len(report.warnings)} uyarı. {verdict}")


@app.command("validate-data")
def validate_data_command(
    config_dir: ConfigDirOption = Path("config"),
    data_dir: DataDirOption = None,
    as_json: Annotated[bool, typer.Option("--json", help="Sonucu JSON olarak yazdırır.")] = False,
    strict: Annotated[bool, typer.Option("--strict", help="Uyarı varsa da hata koduyla (1) çıkar.")] = False,
) -> None:
    """Veri dizinindeki tabloları denetler: şema, tür dönüşümü, tekrarlar, tablolar arası referanslar."""
    from export_intel.data.validation import validate_data

    directory = data_dir if data_dir is not None else _load(config_dir, None, None).settings.data_dir
    report = validate_data(directory)
    if as_json:
        typer.echo(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        _print_validation(report)
    if not report.ok or (strict and report.warnings):
        raise typer.Exit(1)


TREND_STYLES = {"olumlu": "green", "olumsuz": "red"}


def _format_kpi_value(value: Optional[float], unit: str) -> str:
    if value is None:
        return "-"
    if unit == "%":
        return f"%{value:.1f}"
    if unit == "USD":
        return f"{value:,.0f} USD"
    if unit == "gün":
        return f"{value:.0f} gün"
    return f"{value:,.0f}"


def _format_kpi_change(kpi: Any) -> str:
    change = kpi.change
    if change is None:
        return "-"
    text = f"{change:+.1f} puan" if kpi.unit == "%" else f"{'+' if change >= 0 else '-'}%{abs(change):.1f}"
    style = TREND_STYLES.get(kpi.trend or "")
    return f"[{style}]{text}[/{style}]" if style else text


def _print_kpis(snapshot: Any) -> None:
    filters = [*snapshot.filters.get("countries", []), *snapshot.filters.get("product_categories", [])]
    title = f"Gösterge panosu: {snapshot.start_date} → {snapshot.end_date}"
    if filters:
        title += f" ({', '.join(filters)})"
    table = Table(title=escape(title))
    table.add_column("Grup", style="dim")
    table.add_column("Gösterge", style="bold")
    table.add_column("Bu dönem", justify="right")
    table.add_column(f"Önceki yıl ({snapshot.previous_start_date} → {snapshot.previous_end_date})", justify="right")
    table.add_column("Değişim", justify="right")
    group = None
    for kpi in snapshot.kpis:
        table.add_row(
            kpi.group if kpi.group != group else "",
            kpi.label,
            _format_kpi_value(kpi.value, kpi.unit),
            _format_kpi_value(kpi.previous, kpi.unit),
            _format_kpi_change(kpi),
        )
        group = kpi.group
    console.print(table)

    for heading, rows, key, label in (
        ("En büyük pazarlar", snapshot.top_countries, "country", None),
        ("En büyük müşteriler", snapshot.top_customers, "customer_id", "customer_name"),
    ):
        if not rows:
            continue
        top = Table(title=heading)
        top.add_column("Pazar" if key == "country" else "Müşteri", style="bold cyan")
        top.add_column("Ciro (USD)", justify="right")
        top.add_column("Pay", justify="right")
        top.add_column("Yıllık değişim", justify="right")
        for row in rows:
            name = row[key] if label is None or not row.get(label) else f"{row[label]} ({row[key]})"
            change = row.get("change_pct")
            top.add_row(
                escape(name),
                _format_kpi_value(row.get("revenue_usd"), "adet"),
                _format_kpi_value(row.get("share_pct"), "%"),
                "-" if change is None else f"{'+' if change >= 0 else '-'}%{abs(change):.1f}",
            )
        console.print(top)

    for note in snapshot.notes:
        console.print(f"[dim]Not: {escape(note)}[/dim]")


@app.command("kpi")
def kpi_command(
    start: StartOption = None,
    end: EndOption = None,
    months: Annotated[
        int, typer.Option("--months", "-m", min=1, max=120, help="Tarih verilmezse verideki son N takvim ayı.")
    ] = 12,
    country: CountryOption = None,
    category: CategoryOption = None,
    top: Annotated[int, typer.Option("--top", min=1, max=50, help="Listelenecek en büyük pazar/müşteri sayısı.")] = 5,
    config_dir: ConfigDirOption = Path("config"),
    data_dir: DataDirOption = None,
    as_json: Annotated[bool, typer.Option("--json", help="Sonucu JSON olarak yazdırır.")] = False,
) -> None:
    """Model çağrısı yapmadan temel göstergeleri hesaplar: ciro, büyüme, marj, bütçe, alacak ve yoğunlaşma.

    Dönem verilmezse verideki son fatura tarihine kadar olan son N ay alınır ve önceki yılın aynı dönemiyle
    karşılaştırılır.
    """
    from export_intel.kpi import compute_kpis

    if (start is None) != (end is None):
        raise typer.BadParameter("--start ve --end birlikte verilmelidir.", param_hint="--start/--end")
    start_date = _parse_date(start, "--start") if start else None
    end_date = _parse_date(end, "--end") if end else None
    if start_date and end_date and start_date > end_date:
        raise typer.BadParameter("Başlangıç tarihi bitiş tarihinden sonra olamaz.", param_hint="--start/--end")

    directory = _cli_path(data_dir) if data_dir is not None else _load(config_dir, None, None).settings.data_dir
    try:
        snapshot = compute_kpis(
            directory,
            start_date=start_date,
            end_date=end_date,
            months=months,
            countries=country,
            product_categories=category,
            top_n=top,
        )
    except (LookupError, ValueError) as exc:
        console.print(f"[red]Göstergeler hesaplanamadı:[/red] {escape(str(exc.args[0] if exc.args else exc))}")
        raise typer.Exit(1) from exc

    if as_json:
        typer.echo(json.dumps(snapshot.to_dict(), ensure_ascii=False, indent=2))
    else:
        _print_kpis(snapshot)


# ---------------------------------------------------------------------------
# Güvenlik ve gizlilik
# ---------------------------------------------------------------------------


@app.command("security-check")
def security_check(
    config_dir: ConfigDirOption = Path("config"),
    data_dir: DataDirOption = None,
    reports_dir: ReportsDirOption = None,
    as_json: Annotated[bool, typer.Option("--json", help="Sonucu JSON olarak yazdırır.")] = False,
    strict: Annotated[bool, typer.Option("--strict", help="Uyarı varsa da hata koduyla (1) çıkar.")] = False,
) -> None:
    """Yapılandırmayı güvenlik açısından denetler: açık metin token'lar, şifresiz bağlantılar, dosya izinleri, gizlilik.

    Ağ bağlantısı kurmaz; bulunan gizli değerleri hiçbir zaman yazdırmaz.
    """
    from export_intel.security import audit_config

    report = audit_config(_load(config_dir, data_dir, reports_dir))
    if as_json:
        typer.echo(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        for finding in report.findings:
            label, style = SEVERITY_LABELS[finding.severity]
            scope = f"[bold]{escape(finding.target)}[/bold]: " if finding.target else ""
            console.print(
                f"[{style}]{label}[/{style}] {scope}{escape(finding.message)} [dim]({escape(finding.code)})[/dim]"
            )
        verdict = "[green]Kritik sorun yok.[/green]" if report.ok else "[red]Hataları giderin.[/red]"
        console.print(f"Sonuç: {len(report.errors)} hata, {len(report.warnings)} uyarı. {verdict}")
    if not report.ok or (strict and report.warnings):
        raise typer.Exit(1)


@app.command("create-token")
def create_token(
    path: Annotated[Path, typer.Argument(help="Oluşturulacak token dosyası (var olan dosyanın üzerine yazılmaz).")],
) -> None:
    """HTTP MCP sunucuları için rastgele bir token üretip yalnızca sizin okuyabileceğiniz bir dosyaya yazar."""
    from export_intel.security import create_token_file

    try:
        file = create_token_file(path)
    except FileExistsError as exc:
        console.print(f"[red]Dosya zaten var, üzerine yazılmadı:[/red] {escape(str(path))}")
        raise typer.Exit(1) from exc
    except OSError as exc:
        console.print(f"[red]Token dosyası oluşturulamadı:[/red] {escape(str(exc))}")
        raise typer.Exit(1) from exc
    console.print(
        f"Token dosyası oluşturuldu: [bold]{escape(str(file))}[/bold]\n"
        "Sunucuda --auth-token-file, mcp_servers.yaml içinde bearer_token_file ile kullanın."
    )


@app.command("pseudonyms")
def pseudonyms_command(
    config_dir: ConfigDirOption = Path("config"),
    data_dir: DataDirOption = None,
    as_json: Annotated[bool, typer.Option("--json", help="Sonucu JSON olarak yazdırır.")] = False,
) -> None:
    """Raporlardaki takma adların gerçek karşılıklarını yalnızca bu bilgisayarda gösterir (gizlilik modu)."""
    from export_intel.data.store import DataStore
    from export_intel.privacy import pseudonym_rows

    directory = _cli_path(data_dir) if data_dir is not None else _load(config_dir, None, None).settings.data_dir
    data_store = DataStore(directory)
    try:
        rows = pseudonym_rows(
            data_store.table("sales") if data_store.has("sales") else None,
            data_store.table("customers") if data_store.has("customers") else None,
        )
    except ValueError as exc:
        console.print(f"[red]Veriler okunamadı:[/red] {escape(str(exc))}")
        raise typer.Exit(1) from exc

    if as_json:
        typer.echo(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    if not rows:
        console.print(f"[yellow]Satış temsilcisi veya müşteri verisi bulunamadı:[/yellow] {escape(str(directory))}")
        return
    table = Table(title=f"Takma adlar ({len(rows)})")
    table.add_column("Tür", style="dim")
    table.add_column("Takma ad", style="bold cyan")
    table.add_column("Gerçek ad")
    kinds = {"sales_rep": "Satış temsilcisi", "customer": "Müşteri"}
    for row in rows:
        table.add_row(kinds[row["kind"]], escape(row["pseudonym"]), escape(row["original"]))
    console.print(table)


# ---------------------------------------------------------------------------
# Rapor arşivi
# ---------------------------------------------------------------------------


@app.command("reports")
def list_archived_reports(
    run_id: Annotated[
        Optional[str], typer.Argument(help="Özeti gösterilecek çalıştırma; verilmezse arşiv listelenir.")
    ] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", min=1, help="Listelenecek en fazla çalıştırma.")] = 20,
    config_dir: ConfigDirOption = Path("config"),
    reports_dir: ReportsDirOption = None,
) -> None:
    """Rapor arşivindeki önceki çalıştırmaları listeler veya bir çalıştırmanın özetini gösterir."""
    from export_intel.reporting.archive import list_runs, read_run_summary, status_counts

    directory = reports_dir if reports_dir is not None else _load(config_dir, None, None).settings.reports_dir
    if run_id:
        try:
            summary = read_run_summary(directory, run_id)
        except ValueError as exc:
            console.print(f"[red]{escape(str(exc))}[/red]")
            raise typer.Exit(1) from exc
        console.print(Markdown(summary))
        return

    runs = list_runs(directory, limit)
    if not runs:
        console.print(f"[yellow]Arşivde rapor yok:[/yellow] {escape(str(directory))}")
        return

    table = Table(title=f"Rapor arşivi ({len(runs)})")
    table.add_column("Çalıştırma", style="bold cyan")
    table.add_column("Tür")
    table.add_column("Başlık")
    table.add_column("Dönem")
    table.add_column("Ajan (tamamlanan / toplam)", justify="right")
    for manifest in runs:
        params = manifest.get("params") or {}
        counts = status_counts(manifest)
        table.add_row(
            escape(str(manifest.get("run_id"))),
            escape(str(manifest.get("workflow") or manifest.get("kind") or "-")),
            escape(str(manifest.get("title") or "-")),
            escape(f"{params.get('start_date', '?')} → {params.get('end_date', '?')}"),
            f"{counts.get('completed', 0)} / {sum(counts.values())}" + (" (yarıda)" if manifest.get("interrupted") else ""),
        )
    console.print(table)
    console.print("[dim]Bir çalıştırmanın özeti için: export-intel reports <çalıştırma>[/dim]")


if __name__ == "__main__":
    app()
