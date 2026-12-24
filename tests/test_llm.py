from types import SimpleNamespace

from research_wiki.config import AppConfig
from research_wiki.llm import OpenAILLM
from research_wiki.models import (
    ChapterGap,
    ChapterGapAnalysis,
    ChapterRecommendation,
    SourceDigest,
)
from research_wiki.usage import UsageTracker


class RecordingClient:
    """Stands in for the OpenAI client: keeps each prompt and returns a canned result."""

    def __init__(self, results: dict):
        self.prompts: list[str] = []
        self.responses = SimpleNamespace(parse=self._parse)
        self._results = results

    def _parse(self, *, input, text_format, **_):
        self.prompts.append(input)
        content = SimpleNamespace(parsed=self._results[text_format])
        return SimpleNamespace(output=[SimpleNamespace(type="message", content=[content])])


GAP = ChapterGap(question="What is missing?", why_it_matters="It tests the chapter.")


def _llm() -> tuple[OpenAILLM, RecordingClient]:
    client = RecordingClient(
        {
            ChapterGapAnalysis: ChapterGapAnalysis(gaps=[GAP]),
            ChapterRecommendation: ChapterRecommendation(
                title="T", proposed_outline_addition="A", rationale="R"
            ),
            SourceDigest: SourceDigest(title="T", summary="S"),
        }
    )
    llm = OpenAILLM.__new__(OpenAILLM)  # skip __init__, which needs an API key
    llm.config = AppConfig()
    llm.client = client
    return llm, client


def test_chapter_prompts_carry_the_focus():
    llm, client = _llm()

    llm.identify_chapter_gaps("Ch", "outline", "draft", "context", 1, focus="Only notation.")
    llm.research_chapter_gap("Ch", GAP, "context", focus="Only notation.")

    for prompt in client.prompts:
        assert "AUTHOR'S FOCUS FOR THIS RUN:\nOnly notation.\n" in prompt
    assert "Every gap must fall within this focus." in client.prompts[0]
    assert "Keep the search and the recommendation" in client.prompts[1]


def test_source_digest_prompt_carries_the_focus_only_when_given():
    llm, client = _llm()

    llm.digest_source("paper.pdf", "Source text.", [], [], focus="Read it for chapter 3.")
    llm.digest_source("paper.pdf", "Source text.", [], [])

    focused, plain = client.prompts
    assert "AUTHOR'S FOCUS FOR THIS RUN:\nRead it for chapter 3.\n" in focused
    assert "Stay faithful to the source" in focused
    assert "FOCUS" not in plain
    assert "\n\n\n" not in plain


def test_chapter_prompts_are_unchanged_without_a_focus():
    llm, client = _llm()

    llm.identify_chapter_gaps("Ch", "outline", "draft", "context", 1)
    llm.research_chapter_gap("Ch", GAP, "context")

    for prompt in client.prompts:
        assert "FOCUS" not in prompt
        assert "\n\n\n" not in prompt  # the empty focus slot leaves no stray blank line


def test_every_model_call_is_recorded_for_the_cost_estimate(monkeypatch):
    tracker = UsageTracker()
    monkeypatch.setattr("research_wiki.llm.usage.tracker", tracker)
    llm, _ = _llm()

    llm.identify_chapter_gaps("Ch", "outline", "draft", "context", 1)
    llm.research_chapter_gap("Ch", GAP, "context")

    assert tracker.models[llm.config.model.reason].requests == 2
