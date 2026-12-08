from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


class TopicCandidate(BaseModel):
    name: str
    path: str
    summary: str = ""


class TopicLink(BaseModel):
    name: str
    relationship: str = "related-to"
    reason: str = ""


class Observation(BaseModel):
    text: str
    existing_topics: list[TopicLink] = Field(default_factory=list)
    new_topics: list[str] = Field(default_factory=list)


class ResearchRequest(BaseModel):
    question: str
    related_topics: list[str] = Field(default_factory=list)


class NoteAnalysis(BaseModel):
    observations: list[Observation] = Field(default_factory=list)
    research_requests: list[ResearchRequest] = Field(default_factory=list)


class ResearchResult(BaseModel):
    title: str
    summary: str
    findings: list[str] = Field(default_factory=list)
    connections: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)


class SourceCitation(BaseModel):
    title: str
    url: str
    authors: str = ""
    year: str = ""
    relevance: str = ""


class TopicContribution(BaseModel):
    name: str
    contribution: str
    excerpt: str = ""


class WritingSuggestion(BaseModel):
    destination: str
    heading: str
    proposed_addition: str
    rationale: str


class SourceDigest(BaseModel):
    title: str
    summary: str
    findings: list[str] = Field(default_factory=list)
    topic_contributions: list[TopicContribution] = Field(default_factory=list)
    writing_suggestions: list[WritingSuggestion] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)


class ChapterGap(BaseModel):
    question: str
    why_it_matters: str
    search_terms: list[str] = Field(default_factory=list)
    related_topics: list[str] = Field(default_factory=list)


class ChapterGapAnalysis(BaseModel):
    gaps: list[ChapterGap] = Field(default_factory=list)


class ChapterRecommendation(BaseModel):
    title: str
    proposed_outline_addition: str
    rationale: str
    findings: list[str] = Field(default_factory=list)
    topic_contributions: list[TopicContribution] = Field(default_factory=list)
    sources: list[SourceCitation] = Field(default_factory=list)


class SeedTopicContribution(BaseModel):
    name: str
    summary: str
    excerpt: str
    related_topics: list[str] = Field(default_factory=list)


class SeedAnalysis(BaseModel):
    topics: list[SeedTopicContribution] = Field(default_factory=list)


class SeedEvidence(BaseModel):
    source_path: str
    summary: str
    excerpt: str
    related_topics: list[str] = Field(default_factory=list)


class SeedTopicSynthesis(BaseModel):
    summary: str
    related_topics: list[str] = Field(default_factory=list)


class Change(BaseModel):
    path: str
    action: Literal["create", "update"]
    content: str
