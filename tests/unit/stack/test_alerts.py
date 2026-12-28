"""The alert rules: complete, tested (by `make alert-tests`), and built on metrics that exist."""

from pathlib import Path
from typing import Any

import pytest
import yaml
from tests.unit.stack.test_dashboards import USED, metrics_in_the_code

OPS = Path(__file__).parents[3] / "ops"
PAGES = "https://github.com/ademladhari/edi-integration-hub/blob/main/docs/runbook/"


def load(name: str) -> Any:
    return yaml.safe_load((OPS / name).read_text("utf-8"))


RULES = {rule["alert"]: rule for rule in load("prometheus/alerts.yml")["groups"][0]["rules"]}


@pytest.mark.parametrize("name", RULES)
def test_every_alert_says_how_bad_it_is_and_what_to_do(name: str) -> None:
    rule = RULES[name]
    assert rule["labels"]["severity"] in ("critical", "warning")
    assert rule["annotations"]["summary"]
    assert rule["annotations"]["runbook_url"] == f"{PAGES}{name}.md"
    assert set(USED.findall(rule["expr"])) <= {
        found for known in metrics_in_the_code() for found in (known, f"{known}_bucket")
    }


def test_every_alert_is_tested_for_coming_and_for_staying_away() -> None:
    comes: set[str] = set()
    stays_away: set[str] = set()
    for test in load("prometheus/tests/alerts.yml")["tests"]:
        for check in test["alert_rule_test"]:
            (comes if check["exp_alerts"] else stays_away).add(check["alertname"])
    assert comes == stays_away == set(RULES)


def test_only_existing_alerts_are_held_back() -> None:
    text = (OPS / "alertmanager" / "alertmanager.yml").read_text("utf-8")
    for rule in yaml.safe_load(text)["inhibit_rules"]:
        for matcher in rule["source_matchers"] + rule["target_matchers"]:
            field, _, value = matcher.replace("=~", "=").partition("=")
            if field == "alertname":
                assert set(value.strip('"').split("|")) <= set(RULES)
