"""Güvenlik yardımcıları, HTTP MCP sunucusu koruması ve yapılandırma denetimi testleri."""

from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest

from export_intel.config import AppConfig, MCPServerConfig, PrivacySettings, Settings
from export_intel.mcp_client.manager import MCPConnectionError, MCPConnectionManager
from export_intel.mcp_servers import _common as common
from export_intel.mcp_servers import _http as http
from export_intel.security import (
    MIN_TOKEN_LENGTH,
    SecretFileError,
    audit_config,
    check_http_url,
    create_token_file,
    is_loopback_host,
    read_secret_file,
    redact_url,
)

posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX dosya izinleri gerekir")

#: Testlerde kullanılan uydurma değer.
SAMPLE = "test-" + "x" * MIN_TOKEN_LENGTH


@pytest.fixture
def token_file(tmp_path: Path) -> Path:
    return create_token_file(tmp_path / "erp.token")


# ---------------------------------------------------------------------------
# Adresler
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("localhost", True),
        ("LOCALHOST", True),
        ("127.0.0.1", True),
        ("127.9.9.9", True),
        ("::1", True),
        ("[::1]", True),
        ("0.0.0.0", False),
        ("::", False),
        ("192.168.1.10", False),
        ("localhost.ornek.com", False),
        ("127.0.0.1.ornek.com", False),
        ("", False),
        (None, False),
    ],
)
def test_is_loopback_host(host: str | None, expected: bool) -> None:
    assert is_loopback_host(host) is expected


@pytest.mark.parametrize("url", ["https://mcp.ornek.com/mcp", "http://127.0.0.1:8101/mcp", "http://[::1]:8101/mcp"])
def test_safe_urls_are_accepted(url: str) -> None:
    check_http_url(url)


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("http://mcp.ornek.com:8101/mcp", "şifresiz HTTP"),
        ("ftp://mcp.ornek.com/x", "Geçersiz MCP sunucu adresi"),
        ("mcp.ornek.com/mcp", "Geçersiz MCP sunucu adresi"),
        ("https://kullanici:deneme@mcp.ornek.com/mcp", "kullanıcı adı/parola"),
    ],
)
def test_unsafe_urls_are_rejected(url: str, message: str) -> None:
    with pytest.raises(ValueError, match=message) as error:
        check_http_url(url)
    assert "deneme" not in str(error.value)


def test_insecure_http_can_be_allowed_and_urls_are_redacted() -> None:
    check_http_url("http://10.0.0.5:8101/mcp", allow_insecure_http=True)
    assert redact_url("https://u:p@mcp.ornek.com:8443/mcp?token=gizli#x") == "https://mcp.ornek.com:8443/mcp"


# ---------------------------------------------------------------------------
# Token dosyaları
# ---------------------------------------------------------------------------


def test_create_token_file(tmp_path: Path) -> None:
    path = create_token_file(tmp_path / "alt" / "erp.token")
    token = read_secret_file(path, min_length=MIN_TOKEN_LENGTH)
    assert len(token) >= MIN_TOKEN_LENGTH
    with pytest.raises(FileExistsError):
        create_token_file(path)
    assert read_secret_file(path) == token  # var olan dosya değişmez
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "boş:"),
        (b"  \n", "boş:"),
        (b"kisa", "en az"),
        (f"{SAMPLE}\nX-Baslik: 1".encode(), "tek bir ASCII satır"),
        (f"{SAMPLE} iki".encode(), "tek bir ASCII satır"),
        (f"{SAMPLE}ş".encode(), "tek bir ASCII satır"),
        (SAMPLE.encode("utf-16"), "okunamadı"),
    ],
)
def test_invalid_token_files(tmp_path: Path, content: bytes, message: str) -> None:
    path = tmp_path / "erp.token"
    path.write_bytes(content)
    with pytest.raises(SecretFileError, match=message) as error:
        read_secret_file(path, min_length=MIN_TOKEN_LENGTH)
    assert SAMPLE not in str(error.value)


def test_token_file_with_bom_and_missing_file(tmp_path: Path) -> None:
    path = tmp_path / "erp.token"
    path.write_text(f"{SAMPLE}\n", encoding="utf-8-sig")
    assert read_secret_file(path) == SAMPLE
    with pytest.raises(SecretFileError, match="okunamadı"):
        read_secret_file(tmp_path / "yok")


# ---------------------------------------------------------------------------
# Bearer token ara katmanı
# ---------------------------------------------------------------------------


def _request(headers: list[tuple[bytes, bytes]], scope_type: str = "http") -> tuple[list[str], list[dict[str, Any]]]:
    reached: list[str] = []
    sent: list[dict[str, Any]] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        reached.append(scope["type"])

    async def receive() -> dict[str, Any]:
        return {"type": "http.request"}

    async def send(message: Any) -> None:
        sent.append(message)

    middleware = http.BearerTokenMiddleware(app, SAMPLE)
    asyncio.run(middleware({"type": scope_type, "headers": headers}, receive, send))
    return reached, sent


@pytest.mark.parametrize("scheme", ["Bearer", "bearer", "BEARER"])
def test_valid_token_reaches_the_app(scheme: str) -> None:
    reached, sent = _request([(b"host", b"x"), (b"authorization", f"{scheme} {SAMPLE}".encode())])
    assert reached == ["http"] and sent == []


@pytest.mark.parametrize(
    "headers",
    [
        [],
        [(b"authorization", b"")],
        [(b"authorization", b"Bearer")],
        [(b"authorization", b"Bearer yanlis")],
        [(b"authorization", SAMPLE.encode())],
        [(b"authorization", f"Basic {SAMPLE}".encode())],
        [(b"authorization", f"Bearer {SAMPLE}x".encode())],
        [(b"authorization", f"Bearer {SAMPLE}".encode()), (b"authorization", b"Bearer yanlis")],
    ],
)
def test_invalid_token_is_rejected_with_401(headers: list[tuple[bytes, bytes]]) -> None:
    reached, sent = _request(headers)
    assert reached == []
    assert sent[0]["status"] == 401
    response_headers = dict(sent[0]["headers"])
    assert response_headers[b"www-authenticate"].startswith(b"Bearer ")
    assert int(response_headers[b"content-length"]) == len(sent[1]["body"])
    assert SAMPLE.encode() not in sent[1]["body"]


def test_lifespan_passes_and_websocket_is_closed() -> None:
    assert _request([], "lifespan") == (["lifespan"], [])
    reached, sent = _request([], "websocket")
    assert reached == [] and sent == [{"type": "websocket.close", "code": 1008}]


# ---------------------------------------------------------------------------
# Sunucunun başlatılması
# ---------------------------------------------------------------------------


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[dict[str, Any]]:
    """uvicorn'u başlatmadan ``run_server`` çağrılarını kaydeder; süreç geneli ayarlar test sonunda geri alınır."""
    import uvicorn

    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **options: calls.append({"app": app, **options}))
    monkeypatch.setattr(common, "configure_store", lambda *args, **kwargs: calls.append({"store": kwargs}))
    monkeypatch.setattr(common, "_REPORTS_DIR", tmp_path)
    return calls


def _serve(*args: str) -> None:
    common.run_server(common.ExportMCPServer("deneme"), ["--transport", "streamable-http", *args])


def test_public_bind_requires_a_token(served, token_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        _serve("--host", "0.0.0.0")
    assert error.value.code == 2
    assert "--auth-token-file" in capsys.readouterr().err
    assert not any("app" in call for call in served)

    _serve("--host", "0.0.0.0", "--auth-token-file", str(token_file))
    assert isinstance(served[-1]["app"], http.BearerTokenMiddleware)
    assert served[-1]["host"] == "0.0.0.0"


def test_loopback_without_token_and_explicit_opt_out(served) -> None:
    _serve("--port", "8123")
    assert served[-1]["host"] == "127.0.0.1" and served[-1]["port"] == 8123
    assert not isinstance(served[-1]["app"], http.BearerTokenMiddleware)

    _serve("--host", "0.0.0.0", "--allow-insecure-no-auth")
    assert served[-1]["host"] == "0.0.0.0"


def test_sse_transport_is_protected_too(served, token_file: Path) -> None:
    common.run_server(
        common.ExportMCPServer("deneme"), ["--transport", "sse", "--auth-token-file", str(token_file)]
    )
    assert isinstance(served[-1]["app"], http.BearerTokenMiddleware)


@pytest.mark.parametrize(
    "args",
    [
        ("--auth-token-file", "olmayan.token"),
        ("--auth-tokn-file", "x"),  # yanlış yazılan güvenlik seçeneği sessizce yok sayılmaz
        ("--tls-cert", "olmayan-sertifika"),
        ("--tls-cert", "olmayan-sertifika", "--tls-key", "olmayan-dosya"),
    ],
)
def test_invalid_server_options_stop_startup(served, args: tuple[str, ...]) -> None:
    with pytest.raises(SystemExit) as error:
        _serve(*args)
    assert error.value.code == 2
    assert not any("app" in call for call in served)


def test_tls_files_and_privacy_flags_are_applied(served, tmp_path: Path) -> None:
    certificate, private = tmp_path / "sertifika.txt", tmp_path / "ozel.txt"
    certificate.touch()
    private.touch()
    _serve("--tls-cert", str(certificate), "--tls-key", str(private), "--pseudonymize-customers")
    assert served[-1]["ssl_certfile"] == str(certificate)
    assert served[-1]["ssl_keyfile"] == str(private)
    policy = served[0]["store"]["privacy"]
    assert policy.pseudonymize_customers and not policy.redact_contact_details


def test_allowed_hosts_enable_dns_rebinding_protection() -> None:
    assert http.transport_security_settings([]) is None
    settings = http.transport_security_settings(["mcp.sirket.local:*"])
    assert settings.enable_dns_rebinding_protection is True
    assert settings.allowed_hosts == ["mcp.sirket.local:*"]
    assert "https://mcp.sirket.local:*" in settings.allowed_origins


# ---------------------------------------------------------------------------
# İstemci tarafı
# ---------------------------------------------------------------------------


def _http_config(**fields: Any) -> MCPServerConfig:
    return MCPServerConfig(name="uzak", transport="http", **fields)


def test_client_reads_bearer_token_from_file(token_file: Path) -> None:
    config = _http_config(
        url="https://mcp.ornek.com/mcp",
        headers={"X-Istemci": "1", "authorization": "eski"},
        bearer_token_file=str(token_file),
    )
    headers = MCPConnectionManager.http_headers(config)
    assert headers == {"X-Istemci": "1", "Authorization": f"Bearer {read_secret_file(token_file)}"}
    assert config.headers["authorization"] == "eski"  # yapılandırma değiştirilmez


def test_client_rejects_insecure_or_broken_configuration(tmp_path: Path) -> None:
    with pytest.raises(MCPConnectionError, match="okunamadı"):
        MCPConnectionManager.http_headers(
            _http_config(url="https://mcp.ornek.com/mcp", bearer_token_file=str(tmp_path / "yok"))
        )

    async def failures() -> dict[str, str]:
        async with MCPConnectionManager({"uzak": _http_config(url="http://mcp.ornek.com/mcp")}) as manager:
            await manager.connect()
            return manager.failed_servers

    assert "şifresiz HTTP" in asyncio.run(failures())["uzak"]
    allowed = _http_config(url="http://mcp.ornek.com/mcp", allow_insecure_http=True)
    assert MCPConnectionManager.http_headers(allowed) == {}


# ---------------------------------------------------------------------------
# Yapılandırma denetimi
# ---------------------------------------------------------------------------


def _audit(tmp_path: Path, *servers: MCPServerConfig, privacy: PrivacySettings | None = None) -> dict[str, str]:
    settings = Settings(data_dir=tmp_path / "veri", reports_dir=tmp_path / "rapor")
    if privacy is not None:
        settings.privacy = privacy
    config = AppConfig(
        config_dir=tmp_path, settings=settings, mcp_servers={server.name: server for server in servers}, workflows={}
    )
    report = audit_config(config)
    json.dumps(report.to_dict(), ensure_ascii=False)
    return {finding.code: finding.severity for finding in report.findings}


def test_audit_default_configuration_has_no_warnings(tmp_path: Path) -> None:
    findings = _audit(tmp_path, MCPServerConfig(name="erp", command="python"))
    assert set(findings.values()) == {"info"}


def test_audit_reports_insecure_servers(tmp_path: Path, token_file: Path) -> None:
    findings = _audit(
        tmp_path,
        _http_config(url="http://mcp.ornek.com/mcp?token=abc", headers={"Authorization": "Bearer abc"}),
        MCPServerConfig(name="yerel", command="python", env={"ERP_TOKEN": "abc", "DIL": "tr"}),
    )
    assert findings["insecure-http"] == "error"
    assert findings["secret-in-url"] == "warning"
    assert findings["plaintext-secret"] == "warning"

    assert _audit(tmp_path, _http_config(url="https://mcp.ornek.com/mcp"))["http-no-auth"] == "warning"
    missing = _http_config(url="https://mcp.ornek.com/mcp", bearer_token_file=str(tmp_path / "yok"))
    assert _audit(tmp_path, missing)["token-file-invalid"] == "error"
    allowed = _http_config(
        url="http://mcp.ornek.com/mcp", bearer_token_file=str(token_file), allow_insecure_http=True
    )
    assert _audit(tmp_path, allowed)["insecure-http-allowed"] == "warning"
    good = _http_config(url="https://mcp.ornek.com/mcp", bearer_token_file=str(token_file))
    assert set(_audit(tmp_path, good).values()) == {"info"}
    disabled = _http_config(url="http://mcp.ornek.com/mcp", enabled=False)
    assert "insecure-http" not in _audit(tmp_path, disabled)


def test_audit_finds_api_keys_without_printing_them(tmp_path: Path) -> None:
    value = "sk-ant-" + "ornek0" * 4  # uydurma
    (tmp_path / "settings.yaml").write_text(f"not: {value}\n", encoding="utf-8")
    config = AppConfig(
        config_dir=tmp_path,
        settings=Settings(data_dir=tmp_path / "veri", reports_dir=tmp_path / "rapor"),
        mcp_servers={},
        workflows={},
    )
    report = audit_config(config)
    assert [finding.code for finding in report.errors] == ["api-key-in-config"]
    assert not report.ok
    assert value not in json.dumps(report.to_dict())


def test_audit_reports_privacy_settings(tmp_path: Path) -> None:
    findings = _audit(tmp_path, privacy=PrivacySettings(redact_contact_details=False))
    assert findings["privacy-contact-details"] == "warning"
    assert _audit(tmp_path, privacy=PrivacySettings(pseudonymize_sales_reps=True, pseudonymize_customers=True)) == {}


@posix_only
def test_audit_reports_open_permissions(tmp_path: Path, token_file: Path) -> None:
    (tmp_path / "rapor").mkdir()
    (tmp_path / "rapor").chmod(0o755)
    token_file.chmod(0o644)
    server = _http_config(url="https://mcp.ornek.com/mcp", bearer_token_file=str(token_file))
    findings = _audit(tmp_path, server)
    assert findings["directory-permissions"] == "warning"
    assert findings["token-file-permissions"] == "warning"
