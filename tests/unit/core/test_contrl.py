"""The answers partners get. Expected texts were checked by hand against the CONTRL rules."""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from edi_core import (
    DEFAULT_RULES,
    AcknowledgementError,
    Directory,
    EdifactSyntaxError,
    Interchange,
    Issue,
    Segment,
    acknowledge,
    check_business_rules,
    parse,
    read_header,
    read_ordered_quantities,
    read_rule_settings,
    read_verdict,
    serialize,
    validate,
)

SAMPLES = Path(__file__).parents[2] / "samples"
NOW = datetime(2026, 12, 25, 14, 5)
ORDER = (SAMPLES / "valid" / "messages" / "orders.edi").read_bytes()
DESPATCH = (SAMPLES / "valid" / "messages" / "desadv.edi").read_bytes()
UCI = "UCI+ORD0001+9521000000018:14+9522000000022:14"
UCM = "UCM+1+ORDERS:D:96A:UN"


def examine(data: bytes, directory: Directory) -> tuple[Interchange | Segment, tuple[Issue, ...]]:
    """What the processor will do: read, validate, then check the business rules."""
    try:
        tree = parse(data)
    except EdifactSyntaxError as error:
        header = read_header(data)
        assert header is not None
        return header, (error.issue,)
    ordered: dict[str, dict[str, Decimal]] = read_ordered_quantities(parse(ORDER), directory)
    issues = validate(tree, directory) or check_business_rules(
        tree, directory, DEFAULT_RULES, date(2026, 12, 25), ordered
    )
    return tree, issues


def answer_to(data: bytes, directory: Directory) -> str:
    """The answer's text between UNH and UNT."""
    subject, issues = examine(data, directory)
    answer = acknowledge(subject, issues, directory, "ACK1", NOW)
    assert answer is not None
    text = serialize(answer).decode("latin-1")
    return text.split("CONTRL:D:3:UN'")[1].split("UNT+")[0]


def sample(name: str) -> bytes:
    return (SAMPLES / "invalid" / f"{name}.edi").read_bytes()


# --- Accepting ------------------------------------------------------------------------------


def test_a_valid_order_is_accepted(directory: Directory) -> None:
    answer = acknowledge(parse(ORDER), (), directory, "ACK1", NOW)
    assert answer is not None
    assert serialize(answer).decode() == (
        "UNB+UNOC:3+9522000000022:14+9521000000018:14+261225:1405+ACK1'"
        "UNH+1+CONTRL:D:3:UN'"
        "UCI+ORD0001+9521000000018:14+9522000000022:14+7'"
        "UNT+3+1'UNZ+1+ACK1'"
    )


def test_warnings_do_not_reject(directory: Directory) -> None:
    tree = parse(sample("business/order-line-total"))
    settings = read_rule_settings("rules: {line-total: warning}")
    issues = check_business_rules(tree, directory, settings, date(2026, 12, 25))
    assert len(issues) == 1
    answer = acknowledge(tree, issues, directory, "ACK1", NOW)
    assert answer is not None
    assert [segment.tag for segment in answer.messages[0].body] == ["UCI"]
    assert answer.messages[0].body[0].value(4) == "7"


# --- Rejecting ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        # A value: segment 11 of the message, element 2 (the tag is 1), component 2.
        ("structure/letters-in-number", f"{UCI}+7'{UCM}+4'UCS+11'UCD+37+2:2'"),
        # A simple element has no component position.
        ("structure/value-too-long", f"{UCI}+7'{UCM}+4'UCS+2'UCD+39+3'"),
        # A whole segment: the code stands in UCS itself.
        ("structure/wrong-order", f"{UCI}+7'{UCM}+4'UCS+3+15'"),
        # A gap: 18 is the last segment before the missing UNS.
        ("structure/missing-segment", f"{UCI}+7'{UCM}+4'UCS+18+13'"),
        # UNH and UNT problems belong to UCM.
        (
            "structure/unsupported-version",
            f"{UCI}+7'UCM+1+ORDERS:D:01B:UN+4+17+UNH+3'",
        ),
        # UNB and UNZ problems reject the whole file.
        ("structure/value-too-short", f"{UCI}+4+40+UNB+5:2'"),
        ("business/file-date-not-real", f"{UCI}+4+12+UNB+5:1'"),
        ("business/duplicate-line-number", f"{UCI}+7'{UCM}+4'UCS+14'UCD+26+2'"),
    ],
)
def test_errors_are_reported_at_their_level(name: str, expected: str, directory: Directory) -> None:
    assert answer_to(sample(name), directory) == expected


def test_only_the_bad_message_of_a_file_is_rejected(directory: Directory) -> None:
    lines = ORDER.decode("latin-1").splitlines(keepends=True)
    second = "".join(lines[2:-1]).replace("UNH+1+", "UNH+2+").replace("UNT+22+1'", "UNT+22+2'")
    second = second.replace("QTY+21:500", "QTY+ABC:5OO")
    data = "".join(lines[:-1]) + second + "UNZ+2+ORD0001'"
    assert answer_to(data.encode("latin-1"), directory) == (
        f"{UCI}+7'UCM+2+ORDERS:D:96A:UN+4'UCS+11'UCD+12+2:1'UCD+37+2:2'"
    )


def test_two_gaps_at_one_place_get_a_ucs_each(directory: Directory) -> None:
    data = b"UNB+UNOC:3+A+B+261225:1200+R1'UNH+1+ORDERS:D:96A:UN'BGM'UNT+3+1'UNZ+1+R1'"
    assert answer_to(data, directory) == f"UCI+R1+A+B+7'{UCM}+4'UCS+2+13'UCS+2+13'"


def test_a_message_that_is_cut_off_names_its_last_segment(directory: Directory) -> None:
    data = b"UNB+UNOC:3+A+B+261225:1200+R1'UNH+1+ORDERS:D:96A:UN'BGM'DTM+137'UNZ+1+R1'"
    assert answer_to(data, directory) == f"UCI+R1+A+B+7'{UCM}+4+13+UNT'UCS+3+13'"


def test_groups_are_answered_with_ucf(directory: Directory) -> None:
    body = ORDER.decode("latin-1").splitlines()
    message = "".join(body[2:-1])
    group = "UNG+ORDERS+SALES+BUYING+261225:1200+{}+UN+D:96A'"
    data = (
        (
            f"UNA:+.? 'UNB+UNOC:3+A+B+261225:1200+R1'"
            f"{group.format('G1')}{message}UNE+1+G1'"
            f"{group.format('G2')}{message}UNE+2+G2'".replace("UNH+1+", "UNH+2+", 1).replace(
                "UNT+22+1'", "UNT+22+2'", 1
            )
            + f"{group.format('G3')}{message.replace('QTY+21', 'QTY+QQQ', 1)}UNE+1+G3'UNZ+3+R1'"
        )
        .replace("UNH+1+", "UNH+3+", 1)
        .replace("UNT+22+1'", "UNT+22+3'", 1)
    )
    assert answer_to(data.encode("latin-1"), directory) == (
        "UCI+R1+A+B+7'"
        "UCF+G2+SALES+BUYING+4+29+UNE+2'"
        f"UCF+G3+SALES+BUYING+7'{UCM}+4'UCS+11'UCD+12+2:1'"
    )


def test_a_message_without_a_reference_rejects_the_file(directory: Directory) -> None:
    """UCM must repeat the message reference, so there is no valid UCM for this one."""
    data = ORDER.replace(b"UNH+1+", b"UNH++")
    assert answer_to(data, directory) == f"{UCI}+4+13+UNH+2'"


def test_a_group_without_a_reference_rejects_the_file(directory: Directory) -> None:
    text = answer_to(sample("envelope/group-reference-missing"), directory)
    assert text.startswith("UCI+REF0001+PARTNER-A+EDI-HUB+4+13+UNG+6'UCF+GRP2")


def test_mixed_groups_and_messages_reject_the_file(directory: Directory) -> None:
    text = answer_to(sample("envelope/groups-and-messages-mixed"), directory)
    assert text == "UCI+REF0001+PARTNER-A+EDI-HUB+4+30+UNB'"


def test_an_unreadable_file_is_answered_if_its_header_is_readable(directory: Directory) -> None:
    assert answer_to(ORDER[:-1].rstrip(b"'\n"), directory) == f"{UCI}+4+13'"
    assert answer_to(sample("envelope/interchange-second-in-file"), directory) == (
        "UCI+REF0001+PARTNER-A+EDI-HUB+4+33+UNB'"
    )


def test_no_more_errors_than_contrl_has_room_for(directory: Directory) -> None:
    bad = b"QTY+QQQ:1'"
    data = ORDER.replace(b"UNS+S'", bad * 1200 + b"UNS+S'").replace(b"UNT+22+", b"UNT+1222+")
    assert answer_to(data, directory).count("UCS+") == 999


# --- Every sample ---------------------------------------------------------------------------

UNANSWERABLE = {
    "interchange-header-missing",
    "interchange-sender-missing",
    "interchange-recipient-missing",
    "interchange-reference-missing",
}


@pytest.mark.parametrize("path", sorted(SAMPLES.rglob("*.edi")), ids=lambda path: path.stem)
def test_every_answer_is_a_valid_message(path: Path, directory: Directory) -> None:
    if path.stem in UNANSWERABLE:
        return  # covered below
    subject, issues = examine(path.read_bytes(), directory)
    answer = acknowledge(subject, issues, directory, "ACK1", NOW)
    assert answer is not None
    assert validate(parse(serialize(answer)), directory) == ()
    actions = [
        s.value(4 if s.tag == "UCI" else 3)
        for s in answer.messages[0].body
        if s.tag in ("UCI", "UCM")
    ]
    assert ("4" in actions) == bool(issues)


# --- When there is no answer ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "problem"),
    [
        ("interchange-sender-missing", "Interchange sender"),
        ("interchange-recipient-missing", "Interchange recipient"),
        ("interchange-reference-missing", "Interchange control reference"),
    ],
)
def test_values_that_must_be_repeated_have_to_be_there(
    name: str, problem: str, directory: Directory
) -> None:
    subject, issues = examine(sample(f"envelope/{name}"), directory)
    with pytest.raises(AcknowledgementError, match=problem):
        acknowledge(subject, issues, directory, "ACK1", NOW)


def test_a_file_without_a_readable_header_has_no_header() -> None:
    assert read_header(sample("envelope/interchange-header-missing")) is None
    assert read_header(b"") is None


def test_contrl_is_never_answered_with_contrl(directory: Directory) -> None:
    answer = acknowledge(parse(ORDER), (), directory, "ACK1", NOW)
    assert answer is not None
    assert acknowledge(answer, (), directory, "ACK2", NOW) is None
    # Broken ones neither, also next to other messages.
    contrl = b"UNH+2+CONTRL:D:3:UN'UNT+2+2'"
    data = ORDER.replace(b"UNZ+1+", contrl + b"UNZ+2+")
    assert answer_to(data, directory) == f"{UCI}+7'"


# --- The answer's own header ----------------------------------------------------------------


def test_routing_addresses_and_test_flag_carry_over(directory: Directory) -> None:
    old = b"9521000000018:14+9522000000022:14+261225:0930+ORD0001'"
    new = b"9521000000018:14:DEPT7+9522000000022:14+261225:0930+ORD0001++++++1'"
    answer = acknowledge(parse(ORDER.replace(old, new, 1)), (), directory, "ACK1", NOW)
    assert answer is not None
    assert serialize(answer).decode().split("'")[0] == (
        "UNB+UNOC:3+9522000000022:14+9521000000018:14:DEPT7+261225:1405+ACK1++++++1"
    )


def test_a_reference_that_is_too_long_is_refused(directory: Directory) -> None:
    with pytest.raises(AcknowledgementError, match="15 characters"):
        acknowledge(parse(ORDER), (), directory, "A" * 15, NOW)


# --- What partners say about our files ------------------------------------------------------


def verdict_on(text: str, directory: Directory) -> tuple[str, bool, tuple[str, ...]]:
    """Read a CONTRL with these segments between UNH and UNT."""
    count = text.count("'") + 2
    file = parse(
        b"UNB+UNOC:3+9521000000018:14+9522000000022:14+261225:1405+C1'UNH+1+CONTRL:D:3:UN'"
        + text.encode()
        + f"UNT+{count}+1'UNZ+1+C1'".encode()
    )
    assert validate(file, directory) == ()
    verdict = read_verdict(file.messages[0], directory)
    return verdict.reference, verdict.accepted, verdict.reasons


OURS = "UCI+H00000007+9522000000022:14+9521000000018:14"


@pytest.mark.parametrize("action", ["1", "2", "5", "7", "8"])
def test_a_confirmation_is_read(action: str, directory: Directory) -> None:
    """Partners use different codes for yes, also those that our own answers never contain."""
    assert verdict_on(f"{OURS}+{action}'", directory) == ("H00000007", True, ())


@pytest.mark.parametrize("action", ["3", "4", "6"])
def test_a_refusal_of_the_whole_file_is_read(action: str, directory: Directory) -> None:
    assert verdict_on(f"{OURS}+{action}+23+UNB+2:1'", directory) == (
        *("H00000007", False),
        ("Unknown Interchange sender",),
    )


def test_a_refusal_of_the_message_is_read_with_its_reasons(directory: Directory) -> None:
    """The file as such is fine (7), but not the message in it (4)."""
    text = f"{OURS}+7'UCM+1+ORDRSP:D:96A:UN+4'UCS+5+13'UCS+9'UCD+12+4:1'"
    assert verdict_on(text, directory) == (
        *("H00000007", False),
        ("Missing (segment 5)", "Invalid value (segment 9, element 4)"),
    )


def test_a_refusal_of_a_group_is_read(directory: Directory) -> None:
    text = f"{OURS}+7'UCF+1+9522000000022:14+9521000000018:14+4'"
    assert verdict_on(text, directory)[1] is False


def test_our_own_answers_can_be_read_back(directory: Directory) -> None:
    for data, accepted in ((ORDER, True), (sample("business/order-line-amount"), False)):
        subject, issues = examine(data, directory)
        made = acknowledge(subject, issues, directory, "ACK1", NOW)
        assert made is not None
        verdict = read_verdict(made.messages[0], directory)
        assert (verdict.accepted, bool(verdict.reasons)) == (accepted, not accepted)
        assert verdict.reference == parse(data).header.value(5)
