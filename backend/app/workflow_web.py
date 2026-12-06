"""Bounded public-web reader. DNS is validated and pinned for each connection."""

import asyncio
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
import httpx
from .advising import institution_domain


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.links = []
        self.skip = 0
        self.title = []
        self.in_title = False
        self.anchor_labels = {}
        self.anchor_href = None
        self.anchor_text = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "svg"}:
            self.skip += 1
        if tag in {"td", "th"}:
            self.parts.append(" | ")
        if tag == "title":
            self.in_title = True
        if tag == "a":
            href = dict(attrs).get("href", "")
            if href:
                self.links.append(href)
            self.anchor_href = href
            self.anchor_text = []
        if tag in {"p", "br", "li", "h1", "h2", "h3", "tr", "div"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "a" and self.anchor_href:
            self.anchor_labels[self.anchor_href] = " ".join(self.anchor_text)
            self.anchor_href = None
            self.anchor_text = []
        if tag in {"script", "style", "noscript", "svg"}:
            self.skip = max(0, self.skip - 1)
        if tag == "title":
            self.in_title = False

    def handle_data(self, value):
        if not self.skip:
            self.parts.append(value + " ")
            if self.anchor_href:
                self.anchor_text.append(value)
            if self.in_title:
                self.title.append(value)


def normalized(text):
    return re.sub(r"\s+", " ", str(text)).strip().casefold()


def validate_url(url):
    p = urlparse(url)
    host = p.hostname or ""
    if (
        p.scheme not in {"https", "http"}
        or not host
        or p.username
        or p.password
        or p.port not in {None, 80, 443}
    ):
        raise ValueError("只支持公开官网的 HTTP/HTTPS 链接，不能含凭据或特殊端口。")
    if host.lower() == "localhost" or host.lower().endswith((".local", ".localhost", ".internal")):
        raise ValueError("不能读取本机或私有网络。")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or ":" in host:
            raise ValueError("无效或非公开地址。")
    else:
        if not address.is_global:
            raise ValueError("不能读取本机或私有网络。")
    return p


async def public_address(host):
    try:
        info = await asyncio.wait_for(
            asyncio.to_thread(socket.getaddrinfo, host, None, type=socket.SOCK_STREAM), 8
        )
    except (OSError, asyncio.TimeoutError):
        raise ValueError("官网域名暂时无法解析，请稍后重试。")
    ips = list(dict.fromkeys(x[4][0] for x in info))
    if not ips or any(not ipaddress.ip_address(ip).is_global for ip in ips):
        raise ValueError("该链接解析到非公开网络，已停止读取。")
    return ips[0]


async def fetch_page(url, allowed_domain=None):
    original = url
    async with httpx.AsyncClient(timeout=25, trust_env=False, follow_redirects=False) as client:
        for _ in range(5):
            p = validate_url(url)
            if allowed_domain and institution_domain(url) != allowed_domain:
                raise ValueError("跳转离开学校官方域名，需另行核对。")
            ip = await public_address(p.hostname)
            target = httpx.URL(url).copy_with(host=ip)
            async with client.stream(
                "GET",
                target,
                headers={
                    "Host": p.netloc,
                    "User-Agent": "iCompass/0.4 public admissions research",
                    "Accept": "text/html,application/xhtml+xml,application/pdf",
                },
                extensions={"sni_hostname": p.hostname},
            ) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location:
                        raise ValueError("官网跳转缺少地址。")
                    url = urljoin(url, location)
                    continue
                if response.is_error:
                    raise ValueError(
                        f"官网暂时无法读取（HTTP {response.status_code}）。可粘贴官方文字补充。"
                    )
                typ = response.headers.get("content-type", "").split(";")[0]
                if typ not in {
                    "text/html",
                    "application/xhtml+xml",
                    "text/plain",
                    "application/pdf",
                }:
                    raise ValueError("该地址不是可研究的网页或 PDF。")
                chunks = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > 2_500_000:
                        raise ValueError("官网文件超过 2.5MB 阅读限制，请使用具体的项目页面。")
                    chunks.append(chunk)
                content = b"".join(chunks)
                if typ == "application/pdf":
                    from io import BytesIO
                    from pypdf import PdfReader

                    reader = PdfReader(BytesIO(content))
                    text = "\n".join(p.extract_text() or "" for p in reader.pages[:30])
                    links = []
                    labels = {}
                    title = "官方 PDF"
                else:
                    parser = PageText()
                    parser.feed(content.decode(response.encoding or "utf-8", errors="replace"))
                    text = "".join(parser.parts)
                    links = parser.links
                    labels = {
                        urljoin(url, k).split("#")[0]: v for k, v in parser.anchor_labels.items()
                    }
                    title = "".join(parser.title).strip()
                text = re.sub(r"[ \t]+", " ", text)
                text = re.sub(r"\n\s*\n+", "\n", text).strip()[:90000]
                if len(text) < 100:
                    raise ValueError("页面没有足够可读正文，可能需要人工粘贴或核对。")
                domain = institution_domain(url)
                relevant = []
                for link in links:
                    link = urljoin(url, link).split("#")[0]
                    if (
                        institution_domain(link) == domain
                        and (
                            re.search(
                                r"admi|apply|curricul|course|fee|tuition|require|deadline|program|degree",
                                link,
                                re.I,
                            )
                            or re.search(
                                r"program(?:me)? (?:web)?site|visit (?:the )?program|项目官网",
                                labels.get(link, ""),
                                re.I,
                            )
                        )
                        and link not in relevant
                        and link != url
                    ):
                        relevant.append(link)
                # Programme-specific admissions/curriculum links outrank global navigation.
                base_segments = {x for x in urlparse(url).path.lower().split('/') if len(x) > 3}

                def link_score(link):
                    path = urlparse(link).path.lower()
                    segments = {x for x in path.split('/') if len(x) > 3}
                    return (
                        (
                            100
                            if re.search(
                                r"program(?:me)? (?:web)?site|visit (?:the )?program|项目官网",
                                labels.get(link, ""),
                                re.I,
                            )
                            else 0
                        )
                        + (
                            30
                            if re.search(
                                r"how[-_]?apply|application[-_]?requirements?|admission[-_]?requirements?",
                                path,
                            )
                            else 15
                            if re.search(r"/admissions?/?$", path)
                            else 0
                        )
                        + len(base_segments & segments) * 8
                        + (
                            6
                            if re.search(
                                r'admission|apply|requirement|tuition|curricul|deadline', path
                            )
                            else 0
                        )
                        + (3 if re.search(r'master|meng|mscs|graduate', path) else 0)
                        - (8 if len(segments) <= 1 else 0)
                    )

                relevant.sort(key=link_score, reverse=True)
                return {
                    "url": url,
                    "requested_url": original,
                    "title": title[:300],
                    "text": text,
                    "links": relevant[:35],
                }
    raise ValueError("官网跳转次数过多，请使用最终官方地址。")
