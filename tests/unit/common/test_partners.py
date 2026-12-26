"""Reading the partners' folders, also when somebody made a mistake in one."""

from pathlib import Path

import pytest

from hub_common.partners import read_partners


def folder(root: Path, name: str, text: str) -> None:
    path = root / "partners" / name
    path.mkdir(parents=True)
    (path / "partner.yaml").write_bytes(text.encode("latin-1"))


def test_every_folder_with_a_partner_yaml_is_a_partner(tmp_path: Path) -> None:
    folder(tmp_path, "a", "name: Example A\n")
    folder(tmp_path, "b", "name: Example B\nactive: false\n")
    (tmp_path / "partners" / "notes").mkdir()
    partners, broken = read_partners(tmp_path)
    assert [(p.id, p.name, p.active) for p in partners] == [
        ("a", "Example A", True),
        ("b", "Example B", False),
    ]
    assert broken == {}


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        pytest.param("", "must hold a name", id="empty"),
        pytest.param("active: true\n", "must hold a name", id="no-name"),
        pytest.param("name: ''\n", "must hold a name", id="empty-name"),
        pytest.param("name: 123\n", "must hold a name", id="name-is-a-number"),
        pytest.param("- name\n", "must hold a name", id="a-list"),
        pytest.param("name: X\nactive: maybe\n", "active must be true or false", id="active"),
        pytest.param("name: [\n", "not valid YAML", id="not-yaml"),
        pytest.param("name: M\xfcller\n", "not valid YAML", id="not-utf-8"),
    ],
)
def test_a_mistake_in_one_folder_leaves_the_others(tmp_path: Path, text: str, problem: str) -> None:
    folder(tmp_path, "a", "name: Example A\n")
    folder(tmp_path, "b", text)
    folder(tmp_path, "c", "name: Example C\n")
    partners, broken = read_partners(tmp_path)
    assert [partner.id for partner in partners] == ["a", "c"]
    assert list(broken) == ["b"]
    assert problem in broken["b"]
