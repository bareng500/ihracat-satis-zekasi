"""Güvenlik yardımcıları ve yapılandırma güvenlik denetimi.

- Döngü (loopback) adresi denetimi: HTTP MCP sunucularının ağa açılıp açılmadığına karar vermek için.
- Gizli bilgi dosyaları: HTTP MCP bağlantılarında kullanılan token'lar yapılandırma dosyasına yazılmaz; yalnızca
  sahibinin okuyabildiği ayrı bir dosyadan okunur (``bearer_token_file`` / ``--auth-token-file``).
- HTTP MCP bağlantılarının taşıma güvenliği: uzak sunuculara şifresiz HTTP ile bağlanılmaz.
- ``export-intel security-check``: yapılandırmadaki güvenlik açıklarını listeleyen denetim (``audit_config``).
"""

from __future__ import annotations

import ipaddress
import os
import re
import secrets
import stat
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import parse_qsl, urlsplit

if TYPE_CHECKING:  # pragma: no cover
    from export_intel.config import AppConfig, MCPServerConfig

#: Değeri gizli bilgi taşıyan HTTP başlıkları.
SENSITIVE_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie", "x-api-key", "api-key"})

#: Adı gizli bilgi taşıdığını düşündüren anahtarlar (başlık, ortam tanımı, URL sorgu parametresi).
SENSITIVE_NAME = re.compile(
    r"(^|[_\-.])(token|secret|password|passwd|pwd|api[_\-]?key|apikey|key|credentials?|auth)($|[_\-.])",
    re.IGNORECASE,
)

#: Yapılandırma dosyalarına yazılmış Anthropic API anahtarı.
ANTHROPIC_KEY_PATTERN = re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}")

CONFIG_FILES = ("settings.yaml", "mcp_servers.yaml", "workflows.yaml")

#: HTTP MCP sunucusu token'ının en kısa uzunluğu (``secrets.token_urlsafe(32)`` 43 karakter üretir).
MIN_TOKEN_LENGTH = 24


# ---------------------------------------------------------------------------
# Adres yardımcıları
# ---------------------------------------------------------------------------


def is_loopback_host(host: str | None) -> bool:
    """Adres yalnızca bu makineden erişilebilen bir döngü adresi mi (``localhost``, ``127.0.0.0/8``, ``::1``)?

    ``0.0.0.0`` ve ``::`` tüm ağ arayüzlerini dinlediği için döngü adresi sayılmaz.
    """
    if not host:
        return False
    name = host.strip().strip("[]").lower().rstrip(".")
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def redact_url(url: str) -> str:
    """Kullanıcı bilgisi ve sorgu parametreleri olmadan adres (hata mesajlarında gizli bilgi sızmasın diye)."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        return "<geçersiz adres>"
    if ":" in host:
        host = f"[{host}]"
    return f"{parts.scheme}://{host}{port}{parts.path}"


def check_http_url(url: str, *, allow_insecure_http: bool = False) -> None:
    """HTTP MCP sunucusu adresini denetler; güvensiz adreslerde ``ValueError`` fırlatır.

    - Yalnızca ``http://`` ve ``https://`` kabul edilir; adreste kullanıcı adı/parola bulunamaz.
    - Döngü adresi dışındaki sunuculara şifresiz HTTP ile bağlanılmaz: şirket verileri ve ``Authorization``
      başlıkları ağda açık metin olarak taşınırdı. Bilinçli olarak izin vermek için sunucu tanımında
      ``allow_insecure_http: true`` kullanılır.
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError as exc:
        raise ValueError("MCP sunucu adresi okunamadı.") from exc
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"} or not host:
        raise ValueError(f"Geçersiz MCP sunucu adresi: {redact_url(url)} (http:// veya https:// ile başlamalı)")
    if parts.username or parts.password:
        raise ValueError(
            "MCP sunucu adresinde kullanıcı adı/parola bulunmamalı; token'ı `bearer_token_file` ile verin."
        )
    if scheme == "http" and not is_loopback_host(host) and not allow_insecure_http:
        raise ValueError(
            f"Uzak MCP sunucusuna şifresiz HTTP ile bağlanılmaz: {redact_url(url)}. https:// kullanın "
            "(veya güvenli bir iç ağda bilinçli olarak `allow_insecure_http: true` ayarlayın)."
        )


# ---------------------------------------------------------------------------
# Gizli bilgi dosyaları
# ---------------------------------------------------------------------------


class SecretFileError(ValueError):
    """Gizli bilgi dosyası okunamadığında veya geçersiz olduğunda fırlatılır (mesaj değeri içermez)."""


def is_private_file(path: str | Path) -> bool:
    """Dosyaya grup ve diğer kullanıcılar erişemiyor mu? (Windows'ta POSIX izinleri olmadığından her zaman True.)"""
    if os.name == "nt":
        return True
    return not stat.S_IMODE(Path(path).stat().st_mode) & 0o077


def read_secret_file(path: str | Path, *, min_length: int = 1) -> str:
    """Tek satırlık gizli bilgiyi (ör. token) dosyadan okur; baştaki/sondaki boşluklar atılır.

    Boş, boşluk veya kontrol karakteri içeren (HTTP başlığına satır sonu enjekte edilmesini önlemek için) ve
    ``min_length``'ten kısa değerler reddedilir. Hata mesajları dosya yolunu içerir ama değeri asla içermez.
    """
    file = Path(path).expanduser()
    try:
        value = file.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeDecodeError) as exc:
        reason = getattr(exc, "strerror", None) or type(exc).__name__
        raise SecretFileError(f"Token dosyası okunamadı: {file} ({reason})") from exc
    if not value:
        raise SecretFileError(f"Token dosyası boş: {file}")
    if not value.isascii() or not value.isprintable() or " " in value:
        raise SecretFileError(f"Token dosyası boşluksuz tek bir ASCII satır içermeli: {file}")
    if len(value) < min_length:
        raise SecretFileError(f"Token en az {min_length} karakter olmalı: {file}")
    return value


def create_token_file(path: str | Path) -> Path:
    """Rastgele bir token üretip yalnızca sahibinin okuyabildiği (0600) yeni bir dosyaya yazar.

    Var olan dosyanın üzerine yazmaz (``FileExistsError``). Token döndürülmez ve yazdırılmaz.
    """
    file = Path(path).expanduser()
    file.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(secrets.token_urlsafe(32) + "\n")
    return file


# ---------------------------------------------------------------------------
# Yapılandırma güvenlik denetimi
# ---------------------------------------------------------------------------

Severity = Literal["error", "warning", "info"]


@dataclass(frozen=True)
class SecurityFinding:
    severity: Severity
    code: str
    message: str
    target: str | None = None


@dataclass
class SecurityReport:
    config_dir: str
    findings: list[SecurityFinding] = field(default_factory=list)

    def add(self, severity: Severity, code: str, message: str, target: str | None = None) -> None:
        self.findings.append(SecurityFinding(severity, code, message, target))

    @property
    def errors(self) -> list[SecurityFinding]:
        return [finding for finding in self.findings if finding.severity == "error"]

    @property
    def warnings(self) -> list[SecurityFinding]:
        return [finding for finding in self.findings if finding.severity == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "config_dir": self.config_dir,
            "ok": self.ok,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "findings": [asdict(finding) for finding in self.findings],
        }


def is_sensitive_name(name: str) -> bool:
    return name.lower() in SENSITIVE_HEADERS or bool(SENSITIVE_NAME.search(name))


def _check_plaintext(report: SecurityReport, target: str, kind: str, values: dict[str, str]) -> None:
    for name, value in values.items():
        if is_sensitive_name(name) and str(value).strip():
            report.add(
                "warning",
                "plaintext-secret",
                f"{kind}.{name} değeri yapılandırma dosyasında düz metin olarak duruyor. Token'ı yalnızca sizin "
                "okuyabileceğiniz bir dosyaya taşıyıp `bearer_token_file` ile verin.",
                target,
            )


def _check_token_file(report: SecurityReport, target: str, path: str) -> None:
    file = Path(path).expanduser()
    try:
        read_secret_file(file, min_length=MIN_TOKEN_LENGTH)
    except SecretFileError as exc:
        report.add("error", "token-file-invalid", f"{exc}", target)
        return
    if not is_private_file(file):
        report.add(
            "warning",
            "token-file-permissions",
            f"Token dosyasını diğer kullanıcılar okuyabiliyor: {file}. `chmod 600 {file}` önerilir.",
            target,
        )


def _check_http_server(report: SecurityReport, server: MCPServerConfig) -> None:
    target = f"mcp_servers.{server.name}"
    if not server.url:
        report.add("error", "http-url-missing", "HTTP sunucusu için `url` tanımlı değil.", target)
        return
    try:
        parts = urlsplit(server.url)
        host = parts.hostname
    except ValueError:
        report.add("error", "http-url-invalid", "Sunucu adresi okunamadı.", target)
        return

    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"} or not host:
        report.add("error", "http-url-invalid", f"Geçersiz sunucu adresi: {redact_url(server.url)}", target)
    elif scheme == "http" and not is_loopback_host(host):
        if server.allow_insecure_http:
            report.add(
                "warning",
                "insecure-http-allowed",
                f"Uzak sunucuya şifresiz HTTP ile bağlanılıyor ({redact_url(server.url)}); veriler ve token ağda "
                "açık metin taşınır. Mümkünse https:// kullanın.",
                target,
            )
        else:
            report.add(
                "error",
                "insecure-http",
                f"Uzak sunucu adresi şifresiz HTTP ({redact_url(server.url)}); bağlantı reddedilir. "
                "https:// kullanın.",
                target,
            )
    if parts.username or parts.password:
        report.add("error", "credentials-in-url", "Sunucu adresinde kullanıcı adı/parola var.", target)
    secret_params = sorted({name for name, _ in parse_qsl(parts.query) if is_sensitive_name(name)})
    if secret_params:
        report.add(
            "warning",
            "secret-in-url",
            f"Adresin sorgu parametrelerinde gizli bilgi olabilir ({', '.join(secret_params)}); token'ı "
            "`bearer_token_file` ile verin.",
            target,
        )

    _check_plaintext(report, target, "headers", server.headers)
    if server.bearer_token_file:
        _check_token_file(report, target, server.bearer_token_file)
    elif not any(name.lower() == "authorization" for name in server.headers) and not is_loopback_host(host):
        report.add(
            "warning",
            "http-no-auth",
            "Uzak HTTP sunucusu için kimlik doğrulama tanımlı değil; sunucuyu `--auth-token-file` ile başlatıp "
            "burada `bearer_token_file` kullanın.",
            target,
        )


def _check_directory(report: SecurityReport, path: Path, label: str) -> None:
    if os.name == "nt" or not path.is_dir():
        return
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o007:
        report.add(
            "warning",
            "directory-permissions",
            f"{label} ({path}) diğer kullanıcılar tarafından erişilebilir (izinler {mode:o}); "
            f"`chmod 700 {path}` önerilir.",
            label,
        )


def audit_config(config: AppConfig) -> SecurityReport:
    """Yapılandırmayı güvenlik açısından denetler. Dosya okumak dışında yan etkisi yoktur; ağ bağlantısı kurmaz."""
    report = SecurityReport(config_dir=str(config.config_dir))

    for file_name in CONFIG_FILES:
        path = Path(config.config_dir) / file_name
        if path.is_file() and ANTHROPIC_KEY_PATTERN.search(path.read_text(encoding="utf-8", errors="replace")):
            report.add(
                "error",
                "api-key-in-config",
                f"{file_name} içinde bir Anthropic API anahtarı var. Anahtarı dosyadan silin, iptal edip yenisini "
                "oluşturun ve `ant auth login` ya da ANTHROPIC_API_KEY ortam değişkeniyle verin.",
                file_name,
            )

    for server in config.mcp_servers.values():
        if not server.enabled:
            continue
        if server.transport == "http":
            _check_http_server(report, server)
        else:
            _check_plaintext(report, f"mcp_servers.{server.name}", "env", server.env)

    settings = config.settings
    _check_directory(report, Path(settings.data_dir), "data_dir")
    _check_directory(report, Path(settings.reports_dir), "reports_dir")

    privacy = settings.privacy
    if not privacy.redact_contact_details:
        report.add(
            "warning",
            "privacy-contact-details",
            "privacy.redact_contact_details kapalı: CRM notlarındaki e-posta, telefon ve IBAN bilgileri ile "
            "iletişim sütunları Claude'a gönderilir.",
            "settings.privacy",
        )
    if not privacy.pseudonymize_sales_reps:
        report.add(
            "info",
            "privacy-sales-reps",
            "Satış temsilcisi adları Claude'a açık gönderiliyor; çalışan verisini paylaşmak istemiyorsanız "
            "privacy.pseudonymize_sales_reps: true ayarlayın.",
            "settings.privacy",
        )
    if not privacy.pseudonymize_customers:
        report.add(
            "info",
            "privacy-customers",
            "Müşteri unvanları Claude'a açık gönderiliyor; gerekirse privacy.pseudonymize_customers: true ile "
            "unvanlar müşteri kimliğine dayalı takma adlarla değiştirilir.",
            "settings.privacy",
        )
    return report
