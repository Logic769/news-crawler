"""Fetch a news article URL and extract title/content with GNE."""

import errno
import functools
import http.client
import json
import logging
import os
import re
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable
from html import unescape
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

from lxml import etree

import analysis_contract
from gne import GeneralNewsExtractor, NoContentException
from html_sanitize import sanitize_body_html

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0 Safari/537.36"
    ),
    # 新闻页普遍开启压缩，实测传输量降到 25%~66%；解压后才是原始 HTML。
    "Accept-Encoding": "gzip",
}


LOG = logging.getLogger("url_extract")

MIN_CONTENT_LENGTH = 100

# 证书校验失败时的降级开关。默认关闭：曾出现过“遇到证书链不规范就静默换成
# 不校验上下文重试”，等于对这类站点主动放弃 MITM 防护且不留痕。需要抓取
# 政府站等自签/链异常站点时，显式设置 NEWS_INSECURE_SSL=1，并接受日志里的
# WARNING。
INSECURE_SSL_ENV = "NEWS_INSECURE_SSL"
_TRUE_ENV_VALUES = frozenset({"1", "true", "yes", "on"})

# 直接抓取被“拒绝”时浏览器才有意义（反爬/风控通常会放过真实浏览器）；
# 404/410/500 这类错误渲染后仍然是同样的错误，回退只会白等一次浏览器启动。
BROWSER_FALLBACK_HTTP_CODES = frozenset({401, 403, 406, 429})

# SSLContext 创建一次约 20ms，模块级复用避免每个请求都重新加载 CA 证书。
_SSL_CONTEXT = ssl.create_default_context()
_LEGACY_SSL_CONTEXT: ssl.SSLContext | None = None
_UNVERIFIED_SSL_CONTEXT: ssl.SSLContext | None = None
_SSL_CONTEXT_LOCK = threading.Lock()


def _insecure_ssl_allowed() -> bool:
    """是否允许证书校验失败后降级重试（默认不允许）。"""
    return os.environ.get(INSECURE_SSL_ENV, "").strip().lower() in _TRUE_ENV_VALUES


def _legacy_ssl_context() -> ssl.SSLContext:
    """创建允许旧式 TLS 重协商的严格校验上下文（部分政务站点需要）。"""
    global _LEGACY_SSL_CONTEXT
    with _SSL_CONTEXT_LOCK:
        if _LEGACY_SSL_CONTEXT is None:
            context = ssl.create_default_context()
            if hasattr(ssl, "OP_LEGACY_SERVER_CONNECT"):
                context.options |= ssl.OP_LEGACY_SERVER_CONNECT
            _LEGACY_SSL_CONTEXT = context
        return _LEGACY_SSL_CONTEXT


def _unverified_ssl_context() -> ssl.SSLContext:
    """惰性创建“不校验证书”的上下文，仅在 NEWS_INSECURE_SSL 显式开启时使用。"""
    global _UNVERIFIED_SSL_CONTEXT
    with _SSL_CONTEXT_LOCK:
        if _UNVERIFIED_SSL_CONTEXT is None:
            context = ssl._create_unverified_context()
            if hasattr(ssl, "OP_LEGACY_SERVER_CONNECT"):
                context.options |= ssl.OP_LEGACY_SERVER_CONNECT
            _UNVERIFIED_SSL_CONTEXT = context
        return _UNVERIFIED_SSL_CONTEXT


def absolute_url(base: str, value: str) -> str:
    """把相对/协议相对地址补全为绝对 URL；无法解析时原样返回。"""
    text = (value or "").strip()
    if not text:
        return ""
    if text.startswith(("http://", "https://")):
        return text
    try:
        return urljoin(base, text) if base else text
    except ValueError:
        return ""


ALLOWED_IMAGE_SCHEMES = ("http://", "https://")


def normalize_images(images, base_url: str) -> list[str]:
    """把抽取结果里的相对图片地址补全为绝对 URL，并去掉空值。

    只保留 http/https：data:、javascript:、ftp: 等 scheme 不该出现在图片
    列表里，下游按 URL 直接取图时会失败或带来风险，这里一并过滤。
    """
    if not images:
        return []
    resolved: list[str] = []
    for item in images:
        url = absolute_url(base_url, str(item))
        if not url or not url.lower().startswith(ALLOWED_IMAGE_SCHEMES):
            continue
        if url not in resolved:
            resolved.append(url)
    return resolved


def normalize_images_for_update(images, base_url: str) -> list[str] | None:
    """归一化图片列表，空结果返回 None 表示"本次未提供"。

    GNE 抽不到图片不等于页面确实没有图片，调用方不应把空结果当成"明确
    无图"去清空历史值；save_article 只把显式的 [] 视为清空。
    """
    return normalize_images(images, base_url) or None


_SENSITIVE_REDIRECT_HEADERS = frozenset(
    {
        "cookie",
        "cookie2",
        "authorization",
        "proxy-authorization",
        "x-api-key",
        "x-auth-token",
        "x-access-token",
        "x-token",
        "token",
    }
)


def _is_sensitive_redirect_header(name: str) -> bool:
    lowered = name.lower()
    return (
        lowered in _SENSITIVE_REDIRECT_HEADERS
        or "token" in lowered
        or "api-key" in lowered
        or lowered.endswith("apikey")
    )


_HTTP_SCHEMES = frozenset({"http", "https"})


def _require_http_url(url: str) -> None:
    """Reject non-http(s) URLs before urllib can dispatch File/FTP handlers."""
    try:
        scheme = urlsplit(url).scheme.lower()
    except ValueError as exc:
        raise ValueError(f"URL 格式不合法: {exc}") from exc
    if scheme not in _HTTP_SCHEMES:
        raise ValueError(f"只允许 http:// 或 https:// 地址: {url!r}")


def _uses_environment_proxy(url: str) -> bool:
    """Whether urllib would route this URL through an environment/system proxy."""
    try:
        # 与 ProxyHandler.proxy_open 使用同一个 req.host（含显式端口、已 unquote）
        # 判断 NO_PROXY/代理豁免，避免两边结论不同导致直连绕过 pinned 校验。
        request = urllib.request.Request(url)
        scheme = request.type.lower()
        hostport = request.host
    except ValueError:
        return False
    try:
        proxies = urllib.request.getproxies()
    except Exception:  # noqa: BLE001 - proxy discovery must not break fetching
        return False
    if not isinstance(proxies, dict) or not proxies.get(scheme):
        return False
    try:
        return not urllib.request.proxy_bypass(hostport)
    except Exception:  # noqa: BLE001
        return True


def _websocket_validation_url(url: str) -> str | None:
    """Map ws/wss to the equivalent http(s) URL for the shared URL policy."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    scheme = {"ws": "http", "wss": "https"}.get(parts.scheme.lower())
    if scheme is None:
        return None
    return urlunsplit((scheme, parts.netloc, parts.path or "/", parts.query, ""))


def _strip_non_http_handlers(opener: urllib.request.OpenerDirector) -> None:
    """Drop handlers that can open local files or non-HTTP schemes."""
    handlers = getattr(opener, "handlers", None)
    if not isinstance(handlers, list):
        return
    forbidden_types = (
        urllib.request.FileHandler,
        urllib.request.FTPHandler,
        urllib.request.DataHandler,
    )
    forbidden = [handler for handler in handlers if isinstance(handler, forbidden_types)]
    if not forbidden:
        return
    handlers[:] = [handler for handler in handlers if handler not in forbidden]

    def _prune(table: object) -> None:
        if not isinstance(table, dict):
            return
        for key in list(table):
            value = table[key]
            if isinstance(value, list):
                kept = [handler for handler in value if handler not in forbidden]
                if kept:
                    table[key] = kept
                else:
                    del table[key]
            elif isinstance(value, dict):
                _prune(value)

    for attr in ("handle_open", "handle_error", "process_request", "process_response"):
        _prune(getattr(opener, attr, None))


def _same_origin(left: str, right: str) -> bool:
    """两个 URL 的 scheme + host + port 是否一致（用于判断能否带凭据跟转）。"""
    origins: list[tuple[str, str, int]] = []
    for value in (left, right):
        try:
            parts = urlsplit(value)
        except ValueError:
            return False
        scheme = parts.scheme.lower()
        host = (parts.hostname or "").lower().strip("[]")
        try:
            port = parts.port if parts.port is not None else (443 if scheme == "https" else 80)
        except ValueError:
            return False
        if not host:
            return False
        origins.append((scheme, host, port))
    return origins[0] == origins[1]


class _ValidatingRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-check every redirect target before urllib follows it.

    跨 origin 的重定向还会剥掉 Cookie/Authorization：urllib 默认把原请求头
    原样复制给新目标（只去掉 Content-Length/Content-Type），一个恶意 302
    就能把接口凭据送到第三方。
    """

    def __init__(self, validator: Callable[[str], None]) -> None:
        super().__init__()
        self._validator = validator

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        self._validator(newurl)
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None and not _same_origin(req.full_url, newurl):
            for store in (new_req.headers, new_req.unredirected_hdrs):
                for name in list(store):
                    if _is_sensitive_redirect_header(name):
                        del store[name]
        return new_req


def _ip_literal_url(ip: str, *, port: int | None = None, scheme: str = "https") -> str:
    """构造仅用于地址校验的 IP 字面量 URL。

    连接层校验必须带上真实 scheme 与 port：可信端点按 (IP, 配置端口) 登记，
    固定成 https:443 会让 http 或非 443 端口的内网列表站点被误拒。
    """
    host = f"[{ip}]" if ":" in ip else ip
    suffix = "" if port is None else f":{port}"
    return f"{scheme}://{host}{suffix}/"


def _validated_create_connection(
    host: str,
    port: int,
    timeout: float | None,
    url_validator: Callable[[str], None],
    *,
    ssl_context: ssl.SSLContext | None = None,
    server_hostname: str | None = None,
    scheme: str = "https",
    deadline: float | None = None,
    deadline_state: dict[str, Any] | None = None,
    watchdog: Any = None,
):
    """解析一次主机并在连接前校验「即将连接的那个 IP」。

    与「抓取前 getaddrinfo 校验一次」不同，这里是「解析 → 校验 → 用同一 sockaddr
    连接」原子完成，中间没有重新解析，从而消除 DNS rebinding（TOCTOU）绕过面。
    """
    try:
        infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    except OSError as exc:
        raise urllib.error.URLError(f"无法解析主机 {host}: {exc}") from exc
    last_error: Exception | None = None
    connection_validator = getattr(url_validator, "validate_connection", None)
    for family, socktype, proto, _canon, sockaddr in infos:
        ip = str(sockaddr[0]).split("%", 1)[0]
        # 用带真实 scheme/port 的 IP 字面量 URL 复用同一套地址策略校验该 IP。
        # 信任型 validator 可提供 validate_connection(host, ip, port, scheme)，
        # 它以原始 hostname 为准，避免“攻击域名 rebinding 到可信内网 IP”时
        # 仅凭 IP:port 被误当作可信端点。
        if callable(connection_validator):
            connection_validator(host, ip, port, scheme)
        else:
            url_validator(_ip_literal_url(ip, port=port, scheme=scheme))
        attempt_timeout = _deadline_timeout(deadline) if deadline is not None else timeout
        sock = socket.socket(family, socktype, proto)
        sock.settimeout(attempt_timeout)
        if watchdog is not None:
            watchdog.rebind(sock)
        try:
            sock.connect(sockaddr)
        except OSError as exc:
            last_error = exc
            try:
                sock.close()
            except OSError:
                pass
            continue
        if ssl_context is not None:
            try:
                if deadline is not None:
                    sock.settimeout(_deadline_timeout(deadline))
                if watchdog is not None:
                    watchdog.rebind(sock)
                wrapped = ssl_context.wrap_socket(
                    sock, server_hostname=server_hostname or host
                )
            except BaseException:
                if (
                    deadline is not None
                    and deadline_state is not None
                    and _MONOTONIC() >= deadline
                ):
                    deadline_state["expired"] = True
                try:
                    sock.close()
                except OSError:
                    pass
                raise
            sock = wrapped
            if watchdog is not None:
                watchdog.rebind(sock)
        return sock
    raise last_error or OSError(f"无法连接到 {host}")


# 注意：pinned 连接通过覆盖 connect() 直接连“DNS 解析后的真实 IP”，因此不能
# 用于走代理的跳：经代理时只能看到代理 IP，无法用真实目标地址做校验。
# API extract / 接口型源 / 列表页禁用环境代理（ProxyHandler({})），每一跳都
# 钉扎直连；爬虫文章详情传 pin_connection=False 时保留环境代理，并由下面
# 的 handler 逐跳判断：命中代理的跳走普通连接（交给代理），未命中代理的跳
# （含重定向后落到 NO_PROXY 或该 scheme 无代理的目标）仍走 pinned 连接，
# 避免「首跳走代理、后续跳直连」时绕过连接层 IP 校验（DNS rebinding）。
def _request_is_proxied(req: urllib.request.Request) -> bool:
    """Whether urllib's ProxyHandler has routed this hop through a proxy."""
    if getattr(req, "_tunnel_host", None):
        return True
    has_proxy = getattr(req, "has_proxy", None)
    return bool(has_proxy()) if callable(has_proxy) else False


_MONOTONIC = time.monotonic


class _RequestWatchdog:
    """Absolute-deadline watchdog for one HTTP exchange (headers + body).

    urllib's timeout is per socket operation: a peer that drips response
    headers one byte at a time resets it on every recv and can keep the thread
    blocked past MAX_FETCH_TOTAL_SECONDS. The watchdog shuts the active socket
    down at the absolute deadline so getresponse() / read1() unblock promptly.
    It is always cancelled in the caller's finally block.
    """

    def __init__(self, deadline: float, state: dict[str, Any]) -> None:
        self._deadline = float(deadline)
        self._state = state
        self._sock: Any = None
        self._timer: threading.Timer | None = None
        self._cancelled = False
        self._lock = threading.Lock()

    def start(self, sock: Any = None) -> None:
        with self._lock:
            if self._cancelled:
                return
            if sock is not None:
                self._sock = sock
            if self._timer is None:
                delay = max(0.0, self._deadline - _MONOTONIC())
                timer = threading.Timer(delay, self._expire)
                timer.daemon = True
                self._timer = timer
                timer.start()

    def rebind(self, sock: Any) -> None:
        if sock is None:
            return
        with self._lock:
            if not self._cancelled:
                self._sock = sock

    def _expire(self) -> None:
        with self._lock:
            self._state["expired"] = True
            sock = self._sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            timer = self._timer
            self._timer = None
            self._sock = None
        if timer is not None:
            timer.cancel()


def _deadline_timeout(deadline: float) -> float:
    remaining = deadline - _MONOTONIC()
    if remaining <= 0:
        raise TimeoutError("总时限预算已耗尽")
    return max(0.001, min(PER_OP_TIMEOUT, remaining))


def _prepare_deadline_connect(conn: Any) -> None:
    conn.timeout = _deadline_timeout(conn._abs_deadline)
    conn._watchdog.start()


def _finish_deadline_connect(conn: Any) -> None:
    conn._watchdog.rebind(conn.sock)
    if conn._abs_deadline - _MONOTONIC() <= 0:
        conn._deadline_state["expired"] = True
        raise TimeoutError("总时限预算已耗尽")


def _deadline_create_connection(
    host: str,
    port: int,
    deadline: float,
    deadline_state: dict[str, Any],
    watchdog: _RequestWatchdog,
    source_address: tuple[str, int] | None = None,
):
    """socket.create_connection with an absolute deadline and early watchdog bind.

    Each address attempt gets only the remaining budget, and the watchdog owns the
    socket before connect() blocks so an expired deadline can shut it down even
    while the TCP handshake is still in progress.
    """
    try:
        infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    except OSError as exc:
        raise urllib.error.URLError(f"无法解析主机 {host}: {exc}") from exc
    last_error: Exception | None = None
    for family, socktype, proto, _canon, sockaddr in infos:
        sock = None
        try:
            sock = socket.socket(family, socktype, proto)
            if source_address:
                sock.bind(source_address)
            sock.settimeout(_deadline_timeout(deadline))
            watchdog.rebind(sock)
            sock.connect(sockaddr)
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError as exc:
                if getattr(exc, "errno", None) != errno.ENOPROTOOPT:
                    raise
            return sock
        except OSError as exc:
            last_error = exc
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            if _MONOTONIC() >= deadline:
                deadline_state["expired"] = True
                raise TimeoutError("总时限预算已耗尽") from exc
    raise last_error or OSError(f"无法连接到 {host}")


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(
        self,
        host: str,
        *,
        url_validator: Callable[[str], None],
        deadline: float | None = None,
        deadline_state: dict[str, Any] | None = None,
        watchdog: _RequestWatchdog | None = None,
        **kwargs: Any,
    ) -> None:
        if deadline is not None:
            kwargs["timeout"] = _deadline_timeout(deadline)
        super().__init__(host, **kwargs)
        self._url_validator = url_validator
        self._abs_deadline = deadline
        self._deadline_state = deadline_state
        self._watchdog = watchdog

    def connect(self) -> None:
        if self._abs_deadline is None:
            self.sock = _validated_create_connection(
                self.host, self.port, self.timeout, self._url_validator, scheme="http"
            )
            return
        _prepare_deadline_connect(self)
        try:
            self.sock = _validated_create_connection(
                self.host,
                self.port,
                self.timeout,
                self._url_validator,
                scheme="http",
                deadline=self._abs_deadline,
                deadline_state=self._deadline_state,
                watchdog=self._watchdog,
            )
        except Exception:
            if self._abs_deadline - _MONOTONIC() <= 0:
                if self._deadline_state is not None:
                    self._deadline_state["expired"] = True
            raise
        _finish_deadline_connect(self)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(
        self,
        host: str,
        *,
        url_validator: Callable[[str], None],
        deadline: float | None = None,
        deadline_state: dict[str, Any] | None = None,
        watchdog: _RequestWatchdog | None = None,
        **kwargs: Any,
    ) -> None:
        if deadline is not None:
            kwargs["timeout"] = _deadline_timeout(deadline)
        super().__init__(host, **kwargs)
        self._url_validator = url_validator
        self._abs_deadline = deadline
        self._deadline_state = deadline_state
        self._watchdog = watchdog

    def connect(self) -> None:
        context = getattr(self, "_context", None)
        if self._abs_deadline is None:
            self.sock = _validated_create_connection(
                self.host,
                self.port,
                self.timeout,
                self._url_validator,
                ssl_context=context,
                server_hostname=self.host,
                scheme="https",
            )
            return
        _prepare_deadline_connect(self)
        try:
            self.sock = _validated_create_connection(
                self.host,
                self.port,
                self.timeout,
                self._url_validator,
                ssl_context=context,
                server_hostname=self.host,
                scheme="https",
                deadline=self._abs_deadline,
                deadline_state=self._deadline_state,
                watchdog=self._watchdog,
            )
        except Exception:
            if self._abs_deadline - _MONOTONIC() <= 0:
                if self._deadline_state is not None:
                    self._deadline_state["expired"] = True
            raise
        _finish_deadline_connect(self)


class _DeadlineHTTPConnection(http.client.HTTPConnection):
    def __init__(
        self,
        host: str,
        *,
        deadline: float,
        deadline_state: dict[str, Any],
        watchdog: _RequestWatchdog,
        **kwargs: Any,
    ) -> None:
        kwargs["timeout"] = _deadline_timeout(deadline)
        super().__init__(host, **kwargs)
        self._abs_deadline = float(deadline)
        self._deadline_state = deadline_state
        self._watchdog = watchdog

    def connect(self) -> None:
        _prepare_deadline_connect(self)
        try:
            self.sock = _deadline_create_connection(
                self.host,
                self.port,
                self._abs_deadline,
                self._deadline_state,
                self._watchdog,
                getattr(self, "source_address", None),
            )
        except Exception:
            if self._abs_deadline - _MONOTONIC() <= 0:
                self._deadline_state["expired"] = True
            raise
        _finish_deadline_connect(self)


class _DeadlineHTTPSConnection(http.client.HTTPSConnection):
    def __init__(
        self,
        host: str,
        *,
        deadline: float,
        deadline_state: dict[str, Any],
        watchdog: _RequestWatchdog,
        **kwargs: Any,
    ) -> None:
        kwargs["timeout"] = _deadline_timeout(deadline)
        super().__init__(host, **kwargs)
        self._abs_deadline = float(deadline)
        self._deadline_state = deadline_state
        self._watchdog = watchdog

    def connect(self) -> None:
        _prepare_deadline_connect(self)
        try:
            sock = _deadline_create_connection(
                self.host,
                self.port,
                self._abs_deadline,
                self._deadline_state,
                self._watchdog,
                getattr(self, "source_address", None),
            )
            self.sock = sock
            tunnel_host = getattr(self, "_tunnel_host", None)
            if tunnel_host:
                self.sock.settimeout(_deadline_timeout(self._abs_deadline))
                tunnel = getattr(self, "_tunnel", None)
                if callable(tunnel):
                    tunnel()
            server_hostname = tunnel_host if tunnel_host else self.host
            self.sock.settimeout(_deadline_timeout(self._abs_deadline))
            self._watchdog.rebind(self.sock)
            ssl_context = getattr(self, "_context", None)
            if ssl_context is None:
                raise OSError("TLS context unavailable")
            self.sock = ssl_context.wrap_socket(
                self.sock, server_hostname=server_hostname
            )
        except Exception:
            if self._abs_deadline - _MONOTONIC() <= 0:
                self._deadline_state["expired"] = True
            raise
        _finish_deadline_connect(self)


class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(
        self,
        url_validator: Callable[[str], None],
        *,
        deadline: float | None = None,
        deadline_state: dict[str, Any] | None = None,
        watchdog: _RequestWatchdog | None = None,
    ) -> None:
        super().__init__()
        self._url_validator = url_validator
        self._deadline = deadline
        self._deadline_state = deadline_state
        self._watchdog = watchdog

    def http_open(self, req):  # noqa: ANN001
        if _request_is_proxied(req):
            # 本跳经代理：连接对象是代理主机，不做目标 IP 校验。
            if self._deadline is not None:
                return self.do_open(
                    functools.partial(
                        _DeadlineHTTPConnection,
                        deadline=self._deadline,
                        deadline_state=self._deadline_state,
                        watchdog=self._watchdog,
                    ),
                    req,
                )
            return self.do_open(http.client.HTTPConnection, req)
        deadline_kwargs: dict[str, Any] = {}
        if self._deadline is not None:
            deadline_kwargs = {
                "deadline": self._deadline,
                "deadline_state": self._deadline_state,
                "watchdog": self._watchdog,
            }
        return self.do_open(
            lambda host, **kw: _PinnedHTTPConnection(
                host, url_validator=self._url_validator, **deadline_kwargs, **kw
            ),
            req,
        )


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(
        self,
        url_validator: Callable[[str], None],
        context: ssl.SSLContext,
        *,
        deadline: float | None = None,
        deadline_state: dict[str, Any] | None = None,
        watchdog: _RequestWatchdog | None = None,
    ) -> None:
        super().__init__(context=context)
        self._url_validator = url_validator
        self._deadline = deadline
        self._deadline_state = deadline_state
        self._watchdog = watchdog

    def https_open(self, req):  # noqa: ANN001
        if _request_is_proxied(req):
            # 本跳经代理（CONNECT 隧道）：由代理解析并连接目标，不做目标 IP 校验。
            if self._deadline is not None:
                return self.do_open(
                    functools.partial(
                        _DeadlineHTTPSConnection,
                        deadline=self._deadline,
                        deadline_state=self._deadline_state,
                        watchdog=self._watchdog,
                    ),
                    req,
                    context=self._context,
                )
            return self.do_open(http.client.HTTPSConnection, req, context=self._context)
        deadline_kwargs: dict[str, Any] = {}
        if self._deadline is not None:
            deadline_kwargs = {
                "deadline": self._deadline,
                "deadline_state": self._deadline_state,
                "watchdog": self._watchdog,
            }
        return self.do_open(
            lambda host, **kw: _PinnedHTTPSConnection(
                host, url_validator=self._url_validator, **deadline_kwargs, **kw
            ),
            req,
            context=self._context,
        )


class _DeadlineHTTPHandler(urllib.request.HTTPHandler):
    def __init__(
        self,
        *,
        deadline: float,
        deadline_state: dict[str, Any],
        watchdog: _RequestWatchdog,
    ) -> None:
        super().__init__()
        self._deadline = deadline
        self._deadline_state = deadline_state
        self._watchdog = watchdog

    def http_open(self, req):  # noqa: ANN001
        return self.do_open(
            functools.partial(
                _DeadlineHTTPConnection,
                deadline=self._deadline,
                deadline_state=self._deadline_state,
                watchdog=self._watchdog,
            ),
            req,
        )


class _DeadlineHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(
        self,
        *,
        deadline: float,
        deadline_state: dict[str, Any],
        watchdog: _RequestWatchdog,
        context: ssl.SSLContext,
    ) -> None:
        super().__init__(context=context)
        self._deadline = deadline
        self._deadline_state = deadline_state
        self._watchdog = watchdog

    def https_open(self, req):  # noqa: ANN001
        return self.do_open(
            functools.partial(
                _DeadlineHTTPSConnection,
                deadline=self._deadline,
                deadline_state=self._deadline_state,
                watchdog=self._watchdog,
            ),
            req,
            context=self._context,
        )


def content_is_too_short(content: str | None) -> bool:
    """Return True when the body is shorter than the useful minimum."""
    return len((content or "").strip()) < MIN_CONTENT_LENGTH


_LOADING_PLACEHOLDERS = ("正在加载", "加载中", "内容加载中", "请稍候")


def content_is_loading_placeholder(content: str | None) -> bool:
    """Return True for short bodies that are only a JS loading placeholder."""
    text = (content or "").strip()
    return bool(text) and len(text) < 500 and any(p in text for p in _LOADING_PLACEHOLDERS)


def content_needs_render(content: str | None) -> bool:
    """Return True when body is empty, too short, or a JS-loading placeholder."""
    text = (content or "").strip()
    if not text:
        return True
    if content_is_too_short(text):
        return True
    return content_is_loading_placeholder(text)


# 错误页识别：部分站点对已删除/不存在的文章返回 HTTP 200 + 错误页正文
# （如江西科技厅接口直接返回 "404 Not Found openresty"）。只对短正文判定，
# 长文章里引用 "404 Not Found" 之类的字样不算。ASCII 模式两侧不能用 \b：
# 中文字符也属于 \w，"返回404 Not Found" 在 \b 下匹配不到。
_ERROR_PHRASE = (
    r"(?:"
    r"(?:http\s+)?(?:error\s*[:：]?\s*)?(?:404|403|500|502|503)"
    r"(?:\s*[-:：]?\s*"
    r"(?:not\s+found|forbidden|internal\s+server\s+error|bad\s+gateway|"
    r"service\s+unavailable|error|页面(?:不存在|未找到|找不到|无法找到)|错误(?:页面)?))?"
    r"|(?:page\s+)?not\s+found"
    r"|网页不存在|找不到(?:该)?页面|页面已删除|页面(?:不存在|未找到|找不到|无法找到)"
    r")"
)
_ERROR_TITLE_RE = re.compile(
    r"^\s*" + _ERROR_PHRASE
    + r"(?:\s*[-|·]?\s*(?:openresty|nginx|apache|iis|tengine|cloudflare))?"
    + r"[\s!！。.：:]*$",
    re.IGNORECASE,
)
# 无明确错误标题时，正文本身必须整体就是一张错误页（短提示，而不是文章里
# 引用「页面不存在」之类字样）：以常见提示语或错误短语开头，错误短语后只
# 允许跟「页面」、服务器标识，或一句简短的「请…」引导。避免把「原办事入口
# 现显示‘页面不存在’，请使用新版入口提交申请」这类正常公告误判成错误页
# 并清空正文。
_ERROR_BODY_PAGE_RE = re.compile(
    r"^\s*(?:(?:返回|提示|错误提示|系统提示|抱歉|很抱歉|对不起|您访问的|您所访问的|您请求的|您要访问的|您要找的)"
    r"[\s，,：:]*)*"
    + _ERROR_PHRASE
    + r"(?:\s*页面)?"
    r"(?:\s*[-|·]?\s*(?:openresty|nginx|apache|iis|tengine|cloudflare))?"
    r"(?:[\s，,。.!！：:]+(?:请|可|建议)[^。；;\n]{0,20})?"
    r"[\s!！。.：:]*$",
    re.IGNORECASE,
)
# 单独的 "404"/"Not Found" 短标题（如 SPA 路由兜底页）只有在正文也是错误提示时
# 才算错误页；标题本身不足以判定，避免把标题恰为 "404" 的短文误杀。
_ERROR_BARE_TITLE_RE = re.compile(
    r"^\s*(?:http\s+)?(?:error\s*[:：]?\s*)?(?:404|not\s+found|error)\s*[!！。.]*$",
    re.IGNORECASE,
)
# 裸错误标题对应的正文提示词：服务器标识，或完整的「页面不存在」类错误短语。
# 不收裸的「错误/不存在」：「本文讨论错误码」这类正常短文不能因为标题叫 404 被误杀。
_ERROR_BARE_BODY_RE = re.compile(
    r"openresty|nginx|apache|iis|tengine|not\s*found"
    r"|(?:页面|网页)(?:不存在|未找到|找不到|无法找到|已删除)"
    r"|找不到(?:该)?页面|您访问的页面",
    re.IGNORECASE,
)
_ERROR_PAGE_MAX_TITLE = 60
_ERROR_PAGE_MAX_BODY = 300


def content_is_error_page(title: str | None, content: str | None) -> bool:
    """Return True when a fetched page is an HTTP error page served with 200.

    只在正文不超过 _ERROR_PAGE_MAX_BODY 时判定：错误页通常只有一两行提示；
    长文章即使标题是 "404" 或正文里引用 "404 Not Found" 也不算错误页。
    """
    head = (title or "").strip()
    body = (content or "").strip()
    if not head and not body:
        return False
    if len(body) > _ERROR_PAGE_MAX_BODY:
        return False
    if head and len(head) <= _ERROR_PAGE_MAX_TITLE:
        if _ERROR_BARE_TITLE_RE.match(head):
            # 只有裸 "404"/"Not Found" 标题：必须正文也像错误提示（如 "nginx"、
            # "Not Found"、"页面不存在"）才算。
            return bool(body) and bool(_ERROR_BARE_BODY_RE.search(body))
        if _ERROR_TITLE_RE.match(head):
            return True
    # 标题为空或不像错误标题（如列表标题、站点名）：正文必须整体就是一张
    # 错误页，不能仅凭正文里出现「页面不存在」等字样就判错。
    return bool(body) and bool(_ERROR_BODY_PAGE_RE.match(body))


_VIDEO_PATH_RE = re.compile(r"/(?:shipin|video|vod|videos)/", re.IGNORECASE)


def _json_ld_type_sets(html_text: str) -> tuple[set[str], set[str]]:
    """Return (main entity types, all types) from JSON-LD blocks.

    Main entity = top-level object, first element of a top-level array, or first
    typed item inside @graph. This avoids treating an article page as video
    just because its @graph embeds a related VideoObject.
    """
    main_types: set[str] = set()
    all_types: set[str] = set()

    def add_types(value, target: set[str]) -> None:
        if isinstance(value, str):
            target.add(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    target.add(item)

    def walk(value) -> None:
        if isinstance(value, dict):
            add_types(value.get("@type"), all_types)
            for key, child in value.items():
                if key != "@type" and isinstance(child, (dict, list)):
                    walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    for match in re.finditer(
        r'(?is)<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        (html_text or "")[:60000],
    ):
        try:
            data = json.loads(match.group(1).strip())
        except Exception:
            continue
        walk(data)

        main = data
        if isinstance(data, list):
            main = next((item for item in data if isinstance(item, dict)), None)
        elif isinstance(data, dict) and isinstance(data.get("@graph"), list):
            main = next(
                (item for item in data["@graph"] if isinstance(item, dict) and item.get("@type")),
                None,
            )
        if isinstance(main, dict):
            add_types(main.get("@type"), main_types)

    return main_types, all_types


def is_video_page(url: str, html_text: str) -> bool:
    """明确的视频页信号才返回 True；URL 路径只作提示，需配合页面内视频标记。"""
    from urllib.parse import urlparse

    path = urlparse(url or "").path or ""
    head = (html_text or "")[:60000]
    has_video_meta = False
    for match in _META_TAG_RE.finditer(head):
        tag = match.group(0)
        km = _META_KEY_RE.search(tag)
        cm = _META_CONTENT_RE.search(tag)
        if km and cm:
            key = (km.group(1) or km.group(2) or "").strip().lower()
            value = cm.group(1) if cm.group(1) is not None else cm.group(2)
            value = (value or "").strip()
            if key == "og:type" and value.lower().startswith("video"):
                return True
            if key in {"og:video", "og:video:url", "og:video:secure_url"} and value:
                has_video_meta = True
    main_types, all_types = _json_ld_type_sets(html_text)
    if {"VideoObject", "Video"} & main_types:
        return True
    # 普通文章的 @graph 可能内嵌相关视频；有 Article 类型时不以视频页处理
    if ({"VideoObject", "Video"} & all_types) and not ({"Article", "NewsArticle"} & all_types):
        return True
    # 路径命中 /video|shipin|vod/ 不再直接判为视频页，必须有 <video> 或 og:video
    # 这类页面内证据，否则 /video/ 下的图文稿件会被误判。
    has_video_tag = bool(re.search(r"(?is)<video(?=[ />])", head))
    # /video/ 路径只是提示；主实体是 NewsArticle 时，内嵌 <video> 不代表
    # 整页是视频页（与上面的 @graph 分支保持同一判断）。
    if (
        _VIDEO_PATH_RE.search(path)
        and (has_video_tag or has_video_meta)
        and not ({"Article", "NewsArticle"} & main_types)
    ):
        return True
    return False


_META_TAG_RE = re.compile(
    r'''(?is)<meta(?=[ />])(?:[^>"']|"[^"]*"|'[^']*')*>'''
)
_META_KEY_RE = re.compile(
    r'''(?is)(?:property|name)[ ]*=[ ]*(?:"([^"]+)"|'([^']+)')'''
)
_META_CONTENT_RE = re.compile(
    r'''(?is)content[ ]*=[ ]*(?:"([^"]*)"|'([^']*)')'''
)


def _meta_map(html_text: str) -> dict:
    metas = {}
    for match in _META_TAG_RE.finditer(html_text or ""):
        tag = match.group(0)
        km = _META_KEY_RE.search(tag)
        cm = _META_CONTENT_RE.search(tag)
        if km and cm:
            key = (km.group(1) or km.group(2) or "").strip().lower()
            value = cm.group(1) if cm.group(1) is not None else cm.group(2)
            if key and key not in metas:
                metas[key] = unescape(value or "").strip()
    return metas


def _json_ld_published(html_text: str) -> str:
    for match in re.finditer(
        r'(?is)<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html_text or "",
    ):
        dm = re.search(r'(?is)"datePublished"\s*:\s*"([^"]+)"', match.group(1))
        if dm:
            return dm.group(1).strip()
    return ""


def _date_from_url(url: str) -> str:
    match = re.search(r"/(20\d{2})[-/]?(\d{1,2})[-/]?(\d{1,2})/", url or "")
    if match:
        return (
            f"{match.group(1)}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"
        )
    return ""


def extract_video_meta(html_text: str, url: str) -> dict | None:
    """Extract title/summary/publish time for video pages from meta/JSON-LD/URL."""
    metas = _meta_map(html_text)
    title = metas.get("og:title", "")
    if not title:
        h1 = re.search(r"(?is)<h1\b[^>]*>(.*?)</h1>", html_text or "")
        if h1:
            title = unescape(re.sub(r"<[^>]+>", "", h1.group(1))).strip()
    if not title:
        t = re.search(r"(?is)<title>(.*?)</title>", html_text or "")
        if t:
            title = unescape(t.group(1)).strip()
    if title:
        # 仅剥离形如“-中新网视频”的站点后缀，不切分 COVID-19 这类普通连字符
        title = re.sub(
            r"\s*[-–—－|_]\s*[^-–—－|_]{1,20}(?:网|视频|新闻|频道|首页|网站|客户端)$",
            "",
            title,
        ).strip()

    description = metas.get("og:description") or metas.get("description") or ""
    publish = (
        metas.get("article:published_time")
        or metas.get("og:published_time")
        or metas.get("publish_date")
        or _json_ld_published(html_text)
        or metas.get("publishdate")
        or metas.get("pubdate")
        or _date_from_url(url)
        or metas.get("date")
        or ""
    )
    if re.match(r"^\d{4}-\d{2}-\d{2}T", publish):
        publish = publish[:10]
    author = metas.get("author") or ""
    image = metas.get("og:image") or ""
    content = description or title
    if not title and not description:
        return None
    return {
        "title": title,
        "author": author,
        "publish_time": publish,
        "publish_time_source": "video_meta" if publish else "",
        "content": content,
        "images": normalize_images([image], url) if image else [],
        "is_video": True,
    }


# 浏览器渲染的单页开销里，启动约占 1s、固定等待曾占 2.5s。这里把浏览器进程
# 在进程内复用，并把“死等 2.5 秒”改成「等 networkidle，最多再等 1.5 秒」，
# 页面已就绪时立即返回。sync_playwright 不可跨线程共享，因此按线程隔离。
_RENDER_LOCAL = threading.local()
RENDER_SETTLE_TIMEOUT_MS = 1500
# 每次导航（先 networkidle，失败再 domcontentloaded）最多 15s。旧值 60s 会让
# 单页最坏等满两次共 ~120s，一个坏站点就能把整轮抓取拖住；15s + 1.5s 收尾
# 把单页上限压到 ~31.5s，同时保留二次尝试的机会。
RENDER_NAV_TIMEOUT_MS = 15000


def _thread_browser() -> tuple[Any, Any]:
    """Return this thread's (playwright, browser), launching on demand."""
    state = getattr(_RENDER_LOCAL, "state", None)
    if state is not None:
        if _browser_alive():
            return state
        # 浏览器已断开：先清掉旧 state，否则重启后会留下孤儿 playwright 进程。
        close_thread_browser()
    from playwright.sync_api import sync_playwright

    launch_args = ["--disable-dev-shm-usage"]
    # os.geteuid 只在 POSIX 存在；容器里以 root 运行时 Chromium 必须加
    # --no-sandbox，Windows/macOS 本地开发则不需要。
    geteuid = getattr(os, "geteuid", None)
    if geteuid is not None and geteuid() == 0:
        launch_args.insert(0, "--no-sandbox")
    playwright = sync_playwright().start()
    try:
        try:
            browser = playwright.chromium.launch(
                channel="chrome", headless=True, args=launch_args
            )
        except Exception:
            browser = playwright.chromium.launch(headless=True, args=launch_args)
    except BaseException:
        # 启动失败必须回收 driver，否则每失败一次就留下一个常驻 node 进程。
        try:
            playwright.stop()
        except Exception:
            pass
        raise
    _RENDER_LOCAL.state = (playwright, browser)
    return _RENDER_LOCAL.state


def _browser_alive() -> bool:
    """本线程的浏览器是否仍然可用；任何异常都视为已断开。"""
    state = getattr(_RENDER_LOCAL, "state", None)
    if state is None:
        return False
    try:
        return bool(state[1].is_connected())
    except Exception:
        return False


def close_thread_browser() -> None:
    """Release this thread's browser (called when a worker finishes)."""
    state = getattr(_RENDER_LOCAL, "state", None)
    if state is None:
        return
    _RENDER_LOCAL.state = None
    playwright, browser = state
    for closer in (browser.close, playwright.stop):
        try:
            closer()
        except Exception:
            pass


def fetch_html_with_browser(
    url: str,
    *,
    url_validator: Callable[[str], None] | None = None,
    final_url_sink: list[str] | None = None,
) -> str | None:
    """Render a page with headless Chrome (Playwright) as a fallback.

    每个页面使用独立的 BrowserContext：context 之间 cookie/localStorage 相互
    隔离，避免同一线程连续抓多个站点时把 A 站的会话带到 B 站，进而触发反爬
    或拿到个性化内容。浏览器进程本身仍按线程复用。
    """
    try:
        import playwright  # noqa: F401
    except ImportError:
        LOG.warning("未安装 Playwright，无法使用浏览器回退。可运行: pip install playwright")
        return None

    try:
        _require_http_url(url)
    except ValueError as exc:
        LOG.warning(
            "浏览器回退目标不是 http(s)：%s",
            analysis_contract.sanitize_log_text(exc),
        )
        return None

    if url_validator is not None:
        try:
            url_validator(url)
        except Exception as exc:
            LOG.warning(
                "浏览器回退目标被拒绝：%s",
                analysis_contract.sanitize_log_text(exc),
            )
            return None

    page = None
    context = None
    try:
        _playwright, _browser = _thread_browser()
        context = _browser.new_context(
            user_agent=HEADERS["User-Agent"],
            locale="zh-CN",
            service_workers="block",
        )
        page = context.new_page()
        if url_validator is not None:
            # 浏览器自行导航、跟随重定向，绕过 fetch_html 的连接级校验；在请求
            # 级别逐个 http(s) 请求（含图片/XHR/fetch）调用 url_validator，拦截
            # 3xx/JS 跳转或子资源指向内网/云元数据地址。这里刻意不做 host 级
            # 布尔缓存：DNS 答案可能在页面生命周期内变化，缓存会让后续请求
            # 继续复用旧的放行结果，扩大 DNS rebinding 窗口。
            def _guard(route):  # noqa: ANN001
                request = route.request
                try:
                    parts = urlsplit(request.url)
                except ValueError:
                    route.abort()
                    return
                if parts.scheme in ("data", "blob", "about"):
                    # 本地生成资源不会发起网络请求，直接放行。
                    route.continue_()
                    return
                if parts.scheme not in ("http", "https"):
                    route.abort()
                    return
                try:
                    url_validator(request.url)
                except Exception as exc:
                    LOG.warning(
                        "浏览器请求目标被拒绝（%s）：%s",
                        analysis_contract.sanitize_log_text(exc),
                        analysis_contract.sanitize_url_for_log(request.url),
                    )
                    route.abort()
                    return
                route.continue_()

            # 用 context 而不是 page 注册：window.open 新开标签页的首个请求
            # 也必须经过同一套 URL/IP 校验，page.route 拦截不到弹窗页面。
            context.route("**/*", _guard)

            route_ws = getattr(context, "route_web_socket", None)
            if callable(route_ws):
                def _guard_websocket(websocket) -> None:  # noqa: ANN001
                    probe = _websocket_validation_url(websocket.url)
                    if probe is None:
                        websocket.close()
                        return
                    try:
                        url_validator(probe)
                    except Exception as exc:
                        LOG.warning(
                            "浏览器 WebSocket 目标被拒绝（%s）：%s",
                            analysis_contract.sanitize_log_text(exc),
                            analysis_contract.sanitize_url_for_log(
                                websocket.url
                            ),
                        )
                        websocket.close()
                        return
                    websocket.connect_to_server()

                route_ws("**/*", _guard_websocket)
            else:
                # Playwright < 1.48 lacks route_web_socket; fail closed rather
                # than relying on a window-level WebSocket override.
                raise RuntimeError(
                    "Playwright 版本过低（需要 route_web_socket，>=1.48），已取消浏览器回退"
                )
        try:
            page.goto(url, wait_until="networkidle", timeout=RENDER_NAV_TIMEOUT_MS)
        except Exception:
            page.goto(url, wait_until="domcontentloaded", timeout=RENDER_NAV_TIMEOUT_MS)
        # 只给“正文容器出现”留很短的时间窗：页面已就绪时立即返回，
        # 未就绪时最多再等 RENDER_SETTLE_TIMEOUT_MS，避免每页固定空等。
        try:
            page.wait_for_load_state("networkidle", timeout=RENDER_SETTLE_TIMEOUT_MS)
        except Exception:
            pass
        if final_url_sink is not None:
            try:
                final_url_sink.append(str(page.url or url))
            except Exception:
                final_url_sink.append(url)
        return page.content()
    except Exception as exc:
        LOG.warning(
            "浏览器回退失败：%s", analysis_contract.sanitize_log_text(exc)
        )
        # 只有浏览器真的断开（进程崩溃/被系统杀掉）才丢掉线程状态；
        # 单页导航失败（超时、4xx、DNS 失败）不应销毁可复用的浏览器。
        # is_connected() 在 driver 已崩时自身会抛错，因此必须单独保护，
        # 否则异常会从 except 块逃出，把「回退失败」变成「抓取异常」。
        if not _browser_alive():
            close_thread_browser()
        return None
    finally:
        if page is not None:
            try:
                page.close()
            except Exception:
                pass
        if context is not None:
            try:
                context.close()
            except Exception:
                pass


class UnsupportedContentEncoding(ValueError):
    """Response body is compressed with something we cannot decode."""


# 解压后的响应体上限：压缩炸弹（极小的 gzip 解出 GB 级内容）会让进程 OOM。
# 正常新闻页 HTML 远小于此，超限直接拒绝该响应。
MAX_DECODED_BYTES = 32 * 1024 * 1024

# 多 member gzip 每结束一段都要复制剩余压缩后缀并新建 decompressobj。恶意响应
# 可以用大量极小 member 在字节上限内放大 CPU/内存开销，因此额外限制 member 数量。
MAX_COMPRESSION_MEMBERS = 32

# urllib 的 timeout 只是单次 socket 操作超时，慢速滴流（每隔几十秒吐一个字节）
# 能让整个响应无限期拖住抓取线程。这里再加一个总墙钟预算，并配合按剩余预算
# 收缩 socket 超时来强制中止。
PER_OP_TIMEOUT = 25
MAX_FETCH_TOTAL_SECONDS = 30


def _check_size(data: bytes) -> bytes:
    if len(data) > MAX_DECODED_BYTES:
        raise UnsupportedContentEncoding(
            f"解压后超过 {MAX_DECODED_BYTES} 字节上限，拒绝该响应"
        )
    return data


def _decompress_stage(raw: bytes, wbits: int) -> bytes:
    """用 decompressobj 分块解压，边解边比对上限，超限立刻抛错。

    zlib.decompressobj.decompress(data, max_length) 单次最多输出 max_length 字节，
    剩余输入留在 unconsumed_tail，因此可以在解出超过上限的第一时间停下，不会像
    一次性 decompress 那样先把整颗压缩炸弹解进内存再判断大小。
    """
    obj = zlib.decompressobj(wbits)
    out = bytearray()
    buf = raw
    members = 1
    while True:
        out += obj.decompress(buf, MAX_DECODED_BYTES + 1 - len(out))
        if len(out) > MAX_DECODED_BYTES:
            raise UnsupportedContentEncoding(
                f"解压后超过 {MAX_DECODED_BYTES} 字节上限，拒绝该响应（疑似压缩炸弹）"
            )
        buf = obj.unconsumed_tail
        if buf:
            continue
        # 多 member（多个 gzip 流拼接）时，一个 member 结束后剩余字节在
        # unused_data 里；需用新的 decompressobj 继续解，否则第二段起被静默丢弃。
        # 仅 gzip 支持多 member：deflate 的尾随字节不是新 member（例如 smoke 里
        # 去掉 zlib 头的裸流会残留 Adler-32 尾字节），误当 member 会解压失败。
        if wbits > 15 and obj.eof and obj.unused_data:
            members += 1
            if members > MAX_COMPRESSION_MEMBERS:
                raise UnsupportedContentEncoding(
                    f"压缩流包含超过 {MAX_COMPRESSION_MEMBERS} 个 member，拒绝该响应"
                )
            buf = obj.unused_data
            obj = zlib.decompressobj(wbits)
            continue
        break
    out += obj.flush()
    if len(out) > MAX_DECODED_BYTES:
        raise UnsupportedContentEncoding(
            f"解压后超过 {MAX_DECODED_BYTES} 字节上限，拒绝该响应（疑似压缩炸弹）"
        )
    if not obj.eof:
        # 流未正常结束（如尾部 CRC/长度缺失），按“响应被截断”显式失败，
        # 不能把残缺解压结果当正文静默放行。
        raise UnsupportedContentEncoding("解压流不完整（响应可能被截断）")
    return bytes(out)


def _bounded_decompress(raw: bytes, coding: str) -> bytes:
    """按 coding 解压并限制输出大小；超限或数据损坏抛 UnsupportedContentEncoding。"""
    if coding == "gzip":
        wbits_options: tuple[int, ...] = (zlib.MAX_WBITS | 16,)
    else:
        # deflate：RFC 只要求 zlib 包装，但部分服务端发裸流（wbits=-15）。
        wbits_options = (zlib.MAX_WBITS, -zlib.MAX_WBITS)
    last_error: Exception | None = None
    for wbits in wbits_options:
        try:
            return _decompress_stage(raw, wbits)
        except UnsupportedContentEncoding:
            raise
        except (zlib.error, EOFError) as exc:
            last_error = exc
            continue
    raise UnsupportedContentEncoding(
        f"{coding} 解压失败（响应可能被截断）: {last_error}"
    ) from last_error


def _decompress(raw: bytes, encoding: str | None) -> bytes:
    """Decode a compressed response body.

    只请求了 gzip，正常情况下服务端也只会回 gzip。遇到 br 或多段编码时
    必须显式失败：静默透传会把压缩字节当成 HTML 解码，得到一堆乱码正文，
    最终被记成 no_content，线上几乎无法定位。
    """
    normalized = (encoding or "").strip().lower()
    if not normalized or normalized == "identity":
        return _check_size(raw)

    # Content-Encoding 可以叠加（"gzip, gzip"），解码顺序与编码顺序相反。
    codings = [part.strip() for part in normalized.split(",") if part.strip()]
    for coding in reversed(codings):
        if coding in ("gzip", "x-gzip"):
            raw = _bounded_decompress(raw, "gzip")
        elif coding == "deflate":
            raw = _bounded_decompress(raw, "deflate")
        elif coding == "identity":
            continue
        else:
            raise UnsupportedContentEncoding(
                f"不支持的内容编码 {coding}；请求只声明了 gzip"
            )
    return raw


def _response_socket(resp: Any) -> socket.socket | None:
    """尽力取出 HTTPResponse 底层的 socket，用于按剩余预算设置读取超时。

    取不到（实现差异/已被包装）时返回 None，调用方仍可依赖每轮墙钟检查兜底。
    """
    fp = getattr(resp, "fp", None)
    raw = getattr(fp, "raw", None)
    sock = getattr(raw, "_sock", None)
    if isinstance(sock, socket.socket):
        return sock
    return None


def _decode_bytes(raw: bytes, charset: str | None, *, sniff_html: bool = False) -> str:
    """按候选编码依次解码响应体，全部失败时用 utf-8 ignore 兜底。

    charset 通常来自响应头的 Content-Type；HTML 还会在文档头部声明 charset，
    因此 sniff_html=True 时再从内容前 4KB 里嗅一次。JSON 没有这种声明，
    只能靠响应头 + 编码试探。政务系统常见 GBK 接口：直接
    utf-8 + replace 会把整批字段变成乱码，而 json.loads 仍能解析成功，
    从日志里完全看不出问题。
    """
    if not charset and sniff_html:
        head = raw[:4096].decode("ascii", "ignore")
        match = re.search(r'charset\s*=\s*["\']?([\w-]+)', head, re.IGNORECASE)
        charset = match.group(1) if match else None
    for encoding in (charset, "utf-8", "gb18030"):
        if not encoding:
            continue
        try:
            text = raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
        if charset and encoding.lower() != charset.lower():
            # 声明与实际不符：不记一条日志的话，运维只能看到"不报错"，
            # 无法判断某接口最终是按哪个编码解的。
            LOG.info("响应按 %s 解码（响应头声明 %r）", encoding, charset)
        return text
    return raw.decode("utf-8", "ignore")


def fetch_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    url_validator: Callable[[str], None] | None = None,
    parse_json: bool = True,
    legacy_renegotiation: bool = False,
    form_payload: bool = False,
) -> Any:
    """按 JSON 协议请求一个接口，返回解析后的对象。

    只给"列表需要走后端接口"的站点用（页面本身是 SPA，DOM 里没有可抓的
    详情链接）。行为刻意与 fetch_html 对齐：同样的总时限、同样的解压与
    体积上限、同样的 NEWS_INSECURE_SSL 降级策略，避免接口型站点成为
    绕开这些保护的旁路。

    method 决定请求方法（默认 GET），payload 非空时带上 JSON body 并
    加 Content-Type；两者独立，method="GET" 配 payload 会发出带 body 的 GET。
    响应必须是合法 JSON，解析失败抛 ValueError（调用方按抓取失败处理，
    不做静默重试）。

    url_validator 与 fetch_html 同义：初始 URL 与每个重定向目标都先按 URL
    策略校验，连接时再按真实解析出的 IP 校验。不传时也不允许非 http(s)。
    """
    _require_http_url(url)
    if url_validator is not None:
        url_validator(url)
    if payload is not None and form_payload:
        body_bytes = urllib.parse.urlencode(payload, doseq=True).encode("utf-8")
    elif payload is not None:
        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    else:
        body_bytes = None
    request_headers = dict(HEADERS)
    if body_bytes is not None:
        request_headers["Content-Type"] = (
            "application/x-www-form-urlencoded;charset=UTF-8"
            if form_payload
            else "application/json;charset=UTF-8"
        )
    if headers:
        request_headers.update(headers)

    def _fetch(context: ssl.SSLContext) -> tuple[bytes, str | None]:
        deadline = time.monotonic() + MAX_FETCH_TOTAL_SECONDS
        deadline_state: dict[str, Any] = {"expired": False}
        watchdog = _RequestWatchdog(deadline, deadline_state)
        deadline_state["watchdog"] = watchdog
        timeout_message = f"请求超过 {MAX_FETCH_TOTAL_SECONDS} 秒总时限：{url}"
        try:
            handlers: list[urllib.request.BaseHandler] = []
            if url_validator is not None:
                # 与 fetch_html 的校验路径一致：先按 URL 策略校验，再在连接层按
                # 真实解析出的 IP 校验（防 DNS rebinding）。接口型源没有 list_url
                # 可锚定，调用方传入以 api.url 为锚点的策略。
                handlers.append(urllib.request.ProxyHandler({}))
                handlers.append(_ValidatingRedirectHandler(url_validator))
                handlers.append(
                    _PinnedHTTPSHandler(
                        url_validator,
                        context,
                        deadline=deadline,
                        deadline_state=deadline_state,
                        watchdog=watchdog,
                    )
                )
                handlers.append(
                    _PinnedHTTPHandler(
                        url_validator,
                        deadline=deadline,
                        deadline_state=deadline_state,
                        watchdog=watchdog,
                    )
                )
            else:
                # 无 validator 也必须拒绝非 http(s) 重定向并剥离跨源凭据。
                handlers.append(_ValidatingRedirectHandler(_require_http_url))
                handlers.append(
                    _DeadlineHTTPSHandler(
                        deadline=deadline,
                        deadline_state=deadline_state,
                        watchdog=watchdog,
                        context=context,
                    )
                )
                handlers.append(
                    _DeadlineHTTPHandler(
                        deadline=deadline,
                        deadline_state=deadline_state,
                        watchdog=watchdog,
                    )
                )
            opener = urllib.request.build_opener(*handlers)
            _strip_non_http_handlers(opener)
            req = urllib.request.Request(
                url, data=body_bytes, headers=request_headers, method=method.upper()
            )
            open_timeout = min(PER_OP_TIMEOUT, deadline - time.monotonic())
            if open_timeout <= 0:
                raise TimeoutError(timeout_message)
            try:
                with opener.open(req, timeout=open_timeout) as resp:
                    if deadline_state.get("expired") or time.monotonic() >= deadline:
                        raise TimeoutError(timeout_message)
                    sock = _response_socket(resp)
                    chunks: list[bytes] = []
                    total = 0
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError(timeout_message)
                        if sock is not None:
                            try:
                                sock.settimeout(min(PER_OP_TIMEOUT, remaining))
                            except OSError:
                                pass
                        try:
                            read_chunk = getattr(resp, "read1", None) or resp.read
                            chunk = read_chunk(65536)
                        except TimeoutError as exc:
                            raise TimeoutError(timeout_message) from exc
                        if not chunk:
                            # watchdog 到点 shutdown 后 read1 可能返回 b''（EOF）而不是
                            # 抛超时；必须按总时限失败，不能把截断响应当完整数据。
                            if deadline_state.get("expired") or time.monotonic() >= deadline:
                                raise TimeoutError(timeout_message)
                            # read1 在声明了 Content-Length 但服务端提前关闭时不抛
                            # IncompleteRead，而是返回 b''；不校验剩余长度会把残缺正文
                            # 当成功交给上游写入。
                            remaining_length = getattr(resp, "length", None)
                            if isinstance(remaining_length, int) and remaining_length > 0:
                                raise http.client.IncompleteRead(
                                    b"".join(chunks), total + remaining_length
                                )
                            break
                        total += len(chunk)
                        if total > MAX_DECODED_BYTES:
                            raise UnsupportedContentEncoding(
                                f"响应体超过 {MAX_DECODED_BYTES} 字节上限，拒绝该响应"
                            )
                        if deadline_state.get("expired") or time.monotonic() >= deadline:
                            raise TimeoutError(timeout_message)
                        chunks.append(chunk)
                    compressed = b"".join(chunks)
                    ce_headers = resp.headers.get_all("Content-Encoding") or []
                    decompressed = _decompress(
                        compressed, ",".join(ce_headers) if ce_headers else None
                    )
                    if deadline_state.get("expired") or time.monotonic() >= deadline:
                        raise TimeoutError(timeout_message)
                    return decompressed, resp.headers.get_content_charset()
            except TimeoutError:
                raise
            except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
                if deadline_state.get("expired") or time.monotonic() >= deadline:
                    raise TimeoutError(timeout_message) from exc
                raise
        finally:
            watchdog.cancel()

    try:
        raw, charset = _fetch(
            _legacy_ssl_context() if legacy_renegotiation else _SSL_CONTEXT
        )
    except urllib.error.URLError as exc:
        if not isinstance(exc.reason, ssl.SSLCertVerificationError):
            raise
        if not _insecure_ssl_allowed():
            LOG.error(
                "SSL 证书校验失败，按默认严格策略中止：%s。"
                "确认该站点可信后可设置 %s=1 允许降级。",
                analysis_contract.sanitize_url_for_log(url),
                INSECURE_SSL_ENV,
            )
            raise
        LOG.warning(
            "SSL 证书校验失败，已按 %s=1 降级为不校验重试（存在中间人风险）：%s",
            INSECURE_SSL_ENV,
            analysis_contract.sanitize_url_for_log(url),
        )
        raw, charset = _fetch(_unverified_ssl_context())

    text = _decode_bytes(raw, charset, sniff_html=not parse_json)
    if not parse_json:
        return text
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"接口返回的不是合法 JSON（{url}）：{exc}") from exc


def fetch_text(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    url_validator: Callable[[str], None] | None = None,
    form_payload: bool = False,
    legacy_renegotiation: bool = False,
) -> str:
    """POST/GET 一个文本响应（XML/HTML），复用 fetch_json 的超时、解压与代理策略。"""
    return str(
        fetch_json(
            url,
            method=method,
            payload=payload,
            headers=headers,
            url_validator=url_validator,
            parse_json=False,
            form_payload=form_payload,
            legacy_renegotiation=legacy_renegotiation,
        )
    )


_EO_BOT_CHALLENGE_RE = re.compile(
    r"WTKkN:\s*(\d+)\s*,\s*bOYDu:\s*(\d+)\s*,\s*dtzqS:\s*function\(a,n\)\{return a\+n\}\s*,\s*wyeCN:\s*(\d+)"
)
_EO_BOT_SESSION_RE = re.compile(r't=a\[_0x649a\("0x7"\)\]\(t,(\d+)\)')


def _solve_eo_bot_cookie(text: str) -> str | None:
    """识别 EO_Bot 反爬挑战脚本并计算它要求写入的两个 cookie。

    这类站点首次请求只返回一段混淆脚本，必须带上脚本算出的 __tst_status 与
    EO_Bot_Ssid 才会返回真实页面。这里只处理结构稳定的 EO_Bot 挑战；识别
    不到时返回 None，由调用方按原样返回页面，不掩盖其他反爬。
    """
    m = _EO_BOT_CHALLENGE_RE.search(text)
    if not m:
        return None
    status = sum(int(value) for value in m.groups())
    session = _EO_BOT_SESSION_RE.search(text)
    if not session:
        return None
    return f"__tst_status={status}#; EO_Bot_Ssid={session.group(1)}"


def fetch_html(
    url: str,
    *,
    url_validator: Callable[[str], None] | None = None,
    pin_connection: bool = True,
    final_url_sink: list[str] | None = None,
) -> str:
    """Fetch a page and decode it using the charset from headers/meta tags.

    url_validator, when given, is called for the initial URL and every redirect
    target so a caller-side allow-list cannot be bypassed by a 3xx response.
    pin_connection=True ignores environment proxies and pins every hop's
    connection to the validated IP (API extract / list / API sources).
    pin_connection=False honors environment proxies (crawler article fetches):
    proxied hops go through the proxy, and every hop that is NOT proxied —
    including redirects that fall outside the proxy or match NO_PROXY — still
    goes through the pinned connection.
    """
    _require_http_url(url)
    if url_validator is not None:
        url_validator(url)

    def _fetch(
        context: ssl.SSLContext,
        extra_headers: dict[str, str] | None = None,
        target_url: str = url,
    ) -> tuple[bytes, str | None, str]:
        # 总预算从建立连接前开始计时，连接、等待响应头、读取正文共用同一截止时间。
        deadline = time.monotonic() + MAX_FETCH_TOTAL_SECONDS
        deadline_state: dict[str, Any] = {"expired": False}
        watchdog = _RequestWatchdog(deadline, deadline_state)
        deadline_state["watchdog"] = watchdog
        timeout_message = f"抓取超过 {MAX_FETCH_TOTAL_SECONDS} 秒总时限：{target_url}"
        try:
            handlers: list[urllib.request.BaseHandler] = []
            if url_validator is not None:
                # 重定向目标先按 URL 策略校验（域名层），连接时再按真实解析出的
                # IP 校验（防 DNS rebinding）；两层都通过才建立连接。
                # build_opener 会自动补一个读取 HTTP(S)_PROXY 的 ProxyHandler；
                # pin_connection=True 的调用方要求直连并校验真实解析 IP，否则会改连
                # 代理（校验代理地址或把 TLS 直接发给代理），显式传空字典禁用环境
                # 代理；pin_connection=False 的爬虫详情保留环境代理，由 pinned
                # handler 逐跳判断是否经代理（未命中代理的跳仍钉扎连接）。
                handlers.append(
                    urllib.request.ProxyHandler({} if pin_connection else None)
                )
                handlers.append(_ValidatingRedirectHandler(url_validator))
                handlers.append(
                    _PinnedHTTPSHandler(
                        url_validator,
                        context,
                        deadline=deadline,
                        deadline_state=deadline_state,
                        watchdog=watchdog,
                    )
                )
                handlers.append(
                    _PinnedHTTPHandler(
                        url_validator,
                        deadline=deadline,
                        deadline_state=deadline_state,
                        watchdog=watchdog,
                    )
                )
            else:
                handlers.append(
                    _ValidatingRedirectHandler(_require_http_url)
                )
                handlers.append(
                    _DeadlineHTTPSHandler(
                        deadline=deadline,
                        deadline_state=deadline_state,
                        watchdog=watchdog,
                        context=context,
                    )
                )
                handlers.append(
                    _DeadlineHTTPHandler(
                        deadline=deadline,
                        deadline_state=deadline_state,
                        watchdog=watchdog,
                    )
                )
            opener = urllib.request.build_opener(*handlers)
            _strip_non_http_handlers(opener)
            req = urllib.request.Request(
                target_url, headers={**HEADERS, **(extra_headers or {})}
            )
            open_timeout = min(PER_OP_TIMEOUT, deadline - time.monotonic())
            if open_timeout <= 0:
                raise TimeoutError(timeout_message)
            try:
                with opener.open(req, timeout=open_timeout) as resp:
                    if deadline_state.get("expired") or time.monotonic() >= deadline:
                        raise TimeoutError(timeout_message)
                    # 分块读取，边读边查总墙钟预算：单次 socket 超时挡不住慢速滴流，
                    # 每轮把 socket 超时收缩到“剩余预算”，watchdog 到点还会 shutdown
                    # 当前 socket 强制解除阻塞。同时累计字节数，未压缩但超大的响应
                    # 不能无限读入内存；真正上限由 _decompress 兜底。
                    sock = _response_socket(resp)
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(timeout_message)
                    if sock is not None:
                        try:
                            sock.settimeout(min(PER_OP_TIMEOUT, remaining))
                        except OSError:
                            pass
                    chunks: list[bytes] = []
                    total = 0
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError(timeout_message)
                        if sock is not None:
                            try:
                                sock.settimeout(min(PER_OP_TIMEOUT, remaining))
                            except OSError:
                                pass
                        try:
                            # read1 只做一次底层 recv 就返回，能让循环频繁回到墙钟检查；
                            # 若用 read(n) 会一直阻塞到读满 n 字节或 EOF，慢速滴流下
                            # 整个函数仍被拖到数据发完为止。
                            read_chunk = getattr(resp, "read1", None) or resp.read
                            chunk = read_chunk(65536)
                        except TimeoutError as exc:
                            raise TimeoutError(timeout_message) from exc
                        if not chunk:
                            # watchdog 到点 shutdown 后 read1 可能返回 b''（EOF）而不是
                            # 抛超时；必须按总时限失败，不能把截断响应当完整数据。
                            if deadline_state.get("expired") or time.monotonic() >= deadline:
                                raise TimeoutError(timeout_message)
                            # read1 在声明了 Content-Length 但服务端提前关闭时不抛
                            # IncompleteRead，而是返回 b''；不校验剩余长度会把残缺正文
                            # 当成功交给上游写入。
                            remaining_length = getattr(resp, "length", None)
                            if isinstance(remaining_length, int) and remaining_length > 0:
                                raise http.client.IncompleteRead(
                                    b"".join(chunks), total + remaining_length
                                )
                            break
                        total += len(chunk)
                        if total > MAX_DECODED_BYTES:
                            raise UnsupportedContentEncoding(
                                f"响应体超过 {MAX_DECODED_BYTES} 字节上限，拒绝该响应"
                            )
                        if deadline_state.get("expired") or time.monotonic() >= deadline:
                            raise TimeoutError(timeout_message)
                        chunks.append(chunk)
                    compressed = b"".join(chunks)
                    # 服务端可能用多条重复的 Content-Encoding 头（而非逗号合并），
                    # .get() 只拿第一条会漏解一层；get_all 合并后交给 _decompress 逐层解。
                    ce_headers = resp.headers.get_all("Content-Encoding") or []
                    raw = _decompress(compressed, ",".join(ce_headers) if ce_headers else None)
                    if deadline_state.get("expired") or time.monotonic() >= deadline:
                        raise TimeoutError(timeout_message)
                    final_url = getattr(resp, "geturl", lambda: target_url)() or target_url
                    return raw, resp.headers.get_content_charset(), final_url
            except TimeoutError:
                raise
            except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
                if deadline_state.get("expired") or time.monotonic() >= deadline:
                    raise TimeoutError(timeout_message) from exc
                raise
        finally:
            watchdog.cancel()

    context = _SSL_CONTEXT
    try:
        raw, charset, final_url = _fetch(context)
    except urllib.error.URLError as exc:
        if not isinstance(exc.reason, ssl.SSLCertVerificationError):
            raise
        # 部分政府/新闻站点使用不规范证书链。默认严格失败，只有显式设置
        # NEWS_INSECURE_SSL=1 才降级为不校验重试；两条路径都必须留下日志，
        # 不允许再出现“静默缴械”。
        if not _insecure_ssl_allowed():
            LOG.error(
                "SSL 证书校验失败，按默认严格策略中止：%s（%s）。"
                "确认该站点可信后可设置 %s=1 允许降级。",
                analysis_contract.sanitize_url_for_log(url),
                analysis_contract.sanitize_log_text(exc.reason),
                INSECURE_SSL_ENV,
            )
            raise
        LOG.warning(
            "SSL 证书校验失败，已按 %s=1 降级为不校验重试（存在中间人风险）：%s（%s）",
            INSECURE_SSL_ENV,
            analysis_contract.sanitize_url_for_log(url),
            analysis_contract.sanitize_log_text(exc.reason),
        )
        context = _unverified_ssl_context()
        raw, charset, final_url = _fetch(context)

    text = _decode_bytes(raw, charset, sniff_html=True)
    cookie = _solve_eo_bot_cookie(text)
    if cookie:
        retry_url = final_url or url
        if url_validator is not None:
            url_validator(retry_url)
        LOG.info(
            "检测到 EO_Bot 反爬挑战，携带 cookie 重试一次：%s",
            analysis_contract.sanitize_url_for_log(retry_url),
        )
        raw, charset, final_url = _fetch(context, {"Cookie": cookie}, retry_url)
        text = _decode_bytes(raw, charset, sniff_html=True)
    if final_url_sink is not None:
        final_url_sink.append(final_url or url)
    return text


_BODY_MODE_CONTAINER = "container"
_CONTAINER_SKIP_TAGS = frozenset(
    {"script", "style", "noscript", "template", "iframe", "svg", "canvas"}
)
_CONTAINER_BLOCK_TAGS = frozenset(
    {
        "p",
        "li",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "pre",
        "td",
        "th",
        "div",
        "section",
        "article",
        "header",
        "footer",
    }
)


def _clean_block_text(value: str) -> str:
    return " ".join((value or "").split())


def _extract_container_content(html: str, url: str, body_xpath: str) -> dict | None:
    """按正文容器取全文，供 article_body_mode=container 的站点使用。

    GNE 的密度算法会在容器内再挑一个最高分节点，湖南科技厅这类把正文
    拆成多个并列 <p> 的页面因此只拿到第一段。这里直接以配置的容器为
    边界，按块级元素收集文本，保留段落换行，图片仍从容器内补全。
    """
    try:
        from lxml import etree
        from lxml import html as lxml_html

        doc = lxml_html.document_fromstring(html)
        nodes = doc.xpath(body_xpath)
    except Exception as exc:  # noqa: BLE001 - 配置/页面问题按未抽到处理
        LOG.warning("article_body_mode=container 解析失败：%s", exc)
        return None
    if not isinstance(nodes, list):
        LOG.warning("article_body_mode=container 的 body_xpath 不是节点列表：%s", body_xpath)
        return None
    if not nodes:
        LOG.warning("article_body_mode=container 未命中容器：%s", body_xpath)
        return None
    if len(nodes) > 1:
        LOG.warning(
            "article_body_mode=container 命中 %d 个节点，只使用第一个：%s",
            len(nodes),
            body_xpath,
        )
    node = nodes[0]
    if not hasattr(node, "tag"):
        return None
    parts: list[str] = []
    buffer: list[str] = []

    def flush() -> None:
        text = _clean_block_text("".join(buffer))
        buffer.clear()
        if text:
            parts.append(text)

    def append_text(value: str | None) -> None:
        if value:
            buffer.append(value)

    def walk(current) -> None:
        tag = getattr(current, "tag", "")
        if not isinstance(tag, str):
            return
        tag = tag.lower()
        if tag in _CONTAINER_SKIP_TAGS:
            # 跳过脚本/样式等子树；它的 tail 由父级继续追加，不能一起丢。
            return
        if tag == "br":
            buffer.append("\n")
            return
        if tag in _CONTAINER_BLOCK_TAGS:
            # 块级边界先结束上一段：<p>第一段</p>尾部文字<span>行内后缀</span><p>第二段</p>
            # 中的“尾部文字/行内后缀”必须落在自己的段落里，不能被块子节点吞掉。
            flush()
            append_text(current.text)
            for child in current:
                if not isinstance(getattr(child, "tag", ""), str):
                    append_text(getattr(child, "tail", None))
                    continue
                walk(child)
                append_text(child.tail)
            flush()
        else:
            append_text(current.text)
            for child in current:
                if not isinstance(getattr(child, "tag", ""), str):
                    append_text(getattr(child, "tail", None))
                    continue
                walk(child)
                append_text(child.tail)

    walk(node)
    flush()
    raw_content = "\n".join(part for part in parts if part).strip()
    if not raw_content:
        LOG.warning("article_body_mode=container 容器内没有可读文本：%s", body_xpath)
        return None
    try:
        body_html = etree.tostring(node, encoding="unicode", method="html")
    except Exception:
        body_html = ""
    images = node.xpath(".//img/@src")
    return {
        "content": raw_content,
        "raw_content": raw_content,
        "body_html": body_html,
        "images": images,
    }


def extract_from_html(
    html: str,
    url: str,
    extractor: GeneralNewsExtractor,
    *,
    allow_browser: bool = True,
    url_validator: Callable[[str], None] | None = None,
    already_rendered: bool = False,
    title_xpath: str = "",
    publish_time_xpath: str = "",
    body_xpath: str = "",
    body_mode: str = "",
    final_url: str = "",
) -> dict | None:
    """Extract one article already-fetched HTML (shared by CLI and crawler).

    Handles video-page adaptation, GNE extraction, optional browser render
    fallback and image normalization, so both entry points keep identical
    semantics instead of maintaining two diverged copies.
    """
    def _with_final_url(data: dict) -> dict:
        # 重定向后的最终 URL（由 fetch_html / 浏览器回退经 final_url_sink 传出）：
        # 调用方据此校验落地页仍属于允许的源，并记录实际抓取地址。
        data["_final_url"] = final_url or url
        return data

    if is_video_page(url, html):
        video = extract_video_meta(html, url)
        if video is not None:
            LOG.info("识别为视频页，使用 meta 适配抽取。")
            video["_source_html"] = html
            return _with_final_url(video)

    try:
        result = extractor.extract(
            html,
            title_xpath=title_xpath,
            publish_time_xpath=publish_time_xpath,
            body_xpath=body_xpath,
            with_body_html=True,
        )
    except (NoContentException, etree.ParserError, ValueError):
        result = None

    def _apply_container(data: dict | None, html_text: str) -> dict | None:
        if body_mode != _BODY_MODE_CONTAINER or not body_xpath:
            return data
        container = _extract_container_content(html_text, url, body_xpath)
        if container is None:
            return data
        merged = container if data is None else {**data, **container}
        LOG.info(
            "article_body_mode=container 按容器取全文：%d 字（%s）",
            len(container["content"]),
            body_xpath,
        )
        return merged

    result = _apply_container(result, html)
    if result is not None and content_is_error_page(
        result.get("title"), result.get("content")
    ):
        # 部分站点对已删除/不存在的文章返回 HTTP 200 + 错误页正文。这种页面
        # 不需要浏览器回退（渲染后仍是同一错误页），直接按无法提取正文返回。
        LOG.info(
            "页面为错误页（HTTP 200 返回错误页），按无法提取正文处理: %s",
            analysis_contract.sanitize_url_for_log(url),
        )
        return None

    if result is None or content_needs_render(result.get("content")):
        if already_rendered:
            # HTML 已经过 Chromium 渲染，再启动一次只会重复等一轮；仍为空
            # 就按失败返回，正文过短则沿用下面的最短长度兜底策略。
            if result is None:
                LOG.info("浏览器渲染后仍无法提取正文。可能是列表页，或不是新闻文章页。")
                return None
            if content_needs_render(result.get("content")):
                if not content_is_too_short(result.get("content")):
                    LOG.info("浏览器渲染后仍无法提取正文。可能是列表页，或不是新闻文章页。")
                    return None
                LOG.warning("渲染回退后正文仍不足 %d 字，仍按原文返回。", MIN_CONTENT_LENGTH)
        elif not allow_browser:
            content = str(result.get("content") or "").strip() if result is not None else ""
            if (
                result is not None
                and content
                and content_is_too_short(content)
                and not content_is_loading_placeholder(content)
            ):
                LOG.warning("直接抓取正文不足 %d 字，浏览器回退已禁用，仍按原文返回。", MIN_CONTENT_LENGTH)
            else:
                LOG.info("直接抓取未提取到正文，且浏览器回退已禁用。")
                return None
        else:
            LOG.info("直接抓取未提取到正文，正在用本机 Chrome 无头模式渲染...")
            browser_urls: list[str] = []
            rendered = fetch_html_with_browser(
                url, url_validator=url_validator, final_url_sink=browser_urls
            )
            if rendered is None:
                LOG.info("无法提取正文。可能是列表页，或不是新闻文章页。")
                return None
            if browser_urls:
                final_url = browser_urls[-1]
            html = rendered
            try:
                result = extractor.extract(
                    html,
                    title_xpath=title_xpath,
                    publish_time_xpath=publish_time_xpath,
                    body_xpath=body_xpath,
                    with_body_html=True,
                )
            except NoContentException:
                result = None
            # 浏览器渲染后的 DOM 与首屏 HTML 不同：container 模式必须在
            # 渲染后的页面上再应用一次，否则 JS 站点仍会退回 GNE 密度算法，
            # article_body_mode=container 看似配置成功却静默失效。
            result = _apply_container(result, html)
            if result is None:
                LOG.info("浏览器渲染后仍无法提取正文。可能是列表页，或不是新闻文章页。")
                return None
            if content_is_error_page(result.get("title"), result.get("content")):
                LOG.info(
                    "浏览器渲染后页面为错误页，按无法提取正文处理: %s",
                    analysis_contract.sanitize_url_for_log(url),
                )
                return None
            if content_needs_render(result.get("content")):
                if not content_is_too_short(result.get("content")):
                    LOG.info("浏览器渲染后仍无法提取正文。可能是列表页，或不是新闻文章页。")
                    return None
                LOG.warning("渲染回退后正文仍不足 %d 字，仍按原文返回。", MIN_CONTENT_LENGTH)
    # 抽取出的图片可能是 //cdn.example.com/x.jpg 这类协议相对地址，
    # 按文章 URL 补全，避免下游拿到无法直接使用的地址。
    result["images"] = normalize_images(result.get("images"), url)
    # 正文 HTML 来自第三方页面，入库前统一清洗：只保留排版标签与安全属性，
    # 前端才能安全地 v-html 渲染（图片/表格/代码块等富文本形态）。
    try:
        result["body_html"] = sanitize_body_html(result.get("body_html"), url)
    except Exception:  # noqa: BLE001 - 清洗失败按无 HTML 降级，不中断入库
        LOG.warning(
            "正文 HTML 清洗失败，已按空 HTML 处理: %s",
            analysis_contract.sanitize_url_for_log(url),
            exc_info=True,
        )
        result["body_html"] = ""
    result["_source_html"] = html
    return _with_final_url(result)


def extract_article(
    url: str,
    extractor: GeneralNewsExtractor,
    *,
    allow_browser: bool = True,
    url_validator: Callable[[str], None] | None = None,
    pin_connection: bool = True,
    title_xpath: str = "",
    publish_time_xpath: str = "",
    body_xpath: str = "",
    body_mode: str = "",
    final_url_sink: list[str] | None = None,
) -> dict | None:
    """抓取单个 URL 并抽取正文；必要时回退浏览器，失败或正文为空时返回 None。

    final_url_sink 非空时追加重定向后的最终 URL（HTTP 抓取取 resp.geturl()，
    浏览器回退取 page.url），供调用方在入库前校验落地页仍属于允许的源。
    """
    LOG.info("正在抓取: %s", analysis_contract.sanitize_url_for_log(url))
    already_rendered = False
    final_url = ""
    try:
        fetch_urls: list[str] = []
        html = fetch_html(
            url,
            url_validator=url_validator,
            pin_connection=pin_connection,
            final_url_sink=fetch_urls,
        )
        if fetch_urls:
            final_url = fetch_urls[-1]
    except urllib.error.HTTPError as exc:
        if exc.code not in BROWSER_FALLBACK_HTTP_CODES:
            LOG.warning("抓取失败（HTTP %s）。", exc.code)
            return None
        if not allow_browser:
            LOG.info("直接抓取被拒绝(HTTP %s)，且浏览器回退已禁用。", exc.code)
            return None
        LOG.info("直接抓取被拒绝(HTTP %s)，正在用本机 Chrome 无头模式渲染...", exc.code)
        browser_urls: list[str] = []
        rendered = fetch_html_with_browser(
            url, url_validator=url_validator, final_url_sink=browser_urls
        )
        if rendered is None:
            LOG.warning("浏览器回退失败。")
            return None
        if browser_urls:
            final_url = browser_urls[-1]
        html = rendered
        already_rendered = True
    except (
        urllib.error.URLError,
        ValueError,
        TimeoutError,
        ConnectionError,
        http.client.HTTPException,
    ) as exc:
        LOG.warning(
            "抓取失败（网络错误或网址无效）：%s",
            analysis_contract.sanitize_log_text(exc),
        )
        return None

    result = extract_from_html(
        html,
        url,
        extractor,
        allow_browser=allow_browser,
        url_validator=url_validator,
        already_rendered=already_rendered,
        title_xpath=title_xpath,
        publish_time_xpath=publish_time_xpath,
        body_xpath=body_xpath,
        body_mode=body_mode,
        final_url=final_url,
    )
    if result is not None and final_url_sink is not None:
        final_url_sink.append(str(result.get("_final_url") or final_url or url))
    return result


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if len(sys.argv) > 1:
        url = sys.argv[1].strip()
    else:
        url = input("请输入新闻文章网址: ").strip()

    if not url:
        print("未输入网址。")
        return
    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    try:
        result = extract_article(url, GeneralNewsExtractor())
    finally:
        # 单 URL 命令行入口用完即退出，但显式回收更安全（被当作库调用时同理）。
        close_thread_browser()
    if result is None:
        return

    output = {
        "url": url,
        "title": result.get("title", ""),
        "publish_time": result.get("publish_time", ""),
        "author": result.get("author", ""),
        "content": result.get("content", ""),
        "images": result.get("images", []),
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
