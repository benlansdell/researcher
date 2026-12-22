from __future__ import annotations

from pathlib import Path
from pydantic import BaseModel, Field
import yaml


DEFAULT_CONFIG_NAME = ".research-wiki.yaml"


class ModelConfig(BaseModel):
    provider: str = "openai"
    reason: str = "gpt-5.6"
    research: str = "gpt-5.6"


class ProcessingConfig(BaseModel):
    source_dirs: list[str] = Field(default_factory=lambda: ["Daily", "Notes"])
    research_dir: str = "Research"
    research_runs_dir: str = "Research/Research Runs"
    ignore_dirs: list[str] = Field(default_factory=lambda: [".obsidian", ".research-wiki", "Templates"])
    research_tag: str = "research"
    opt_out_tag: str = "noresearchwiki"
    create_topics: bool = True
    max_existing_candidates: int = 12
    automatic_research: bool = True


class EditingConfig(BaseModel):
    managed_sections_only: bool = True
    include_source_excerpt: bool = True


class SeedConfig(BaseModel):
    chunk_chars: int = Field(default=12_000, ge=1_000)
    cache: bool = True


class WritingConfig(BaseModel):
    draft_dir: str = "draft"
    brainstorming_dirs: list[str] = Field(
        default_factory=lambda: ["argument-brainstorming", "Brainstorming"]
    )


class SourceConfig(BaseModel):
    max_chars: int = Field(default=100_000, ge=1)
    cache: bool = True


class ModelPrice(BaseModel):
    """US dollars per million tokens."""

    input: float
    cached_input: float
    cache_write: float
    output: float


def _default_prices() -> dict[str, ModelPrice]:
    # OpenAI list prices for the Standard tier as published on 2026-12-22
    # (platform.openai.com/docs/pricing and the gpt-5.6 model page). The cache-write
    # figure is the 30-minute rate. `gpt-5.6` is an alias for `gpt-5.6-sol`.
    sol_5_6 = ModelPrice(input=5.00, cached_input=0.50, cache_write=6.25, output=30.00)
    return {
        "gpt-5.6": sol_5_6,
        "gpt-5.6-sol": sol_5_6,
        "gpt-6.3-astra": ModelPrice(input=8.00, cached_input=0.40, cache_write=10.00, output=40.00),
        "gpt-6.2-sol": ModelPrice(input=2.00, cached_input=0.10, cache_write=2.50, output=10.00),
        "gpt-6.1-terra": ModelPrice(input=1.00, cached_input=0.05, cache_write=1.25, output=5.00),
        "gpt-6-luna": ModelPrice(input=0.10, cached_input=0.01, cache_write=0.125, output=0.50),
    }


class PricingConfig(BaseModel):
    """Prices used to estimate what a run cost. Override here when OpenAI's prices change."""

    models: dict[str, ModelPrice] = Field(default_factory=_default_prices)
    web_search_per_1k_calls: float = 10.00
    # A cache write kept for 12 hours costs this many times the 30-minute rate.
    cache_write_12h_factor: float = 2.0
    # A request with more input tokens than this is billed at the long-context
    # rates for all of its input and output.
    long_context_over: int | None = 272_000
    long_input_factor: float = 2.0
    long_output_factor: float = 1.5


class AppConfig(BaseModel):
    model: ModelConfig = Field(default_factory=ModelConfig)
    processing: ProcessingConfig = Field(default_factory=ProcessingConfig)
    editing: EditingConfig = Field(default_factory=EditingConfig)
    seed: SeedConfig = Field(default_factory=SeedConfig)
    writing: WritingConfig = Field(default_factory=WritingConfig)
    source: SourceConfig = Field(default_factory=SourceConfig)
    pricing: PricingConfig = Field(default_factory=PricingConfig)

    @classmethod
    def load(cls, vault: Path) -> "AppConfig":
        path = vault / DEFAULT_CONFIG_NAME
        if not path.exists():
            return cls()
        return cls.model_validate(yaml.safe_load(path.read_text()) or {})

    def save(self, vault: Path) -> Path:
        path = vault / DEFAULT_CONFIG_NAME
        path.write_text(yaml.safe_dump(self.model_dump(), sort_keys=False))
        return path
