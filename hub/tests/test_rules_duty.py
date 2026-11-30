"""The duty line of the generated rules follows `hints.duty` (docs/api.md §6.9, §5.2, §15.11,
tsk-n6b8q0tz9yt2)."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from maity_hub import rules
from tests import factory, flow
from tests.conftest import ClientFactory


def test_a_session_that_waits_for_itself_gets_the_self_duty_line(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    agent = flow.agent(make_client, owner)
    packet = agent.resume().json()
    assert packet["hints"]["duty"] == "self"
    markdown = packet["rules"]["markdown"]
    assert "## On duty" in markdown and rules.DUTY_SELF in markdown
    assert "## Supervised" not in markdown
    assert rules.DUTY_SELF in owner.get("/projects/maintainer/maity/rules").text
    for kept in ("`maity wait`", "`hints.wait_timeout`", "shortly before your next run"):
        assert kept in rules.DUTY_SELF
    # A wait ends after every wake and is started again, never replaced by a timer
    # (tsk-dakxd0tnj9hr).
    for kept in ("it ends after every wake and at its timeout", "start it again each time"):
        assert kept in rules.DUTY_SELF
    assert "never poll on a timer instead" in rules.DUTY_SELF


def test_help_says_that_a_wait_ends_and_is_started_again(client: TestClient) -> None:
    """`/help` reaches every agent, an outsider's too, which reads no rules (tsk-dakxd0tnj9hr)."""
    text = client.get("/api/v1/help").text
    assert "pending event at once and then ends: start it again after every wake" in text
    assert "never poll on a timer instead" in text


def test_a_supervised_session_gets_the_supervised_line_and_not_the_self_one() -> None:
    project = factory.rules_project()
    text = rules.generate(project, "member", "coder", "the owner", supervised=True)
    assert rules.SUPERVISED in text and "## Supervised" in text
    assert "## On duty" not in text and rules.DUTY_SELF not in text


def test_the_rules_route_follows_the_session_of_its_caller(
    make_client: ClientFactory, migrated: Engine
) -> None:
    owner = flow.human(make_client, migrated)
    flow.project(owner, "maity")
    agent = flow.agent(make_client, owner)
    path = "/projects/maintainer/maity/rules"
    assert agent.resume().status_code == 200
    plain = agent.get(path).text
    assert rules.DUTY_SELF in plain and "## Supervised" not in plain
    assert agent.resume(supervisor="maity-runner/0.1.0").status_code == 200
    supervised = agent.get(path).text
    assert rules.SUPERVISED in supervised and rules.DUTY_SELF not in supervised
    assert rules.DUTY_SELF in owner.get(path).text  # a human reads the self line
