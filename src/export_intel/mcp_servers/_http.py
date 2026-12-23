"""MCP sunucularının HTTP (streamable-http / sse) taşımada güvenli yayınlanması.

- **Kimlik doğrulama:** ``--auth-token-file`` ile verilen token, her HTTP isteğinde ``Authorization: Bearer
  <token>`` başlığıyla sabit zamanlı karşılaştırılarak doğrulanır; geçersiz isteklere 401 döner. Token komut
  satırına yazılmaz (süreç listesinde görünürdü); yalnızca sahibinin okuyabildiği bir dosyadan okunur.
- **Ağa açma koruması:** döngü adresi (127.0.0.1, localhost, ::1) dışındaki bir adresi token olmadan dinlemek
  reddedilir. Kimlik doğrulamayı başka bir katman (ör. ters vekil sunucu) yapıyorsa bu bilinçli olarak
  ``--allow-insecure-no-auth`` ile aşılabilir.
- **TLS:** ``--tls-cert`` / ``--tls-key`` ile sunucu doğrudan HTTPS üzerinden yayınlanabilir. Ağa açık bir sunucuda
  TLS'i sunucunun kendisi veya önündeki ters vekil sunucu sağlamalıdır; aksi halde token ve veriler açık metin taşınır.
- **DNS rebinding koruması:** MCP SDK'sı döngü adreslerinde Host/Origin denetimini kendiliğinden açar. Ağa açık
  sunucularda ``--allowed-host`` ile kabul edilecek Host değerleri verilirse denetim bu adreslerle açılır.
"""

from __future__ import annotations

import hmac
import json
import logging
from collections.abc import Awaitable, Callable, MutableMapping, Sequence
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from export_intel.security import MIN_TOKEN_LENGTH, is_loopback_host, is_private_file, read_secret_file

logger = logging.getLogger(__name__)

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

REALM = "export-intel"


class HTTPSecurityError(RuntimeError):
    """HTTP sunucusu güvenli olmayan ayarlarla başlatılmak istendiğinde fırlatılır."""


class BearerTokenMiddleware:
    """HTTP isteklerinde ``Authorization: Bearer <token>`` başlığını doğrulayan ASGI ara katmanı.

    Karşılaştırma ``hmac.compare_digest`` ile sabit zamanlıdır. ``lifespan`` kapsamı (sunucu açılış/kapanış
    olayları) doğrudan iç uygulamaya iletilir; HTTP ve WebSocket istekleri token ister.
    """

    def __init__(self, app: ASGIApp, token: str, *, realm: str = REALM) -> None:
        if not token:
            raise ValueError("Token boş olamaz.")
        self.app = app
        self._token = token.encode("utf-8")
        self._challenge = f'Bearer realm="{realm}"'.encode("ascii")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") == "lifespan" or self.is_authorized(scope):
            await self.app(scope, receive, send)
            return
        if scope.get("type") == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        body = json.dumps(
            {"error": "unauthorized", "message": "Geçerli bir Bearer token gerekli."}, ensure_ascii=False
        ).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"www-authenticate", self._challenge),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    def is_authorized(self, scope: Scope) -> bool:
        values = [value for key, value in scope.get("headers") or [] if key.lower() == b"authorization"]
        if len(values) != 1:
            return False
        scheme, _, credentials = bytes(values[0]).strip().partition(b" ")
        if scheme.lower() != b"bearer":
            return False
        return hmac.compare_digest(credentials.strip(), self._token)


def load_auth_token(token_file: str | None) -> str | None:
    """``--auth-token-file`` dosyasındaki token; dosya verilmediyse ``None``."""
    if not token_file:
        return None
    try:
        token = read_secret_file(token_file, min_length=MIN_TOKEN_LENGTH)
    except ValueError as exc:
        raise HTTPSecurityError(str(exc)) from exc
    if not is_private_file(token_file):
        logger.warning("Token dosyasını diğer kullanıcılar okuyabiliyor; `chmod 600 %s` önerilir.", token_file)
    return token


def check_bind(host: str, token: str | None, *, allow_insecure_no_auth: bool = False) -> None:
    """Ağa açık bir adresin token olmadan dinlenmesini engeller."""
    if token or is_loopback_host(host):
        return
    if not allow_insecure_no_auth:
        raise HTTPSecurityError(
            f"'{host}' adresi ağa açık; kimlik doğrulaması olmadan yayınlanmaz. Token'ı bir dosyaya yazıp "
            "--auth-token-file ile verin (oluşturmak için: export-intel create-token <dosya>) veya kimlik doğrulamayı "
            "ters vekil sunucu yapıyorsa --allow-insecure-no-auth kullanın."
        )
    logger.warning("'%s' adresi kimlik doğrulaması olmadan dinleniyor (--allow-insecure-no-auth).", host)


def check_tls(host: str, tls_cert: str | None, tls_key: str | None) -> None:
    """TLS dosyalarını denetler; ağa açık sunucu TLS'siz başlatılıyorsa uyarır."""
    if bool(tls_cert) != bool(tls_key):
        raise HTTPSecurityError("--tls-cert ve --tls-key birlikte verilmelidir.")
    for path in (tls_cert, tls_key):
        if path and not Path(path).is_file():
            raise HTTPSecurityError(f"TLS dosyası bulunamadı: {path}")
    if not tls_cert and not is_loopback_host(host):
        logger.warning(
            "'%s' adresi TLS olmadan dinleniyor; önünde HTTPS sağlayan bir ters vekil sunucu yoksa token ve veriler "
            "ağda açık metin taşınır (--tls-cert / --tls-key).",
            host,
        )


def transport_security_settings(allowed_hosts: Sequence[str]) -> Any:
    """``--allowed-host`` değerleriyle DNS rebinding korumasını açan ``TransportSecuritySettings``."""
    if not allowed_hosts:
        return None
    from mcp.server.transport_security import TransportSecuritySettings

    hosts = [host.strip() for host in allowed_hosts if host.strip()]
    origins = [f"{scheme}://{host}" for host in hosts for scheme in ("https", "http")]
    return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins)


def build_http_app(
    mcp: MCPServer,
    transport: str,
    *,
    host: str,
    token: str | None,
    allowed_hosts: Sequence[str] = (),
) -> ASGIApp:
    """MCP sunucusunun ASGI uygulaması; token verildiyse Bearer doğrulamasıyla sarmalanır."""
    security = transport_security_settings(allowed_hosts)
    if transport == "streamable-http":
        app = mcp.streamable_http_app(transport_security=security, host=host)
    elif transport == "sse":
        app = mcp.sse_app(transport_security=security, host=host)
    else:
        raise ValueError(f"HTTP taşıma değil: {transport}")
    return BearerTokenMiddleware(app, token) if token else app


def serve_http(
    mcp: MCPServer,
    transport: str,
    *,
    host: str,
    port: int,
    token: str | None,
    allowed_hosts: Sequence[str] = (),
    allow_insecure_no_auth: bool = False,
    tls_cert: str | None = None,
    tls_key: str | None = None,
    log_level: str = "warning",
) -> None:
    """Güvenlik denetimlerinden sonra sunucuyu uvicorn ile yayınlar."""
    check_bind(host, token, allow_insecure_no_auth=allow_insecure_no_auth)
    check_tls(host, tls_cert, tls_key)
    app = build_http_app(mcp, transport, host=host, token=token, allowed_hosts=allowed_hosts)

    import uvicorn

    logger.info(
        "%s MCP sunucusu %s:%s adresinde (%s) yayında; kimlik doğrulama: %s",
        mcp.name,
        host,
        port,
        transport,
        "Bearer token" if token else "yok",
    )
    uvicorn.run(
        app, host=host, port=port, log_level=log_level.lower(), ssl_certfile=tls_cert, ssl_keyfile=tls_key
    )
