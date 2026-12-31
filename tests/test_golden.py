"""Golden-file tests: each fixture article must render to exactly tests/golden/<id>.md.

The fixtures are real articles picked for being awkward (callout tables, placeholder tags,
embeds, code blocks, real tables ...). After an intentional change, regenerate the files with

    UPDATE_GOLDEN=1 uv run pytest tests/test_golden.py

and READ the diff before committing: a golden file is only worth something if a human
checked it.
"""

import os
from pathlib import Path

import pytest

from kbsync.scrape.render import render_article
from kbsync.scrape.zendesk import Article

HERE = Path(__file__).parent
FIXTURES = sorted((HERE / "fixtures").glob("*.json"))
GOLDEN = HERE / "golden"
BREADCRUMB = (
    "Category › Section"  # fixed, so the tests do not depend on the live taxonomy
)


@pytest.mark.parametrize("fixture", FIXTURES, ids=lambda p: p.stem)
def test_renders_to_the_golden_file(fixture: Path):
    article = Article.model_validate_json(fixture.read_text(encoding="utf-8"))
    actual = render_article(article, BREADCRUMB)
    golden = GOLDEN / f"{fixture.stem}.md"

    if os.environ.get("UPDATE_GOLDEN"):
        GOLDEN.mkdir(exist_ok=True)
        golden.write_bytes(actual.encode("utf-8"))
    assert golden.exists(), (
        f"missing {golden.name}: run with UPDATE_GOLDEN=1 and review it"
    )
    assert actual == golden.read_bytes().decode("utf-8")


def test_there_are_fixtures():
    assert len(FIXTURES) >= 10
