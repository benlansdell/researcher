from __future__ import annotations

import json
from . import usage
from .config import AppConfig
from .models import (
    ChapterGap,
    ChapterGapAnalysis,
    ChapterRecommendation,
    NoteAnalysis,
    ResearchResult,
    SeedAnalysis,
    SeedEvidence,
    SeedTopicSynthesis,
    SourceDigest,
    TopicCandidate,
)


class OpenAILLM:
    def __init__(self, config: AppConfig):
        self.config = config
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise RuntimeError(
                "The OpenAI SDK is required for live LLM calls. Install dependencies with `uv sync`."
            ) from exc
        self.client = OpenAI()

    def analyze_note(self, source_path: str, text: str, candidates: list[TopicCandidate]) -> NoteAnalysis:
        prompt = f"""You are curating an Obsidian research wiki.

SOURCE NOTE: {source_path}

CONTENT:
{text}

EXISTING RESEARCH TOPICS (candidate matches):
{json.dumps([c.model_dump() for c in candidates], indent=2)}

Extract only substantive observations, claims, questions, people, papers, theories, or concepts that merit connection to a research wiki.
Use existing topics when genuinely relevant. Create new topics conservatively: only when the idea is durable and there is no suitable existing topic.
If the text contains the tag #{self.config.processing.research_tag}, convert the nearby substantive question(s) into research_requests. Do not treat the tag itself as content.
Return concise observations, not every sentence.
"""
        return self._parse(self.config.model.reason, prompt, NoteAnalysis)

    def research(self, question: str, vault_context: str) -> ResearchResult:
        prompt = f"""Research this question for a personal research wiki:

{question}

Relevant existing vault context:
{vault_context}

Prefer primary sources, original papers, books, official documentation, and original authors. Clearly distinguish evidence from interpretation. Produce a compact research note with useful citations. Put each source as a Markdown link or a citation containing a URL in the sources field.
"""
        response = self.client.responses.parse(
            model=self.config.model.research,
            tools=[{"type": "web_search"}],
            input=prompt,
            text_format=ResearchResult,
        )
        self._record(self.config.model.research, response)
        return _parsed_response(response, ResearchResult)

    def digest_source(
        self,
        source_name: str,
        source_text: str,
        candidates: list[TopicCandidate],
        writing_context: list[dict[str, str]],
        focus: str | None = None,
    ) -> SourceDigest:
        focus_block = _focus_block(
            focus,
            "Read the source with this focus in mind. Weight the summary, findings, topic "
            "contributions and writing suggestions toward it, and follow what it says about how "
            "the source should be analysed and where it should feed into the book. Stay faithful "
            "to the source: do not stretch it to fit the focus, and say so in the summary if it "
            "has little to offer on it.",
        )
        prompt = f"""Digest a supplied source for an Obsidian research wiki that supports a book project.

SOURCE: {source_name}

SOURCE TEXT:
{source_text}

EXISTING RESEARCH TOPICS:
{json.dumps([candidate.model_dump() for candidate in candidates], indent=2)}

WRITING NOTES THAT MAY RECEIVE MANAGED SUGGESTIONS:
{json.dumps(writing_context, indent=2)}
{focus_block}
Summarize the source faithfully. Extract only substantive findings supported by the supplied text.
For topic_contributions, prefer exact existing topic names; propose a concise durable new topic only
when no candidate fits. Include a faithful short excerpt where useful.
Writing suggestions are optional and must use an exact destination path from WRITING NOTES. Suggest
only additions that materially support that note; never propose rewriting authored prose. The
proposed_addition should be concise and ready to place in an outline or brainstorming note.
Do not claim to have read material that is absent from SOURCE TEXT.
"""
        return self._parse(self.config.model.reason, prompt, SourceDigest)

    def identify_chapter_gaps(
        self,
        chapter_title: str,
        outline_text: str,
        draft_text: str,
        research_context: str,
        count: int,
        focus: str | None = None,
    ) -> ChapterGapAnalysis:
        focus_block = _focus_block(
            focus,
            "Every gap must fall within this focus. Use the chapter to judge what matters and "
            "what is already covered, but do not choose gaps outside the focus. If the focus is "
            "narrow, choose distinct angles on it.",
        )
        prompt = f"""Identify exactly {count} important literature gaps in a book chapter.

CHAPTER: {chapter_title}

OUTLINE:
{outline_text}

DRAFT TEXT:
{draft_text}

EXISTING LINKED RESEARCH:
{research_context}
{focus_block}
Choose gaps where external literature could add a missing source, counterargument, empirical result,
conceptual distinction, or adjacent idea. Do not merely restate the outline's existing drafting
questions. Make each question suitable for a focused web literature search. Prefer primary papers,
original books/authors, and authoritative reviews. Return no more and no fewer than {count} gaps.
"""
        result = self._parse(self.config.model.reason, prompt, ChapterGapAnalysis)
        if len(result.gaps) != count:
            raise RuntimeError(
                f"Model returned {len(result.gaps)} chapter gaps; expected exactly {count}"
            )
        return result

    def research_chapter_gap(
        self,
        chapter_title: str,
        gap: ChapterGap,
        vault_context: str,
        focus: str | None = None,
    ) -> ChapterRecommendation:
        focus_block = _focus_block(
            focus,
            "The gap was chosen with this focus in mind. Keep the search and the recommendation "
            "within it.",
        )
        prompt = f"""Research one missing area for a book chapter and recommend one concrete outline addition.

CHAPTER: {chapter_title}

GAP:
{json.dumps(gap.model_dump(), indent=2)}

RELEVANT VAULT CONTEXT:
{vault_context}
{focus_block}
Search the literature. Prefer primary sources, original authors/books, and authoritative reviews.
Return a concise proposed_outline_addition, explain why it belongs in this chapter, and distinguish
evidence from interpretation. Every external claim must be supported by a structured source with a
working URL. Topic contributions should be durable wiki additions, not one-off search phrases.
"""
        response = self.client.responses.parse(
            model=self.config.model.research,
            tools=[{"type": "web_search"}],
            input=prompt,
            text_format=ChapterRecommendation,
        )
        self._record(self.config.model.research, response)
        return _parsed_response(response, ChapterRecommendation)

    def analyze_seed_chunk(self, source_path: str, text: str, topic_names: list[str]) -> SeedAnalysis:
        prompt = f"""Build a durable topic wiki from an existing Obsidian vault.

SOURCE NOTE: {source_path}

CONTENT CHUNK:
{text}

CANONICAL TOPICS ALREADY KNOWN:
{json.dumps(topic_names)}

Identify only durable, substantive topics supported by this chunk. Prefer a canonical topic already listed
when it fits; create a concise new topic name only when necessary. For each topic, provide a one- or
two-sentence contribution summary, a short verbatim or faithful source excerpt, and names of genuinely
related topics. Do not interpret tags or filing structure as topics. Return no topic for trivial content.
"""
        return self._parse(self.config.model.reason, prompt, SeedAnalysis)

    def synthesize_seed_topic(
        self,
        topic_name: str,
        evidence: list[SeedEvidence],
        topic_names: list[str],
    ) -> SeedTopicSynthesis:
        prompt = f"""Synthesize one concise research-wiki topic page from vault evidence.

TOPIC: {topic_name}

AVAILABLE CANONICAL TOPICS:
{json.dumps(topic_names)}

SOURCE EVIDENCE:
{json.dumps([item.model_dump() for item in evidence], indent=2)}

Write a compact summary grounded only in the supplied evidence. Return related_topics using exact names
from AVAILABLE CANONICAL TOPICS, excluding the topic itself. Do not invent facts or external sources.
"""
        return self._parse(self.config.model.reason, prompt, SeedTopicSynthesis)

    def _parse(self, model: str, prompt: str, schema):
        response = self.client.responses.parse(model=model, input=prompt, text_format=schema)
        self._record(model, response)
        return _parsed_response(response, schema)

    def _record(self, model: str, response) -> None:
        usage.tracker.record(response, model, self.config.pricing)


def _focus_block(focus: str | None, instruction: str) -> str:
    """Prompt section carrying the author's steer for one run; empty when there is none."""
    if not focus:
        return ""
    return f"\nAUTHOR'S FOCUS FOR THIS RUN:\n{focus}\n\n{instruction}\n"


def _parsed_response(response, schema):
    # responses.parse stores parsed Pydantic data on output_text items.
    for output in response.output:
        if getattr(output, "type", None) != "message":
            continue
        for item in getattr(output, "content", []):
            parsed = getattr(item, "parsed", None)
            if parsed is not None:
                return parsed
    raise RuntimeError(f"Model returned no parsed {schema.__name__} result")
