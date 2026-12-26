"""The trading partners. Each has a folder in mappings/partners with a partner.yaml."""

from dataclasses import dataclass
from pathlib import Path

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


def read_partners(mappings: Path) -> list[PartnerFolder]:
    """Every partner that has a folder, so adding a partner needs no change in the code."""
    found = []
    for file in sorted((mappings / "partners").glob("*/partner.yaml")):
        content = yaml.safe_load(file.read_text("utf-8"))
        folder = file.parent
        found.append(
            PartnerFolder(folder.name, content["name"], content.get("active", True), folder)
        )
    return found


async def save_partners(session: AsyncSession, partners: list[PartnerFolder]) -> None:
    """Copy the partners to the database. Partners without a folder stay, but become inactive."""
    known = [partner.id for partner in partners]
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
