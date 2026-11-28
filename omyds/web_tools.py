"""[网络]唯一的工具：读取网页文本。页面缓存与分页只存在于本次任务。"""
from html.parser import HTMLParser
import http.client
import json
import socket
import ssl
from urllib.parse import urljoin
from urllib.error import HTTPError

from .web_fetch import fetch_page
from .web_policy import normalize_url
from .task_policy import TaskStopped


class PageText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.links, self.title = [], [], []
        self.ignored = []
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style', 'noscript', 'template', 'svg'}:
            self.ignored.append(tag)
        if self.ignored:
            return
        if tag == 'title':
            self.in_title = True
        if tag in {'p', 'div', 'br', 'li', 'h1', 'h2', 'h3', 'tr', 'section', 'article'}:
            self.parts.append('\n')
        if tag == 'a' and len(self.links) < 30:
            href = dict(attrs).get('href')
            if href:
                self.links.append(href)

    def handle_endtag(self, tag):
        if self.ignored:
            if tag == self.ignored[-1]:
                self.ignored.pop()
            return
        if tag == 'title':
            self.in_title = False
        if tag in {'p', 'div', 'li', 'h1', 'h2', 'h3', 'tr', 'section', 'article'}:
            self.parts.append('\n')

    def handle_data(self, data):
        if not self.ignored:
            if self.in_title:
                self.title.append(data)
            else:
                self.parts.append(data)


def page_text(url, media, charset, data):
    try:
        text = data.decode(charset, errors='replace')
    except (LookupError, ValueError):
        text = data.decode('utf-8', errors='replace')
    if '\x00' in text:
        raise ValueError("网页正文包含二进制数据")
    title, links = '', []
    if media in {'text/html', 'application/xhtml+xml'}:
        parser = PageText()
        parser.feed(text)
        parser.close()
        text = ''.join(parser.parts)
        title = ''.join(parser.title).strip()[:200]
        for value in parser.links:
            try:
                link = normalize_url(urljoin(url, value))
                if link not in links:
                    links.append(link)
            except (ValueError, OSError):
                continue
    # 行号只针对提取后的文本；按 300 字符拆长行，分页不会丢掉一行的尾部。
    text = '\n'.join(' '.join(line.split()) for line in text.splitlines() if line.strip())
    truncated = len(text) > 24000
    text = text[:24000]
    lines = [line[i:i + 300] for line in text.splitlines() for i in range(0, len(line), 300)]
    return {'title': title, 'lines': lines, 'links': links[:10], 'content_truncated': truncated}


class WebTools:
    def __init__(self, policy, budget):
        self.policy, self.budget = policy, budget
        self.cache = {}
        self.evidence = set()
        self.blocked = 0
        self.partial = False
        self.failure = None
        self.last_error = ""
        self.excerpt = ""

    def close(self):
        self.cache.clear()

    @property
    def schemas(self):
        return [{'type': 'function', 'function': {
            'name': 'fetch_webpage',
            'description': 'GET 读取授权域名内公开网页，返回提取文本和链接；不执行 JS。按 next_line 从任务内缓存继续读取。行号不是 HTML 源码行号。',
            'parameters': {'type': 'object', 'properties': {
                'url': {'type': 'string'},
                'start_line': {'type': 'integer', 'minimum': 1},
                'max_lines': {'type': 'integer', 'minimum': 1, 'maximum': 80},
            }, 'required': ['url'], 'additionalProperties': False},
        }}]

    def fetch_webpage(self, url, start_line=1, max_lines=30):
        normalized = self.policy.check_url(url)
        if normalized not in self.cache:
            if len(self.cache) >= self.policy.max_pages:
                raise TaskStopped("已达到本任务 4 页上限")
            final_url, media, charset, data = fetch_page(normalized, self.policy, self.budget)
            page = page_text(final_url, media, charset, data)
            self.cache[normalized] = final_url, page
        final_url, page = self.cache[normalized]
        self.evidence.add(final_url)
        if not self.excerpt:
            self.excerpt = (page['title'] + ' ' + ' '.join(page['lines'][:4])).strip()[:320]
        self.partial = self.partial or page['content_truncated']
        start = start_line - 1
        lines = page['lines'][start:start + max_lines]
        links = list(page['links'])
        while True:
            result = {'url': final_url, 'title': page['title'],
                      'text': '\n'.join(f'{start + i + 1}: {line}' for i, line in enumerate(lines)),
                      'next_line': start + len(lines) + 1 if start + len(lines) < len(page['lines']) else None,
                      'content_truncated': page['content_truncated'], 'links': links}
            packed = json.dumps(result, ensure_ascii=False)
            if len(packed) <= 7500:
                return packed
            if links:
                links.pop()
            elif lines:
                lines.pop()
            else:
                raise ValueError("网页地址过长，无法生成有限返回")

    def execute(self, call):
        self.budget.remaining()
        self.budget.tool_calls += 1
        if self.budget.tool_calls > self.policy.max_tool_calls:
            raise TaskStopped("已达到网页工具调用上限")
        try:
            if call['function']['name'] != 'fetch_webpage':
                raise PermissionError("[网络]只有 fetch_webpage，没有文件、shell、写入或派生工具")
            args = json.loads(call['function']['arguments'])
            if not isinstance(args, dict) or args.keys() - {'url', 'start_line', 'max_lines'}:
                raise ValueError("网页工具参数不符合只读接口")
            if not isinstance(args.get('url'), str):
                raise ValueError("url 必须是字符串")
            for key, default, maximum in (('start_line', 1, 24001), ('max_lines', 30, 80)):
                value = args.get(key, default)
                if type(value) is not int or not 1 <= value <= maximum:
                    raise ValueError(f"{key} 超出范围")
            return self.fetch_webpage(**args)
        except (OSError, ValueError, KeyError, http.client.HTTPException) as exc:
            if isinstance(exc, HTTPError):
                self.failure = {404: 'not_found', 403: 'refused', 401: 'refused', 429: 'rate_limit'}.get(exc.code, 'http_error')
            elif isinstance(exc, PermissionError):
                self.failure = 'refused'
            elif isinstance(exc, ssl.SSLError):
                self.failure = 'tls'
            elif isinstance(exc, socket.gaierror):
                self.failure = 'dns'
            elif isinstance(exc, TimeoutError):
                self.failure = 'timeout'
            elif isinstance(exc, (OSError, http.client.HTTPException)):
                self.failure = 'network'
            else:
                self.failure = 'invalid_request'
            self.last_error = str(exc)[:160]
            self.blocked += 1
            return f"网页工具未完成：{exc}"
