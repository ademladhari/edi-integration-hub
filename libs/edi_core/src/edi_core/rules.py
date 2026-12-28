"""Runs the business rules with the settings of one partner.

A partner's rules.yaml only names what differs from the defaults:

    rules:
      line-amount: {level: warning, tolerance: 0.05}
      despatched-quantity: off

Every rule is on and rejects the message unless the file says otherwise.
"""

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from typing import Any

import yaml

from edi_core import checks
from edi_core.checks import Context, Settings
from edi_core.errors import Issue, Severity
from edi_core.specs import Directory
from edi_core.structure import Group, group_segments
from edi_core.tree import Interchange, Message

type Check = Callable[[Group, Settings, Context], Iterator[Issue]]

MAX_SETTING = 1_000_000  # far beyond any sensible tolerance or number of days
ENVELOPE_DATE = "YYMMDD"
ENVELOPE_DATE_TIME = "YYMMDDHHMM"


@dataclass(frozen=True, slots=True)
class Rule:
    """One check, with the settings it takes and their defaults."""

    check: Check
    defaults: Settings


def _rule(check: Check, **defaults: str) -> Rule:
    return Rule(check, MappingProxyType({key: Decimal(text) for key, text in defaults.items()}))


RULES: Mapping[str, Rule] = MappingProxyType(
    {
        "line-amount": _rule(checks.check_line_amounts, tolerance="0.01"),
        "line-total": _rule(checks.check_line_total, tolerance="0.01"),
        "tax-amount": _rule(checks.check_tax_amounts, tolerance="0.01"),
        "invoice-total": _rule(checks.check_invoice_total, tolerance="0.01"),
        "dates": _rule(checks.check_dates, max_days_ahead="365"),
        "gtin-check-digit": _rule(checks.check_gtins),
        "gln-check-digit": _rule(checks.check_glns),
        "duplicate-line-number": _rule(checks.check_line_numbers),
        "despatched-quantity": _rule(checks.check_despatched_quantities, tolerance_percent="0"),
    }
)


@dataclass(frozen=True, slots=True)
class RuleSetting:
    """How one partner uses one rule."""

    severity: Severity | None
    """None switches the rule off."""
    values: Settings


type RuleSettings = Mapping[str, RuleSetting]

DEFAULT_RULES: RuleSettings = MappingProxyType(
    {name: RuleSetting(Severity.ERROR, rule.defaults) for name, rule in RULES.items()}
)


def read_rule_settings(text: str) -> RuleSettings:
    """Read a partner's rules.yaml. Raises ValueError on anything it doesn't know.

    A misspelled rule must not pass silently: the partner would believe it is switched off.
    """
    try:
        content = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise ValueError(f"the rules file is not valid YAML: {error}") from error
    if not isinstance(content, dict) or content.keys() != {"rules"}:
        raise ValueError("the rules file must hold one key, 'rules'")
    chosen = content["rules"] or {}
    if not isinstance(chosen, dict):
        raise ValueError("'rules' must map rule names to settings")
    if unknown := chosen.keys() - RULES.keys():
        raise ValueError(f"unknown rules: {', '.join(sorted(map(str, unknown)))}")
    settings = {name: _read_setting(name, value) for name, value in chosen.items()}
    return MappingProxyType({**DEFAULT_RULES, **settings})


def _read_setting(name: str, value: Any) -> RuleSetting:
    options = dict(value) if isinstance(value, dict) else {"level": value}
    level = options.pop("level", "error")
    defaults = RULES[name].defaults
    if unknown := options.keys() - defaults.keys():
        raise ValueError(f"{name} has no setting {', '.join(sorted(map(str, unknown)))}")
    values = {key: _read_number(name, key, option) for key, option in options.items()}
    merged = MappingProxyType({**defaults, **values})
    if level is False or level == "off":  # YAML itself reads a bare off as false
        return RuleSetting(None, merged)
    if level not in tuple(Severity):
        raise ValueError(f"{name} has level {level!r}, but it must be error, warning or off")
    return RuleSetting(Severity(level), merged)


def _read_number(name: str, key: str, option: Any) -> Decimal:
    try:
        number = Decimal(str(option))
    except InvalidOperation:
        number = Decimal("NaN")
    if not number.is_finite() or not 0 <= number <= MAX_SETTING:
        raise ValueError(
            f"{name} has {key} {option!r}, but it must be a number from 0 to {MAX_SETTING}"
        )
    return number


def check_business_rules(
    interchange: Interchange,
    directory: Directory,
    settings: RuleSettings,
    today: date,
    ordered: Mapping[str, Mapping[str, Decimal]] | None = None,
) -> tuple[Issue, ...]:
    """Every broken business rule, in file order. Meant for messages that `validate` accepts: see
    `sound_part` for a file in which only some are.

    `ordered` holds the open quantities of known orders, as `read_ordered_quantities` returns.
    Several despatch advices in one file share them.
    """
    still_open = {order: dict(items) for order, items in (ordered or {}).items()}
    context = Context(today, directory.codes["2379"], still_open)
    issues = list(_check_envelope(interchange, settings, context))
    for message in interchange.messages:
        if tree := arrange(message, directory):
            found: list[Issue] = []
            for name, rule in RULES.items():
                setting = settings[name]
                if setting.severity is not None:
                    broken = rule.check(tree, setting.values, context)
                    found += [replace(issue, severity=setting.severity) for issue in broken]
            issues += found
            if not any(issue.severity is Severity.ERROR for issue in found):
                _use_up(still_open, checks.despatched_quantities(tree))
    return tuple(sorted(issues, key=lambda issue: issue.position.segment))


def _use_up(
    still_open: dict[str, dict[str, Decimal]], despatched: Mapping[str, Mapping[str, Decimal]]
) -> None:
    """Take what an accepted message despatches off the open quantities."""
    for order, items in despatched.items():
        if order in still_open:
            for item, quantity in items.items():
                still_open[order][item] = still_open[order].get(item, Decimal(0)) - quantity


def read_ordered_quantities(
    interchange: Interchange, directory: Directory
) -> dict[str, dict[str, Decimal]]:
    """Order number to item to quantity, for every ORDERS message in the file."""
    return dict(
        checks.ordered_quantities(tree)
        for message in interchange.messages
        if message.header.value(2) == "ORDERS" and (tree := arrange(message, directory))
    )


def read_despatched_quantities(
    message: Message, directory: Directory
) -> dict[str, dict[str, Decimal]]:
    """Order number to item to quantity, for one DESADV message."""
    tree = arrange(message, directory)
    return checks.despatched_quantities(tree) if tree else {}


def arrange(message: Message, directory: Directory) -> Group | None:
    """The message sorted into its segment groups. None if its type isn't in the directory."""
    spec = directory.messages.get(message.header.value(2))
    return group_segments(message, spec.structure) if spec else None


def _check_envelope(
    interchange: Interchange, settings: RuleSettings, context: Context
) -> Iterator[Issue]:
    """The date and the location numbers in UNB."""
    header = interchange.header
    dates, glns = settings["dates"], settings["gln-check-digit"]
    if dates.severity is not None:
        day, time = header.value(4, 1), header.value(4, 2)
        pattern = ENVELOPE_DATE_TIME if time.strip() else ENVELOPE_DATE
        for issue in checks.check_date(header, (4, 1), day + time, pattern, dates.values, context):
            yield replace(issue, severity=dates.severity)
    if glns.severity is not None:
        for element in (2, 3):
            if header.value(element, 2) == checks.EAN_PARTNER:
                for issue in checks.check_gln(header, (element, 1)):
                    yield replace(issue, severity=glns.severity)
