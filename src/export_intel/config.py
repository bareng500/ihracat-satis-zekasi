"""Uygulama yapılandırması.

`config/` dizinindeki üç YAML dosyası okunur:

- ``settings.yaml``     → şirket profili, model ve orkestrasyon ayarları
- ``mcp_servers.yaml``  → ajanların bağlandığı MCP sunucuları
- ``workflows.yaml``    → hazır analiz iş akışları

Tüm ayarlar dosyalardan ve komut satırı seçeneklerinden gelir.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from export_intel.pricing import ModelPrice

Effort = Literal["low", "medium", "high", "xhigh", "max"]

DEFAULT_CONFIG_DIR = Path("config")
PYTHON_PLACEHOLDER = "${PYTHON}"


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Yapılandırma dosyası bulunamadı: {path}")
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} bir YAML nesnesi (anahtar-değer) içermelidir.")
    return data


def _resolve_path(path: Path, root: Path) -> Path:
    path = path.expanduser()
    return path.resolve() if path.is_absolute() else (root / path).resolve()


def _substitute_python(value: str | None) -> str | None:
    """``${PYTHON}`` yer tutucusunu çalışan Python yorumlayıcısının yoluyla değiştirir.

    Böylece MCP sunucuları ana uygulamayla aynı sanal ortamda başlatılır.
    """
    if value is None:
        return None
    return value.replace(PYTHON_PLACEHOLDER, sys.executable)


# ---------------------------------------------------------------------------
# settings.yaml
# ---------------------------------------------------------------------------


class CompanyProfile(BaseModel):
    name: str = "Örnek İhracat A.Ş."
    home_country: str = "Türkiye"
    base_currency: str = "USD"
    local_currency: str = "TRY"
    industry: str = "Genel imalat ve ihracat"
    fiscal_year_start_month: int = Field(default=1, ge=1, le=12)


class LLMSettings(BaseModel):
    default_model: str = "claude-opus-5-5"
    default_effort: Effort = "medium"
    max_tokens: int = Field(default=64000, ge=1024, le=128000)
    refusal_fallback: bool = True
    prompt_caching: bool = True
    request_timeout_seconds: float = Field(default=600.0, gt=0)
    max_retries: int = Field(default=3, ge=0)
    # Model adı → milyon token başına USD fiyatı; yerleşik liste fiyatlarının yerine geçer (bkz. export_intel.pricing).
    prices: dict[str, ModelPrice] = Field(default_factory=dict)


class OrchestratorSettings(BaseModel):
    model: str | None = None
    effort: Effort = "high"
    max_parallel_agents: int = Field(default=4, ge=1, le=32)
    default_lookback_months: int = Field(default=12, ge=1, le=120)
    # Bir çalıştırmanın tahmini maliyeti bu tutara (USD) ulaşınca yeni ajan başlatılmaz, çalışanlar raporunu yazar.
    max_cost_usd: float | None = Field(default=None, gt=0)


class AgentDefaults(BaseModel):
    max_tool_iterations: int = Field(default=20, ge=1, le=200)
    max_tool_result_chars: int = Field(default=60000, ge=1000)


class AgentOverride(BaseModel):
    enabled: bool = True
    model: str | None = None
    effort: Effort | None = None
    max_tool_iterations: int | None = Field(default=None, ge=1, le=200)


#: Gizlilik ayarı → MCP sunucusu komut satırı bayrağı (bkz. ``export_intel.privacy``).
PRIVACY_FLAGS: dict[str, str] = {
    "redact_contact_details": "--redact-contact-details",
    "pseudonymize_sales_reps": "--pseudonymize-sales-reps",
    "pseudonymize_customers": "--pseudonymize-customers",
}


class PrivacySettings(BaseModel):
    """Claude'a gönderilen araç sonuçlarındaki kişisel verilerin azaltılması (gizlilik modu)."""

    # CRM notlarındaki e-posta/telefon/IBAN değerlerini maskeler, iletişim sütunlarını (email, phone…) çıkarır.
    redact_contact_details: bool = True
    # Satış temsilcisi adlarını kararlı takma adlarla (Temsilci-1a2b3c4d) değiştirir.
    pseudonymize_sales_reps: bool = False
    # Müşteri unvanlarını müşteri kimliğine dayalı takma adlarla (Müşteri C0007) değiştirir.
    pseudonymize_customers: bool = False

    def server_args(self) -> list[str]:
        """Orkestratörün başlattığı MCP sunucularına eklenecek gizlilik bayrakları."""
        return [flag for name, flag in PRIVACY_FLAGS.items() if getattr(self, name)]


class Settings(BaseModel):
    company: CompanyProfile = Field(default_factory=CompanyProfile)
    language: str = "Türkçe"
    data_dir: Path = Path("data")
    reports_dir: Path = Path("reports")
    log_level: str = "INFO"
    llm: LLMSettings = Field(default_factory=LLMSettings)
    orchestrator: OrchestratorSettings = Field(default_factory=OrchestratorSettings)
    agent_defaults: AgentDefaults = Field(default_factory=AgentDefaults)
    privacy: PrivacySettings = Field(default_factory=PrivacySettings)
    agents: dict[str, AgentOverride] = Field(default_factory=dict)

    def agent_override(self, name: str) -> AgentOverride:
        return self.agents.get(name) or AgentOverride()

    @property
    def orchestrator_model(self) -> str:
        return self.orchestrator.model or self.llm.default_model


# ---------------------------------------------------------------------------
# mcp_servers.yaml
# ---------------------------------------------------------------------------


class MCPServerConfig(BaseModel):
    name: str
    description: str = ""
    transport: Literal["stdio", "http"] = "stdio"
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    # stdio sunucusuna geçirilecek ek ortam tanımları (YAML'da açıkça yazılanlar).
    env: dict[str, str] = Field(default_factory=dict)
    cwd: str | None = None
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    # HTTP sunucusu için Bearer token'ın okunacağı dosya (tek satır; yalnızca sahibi okuyabilmeli). Token
    # yapılandırma dosyasına yazılmaz; bağlanırken ``Authorization: Bearer <token>`` başlığı olarak gönderilir.
    bearer_token_file: str | None = None
    # Döngü adresi dışındaki sunuculara şifresiz http:// ile bağlanmaya bilinçli olarak izin verir.
    allow_insecure_http: bool = False
    enabled: bool = True
    # True ise orkestratör --data-dir / --reports-dir argümanlarını otomatik ekler.
    pass_data_paths: bool = True
    startup_timeout_seconds: float = Field(default=30.0, gt=0)
    # Tek bir araç çağrısının en uzun süresi; yanıt vermeyen sunucu ajanı süresiz bekletmesin.
    tool_timeout_seconds: float = Field(default=120.0, gt=0)


# ---------------------------------------------------------------------------
# workflows.yaml
# ---------------------------------------------------------------------------


class WorkflowStep(BaseModel):
    agent: str
    task: str | None = None


class WorkflowConfig(BaseModel):
    name: str
    title: str
    description: str = ""
    steps: list[WorkflowStep]
    synthesizer: str | None = "executive_summary"


# ---------------------------------------------------------------------------
# Birleşik yapılandırma
# ---------------------------------------------------------------------------


class AppConfig(BaseModel):
    config_dir: Path
    settings: Settings
    mcp_servers: dict[str, MCPServerConfig]
    workflows: dict[str, WorkflowConfig]


def load_config(
    config_dir: str | Path | None = None,
    *,
    data_dir: str | Path | None = None,
    reports_dir: str | Path | None = None,
) -> AppConfig:
    """`config/` altındaki YAML dosyalarını yükler.

    ``data_dir`` ve ``reports_dir`` verilirse settings.yaml'daki değerlerin yerine geçer.
    Göreli yollar (``bearer_token_file`` dahil), yapılandırma dizininin bir üst dizinine (proje köküne) göre
    çözülür.
    """
    base = Path(config_dir or DEFAULT_CONFIG_DIR).expanduser().resolve()
    project_root = base.parent

    settings = Settings.model_validate(_read_yaml(base / "settings.yaml"))
    settings.data_dir = _resolve_path(Path(data_dir or settings.data_dir), project_root)
    settings.reports_dir = _resolve_path(Path(reports_dir or settings.reports_dir), project_root)

    servers_raw = _read_yaml(base / "mcp_servers.yaml").get("servers") or {}
    mcp_servers: dict[str, MCPServerConfig] = {}
    for name, raw in servers_raw.items():
        server = MCPServerConfig.model_validate({**(raw or {}), "name": name})
        server.command = _substitute_python(server.command)
        server.args = [_substitute_python(arg) or "" for arg in server.args]
        if server.bearer_token_file:
            server.bearer_token_file = str(_resolve_path(Path(server.bearer_token_file), project_root))
        mcp_servers[name] = server

    workflows_raw = _read_yaml(base / "workflows.yaml").get("workflows") or {}
    workflows = {
        name: WorkflowConfig.model_validate({**(raw or {}), "name": name}) for name, raw in workflows_raw.items()
    }

    return AppConfig(config_dir=base, settings=settings, mcp_servers=mcp_servers, workflows=workflows)
