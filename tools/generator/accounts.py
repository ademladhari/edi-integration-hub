"""Creates test partners that the hub can work with, and removes them again (`make sim-partners`).

    make sim-partners COUNT=10
    make sim-partners COUNT=0

Each one gets what a real partner gets: a folder in mappings/partners, an SFTP account and a key.
None of it is committed. Afterwards, `make up` tells the SFTP server.
"""

import argparse
import csv
import io
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "stack"))

from catalog import TradingPartner, make_partners
from keys import ROOT, create_env, create_keys

PREFIX = "sim"
MODELS = {"a": "partner-a", "b": "partner-b"}
COPIED = ("orders.yaml", "desadv.yaml", "invoic.yaml", "ordrsp.yaml")


def write_folder(partner: TradingPartner, partners: Path) -> None:
    """The mappings of partner A or B, with products of its own."""
    folder, model = partners / partner.id, partners / MODELS[partner.dialect]
    folder.mkdir(exist_ok=True)
    for name in COPIED:
        shutil.copyfile(model / name, folder / name)
    settings = (
        f'# Made by tools/generator.\nname: "{partner.company.name}"\nconfirm_within_hours: 1\n'
    )
    (folder / "partner.yaml").write_bytes(settings.encode())
    key = "gtin" if partner.dialect == "a" else "item"
    products = [(getattr(product, key), product.sku) for product in partner.products]
    _write_csv(folder / "products.csv", [(key, "sku"), *products])
    if partner.dialect == "a":
        _write_csv(folder / "units.csv", [("code", "unit"), ("PCE", "piece"), ("KGM", "kilogram")])


def _write_csv(path: Path, rows: list[tuple[str, str]]) -> None:
    text = io.StringIO(newline="")
    csv.writer(text, lineterminator="\n").writerows(rows)
    path.write_bytes(text.getvalue().encode())


def remove_folders(partners: Path, keep: set[str]) -> None:
    for folder in partners.glob(f"{PREFIX}-*"):
        if folder.name not in keep:
            shutil.rmtree(folder)


def set_accounts(env: Path, names: list[str]) -> list[str]:
    """Write the accounts into .env. The other partners keep their places, and so their files."""
    text = env.read_text("utf-8")
    found = re.search(r"^SFTP_PARTNERS=(.*)$", text, re.MULTILINE)
    assert found
    others = [name for name in found[1].split() if not name.startswith(f"{PREFIX}-")]
    accounts = [*others, *names]
    text = text[: found.start(1)] + " ".join(accounts) + text[found.end(1) :]
    env.write_text(text, encoding="utf-8", newline="\n")
    return accounts


def main() -> int:
    parser = argparse.ArgumentParser(description="Create or remove test partners.")
    parser.add_argument("count", type=int)
    count = parser.parse_args().count
    create_env(ROOT)
    partners = make_partners(count, prefix=PREFIX)
    folder = ROOT / "mappings" / "partners"
    names = [partner.id for partner in partners]
    accounts = set_accounts(ROOT / ".env", names)
    create_keys(ROOT / "keys", accounts)  # before the folders, or the hub finds no account
    remove_folders(folder, set(names))
    for partner in partners:
        write_folder(partner, folder)
    print(f"{count} test partners. Now run: make up")
    return 0


if __name__ == "__main__":
    sys.exit(main())
