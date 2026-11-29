"""[网络]的联网范围。只允许任务给定域名的公开 HTTP(S) 页面。"""
from dataclasses import dataclass
import ipaddress
import re
import socket
from urllib.parse import quote, urlsplit, urlunsplit


def public_ip(value):
    address = ipaddress.ip_address(value)
    # 显式排除隧道/映射地址，避免不同 Python 版本对特殊地址的分类差异。
    if (not address.is_global or address.is_multicast or address.is_reserved
            or address.is_loopback or address.is_link_local or address.is_unspecified):
        raise PermissionError("[网络]只访问公网地址，不能访问本机、内网或特殊地址")
    if address.version == 6 and (address.ipv4_mapped or address.sixtofour or address.teredo
                                or address in ipaddress.ip_network('64:ff9b::/96')):
        raise PermissionError("[网络]不访问 IPv6 映射或隧道地址")
    return address


def normalize_url(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 2048:
        raise ValueError("URL 必须是 1–2048 字符的字符串")
    if any(ord(c) < 33 or ord(c) == 127 for c in value) or '\\' in value:
        raise ValueError("URL 不能包含空白、控制字符或反斜线")
    parts = urlsplit(value)
    if parts.scheme not in {'http', 'https'} or not parts.hostname:
        raise PermissionError("只允许 http:// 或 https:// 网页链接")
    if parts.username is not None or parts.password is not None:
        raise PermissionError("网页链接不能携带登录凭据")
    host = parts.hostname.rstrip('.').encode('idna').decode('ascii').lower()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if (len(host) > 253 or '.' not in host or
                any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', p) for p in host.split('.'))):
            raise ValueError("无效的公开域名")
        if host.endswith(('.localhost', '.local', '.internal', '.home', '.test', '.invalid')):
            raise PermissionError("不允许本地域名")
    else:
        public_ip(address)
    port = parts.port or (443 if parts.scheme == 'https' else 80)
    if port != (443 if parts.scheme == 'https' else 80):
        raise PermissionError("首版只支持 HTTP 80 与 HTTPS 443 端口")
    authority = f'[{host}]' if ':' in host else host
    path = quote(parts.path or '/', safe="/%:@!$&'()*+,;=-._~")
    query = quote(parts.query, safe="/%?:@!$&'()*+,;=-._~")
    normalized = urlunsplit((parts.scheme, authority, path, query, ''))
    if len(normalized) > 2048:
        raise ValueError("编码后的 URL 过长")
    return normalized


def resolve_public(host, port):
    """先验证所有解析结果；连接时使用返回的地址，不再按域名二次解析。"""
    records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not records:
        raise OSError("域名没有可用地址")
    for family, _, _, _, sockaddr in records:
        if family not in (socket.AF_INET, socket.AF_INET6):
            raise PermissionError("不支持的地址类型")
        public_ip(sockaddr[0])
    return records


@dataclass(frozen=True)
class WebPolicy:
    urls: tuple[str, ...]
    hosts: frozenset[str]
    max_steps: int = 16
    max_tool_calls: int = 24
    max_read_bytes: int = 2097152
    max_page_bytes: int = 524288
    max_context_chars: int = 144000
    max_pages: int = 4
    timeout_seconds: int = 90

    @classmethod
    def create(cls, urls):
        if not isinstance(urls, list) or not 1 <= len(urls) <= 4:
            raise ValueError("requested_urls 必须包含 1–4 个网页链接")
        normalized = tuple(dict.fromkeys(normalize_url(url) for url in urls))
        return cls(normalized, frozenset(urlsplit(url).hostname for url in normalized))

    def check_url(self, url):
        normalized = normalize_url(url)
        if urlsplit(normalized).hostname not in self.hosts:
            raise PermissionError("网页域名超出本次任务范围；不会自动访问新域名")
        return normalized
