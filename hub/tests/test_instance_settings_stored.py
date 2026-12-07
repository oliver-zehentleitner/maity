"""`instance_settings.stored` answers exactly one section's rows and fetches its candidates by
the section's prefix, not the whole table (tsk-fr6hmpdabmgr): it runs on every dashboard call,
and the table also holds the sign-in pages' texts. Where LIKE ignores case (SQLite) a name
differing from the prefix only in case is fetched too and dropped after the read."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine

from maity_hub import clock, instance_settings
from maity_hub import tables as t
from tests.statements import listening

# Every section the hub reads, with rows of its own.
ROWS: dict[str, Any] = {
    "sign_in.second_factor": "required",
    "sign_in.device_code": False,
    "mail.host": "smtp.example",
    "mail.max_per_hour": 7,
    "registration.mode": "open",
    "limits.max_projects_per_owner": 3,
    "auth_pages.setting": {"en": {"sign_in": "x" * 4096}},
    "site_values.values": {"a": "b"},
}
SECTIONS = ("sign_in", "mail", "registration", "limits", "auth_pages", "site_values")
# Names of no section that a pattern read carelessly takes for `sign_in.` or `mail.`: `_` and
# `%` are LIKE wildcards, and the dot must be there.
NEAR: dict[str, Any] = {
    "signXin.second_factor": "near",
    "sign_in": "near",
    "sign_inx.second_factor": "near",
    "sign_i%.x": "near",
    "xsign_in.second_factor": "near",
    "mailx.host": "near",
}
# SQLite's LIKE ignores ASCII case, so the database may send these; the answer never has them.
OTHER_CASE: dict[str, Any] = {"SIGN_IN.second_factor": "case", "Mail.host": "case"}


def _fill(engine: Engine, *groups: dict[str, Any]) -> None:
    with engine.begin() as conn:
        for group in groups:
            for name, value in group.items():
                conn.execute(
                    t.instance_setting.insert().values(
                        name=name, value=value, updated_at=clock.now(), updated_by=None
                    )
                )


@pytest.mark.parametrize("section", SECTIONS)
def test_a_section_answers_exactly_its_own_rows(migrated: Engine, section: str) -> None:
    _fill(migrated, ROWS, NEAR, OTHER_CASE)
    with migrated.begin() as conn:
        found = instance_settings.stored(conn, section)
    assert found == {name: value for name, value in ROWS.items() if name.startswith(f"{section}.")}
    assert found  # each section has rows here, so an empty answer is not a pass


def test_a_section_with_no_rows_answers_nothing(migrated: Engine) -> None:
    _fill(migrated, NEAR, OTHER_CASE)
    with migrated.begin() as conn:
        assert instance_settings.stored(conn, "sign_in") == {}
        assert instance_settings.stored(conn, "mail") == {}


@pytest.mark.parametrize("section", ["sign_in", "mail"])
def test_the_database_sends_only_the_sections_rows(migrated: Engine, section: str) -> None:
    # The point of the change: the read of one section does not fetch the other sections'
    # values, nor a row whose name only matches the prefix read as an unescaped pattern.
    _fill(migrated, ROWS, NEAR)
    sent: list[tuple[str, Any]] = []

    def heard(_conn: Any, _cursor: Any, statement: str, parameters: Any, *_: Any) -> None:
        sent.append((statement, parameters))

    with migrated.begin() as conn:
        with listening(migrated, heard):
            instance_settings.stored(conn, section)
        assert len(sent) == 1, sent
        statement, parameters = sent[0]
        # The same statement again, as the driver got it: what the database answers to it.
        names = sorted(row[0] for row in conn.exec_driver_sql(statement, parameters).all())
    assert names == sorted(name for name in ROWS if name.startswith(f"{section}."))
