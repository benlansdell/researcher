from pathlib import Path

from research_wiki.config import AppConfig
from research_wiki.models import (
    SeedAnalysis,
    SeedTopicContribution,
    SeedTopicSynthesis,
)
from research_wiki.processor import Processor
from research_wiki.seed import SeedProcessor, SeedProgress, chunk_text
from research_wiki.state import StateStore


class FakeSeedLLM:
    def __init__(self):
        self.analysis_calls: list[tuple[str, list[str]]] = []
        self.synthesis_calls: list[str] = []

    def analyze_seed_chunk(self, source_path, text, topic_names):
        self.analysis_calls.append((source_path, topic_names))
        topics = []
        if "alpha" in text:
            topics.append(
                SeedTopicContribution(
                    name="Topic A",
                    summary="Alpha supports topic A.",
                    excerpt="alpha evidence",
                    related_topics=["Topic B"],
                )
            )
        if "beta" in text:
            topics.append(
                SeedTopicContribution(
                    name="Topic B",
                    summary="Beta supports topic B.",
                    excerpt="beta evidence",
                    related_topics=["Topic A"],
                )
            )
        return SeedAnalysis(topics=topics)

    def synthesize_seed_topic(self, topic_name, evidence, topic_names):
        self.synthesis_calls.append(topic_name)
        related = ["Topic B"] if topic_name == "Topic A" else ["Topic A"]
        return SeedTopicSynthesis(
            summary=f"Generated summary for {topic_name}.",
            related_topics=related,
        )


def test_chunk_text_preserves_all_content():
    text = "first\n" + ("x" * 25) + "\nlast"
    chunks = chunk_text(text, 10)
    assert "".join(chunks) == text
    assert all(len(chunk) <= 10 for chunk in chunks)


def test_seed_builds_linked_wiki_without_editing_sources(tmp_path: Path):
    (tmp_path / "Notes").mkdir()
    (tmp_path / "Other" / "Nested").mkdir(parents=True)
    (tmp_path / "Templates").mkdir()
    (tmp_path / ".obsidian").mkdir()
    (tmp_path / "Research").mkdir()

    alpha = tmp_path / "Notes" / "alpha.md"
    beta = tmp_path / "Other" / "Nested" / "beta.md"
    alpha.write_text("# Alpha\n\nalpha\n" + ("x" * 1_100))
    beta.write_text("# Beta\n\nbeta")
    (tmp_path / "root.md").write_text("# Private\n\n#noresearchwiki alpha")
    (tmp_path / "Templates" / "ignored.md").write_text("alpha")
    (tmp_path / ".obsidian" / "ignored.md").write_text("alpha")
    existing = tmp_path / "Research" / "Topic A.md"
    existing.write_text(
        "# Topic A\n\n## Summary\n\nHuman summary.\n\n"
        "## My observations\n\nHuman notes.\n\n## Related\n\nHuman relation.\n"
    )
    original_alpha = alpha.read_text()
    original_beta = beta.read_text()

    config = AppConfig()
    config.seed.chunk_chars = 1_000
    llm = FakeSeedLLM()
    first = SeedProcessor(tmp_path, config, llm=llm).process()

    assert first.sources == 3
    assert first.topics == 2
    assert len(llm.analysis_calls) == 4
    assert alpha.read_text() == original_alpha
    assert beta.read_text() == original_beta

    topic_a = existing.read_text()
    topic_b = (tmp_path / "Research" / "Topic B.md").read_text()
    assert "Human summary." in topic_a
    assert "Human notes." in topic_a
    assert "Human relation." in topic_a
    assert "Generated summary for Topic A." in topic_a
    assert "[[Notes/alpha]]" in topic_a
    assert "[[Research/Topic B]]" in topic_a
    assert "[[Other/Nested/beta]]" in topic_b
    assert "[[Research/Topic A]]" in topic_b
    assert not (tmp_path / "Research" / "ignored.md").exists()

    state = StateStore(tmp_path)
    assert not state.is_changed("Notes/alpha.md", original_alpha)
    assert not state.is_changed("Other/Nested/beta.md", original_beta)
    assert not state.is_changed("root.md", (tmp_path / "root.md").read_text())
    assert Processor(tmp_path, config, llm=llm).process().changes == []

    analysis_call_count = len(llm.analysis_calls)
    second = SeedProcessor(tmp_path, config, llm=llm).process()
    assert second.changes == []
    assert len(llm.analysis_calls) == analysis_call_count
    assert set(second.cached) == {"Notes/alpha.md", "Other/Nested/beta.md"}
    assert topic_a == existing.read_text()
    assert topic_b == (tmp_path / "Research" / "Topic B.md").read_text()


class RecordingProgress(SeedProgress):
    def __init__(self):
        self.extraction_total = None
        self.synthesis_total = None
        self.notes: list[tuple[str, bool]] = []
        self.topics: list[str] = []

    def extraction_started(self, total):
        self.extraction_total = total

    def note_finished(self, relpath, *, cached):
        self.notes.append((relpath, cached))

    def synthesis_started(self, total):
        self.synthesis_total = total

    def topic_finished(self, name):
        self.topics.append(name)


def test_seed_reports_progress(tmp_path: Path):
    (tmp_path / "alpha.md").write_text("alpha")
    (tmp_path / "beta.md").write_text("beta")
    (tmp_path / "skipped.md").write_text("#noresearchwiki alpha")

    config = AppConfig()
    llm = FakeSeedLLM()
    progress = RecordingProgress()
    SeedProcessor(tmp_path, config, llm=llm, progress=progress).process()

    assert progress.extraction_total == 2
    assert progress.notes == [("alpha.md", False), ("beta.md", False)]
    assert progress.synthesis_total == 2
    assert progress.topics == ["Topic A", "Topic B"]

    resumed = RecordingProgress()
    SeedProcessor(tmp_path, config, llm=llm, progress=resumed).process()
    assert resumed.notes == [("alpha.md", True), ("beta.md", True)]


def test_seed_dry_run_writes_no_files(tmp_path: Path):
    (tmp_path / "note.md").write_text("alpha")
    result = SeedProcessor(tmp_path, AppConfig(), llm=FakeSeedLLM()).process(
        dry_run=True
    )
    assert result.changes
    assert not (tmp_path / "Research").exists()
    assert not (tmp_path / ".research-wiki").exists()
