from pathlib import Path

from research_wiki.config import AppConfig
from research_wiki.sources import FetchResponse, SourceCache, SourceLoader


class FakeFetcher:
    def __init__(self, response: FetchResponse):
        self.response = response
        self.calls: list[str] = []

    def __call__(self, url: str) -> FetchResponse:
        self.calls.append(url)
        return self.response


def test_loads_vault_markdown_and_applies_max_chars(tmp_path: Path):
    (tmp_path / "Notes").mkdir()
    (tmp_path / "Notes" / "example.md").write_text("# Example\n\nLong text")
    config = AppConfig()
    config.source.max_chars = 10

    source = SourceLoader(tmp_path, config).load("Notes/example")

    assert source.kind == "markdown"
    assert source.title == "Example"
    assert source.relpath == "Notes/example.md"
    assert source.text == "# Example\n"


def test_extracts_html_and_reuses_model_agnostic_cache(tmp_path: Path):
    html = b"""
    <html><head><title>A useful page</title></head>
    <body><main><h1>A useful page</h1><p>Distinctive article content.</p></main></body>
    </html>
    """
    fetcher = FakeFetcher(
        FetchResponse(html, "text/html; charset=utf-8", "https://example.test/page")
    )

    first = SourceLoader(tmp_path, fetcher=fetcher).load_url("https://example.test/page")
    second = SourceLoader(tmp_path, fetcher=fetcher).load_url("https://example.test/page")

    assert first.kind == "html"
    assert first.title == "A useful page"
    assert "Distinctive article content" in first.text
    assert not first.cached
    assert second.cached
    assert len(fetcher.calls) == 1
    assert (tmp_path / ".research-wiki" / "source-cache.json").is_file()

    refreshed = SourceLoader(tmp_path, fetcher=fetcher).load_url(
        "https://example.test/page",
        refresh=True,
    )
    assert not refreshed.cached
    assert len(fetcher.calls) == 2


def test_cache_key_changes_with_url_body_and_extraction_signature(tmp_path: Path):
    cache = SourceCache(tmp_path, "extract-v1")
    base = cache.key("https://example.test/a", b"body")

    assert base != cache.key("https://example.test/b", b"body")
    assert base != cache.key("https://example.test/a", b"changed")
    assert base != SourceCache(tmp_path, "extract-v2").key(
        "https://example.test/a", b"body"
    )


def test_extracts_public_pdf_with_injected_fetcher(tmp_path: Path):
    fetcher = FakeFetcher(
        FetchResponse(
            _simple_pdf("PDF source text"),
            "application/pdf",
            "https://example.test/paper",
        )
    )

    source = SourceLoader(tmp_path, fetcher=fetcher).load(
        "https://example.test/paper"
    )

    assert source.kind == "pdf"
    assert "PDF source text" in source.text
    assert source.url == "https://example.test/paper"


def test_cache_can_be_disabled(tmp_path: Path):
    config = AppConfig()
    config.source.cache = False
    fetcher = FakeFetcher(
        FetchResponse(
            b"<html><body><p>Enough readable article text for extraction.</p></body></html>",
            "text/html",
        )
    )

    SourceLoader(tmp_path, config, fetcher=fetcher).load_url(
        "https://example.test/no-cache"
    )

    assert not (tmp_path / ".research-wiki").exists()


def _simple_pdf(text: str) -> bytes:
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] "
            b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"
        ),
        (
            b"<< /Length %d >>\nstream\n%s\nendstream"
            % (
                len(f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode()),
                f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode(),
            )
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    pdf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n"
        ).encode()
    )
    return bytes(pdf)
