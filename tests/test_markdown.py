from research_wiki.markdown import (
    MANAGED_END,
    MANAGED_START,
    REFS_END,
    REFS_START,
    add_reference,
    human_text,
    merge_source_suggestion,
    replace_region,
    set_chapter_recommendations,
    topic_template,
)


def test_replace_region_is_idempotent():
    text = "# Note\n\nhello\n"
    a = replace_region(text, MANAGED_START, MANAGED_END, "## Related\n\n- [[X]]")
    b = replace_region(a, MANAGED_START, MANAGED_END, "## Related\n\n- [[X]]")
    assert a == b
    assert a.count(MANAGED_START) == 1


def test_human_text_removes_managed_block():
    text = f"# N\nHuman\n\n{MANAGED_START}\nAI\n{MANAGED_END}\n"
    cleaned = human_text(text)
    assert "Human" in cleaned
    assert "AI" not in cleaned


def test_add_reference_deduplicates():
    text = topic_template("Agency")
    a = add_reference(text, "Daily/2026-01-01.md", "Interesting thought")
    b = add_reference(a, "Daily/2026-01-01.md", "Interesting thought")
    assert a == b
    assert b.count("Interesting thought") == 1


def test_source_suggestions_merge_without_touching_authored_prose():
    text = "# Note\n\nAuthored prose."
    first = merge_source_suggestion(
        text,
        "one",
        "Add a distinction",
        "Proposed text.",
        "It improves the argument.",
        "[[Research/Run]]",
    )
    duplicate = merge_source_suggestion(
        first,
        "one",
        "Add a distinction",
        "Proposed text.",
        "It improves the argument.",
        "[[Research/Run]]",
    )
    second = merge_source_suggestion(
        duplicate,
        "two",
        "Add evidence",
        "More proposed text.",
        "It adds evidence.",
        "[[Research/Run 2]]",
    )

    assert first == duplicate
    assert "Authored prose." in second
    assert second.count("research-wiki:suggestion:") == 2


def test_chapter_recommendations_replace_only_managed_region():
    text = "# Outline\n\nAuthored outline."
    first = set_chapter_recommendations(text, "### 1. First")
    second = set_chapter_recommendations(first, "### 1. Replacement")

    assert "Authored outline." in second
    assert "Replacement" in second
    assert "### 1. First" not in second
