"""Turns our own documents into EDIFACT, with a template per partner.

A template lists the segments as they will look in the file, with fields of the document in braces:

    segments:
      - BGM+231+{number}+{decision|function}      the decision, translated by a table
      - DTM+137:{issued|date}:102                 a date, written as CCYYMMDD
      - FTX+ACD+++{reason|text|optional}          the whole segment is left out without a reason
      - each: lines                               once per line of the document
        segments:
          - LIN+{number}++{sku|products.csv}:IN   our code -> the partner's
      - CNT+2:{lines|count}
    tables:
      function: {accepted: 29, changed: 30, rejected: 27}

A CSV table is the one that the partner's incoming messages use, read from right to left. Mistakes
in the template are found when it is read, not only when the first message needs that line.
"""

import csv
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, get_args

import yaml
from pydantic import BaseModel

from edi_core import Segment
from edi_mapping.mapping import MappingError
from edi_mapping.models import OrderResponse

TEXT_WIDTH, TEXT_PARTS = 70, 5  # C108 in FTX: five times an..70
FILTERS = ("date", "count", "text", "optional")

_FIELD = re.compile(r"\{([^{}]*)\}")
_SEPARATOR = re.compile(r"(?<!\?)([+:])")


@dataclass(frozen=True, slots=True)
class Placeholder:
    text: str
    path: tuple[str, ...]
    filters: tuple[str, ...] = ()
    table_name: str = ""
    table: Mapping[str, str] | None = None

    @property
    def optional(self) -> bool:
        return "optional" in self.filters


type Component = tuple[str | Placeholder, ...]


@dataclass(frozen=True, slots=True)
class Line:
    """One segment of the template."""

    text: str
    tag: str
    elements: tuple[tuple[Component, ...], ...]


@dataclass(frozen=True, slots=True)
class Repeat:
    field: str
    lines: tuple["Line | Repeat", ...]


class _LeftOut(Exception):
    """An optional value is missing, so its segment isn't written."""


@dataclass(frozen=True, slots=True)
class OutboundMapping:
    """How one partner wants to get one type of message."""

    partner: str
    message_type: str
    lines: tuple[Line | Repeat, ...]

    def apply(self, document: BaseModel) -> tuple[Segment, ...]:
        """The segments between UNH and UNT. Raises MappingError if a field can't be filled."""
        return tuple(self._fill(self.lines, document, ""))

    def _fill(
        self, lines: tuple[Line | Repeat, ...], scope: BaseModel, prefix: str
    ) -> list[Segment]:
        made: list[Segment] = []
        for line in lines:
            if isinstance(line, Repeat):
                for number, one in enumerate(getattr(scope, line.field), 1):
                    made += self._fill(line.lines, one, f"{prefix}{line.field}[{number}].")
                continue
            try:
                made.append(self._segment(line, scope, prefix))
            except _LeftOut:
                continue
        return made

    def _segment(self, line: Line, scope: BaseModel, prefix: str) -> Segment:
        elements = []
        for element in line.elements:
            components: list[str] = []
            for component in element:
                parts = [[""]]
                for part in component:
                    values = (
                        [part] if isinstance(part, str) else self._value(part, scope, prefix, line)
                    )
                    parts.append(values)
                # Only a long text has more than one part, and it stands alone (see _component).
                joined = "".join(values[0] for values in parts)
                components += [joined, *parts[-1][1:]]
            elements.append(tuple(components))
        return Segment.build(line.tag, *elements)

    def _value(self, wanted: Placeholder, scope: BaseModel, prefix: str, line: Line) -> list[str]:
        found: Any = scope
        for name in wanted.path:
            found = getattr(found, name) if found is not None else None
        field = prefix + ".".join(wanted.path)
        if found is None:
            if wanted.optional:
                raise _LeftOut
            raise self._error("the document has no value for it", field, line)
        if "count" in wanted.filters:
            return [str(len(found))]
        if "date" in wanted.filters:
            return [f"{found:%Y%m%d}"]
        text = f"{found:f}" if isinstance(found, Decimal) else str(found)
        if wanted.table is not None:
            if text not in wanted.table:
                raise self._error(f"{text!r} is not in {wanted.table_name}", field, line)
            return [wanted.table[text]]
        if "text" in wanted.filters:
            text = " ".join(text.split())[: TEXT_WIDTH * TEXT_PARTS]
            return [text[at : at + TEXT_WIDTH] for at in range(0, len(text), TEXT_WIDTH)]
        return [text]

    def _error(self, problem: str, field: str, line: Line) -> MappingError:
        return MappingError(self.partner, self.message_type, problem, field, line.text)


# --- Reading the file -----------------------------------------------------------------------


def outbound_path(folder: Path, message_type: str) -> Path:
    """Where the template is. A partner without one doesn't get this type of message."""
    return folder / f"{message_type.lower()}.yaml"


def load_outbound_mapping(folder: Path, message_type: str = "ORDRSP") -> OutboundMapping:
    """Read a partner's template. Raises MappingError for any mistake in it."""
    path = outbound_path(folder, message_type)

    def error(problem: str, field: str = "", line: str = "") -> MappingError:
        return MappingError(folder.name, message_type, problem, field, line)

    try:
        content = yaml.safe_load(path.read_text("utf-8"))
    except FileNotFoundError:
        raise error(f"there is no mapping, {path.name} is missing") from None
    except (yaml.YAMLError, UnicodeDecodeError) as problem:
        raise error(f"{path.name} is not valid YAML: {problem}") from problem
    if (
        not isinstance(content, dict)
        or "segments" not in content
        or not set(content) <= {"segments", "tables"}
    ):
        raise error(f"{path.name} must contain 'segments:', and may contain 'tables:'")
    reader = _Reader(folder, content.get("tables") or {}, error)
    return OutboundMapping(
        folder.name, message_type, reader.lines(content["segments"], OrderResponse)
    )


class _Reader:
    def __init__(self, folder: Path, tables: Any, error: Any) -> None:
        self._folder, self._error = folder, error
        if not isinstance(tables, dict) or not all(isinstance(t, dict) for t in tables.values()):
            raise error("'tables' must map names to tables")
        self._tables = {
            str(name): {str(key): str(value) for key, value in table.items()}
            for name, table in tables.items()
        }

    def lines(self, entries: Any, model: type[BaseModel]) -> tuple[Line | Repeat, ...]:
        if not isinstance(entries, list) or not entries:
            raise self._error("'segments' must be a list")
        return tuple(self._entry(entry, model) for entry in entries)

    def _entry(self, entry: Any, model: type[BaseModel]) -> Line | Repeat:
        if isinstance(entry, str):
            return self._line(entry, model)
        if not isinstance(entry, dict) or set(entry) != {"each", "segments"}:
            raise self._error(f"an entry is a segment, or 'each' with 'segments', not {entry!r}")
        field = str(entry["each"])
        inner = _inner_model(model, field)
        if inner is None or not _is_list(model, field):
            raise self._error(f"{model.__name__} has no such list", field)
        return Repeat(field, self.lines(entry["segments"], inner))

    def _line(self, text: str, model: type[BaseModel]) -> Line:
        # Take the fields out first, so that nothing in them looks like a separator.
        found = [self._placeholder(match, model, text) for match in _FIELD.findall(text)]
        bare = _FIELD.sub("\x00", text)
        if "{" in bare or "}" in bare:
            raise self._error("a brace isn't closed", line=text)
        fields = iter(found)
        elements: list[tuple[Component, ...]] = []
        components: list[Component] = []
        for part in _SEPARATOR.split(bare):
            if part in ("+", ":"):
                if part == "+":
                    elements.append(tuple(components))
                    components = []
                continue
            pieces = re.split("(\x00)", re.sub(r"\?(.)", r"\1", part))
            made = tuple(next(fields) if piece == "\x00" else piece for piece in pieces if piece)
            if len(made) > 1 and any(
                isinstance(p, Placeholder) and "text" in p.filters for p in made
            ):
                raise self._error("a field with 'text' must stand alone", line=text)
            components.append(made)
        elements.append(tuple(components))
        tag, *rest = elements
        name = "".join(p for part in tag for p in part if isinstance(p, str))
        if len(tag) != 1 or not re.fullmatch("[A-Z]{3}", name):
            raise self._error("a segment starts with its tag, like BGM", line=text)
        return Line(text, name, tuple(rest))

    def _placeholder(self, text: str, model: type[BaseModel], line: str) -> Placeholder:
        name, *filters = (part.strip() for part in text.split("|"))
        path = tuple(name.split("."))
        scope: type[BaseModel] | None = model
        for step in path:
            if scope is None or step not in scope.model_fields:
                raise self._error(f"{model.__name__} has no such field", name, line)
            last, scope = scope, _inner_model(scope, step)
        kind = last.model_fields[path[-1]].annotation
        if _is_list(last, path[-1]) != ("count" in filters) or (
            scope is not None and "count" not in filters
        ):
            raise self._error("only a list can be counted, and a list can't be written", name, line)
        if (date in (kind, *get_args(kind))) != ("date" in filters):
            raise self._error("a date, and nothing else, needs the filter 'date'", name, line)
        tables = [one for one in filters if one not in FILTERS]
        if len(tables) > 1:
            raise self._error(f"there is no filter or table {tables[1]!r}", name, line)
        table = self._table(tables[0], name, line) if tables else None
        known = tuple(one for one in filters if one in FILTERS)
        return Placeholder(text, path, known, tables[0] if tables else "", table)

    def _table(self, name: str, field: str, line: str) -> dict[str, str]:
        if name not in self._tables:
            if not name.endswith(".csv"):
                raise self._error(f"there is no filter or table {name!r}", field, line)
            try:
                with (self._folder / Path(name).name).open(
                    encoding="utf-8-sig", newline=""
                ) as file:
                    _, *rows = csv.reader(file)
            except (FileNotFoundError, ValueError):
                raise self._error(f"the table {name} is missing or empty", field, line) from None
            table: dict[str, str] = {}
            for row in rows:
                if len(row) >= 2:
                    # Two of their codes may mean the same item for us. The first one counts.
                    table.setdefault(row[1].strip(), row[0].strip())
            self._tables[name] = table
        return self._tables[name]


def _inner_model(model: type[BaseModel], field: str) -> type[BaseModel] | None:
    """The model inside Party, Party | None or list[Line]. None for plain values."""
    if field not in model.model_fields:
        return None
    annotation = model.model_fields[field].annotation
    for candidate in (annotation, *get_args(annotation)):
        if isinstance(candidate, type) and issubclass(candidate, BaseModel):
            return candidate
    return None


def _is_list(model: type[BaseModel], field: str) -> bool:
    annotation = model.model_fields[field].annotation
    return getattr(annotation, "__origin__", None) is list
