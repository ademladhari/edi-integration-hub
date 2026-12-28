"""What the services that check EDIFACT have in common: numbers, rules and how errors are saved."""

from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from edi_core import DEFAULT_RULES, Issue, RuleSettings, read_rule_settings
from hub_common.models import control_references
from hub_common.text import storable


async def next_reference(session: AsyncSession) -> str:
    """A control reference that no file of ours has used. A rollback leaves a gap, which is fine."""
    number = await session.scalar(select(control_references.next_value()))
    return f"H{number:08d}"


def partner_rules(mappings: Path, partner: str) -> RuleSettings:
    """Read again for every file. Raises ValueError if somebody made a mistake in them."""
    path = mappings / "partners" / partner / "rules.yaml"
    return read_rule_settings(path.read_text("utf-8")) if path.exists() else DEFAULT_RULES


def issue_as_json(issue: Issue) -> dict[str, Any]:
    """What the dashboard needs to show the error and to find the place in the file."""
    return {
        "code": issue.code,
        "message": storable(issue.message),
        "severity": issue.severity,
        "tag": issue.tag,
        "segment": issue.position.segment,
        "line": issue.position.line,
        "offset": issue.position.offset,
        "element": issue.element,
        "component": issue.component,
        "after": issue.after,
    }
