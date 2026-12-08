from pathlib import Path

import pytest

from research_wiki.config import AppConfig
from research_wiki.vault import Vault


def test_resolve_note_target_stays_inside_vault(tmp_path: Path):
    vault = Vault(tmp_path, AppConfig())

    assert vault.resolve_note_target("Notes/new-note") == (
        tmp_path / "Notes" / "new-note.md"
    )
    with pytest.raises(ValueError, match="escapes"):
        vault.resolve_note_target("../outside.md")
    with pytest.raises(ValueError, match="relative"):
        vault.resolve_note_target(tmp_path / "absolute.md")


def test_resolve_chapter_by_path_number_slug_and_title(tmp_path: Path):
    chapter = tmp_path / "draft" / "00-introduction-the-question"
    chapter.mkdir(parents=True)
    (chapter / "outline.md").write_text("# The Question and the Circle\n")
    (chapter / "text.md").write_text("# Introduction\n\nDraft.")
    vault = Vault(tmp_path, AppConfig())

    references = [
        "draft/00-introduction-the-question",
        "00-introduction-the-question/outline.md",
        "0",
        "introduction-the-question",
        "The Question and the Circle",
    ]
    for reference in references:
        resolved = vault.resolve_chapter_ref(reference)
        assert resolved.relpath == "00-introduction-the-question"
        assert resolved.outline.relpath.endswith("/outline.md")
        assert resolved.text.relpath.endswith("/text.md")


def test_chapter_reference_must_be_unique_and_paired(tmp_path: Path):
    for name in ("01-shared", "02-shared"):
        directory = tmp_path / "draft" / name
        directory.mkdir(parents=True)
        (directory / "outline.md").write_text("# Shared title")
        (directory / "text.md").write_text("# Text")
    incomplete = tmp_path / "draft" / "03-incomplete"
    incomplete.mkdir()
    (incomplete / "outline.md").write_text("# Incomplete")
    vault = Vault(tmp_path, AppConfig())

    with pytest.raises(ValueError, match="ambiguous"):
        vault.resolve_chapter_ref("shared")
    with pytest.raises(FileNotFoundError, match="text.md"):
        vault.resolve_chapter_ref("3")


def test_enumerates_configured_brainstorm_and_draft_notes(tmp_path: Path):
    paths = [
        "argument-brainstorming/one.md",
        "Brainstorming/Journal/two.md",
        "draft/00-first/outline.md",
        "draft/00-first/text.md",
        "Notes/unrelated.md",
    ]
    for relpath in paths:
        path = tmp_path / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {path.stem}")

    vault = Vault(tmp_path, AppConfig())

    assert [note.relpath for note in vault.brainstorm_notes()] == [
        "argument-brainstorming/one.md",
        "Brainstorming/Journal/two.md",
    ]
    assert [note.relpath for note in vault.draft_notes()] == [
        "draft/00-first/outline.md",
        "draft/00-first/text.md",
    ]
