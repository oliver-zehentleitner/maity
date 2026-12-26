"""docs/api.md §8.7.1: the storage share per human in a project, the files view's list and
usage, and the owner of an agent deleting what it uploaded."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, select

from maity_hub import account_deletion, attachments, events, paging
from maity_hub import tables as t
from maity_hub.config import ConfigError, Settings
from tests import factory, flow
from tests.conftest import ClientFactory
from tests.test_attachments import put
from tests.test_attachments_sent import drop, events_of, send
from tests.test_group_chats import admit
from tests.test_limit_overrides import conn_project_id

LIMITS = "/admin/settings/limits"
PER_HUMAN = "max_attachment_storage_per_human"
PROJECT = "/projects/maintainer/maity"
FILES = f"{PROJECT}/attachments"
USAGE = f"{PROJECT}/attachments/usage"
MIB = 1024**2
PIB = 1024**5
# What a row the caller may not read carries (§8.7.1): id, uploader, size and times, and
# null for what the file is and where it was posted.
REDUCED = {
    "id",
    "uploaded_by",
    "size",
    "uploaded_at",
    "deleted_at",
    "readable",
    "name",
    "type",
    "kind",
    "sha256",
    "width",
    "height",
    "message_seq",
    "conversation_id",
}


@pytest.fixture(autouse=True)
def _fresh_limits() -> Iterator[None]:
    attachments.UPLOADS.reset()
    attachments.VOLUME.reset()
    yield
    attachments.UPLOADS.reset()
    attachments.VOLUME.reset()


@pytest.fixture
def stored(make_client: ClientFactory, tmp_path: Path) -> ClientFactory:
    blobs = tmp_path / "blobs"
    blobs.mkdir()

    def make(**overrides: Any) -> Any:
        return make_client(attachment_dir=blobs, **overrides)

    return make


@pytest.fixture
def owner(stored: ClientFactory, migrated: Engine) -> flow.Human:
    """The instance admin, owner of `maintainer/maity`."""
    who = flow.human(stored, migrated)
    flow.project(who, "maity")
    return who


@pytest.fixture
def member(stored: ClientFactory, migrated: Engine, owner: flow.Human) -> flow.Human:
    """A human member with trust `member`: no `members:admin`, no `project:admin`."""
    who = flow.human(stored, migrated, handle="second")
    factory.membership(migrated, conn_project_id(migrated), "member", human_id=who.id)
    return who


def agent_of(stored: ClientFactory, migrated: Engine, human: flow.Human) -> flow.Agent:
    """An agent profile `human` owns, a member of the project."""
    made = factory.agent(migrated, conn_project_id(migrated), human.id)
    return flow.Agent(stored(), made.value, made.credential_id, made.agent_id, made.instance)


def upload(who: Any, name: str, size: int) -> Any:
    return put(who, name, b"x" * size, "application/octet-stream")


def uploaded(who: Any, name: str, size: int) -> str:
    done = upload(who, name, size)
    assert done.status_code == 201, done.text
    return str(done.json()["id"])


def share_used_of(monkeypatch: pytest.MonkeyPatch, extra: int) -> None:
    """Every human's share in the project is raised by `extra` bytes, so that the smallest
    value, 1 MiB, is reached without uploading a MiB."""
    real = attachments.used_by_human
    monkeypatch.setattr(
        attachments,
        "used_by_human",
        lambda conn, project_id, human_id: real(conn, project_id, human_id) + extra,
    )


def refusal(response: Any) -> dict[str, Any]:
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "attachment_quota"
    details: dict[str, Any] = response.json()["error"]["details"]
    return details


# --- the share ---------------------------------------------------------------------------------


def test_the_share_counts_the_human_and_their_agents_and_no_one_else(
    stored: ClientFactory,
    migrated: Engine,
    owner: flow.Human,
    member: flow.Human,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert owner.patch(LIMITS, {PER_HUMAN: MIB}).status_code == 200
    mine, theirs = flow.agent(stored, owner), agent_of(stored, migrated, member)
    uploaded(owner, "a.bin", 1500)
    uploaded(mine, "b.bin", 100)
    uploaded(theirs, "c.bin", 700)
    assert owner.get(USAGE).json()["mine"]["used"] == 1600
    assert mine.get(USAGE).json()["mine"]["used"] == 1600  # an agent reads its owner's share
    assert member.get(USAGE).json()["mine"]["used"] == 700
    share_used_of(monkeypatch, MIB - 2000)  # the owner's share: MIB - 400
    over = upload(mine, "d.bin", 401)  # the agent's upload counts to its owner
    assert refusal(over) == {
        "scope": "human",
        "used": MIB - 400,
        "quota": MIB,
        "source": "instance",
    }
    assert upload(theirs, "e.bin", 401).status_code == 201  # another human's share has room
    assert upload(mine, "f.bin", 400).status_code == 201  # exactly at the share
    with migrated.connect() as conn:
        names = conn.execute(select(t.attachment.c.name)).scalars().all()
    assert "d.bin" not in names  # nothing stored


def test_the_share_is_checked_after_the_pending_cap_and_before_the_project(
    owner: flow.Human, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert owner.patch(LIMITS, {PER_HUMAN: MIB}).status_code == 200
    assert owner.patch(LIMITS, {"max_attachment_storage_per_project": MIB}).status_code == 200
    uploaded(owner, "a.bin", 100)
    share_used_of(monkeypatch, MIB)  # the share is full
    real = attachments.used
    monkeypatch.setattr(attachments, "used", lambda conn, project_id: real(conn, project_id) + MIB)
    assert refusal(upload(owner, "b.bin", 10))["scope"] == "human"  # before the project
    monkeypatch.setattr(attachments, "PENDING_COUNT", 1)
    assert refusal(upload(owner, "c.bin", 10))["scope"] == "pending"  # the pending cap first


def test_an_account_override_comes_first_and_unlimited_refuses_nothing(
    owner: flow.Human, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert owner.patch(LIMITS, {PER_HUMAN: MIB}).status_code == 200
    account = f"/admin/users/{owner.id}/limits"
    set_ = owner.patch(account, {PER_HUMAN: 2 * MIB})
    assert set_.status_code == 200, set_.text
    view = set_.json()[PER_HUMAN]
    assert (view["override"], view["value"], view["source"]) == (
        2 * MIB,
        2 * MIB,
        "account_override",
    )
    share_used_of(monkeypatch, 2 * MIB - 100)
    over = upload(owner, "a.bin", 101)
    assert refusal(over) == {
        "scope": "human",
        "used": 2 * MIB - 100,
        "quota": 2 * MIB,
        "source": "account_override",
    }
    mine = owner.get(USAGE).json()["mine"]
    assert (mine["quota"], mine["source"]) == (2 * MIB, "account_override")
    assert owner.patch(account, {PER_HUMAN: "unlimited"}).status_code == 200
    share_used_of(monkeypatch, 2 * PIB)
    assert upload(owner, "b.bin", 101).status_code == 201
    mine = owner.get(USAGE).json()["mine"]
    assert (mine["quota"], mine["source"]) == (None, "account_override")
    for bad in (MIB - 1, PIB + 1, 0, "lots"):
        refused = owner.patch(account, {PER_HUMAN: bad})
        assert refused.json()["error"]["details"]["fields"] == {PER_HUMAN: "out_of_range"}
    assert owner.patch(account, {PER_HUMAN: None}).status_code == 200
    mine = owner.get(USAGE).json()["mine"]
    assert (mine["quota"], mine["source"]) == (MIB, "admin")


def test_the_default_is_50_mib_and_the_environment_sets_it(
    stored: ClientFactory, migrated: Engine, tmp_path: Path
) -> None:
    name = "MAITY_MAX_ATTACHMENT_STORAGE_PER_HUMAN"
    base = {"MAITY_DATABASE_URL": f"sqlite:///{tmp_path / 'x.db'}"}
    assert Settings.from_env(base).max_attachment_storage_per_human is None
    for good, value in ((str(MIB), MIB), (str(PIB), PIB), ("unlimited", "unlimited")):
        assert Settings.from_env({**base, name: good}).max_attachment_storage_per_human == value
    for bad in (str(MIB - 1), str(PIB + 1), "50MiB", "-5"):
        with pytest.raises(ConfigError, match=name):
            Settings.from_env({**base, name: bad})
    who = flow.human(lambda **kw: stored(max_attachment_storage_per_human=3 * MIB, **kw), migrated)
    flow.project(who, "maity")
    assert who.get(LIMITS).json()[PER_HUMAN] == {"value": 3 * MIB, "source": "env"}
    mine = who.get(USAGE).json()["mine"]
    assert (mine["quota"], mine["source"]) == (3 * MIB, "env")
    refused = who.patch(LIMITS, {PER_HUMAN: MIB})
    assert refused.json()["error"]["details"]["fields"] == {PER_HUMAN: "set_by_environment"}


# --- the usage -------------------------------------------------------------------------------


def test_the_usage_shows_each_caller_what_its_rights_cover(
    stored: ClientFactory, migrated: Engine, owner: flow.Human, member: flow.Human
) -> None:
    theirs = agent_of(stored, migrated, member)
    uploaded(owner, "a.bin", 1000)
    uploaded(theirs, "b.bin", 300)
    uploaded(member, "c.bin", 200)
    got = owner.get(USAGE)
    assert got.status_code == 200, got.text
    assert got.json() == {
        "mine": {
            "used": 1000,
            "quota": 50 * MIB,
            "source": "default",
            "pending": {"count": 1, "used": 1000, "max_count": 20, "max_used": 100 * MIB},
        },
        "project": {"used": 1500, "quota": 200 * MIB},
        "by_human": [
            {"human": owner.id, "used": 1000, "count": 1},
            {"human": member.id, "used": 500, "count": 2},  # the agent's counted to its owner
        ],
        "names": {
            owner.id: {"handle": "maintainer", "deleted": False},
            member.id: {"handle": "second", "deleted": False},
        },
    }
    plain = member.get(USAGE).json()
    assert plain["project"] is None and plain["by_human"] is None and plain["names"] is None
    assert plain["mine"]["used"] == 500 and plain["mine"]["pending"]["count"] == 1
    agent = theirs.get(USAGE).json()
    assert agent["mine"]["used"] == 500 and agent["mine"]["pending"]["used"] == 300
    assert agent["by_human"] is None and agent["names"] is None


def test_names_give_each_human_of_by_human_by_handle_and_no_one_else(
    stored: ClientFactory, migrated: Engine, owner: flow.Human, member: flow.Human
) -> None:
    """The owner's decision req-bycbmc2adczf: `names` beside `by_human`, handle only, for an
    owner outside the project too; exactly the ids of `by_human`."""
    outsider = flow.human(stored, migrated, handle="outsider")  # no membership of their own
    theirs = agent_of(stored, migrated, outsider)
    uploaded(theirs, "a.bin", 70)
    uploaded(member, "b.bin", 20)
    usage = owner.get(USAGE).json()
    assert [r["human"] for r in usage["by_human"]] == [outsider.id, member.id]
    assert usage["names"] == {
        outsider.id: {"handle": "outsider", "deleted": False},
        member.id: {"handle": "second", "deleted": False},
    }
    assert set(usage["names"]) == {r["human"] for r in usage["by_human"]}
    for named in usage["names"].values():
        assert set(named) == {"handle", "deleted"}  # no display name, no address


def test_names_show_a_deleted_account_without_its_handle(
    migrated: Engine, settings: Settings, owner: flow.Human, member: flow.Human
) -> None:
    """§2.9: a deleted account's handle stays taken but is never shown; its bytes still count."""
    sent = uploaded(member, "kept.bin", 25)
    send(member, "all", [sent])
    with events.transaction(migrated) as conn:
        account_deletion.delete_account(conn, settings, member.id)
    usage = owner.get(USAGE).json()
    assert {r["human"]: r["used"] for r in usage["by_human"]} == {member.id: 25}
    assert usage["names"] == {member.id: {"handle": None, "deleted": True}}


def test_names_are_null_wherever_by_human_is(
    stored: ClientFactory, migrated: Engine, owner: flow.Human, member: flow.Human
) -> None:
    """The gate of `by_human`: a human with `members:admin`; an agent's `members:admin` does not
    cover it."""
    nothing = owner.get(USAGE).json()
    assert nothing["by_human"] == [] and nothing["names"] == {}
    uploaded(member, "a.bin", 10)
    boss = agent_of(stored, migrated, owner)
    with migrated.begin() as conn:
        conn.execute(
            t.membership.update().where(t.membership.c.agent_id == boss.id).values(trust="admin")
        )
    for who in (member, boss):
        usage = who.get(USAGE).json()
        assert usage["by_human"] is None and usage["names"] is None, usage
    admin = owner.get(USAGE).json()
    assert admin["by_human"] == [{"human": member.id, "used": 10, "count": 1}]
    assert list(admin["names"]) == [member.id]


# --- the list --------------------------------------------------------------------------------


def test_who_mine_lists_the_share_and_shows_what_the_owner_cannot_read_in_part(
    stored: ClientFactory, migrated: Engine, owner: flow.Human, member: flow.Human
) -> None:
    theirs, reader = agent_of(stored, migrated, member), flow.agent(stored, owner)
    hidden = uploaded(theirs, "private-name.txt", 30)
    sent = send(theirs, reader.id, [hidden])  # to the owner's agent: the member does not read it
    own = uploaded(member, "own.txt", 20)
    pending = uploaded(theirs, "pending.txt", 10)
    uploaded(owner, "not-theirs.txt", 5)
    got = member.get(f"{FILES}?status=all")
    assert got.status_code == 200, got.text
    items = {i["id"]: i for i in got.json()["items"]}
    assert set(items) == {hidden, own, pending}
    assert [i["id"] for i in got.json()["items"]] == [pending, own, hidden]  # newest first
    part = items[hidden]
    assert part["readable"] is False and (part["size"], part["uploaded_by"]) == (30, theirs.id)
    for key in ("name", "type", "kind", "sha256", "message_seq", "conversation_id"):
        assert part[key] is None, key
    assert set(part) == REDUCED  # the contract's fields and no other
    assert items[own]["readable"] is True and items[own]["name"] == "own.txt"
    # The agent's pending upload is its own alone (§8.7): its owner sees it in part, too.
    assert items[pending]["readable"] is False and items[pending]["expires_at"]
    assert set(items[pending]) == REDUCED | {"expires_at"}
    whole = owner.get(f"{FILES}?status=attached").json()["items"]  # the owner's own share: none
    assert whole == []
    every = owner.get(f"{FILES}?status=attached&who=all").json()["items"]
    assert [(i["id"], i["readable"], i["message_seq"]) for i in every] == [
        (hidden, True, sent["seq"])
    ]
    assert every[0]["conversation_id"] is None  # a project message


def test_who_all_lists_only_what_the_admin_may_read(
    stored: ClientFactory, migrated: Engine, owner: flow.Human, member: flow.Human
) -> None:
    theirs = agent_of(stored, migrated, member)
    in_chat = uploaded(member, "chat.txt", 40)
    chat = member.post(
        f"{PROJECT}/conversations/{theirs.id}/messages", {"body": "", "attachments": [in_chat]}
    )
    assert chat.status_code == 201, chat.text
    public = uploaded(owner, "public.txt", 10)
    send(owner, "all", [public])
    every = owner.get(f"{FILES}?status=all&who=all").json()["items"]
    assert [i["id"] for i in every] == [public]  # the member's chat with its agent is private
    by_human = owner.get(USAGE).json()["by_human"]
    assert {r["human"]: r["used"] for r in by_human} == {owner.id: 10, member.id: 40}
    mine = member.get(f"{FILES}?status=attached").json()["items"]
    assert [(i["id"], i["readable"]) for i in mine] == [(in_chat, True)]
    assert mine[0]["conversation_id"] == chat.json()["conversation_id"]


def test_who_all_is_for_a_human_with_members_admin(
    stored: ClientFactory, migrated: Engine, owner: flow.Human, member: flow.Human
) -> None:
    refused = member.get(f"{FILES}?status=all&who=all")
    assert refused.status_code == 403, refused.text
    boss = agent_of(stored, migrated, owner)
    with migrated.begin() as conn:
        conn.execute(
            t.membership.update().where(t.membership.c.agent_id == boss.id).values(trust="admin")
        )
    agent = boss.get(f"{FILES}?status=all&who=all")
    assert agent.status_code == 403 and agent.json()["error"]["details"]["reason"] == "humans_only"


def test_the_list_sorts_pages_and_refuses_what_it_does_not_know(owner: flow.Human) -> None:
    made = [uploaded(owner, f"{n}.bin", size) for n, size in enumerate((30, 10, 20))]
    by_size = owner.get(f"{FILES}?status=pending&sort=size&limit=2").json()
    assert [i["size"] for i in by_size["items"]] == [30, 20] and by_size["next_cursor"]
    rest = owner.get(
        f"{FILES}?status=pending&sort=size&limit=2&cursor={by_size['next_cursor']}"
    ).json()
    assert [i["size"] for i in rest["items"]] == [10] and rest["next_cursor"] is None
    oldest = owner.get(f"{FILES}?status=all&sort=oldest").json()["items"]
    assert [i["id"] for i in oldest] == made
    newest = owner.get(f"{FILES}?status=all&limit=2").json()
    assert [i["id"] for i in newest["items"]] == made[:0:-1]
    tail = owner.get(f"{FILES}?status=all&limit=2&cursor={newest['next_cursor']}").json()
    assert [i["id"] for i in tail["items"]] == made[:1]
    mixed = owner.get(f"{FILES}?status=all&sort=size&cursor={newest['next_cursor']}")
    assert mixed.status_code == 400  # a cursor belongs to its own query
    for query, field in (
        ("status=sent", "status"),
        ("status=all&who=everyone", "who"),
        ("status=all&sort=name", "sort"),
        ("who=all", "status"),
        (f"status=all&uploaded_by={owner.id}", "uploaded_by"),
    ):
        bad = owner.get(f"{FILES}?{query}")
        assert bad.status_code == 400, query
        assert field in bad.json()["error"]["details"]["fields"], query


def test_a_size_cursor_takes_only_a_size_the_column_holds(owner: flow.Human) -> None:
    for n, size in enumerate((30, 10)):
        uploaded(owner, f"{n}.bin", size)
    first = owner.get(f"{FILES}?status=pending&sort=size&limit=1").json()
    tag, key, bound = paging.decode_cursor(first["next_cursor"])
    row_id = key.partition(":")[2]
    # A digit outside ASCII that `str.isdigit` takes and `int` does not (superscript two), a
    # size past a BIGINT, and one beyond Python's digit limit for `int`.
    for written in (chr(0xB2), str(2**63), "9" * 5000):
        forged = paging.encode_cursor([tag, f"{written}:{row_id}", bound])
        got = owner.get(f"{FILES}?status=pending&sort=size&limit=1&cursor={forged}")
        assert got.status_code == 400, (written[:20], got.text)
        assert got.json()["error"]["details"]["fields"] == {"cursor": "invalid"}
    largest = paging.encode_cursor([tag, f"{2**63 - 1}:{row_id}", bound])  # holds: a page
    got = owner.get(f"{FILES}?status=pending&sort=size&cursor={largest}")
    assert got.status_code == 200 and len(got.json()["items"]) == 2, got.text


# --- deleting ----------------------------------------------------------------------------------


def test_the_owner_of_an_agent_deletes_what_it_sent_also_where_they_cannot_read_it(
    stored: ClientFactory, migrated: Engine, owner: flow.Human, member: flow.Human
) -> None:
    theirs, reader = agent_of(stored, migrated, member), flow.agent(stored, owner)
    hidden = uploaded(theirs, "private-name.txt", 30)
    sent = send(theirs, reader.id, [hidden])
    path = f"{FILES}/{hidden}"
    assert member.get(path).status_code == 404  # the member does not read it
    gone = member.delete(path)
    assert gone.status_code == 200, gone.text
    body = gone.json()
    assert body["readable"] is False and body["name"] is None and body["message_seq"] is None
    assert body["deleted_at"] and set(body) == REDUCED
    tombstone = owner.get(path)  # the project's owner reads the message
    assert tombstone.json()["deleted_reason"] == "deleted", tombstone.text
    assert tombstone.json()["deleted_by"] == member.id
    [notice] = events_of(migrated, "attachment_deleted")
    assert notice.payload["by"] == member.id and notice.payload["message_seq"] == sent["seq"]
    again = member.delete(path)  # the tombstone, in part again
    assert again.status_code == 200 and again.json() == body


def test_an_owner_deleting_what_another_removed_first_learns_nothing_of_them(
    stored: ClientFactory, migrated: Engine, owner: flow.Human, member: flow.Human
) -> None:
    """A participant of a private group chat removes the agent's file first, by redacting its
    message, and a human with `members:admin` deletes the agent's file in a project message the
    owner does not read; the owner's deletion of either then answers with the reduced fields
    alone (§8.7.1)."""
    theirs, other = agent_of(stored, migrated, member), flow.agent(stored, owner)
    admit(member, theirs.id, owner.id)
    chat = owner.post(
        f"{PROJECT}/conversations", {"title": "private", "participants": [theirs.id, other.id]}
    )
    assert chat.status_code == 201, chat.text
    in_chat = uploaded(theirs, "private-name.txt", 30)
    posted = theirs.post(
        f"{PROJECT}/conversations/{chat.json()['id']}/messages",
        {"body": "see", "attachments": [in_chat]},
    )
    assert posted.status_code == 201, posted.text
    redacted = owner.post(f"{PROJECT}/events/{posted.json()['seq']}/redact", {"reason": "x"})
    assert redacted.status_code == 200, redacted.text  # a participant, in the chat
    in_message = uploaded(theirs, "other-name.txt", 20)
    send(theirs, other.id, [in_message])
    first = owner.delete(f"{FILES}/{in_message}")  # members:admin, a project message
    assert first.status_code == 200 and first.json()["deleted_by"] == owner.id, first.text
    notices = len(events_of(migrated, "attachment_deleted"))
    for named, size in ((in_chat, 30), (in_message, 20)):
        assert member.get(f"{FILES}/{named}").status_code == 404  # the owner does not read it
        gone = member.delete(f"{FILES}/{named}")
        assert gone.status_code == 200, gone.text
        body = gone.json()
        assert set(body) == REDUCED, body
        assert (body["id"], body["size"], body["uploaded_by"]) == (named, size, theirs.id)
        assert body["deleted_at"] and body["readable"] is False
        assert owner.id not in body.values(), body
        assert not {"deleted", "redacted"} & set(body.values()), body
    assert len(events_of(migrated, "attachment_deleted")) == notices  # nothing deleted again


def test_the_owner_of_an_agent_deletes_its_pending_upload_and_no_one_elses(
    stored: ClientFactory, migrated: Engine, owner: flow.Human, member: flow.Human
) -> None:
    theirs, others = agent_of(stored, migrated, member), flow.agent(stored, owner)
    pending = uploaded(theirs, "pending.txt", 10)
    not_theirs = uploaded(others, "x.txt", 10)
    sent_by_other = uploaded(others, "y.txt", 10)
    send(others, "all", [sent_by_other])
    assert member.delete(f"{FILES}/{not_theirs}").status_code == 404
    refused = member.delete(f"{FILES}/{sent_by_other}")  # a project message: members:admin
    assert refused.status_code == 403, refused.text
    gone = member.delete(f"{FILES}/{pending}")
    assert gone.status_code == 200, gone.text
    assert gone.json()["name"] is None and gone.json()["size"] == 10
    assert theirs.get(f"{FILES}/{pending}").status_code == 404
    assert drop(others, not_theirs).status_code == 200  # its uploader still may
