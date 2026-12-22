from pathlib import Path

from typer.testing import CliRunner

from research_wiki.actions import ActionResult
from research_wiki.cli import app


runner = CliRunner()


class FakeActions:
    calls: list[tuple] = []

    def __init__(self, root: Path):
        self.root = root

    def research(self, target: str, *, dry_run: bool = False) -> ActionResult:
        self.calls.append(("research", self.root, target, dry_run))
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
        )


def test_research_command_defaults_vault_to_current_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("research_wiki.cli.ResearchActions", FakeActions)
    FakeActions.calls.clear()

    result = runner.invoke(app, ["research", "Notes/source.md", "--dry-run"])

    assert result.exit_code == 0
    assert FakeActions.calls == [
        ("research", tmp_path.resolve(), "Notes/source.md", True)
    ]
    assert "writing suggestions: 1" in result.stdout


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
