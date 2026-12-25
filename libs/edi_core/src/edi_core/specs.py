"""The official rules in memory: segments, their elements, code lists and message structures.

`load_directory` reads the YAML files in specs/. It is the only place in the library that opens
files.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

# libyaml parses the 6,000 codes many times faster than the pure Python loader.
_Loader: Any = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


@dataclass(frozen=True, slots=True)
class Format:
    """A value format such as an..35 (up to 35 characters) or n6 (exactly six digits)."""

    kind: str
    """a (letters), n (digits) or an (any characters)."""
    length: int
    fixed: bool

    @classmethod
    def from_text(cls, text: str) -> "Format":
        match = re.fullmatch(r"(an|a|n)(\.\.)?(\d+)", text)
        if match is None:
            raise ValueError(f"{text!r} is not a format")
        return cls(kind=match[1], length=int(match[3]), fixed=match[2] is None)


@dataclass(frozen=True, slots=True)
class ValueSpec:
    """One value: a simple element, or a component of a composite."""

    ref: str
    """Data element number, such as 1004."""
    name: str
    mandatory: bool
    format: Format


@dataclass(frozen=True, slots=True)
class ElementSpec:
    """One position in a segment."""

    ref: str
    name: str
    mandatory: bool
    composite: bool
    components: tuple[ValueSpec, ...]
    """A simple element has exactly one."""


@dataclass(frozen=True, slots=True)
class SegmentSpec:
    tag: str
    name: str
    elements: tuple[ElementSpec, ...]


@dataclass(frozen=True, slots=True)
class SegmentItem:
    """A segment at its place in a message structure."""

    tag: str
    mandatory: bool
    max: int


@dataclass(frozen=True, slots=True)
class GroupItem:
    """A segment group. Its first segment, the trigger, is what starts it."""

    number: int
    mandatory: bool
    max: int
    items: tuple["SegmentItem | GroupItem", ...]

    @property
    def tag(self) -> str:
        """The trigger's tag."""
        return self.items[0].tag


type Item = SegmentItem | GroupItem


@dataclass(frozen=True, slots=True)
class MessageSpec:
    """One message type, such as ORDERS D.96A."""

    name: str
    version: str
    release: str
    structure: tuple[Item, ...]


@dataclass(frozen=True, slots=True)
class Directory:
    """Everything the validator needs: a UN/EDIFACT directory, and the CONTRL message."""

    segments: Mapping[str, SegmentSpec]
    """Business segments and service segments (UNB, UNH, ...) together."""
    codes: Mapping[str, Mapping[str, str]]
    """Allowed codes and their names, per data element that has a list."""
    messages: Mapping[str, MessageSpec]


def load_directory(specs: Path, release: str = "d96a") -> Directory:
    """Read the specs folder: one generated directory, and the CONTRL message beside it."""
    folder = specs / release
    contrl = _read(specs / "syntax3" / "CONTRL.yaml")
    composites = _read(folder / "composites.yaml")
    service = _read(folder / "service.yaml") | contrl["segments"]
    segments = {tag: _segment(tag, entry, {}) for tag, entry in service.items()}
    for tag, entry in _read(folder / "segments.yaml").items():
        segments[tag] = _segment(tag, entry, composites)

    codes = {ref: MappingProxyType(names) for ref, names in _read(folder / "codes.yaml").items()}
    messages = {
        path.stem: MessageSpec(
            path.stem, "D", release[1:].upper(), _items(_read(path)["structure"])
        )
        for path in sorted((folder / "messages").glob("*.yaml"))
    }
    messages[contrl["message"]] = MessageSpec(
        contrl["message"], contrl["version"], contrl["release"], _items(contrl["structure"])
    )
    return Directory(
        segments=MappingProxyType(segments),
        codes=MappingProxyType(codes),
        messages=MappingProxyType(messages),
    )


def _read(path: Path) -> Any:
    return yaml.load(path.read_text(encoding="utf-8"), _Loader)


def _segment(tag: str, entry: Any, composites: Any) -> SegmentSpec:
    elements = []
    for row in entry["elements"]:
        composite = "format" not in row
        # Service segments list their components in place, the others refer to a composite.
        inside = row.get("components") or composites[row["ref"]]["components"] if composite else ()
        elements.append(
            ElementSpec(
                ref=row["ref"],
                name=row["name"],
                mandatory=row["status"] == "M",
                composite=composite,
                components=tuple(_value(part) for part in inside) if composite else (_value(row),),
            )
        )
    return SegmentSpec(tag=tag, name=entry["name"], elements=tuple(elements))


def _value(row: Any) -> ValueSpec:
    return ValueSpec(
        ref=row["ref"],
        name=row["name"],
        mandatory=row["status"] == "M",
        format=Format.from_text(row["format"]),
    )


def _items(rows: Any) -> tuple[Item, ...]:
    return tuple(
        GroupItem(row["group"], row["status"] == "M", row["max"], _items(row["items"]))
        if "group" in row
        else SegmentItem(row["segment"], row["status"] == "M", row["max"])
        for row in rows
    )
