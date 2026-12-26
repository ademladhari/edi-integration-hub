"""Writes the JSON Schema of each canonical document, for whoever builds the ERP's side.

Run it with `make schemas`. A test fails if the files in docs/schemas are out of date.
"""

import json
import sys
from pathlib import Path

from edi_mapping.models import DOCUMENTS, OrderResponse


def schemas() -> dict[str, str]:
    """File name to content."""
    found = {}
    for model in (*DOCUMENTS.values(), OrderResponse):
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            **model.model_json_schema(mode="serialization"),
        }
        name = model.model_fields["document_type"].default
        found[f"{name}.schema.json"] = json.dumps(schema, indent=2, ensure_ascii=False) + "\n"
    return found


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    for file_name, text in schemas().items():
        (folder / file_name).write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {folder / file_name}")
