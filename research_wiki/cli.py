from __future__ import annotations

import time
import difflib
from pathlib import Path
import typer
from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Table

from . import usage
from .actions import ResearchActions
from .config import AppConfig
from .processor import Processor
from .seed import SeedProcessor, SeedProgress

app = typer.Typer(no_args_is_help=True, help="LLM-powered curator for Obsidian Markdown vaults.")
console = Console()


@app.callback()
def _main(ctx: typer.Context):
    # Runs when the command ends, including when it fails: a failed run still spent money.
    ctx.call_on_close(_print_cost)


def _print_cost() -> None:
    line = usage.tracker.describe()
    if line:
        # Kept on one line whatever the width, so a job runner can pick it out of the output.
        console.print(line, soft_wrap=True, highlight=False, markup=False)


def _vault(path: str) -> Path:
    p = Path(path).expanduser().resolve()
    if not p.exists() or not p.is_dir():
        raise typer.BadParameter(f"Vault does not exist or is not a directory: {p}")
    return p


_SUMMARY_FILE_OPTION = typer.Option(
    None,
    "--summary-file",
    help="Also write a short summary of what the run found to this file, "
    "for use in a report or email. Written even with --dry-run.",
)


def _write_summary(path: str | None, summary: str) -> None:
    if path is None:
        return
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(summary.strip() + "\n" if summary.strip() else "", encoding="utf-8")


@app.command()
def init(vault: str):
    """Initialize config/state directories in a vault."""
    root = _vault(vault)
    cfg = AppConfig()
    path = cfg.save(root)
    (root / cfg.processing.research_dir).mkdir(parents=True, exist_ok=True)
    (root / cfg.processing.research_runs_dir).mkdir(parents=True, exist_ok=True)
    (root / ".research-wiki").mkdir(parents=True, exist_ok=True)
    console.print(f"Initialized [bold]{root}[/bold]")
    console.print(f"Config: {path}")


@app.command()
def process(
    vault: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Show proposed changes without writing."),
    file: str | None = typer.Option(None, "--file", help="Process one vault-relative source note."),
):
    """Process changed source notes."""
    root = _vault(vault)
    result = Processor(root).process(dry_run=dry_run, only_file=file)
    _render_changes(root, result.changes, dry_run=dry_run)
    console.print(f"Changes: {len(result.changes)}; unchanged/skipped: {len(result.skipped)}")


@app.command()
def seed(
    vault: str,
    dry_run: bool = typer.Option(False, "--dry-run", help="Analyze without writing pages, cache, or state."),
):
    """Build an initial Research wiki from all Markdown in a vault."""
    root = _vault(vault)
    with _progress_display() as progress:
        result = SeedProcessor(root, progress=_ConsoleSeedProgress(progress)).process(
            dry_run=dry_run
        )
    _render_changes(root, result.changes, dry_run=dry_run)
    console.print(
        f"Sources: {result.sources}; topics: {result.topics}; "
        f"changes: {len(result.changes)}; cache hits: {len(result.cached)}"
    )


@app.command()
def research(
    target: str = typer.Argument(
        ...,
        help="Vault-relative Markdown note, web article URL, or public PDF URL.",
    ),
    vault: str = typer.Option(
        ".",
        "--vault",
        "-v",
        help="Vault root (defaults to the current directory).",
    ),
    focus: str | None = typer.Option(
        None,
        "--focus",
        "-f",
        help="How to read this source, in a sentence or two: what to look for and "
        "where it should feed into the book. Without it the source is digested as a whole.",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Analyze and show proposed changes without writing or caching.",
    ),
    summary_file: str | None = _SUMMARY_FILE_OPTION,
):
    """Digest one note or public source into the wiki and writing workspace."""
    root = _vault(vault)
    try:
        result = ResearchActions(root).research(target, focus=focus, dry_run=dry_run)
    except (FileNotFoundError, ValueError) as exc:
        raise typer.BadParameter(str(exc), param_hint="TARGET") from exc
    _write_summary(summary_file, result.summary)
    _render_changes(root, result.changes, dry_run=dry_run)
    cache_note = " (source extraction cached)" if result.cached_source else ""
    console.print(
        f"Changes: {len(result.changes)}; research runs: {len(result.research_runs)}; "
        f"writing suggestions: {result.suggestions}{cache_note}"
    )


@app.command("dig-into")
def dig_into(
    chapter: str = typer.Argument(
        ...,
        help="Chapter path, number, slug, or unique outline/text title.",
    ),
    vault: str = typer.Option(
        ".",
        "--vault",
        "-v",
        help="Vault root (defaults to the current directory).",
    ),
    count: int = typer.Option(
        3,
        "--count",
        "-n",
        min=1,
        help="Number of literature-backed outline suggestions.",
    ),
    focus: str | None = typer.Option(
        None,
        "--focus",
        "-f",
        help="What this run should look for, in a sentence or two. "
        "Without it the gaps are chosen from the chapter alone.",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Search and show proposed changes without writing.",
    ),
    summary_file: str | None = _SUMMARY_FILE_OPTION,
):
    """Search for missed chapter literature and propose outline additions."""
    root = _vault(vault)
    try:
        result = ResearchActions(root).dig_into(
            chapter,
            count=count,
            focus=focus,
            dry_run=dry_run,
        )
    except (FileNotFoundError, ValueError) as exc:
        raise typer.BadParameter(str(exc), param_hint="CHAPTER") from exc
    _write_summary(summary_file, result.summary)
    _render_changes(root, result.changes, dry_run=dry_run)
    console.print(
        f"Suggestions: {result.suggestions}; research runs: "
        f"{len(result.research_runs)}; changes: {len(result.changes)}"
    )


def _progress_display() -> Progress:
    return Progress(
        SpinnerColumn(),
        TextColumn("[bold]{task.description}"),
        BarColumn(),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        TextColumn("[dim]{task.fields[item]}"),
        console=console,
        disable=not console.is_terminal,
    )


class _ConsoleSeedProgress(SeedProgress):
    def __init__(self, progress: Progress):
        self.progress = progress
        self.extraction: TaskID | None = None
        self.synthesis: TaskID | None = None
        self.cache_hits = 0

    def extraction_started(self, total: int) -> None:
        self.extraction = self.progress.add_task("Reading notes", total=total, item="")

    def note_finished(self, relpath: str, *, cached: bool) -> None:
        if self.extraction is None:
            return
        if cached:
            self.cache_hits += 1
        description = "Reading notes"
        if self.cache_hits:
            description += f" ({self.cache_hits} cached)"
        self.progress.update(
            self.extraction,
            advance=1,
            description=description,
            item=_shorten(relpath),
        )

    def synthesis_started(self, total: int) -> None:
        self.synthesis = self.progress.add_task("Writing topics", total=total, item="")

    def topic_finished(self, name: str) -> None:
        if self.synthesis is None:
            return
        self.progress.update(self.synthesis, advance=1, item=_shorten(name))


def _shorten(value: str, width: int = 44) -> str:
    return value if len(value) <= width else "…" + value[-(width - 1) :]


def _render_changes(root: Path, changes, *, dry_run: bool) -> None:
    table = Table(title="Proposed changes" if dry_run else "Applied changes")
    table.add_column("Action")
    table.add_column("Path")
    for change in changes:
        table.add_row(change.action, change.path)
    console.print(table)
    if dry_run and changes:
        console.print("\n[bold]Diffs[/bold]")
        final_by_path = {change.path: change for change in changes}
        for relpath, change in final_by_path.items():
            path = root / relpath
            before = path.read_text(encoding="utf-8") if path.exists() else ""
            diff = difflib.unified_diff(
                before.splitlines(),
                change.content.splitlines(),
                fromfile=f"a/{relpath}",
                tofile=f"b/{relpath}",
                lineterm="",
            )
            console.print("\n" + "\n".join(diff))


class _Handler:
    def __init__(self, root: Path, debounce_seconds: float = 1.5):
        self.root = root
        self.debounce = debounce_seconds
        self.last = 0.0

    def on_any_event(self, event):
        if event.is_directory or not event.src_path.endswith(".md"):
            return
        now = time.monotonic()
        if now - self.last < self.debounce:
            return
        self.last = now
        try:
            result = Processor(self.root).process()
            if result.changes:
                console.print(f"[green]Processed {len(result.changes)} change(s).[/green]")
        except Exception as exc:
            console.print(f"[red]Processing failed:[/red] {exc}")


@app.command()
def watch(vault: str):
    """Watch a vault and process changed Markdown notes."""
    root = _vault(vault)
    console.print(f"Watching {root}. Press Ctrl-C to stop.")
    try:
        from watchdog.observers import Observer
        from watchdog.events import FileSystemEventHandler
    except ImportError as exc:
        raise typer.BadParameter("watch mode requires watchdog; install package dependencies first") from exc

    # Dynamically adapt our handler so importing the CLI does not require watchdog.
    class Handler(FileSystemEventHandler, _Handler):
        def __init__(self, root):
            FileSystemEventHandler.__init__(self)
            _Handler.__init__(self, root)

    handler = Handler(root)
    observer = Observer()
    observer.schedule(handler, str(root), recursive=True)
    observer.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        observer.stop()
    observer.join()
