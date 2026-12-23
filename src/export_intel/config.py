"""Uygulama yapılandırması.

`config/` dizinindeki üç YAML dosyası okunur:

- ``settings.yaml``     → şirket profili, model ve orkestrasyon ayarları
- ``mcp_servers.yaml``  → ajanların bağlandığı MCP sunucuları
- ``workflows.yaml``    → hazır analiz iş akışları

Tüm ayarlar dosyalardan ve komut satırı seçeneklerinden gelir. Tanınmayan anahtarlar hata verir: yanlış yazılan bir
gizlilik veya harcama ayarı sessizce varsayılana dönmemelidir.
"""

from __future__ import annotations

import difflib
import sys
from pathlib import Path
from typing import Any, Literal, TypeVar

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from export_intel.pricing import ModelPrice

Effort = Literal["low", "medium", "high", "xhigh", "max"]

DEFAULT_CONFIG_DIR = Path("config")
PYTHON_PLACEHOLDER = "${PYTHON}"


LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


class ConfigError(ValueError):
    """Yapılandırma dosyalarındaki hata."""


class StrictModel(BaseModel):
    """Tanınmayan anahtarları reddeden ayar modeli."""

    model_config = ConfigDict(extra="forbid")


ModelT = TypeVar("ModelT", bound=StrictModel)


def suggestion(name: str, known: list[str]) -> str:
    """Yanlış yazılmış ad için " 'x' mi demek istediniz?" eki (yakın bir ad yoksa boş)."""
    close = difflib.get_close_matches(name, known, n=1)
    return f" '{close[0]}' mi demek istediniz?" if close else ""


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(
            f"Yapılandırma dosyası bulunamadı: {path}. Varsayılan dosyaları `export-intel init` oluşturur."
        )
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8-sig")) or {}
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{path} okunamadı: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} bir YAML nesnesi (anahtar-değer) içermelidir.")
    return data


def _known_fields(model: type[BaseModel], location: tuple[Any, ...]) -> list[str]:
    """Hata konumundaki ayar bölümünün geçerli anahtarları."""
    current: Any = model
    for part in location:
        field = current.model_fields.get(part) if isinstance(current, type) and issubclass(current, BaseModel) else None
        if field is None:
            return []
        current = field.annotation
    return list(current.model_fields) if isinstance(current, type) and issubclass(current, BaseModel) else []


def _parse(model: type[ModelT], data: Any, path: Path, prefix: str = "") -> ModelT:
    """Bölümü modele dönüştürür; hataları dosya ve anahtar adıyla birlikte tek bir ``ConfigError`` olarak bildirir."""
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: '{prefix.rstrip('.')}' anahtar-değer çiftleri içermelidir.")
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        problems = []
        for error in exc.errors():
            key = prefix + ".".join(str(part) for part in error["loc"])
            if error["type"] == "extra_forbidden":
                hint = suggestion(str(error["loc"][-1]), _known_fields(model, error["loc"][:-1]))
                problems.append(f"'{key}' tanınmayan bir ayar.{hint}")
            else:
                problems.append(f"'{key}': {error['msg']}")
        raise ConfigError(f"{path}: " + "; ".join(problems)) from exc


def _section(path: Path, name: str) -> dict[str, Any]:
    """Tek bir üst düzey anahtarı (``servers`` / ``workflows``) olan dosyanın içeriği."""
    data = _read_yaml(path)
    if unknown := sorted(str(key) for key in data if key != name):
        raise ConfigError(f"{path}: tanınmayan bölüm: {', '.join(unknown)}. Yalnızca '{name}' bölümü bulunabilir.")
    section = data.get(name) or {}
    if not isinstance(section, dict):
        raise ConfigError(f"{path}: '{name}' anahtar-değer çiftleri içermelidir.")
    return section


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


class CompanyProfile(StrictModel):
    name: str = "Örnek İhracat A.Ş."
    home_country: str = "Türkiye"
    base_currency: str = "USD"
    local_currency: str = "TRY"
    industry: str = "Genel imalat ve ihracat"
    fiscal_year_start_month: int = Field(default=1, ge=1, le=12)

    @field_validator("base_currency")
    @classmethod
    def _only_usd(cls, value: str) -> str:
        # Tablolardaki ve araçlardaki bütün tutarlar *_usd alanlarındadır; başka bir ad yalnızca etiketi değiştirir,
        # raporlarda USD tutarların başka para birimiyle yazılmasına yol açar.
        if value.strip().upper() != "USD":
            raise ValueError("raporlama para birimi şu an yalnızca USD olabilir (veri setindeki *_usd sütunları)")
        return "USD"


class LLMSettings(StrictModel):
    default_model: str = "claude-opus-5-5"
    default_effort: Effort = "medium"
    max_tokens: int = Field(default=64000, ge=1024, le=128000)
    refusal_fallback: bool = True
    prompt_caching: bool = True
    request_timeout_seconds: float = Field(default=600.0, gt=0)
    max_retries: int = Field(default=3, ge=0)
    # Model adı → milyon token başına USD fiyatı; yerleşik liste fiyatlarının yerine geçer (bkz. export_intel.pricing).
    prices: dict[str, ModelPrice] = Field(default_factory=dict)


class OrchestratorSettings(StrictModel):
    model: str | None = None
    effort: Effort = "high"
    max_parallel_agents: int = Field(default=4, ge=1, le=32)
    default_lookback_months: int = Field(default=12, ge=1, le=120)
    # Bir çalıştırmanın tahmini maliyeti bu tutara (USD) ulaşınca yeni ajan başlatılmaz, çalışanlar raporunu yazar.
    max_cost_usd: float | None = Field(default=None, gt=0)


class AgentDefaults(StrictModel):
    max_tool_iterations: int = Field(default=20, ge=1, le=200)
    max_tool_result_chars: int = Field(default=60000, ge=1000)


class AgentOverride(StrictModel):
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


class PrivacySettings(StrictModel):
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


class Settings(StrictModel):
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

    @field_validator("log_level")
    @classmethod
    def _known_level(cls, value: str) -> str:
        level = value.strip().upper()
        if level not in LOG_LEVELS:
            raise ValueError(f"geçersiz günlük düzeyi {value!r}; seçenekler: {', '.join(LOG_LEVELS)}")
        return level

    def agent_override(self, name: str) -> AgentOverride:
        return self.agents.get(name) or AgentOverride()

    @property
    def orchestrator_model(self) -> str:
        return self.orchestrator.model or self.llm.default_model


# ---------------------------------------------------------------------------
# mcp_servers.yaml
# ---------------------------------------------------------------------------


class MCPServerConfig(StrictModel):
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


class WorkflowStep(StrictModel):
    agent: str
    task: str | None = None


class WorkflowConfig(StrictModel):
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


def _named(raw: Any, name: str) -> Any:
    """Bölümün anahtarını modelin ``name`` alanına taşır (sözlük olmayan değerler hata mesajı için aynen kalır)."""
    return {**raw, "name": name} if isinstance(raw, dict) else raw or {"name": name}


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

    settings_path = base / "settings.yaml"
    settings = _parse(Settings, _read_yaml(settings_path), settings_path)
    settings.data_dir = _resolve_path(Path(data_dir or settings.data_dir), project_root)
    settings.reports_dir = _resolve_path(Path(reports_dir or settings.reports_dir), project_root)

    servers_path = base / "mcp_servers.yaml"
    mcp_servers: dict[str, MCPServerConfig] = {}
    for name, raw in _section(servers_path, "servers").items():
        server = _parse(MCPServerConfig, _named(raw, name), servers_path, f"servers.{name}.")
        server.command = _substitute_python(server.command)
        server.args = [_substitute_python(arg) or "" for arg in server.args]
        if server.bearer_token_file:
            server.bearer_token_file = str(_resolve_path(Path(server.bearer_token_file), project_root))
        mcp_servers[name] = server

    workflows_path = base / "workflows.yaml"
    workflows = {
        name: _parse(WorkflowConfig, _named(raw, name), workflows_path, f"workflows.{name}.")
        for name, raw in _section(workflows_path, "workflows").items()
    }

    return AppConfig(config_dir=base, settings=settings, mcp_servers=mcp_servers, workflows=workflows)
