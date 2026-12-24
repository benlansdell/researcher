from pathlib import Path

from research_wiki.actions import ResearchActions
from research_wiki.models import (
    ChapterGap,
    ChapterGapAnalysis,
    ChapterRecommendation,
    SourceCitation,
    SourceDigest,
    TopicContribution,
    WritingSuggestion,
)
from research_wiki.sources import LoadedSource


class FakeSourceLoader:
    def __init__(self, source: LoadedSource):
        self.source = source
        self.calls: list[tuple[str, bool]] = []

    def load(self, target: str, *, cache_write: bool = True) -> LoadedSource:
        self.calls.append((target, cache_write))
        return self.source


class FakeActionLLM:
    def __init__(self):
        self.gap_count = 0
        self.digest_calls = 0
        self.focus_seen: list[str | None] = []

    def digest_source(
        self, source_name, source_text, candidates, writing_context, focus=None
    ):
        self.digest_calls += 1
        self.focus_seen.append(focus)
        self.writing_paths_seen = [note["path"] for note in writing_context]
        return SourceDigest(
            title="A useful source",
            summary="A compact source summary.",
            findings=["A supported finding."],
            topic_contributions=[
                TopicContribution(
                    name="Existing Topic",
                    contribution="A new contribution.",
                    excerpt="A faithful excerpt.",
                ),
                TopicContribution(
                    name="New Topic",
                    contribution="A durable new topic.",
                ),
            ],
            writing_suggestions=[
                WritingSuggestion(
                    destination="argument-brainstorming/idea.md",
                    heading="Possible addition",
                    proposed_addition="Add the source's distinction.",
                    rationale="It sharpens the argument.",
                ),
                WritingSuggestion(
                    destination="../outside.md",
                    heading="Unsafe",
                    proposed_addition="Never write this.",
                    rationale="Invalid destination.",
                ),
            ],
        )

    def identify_chapter_gaps(
        self, chapter_title, outline_text, draft_text, research_context, count, focus=None
    ):
        self.gap_count = count
        self.focus_seen.append(focus)
        return ChapterGapAnalysis(
            gaps=[
                ChapterGap(
                    question=f"Missing question {index}?",
                    why_it_matters="It tests the chapter.",
                    search_terms=[f"term {index}"],
                    related_topics=["Existing Topic"],
                )
                for index in range(1, count + 1)
            ]
        )

    def research_chapter_gap(self, chapter_title, gap, vault_context, focus=None):
        self.focus_seen.append(focus)
        number = gap.question.split()[-1].rstrip("?")
        return ChapterRecommendation(
            title=f"Recommendation {number}",
            proposed_outline_addition=f"Add evidence {number}.",
            rationale="The chapter currently misses it.",
            findings=[f"Finding {number}."],
            topic_contributions=[
                TopicContribution(
                    name="Existing Topic",
                    contribution=f"Contribution {number}.",
                )
            ],
            sources=[
                SourceCitation(
                    title=f"Primary source {number}",
                    url=f"https://example.test/{number}",
                    relevance="Direct evidence.",
                )
            ],
        )


def _book_vault(root: Path) -> None:
    (root / "Research").mkdir()
    (root / "Research" / "Existing Topic.md").write_text(
        "# Existing Topic\n\n## My observations\n\n"
        "<!-- research-wiki:references:start -->\n"
        "<!-- research-wiki:references:end -->\n\n"
        "## Research\n\n"
        "<!-- research-wiki:research:start -->\n"
        "<!-- research-wiki:research:end -->\n"
    )
    brainstorm = root / "argument-brainstorming" / "idea.md"
    brainstorm.parent.mkdir()
    brainstorm.write_text("# Idea\n\nAuthored prose stays.")
    chapter = root / "draft" / "05-travel"
    chapter.mkdir(parents=True)
    (chapter / "outline.md").write_text(
        "# What travels\n\nAuthored outline.\n\n"
        "- [[Research/Existing Topic]]\n"
    )
    (chapter / "text.md").write_text("# What travels\n\nAuthored draft.")


def test_research_ingests_topics_and_managed_writing_suggestions(tmp_path: Path):
    _book_vault(tmp_path)
    loader = FakeSourceLoader(
        LoadedSource(
            source="Notes/input.md",
            kind="markdown",
            title="Input",
            text="# Input\n\nSource body.",
            relpath="Notes/input.md",
        )
    )
    llm = FakeActionLLM()
    actions = ResearchActions(
        tmp_path,
        llm=llm,
        source_loader=loader,
    )

    first = actions.research("Notes/input.md")

    assert len(first.research_runs) == 1
    assert first.suggestions == 1
    assert (tmp_path / first.research_runs[0]).is_file()
    existing = (tmp_path / "Research" / "Existing Topic.md").read_text()
    assert "[[Notes/input]]" in existing
    assert "[[Research/Research Runs/" in existing
    assert (tmp_path / "Research" / "New Topic.md").is_file()
    idea = (tmp_path / "argument-brainstorming" / "idea.md").read_text()
    assert "Authored prose stays." in idea
    assert "<!-- research-wiki:suggestions:start -->" in idea
    assert "Add the source's distinction." in idea
    assert not (tmp_path / "outside.md").exists()
    assert first.summary == (
        "**A useful source**\n\n"
        "A compact source summary.\n\n"
        "Findings:\n\n- A supported finding.\n\n"
        "Suggestions added to:\n\n- argument-brainstorming/idea.md: Possible addition\n\n"
        f"Full note: {first.research_runs[0]}"
    )

    second = actions.research("Notes/input.md")
    assert second.changes == []
    assert llm.digest_calls == 1
    assert idea == (tmp_path / "argument-brainstorming" / "idea.md").read_text()


def test_research_dry_run_does_not_write_or_cache(tmp_path: Path):
    _book_vault(tmp_path)
    loader = FakeSourceLoader(
        LoadedSource(
            source="https://example.test/article",
            kind="html",
            title="Article",
            text="Article body.",
            url="https://example.test/article",
        )
    )
    actions = ResearchActions(
        tmp_path,
        llm=FakeActionLLM(),
        source_loader=loader,
    )

    result = actions.research("https://example.test/article", dry_run=True)

    assert result.changes
    assert loader.calls == [("https://example.test/article", False)]
    assert not (tmp_path / "Research" / "Research Runs").exists()
    assert "Research suggestions" not in (
        tmp_path / "argument-brainstorming" / "idea.md"
    ).read_text()


def _input_note_loader() -> FakeSourceLoader:
    return FakeSourceLoader(
        LoadedSource(
            source="Notes/input.md",
            kind="markdown",
            title="Input",
            text="# Input\n\nSource body.",
            relpath="Notes/input.md",
        )
    )


def test_research_focus_steers_the_digest_and_is_recorded(tmp_path: Path):
    _book_vault(tmp_path)
    llm = FakeActionLLM()
    actions = ResearchActions(tmp_path, llm=llm, source_loader=_input_note_loader())

    result = actions.research("Notes/input.md", focus="  Read it for\nfolk physics. ")

    focus = "Read it for folk physics."
    assert llm.focus_seen == [focus]
    run = (tmp_path / result.research_runs[0]).read_text()
    assert f"# A useful source\n\n## Focus for this run\n\n{focus}\n\n## Source\n" in run


def test_research_digest_cache_is_kept_per_focus(tmp_path: Path):
    _book_vault(tmp_path)
    llm = FakeActionLLM()
    actions = ResearchActions(tmp_path, llm=llm, source_loader=_input_note_loader())

    actions.research("Notes/input.md")
    actions.research("Notes/input.md")
    assert llm.digest_calls == 1

    actions.research("Notes/input.md", focus="Folk physics.")
    actions.research("Notes/input.md", focus="Folk physics.")
    assert llm.digest_calls == 2

    actions.research("Notes/input.md", focus="Notation.")
    assert llm.digest_calls == 3
    assert llm.focus_seen == [None, "Folk physics.", "Notation."]


def test_research_focus_brings_the_notes_it_points_at_into_view(tmp_path: Path):
    _book_vault(tmp_path)
    brainstorm = tmp_path / "argument-brainstorming"
    for index in range(13):  # more source look-alikes than the context has room for
        (brainstorm / f"filler-{index:02}.md").write_text("# Filler\n\nSource body input.")
    (brainstorm / "folk.md").write_text("# Folk physics\n\nImpetus intuitions.")
    llm = FakeActionLLM()
    actions = ResearchActions(tmp_path, llm=llm, source_loader=_input_note_loader())

    actions.research("Notes/input.md", dry_run=True)
    assert "argument-brainstorming/folk.md" not in llm.writing_paths_seen

    actions.research("Notes/input.md", focus="Read it for folk physics.", dry_run=True)
    assert "argument-brainstorming/folk.md" in llm.writing_paths_seen
    assert len(llm.writing_paths_seen) == 13


def test_dig_into_adds_exactly_three_managed_recommendations(tmp_path: Path):
    _book_vault(tmp_path)
    llm = FakeActionLLM()
    actions = ResearchActions(tmp_path, llm=llm)
    original_text = (tmp_path / "draft" / "05-travel" / "text.md").read_text()

    first = actions.dig_into("5")

    assert llm.gap_count == 3
    assert first.suggestions == 3
    assert len(first.research_runs) == 3
    outline = (tmp_path / "draft" / "05-travel" / "outline.md").read_text()
    assert "Authored outline." in outline
    assert "<!-- research-wiki:chapter-recommendations:start -->" in outline
    assert outline.count("### ") == 3
    assert "[Primary source 1](https://example.test/1)" in outline
    assert (tmp_path / "draft" / "05-travel" / "text.md").read_text() == original_text

    second = actions.dig_into("05-travel")
    assert second.changes == []


def test_dig_into_respects_custom_count_and_dry_run(tmp_path: Path):
    _book_vault(tmp_path)
    llm = FakeActionLLM()
    actions = ResearchActions(tmp_path, llm=llm)
    before = (tmp_path / "draft" / "05-travel" / "outline.md").read_text()

    result = actions.dig_into("5", count=2, dry_run=True)

    assert llm.gap_count == 2
    assert result.suggestions == 2
    assert len(result.research_runs) == 2
    assert result.summary == (
        "**1. Recommendation 1**\n\n"
        "Question searched: Missing question 1?\n\n"
        "The chapter currently misses it.\n\n"
        f"1 source. Full note: {result.research_runs[0]}\n\n"
        "**2. Recommendation 2**\n\n"
        "Question searched: Missing question 2?\n\n"
        "The chapter currently misses it.\n\n"
        f"1 source. Full note: {result.research_runs[1]}"
    )
    assert (tmp_path / "draft" / "05-travel" / "outline.md").read_text() == before
    assert not (tmp_path / "Research" / "Research Runs").exists()


def test_dig_into_focus_steers_both_model_calls_and_is_recorded(tmp_path: Path):
    _book_vault(tmp_path)
    llm = FakeActionLLM()
    actions = ResearchActions(tmp_path, llm=llm)

    result = actions.dig_into("5", count=2, focus="  Only the history of\nnotation.  ")

    focus = "Only the history of notation."
    assert llm.focus_seen == [focus, focus, focus]
    outline = (tmp_path / "draft" / "05-travel" / "outline.md").read_text()
    assert f"**Focus for this run:** {focus}" in outline
    assert outline.count("### ") == 2
    for run in result.research_runs:
        assert f"## Focus for this run\n\n{focus}\n" in (tmp_path / run).read_text()


def test_dig_into_without_focus_leaves_no_focus_trace(tmp_path: Path):
    _book_vault(tmp_path)
    llm = FakeActionLLM()
    actions = ResearchActions(tmp_path, llm=llm)

    result = actions.dig_into("5", count=1, focus="   ")

    assert llm.focus_seen == [None, None]
    outline = (tmp_path / "draft" / "05-travel" / "outline.md").read_text()
    run = (tmp_path / result.research_runs[0]).read_text()
    assert "Focus for this run" not in outline + run
