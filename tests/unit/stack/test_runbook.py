"""The runbook: a complete page for every alert, and no link into nowhere."""

import re
from pathlib import Path

import pytest
from tests.unit.stack.test_alerts import RULES

ROOT = Path(__file__).parents[3]
RUNBOOK = ROOT / "docs" / "runbook"
PAGES = sorted(RUNBOOK.rglob("*.md"))
SECTIONS = ["Impact on partners", "Check", "Fix", "Escalate", "It is fixed when"]
LINK = re.compile(r"\]\((?!https?:)([^)#]+)[^)]*\)")


def test_every_alert_has_a_page_and_every_page_an_alert() -> None:
    pages = {page.stem for page in RUNBOOK.glob("*.md")} - {"README"}
    assert pages == set(RULES)
    overview = (RUNBOOK / "README.md").read_text("utf-8")
    for name, rule in RULES.items():
        (line,) = [x for x in overview.splitlines() if x.startswith(f"| [{name}]({name}.md)")]
        assert line.endswith(f"| {rule['labels']['severity']} |")


@pytest.mark.parametrize("name", RULES)
def test_a_page_answers_every_question(name: str) -> None:
    text = (RUNBOOK / f"{name}.md").read_text("utf-8")
    assert text.startswith(f"# {name}\n\n**{RULES[name]['labels']['severity'].capitalize()}.**")
    assert re.findall(r"^## (.+)$", text, re.MULTILINE) == SECTIONS


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.stem)
def test_links_lead_somewhere(page: Path) -> None:
    for target in LINK.findall(page.read_text("utf-8")):
        assert (page.parent / target).is_file(), target


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.stem)
def test_make_commands_exist(page: Path) -> None:
    makefile = (ROOT / "Makefile").read_text("utf-8")
    for target in re.findall(r"`make ([a-z-]+)|^\s*make ([a-z-]+)", page.read_text("utf-8"), re.M):
        assert re.search(rf"^{''.join(target)}:", makefile, re.MULTILINE), target
