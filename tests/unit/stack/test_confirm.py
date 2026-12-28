"""The helper that answers our order responses, as a partner's system does."""

from datetime import datetime
from pathlib import Path

import pytest

from confirm import answer
from edi_core import load_directory, parse, read_verdict, validate

ROOT = Path(__file__).parents[3]
OURS = ROOT / "tests" / "golden" / "partner-a" / "ordrsp-accepted.edi"


@pytest.mark.parametrize("refuse", [False, True])
def test_the_answer_is_a_valid_contrl_about_our_file(refuse: bool) -> None:
    directory = load_directory(ROOT / "specs")
    file = parse(answer(OURS.read_bytes(), directory, datetime(2026, 12, 26, 10), refuse))
    assert validate(file, directory) == ()
    verdict = read_verdict(file.messages[0], directory)
    assert (verdict.reference, verdict.accepted) == ("H00000007", not refuse)
    assert bool(verdict.reasons) == refuse
    assert len(file.header.value(5)) <= 14
