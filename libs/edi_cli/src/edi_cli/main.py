"""The edi command. Exit code 0 means fine, 1 a problem in the file, 2 a problem with the call."""

import argparse
import io
import json
import sys
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from edi_cli import views
from edi_core import (
    DEFAULT_RULES,
    AcknowledgementError,
    Directory,
    EdifactSyntaxError,
    Interchange,
    Issue,
    RuleSettings,
    Segment,
    Severity,
    acknowledge,
    check_business_rules,
    load_directory,
    parse,
    read_header,
    read_ordered_quantities,
    read_rule_settings,
    serialize,
    sound_part,
    validate,
)
from edi_core.charsets import PYTHON_CODECS

OK, BAD_FILE, BAD_CALL = 0, 1, 2
SHOWN = 100  # characters of a faulty segment to print


class CallError(Exception):
    """The command can't run as asked, for example because a file is missing."""


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the command and return its exit code."""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")  # Windows would fail on names like Łódź
    options = _parser().parse_args(arguments)
    try:
        code: int = options.run(options)
    except CallError as error:
        print(f"edi: {error}", file=sys.stderr)
        return BAD_CALL
    except BrokenPipeError:  # the reader, such as `head`, has seen enough
        return OK
    return code


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="edi", description="Read, check, explain and answer EDIFACT files."
    )
    parser.add_argument(
        "--specs", type=Path, help="the specs folder (default: found from the current folder)"
    )
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    def command(name: str, run: object, text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=text, description=text)
        sub.add_argument("file", metavar="FILE")  # kept as typed, to repeat it in messages
        sub.set_defaults(run=run)
        return sub

    command("explain", _explain, "name every value in plain words")
    check = command("validate", _validate, "list every problem; the exit code is 1 if there is one")
    answer = command("ack", _ack, "write the CONTRL answer to a file")
    command("pretty", _pretty, "show one segment per line, indented by group")
    command("parse", _parse, "show the file as JSON")

    for sub in (check, answer):
        sub.add_argument("--rules", type=Path, help="a partner's rules.yaml")
        sub.add_argument("--order", type=Path, help="the order that a despatch advice belongs to")
    answer.add_argument("-o", "--output", type=Path, help="write to a file, not to the screen")
    answer.add_argument("--reference", help="control reference of the answer (default: the time)")
    return parser


# --- Commands -------------------------------------------------------------------------------


def _parse(options: argparse.Namespace) -> int:
    data = _read(Path(options.file))
    tree = _tree_or_report(data, options.file)
    if tree is None:
        return BAD_FILE
    print(json.dumps(views.as_json(tree), ensure_ascii=False, indent=2))
    return OK


def _pretty(options: argparse.Namespace) -> int:
    tree = _tree_or_report(_read(Path(options.file)), options.file)
    if tree is None:
        return BAD_FILE
    print("\n".join(views.pretty(tree, _directory(options))))
    return OK


def _explain(options: argparse.Namespace) -> int:
    tree = _tree_or_report(_read(Path(options.file)), options.file)
    if tree is None:
        return BAD_FILE
    print("\n".join(views.explain(tree, _directory(options))).rstrip("\n"))
    return OK


def _validate(options: argparse.Namespace) -> int:
    data = _read(Path(options.file))
    _, issues = _examine(data, options, _directory(options))
    for issue in issues:
        _report(issue, data, options.file)
    errors = sum(issue.severity is Severity.ERROR for issue in issues)
    warnings = len(issues) - errors
    counts = [_count(errors, "error")] if errors else []
    counts += [_count(warnings, "warning")] if warnings else []
    print(f"{options.file}: {'invalid' if errors else 'valid'}{_in_brackets(counts)}")
    return BAD_FILE if errors else OK


def _ack(options: argparse.Namespace) -> int:
    directory = _directory(options)
    data = _read(Path(options.file))
    subject, issues = _examine(data, options, directory)
    now = datetime.now()
    reference = options.reference or now.strftime("%y%m%d%H%M%S")
    if subject is None:
        print(f"{options.file}: no answer is possible, its UNB can't be read", file=sys.stderr)
        return BAD_FILE
    try:
        answer = acknowledge(subject, issues, directory, reference, now)
    except AcknowledgementError as error:
        print(f"{options.file}: {error}", file=sys.stderr)
        return BAD_FILE
    if answer is None:
        print(f"{options.file}: CONTRL is never answered with CONTRL", file=sys.stderr)
        return OK
    text = serialize(answer, line_breaks=True)
    if options.output:
        try:
            options.output.write_bytes(text)
        except OSError as error:
            raise CallError(f"can't write {options.output}: {error.strerror}") from error
    else:
        print(text.decode(PYTHON_CODECS[answer.charset]), end="")
    return OK


# --- Shared steps ---------------------------------------------------------------------------


def _examine(
    data: bytes, options: argparse.Namespace, directory: Directory
) -> tuple[Interchange | Segment | None, tuple[Issue, ...]]:
    """Read and check a file, with the same verdict as the processor."""
    settings = _rules(options.rules)
    ordered = _ordered(options.order, directory)
    try:
        tree = parse(data)
    except EdifactSyntaxError as error:
        return read_header(data), (error.issue,)
    issues = validate(tree, directory)
    if sound := sound_part(tree, issues, directory):
        issues += check_business_rules(sound, directory, settings, date.today(), ordered)
    return tree, tuple(sorted(issues, key=lambda issue: issue.position.segment))


def _tree_or_report(data: bytes, file: str) -> Interchange | None:
    try:
        return parse(data)
    except EdifactSyntaxError as error:
        _report(error.issue, data, file, to_stderr=True)
        return None


def _report(issue: Issue, data: bytes, file: str, to_stderr: bool = False) -> None:
    header = read_header(data)
    codec = PYTHON_CODECS[header.value(1)] if header else "latin-1"
    start = data[issue.position.offset : issue.position.offset + SHOWN]
    source = start.decode(codec, "replace").splitlines()
    for line in views.describe_issue(issue, file, source[0] if source else ""):
        print(line, file=sys.stderr if to_stderr else sys.stdout)


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as error:
        raise CallError(f"can't read {path}: {error.strerror}") from error


def _rules(path: Path | None) -> RuleSettings:
    if path is None:
        return DEFAULT_RULES
    try:
        return read_rule_settings(_read(path).decode("utf-8"))
    except ValueError as error:
        raise CallError(f"{path}: {error}") from error


def _ordered(path: Path | None, directory: Directory) -> dict[str, dict[str, Decimal]]:
    if path is None:
        return {}
    try:
        return read_ordered_quantities(parse(_read(path)), directory)
    except EdifactSyntaxError as error:
        raise CallError(f"{path}: {error}") from error


def _directory(options: argparse.Namespace) -> Directory:
    """The rules: from --specs, or from the nearest specs folder above here or the program."""
    starts = [Path.cwd(), Path(__file__).resolve().parent]
    found = (parent / "specs" for start in starts for parent in (start, *start.parents))
    folder = options.specs or next((f for f in found if (f / "d96a").is_dir()), None)
    if folder is None or not (folder / "d96a").is_dir():
        raise CallError("can't find the specs folder; name it with --specs")
    return load_directory(folder)


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _in_brackets(parts: list[str]) -> str:
    return f" ({', '.join(parts)})" if parts else ""
