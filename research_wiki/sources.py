from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from typing import Callable, Protocol
from urllib.parse import urlparse

import httpx
from pypdf import PdfReader
import trafilatura

from .config import AppConfig
from .vault import Vault, VaultNote


SOURCE_CACHE_FILE = "source-cache.json"
SOURCE_CACHE_VERSION = 2
EXTRACTION_SIGNATURE = "source-extraction-v1:trafilatura-text:pypdf-text"


@dataclass(frozen=True)
class FetchResponse:
    body: bytes
    content_type: str = ""
    final_url: str = ""


class Fetcher(Protocol):
    def __call__(self, url: str) -> FetchResponse: ...


@dataclass(frozen=True)
class LoadedSource:
    source: str
    kind: str
    title: str
    text: str
    url: str | None = None
    relpath: str | None = None
    cached: bool = False


class SourceCache:
    """Persistent cache for deterministic, model-independent extraction."""

    def __init__(
        self,
        vault_root: Path,
        extraction_signature: str = EXTRACTION_SIGNATURE,
    ):
        self.path = vault_root / ".research-wiki" / SOURCE_CACHE_FILE
        self.extraction_signature = extraction_signature
        self.data: dict[str, object] = {
            "version": SOURCE_CACHE_VERSION,
            "entries": {},
            "urls": {},
        }
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if loaded.get("version") == SOURCE_CACHE_VERSION:
                    self.data = loaded
            except (json.JSONDecodeError, OSError, TypeError):
                pass

    def key(self, url: str, body: bytes) -> str:
        digest = sha256()
        digest.update(url.encode("utf-8"))
        digest.update(b"\0")
        digest.update(sha256(body).digest())
        digest.update(b"\0")
        digest.update(self.extraction_signature.encode("utf-8"))
        return digest.hexdigest()

    def get(self, url: str, body: bytes) -> LoadedSource | None:
        entries = self.data.get("entries")
        if not isinstance(entries, dict):
            return None
        value = entries.get(self.key(url, body))
        if not isinstance(value, dict):
            return None
        try:
            return LoadedSource(**{**value, "cached": True})
        except (TypeError, ValueError):
            return None

    def get_url(self, url: str) -> LoadedSource | None:
        urls = self.data.get("urls")
        entries = self.data.get("entries")
        if not isinstance(urls, dict) or not isinstance(entries, dict):
            return None
        key = urls.get(url)
        value = entries.get(key) if isinstance(key, str) else None
        if not isinstance(value, dict):
            return None
        try:
            return LoadedSource(**{**value, "cached": True})
        except (TypeError, ValueError):
            return None

    def put(
        self,
        url: str,
        body: bytes,
        source: LoadedSource,
        *,
        aliases: tuple[str, ...] = (),
    ) -> None:
        entries = self.data.setdefault("entries", {})
        if not isinstance(entries, dict):
            entries = {}
            self.data["entries"] = entries
        value = asdict(source)
        value["cached"] = False
        key = self.key(url, body)
        entries[key] = value
        urls = self.data.setdefault("urls", {})
        if not isinstance(urls, dict):
            urls = {}
            self.data["urls"] = urls
        for alias in (url, *aliases):
            urls[alias] = key

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(self.data, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary.replace(self.path)


class SourceLoader:
    def __init__(
        self,
        vault_root: Path,
        config: AppConfig | None = None,
        *,
        fetcher: Fetcher | Callable[[str], object] | None = None,
        extraction_signature: str = EXTRACTION_SIGNATURE,
    ):
        self.root = vault_root.resolve()
        self.config = config or AppConfig.load(self.root)
        self.vault = Vault(self.root, self.config)
        self.fetcher = fetcher or _fetch
        self.cache = SourceCache(self.root, extraction_signature)

    def load(
        self,
        source: str | Path,
        *,
        cache_write: bool = True,
        refresh: bool = False,
    ) -> LoadedSource:
        value = str(source)
        if _is_http_url(value):
            return self.load_url(value, cache_write=cache_write, refresh=refresh)
        return self.load_vault_note(source)

    def load_vault_note(self, target: str | Path) -> LoadedSource:
        path = self.vault.resolve_note_target(target, must_exist=True)
        note = self.vault.read_note(path)
        return self._from_note(note)

    def load_url(
        self,
        url: str,
        *,
        cache_write: bool = True,
        refresh: bool = False,
    ) -> LoadedSource:
        if not _is_http_url(url):
            raise ValueError("source URL must use http or https")
        if self.config.source.cache and not refresh:
            cached = self.cache.get_url(url)
            if cached is not None:
                return self._limited(cached)
        response = _coerce_response(self.fetcher(url), url)
        cache_url = response.final_url or url
        if self.config.source.cache and not refresh:
            cached = self.cache.get(cache_url, response.body)
            if cached is not None:
                return self._limited(cached)

        if _is_pdf(response, cache_url):
            loaded = _extract_pdf(cache_url, response.body)
        else:
            loaded = _extract_html(cache_url, response.body)

        if self.config.source.cache and cache_write:
            self.cache.put(cache_url, response.body, loaded, aliases=(url,))
            self.cache.save()
        return self._limited(loaded)

    def _from_note(self, note: VaultNote) -> LoadedSource:
        return self._limited(
            LoadedSource(
                source=note.relpath,
                kind="markdown",
                title=note.title,
                text=note.text,
                relpath=note.relpath,
            )
        )

    def _limited(self, source: LoadedSource) -> LoadedSource:
        if len(source.text) <= self.config.source.max_chars:
            return source
        return LoadedSource(
            **{
                **asdict(source),
                "text": source.text[: self.config.source.max_chars],
            }
        )


def _fetch(url: str) -> FetchResponse:
    with httpx.Client(follow_redirects=True, timeout=30.0) as client:
        response = client.get(url)
        response.raise_for_status()
    return FetchResponse(
        body=response.content,
        content_type=response.headers.get("content-type", ""),
        final_url=str(response.url),
    )


def _coerce_response(response: object, requested_url: str) -> FetchResponse:
    if isinstance(response, FetchResponse):
        return response
    body = getattr(response, "content", None)
    if not isinstance(body, bytes):
        raise TypeError("fetcher must return FetchResponse or a response with bytes content")
    headers = getattr(response, "headers", {})
    content_type = headers.get("content-type", "") if hasattr(headers, "get") else ""
    final_url = str(getattr(response, "url", requested_url))
    return FetchResponse(body=body, content_type=content_type, final_url=final_url)


def _extract_html(url: str, body: bytes) -> LoadedSource:
    html = body.decode("utf-8", errors="replace")
    text = trafilatura.extract(
        html,
        url=url,
        include_comments=False,
        include_tables=True,
        output_format="txt",
    )
    if not text:
        raise ValueError(f"no readable HTML content found at {url}")
    metadata = trafilatura.extract_metadata(html, default_url=url)
    title = metadata.title if metadata and metadata.title else _url_title(url)
    return LoadedSource(source=url, kind="html", title=title, text=text, url=url)


def _extract_pdf(url: str, body: bytes) -> LoadedSource:
    try:
        reader = PdfReader(BytesIO(body))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
    except Exception as exc:
        raise ValueError(f"could not extract PDF at {url}") from exc
    text = "\n\n".join(page for page in pages if page)
    if not text:
        raise ValueError(f"no readable PDF text found at {url}")
    metadata = reader.metadata
    title = str(metadata.title).strip() if metadata and metadata.title else _url_title(url)
    return LoadedSource(source=url, kind="pdf", title=title, text=text, url=url)


def _is_http_url(value: str) -> bool:
    return urlparse(value).scheme.casefold() in {"http", "https"}


def _is_pdf(response: FetchResponse, url: str) -> bool:
    content_type = response.content_type.partition(";")[0].strip().casefold()
    return (
        content_type == "application/pdf"
        or urlparse(url).path.casefold().endswith(".pdf")
        or response.body.startswith(b"%PDF-")
    )


def _url_title(url: str) -> str:
    path = Path(urlparse(url).path)
    return path.stem or urlparse(url).netloc
