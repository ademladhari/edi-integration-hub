"""The edi command, run on the sample files."""

import json
import re
from datetime import datetime
from pathlib import Path

import pytest

from edi_cli import main as cli
from edi_core import Directory, load_directory, parse, validate

ROOT = Path(__file__).parents[3]
SAMPLES = ROOT / "tests" / "samples"
ORDER = SAMPLES / "valid" / "messages" / "orders.edi"
DESPATCH = SAMPLES / "valid" / "messages" / "desadv.edi"
BAD_NUMBER = SAMPLES / "invalid" / "structure" / "letters-in-number.edi"
TOO_MUCH = SAMPLES / "invalid" / "business" / "despatched-too-much.edi"


class Result:
    def __init__(self, code: int, out: str, err: str) -> None:
        self.code, self.out, self.err = code, out, err
        self.lines = out.splitlines()


@pytest.fixture
def edi(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> "Runner":
    monkeypatch.chdir(ROOT)
    return Runner(capsys)


class Runner:
    def __init__(self, capsys: pytest.CaptureFixture[str]) -> None:
        self.capsys = capsys

    def __call__(self, *arguments: str | Path) -> Result:
        code = cli.main([str(argument) for argument in arguments])
        captured = self.capsys.readouterr()
        return Result(code, captured.out, captured.err)


# --- explain and pretty ---------------------------------------------------------------------


def test_explain_names_values_and_codes(edi: Runner) -> None:
    result = edi("explain", ORDER)
    assert result.code == 0
    text = re.sub(r" {2,}", "  ", result.out)
    for expected in (
        "BGM  Beginning of message  (line 4)",
        "1001  Document/message name, coded  220  = Order",
        "1004  Document/message number  PO-2026-1001",
        "3035  Party qualifier  BY  = Buyer",
        "3042  Street and number/p.o. box  Lindenstraße 5",
        "6060  Quantity  500",
    ):
        assert expected in text


def test_explain_does_not_translate_codes_from_other_lists(edi: Runner, tmp_path: Path) -> None:
    file = tmp_path / "own-code.edi"
    file.write_bytes(ORDER.read_bytes().replace(b"BGM+220+", b"BGM+220::9+"))
    lines = [line.split() for line in edi("explain", file).lines]
    assert ["1001", "Document/message", "name,", "coded", "220"] in lines


def test_explain_marks_what_the_directory_does_not_know(edi: Runner, tmp_path: Path) -> None:
    file = tmp_path / "odd.edi"
    file.write_bytes(ORDER.read_bytes().replace(b"UNS+S'", b"XYZ+1'UNS+S:T+U'"))
    text = edi("explain", file).out
    assert "XYZ  not in the directory" in text
    assert text.count("(no official name)") == 3


def test_pretty_indents_lines_under_their_item(edi: Runner) -> None:
    result = edi("pretty", ORDER)
    assert result.code == 0
    assert result.lines[0].startswith(" 1  UNB+")
    assert result.lines[9:12] == [
        "10      LIN+1++9522000010014:EN'",
        "11        IMD+F++:::Whole milk 3.5%, 1 l carton'",
        "12        QTY+21:500:PCE'",
    ]
    assert result.lines[-1] == "24  UNZ+1+ORD0001'"


def test_pretty_shows_groups_and_files_with_problems(edi: Runner) -> None:
    groups = edi("pretty", SAMPLES / "valid" / "envelope" / "two-groups.edi").lines
    assert [line[4:] for line in groups[1:3]] == [
        "  UNG+ORDERS+SALES+PURCHASING+261225:1200+GRP1+UN+D:96A'",
        "    UNH+1+ORDERS:D:96A:UN'",
    ]
    assert groups[-2][4:] == "  UNE+1+GRP2'"
    folder = SAMPLES / "invalid"
    unknown_type = edi("pretty", folder / "structure" / "unsupported-message.edi")
    assert unknown_type.code == 0
    wrong_order = edi("pretty", folder / "structure" / "wrong-order.edi")
    assert "      BGM+220+PO-2026-1001+9'" in [line[2:] for line in wrong_order.lines]


# --- parse ----------------------------------------------------------------------------------


def test_parse_gives_the_whole_tree_as_json(edi: Runner) -> None:
    result = edi("parse", ORDER)
    tree = json.loads(result.out)
    assert (result.code, tree["charset"], tree["service_chars"]["release"]) == (0, "UNOC", "?")
    (message,) = tree["content"]
    assert message["header"]["elements"][1] == ["ORDERS", "D", "96A", "UN"]
    assert message["body"][0] == {
        "tag": "BGM",
        "elements": [["220"], ["PO-2026-1001"], ["9"]],
        "position": {"segment": 3, "line": 4, "offset": 99},
    }
    assert "Müller Molkerei AG" in result.out


def test_parse_shows_groups_and_missing_trailers(edi: Runner) -> None:
    groups = json.loads(edi("parse", SAMPLES / "valid" / "envelope" / "two-groups.edi").out)
    assert [len(group["messages"]) for group in groups["content"]] == [2, 1]
    folder = SAMPLES / "invalid" / "envelope"
    cut = json.loads(edi("parse", folder / "interchange-trailer-missing.edi").out)
    assert cut["trailer"] is None


# --- validate -------------------------------------------------------------------------------


def test_validate_accepts_a_valid_file(edi: Runner) -> None:
    result = edi("validate", ORDER)
    assert (result.code, result.lines) == (0, [f"{ORDER}: valid"])


def test_validate_shows_line_place_and_segment(edi: Runner) -> None:
    result = edi("validate", BAD_NUMBER)
    assert result.code == 1
    assert result.lines == [
        f"{BAD_NUMBER}:13: error: QTY Quantity (6060) must be a number, not '5OO'",
        "    INVALID_TYPE at segment 12, element 1, component 2",
        "    QTY+21:5OO:PCE'",
        f"{BAD_NUMBER}: invalid (1 error)",
    ]


@pytest.mark.parametrize("folder", ["envelope", "structure", "business"])
def test_validate_finds_every_broken_sample(folder: str, edi: Runner) -> None:
    for path in sorted((SAMPLES / "invalid" / folder).glob("*.edi")):
        assert edi("validate", "--order", ORDER, path).code == 1, path.name


def test_validate_uses_partner_rules_and_the_order(edi: Runner) -> None:
    assert edi("validate", TOO_MUCH).code == 0  # without the order, nobody can tell
    assert edi("validate", "--order", ORDER, TOO_MUCH).code == 1
    rules = ROOT / "mappings" / "partners" / "partner-b" / "rules.yaml"
    result = edi("validate", "--order", ORDER, "--rules", rules, TOO_MUCH)
    assert (result.code, result.lines[-1]) == (0, f"{TOO_MUCH}: valid (1 warning)")


# --- ack ------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def directory() -> Directory:
    return load_directory(ROOT / "specs")


def test_validate_checks_the_meaning_of_the_messages_beside_a_broken_one(
    edi: Runner, tmp_path: Path
) -> None:
    file = tmp_path / "two.edi"
    file.write_bytes(broken_and_wrong())
    result = edi("validate", file)
    assert result.code == 1
    assert "INVALID_TYPE" in result.out
    assert "WRONG_LINE_TOTAL" in result.out


def broken_and_wrong() -> bytes:
    """Two orders: one has letters in a number, the other a wrong total."""
    data = ORDER.read_bytes()
    start, end = data.index(b"UNH+"), data.index(b"UNZ+")
    order = data[start:end]
    broken = order.replace(b"QTY+21:500", b"QTY+21:5OO")
    wrong = order.replace(b"MOA+79:703.00", b"MOA+79:999.00")
    wrong = wrong.replace(b"UNH+1+", b"UNH+2+").replace(b"UNT+22+1'", b"UNT+22+2'")
    return data[:start] + broken + wrong + data[end:].replace(b"UNZ+1+", b"UNZ+2+")


def test_ack_writes_a_valid_answer(edi: Runner, tmp_path: Path, directory: Directory) -> None:
    output = tmp_path / "answer.edi"
    result = edi("ack", ORDER, "-o", output)
    assert (result.code, result.out) == (0, "")
    answer = parse(output.read_bytes())
    assert validate(answer, directory) == ()
    assert answer.messages[0].body[0].value(4) == "7"
    datetime.strptime(answer.header.value(5), "%y%m%d%H%M%S")


def test_ack_prints_a_rejection(edi: Runner) -> None:
    result = edi("ack", "--reference", "R1", BAD_NUMBER)
    assert result.code == 0  # the answer could be written, which is what was asked
    assert result.lines[2:6] == [
        "UCI+ORD0001+9521000000018:14+9522000000022:14+7'",
        "UCM+1+ORDERS:D:96A:UN+4'",
        "UCS+11'",
        "UCD+37+2:2'",
    ]


def test_ack_says_why_there_is_no_answer(edi: Runner, tmp_path: Path) -> None:
    folder = SAMPLES / "invalid" / "envelope"
    no_header = edi("ack", folder / "interchange-header-missing.edi")
    assert (no_header.code, no_header.out) == (1, "")
    assert "its UNB can't be read" in no_header.err
    no_sender = edi("ack", folder / "interchange-sender-missing.edi")
    assert (no_sender.code, no_sender.out) == (1, "")
    assert "Interchange sender" in no_sender.err
    answer = tmp_path / "answer.edi"
    edi("ack", ORDER, "-o", answer)
    to_contrl = edi("ack", answer)
    assert (to_contrl.code, to_contrl.out) == (0, "")
    assert "never answered" in to_contrl.err


# --- Problems with the call -----------------------------------------------------------------


@pytest.mark.parametrize("command", ["parse", "pretty", "explain"])
def test_unreadable_files_are_explained_on_stderr(command: str, edi: Runner) -> None:
    result = edi(command, SAMPLES / "invalid" / "envelope" / "segment-outside-message.edi")
    assert (result.code, result.out) == (1, "")
    assert "BGM is outside any message" in result.err


def test_problems_with_the_call_give_exit_code_2(
    edi: Runner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = edi("validate", tmp_path / "missing.edi")
    assert (missing.code, missing.out) == (2, "")
    assert "can't read" in missing.err
    rules = tmp_path / "rules.yaml"
    rules.write_text("rules: {typo: off}")
    assert "unknown rules: typo" in edi("validate", "--rules", rules, ORDER).err
    not_an_order = SAMPLES / "invalid" / "envelope" / "interchange-header-missing.edi"
    assert edi("validate", "--order", not_an_order, DESPATCH).code == 2
    assert edi("ack", ORDER, "-o", tmp_path / "no" / "folder.edi").code == 2
    assert "--specs" in edi("--specs", tmp_path, "validate", ORDER).err
    with pytest.raises(SystemExit) as usage:
        edi("frobnicate", ORDER)
    assert usage.value.code == 2


def test_the_specs_are_found_from_any_folder(
    edi: Runner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert edi("validate", ORDER).code == 0


# --- README ---------------------------------------------------------------------------------


def test_the_readme_examples_show_the_real_output(edi: Runner) -> None:
    readme = (ROOT / "README.md").read_text("utf-8")
    examples = re.findall(r"```console\n\$ uv run edi (.+?)\n(.*?)```", readme, re.DOTALL)
    assert len(examples) == 4
    for arguments, shown in examples:
        real = hide_time(edi(*arguments.split()).out)
        assert shown.strip(), arguments
        for part in shown.split("...\n"):
            assert part in real, arguments


def hide_time(text: str) -> str:
    """The answer's date and time change with every run."""
    return re.sub(r"\+\d{6}:\d{4}\+ANSWER1", "+261226:0030+ANSWER1", text)
