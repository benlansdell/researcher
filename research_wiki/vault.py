from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from .config import AppConfig
from .markdown import note_title


@dataclass
class VaultNote:
    path: Path
    relpath: str
    text: str
    title: str


@dataclass(frozen=True)
class ChapterNotes:
    directory: Path
    relpath: str
    outline: VaultNote
    text: VaultNote


class Vault:
    def __init__(self, root: Path, config: AppConfig):
        self.root = root.resolve()
        self.config = config

    def read_note(self, path: Path) -> VaultNote:
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(self.root).as_posix()
        return VaultNote(path, rel, text, note_title(path, text))

    def source_notes(self) -> list[VaultNote]:
        notes: list[VaultNote] = []
        for dirname in self.config.processing.source_dirs:
            base = self.root / dirname
            if not base.exists():
                continue
            for path in base.rglob("*.md"):
                if self._ignored(path):
                    continue
                notes.append(self.read_note(path))
        return sorted(notes, key=lambda n: n.relpath)

    def research_notes(self) -> list[VaultNote]:
        base = self.root / self.config.processing.research_dir
        runs = (self.root / self.config.processing.research_runs_dir).resolve()
        if not base.exists():
            return []
        out = []
        for path in base.rglob("*.md"):
            try:
                path.resolve().relative_to(runs)
                continue
            except ValueError:
                pass
            out.append(self.read_note(path))
        return out

    def resolve_note_target(
        self,
        target: str | Path,
        *,
        must_exist: bool = False,
    ) -> Path:
        """Resolve a Markdown target while preventing writes outside the vault."""
        target_path = Path(target)
        if target_path.is_absolute():
            raise ValueError("vault note target must be relative")
        if target_path.suffix.lower() != ".md":
            target_path = target_path.with_suffix(".md")
        candidate = (self.root / target_path).resolve(strict=False)
        try:
            candidate.relative_to(self.root)
        except ValueError as exc:
            raise ValueError("vault note target escapes the vault") from exc
        if must_exist and not candidate.is_file():
            raise FileNotFoundError(target)
        return candidate

    def resolve_chapter_ref(self, reference: str | Path) -> ChapterNotes:
        """Resolve a chapter by path, numeric prefix, slug, or note title."""
        draft_root = (self.root / self.config.writing.draft_dir).resolve()
        if not draft_root.is_dir():
            raise FileNotFoundError(self.config.writing.draft_dir)

        ref = str(reference).strip().replace("\\", "/").strip("/")
        if not ref:
            raise ValueError("chapter reference cannot be empty")

        exact = self._exact_chapter_directory(ref, draft_root)
        if exact is not None:
            return self._chapter_notes(exact, draft_root)

        chapters = [
            path
            for path in draft_root.iterdir()
            if path.is_dir() and self._is_safe_path(path)
        ]
        folded = ref.casefold()
        normalized = _chapter_slug(ref)
        matches: list[Path] = []
        for chapter in chapters:
            numeric = _chapter_number(chapter.name)
            slug = _chapter_slug(chapter.name)
            titles = self._chapter_titles(chapter)
            if (
                (ref.isdigit() and numeric == int(ref))
                or normalized == slug
                or folded in titles
            ):
                matches.append(chapter)

        matches = sorted(set(matches), key=lambda path: path.name.casefold())
        if not matches:
            raise FileNotFoundError(reference)
        if len(matches) > 1:
            names = ", ".join(path.name for path in matches)
            raise ValueError(f"ambiguous chapter reference {reference!r}: {names}")
        return self._chapter_notes(matches[0], draft_root)

    def chapter_notes(self, reference: str | Path) -> ChapterNotes:
        return self.resolve_chapter_ref(reference)

    def brainstorm_notes(self) -> list[VaultNote]:
        return self._notes_in(self.config.writing.brainstorming_dirs)

    def draft_notes(self) -> list[VaultNote]:
        return self._notes_in([self.config.writing.draft_dir])

    def _notes_in(self, directories: list[str]) -> list[VaultNote]:
        notes: list[VaultNote] = []
        seen: set[Path] = set()
        for dirname in directories:
            try:
                base = self.resolve_note_target(Path(dirname) / "_placeholder.md").parent
            except ValueError:
                continue
            if not base.is_dir():
                continue
            for path in base.rglob("*.md"):
                resolved = path.resolve()
                if (
                    resolved in seen
                    or not resolved.is_file()
                    or not self._is_safe_path(resolved)
                    or self._ignored(path)
                ):
                    continue
                seen.add(resolved)
                notes.append(self.read_note(path))
        return sorted(notes, key=lambda note: note.relpath.casefold())

    def _exact_chapter_directory(self, ref: str, draft_root: Path) -> Path | None:
        relative = Path(ref)
        candidates = [self.root / relative, draft_root / relative]
        for candidate in candidates:
            resolved = candidate.resolve(strict=False)
            if resolved.name in {"outline.md", "text.md"}:
                resolved = resolved.parent
            try:
                resolved.relative_to(draft_root)
            except ValueError:
                continue
            if resolved.is_dir():
                return resolved
        return None

    def _chapter_notes(self, directory: Path, draft_root: Path) -> ChapterNotes:
        outline_path = directory / "outline.md"
        text_path = directory / "text.md"
        missing = [path.name for path in (outline_path, text_path) if not path.is_file()]
        if missing:
            raise FileNotFoundError(
                f"chapter {directory.name!r} is missing {', '.join(missing)}"
            )
        return ChapterNotes(
            directory=directory,
            relpath=directory.relative_to(draft_root).as_posix(),
            outline=self.read_note(outline_path),
            text=self.read_note(text_path),
        )

    def _chapter_titles(self, directory: Path) -> set[str]:
        titles: set[str] = set()
        for filename in ("outline.md", "text.md"):
            path = directory / filename
            if path.is_file():
                titles.add(note_title(path, path.read_text(encoding="utf-8")).casefold())
        return titles

    def _is_safe_path(self, path: Path) -> bool:
        try:
            path.resolve().relative_to(self.root)
            return True
        except ValueError:
            return False

    def _ignored(self, path: Path) -> bool:
        rel_parts = path.relative_to(self.root).parts
        return any(part in self.config.processing.ignore_dirs for part in rel_parts)


def _chapter_number(name: str) -> int | None:
    match = re.match(r"^(\d+)(?:[-_\s]|$)", name)
    return int(match.group(1)) if match else None


def _chapter_slug(value: str) -> str:
    value = re.sub(r"^\d+[-_\s]*", "", value.strip().casefold())
    return re.sub(r"[^a-z0-9]+", "-", value).strip("-")
