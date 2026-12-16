"""Komut satırı arayüzü: ``export-intel``.

Örnekler::

    export-intel agents
    export-intel run product_profitability --start 2026-01-01 --end 2026-06-30
    export-intel workflow monthly_review --country Almanya --country Fransa
    export-intel ask "Gelecek çeyrekte hangi ürünlerde marj baskısı bekleniyor?"
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import date
from pathlib import Path
from typing import Annotated, Any, List, Optional

import anthropic
import typer
from rich.console import Console
from rich.logging import RichHandler
from rich.markdown import Markdown
from rich.table import Table

from export_intel import __version__
from export_intel.config import AppConfig, load_config
from export_intel.schemas import AgentResult, AnalysisParams, RunOutcome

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
VerboseOption = Annotated[bool, typer.Option("--verbose", "-v", help="Ayrıntılı günlük çıktısı.")]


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
    for noisy in ("httpx", "httpcore", "anthropic", "mcp"):
        logging.getLogger(noisy).setLevel(logging.INFO if verbose else logging.WARNING)


def _load(config_dir: Path, data_dir: Optional[Path], reports_dir: Optional[Path], verbose: bool = False) -> AppConfig:
    try:
        config = load_config(config_dir, data_dir=data_dir, reports_dir=reports_dir)
    except (FileNotFoundError, ValueError) as exc:
        console.print(f"[red]Yapılandırma hatası:[/red] {exc}")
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
    from export_intel.orchestrator import Orchestrator, PlanningError

    async def main() -> RunOutcome:
        async with Orchestrator(config) as orchestrator:
            return await runner(orchestrator)

    try:
        with console.status("[bold]Ajanlar çalışıyor...[/bold]", spinner="dots"):
            return asyncio.run(main())
    except KeyError as exc:
        console.print(f"[red]{exc.args[0] if exc.args else exc}[/red]")
        raise typer.Exit(2) from exc
    except PlanningError as exc:
        console.print(f"[red]Plan oluşturulamadı:[/red] {exc}")
        raise typer.Exit(1) from exc
    except anthropic.AuthenticationError as exc:
        console.print(
            "[red]Claude API kimlik doğrulaması başarısız.[/red] `ant auth login` ile oturum açın "
            "veya ANTHROPIC_API_KEY değişkenini tanımlayın."
        )
        raise typer.Exit(1) from exc
    except anthropic.APIError as exc:
        console.print(f"[red]Claude API hatası:[/red] {exc}")
        raise typer.Exit(1) from exc
    except KeyboardInterrupt as exc:
        console.print("[yellow]İptal edildi.[/yellow]")
        raise typer.Exit(130) from exc


def _duration(result: AgentResult) -> str:
    if result.started_at is None or result.finished_at is None:
        return "-"
    seconds = int((result.finished_at - result.started_at).total_seconds())
    return f"{seconds // 60}:{seconds % 60:02d}"


def _print_outcome(outcome: RunOutcome) -> None:
    from export_intel.reporting.markdown import level, render_report_body, status

    table = Table(title=f"{outcome.title}  [dim]({outcome.run_id})[/dim]", show_lines=False)
    table.add_column("Ajan")
    table.add_column("Durum")
    table.add_column("Tur", justify="right")
    table.add_column("Araç çağrısı", justify="right")
    table.add_column("Güven")
    table.add_column("Süre", justify="right")
    for result in outcome.all_results():
        style = STATUS_STYLES.get(result.status, "")
        table.add_row(
            result.display_name,
            f"[{style}]{status(result.status)}[/{style}]" if style else status(result.status),
            str(result.iterations),
            str(len(result.tool_calls)),
            level(result.report.confidence) if result.report else "-",
            _duration(result),
        )
    console.print(table)

    for name, reason in sorted(outcome.failed_servers.items()):
        console.print(f"[yellow]Uyarı:[/yellow] '{name}' MCP sunucusuna bağlanılamadı: {reason}")
    for result in outcome.all_results():
        if result.error:
            console.print(f"[red]{result.display_name}:[/red] {result.error}")

    final = outcome.final_result()
    if final is not None and final.report is not None:
        console.rule(final.report.title)
        console.print(Markdown(render_report_body(final.report)))
    else:
        for result in outcome.results.values():
            if result.report is not None:
                console.rule(result.display_name)
                console.print(Markdown(result.report.executive_summary))

    usage = outcome.total_usage()
    console.rule()
    console.print(
        f"İstek: {usage.requests} · Girdi token: {usage.input_tokens:,} "
        f"(önbellek: {usage.cache_read_input_tokens:,}) · Çıktı token: {usage.output_tokens:,}"
    )
    console.print(f"Raporlar: [bold]{outcome.output_dir}[/bold]")

    results = outcome.all_results()
    if results and all(result.report is None for result in results):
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


# ---------------------------------------------------------------------------
# Bilgi komutları
# ---------------------------------------------------------------------------


@app.command("agents")
def list_agents(config_dir: ConfigDirOption = Path("config")) -> None:
    """Kullanılabilir ajanları listeler."""
    from export_intel.agents.registry import AgentRegistry

    config = _load(config_dir, None, None)
    registry = AgentRegistry.default(config.settings)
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
        target = server.url if server.transport == "http" else " ".join([server.command or "", *server.args])
        table.add_row(server.name, server.transport, target, "evet" if server.enabled else "hayır", server.description)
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
        table.add_row(binding.server, binding.qualified_name, summary[0] if summary else "")
    console.print(table)
    for name, reason in sorted(failed.items()):
        console.print(f"[yellow]Uyarı:[/yellow] '{name}' sunucusuna bağlanılamadı: {reason}")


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
    verbose: VerboseOption = False,
) -> None:
    """Tek bir uzman ajanı çalıştırır."""
    config = _load(config_dir, data_dir, reports_dir, verbose)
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
    verbose: VerboseOption = False,
) -> None:
    """Hazır bir iş akışını (birden fazla ajan + sentez) çalıştırır."""
    config = _load(config_dir, data_dir, reports_dir, verbose)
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
    verbose: VerboseOption = False,
) -> None:
    """Bir soruyu yanıtlar: orkestratör uygun ajanları seçer, çalıştırır ve sonuçları sentezler."""
    config = _load(config_dir, data_dir, reports_dir, verbose)
    params = _build_params(config, start, end, country, category, customer, param)
    outcome = _execute(config, lambda orchestrator: orchestrator.ask(question, params))
    if outcome.plan is not None and outcome.plan.reasoning:
        console.print(f"[dim]Plan: {outcome.plan.reasoning}[/dim]")
    _print_outcome(outcome)


if __name__ == "__main__":
    app()
