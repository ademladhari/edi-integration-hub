"""The trading partners. Each has a folder in mappings/partners with a partner.yaml."""

from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from hub_common.models import Partner


@dataclass(frozen=True, slots=True)
class PartnerFolder:
    """What a partner's folder says about them."""

    id: str
    """The folder's name, which is also the SFTP account."""
    name: str
    active: bool
    path: Path
    silent_after_hours: float | None = None
    """How long this partner may send nothing before an alert says so. None: forever."""
    confirm_within_hours: float | None = None
    """How long they may take to confirm what we sent with a CONTRL. None: they never do."""


def read_partners(mappings: Path) -> tuple[list[PartnerFolder], dict[str, str]]:
    """Every partner that has a folder, so adding a partner needs no change in the code.

    A mistake in one folder must not stop the others. So the second result holds the folders that
    can't be used, and what is wrong with each.
    """
    found, broken = [], {}
    for file in sorted((mappings / "partners").glob("*/partner.yaml")):
        try:
            found.append(_read_partner(file))
        except (ValueError, OSError) as error:
            broken[file.parent.name] = f"partner.yaml: {error}"
    return found, broken


def _read_partner(file: Path) -> PartnerFolder:
    try:
        content = yaml.safe_load(file.read_text("utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as error:
        raise ValueError(f"it is not valid YAML: {error}") from error
    name = content.get("name") if isinstance(content, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise ValueError("it must hold a name")
    active = content.get("active", True)
    if not isinstance(active, bool):
        raise ValueError(f"active must be true or false, not {active!r}")
    silent, confirm = _hours(content, "silent_after_hours"), _hours(content, "confirm_within_hours")
    return PartnerFolder(file.parent.name, name, active, file.parent, silent, confirm)


def _hours(content: dict[str, Any], key: str) -> float | None:
    hours = content.get(key)
    if hours is not None and (
        isinstance(hours, bool) or not isinstance(hours, int | float) or not hours > 0
    ):
        raise ValueError(f"{key} must be a number above 0, not {hours!r}")
    return hours


async def save_partners(
    session: AsyncSession, partners: list[PartnerFolder], broken: Collection[str]
) -> None:
    """Copy the partners to the database. Partners without a folder stay, but become inactive.
    Those with a broken one stay as they are, because we can't tell what was meant."""
    known = [*(partner.id for partner in partners), *broken]
    await session.execute(
        Partner.__table__.update().where(Partner.id.not_in(known)).values(active=False)  # type: ignore[attr-defined]
    )
    for partner in partners:
        values = {"name": partner.name, "active": partner.active}
        await session.execute(
            insert(Partner)
            .values(id=partner.id, **values)
            .on_conflict_do_update(index_elements=[Partner.id], set_=values)
        )
