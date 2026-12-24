# research-wiki

A small Python curator for an Obsidian-style Markdown vault.

You write notes normally. `research-wiki` scans changed source notes, asks an LLM what durable concepts they relate to, updates/creates topic pages under `Research/`, and—when it sees `#research`—can perform web research and create a cited research-run note.

The design is deliberately conservative:

- Your Markdown remains the source of truth.
- The program only replaces its own explicitly marked regions in source notes.
- Topic-page references and research links also live in marked regions.
- A content-hash state file prevents reprocessing loops caused by the program's own writes.
- `--dry-run` lets you see which files would change before writing anything.
- `#noresearchwiki` opts a source note out entirely.

## Requirements

- [uv](https://docs.astral.sh/uv/) (Python 3.11+ is installed/managed by uv as needed)
- An OpenAI API key in `OPENAI_API_KEY` (environment variable or a `.env` file)
- An Obsidian vault, or simply any directory containing Markdown notes

The OpenAI integration uses the Responses API with Pydantic structured outputs. `#research` requests use the Responses API web-search tool.

## Install

From this repository, with [uv](https://docs.astral.sh/uv/):

```bash
uv sync
```

That creates `.venv`, installs the package in editable mode, and puts `research-wiki` on the environment PATH. Then either activate the venv or prefix commands with `uv run`:

```bash
uv run research-wiki --help
```

Set your OpenAI API key in the environment, or in a `.env` file. A `.env` in this repository is used as the default wherever you run the tool (including from a vault). A vault or current-directory `.env` overrides that default, and an already-set environment variable overrides all of them.

```bash
# in this repository
OPENAI_API_KEY=sk-...
```

```bash
export OPENAI_API_KEY="..."
```

Do not commit `.env`.

For development/tests (`dev` is included by default with `uv sync`):

```bash
uv run pytest
```

## Initialize a vault

```bash
research-wiki init ~/Documents/Obsidian/MyVault
```

This creates:

```text
.research-wiki.yaml
.research-wiki/
Research/
Research/Research Runs/
```

It does **not** alter your existing Obsidian settings.

The default config is roughly:

```yaml
model:
  provider: openai
  reason: gpt-5.6
  research: gpt-5.6
processing:
  source_dirs:
    - Daily
    - Notes
  research_dir: Research
  research_runs_dir: Research/Research Runs
  ignore_dirs:
    - .obsidian
    - .research-wiki
    - Templates
  research_tag: research
  opt_out_tag: noresearchwiki
  create_topics: true
  max_existing_candidates: 12
  automatic_research: true
editing:
  managed_sections_only: true
  include_source_excerpt: true
seed:
  chunk_chars: 12000
  cache: true
writing:
  draft_dir: draft
  brainstorming_dirs:
    - argument-brainstorming
    - Brainstorming
source:
  max_chars: 100000
  cache: true
```

Edit `.research-wiki.yaml` to match your vault layout and preferred models.

## Seed an existing vault

Seed mode builds the initial topic wiki from every Markdown file in the vault:

```bash
research-wiki seed ~/Documents/Obsidian/MyVault --dry-run
research-wiki seed ~/Documents/Obsidian/MyVault
```

Unlike normal processing, seed mode is not limited to `Daily/` and `Notes/`. It recursively reads all `*.md` files except the configured `Research/` output tree and ignored directories such as `.obsidian`, `.research-wiki`, and `Templates`. Notes tagged `#noresearchwiki` are not analyzed.

Seed mode never edits source notes. It creates or merges topic pages under `Research/`, with managed summaries, links between related topics, and links back to the source notes. Existing prose outside managed regions is preserved.

Because a full seed is long-running, the command shows progress bars for both phases: reading notes (with a count of cache hits) and writing topics. Progress output is suppressed when stdout is not a terminal.

Large notes are split into chunks so all their text is considered. Extraction results are cached in `.research-wiki/seed-cache.json`, allowing an interrupted or repeated run to reuse completed API work. The cache is keyed by source content, model, and chunk size. `--dry-run` reads an existing cache but writes neither cache nor state; on a vault with no cache, the later real run repeats those model calls.

After a successful seed, source hashes are recorded in `.research-wiki/state.json`. Subsequent `process` and `watch` runs therefore start from the seeded baseline and process only later edits. Seeding a large vault can make many model calls, so start with `--dry-run` and review the proposed pages.

## Research one note, article, or public PDF

From the vault root:

```bash
research-wiki research Notes/source-note.md --dry-run
research-wiki research https://example.org/article
research-wiki research https://example.org/paper.pdf
```

Or specify the vault explicitly:

```bash
research-wiki research https://example.org/article \
  --vault ~/Documents/Obsidian/MyVault
```

`research` extracts the supplied source, creates a provenance note under
`Research/Research Runs/`, and creates or updates relevant topic pages. It also
looks at configured brainstorming directories and the `draft/` workspace. When
the source materially supports one of those notes, it appends a proposal inside
an agent-owned `Research suggestions` region; authored prose is never rewritten.

By default the source is digested as a whole. `--focus` takes a sentence or two
saying how to read it: what to look for, and where it should feed into the book.

```bash
research-wiki research https://example.org/paper.pdf \
  --focus "Read this for what it implies about folk physics in chapter 3; ignore the methods section."
```

The digest, topic contributions and writing suggestions are then weighted toward
the focus, notes the focus points at are put in front of the model alongside
those that resemble the source, and the focus is recorded in the research run.
A digest is cached per focus, so the same source can be read again with a
different one.

Normal HTML articles and publicly accessible text PDFs are supported. Scanned
PDFs without a text layer, inaccessible or paywalled pages, and full books behind
catalog/product links cannot be digested as if their full text were available.

Extracted external sources are cached by URL, content hash, and extraction
version in `.research-wiki/source-cache.json`. `--dry-run` may make model and
network calls, but it writes neither source cache nor vault files.

## Dig into a draft chapter

With chapter folders such as `draft/05-what-it-means-for-mathematics-to-travel/`
containing `outline.md` and `text.md`:

```bash
research-wiki dig-into 05 --dry-run
research-wiki dig-into what-it-means-for-mathematics-to-travel
research-wiki dig-into draft/05-what-it-means-for-mathematics-to-travel \
  --count 5
research-wiki dig-into 05 \
  --focus "Historical cases where a notation change made a result usable in physics."
```

The command reads both chapter files and research notes already linked from
them, identifies literature gaps, and uses web search to investigate each gap.
It proposes three additions by default (`--count` changes this), stores cited
research runs, updates relevant topic pages, and replaces only the managed
`Literature-search suggestions` region in `outline.md`. Repeating the same run
does not duplicate the managed block.

By default the gaps are chosen from the chapter alone. `--focus` takes a
sentence or two saying what this run should look for; every gap is then chosen
within that focus, and the focus is recorded at the top of the managed block and
in each research run.

Chapter references can be a vault-relative chapter path, number, unique slug, or
unique outline/text title. Ambiguous references fail without writing.

## Summaries for reports

`research` and `dig-into` accept `--summary-file PATH`, which also writes a short
account of what the run found to a file outside the vault: for `dig-into`, each
suggestion's title, the question searched, why it matters and its source count;
for `research`, the source's summary and findings and the notes that gained a
suggestion. It is meant for a job runner that reports results by email or in a
pull request.

```bash
research-wiki dig-into 05 --summary-file /tmp/dig-into-summary.md
```

## Cost of a run

Every command that calls the model ends by printing one line, also when the
run fails:

```text
Estimated API cost: $1.84 (gpt-5.6-sol: 4 requests, 212,300 input tokens of which 40,000 cached, 38,210 output tokens, 23 web searches)
```

This is an estimate, not a figure from OpenAI's billing. It multiplies the
token counts and web searches the API reported by the prices in the `pricing`
section of the config, whose defaults are OpenAI's Standard-tier list prices
as of 2026-12-22. A model with no configured price is reported as unknown. To
correct a price or add a model, set it in `.research-wiki.yaml` (US dollars per
million tokens); setting `models` replaces the built-in table:

```yaml
pricing:
  web_search_per_1k_calls: 10.0
  models:
    gpt-5.6-sol:
      input: 5.0
      cached_input: 0.5
      cache_write: 6.25
      output: 30.0
```

## First run: dry-run

```bash
research-wiki process ~/Documents/Obsidian/MyVault --dry-run
```

Then actually apply:

```bash
research-wiki process ~/Documents/Obsidian/MyVault
```

To process one note:

```bash
research-wiki process ~/Documents/Obsidian/MyVault \
  --file Daily/2026-09-13.md
```

## Continuous mode

```bash
research-wiki watch ~/Documents/Obsidian/MyVault
```

The watcher is intentionally simple. It debounces filesystem changes, then invokes the same hash-based processor. For an always-on deployment, run it with launchd/systemd rather than adding more lifecycle machinery to the app.

## What happens to a source note?

Given:

```md
# 2026-09-13

I've been thinking that phototropism might count as a very weak
form of agency rather than merely looking like agency.

#research
How does Michael Levin's conception of agency differ from Friston's
active inference framework?
```

The program leaves your text untouched and appends a managed block such as:

```md
<!-- research-wiki:start -->
## Related research

- [[Research/Agency in biology]]
- [[Research/Phototropism]]

## Generated research

- [[Research/Research Runs/2026-09-13 - Levin and active inference]]
<!-- research-wiki:end -->
```

On later runs, that block is replaced rather than duplicated.

## Topic pages

Existing topic pages are preferred over creating near-duplicates. Candidate retrieval is currently lexical and deliberately simple; the LLM receives only the top candidate pages and decides which are genuinely related.

A generated topic starts as:

```md
---
type: topic
tags:
  - research/topic
---

# Phototropism

## Summary

## My observations

<!-- research-wiki:references:start -->
<!-- research-wiki:references:end -->

## Research

<!-- research-wiki:research:start -->
<!-- research-wiki:research:end -->

## Related
```

The agent owns only the marked reference/research regions. You can freely edit the rest.

## Research runs

A `#research` request creates a dated note under `Research/Research Runs/` with:

- the triggering source note
- the question
- a summary
- findings
- connections to existing topics
- open questions
- external sources/citations

The research call uses OpenAI's built-in web-search tool, so no separate search API is required.

## State and idempotence

`.research-wiki/state.json` stores SHA-256 hashes of processed files. After the program writes a file, it records the resulting hash. This is what prevents its own writes from repeatedly triggering processing.

Delete the relevant entry from the state file (or the state file itself) if you deliberately want to force reprocessing.

## Current intentionally-small scope

Version 0.1 does **not** yet include embeddings, OCR for scanned PDFs, typed
graph edges, Git integration, or a separate review UI. Managed suggestion
regions and `--dry-run` provide the review boundary for writing notes.

## Safety / backup recommendation

Run with `--dry-run` first and keep your vault in Git or another backup system before using automatic writes. Although this app confines its own source-note edits to managed blocks, any software writing into a knowledge base should be treated as fallible.
