"""受限 GET 客户端：验证解析地址后直接连接，逐跳验证重定向，无代理/凭据/文件上传。"""
import http.client
import socket
import ssl
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit

from .web_policy import resolve_public


def tls_context():
    # 不继承 SSLKEYLOGFILE，且保留系统 CA 兼容性；这里的证书读取属于客户端。
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    for path in ('/etc/pki/tls/certs/ca-bundle.crt', '/etc/ssl/certs/ca-certificates.crt',
                 '/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem'):
        if Path(path).is_file():
            context.load_verify_locations(path)
            break
    context.set_alpn_protocols(['http/1.1'])
    return context


def connect_public(parts, budget):
    port = 443 if parts.scheme == 'https' else 80
    records = resolve_public(parts.hostname, port)
    last_error = None
    for family, socktype, proto, _, sockaddr in records:
        try:
            sock = socket.socket(family, socktype, proto)
        except OSError as exc:
            last_error = exc
            continue
        try:
            sock.settimeout(min(10, budget.remaining()))
            sock.connect(sockaddr)
            if parts.scheme == 'https':
                sock = tls_context().wrap_socket(sock, server_hostname=parts.hostname)
            return sock
        except BaseException as exc:
            sock.close()
            if not isinstance(exc, OSError):
                raise
            last_error = exc
    if last_error is not None:
        raise last_error
    raise OSError("没有可连接的公网地址")


def fetch_page(url, policy, budget):
    """返回最终 URL、媒体类型、字符集和有上限的正文；不执行 JS，不保存下载。"""
    current = policy.check_url(url)
    for hop in range(4):
        budget.remaining()
        parts = urlsplit(current)
        conn = http.client.HTTPConnection(parts.hostname, 443 if parts.scheme == 'https' else 80)
        sock = connect_public(parts, budget)
        conn.sock = sock
        try:
            target = parts.path + ('?' + parts.query if parts.query else '')
            sock.settimeout(min(10, budget.remaining()))
            conn.request('GET', target, headers={
                'User-Agent': 'OmyDs/0.2.1b (read-only webpage agent)',
                'Accept': 'text/html, text/plain, text/markdown, application/xhtml+xml',
                'Accept-Encoding': 'identity', 'Connection': 'close',
            })
            sock.settimeout(min(10, budget.remaining()))
            response = conn.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                location = response.getheader('Location')
                if not location or hop == 3:
                    raise ValueError("重定向缺少地址或超过 3 次上限")
                redirected = policy.check_url(urljoin(current, location))
                if parts.scheme == 'https' and urlsplit(redirected).scheme != 'https':
                    raise PermissionError("拒绝从 HTTPS 降级到 HTTP")
                current = redirected
                continue
            if response.status != 200:
                raise HTTPError(current, response.status, f"网页返回 HTTP {response.status}", response.headers, None)
            media = response.headers.get_content_type()
            if media not in {'text/html', 'text/plain', 'text/markdown', 'application/xhtml+xml'}:
                raise ValueError(f"首版不支持此内容类型：{media}")
            if response.getheader('Content-Encoding', 'identity').lower() != 'identity':
                raise ValueError("服务器未按请求返回未压缩正文，已停止读取")
            length = response.getheader('Content-Length')
            if length is not None and (int(length) < 0 or int(length) > policy.max_page_bytes):
                raise ValueError("网页超过单页 512 KiB 上限")
            data = bytearray()
            while not response.isclosed():
                sock.settimeout(min(10, budget.remaining()))
                chunk = response.read1(min(8192, policy.max_page_bytes + 1 - len(data)))
                if not chunk:
                    break
                budget.charge_read(len(chunk))
                data.extend(chunk)
                if len(data) > policy.max_page_bytes:
                    raise ValueError("网页超过单页 512 KiB 上限")
            if length is not None and len(data) != int(length):
                raise OSError("网页响应提前结束")
            budget.remaining()
            return current, media, response.headers.get_content_charset() or 'utf-8', bytes(data)
        finally:
            conn.close()
            sock.close()
