"""Object-oriented public web-page ingestion and artifact serialization."""
from __future__ import annotations

import ipaddress
import json
import socket
import uuid
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

__all__ = [
    "WebCrawlArtifacts",
    "WebCrawler",
    "WebDocument",
    "WebDocumentWriter",
]

_BLOCK_TAGS = {
    "address",
    "article",
    "blockquote",
    "br",
    "dd",
    "div",
    "dt",
    "figcaption",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "main",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "td",
    "th",
    "tr",
    "ul",
}
_IGNORED_TAGS = {
    "aside",
    "button",
    "footer",
    "form",
    "header",
    "nav",
    "noscript",
    "script",
    "style",
    "svg",
    "template",
}
_CONTENT_TAGS = {"article", "main"}


@dataclass(frozen=True)
class WebDocument:
    """Normalized evidence extracted from one public web page."""

    url: str
    title: str
    content: str
    description: str = ""
    author: str = ""

    def as_source_context(self, max_chars: int = 60_000) -> str:
        """Format bounded source evidence for a metadata-generation prompt."""
        content = self.content[:max_chars]
        if len(self.content) > max_chars:
            content += "\n\n[Source truncated at the configured evidence limit.]"
        fields = [
            f"Canonical URL: {self.url}",
            f"Page title: {self.title}",
        ]
        if self.author:
            fields.append(f"Page author: {self.author}")
        if self.description:
            fields.append(f"Page description: {self.description}")
        return "\n".join(fields) + "\n\nEXTRACTED MAIN CONTENT\n" + content

    def as_json(self) -> str:
        """Serialize the extracted document as stable, human-readable JSON."""
        return json.dumps({
            "url": self.url,
            "title": self.title,
            "description": self.description,
            "author": self.author,
            "content": self.content,
        }, ensure_ascii=False, indent=2) + "\n"

    def as_markdown(self) -> str:
        """Serialize the extracted document as portable Markdown evidence."""
        metadata = [
            f"# {self.title}",
            "",
            f"- **Source:** {self.url}",
        ]
        if self.author:
            metadata.append(f"- **Author:** {self.author}")
        if self.description:
            metadata.extend(["", f"> {self.description}"])
        return "\n".join(metadata) + "\n\n## Main content\n\n" + self.content + "\n"


@dataclass(frozen=True)
class WebCrawlArtifacts:
    """Files created from one crawled web document."""

    markdown: Path
    source: Path


class WebDocumentWriter:
    """Persist one extracted document as Markdown and JSON."""

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory).expanduser().resolve()

    def write(self, document: WebDocument) -> WebCrawlArtifacts:
        self.directory.mkdir(parents=True, exist_ok=True)
        markdown = self.directory / "web-content.md"
        source = self.directory / "web-content.json"
        _atomic_write_pair(
            (markdown, document.as_markdown()),
            (source, document.as_json()),
        )
        return WebCrawlArtifacts(markdown=markdown, source=source)


class _ArticleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self._in_title = False
        self._ignored_depth = 0
        self._content_depth = 0
        self._current: list[str] = []
        self._main_blocks: list[str] = []
        self._fallback_blocks: list[str] = []
        self.metadata: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attributes = {name.lower(): value or "" for name, value in attrs}
        if tag == "title":
            self._in_title = True
        if tag == "meta":
            name = (
                attributes.get("name", "")
                or attributes.get("property", "")
            ).strip().lower()
            content = attributes.get("content", "").strip()
            if name and content:
                self.metadata.setdefault(name, content)
        if tag == "link" and attributes.get("rel", "").lower() == "canonical":
            canonical = attributes.get("href", "").strip()
            if canonical:
                self.metadata.setdefault("canonical", canonical)
        if tag in _IGNORED_TAGS:
            self._flush()
            self._ignored_depth += 1
        elif self._ignored_depth == 0:
            if tag in _CONTENT_TAGS:
                self._content_depth += 1
            if tag in _BLOCK_TAGS:
                self._flush()

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
        if tag in _IGNORED_TAGS:
            self._flush()
            self._ignored_depth = max(0, self._ignored_depth - 1)
        elif self._ignored_depth == 0:
            if tag in _BLOCK_TAGS:
                self._flush()
            if tag in _CONTENT_TAGS:
                self._content_depth = max(0, self._content_depth - 1)

    def handle_data(self, data: str) -> None:
        text = unescape(data).strip()
        if not text or self._ignored_depth:
            return
        if self._in_title:
            self.title_parts.append(text)
        else:
            self._current.append(text)

    def close(self) -> None:
        self._flush()
        super().close()

    def _flush(self) -> None:
        text = " ".join(" ".join(self._current).split())
        self._current = []
        if not text:
            return
        target = self._main_blocks if self._content_depth else self._fallback_blocks
        if not target or target[-1] != text:
            target.append(text)

    @property
    def title(self) -> str:
        candidates = (
            " ".join(self.title_parts).strip(),
            self.metadata.get("og:title", ""),
            self.metadata.get("twitter:title", ""),
        )
        return next((value for value in candidates if value), "")

    @property
    def description(self) -> str:
        return (
            self.metadata.get("description", "")
            or self.metadata.get("og:description", "")
            or self.metadata.get("twitter:description", "")
        )

    @property
    def author(self) -> str:
        return self.metadata.get("author", "") or self.metadata.get("article:author", "")

    @property
    def content(self) -> str:
        main = "\n\n".join(self._main_blocks).strip()
        fallback = "\n\n".join(self._main_blocks + self._fallback_blocks).strip()
        return main if len(main) >= 200 else fallback


class PublicUrlPolicy:
    """Validate URLs and reject non-public network destinations."""

    @staticmethod
    def validate(url: str) -> str:
        normalized = url.strip()
        parsed = urlsplit(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("URL must be an absolute HTTP(S) URL")
        if parsed.username or parsed.password:
            raise ValueError("URL credentials are not allowed")

        hostname = parsed.hostname
        try:
            addresses = {
                item[4][0]
                for item in socket.getaddrinfo(hostname, parsed.port or 443)
            }
        except OSError as error:
            raise ValueError(f"Unable to resolve URL host: {hostname}") from error
        if not addresses:
            raise ValueError(f"Unable to resolve URL host: {hostname}")
        for address in addresses:
            if not ipaddress.ip_address(address).is_global:
                raise ValueError(
                    "URL host must resolve to a public internet address"
                )
        return normalized


class HtmlContentExtractor:
    """Parse an HTML response into a normalized web document."""

    @staticmethod
    def extract(url: str, html: str) -> WebDocument:
        parser = _ArticleParser()
        parser.feed(html)
        parser.close()
        title = parser.title
        content = parser.content
        if not content:
            raise ValueError("URL does not contain readable page content")
        canonical = parser.metadata.get("canonical", "")
        return WebDocument(
            url=urljoin(url, canonical) if canonical else url,
            title=(
                title
                or urlsplit(url).path.rsplit("/", 1)[-1]
                or urlsplit(url).netloc
            ),
            description=parser.description,
            author=parser.author,
            content=content,
        )


@dataclass(frozen=True)
class FetchedPage:
    """One validated HTML response."""

    url: str
    html: str


class WebPageFetcher:
    """Fetch bounded public HTML with redirect and encoding handling."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        timeout: float = 30,
        max_bytes: int = 2_000_000,
        max_redirects: int = 5,
    ) -> None:
        if client is not None and client.is_closed:
            raise ValueError("HTTP client is closed")
        self.client = client
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.max_redirects = max_redirects

    def fetch(self, url: str) -> FetchedPage:
        current = PublicUrlPolicy.validate(url)
        client = self.client or httpx.Client(
            headers={"User-Agent": "LEO-Video-Creator/0.2"},
            timeout=self.timeout,
            follow_redirects=False,
        )
        try:
            for redirects in range(self.max_redirects + 1):
                with client.stream("GET", current, timeout=self.timeout) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")
                        if not location:
                            raise RuntimeError(
                                f"Redirect from {current} has no Location header"
                            )
                        current = PublicUrlPolicy.validate(
                            urljoin(current, location)
                        )
                        if redirects == self.max_redirects:
                            raise RuntimeError(
                                f"Too many redirects while crawling {url}"
                            )
                        continue
                    response.raise_for_status()
                    self._validate_content_type(response)
                    content = self._read_bounded(response)
                    return FetchedPage(
                        url=current,
                        html=_decode_html(
                            content,
                            response.encoding or "utf-8",
                        ),
                    )
        except httpx.HTTPError as error:
            raise RuntimeError(f"Unable to crawl {url}: {error}") from error
        finally:
            if self.client is None:
                client.close()
        raise RuntimeError(f"Unable to crawl {url}")

    @staticmethod
    def _validate_content_type(response: httpx.Response) -> None:
        media_type = (
            response.headers.get("content-type", "")
            .split(";", 1)[0]
            .strip()
            .lower()
        )
        if (
            media_type
            and media_type != "text/html"
            and not media_type.endswith("+html")
        ):
            raise ValueError(f"URL does not return HTML content: {media_type}")

    def _read_bounded(self, response: httpx.Response) -> bytes:
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > self.max_bytes:
                raise ValueError(
                    f"HTML response exceeds {_human_size(self.max_bytes)}"
                )
            chunks.append(chunk)
        return b"".join(chunks)


class WebCrawler:
    """Coordinate page fetching, extraction, and optional serialization."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        timeout: float = 30,
        max_bytes: int = 2_000_000,
        max_redirects: int = 5,
    ) -> None:
        self.fetcher = WebPageFetcher(
            client,
            timeout=timeout,
            max_bytes=max_bytes,
            max_redirects=max_redirects,
        )
        self.extractor = HtmlContentExtractor()

    def crawl(self, url: str) -> WebDocument:
        """Fetch ``url`` and return normalized main-content evidence."""
        page = self.fetcher.fetch(url)
        return self.extractor.extract(page.url, page.html)

    def crawl_and_save(
        self,
        url: str,
        output_dir: str | Path,
    ) -> tuple[WebDocument, WebCrawlArtifacts]:
        """Crawl one page and persist its evidence artifacts."""
        document = self.crawl(url)
        return document, WebDocumentWriter(output_dir).write(document)


def _human_size(size: int) -> str:
    if size >= 1_000_000:
        return f"{size // 1_000_000} MB"
    return f"{size // 1_000} KB"


def _atomic_write_pair(
    *artifacts: tuple[Path, str],
) -> None:
    temporary_files: list[tuple[Path, Path]] = []
    try:
        for target, content in artifacts:
            temporary = target.with_name(
                f".{target.stem}-{uuid.uuid4().hex}.tmp"
            )
            temporary.write_text(
                content,
                encoding="utf-8",
                newline="\n",
            )
            temporary_files.append((temporary, target))
        for temporary, target in temporary_files:
            temporary.replace(target)
    finally:
        for temporary, _target in temporary_files:
            temporary.unlink(missing_ok=True)


def _decode_html(content: bytes, declared_encoding: str) -> str:
    encodings = list(dict.fromkeys((
        declared_encoding,
        "utf-8",
        "cp1252",
    )))
    for encoding in encodings:
        try:
            return content.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return content.decode("utf-8", errors="replace")
