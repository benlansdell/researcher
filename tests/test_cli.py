from pathlib import Path
from types import SimpleNamespace

from typer.testing import CliRunner

from research_wiki.actions import ActionResult
from research_wiki.cli import app
from research_wiki.config import PricingConfig
from research_wiki.usage import UsageTracker


runner = CliRunner()


class FakeActions:
    calls: list[tuple] = []

    def __init__(self, root: Path):
        self.root = root

    def research(
        self, target: str, *, focus: str | None = None, dry_run: bool = False
    ) -> ActionResult:
        self.calls.append(("research", self.root, target, focus, dry_run))
        return ActionResult(changes=[], research_runs=["Research/run.md"], suggestions=1)

    def dig_into(
        self,
        chapter: str,
        *,
        count: int = 3,
        focus: str | None = None,
        dry_run: bool = False,
    ) -> ActionResult:
        self.calls.append(("dig", self.root, chapter, count, focus, dry_run))
        return ActionResult(
            changes=[],
            research_runs=[f"Research/run-{index}.md" for index in range(count)],
            suggestions=count,
            summary="**1. A finding**\n\nWhy it matters.",
        )


def test_research_command_defaults_vault_to_current_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("research_wiki.cli.ResearchActions", FakeActions)
    FakeActions.calls.clear()

    result = runner.invoke(app, ["research", "Notes/source.md", "--dry-run"])

    assert result.exit_code == 0
    assert FakeActions.calls == [
        ("research", tmp_path.resolve(), "Notes/source.md", None, True)
    ]
    assert "writing suggestions: 1" in result.stdout


def test_research_command_passes_focus(tmp_path, monkeypatch):
    monkeypatch.setattr("research_wiki.cli.ResearchActions", FakeActions)
    FakeActions.calls.clear()

    result = runner.invoke(
        app,
        [
            "research",
            "https://example.test/paper.pdf",
            "--vault",
            str(tmp_path),
            "--focus",
            "Read it for chapter 3.",
        ],
    )

    assert result.exit_code == 0
    assert FakeActions.calls == [
        (
            "research",
            tmp_path.resolve(),
            "https://example.test/paper.pdf",
            "Read it for chapter 3.",
            False,
        )
    ]


def test_dig_into_command_passes_count_and_vault(tmp_path, monkeypatch):
    monkeypatch.setattr("research_wiki.cli.ResearchActions", FakeActions)
    FakeActions.calls.clear()

    result = runner.invoke(
        app,
        [
            "dig-into",
            "05",
            "--vault",
            str(tmp_path),
            "--count",
            "2",
            "--dry-run",
        ],
    )

    assert result.exit_code == 0
    assert FakeActions.calls == [("dig", tmp_path.resolve(), "05", 2, None, True)]
    assert "Suggestions: 2" in result.stdout


def test_dig_into_command_passes_focus(tmp_path, monkeypatch):
    monkeypatch.setattr("research_wiki.cli.ResearchActions", FakeActions)
    FakeActions.calls.clear()

    result = runner.invoke(
        app,
        ["dig-into", "05", "--vault", str(tmp_path), "--focus", "History of notation."],
    )

    assert result.exit_code == 0
    assert FakeActions.calls == [
        ("dig", tmp_path.resolve(), "05", 3, "History of notation.", False)
    ]


def _spend(tracker: UsageTracker) -> None:
    response = SimpleNamespace(
        model="gpt-5.6-sol",
        usage=SimpleNamespace(input_tokens=200_000, output_tokens=10_000),
        output=[],
    )
    tracker.record(response, "gpt-5.6", PricingConfig())


def test_cost_is_printed_after_a_run_that_called_the_model(tmp_path, monkeypatch):
    tracker = UsageTracker()
    monkeypatch.setattr("research_wiki.cli.usage.tracker", tracker)

    class SpendingActions(FakeActions):
        def dig_into(self, chapter, **kwargs):
            _spend(tracker)
            return super().dig_into(chapter, **kwargs)

    monkeypatch.setattr("research_wiki.cli.ResearchActions", SpendingActions)

    result = runner.invoke(app, ["dig-into", "05", "--vault", str(tmp_path)])

    assert result.exit_code == 0
    assert (
        "Estimated API cost: $1.30 (gpt-5.6-sol: 1 request, "
        "200,000 input tokens, 10,000 output tokens)\n"
    ) in result.stdout


def test_cost_is_printed_even_when_the_run_fails(tmp_path, monkeypatch):
    tracker = UsageTracker()
    monkeypatch.setattr("research_wiki.cli.usage.tracker", tracker)

    class FailingActions(FakeActions):
        def dig_into(self, chapter, **kwargs):
            _spend(tracker)
            raise RuntimeError("model returned nothing usable")

    monkeypatch.setattr("research_wiki.cli.ResearchActions", FailingActions)

    result = runner.invoke(app, ["dig-into", "05", "--vault", str(tmp_path)])

    assert result.exit_code != 0
    assert "Estimated API cost: $1.30 (" in result.stdout


def test_no_cost_line_when_no_model_call_was_made(tmp_path, monkeypatch):
    monkeypatch.setattr("research_wiki.cli.usage.tracker", UsageTracker())
    monkeypatch.setattr("research_wiki.cli.ResearchActions", FakeActions)

    result = runner.invoke(app, ["dig-into", "05", "--vault", str(tmp_path)])

    assert result.exit_code == 0
    assert "Estimated API cost" not in result.stdout


def test_summary_file_receives_what_the_run_found(tmp_path, monkeypatch):
    monkeypatch.setattr("research_wiki.cli.ResearchActions", FakeActions)
    vault = tmp_path / "vault"
    vault.mkdir()
    dig_summary = tmp_path / "reports" / "dig.md"
    research_summary = tmp_path / "research.md"

    dig = runner.invoke(
        app,
        ["dig-into", "05", "--vault", str(vault), "--summary-file", str(dig_summary)],
    )
    research = runner.invoke(
        app,
        [
            "research",
            "Notes/source.md",
            "--vault",
            str(vault),
            "--summary-file",
            str(research_summary),
        ],
    )

    assert dig.exit_code == 0 and research.exit_code == 0
    assert dig_summary.read_text() == "**1. A finding**\n\nWhy it matters.\n"
    # The fake research result carries no summary: the file exists but is empty.
    assert research_summary.read_text() == ""
    assert list(vault.iterdir()) == []
