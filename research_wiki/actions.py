from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

from .config import AppConfig
from .env import load_env
from .llm import OpenAILLM
from .markdown import (
    CHAPTER_RECOMMENDATIONS_END,
    CHAPTER_RECOMMENDATIONS_START,
    SUGGESTIONS_END,
    SUGGESTIONS_START,
    add_reference,
    add_research_link,
    existing_wikilinks,
    merge_source_suggestion,
    obsidian_link,
    replace_region,
    safe_filename,
    set_chapter_recommendations,
    topic_template,
)
from .models import (
    Change,
    ChapterGap,
    ChapterRecommendation,
    SourceCitation,
    SourceDigest,
    TopicContribution,
)
from .retrieval import lexical_candidates
from .sources import LoadedSource, SourceLoader
from .state import StateStore
from .vault import ChapterNotes, Vault, VaultNote


@dataclass
class ActionResult:
    changes: list[Change]
    research_runs: list[str]
    suggestions: int
    cached_source: bool = False
    # Short prose account of what the run found, for reports outside the vault.
    summary: str = ""


class ResearchActions:
    def __init__(
        self,
        vault_root: Path,
        config: AppConfig | None = None,
        *,
        llm=None,
        source_loader: SourceLoader | None = None,
    ):
        load_env(vault_root)
        self.config = config or AppConfig.load(vault_root)
        self.vault = Vault(vault_root, self.config)
        self.state = StateStore(vault_root)
        self.llm = llm or OpenAILLM(self.config)
        self.source_loader = source_loader or SourceLoader(vault_root, self.config)
        self.cache = _ActionCache(vault_root)

    def research(
        self,
        target: str,
        *,
        focus: str | None = None,
        dry_run: bool = False,
    ) -> ActionResult:
        focus = _clean_focus(focus)
        source = self.source_loader.load(target, cache_write=not dry_run)
        research_notes = self.vault.research_notes()
        candidates = lexical_candidates(
            source.text,
            research_notes,
            self.config.processing.max_existing_candidates,
        )
        writing_context = self._writing_context(source.text, focus)
        # A focus changes what the digest says, so it is part of the cache key.
        # Without one the key is what it always was, and earlier digests still hit.
        digest_signature = _stable_id(
            self.config.model.reason,
            source.source,
            source.text,
            *([focus] if focus else []),
        )
        digest = self.cache.get_digest(digest_signature)
        if digest is None:
            digest = self.llm.digest_source(
                source.source,
                source.text,
                candidates,
                writing_context,
                focus=focus,
            )
            if not dry_run:
                self.cache.put_digest(digest_signature, digest)
                self.cache.save()

        stager = _Stager(self.vault, self.state)
        run_rel, run_content = self._render_source_digest(source, digest, focus)
        stager.set(run_rel, run_content)
        self._ingest_contributions(
            stager,
            digest.topic_contributions,
            run_rel,
            source_relpath=source.relpath,
        )

        writing_notes = {
            note.relpath: note
            for note in [*self.vault.brainstorm_notes(), *self.vault.draft_notes()]
        }
        suggestion_count = 0
        suggested: list[tuple[str, str]] = []
        for suggestion in digest.writing_suggestions:
            note = writing_notes.get(suggestion.destination)
            if note is None:
                continue
            current = stager.get(note.relpath, note.text)
            suggestion_id = _stable_id(
                source.source,
                note.relpath,
                suggestion.heading,
                suggestion.proposed_addition,
            )
            updated = merge_source_suggestion(
                current,
                suggestion_id,
                suggestion.heading,
                suggestion.proposed_addition,
                suggestion.rationale,
                obsidian_link(run_rel),
            )
            if updated != current:
                stager.set(note.relpath, updated)
                suggestion_count += 1
                suggested.append((note.relpath, suggestion.heading))

        changes = stager.finish(dry_run=dry_run)
        return ActionResult(
            changes=changes,
            research_runs=[run_rel],
            suggestions=suggestion_count,
            cached_source=source.cached,
            summary=_summarize_digest(source, digest, run_rel, suggested),
        )

    def dig_into(
        self,
        chapter_ref: str,
        *,
        count: int = 3,
        focus: str | None = None,
        dry_run: bool = False,
    ) -> ActionResult:
        if count < 1:
            raise ValueError("count must be at least 1")
        focus = _clean_focus(focus)
        chapter = self.vault.resolve_chapter_ref(chapter_ref)
        context = self._chapter_research_context(chapter)
        analysis = self.llm.identify_chapter_gaps(
            chapter.outline.title,
            chapter.outline.text,
            chapter.text.text,
            context,
            count,
            focus=focus,
        )

        recommendations: list[tuple[ChapterGap, ChapterRecommendation, str]] = []
        stager = _Stager(self.vault, self.state)
        run_paths: list[str] = []
        for gap in analysis.gaps:
            result: ChapterRecommendation = self.llm.research_chapter_gap(
                chapter.outline.title,
                gap,
                context,
                focus=focus,
            )
            run_rel, run_content = self._render_chapter_research(
                chapter, gap, result, focus
            )
            stager.set(run_rel, run_content)
            run_paths.append(run_rel)
            recommendations.append((gap, result, run_rel))
            self._ingest_contributions(stager, result.topic_contributions, run_rel)

        recommendation_body = self._render_recommendations(recommendations, focus)
        updated_outline = set_chapter_recommendations(
            chapter.outline.text,
            recommendation_body,
        )
        stager.set(chapter.outline.relpath, updated_outline)
        changes = stager.finish(dry_run=dry_run)
        return ActionResult(
            changes=changes,
            research_runs=run_paths,
            suggestions=len(recommendations),
            summary=_summarize_recommendations(recommendations),
        )

    def _writing_context(
        self, source_text: str, focus: str | None = None
    ) -> list[dict[str, str]]:
        notes = [*self.vault.brainstorm_notes(), *self.vault.draft_notes()]
        clean_notes = [
            VaultNote(
                path=note.path,
                relpath=note.relpath,
                text=_writing_human_text(note.text),
                title=note.title,
            )
            for note in notes
        ]
        candidates = lexical_candidates(source_text, clean_notes, limit=12)
        if focus:
            # Notes the focus points at may not resemble the source itself, and a
            # suggestion can only go to a note the model has been shown.
            candidates += lexical_candidates(focus, clean_notes, limit=4)
        wanted = {candidate.path for candidate in candidates}
        selected = [note for note in clean_notes if note.relpath in wanted]
        if not selected:
            selected = clean_notes[:12]
        return [
            {
                "path": note.relpath,
                "title": note.title,
                "excerpt": note.text[:1600],
            }
            for note in selected
        ]

    def _chapter_research_context(self, chapter: ChapterNotes) -> str:
        links = existing_wikilinks(chapter.outline.text + "\n" + chapter.text.text)
        folded = {link.casefold().removesuffix(".md") for link in links}
        selected: list[VaultNote] = []
        for note in self.vault.research_notes():
            rel = note.relpath.removesuffix(".md").casefold()
            if rel in folded or note.title.casefold() in folded:
                selected.append(note)
        if not selected:
            combined = chapter.outline.text + "\n" + chapter.text.text
            candidate_paths = {
                candidate.path
                for candidate in lexical_candidates(
                    combined,
                    self.vault.research_notes(),
                    self.config.processing.max_existing_candidates,
                )
            }
            selected = [
                note for note in self.vault.research_notes()
                if note.relpath in candidate_paths
            ]
        return "\n\n".join(
            f"# {note.title}\n{note.text[:2500]}" for note in selected[:12]
        )

    def _ingest_contributions(
        self,
        stager: "_Stager",
        contributions: list[TopicContribution],
        research_run: str,
        *,
        source_relpath: str | None = None,
    ) -> None:
        topic_paths = {
            note.title.casefold(): note.relpath for note in self.vault.research_notes()
        }
        for contribution in _unique_contributions(contributions):
            rel = topic_paths.get(contribution.name.casefold())
            if rel is None:
                if not self.config.processing.create_topics:
                    continue
                rel = (
                    f"{self.config.processing.research_dir}/"
                    f"{safe_filename(contribution.name)}.md"
                )
                topic_paths[contribution.name.casefold()] = rel
                current = stager.get(rel, topic_template(contribution.name))
            else:
                current = stager.get(rel)
            excerpt = contribution.excerpt.strip() or contribution.contribution.strip()
            reference_source = source_relpath or research_run
            updated = add_reference(current, reference_source, excerpt)
            updated = add_research_link(updated, research_run)
            stager.set(rel, updated)

    def _render_source_digest(
        self,
        source: LoadedSource,
        digest: SourceDigest,
        focus: str | None = None,
    ) -> tuple[str, str]:
        day = date.today().isoformat()
        focus_section = f"## Focus for this run\n\n{focus}\n\n" if focus else ""
        title = digest.title.strip() or source.title
        rel = (
            f"{self.config.processing.research_runs_dir}/{day} - "
            f"Source - {safe_filename(title)}.md"
        )
        source_value = source.url or obsidian_link(source.relpath or source.source)
        findings = _bullets(digest.findings)
        topics = _bullets([item.name for item in digest.topic_contributions], wikilink=True)
        questions = _bullets(digest.open_questions)
        content = f"""---
type: source-digest
created: {day}
source: {json.dumps(source_value)}
---

# {title}

{focus_section}## Source

{source_value}

## Summary

{digest.summary.strip()}

## Findings

{findings}

## Topic connections

{topics}

## Open questions

{questions}
"""
        return rel, content

    def _render_chapter_research(
        self,
        chapter: ChapterNotes,
        gap: ChapterGap,
        result: ChapterRecommendation,
        focus: str | None = None,
    ) -> tuple[str, str]:
        day = date.today().isoformat()
        title = result.title.strip() or gap.question[:80]
        rel = (
            f"{self.config.processing.research_runs_dir}/{day} - "
            f"{safe_filename(chapter.relpath)} - {safe_filename(title)}.md"
        )
        sources = _render_sources(result.sources)
        topics = _bullets([item.name for item in result.topic_contributions], wikilink=True)
        focus_section = f"## Focus for this run\n\n{focus}\n\n" if focus else ""
        content = f"""---
type: chapter-research
created: {day}
trigger: {json.dumps(obsidian_link(chapter.outline.relpath))}
---

# {title}

{focus_section}## Research question

{gap.question}

## Recommended outline addition

{result.proposed_outline_addition.strip()}

## Why it belongs

{result.rationale.strip()}

## Findings

{_bullets(result.findings)}

## Topic connections

{topics}

## Sources

{sources}
"""
        return rel, content

    def _render_recommendations(
        self,
        recommendations: list[tuple[ChapterGap, ChapterRecommendation, str]],
        focus: str | None = None,
    ) -> str:
        sections = [f"**Focus for this run:** {focus}"] if focus else []
        for index, (gap, result, run_rel) in enumerate(recommendations, 1):
            sources = _render_sources(result.sources)
            sections.append(
                f"""### {index}. {result.title}

{result.proposed_outline_addition.strip()}

**Why add it:** {result.rationale.strip()}

**Gap searched:** {gap.question}

**Research note:** {obsidian_link(run_rel)}

**Sources:**

{sources}"""
            )
        return "\n\n".join(sections)


class _Stager:
    def __init__(self, vault: Vault, state: StateStore):
        self.vault = vault
        self.state = state
        self.contents: dict[str, str] = {}

    def get(self, relpath: str, fallback: str | None = None) -> str:
        if relpath in self.contents:
            return self.contents[relpath]
        path = self.vault.root / relpath
        if path.exists():
            return path.read_text(encoding="utf-8")
        if fallback is not None:
            return fallback
        raise FileNotFoundError(relpath)

    def set(self, relpath: str, content: str) -> None:
        self.contents[relpath] = content

    def finish(self, *, dry_run: bool) -> list[Change]:
        changes: list[Change] = []
        for relpath, content in self.contents.items():
            path = self.vault.root / relpath
            before = path.read_text(encoding="utf-8") if path.exists() else None
            if before == content:
                continue
            changes.append(
                Change(
                    path=relpath,
                    action="update" if path.exists() else "create",
                    content=content,
                )
            )
            if not dry_run:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
                self.state.mark(relpath, content)
        if not dry_run:
            self.state.save()
        return changes


class _ActionCache:
    VERSION = 1

    def __init__(self, vault_root: Path):
        self.path = vault_root / ".research-wiki" / "research-action-cache.json"
        self.data: dict[str, object] = {"version": self.VERSION, "source_digests": {}}
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if loaded.get("version") == self.VERSION:
                    self.data = loaded
            except (json.JSONDecodeError, OSError, TypeError):
                pass

    def get_digest(self, signature: str) -> SourceDigest | None:
        values = self.data.get("source_digests")
        value = values.get(signature) if isinstance(values, dict) else None
        if not isinstance(value, dict):
            return None
        try:
            return SourceDigest.model_validate(value)
        except ValueError:
            return None

    def put_digest(self, signature: str, digest: SourceDigest) -> None:
        values = self.data.setdefault("source_digests", {})
        if not isinstance(values, dict):
            values = {}
            self.data["source_digests"] = values
        values[signature] = digest.model_dump()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(self.data, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary.replace(self.path)


def _clean_focus(focus: str | None) -> str | None:
    """The author's steer for one run, on one line; None when there is none."""
    return " ".join((focus or "").split()) or None


def _stable_id(*parts: str) -> str:
    return sha256("\0".join(parts).encode("utf-8")).hexdigest()[:16]


def _bullets(items: list[str], *, wikilink: bool = False) -> str:
    values = []
    for item in _unique_strings(items):
        value = f"[[{item}]]" if wikilink else item
        values.append(f"- {value}")
    return "\n".join(values) or "- None."


def _render_sources(sources: list[SourceCitation]) -> str:
    if not sources:
        return "1. No external sources returned."
    lines = []
    for index, source in enumerate(sources, 1):
        label = source.title.strip() or source.url
        details = ", ".join(
            part for part in (source.authors.strip(), source.year.strip()) if part
        )
        suffix = f" — {source.relevance.strip()}" if source.relevance.strip() else ""
        prefix = f"{details}. " if details else ""
        lines.append(f"{index}. {prefix}[{label}]({source.url}){suffix}")
    return "\n".join(lines)


def _summarize_recommendations(
    recommendations: list[tuple[ChapterGap, ChapterRecommendation, str]],
) -> str:
    """One short block per suggestion: what was asked, why the answer matters, where it is."""
    blocks = []
    for index, (gap, result, run_rel) in enumerate(recommendations, 1):
        count = len(result.sources)
        sources = f"{count} source{'' if count == 1 else 's'}"
        blocks.append(
            f"**{index}. {result.title.strip()}**\n\n"
            f"Question searched: {gap.question.strip()}\n\n"
            f"{result.rationale.strip()}\n\n"
            f"{sources}. Full note: {run_rel}"
        )
    return "\n\n".join(blocks)


def _summarize_digest(
    source: LoadedSource,
    digest: SourceDigest,
    run_rel: str,
    suggested: list[tuple[str, str]],
) -> str:
    """The source's summary and findings, plus which writing notes gained a suggestion."""
    title = digest.title.strip() or source.title
    parts = [f"**{title}**", digest.summary.strip()]
    findings = _unique_strings(digest.findings)
    if findings:
        parts.append("Findings:\n\n" + "\n".join(f"- {item}" for item in findings))
    if suggested:
        parts.append(
            "Suggestions added to:\n\n"
            + "\n".join(f"- {relpath}: {heading.strip()}" for relpath, heading in suggested)
        )
    parts.append(f"Full note: {run_rel}")
    return "\n\n".join(part for part in parts if part)


def _unique_strings(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        value = item.strip()
        key = value.casefold()
        if value and key not in seen:
            seen.add(key)
            result.append(value)
    return result


def _unique_contributions(
    items: list[TopicContribution],
) -> list[TopicContribution]:
    seen: set[str] = set()
    result: list[TopicContribution] = []
    for item in items:
        key = item.name.strip().casefold()
        if key and key not in seen:
            seen.add(key)
            result.append(item)
    return result


def _writing_human_text(text: str) -> str:
    text = replace_region(text, SUGGESTIONS_START, SUGGESTIONS_END, None)
    return replace_region(
        text,
        CHAPTER_RECOMMENDATIONS_START,
        CHAPTER_RECOMMENDATIONS_END,
        None,
    )
