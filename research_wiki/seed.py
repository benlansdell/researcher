from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

from .config import AppConfig
from .env import load_env
from .llm import OpenAILLM
from .markdown import (
    add_reference,
    human_text,
    obsidian_link,
    safe_filename,
    set_seed_related,
    set_seed_summary,
    tags,
    topic_template,
)
from .models import Change, SeedAnalysis, SeedEvidence
from .state import StateStore, sha256_text
from .vault import Vault, VaultNote


SEED_CACHE_FILE = "seed-cache.json"
SEED_CACHE_VERSION = 1


@dataclass
class SeedResult:
    changes: list[Change]
    cached: list[str]
    sources: int
    topics: int


class SeedProgress:
    """No-op progress sink. The CLI supplies a console-backed implementation."""

    def extraction_started(self, total: int) -> None:
        pass

    def note_finished(self, relpath: str, *, cached: bool) -> None:
        pass

    def synthesis_started(self, total: int) -> None:
        pass

    def topic_finished(self, name: str) -> None:
        pass


class SeedCache:
    def __init__(self, vault: Path):
        self.path = vault / ".research-wiki" / SEED_CACHE_FILE
        self.data: dict[str, Any] = {"version": SEED_CACHE_VERSION, "files": {}}
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if loaded.get("version") == SEED_CACHE_VERSION:
                    self.data = loaded
            except (json.JSONDecodeError, OSError):
                pass

    def get(self, relpath: str, signature: str) -> list[SeedAnalysis] | None:
        item = self.data.get("files", {}).get(relpath)
        if not item or item.get("signature") != signature:
            return None
        try:
            return [SeedAnalysis.model_validate(value) for value in item["analyses"]]
        except (KeyError, TypeError, ValueError):
            return None

    def put(self, relpath: str, signature: str, analyses: list[SeedAnalysis]) -> None:
        self.data.setdefault("files", {})[relpath] = {
            "signature": signature,
            "analyses": [analysis.model_dump() for analysis in analyses],
        }

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(self.data, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary.replace(self.path)


def chunk_text(text: str, limit: int) -> list[str]:
    """Split text without dropping content, preferring line boundaries."""
    if not text:
        return [""]
    chunks: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if current and len(current) + len(line) > limit:
            chunks.append(current)
            current = ""
        current += line
    if current:
        chunks.append(current)
    return chunks


class SeedProcessor:
    def __init__(
        self,
        vault_root: Path,
        config: AppConfig | None = None,
        llm=None,
        progress: SeedProgress | None = None,
    ):
        load_env(vault_root)
        self.root = vault_root.resolve()
        self.config = config or AppConfig.load(self.root)
        self.vault = Vault(self.root, self.config)
        self.llm = llm or OpenAILLM(self.config)
        self.cache = SeedCache(self.root)
        self.progress = progress or SeedProgress()

    def source_notes(self) -> list[VaultNote]:
        research_root = (self.root / self.config.processing.research_dir).resolve()
        notes: list[VaultNote] = []
        for path in self.root.rglob("*.md"):
            resolved = path.resolve()
            if _is_within(resolved, research_root):
                continue
            rel_parts = path.relative_to(self.root).parts
            if any(part in self.config.processing.ignore_dirs for part in rel_parts):
                continue
            notes.append(self.vault.read_note(path))
        return sorted(notes, key=lambda note: note.relpath)

    def process(self, *, dry_run: bool = False) -> SeedResult:
        source_notes = self.source_notes()
        analyzable = [
            note
            for note in source_notes
            if self.config.processing.opt_out_tag.casefold() not in tags(note.text)
        ]
        existing_notes = self.vault.research_notes()
        topic_names: dict[str, str] = {
            note.title.casefold(): note.title for note in existing_notes
        }
        topic_paths: dict[str, str] = {
            note.title.casefold(): note.relpath for note in existing_notes
        }
        evidence: dict[str, list[SeedEvidence]] = defaultdict(list)
        cached: list[str] = []

        self.progress.extraction_started(len(analyzable))
        for note in analyzable:
            signature = self._signature(note.text)
            analyses = self.cache.get(note.relpath, signature) if self.config.seed.cache else None
            from_cache = analyses is not None
            if from_cache:
                cached.append(note.relpath)
            else:
                analyses = []
                for chunk in chunk_text(human_text(note.text), self.config.seed.chunk_chars):
                    analysis = self.llm.analyze_seed_chunk(
                        note.relpath,
                        chunk,
                        sorted(topic_names.values(), key=str.casefold),
                    )
                    analyses.append(analysis)
                    for contribution in analysis.topics:
                        proposed = contribution.name.strip()
                        if proposed:
                            topic_names.setdefault(proposed.casefold(), proposed)
                if self.config.seed.cache and not dry_run:
                    self.cache.put(note.relpath, signature, analyses)
                    self.cache.save()

            for analysis in analyses:
                for contribution in analysis.topics:
                    proposed = contribution.name.strip()
                    if not proposed:
                        continue
                    key = proposed.casefold()
                    canonical = topic_names.setdefault(key, proposed)
                    evidence[canonical.casefold()].append(
                        SeedEvidence(
                            source_path=note.relpath,
                            summary=contribution.summary.strip(),
                            excerpt=contribution.excerpt.strip(),
                            related_topics=contribution.related_topics,
                        )
                    )

            self.progress.note_finished(note.relpath, cached=from_cache)

        changes: list[Change] = []
        all_topic_names = sorted(topic_names.values(), key=str.casefold)
        reserved_paths = {path.casefold() for path in topic_paths.values()}
        for key in sorted(evidence, key=lambda item: topic_names[item].casefold()):
            if key not in topic_paths:
                topic_paths[key] = _unique_topic_path(
                    self.config.processing.research_dir,
                    topic_names[key],
                    reserved_paths,
                )
        self.progress.synthesis_started(len(evidence))
        for key in sorted(evidence, key=lambda item: topic_names[item].casefold()):
            name = topic_names[key]
            synthesis = self.llm.synthesize_seed_topic(
                name,
                evidence[key],
                all_topic_names,
            )
            relpath = topic_paths[key]
            path = self.root / relpath
            current = (
                path.read_text(encoding="utf-8") if path.exists() else topic_template(name)
            )
            updated = set_seed_summary(current, synthesis.summary)
            for source_path, excerpt in _source_excerpts(evidence[key]).items():
                updated = add_reference(updated, source_path, excerpt)
            related_links = self._related_links(name, synthesis.related_topics, topic_names, topic_paths)
            updated = set_seed_related(updated, related_links)
            if updated != current:
                changes.append(
                    Change(
                        path=relpath,
                        action="update" if path.exists() else "create",
                        content=updated,
                    )
                )
            self.progress.topic_finished(name)

        if not dry_run:
            for change in changes:
                path = self.root / change.path
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(change.content, encoding="utf-8")
            state = StateStore(self.root)
            for note in source_notes:
                state.mark(note.relpath, note.text)
            state.save()

        return SeedResult(
            changes=changes,
            cached=cached,
            sources=len(source_notes),
            topics=len(evidence),
        )

    def _signature(self, text: str) -> str:
        value = (
            f"{self.config.model.reason}\0{self.config.seed.chunk_chars}\0"
            f"{sha256_text(text)}"
        )
        return sha256_text(value)

    def _related_links(
        self,
        current_name: str,
        related_names: list[str],
        topic_names: dict[str, str],
        topic_paths: dict[str, str],
    ) -> list[str]:
        links: list[str] = []
        seen: set[str] = set()
        for related in related_names:
            key = related.strip().casefold()
            if not key or key == current_name.casefold() or key not in topic_names:
                continue
            relpath = topic_paths[key]
            link = obsidian_link(relpath)
            if link not in seen:
                seen.add(link)
                links.append(link)
        return links


def _is_within(path: Path, directory: Path) -> bool:
    try:
        path.relative_to(directory)
        return True
    except ValueError:
        return False


def _unique_topic_path(research_dir: str, name: str, reserved: set[str]) -> str:
    filename = safe_filename(name)
    candidate = f"{research_dir}/{filename}.md"
    suffix = 2
    while candidate.casefold() in reserved:
        candidate = f"{research_dir}/{filename} ({suffix}).md"
        suffix += 1
    reserved.add(candidate.casefold())
    return candidate


def _source_excerpts(items: list[SeedEvidence]) -> dict[str, str]:
    grouped: dict[str, list[str]] = {}
    for item in items:
        excerpts = grouped.setdefault(item.source_path, [])
        excerpt = item.excerpt.strip() or item.summary.strip()
        if excerpt and excerpt not in excerpts:
            excerpts.append(excerpt)
    return {
        source: " … ".join(excerpts)
        for source, excerpts in sorted(grouped.items())
        if excerpts
    }
