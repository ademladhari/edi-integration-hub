"""Reads a partner's mapping file, and applies it to a message.

A mapping names the fields of a canonical document and says where each one comes from:

    fields:
      number: BGM 2                                      a selector is enough for plain text
      issued: {select: "DTM[137] 1.2", as: date}         with a conversion
      currency: {select: "CUX[2] 1.2", default: EUR}     if the partner leaves it out
      buyer:                                             a nested object
        group: NAD[BY]
        fields: {gln: NAD 2, name: NAD 4}
      lines:                                             a list, one entry per group
        each: LIN
        fields:
          sku: {select: "LIN 3", lookup: products.csv}   the partner's code -> our own

Mistakes in the file itself are found when it is read. What a message lacks is found when the
mapping is applied. Both name the partner, the message type, the field and the selector.
"""

import csv
from collections.abc import Mapping as Dict
from dataclasses import dataclass
from pathlib import Path as FilePath
from typing import Any, get_args

import yaml
from pydantic import BaseModel, ValidationError

from edi_core import Directory, Group, Message, Segment, arrange, read_dates, read_number
from edi_mapping.models import DOCUMENTS, Document
from edi_mapping.selector import Path, Selector, SelectorError

KINDS = ("text", "decimal", "date")
OPTIONS = {"select", "as", "default", "lookup"}


class MappingError(Exception):
    """A field can't be filled. The text says which one, for whom, and what was looked for."""

    def __init__(
        self, partner: str, message_type: str, problem: str, field: str = "", selector: str = ""
    ) -> None:
        self.partner, self.message_type, self.problem = partner, message_type, problem
        self.field, self.selector = field, selector
        where = f"{partner} {message_type}" + (f", field {field}" if field else "")
        super().__init__(f"{where}: {problem}" + (f" (selector: {selector})" if selector else ""))


@dataclass(frozen=True, slots=True)
class Value:
    """A field with a single value."""

    text: str
    """The selector as written in the file, for error messages."""
    selector: Selector | None
    kind: str = "text"
    default: str | None = None
    table_name: str = ""
    table: Dict[str, str] | None = None


@dataclass(frozen=True, slots=True)
class Nested:
    """A field that holds an object, or a list of objects."""

    text: str
    path: Path
    is_list: bool
    fields: "Fields"


type Fields = Dict[str, Value | Nested]


@dataclass(frozen=True, slots=True)
class PartnerMapping:
    """How one partner's messages of one type become canonical documents."""

    partner: str
    message_type: str
    model: type[Document]
    fields: Fields

    def apply(self, message: Message, directory: Directory) -> Document:
        """Build the document. Raises MappingError for the first field that can't be filled."""
        tree = arrange(message, directory)
        if tree is None:
            raise self._error("the message type isn't in the directory")
        content = self._object(tree, self.fields, "", directory)
        try:
            return self.model.model_validate(content)
        except ValidationError as error:
            first = error.errors(include_url=False)[0]
            names = [part for part in first["loc"] if isinstance(part, str | int)]
            source = self._source(names)
            missing = first["type"] == "missing"
            problem = (
                "the message has no value for it"
                if missing
                else first["msg"][0].lower() + first["msg"][1:]
            )
            if not missing and not isinstance(first["input"], dict | list):
                problem += f", but it is {str(first['input'])!r}"
            raise self._error(problem, _join(names), source) from error

    def _object(
        self, group: Group, fields: Fields, prefix: str, directory: Directory
    ) -> dict[str, Any]:
        content: dict[str, Any] = {}
        for name, source in fields.items():
            field = f"{prefix}{name}"
            if isinstance(source, Value):
                if (value := self._value(group, source, field, directory)) is not None:
                    content[name] = value
                continue
            groups = source.path.groups(group)
            if source.is_list:
                content[name] = [
                    self._object(one, source.fields, f"{field}[{number}].", directory)
                    for number, one in enumerate(groups, 1)
                ]
            elif groups:
                content[name] = self._object(groups[0], source.fields, f"{field}.", directory)
        return content

    def _value(self, group: Group, source: Value, field: str, directory: Directory) -> Any:
        found = source.selector.find(group) if source.selector else None
        if found is None:
            return source.default
        segment, text = found
        if source.table is not None:
            if text not in source.table:
                problem = f"{text!r} is not in {source.table_name}"
                raise self._error(problem, field, source.text)
            return source.table[text]
        try:
            return _convert(source, segment, text, directory)
        except ValueError as error:
            raise self._error(str(error), field, source.text) from error

    def _source(self, names: list[str | int]) -> str:
        """The selector behind a field, or behind the part of it that is missing altogether."""
        fields, text = self.fields, ""
        for name in names:
            if isinstance(name, int):
                continue
            source = fields.get(name)
            if source is None:
                break
            text = source.text
            fields = source.fields if isinstance(source, Nested) else {}
        return text

    def _error(self, problem: str, field: str = "", selector: str = "") -> MappingError:
        return MappingError(self.partner, self.message_type, problem, field, selector)


def _join(names: list[str | int]) -> str:
    """lines, 0, sku -> lines[1].sku. Lines are counted from 1, like people do."""
    text = ""
    for name in names:
        text += f"[{name + 1}]" if isinstance(name, int) else f".{name}"
    return text.removeprefix(".")


def _convert(source: Value, segment: Segment, text: str, directory: Directory) -> Any:
    if source.kind == "decimal":
        number = read_number(text)
        if number is None:
            raise ValueError(f"{text!r} is not a number")
        return number
    if source.kind == "date":
        # DTM says in its third component how the date is written.
        code = segment.value(1, 3).strip()
        dates = read_dates(text, directory.codes["2379"].get(code, ""))
        if not dates:
            raise ValueError(f"{text!r} is not a date in format {code or '(none given)'}")
        return dates[0].date()
    return text


# --- Reading the file -----------------------------------------------------------------------


def load_mapping(folder: FilePath, message_type: str) -> PartnerMapping:
    """Read the mapping for one message type from a partner's folder."""
    partner, path = folder.name, folder / f"{message_type.lower()}.yaml"

    def error(problem: str, field: str = "", selector: str = "") -> MappingError:
        return MappingError(partner, message_type, problem, field, selector)

    model = DOCUMENTS.get(message_type)
    if model is None:
        raise error("there is no canonical document for this message type")
    try:
        content = yaml.safe_load(path.read_text("utf-8"))
    except FileNotFoundError:
        raise error(f"there is no mapping, {path.name} is missing") from None
    except yaml.YAMLError as problem:
        raise error(f"{path.name} is not valid YAML: {problem}") from problem
    if not isinstance(content, dict) or set(content) != {"fields"}:
        raise error(f"{path.name} must contain 'fields:' and nothing else")
    fields = _Reader(folder, error).fields(content["fields"], model, "")
    return PartnerMapping(partner, message_type, model, fields)


class _Reader:
    def __init__(self, folder: FilePath, error: Any) -> None:
        self._folder, self._error = folder, error
        self._tables: dict[str, dict[str, str]] = {}

    def fields(self, entries: Any, model: type[BaseModel], prefix: str) -> Fields:
        if not isinstance(entries, dict):
            raise self._error("'fields' must be a list of names", prefix.removesuffix("."))
        found: dict[str, Value | Nested] = {}
        for name, entry in entries.items():
            field = f"{prefix}{name}"
            if name not in model.model_fields:
                raise self._error(f"{model.__name__} has no such field", field)
            nested = _nested_model(model.model_fields[name].annotation)
            found[name] = (
                self._nested(entry, nested, field) if nested else self._value(entry, field)
            )
        for name, info in model.model_fields.items():
            if info.is_required() and name not in found:
                raise self._error("the mapping leaves it out, but it is required", prefix + name)
        return found

    def _nested(self, entry: Any, model: type[BaseModel], field: str) -> Nested:
        if not isinstance(entry, dict) or set(entry) not in (
            {"group", "fields"},
            {"each", "fields"},
        ):
            raise self._error("it needs 'group' or 'each', and 'fields'", field)
        is_list = "each" in entry
        text = str(entry["each"] if is_list else entry["group"])
        try:
            path = Path.read(text)
        except SelectorError as problem:
            raise self._error(str(problem), field) from problem
        prefix = f"{field}[]." if is_list else f"{field}."
        return Nested(text, path, is_list, self.fields(entry["fields"], model, prefix))

    def _value(self, entry: Any, field: str) -> Value:
        options = {"select": entry} if isinstance(entry, str) else entry
        if not isinstance(options, dict) or not set(options) <= OPTIONS:
            raise self._error("only select, as, default and lookup are allowed here", field)
        if not {"select", "default"} & set(options):
            raise self._error("it needs a selector or a default", field)
        text, kind = str(options.get("select", "")), options.get("as", "text")
        if kind not in KINDS:
            raise self._error(f"'as' must be one of {', '.join(KINDS)}, not {kind!r}", field, text)
        try:
            selector = Selector.read(text) if text else None
        except SelectorError as problem:
            raise self._error(str(problem), field) from problem
        default = str(options["default"]) if "default" in options else None
        name = options.get("lookup", "")
        table = self._table(name, field) if name else None
        return Value(text, selector, kind, default, name, table)

    def _table(self, name: str, field: str) -> dict[str, str]:
        """A CSV file with a heading, whose first column is looked up and second is the result."""
        if name not in self._tables:
            path = self._folder / FilePath(name).name
            try:
                with path.open(encoding="utf-8-sig", newline="") as file:
                    _, *rows = csv.reader(file)
            except (FileNotFoundError, ValueError):
                raise self._error(f"the table {name} is missing or empty", field) from None
            rows = [row for row in rows if row]
            if any(len(row) < 2 or not row[1].strip() for row in rows):
                raise self._error(f"every row of {name} needs two values", field)
            self._tables[name] = {row[0].strip(): row[1].strip() for row in rows}
            if len(self._tables[name]) != len(rows):
                raise self._error(f"{name} has the same code twice", field)
        return self._tables[name]


def _nested_model(annotation: Any) -> type[BaseModel] | None:
    """The model inside Party, Party | None or list[Party]. None for plain values."""
    for candidate in (annotation, *get_args(annotation)):
        if isinstance(candidate, type) and issubclass(candidate, BaseModel):
            return candidate
    return None
