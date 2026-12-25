import json

import httpx
import pytest

from leo_video_pipeline.web_crawler import WebCrawler

HTML = """
<!doctype html>
<html>
  <head>
    <title>Sapiens review</title>
    <meta name="author" content="Bethinking">
    <meta name="description" content="A review of Sapiens">
    <link rel="canonical" href="/human-life/sapiens-review">
  </head>
  <body>
    <header><p>Site menu and subscription banner</p></header>
    <nav><p>Home About Contact</p></nav>
    <main>
      <h1>Sapiens and human history</h1>
      <p>Harari develops a sweeping argument about cooperation and shared stories.</p>
      <section><p>The review also considers the evidence and its limitations.</p></section>
    </main>
    <footer><p>Copyright and newsletter links</p></footer>
  </body>
</html>
"""
PUBLIC_IP = "93.184.216.34"


def public_urls(monkeypatch):
    monkeypatch.setattr(
        "leo_video_pipeline.web_crawler._system_resolver",
        lambda _host, _port: [PUBLIC_IP],
    )


def test_crawler_extracts_main_content_and_metadata(monkeypatch):
    public_urls(monkeypatch)

    def handler(request):
        assert request.url == httpx.URL(f"https://{PUBLIC_IP}/article")
        assert request.headers["host"] == "example.com"
        return httpx.Response(200, text=HTML, headers={"content-type": "text/html; charset=utf-8"})

    document = WebCrawler(
        httpx.Client(transport=httpx.MockTransport(handler))
    ).crawl("https://example.com/article")

    assert document.url == "https://example.com/human-life/sapiens-review"
    assert document.title == "Sapiens review"
    assert document.author == "Bethinking"
    assert document.description == "A review of Sapiens"
    assert "shared stories" in document.content
    assert "Site menu" not in document.content
    assert "Copyright" not in document.content


def test_crawler_recovers_from_incorrect_page_encoding(monkeypatch):
    public_urls(monkeypatch)
    body = (
        f"<html><head><title>Sapiens {chr(0x2013)} a review</title></head>"
        "<body><main><p>" + ("Useful evidence. " * 20) + "</p></main></body></html>"
    )

    def handler(_request):
        return httpx.Response(
            200,
            content=body.encode("cp1252"),
            headers={"content-type": "text/html; charset=UTF-8"},
        )

    document = WebCrawler(
        httpx.Client(transport=httpx.MockTransport(handler))
    ).crawl("https://example.com/article")

    assert document.title == "Sapiens \u2013 a review"
    assert "\ufffd" not in document.content


def test_crawler_follows_safe_redirects(monkeypatch):
    public_urls(monkeypatch)
    requests = []

    def handler(request):
        requests.append(str(request.url))
        if request.url.path == "/old":
            return httpx.Response(302, headers={"location": "/new"})
        return httpx.Response(
            200,
            text=HTML,
            headers={"content-type": "text/html"},
        )

    document = WebCrawler(
        httpx.Client(transport=httpx.MockTransport(handler))
    ).crawl("https://example.com/old")

    assert document.url == "https://example.com/human-life/sapiens-review"
    assert requests == [f"https://{PUBLIC_IP}/old", f"https://{PUBLIC_IP}/new"]


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("file:///tmp/article.html", "HTTP"),
        ("https://user:secret@example.com", "credentials"),
    ],
)
def test_crawler_rejects_unsafe_url_forms(url, message):
    with pytest.raises(ValueError, match=message):
        WebCrawler().crawl(url)


def test_crawler_rejects_private_resolved_hosts(monkeypatch):
    monkeypatch.setattr(
        "leo_video_pipeline.web_crawler.socket.getaddrinfo",
        lambda *_args, **_kwargs: [
            (2, 1, 6, "", ("127.0.0.1", 443)),
        ],
    )

    with pytest.raises(ValueError, match="public internet"):
        WebCrawler().crawl("https://internal.example/article")


def test_crawler_rejects_non_html_and_oversized_content(monkeypatch):
    public_urls(monkeypatch)

    non_html = httpx.Client(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(200, content=b"{}", headers={"content-type": "application/json"})
        )
    )
    with pytest.raises(ValueError, match="HTML content"):
        WebCrawler(non_html).crawl("https://example.com/api")

    oversized = httpx.Client(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(
                200,
                content=b"x" * 9,
                headers={"content-type": "text/html"},
            )
        )
    )
    with pytest.raises(ValueError, match="exceeds"):
        WebCrawler(oversized, max_bytes=8).crawl("https://example.com/article")


def test_crawler_saves_markdown_and_json(tmp_path, monkeypatch):
    public_urls(monkeypatch)

    document, artifacts = WebCrawler(
        httpx.Client(
            transport=httpx.MockTransport(
                lambda _request: httpx.Response(
                    200,
                    text=HTML,
                    headers={"content-type": "text/html"},
                )
            )
        )
    ).crawl_and_save("https://example.com/article", tmp_path)

    assert artifacts.markdown == tmp_path / "web-content.md"
    assert artifacts.source == tmp_path / "web-content.json"
    assert document.content in artifacts.markdown.read_text(encoding="utf-8")
    saved = json.loads(
        artifacts.source.read_text(encoding="utf-8")
    )
    assert saved["content"] == document.content

