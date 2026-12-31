"""docs/api.md §8.7: deleting an attachment a message carries, who reads it as an owner outside
the project, the sweep, and a removed member's pending uploads."""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, delete, select, text, update

from maity_hub import attachment_store, attachments, clock, events
from maity_hub import tables as t
from maity_hub.errors import ApiError
from tests import flow
from tests.conftest import ClientFactory
from tests.test_attachments import put

BASE = "/projects/maintainer/maity/conversations"


@pytest.fixture(autouse=True)
def _fresh_limits() -> Iterator[None]:
    attachments.UPLOADS.reset()
    attachments.VOLUME.reset()
    yield
    attachments.UPLOADS.reset()
    attachments.VOLUME.reset()


@pytest.fixture
def blobs(tmp_path: Path) -> Path:
    folder = tmp_path / "blobs"
    folder.mkdir()
    return folder


@pytest.fixture
def stored(make_client: ClientFactory, blobs: Path) -> ClientFactory:
    def factory(**overrides: Any) -> Any:
        return make_client(attachment_dir=blobs, **overrides)

    return factory


@pytest.fixture
def owner(stored: ClientFactory, migrated: Engine) -> flow.Human:
    owner = flow.human(stored, migrated)
    flow.project(owner, "maity")
    return owner


def upload(who: Any, name: str = "f.txt", data: bytes = b"data") -> str:
    done = put(who, name, data)
    assert done.status_code == 201, done.text
    return str(done.json()["id"])


def send_raw(who: Any, to: str, ids: list[str]) -> Any:
    return who.post(
        "/projects/maintainer/maity/events",
        {"kind": "message", "type": "notice", "to": to, "body": "files", "attachments": ids},
    )


def send(who: Any, to: str, ids: list[str]) -> dict[str, Any]:
    done = who.post(
        "/projects/maintainer/maity/events",
        {"kind": "message", "type": "notice", "to": to, "body": "files", "attachments": ids},
    )
    assert done.status_code == 201, done.text
    shown: dict[str, Any] = done.json()
    return shown


def drop(who: Any, attachment_id: str) -> Any:
    path = f"/api/v1/projects/maintainer/maity/attachments/{attachment_id}"
    if isinstance(who, flow.Human):
        return who.client.delete(path, headers={"X-CSRF-Token": who.csrf})
    return who.client.delete(path, headers={**who.auth, **who.key()})


def events_of(engine: Engine, kind: str) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(select(t.event).where(t.event.c.kind == kind)))


def test_a_chat_read_again_says_its_deleted_file_is_gone(
    stored: ClientFactory, owner: flow.Human
) -> None:
    agent = flow.agent(stored, owner)
    kept, deleted = upload(owner, "kept.txt", b"kept"), upload(owner, "log.txt", b"the log")
    path = f"{BASE}/{agent.id}/messages"
    assert owner.post(path, {"body": "", "attachments": [kept, deleted]}).status_code == 201
    gone = drop(owner, deleted)
    assert gone.status_code == 200, gone.text
    [message] = owner.get(path).json()["items"]
    by_id = {a["id"]: a for a in message["attachments"]}
    assert by_id[deleted]["deleted_at"] == gone.json()["deleted_at"]
    assert by_id[deleted]["name"] == "log.txt"
    assert "deleted_at" not in by_id[kept]


def test_the_sender_deletes_what_it_sent_and_the_row_stays_as_a_tombstone(
    stored: ClientFactory, owner: flow.Human, blobs: Path, migrated: Engine
) -> None:
    agent, reader = flow.agent(stored, owner), flow.agent(stored, owner)
    named = upload(agent, "log.txt", b"the log")
    sent = send(agent, reader.id, [named])
    gone = drop(agent, named)
    assert gone.status_code == 200, gone.text
    body = gone.json()
    assert body["deleted_reason"] == "deleted" and body["deleted_by"] == agent.id
    assert body["deleted_at"] and body["name"] == "log.txt"  # the tombstone keeps the metadata
    assert not list(blobs.glob("*/*"))
    path = f"/projects/maintainer/maity/attachments/{named}"
    assert reader.get(path).json()["deleted_reason"] == "deleted"  # readers see the tombstone
    assert reader.get(f"{path}/content").status_code == 404
    # Read again, the message says so: its payload is as written, the tombstone from the row.
    messages = owner.get("/projects/maintainer/maity/messages").json()
    [read] = [m for m in messages["items"] if m["seq"] == sent["seq"]]
    assert read["attachments"][0]["deleted_at"] == body["deleted_at"]
    assert read["attachments"][0]["name"] == "log.txt"
    [notice] = events_of(migrated, "attachment_deleted")
    assert notice.payload == {
        "attachment_id": named,
        "message_seq": sent["seq"],
        "reason": "deleted",
        "by": agent.id,
    }
    assert notice.audience == sent["audience"] and "attachment_deleted" in events.NON_WAKING
    again = drop(agent, named)  # deleting a deleted one answers with the tombstone (§1.5)
    assert again.status_code == 200 and again.json()["deleted_at"] == body["deleted_at"]
    assert len(events_of(migrated, "attachment_deleted")) == 1


def test_a_deleted_file_is_readable_as_the_update_it_was_on(
    stored: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    """§8.7: by the watchers that message reached, not by today's (§6.4)."""
    sender, watcher = flow.agent(stored, owner), flow.agent(stored, owner)
    other = flow.agent(stored, owner)
    tasks = "/projects/maintainer/maity/tasks"
    card = owner.post(tasks, {"title": "Watched"}).json()
    watch = f"/api/v1{tasks}/{card['id']}/watch"
    assert watcher.client.put(watch, headers=watcher.auth).status_code == 200
    named = upload(sender, "log.txt")
    posted = sender.post(
        "/projects/maintainer/maity/events",
        {
            "kind": "message",
            "type": "update",
            "body": "see",
            "task_id": card["id"],
            "attachments": [named],
        },
    )
    assert posted.status_code in (200, 201), posted.text
    assert watcher.client.delete(watch, headers=watcher.auth).status_code == 200
    assert drop(sender, named).status_code == 200
    [notice] = events_of(migrated, "attachment_deleted")
    assert f"watchers:{card['id']}" in notice.audience

    def seqs(reader: flow.Agent) -> set[int]:
        got = reader.get("/projects/maintainer/maity/events", params={"after": 0, "limit": 200})
        return {e["seq"] for e in got.json()["items"]}

    assert notice.seq in seqs(watcher) and notice.seq not in seqs(other)


def test_an_admin_human_deletes_a_project_messages_file_and_an_agent_never_another_s(
    stored: ClientFactory, owner: flow.Human
) -> None:
    sender, reader = flow.agent(stored, owner), flow.agent(stored, owner)
    named = upload(sender)
    send(sender, reader.id, [named])
    refused = drop(reader, named)  # the addressee reads it, and may not delete it
    assert (
        refused.status_code == 403 and refused.json()["error"]["details"]["reason"] == "humans_only"
    )
    assert drop(owner, named).status_code == 200


def test_a_stranger_cannot_even_tell_that_an_attachment_exists(
    stored: ClientFactory, owner: flow.Human
) -> None:
    sender, reader, stranger = (flow.agent(stored, owner) for _ in range(3))
    named = upload(sender)
    send(sender, reader.id, [named])
    assert drop(stranger, named).status_code == 404


def test_the_human_party_of_a_direct_chat_deletes_and_the_agent_party_does_not(
    stored: ClientFactory, owner: flow.Human
) -> None:
    agent = flow.agent(stored, owner)
    theirs = upload(agent, "from-agent.txt")
    sent = agent.post(f"{BASE}/{agent.id}/messages", {"body": "", "attachments": [theirs]})
    assert sent.status_code == 201, sent.text
    mine = upload(owner, "from-owner.txt")
    assert (
        owner.post(f"{BASE}/{agent.id}/messages", {"body": "", "attachments": [mine]}).status_code
        == 201
    )
    refused = drop(agent, mine)  # an agent never deletes what a human sent
    assert (
        refused.status_code == 403 and refused.json()["error"]["details"]["reason"] == "humans_only"
    )
    assert drop(owner, theirs).status_code == 200  # the human party deletes the agent's
    assert drop(owner, mine).status_code == 200


def test_in_a_group_chat_a_human_participant_deletes_and_an_observer_does_not(
    stored: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    from tests.factory import membership
    from tests.test_group_chats import project_id

    agent = flow.agent(stored, owner)
    other = flow.human(stored, migrated, "colleague")
    membership(migrated, project_id(migrated), "member", human_id=other.id)
    chat = owner.post(BASE, {"title": "files", "participants": [agent.id, other.id]}).json()
    named = upload(agent, "shared.txt")
    posted = agent.post(f"{BASE}/{chat['id']}/messages", {"body": "see", "attachments": [named]})
    assert posted.status_code == 201, posted.text
    assert other.get(f"/projects/maintainer/maity/attachments/{named}").status_code == 200
    gone = drop(other, named)  # a human in the chat now
    assert gone.status_code == 200 and gone.json()["deleted_reason"] == "deleted"
    [notice] = events_of(migrated, "attachment_deleted")
    assert notice.conversation_id == chat["id"]


def test_an_owner_outside_the_project_never_reads_a_project_messages_file(
    stored: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    sender = flow.agent(stored, owner)
    named = upload(sender)
    sent = send(sender, "all", [named])
    with migrated.connect() as conn:
        project = conn.execute(select(t.project)).one()
        outside = SimpleNamespace(project=project, principal_id="hum-someone-else")
        assert attachments.message_readable(conn, outside, sent["seq"]) is False


def test_the_sweep_removes_expired_uploads_stale_bytes_and_stray_blobs_only(
    stored: ClientFactory, owner: flow.Human, blobs: Path, migrated: Engine
) -> None:
    agent = flow.agent(stored, owner)
    store = attachment_store.LocalStore(blobs)
    fresh, old, sent_one, deleted_one = (upload(agent, f"{n}.txt") for n in "abcd")
    send(agent, owner.id, [sent_one, deleted_one])
    assert drop(agent, deleted_one).status_code == 200
    with migrated.begin() as conn:
        conn.execute(
            update(t.attachment)
            .where(t.attachment.c.id == old)
            .values(uploaded_at=clock.now() - timedelta(hours=25))
        )
        project = conn.execute(select(t.project.c.id)).scalar_one()
    # A blob the tombstoned row still has (its removal failed), and two strays.
    store.put(attachment_store.key_of(project, deleted_one), b"left behind")
    store.put(attachment_store.key_of(project, "att-stray-young"), b"young")
    store.put(attachment_store.key_of(project, "att-stray-old"), b"old")
    long_ago = time.time() - attachments.BLOB_GRACE - 60
    os.utime(blobs / project / "att-stray-old", (long_ago, long_ago))
    done = attachments.sweep(migrated, store)
    assert done == {"expired": 1, "tombstoned": 1, "orphans": 1}
    left = sorted(p.name for p in (blobs / project).iterdir())
    assert left == sorted([fresh, sent_one, "att-stray-young"])  # a young stray may be in flight
    with migrated.connect() as conn:
        ids = set(conn.execute(select(t.attachment.c.id)).scalars())
    assert old not in ids and {fresh, sent_one, deleted_one} <= ids
    assert attachments.sweep(migrated, store) == {"expired": 0, "tombstoned": 0, "orphans": 0}


def test_each_sweep_pass_logs_what_it_removed_also_when_nothing_went(
    migrated: Engine, blobs: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The sweep's only evidence besides a failure: one INFO line per pass, with its counts."""
    worker = attachments.Worker(migrated, attachment_store.LocalStore(blobs))
    passes = [
        {"expired": 2, "tombstoned": 1, "orphans": 0},
        {"expired": 0, "tombstoned": 0, "orphans": 0},
    ]

    def one_pass(engine: Any, store: Any, stop: Any = None, **kwargs: Any) -> dict[str, int]:
        done = passes.pop(0)
        if not passes:
            worker.stop()  # the loop ends after the second pass
        return done

    monkeypatch.setattr(attachments, "SWEEP_EVERY", 0.001)
    monkeypatch.setattr(attachments, "sweep", one_pass)
    with caplog.at_level("INFO", logger="maity_hub.attachments"):
        worker._run()
    lines = [r.getMessage() for r in caplog.records if r.name == "maity_hub.attachments"]
    assert lines == [
        "the attachment sweep removed 2 expired, 1 tombstoned, 0 orphans",
        "the attachment sweep removed 0 expired, 0 tombstoned, 0 orphans",
    ]


def test_a_sweep_without_expiring_leaves_an_old_pending_upload_and_its_bytes(
    stored: ClientFactory, owner: flow.Human, blobs: Path, migrated: Engine
) -> None:
    """`copy-to-s3` cleans the bucket with the sweep while the hub serves from the volume: the
    rows stay the hub's own sweep's to expire."""
    agent = flow.agent(stored, owner)
    old = upload(agent, "old.txt")
    with migrated.begin() as conn:
        conn.execute(
            update(t.attachment)
            .where(t.attachment.c.id == old)
            .values(uploaded_at=clock.now() - timedelta(hours=25))
        )
    store = attachment_store.LocalStore(blobs)
    assert attachments.sweep(migrated, store, expiring=False)["expired"] == 0
    with migrated.connect() as conn:
        assert old in set(conn.execute(select(t.attachment.c.id)).scalars())
    assert [p.name for p in blobs.glob("*/*")] == [old]
    assert attachments.sweep(migrated, store)["expired"] == 1


def test_a_sweep_leaves_a_folder_no_project_has_and_goes_on(
    stored: ClientFactory,
    owner: flow.Human,
    blobs: Path,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A folder the hub did not write (other data, `lost+found` it cannot read) is skipped,
    named once in the log, and the strays of the projects listed after it still go."""
    agent = flow.agent(stored, owner)
    kept = upload(agent, "kept.txt")
    (project,) = [p.name for p in blobs.iterdir()]
    stray = blobs / project / "att-stray"
    stray.write_bytes(b"no row")
    foreign = blobs / "aaa-foreign"
    foreign.mkdir()
    (foreign / "att-x").write_bytes(b"not the hub's")
    unreadable = blobs / "lost+found"
    unreadable.mkdir()

    class Sorted(attachment_store.LocalStore):
        def projects(self) -> list[str]:
            return sorted(super().projects())  # as S3 lists: both foreign folders come first

    store = Sorted(blobs)
    monkeypatch.setattr(attachments, "BLOB_GRACE", -60)  # every blob as if old
    monkeypatch.setattr(attachments, "_UNKNOWN_PROJECTS", set())
    with pytest.raises(ValueError):  # expiring rows is no count
        attachments.sweep(migrated, store, apply=False)
    unreadable.chmod(0)
    try:
        with caplog.at_level("WARNING", logger="maity_hub.attachments"):
            assert attachments.sweep(migrated, store, expiring=False, apply=False)["orphans"] == 1
            assert stray.exists()  # counted, not removed
            assert attachments.sweep(migrated, store)["orphans"] == 1
    finally:
        unreadable.chmod(0o700)
    assert not stray.exists()
    assert (blobs / project / kept).exists() and (foreign / "att-x").exists()
    warned = [
        r.getMessage()
        for r in caplog.records
        if r.name == "maity_hub.attachments" and r.levelname == "WARNING"
    ]
    assert len(warned) == 2, warned  # once per folder, not per pass
    assert "'aaa-foreign'" in warned[0] and "'lost+found'" in warned[1]


def test_removing_a_member_drops_its_pending_uploads_and_keeps_what_it_sent(
    stored: ClientFactory, owner: flow.Human, blobs: Path, migrated: Engine
) -> None:
    agent = flow.agent(stored, owner)
    pending, sent_one = upload(agent, "p.txt"), upload(agent, "s.txt")
    send(agent, owner.id, [sent_one])
    assert owner.delete(f"/projects/maintainer/maity/members/{agent.id}").status_code == 200
    with migrated.connect() as conn:
        rows = {r.id: r for r in conn.execute(select(t.attachment))}
    assert pending not in rows and sent_one in rows
    store = attachment_store.LocalStore(blobs)
    assert attachments.sweep(migrated, store)["orphans"] == 0  # too young to be sure it is a stray
    (stale,) = (p for p in blobs.glob("*/*") if p.name == pending)
    long_ago = time.time() - attachments.BLOB_GRACE - 60
    os.utime(stale, (long_ago, long_ago))
    assert attachments.sweep(migrated, store)["orphans"] == 1
    assert sorted(p.name for p in blobs.glob("*/*")) == [sent_one]  # the pending bytes went


def test_a_download_that_loses_the_race_with_a_redaction_is_not_found_not_a_failure(
    stored: ClientFactory, owner: flow.Human, monkeypatch: pytest.MonkeyPatch, migrated: Engine
) -> None:
    agent = flow.agent(stored, owner)
    named = upload(agent, "race.txt", b"bytes")
    sent = send(agent, owner.id, [named])
    real = attachment_store.LocalStore.open

    def redacted_meanwhile(self: Any, key: str) -> attachment_store.Blob | None:
        # The redaction commits between the read of the row and the read of the bytes.
        done = owner.post(
            f"/projects/maintainer/maity/events/{sent['seq']}/redact", {"reason": "x"}
        )
        assert done.status_code == 200, done.text
        return real(self, key)

    monkeypatch.setattr(attachment_store.LocalStore, "open", redacted_meanwhile)
    answer = owner.get(f"/projects/maintainer/maity/attachments/{named}/content")
    assert answer.status_code == 404, answer.text
    assert answer.json()["error"]["code"] == "not_found"


def test_a_missing_blob_of_a_live_attachment_is_still_a_failure(
    stored: ClientFactory, owner: flow.Human, blobs: Path
) -> None:
    named = upload(owner, "gone.txt", b"bytes")
    [blob] = blobs.glob("*/*")
    blob.unlink()  # the row says it is there; the bytes are not
    answer = owner.get(f"/projects/maintainer/maity/attachments/{named}/content")
    assert answer.status_code == 500 and answer.json()["error"]["code"] == "internal"


def test_redacting_a_group_chat_message_tombstones_its_attachments(
    stored: ClientFactory, owner: flow.Human, blobs: Path, migrated: Engine
) -> None:
    from tests.factory import membership
    from tests.test_group_chats import project_id

    agent = flow.agent(stored, owner)
    other = flow.human(stored, migrated, "colleague")
    membership(migrated, project_id(migrated), "member", human_id=other.id)
    chat = owner.post(BASE, {"title": "files", "participants": [agent.id, other.id]}).json()
    named = upload(agent, "shared.txt", b"shared")
    posted = agent.post(f"{BASE}/{chat['id']}/messages", {"body": "see", "attachments": [named]})
    assert posted.status_code == 201, posted.text
    done = other.post(
        f"/projects/maintainer/maity/events/{posted.json()['seq']}/redact", {"reason": "x"}
    )
    assert done.status_code == 200, done.text  # a human in the chat redacts there
    with migrated.connect() as conn:
        row = conn.execute(select(t.attachment)).one()
    assert row.deleted_reason == "redacted" and row.deleted_by == other.id
    assert not list(blobs.glob("*/*"))
    assert agent.get(f"/projects/maintainer/maity/attachments/{named}").status_code == 404


def test_naming_an_attachment_a_second_message_took_meanwhile_refuses_the_post(
    stored: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    agent = flow.agent(stored, owner)
    named = upload(agent, "twice.txt")
    first = send(agent, owner.id, [named])
    with migrated.begin() as conn:  # the later of two posts that both passed the check
        row = conn.execute(select(t.attachment)).one()
        with pytest.raises(ApiError) as refused:
            attachments.attach(conn, [row], first["seq"] + 1)
    assert refused.value.details["fields"]["attachments"] == {named: "unknown"}
    with migrated.connect() as conn:
        assert conn.execute(select(t.attachment.c.message_seq)).scalar() == first["seq"]


def test_the_sweep_leaves_a_candidate_a_message_bound_since_it_was_chosen(
    stored: ClientFactory, owner: flow.Human, blobs: Path, migrated: Engine
) -> None:
    agent = flow.agent(stored, owner)
    store = attachment_store.LocalStore(blobs)
    taken, idle = upload(agent, "taken.txt", b"sent"), upload(agent, "idle.txt", b"idle")
    with migrated.begin() as conn:
        conn.execute(update(t.attachment).values(uploaded_at=clock.now() - timedelta(hours=25)))
        candidates = conn.execute(
            select(t.attachment.c.id, t.attachment.c.project_id)
        ).all()  # both look expired when the sweep chooses
    with migrated.begin() as conn:  # then a message names one of them, before the delete
        conn.execute(update(t.attachment).where(t.attachment.c.id == taken).values(message_seq=1))
    cutoff = clock.now() - timedelta(hours=24)
    assert attachments.expire(migrated, store, candidates, cutoff) == 1
    with migrated.connect() as conn:
        left = set(conn.execute(select(t.attachment.c.id)).scalars())
    assert left == {taken}  # the bound one kept its row ...
    assert sorted(p.name for p in blobs.glob("*/*")) == [taken]  # ... and its bytes
    assert idle not in left


def test_a_blob_whose_row_appeared_after_the_sweep_looked_is_kept(
    stored: ClientFactory, owner: flow.Human, blobs: Path, migrated: Engine
) -> None:
    agent = flow.agent(stored, owner)
    named = upload(agent, "late.txt", b"late")
    store = attachment_store.LocalStore(blobs)
    [blob] = blobs.glob("*/*")
    long_ago = time.time() - attachments.BLOB_GRACE - 60
    os.utime(blob, (long_ago, long_ago))  # old enough to be a stray, but a row names it
    key = f"{blob.parent.name}/{named}"
    assert attachments.remove_stray(migrated, store, key) is False
    assert blob.exists()
    with migrated.begin() as conn:
        conn.execute(delete(t.attachment))
    assert attachments.remove_stray(migrated, store, key) is True  # no row, old: a stray
    assert not blob.exists()


def test_an_upload_past_its_24_hours_cannot_be_named_any_more(
    stored: ClientFactory, owner: flow.Human, migrated: Engine
) -> None:
    agent = flow.agent(stored, owner)
    stale = upload(agent, "stale.txt")
    with migrated.begin() as conn:
        conn.execute(update(t.attachment).values(uploaded_at=clock.now() - timedelta(hours=25)))
    refused = send_raw(agent, owner.id, [stale])
    assert refused.status_code == 400
    assert refused.json()["error"]["details"]["fields"]["attachments"] == {stale: "unknown"}
    with migrated.connect() as conn:
        assert conn.execute(select(t.attachment.c.message_seq)).scalar() is None


def test_a_stray_asks_the_store_outside_the_project_lock_and_looks_at_the_row_under_it(
    stored: ClientFactory,
    owner: flow.Human,
    blobs: Path,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """For `s3` the store's answers are network calls: none may wait under the project's lock
    (hub/context/attachments.md 7dcd4850). Only the look at the row is under it."""
    store = attachment_store.LocalStore(blobs)
    with migrated.connect() as conn:
        project = conn.execute(select(t.project.c.id)).scalar_one()
    key = attachment_store.key_of(project, "att-stray-locked")
    store.put(key, b"stray")
    long_ago = time.time() - attachments.BLOB_GRACE - 60
    os.utime(blobs / project / "att-stray-locked", (long_ago, long_ago))
    seen: list[str] = []
    real_lock, real_age, real_delete = events.lock_project, store.age, store.delete

    def lock_is_free() -> None:
        # Another transaction takes the project's lock: it would wait (and fail on the
        # timeout) if the sweep held the lock or, on SQLite, the write lock.
        with migrated.begin() as conn:
            if migrated.dialect.name == "postgresql":
                conn.execute(text("SET LOCAL lock_timeout = '2s'"))
            real_lock(conn, project)

    def lock(conn: Any, project_id: str) -> Any:
        seen.append(f"lock {project_id}")
        return real_lock(conn, project_id)

    def age(key_: str, now: float) -> float | None:
        lock_is_free()
        seen.append("age")
        return real_age(key_, now)

    def delete_(key_: str) -> None:
        lock_is_free()
        seen.append("delete")
        real_delete(key_)

    monkeypatch.setattr(events, "lock_project", lock)
    monkeypatch.setattr(store, "age", age)
    monkeypatch.setattr(store, "delete", delete_)
    assert attachments.remove_stray(migrated, store, key) is True
    assert seen == ["age", f"lock {project}", "delete"]  # the row under the lock, the store not


class _CountingStore(attachment_store.LocalStore):
    """A local store that counts the questions about one blob (`age`, a HEAD under `s3`)."""

    asked = 0

    def age(self, key: str, now: float) -> float | None:
        self.asked += 1
        return super().age(key, now)


def _old(path: Path) -> None:
    long_ago = time.time() - attachments.BLOB_GRACE - 60
    os.utime(path, (long_ago, long_ago))


def test_a_sweep_pass_costs_the_same_however_many_rows_there_are(
    stored: ClientFactory, owner: flow.Human, blobs: Path, migrated: Engine
) -> None:
    """Neither the tombstones whose bytes are gone nor the live rows with old blobs cost a pass
    anything per row: no question to the store, no transaction or lock per blob."""
    from tests.statements import count_statements

    agent = flow.agent(stored, owner)
    upload(agent, "first.txt")
    with migrated.connect() as conn:
        template = conn.execute(select(t.attachment)).one()._asdict()
    project = template["project_id"]
    store = _CountingStore(blobs)
    made = [0]

    def grow(count: int) -> None:
        """`count` live rows whose blobs are old, and `count` tombstones without bytes."""
        rows = []
        for _ in range(count):
            made[0] += 1
            live, gone = f"att-live-{made[0]}", f"att-gone-{made[0]}"
            rows.append({**template, "id": live})
            rows.append(
                {
                    **template,
                    "id": gone,
                    "deleted_at": clock.now(),
                    "deleted_by": owner.id,
                    "deleted_reason": "deleted",
                }
            )
            store.put(attachment_store.key_of(project, live), b"live")
        with migrated.begin() as conn:
            conn.execute(t.attachment.insert(), rows)
        for blob in (blobs / project).iterdir():
            _old(blob)

    def one_pass() -> tuple[int, int]:
        store.asked = 0
        done: dict[str, int] = {}
        statements = count_statements(
            migrated, lambda: done.update(attachments.sweep(migrated, store)), async_engines=False
        )
        assert done == {"expired": 0, "tombstoned": 0, "orphans": 0}
        return statements, store.asked

    grow(2)
    few = one_pass()
    grow(20)
    many = one_pass()
    assert many == few, (few, many)
    assert few[1] == 0  # the store is asked about no blob a row names
    assert len(list((blobs / project).iterdir())) == 23  # every live blob kept


@pytest.mark.parametrize("per_look", [1, 2, 500])
def test_the_sweep_reads_the_rows_of_the_listed_blobs_in_batches(
    stored: ClientFactory,
    owner: flow.Human,
    blobs: Path,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    per_look: int,
) -> None:
    """Whatever the batch, a pass removes the same: a tombstone's bytes, an old stray; and keeps
    a live row's old blob and a young stray."""
    monkeypatch.setattr(attachments, "ROWS_PER_LOOK", per_look)
    agent = flow.agent(stored, owner)
    kept, deleted_one = upload(agent, "kept.txt"), upload(agent, "deleted.txt")
    send(agent, owner.id, [kept, deleted_one])
    assert drop(agent, deleted_one).status_code == 200
    with migrated.connect() as conn:
        project = conn.execute(select(t.project.c.id)).scalar_one()
    store = _CountingStore(blobs)
    store.put(attachment_store.key_of(project, deleted_one), b"left behind")
    store.put(attachment_store.key_of(project, "att-stray-old"), b"old")
    store.put(attachment_store.key_of(project, "att-stray-young"), b"young")
    for name in (kept, deleted_one, "att-stray-old"):
        _old(blobs / project / name)
    count = attachments.sweep(migrated, store, expiring=False, apply=False)
    assert count == {"expired": 0, "tombstoned": 1, "orphans": 1}
    assert len(list((blobs / project).iterdir())) == 4  # counted, not removed
    assert attachments.sweep(migrated, store) == count
    left = sorted(p.name for p in (blobs / project).iterdir())
    assert left == sorted([kept, "att-stray-young"])
    assert store.asked == 4  # the two strays, once per pass: never a blob a row names


def test_the_sweep_pages_keys_and_expired_pending_within_its_budget_across_passes(
    stored: ClientFactory,
    owner: flow.Human,
    blobs: Path,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With more keys and expired pending uploads than one pass's budget, each pass stays
    within its budget, keeps its cursor across runs, cleans everything over several passes,
    never removes live rows or young strays, wraps around, and recovers after a restart."""
    monkeypatch.setattr(attachments, "ROWS_PER_LOOK", 2)
    monkeypatch.setattr(attachments, "EXPIRE_PER_PASS", 3)
    monkeypatch.setattr(attachments, "KEYS_PER_PASS", 4)
    agent = flow.agent(stored, owner)
    seed_id = upload(agent, "seed.txt")
    send(agent, owner.id, [seed_id])
    with migrated.connect() as conn:
        template = conn.execute(select(t.attachment)).one()._asdict()
    project = template["project_id"]
    store = attachment_store.LocalStore(blobs)

    old_time = clock.now() - attachments.PENDING_FOR - timedelta(minutes=10)
    pending_ids = [f"att-00-pend-{i:02d}" for i in range(7)]  # 7 > EXPIRE_PER_PASS (3)
    live_ids = [f"att-01-live-{i:02d}" for i in range(4)]
    tomb_ids = [f"att-02-tomb-{i:02d}" for i in range(4)]
    old_strays = [f"att-03-stray-old-{i:02d}" for i in range(5)]
    young_strays = [f"att-04-stray-young-{i:02d}" for i in range(2)]

    rows = []
    for aid in pending_ids:
        rows.append({**template, "id": aid, "message_seq": None, "uploaded_at": old_time})
        store.put(attachment_store.key_of(project, aid), b"pending")
    for aid in live_ids:
        rows.append({**template, "id": aid})
        store.put(attachment_store.key_of(project, aid), b"live")
    for aid in tomb_ids:
        rows.append(
            {
                **template,
                "id": aid,
                "deleted_at": clock.now(),
                "deleted_by": owner.id,
                "deleted_reason": "deleted",
            }
        )
        store.put(attachment_store.key_of(project, aid), b"tomb")
    for aid in old_strays:
        store.put(attachment_store.key_of(project, aid), b"old-stray")
    for aid in young_strays:
        store.put(attachment_store.key_of(project, aid), b"young-stray")
    with migrated.begin() as conn:
        conn.execute(t.attachment.insert(), rows)
    for aid in (*live_ids, *tomb_ids, *old_strays):
        _old(blobs / project / aid)

    state = attachments.SweepState()
    totals = {"expired": 0, "tombstoned": 0, "orphans": 0}
    passes: list[dict[str, int]] = []
    for _ in range(10):
        done = attachments.sweep(migrated, store, state=state)
        assert done["expired"] <= 3
        assert done["tombstoned"] + done["orphans"] <= 4
        passes.append(done)
        for k in totals:
            totals[k] += done[k]
        if (
            not state.cursors
            and state.after_project is None
            and done
            == {
                "expired": 0,
                "tombstoned": 0,
                "orphans": 0,
            }
        ):
            break

    # First pass stayed within budget and did not finish everything in one shot.
    assert passes[0]["expired"] == 3
    assert sum(passes[0].values()) < len(pending_ids) + len(tomb_ids) + len(old_strays)
    assert totals == {
        "expired": len(pending_ids),
        "tombstoned": len(tomb_ids),
        "orphans": len(old_strays),
    }
    left = sorted(p.name for p in (blobs / project).iterdir())
    assert left == sorted([seed_id, *live_ids, *young_strays])
    assert state.cursors == {} and state.after_project is None

    # Wrap-around: a new stray sorting before the live keys is cleaned on the next cycle.
    store.put(attachment_store.key_of(project, "att-00-after-wrap"), b"wrap")
    _old(blobs / project / "att-00-after-wrap")
    wrap_done = attachments.sweep(migrated, store, state=state)
    assert wrap_done["orphans"] == 1
    assert not (blobs / project / "att-00-after-wrap").exists()

    # Simulated restart: a fresh SweepState mid-cycle safely re-scans from the start and
    # still cleans every stray across passes without touching live blobs.
    store.put(attachment_store.key_of(project, "att-99-after-restart"), b"restart")
    _old(blobs / project / "att-99-after-restart")
    restarted = attachments.SweepState()
    cleaned_after_restart = 0
    for _ in range(6):
        cleaned_after_restart += attachments.sweep(migrated, store, state=restarted)["orphans"]
        if not restarted.cursors and restarted.after_project is None:
            break
    assert cleaned_after_restart == 1
    assert sorted(p.name for p in (blobs / project).iterdir()) == sorted(
        [seed_id, *live_ids, *young_strays]
    )


def test_the_sweep_rotates_projects_and_worker_keeps_progress(
    stored: ClientFactory,
    owner: flow.Human,
    blobs: Path,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When one project exhausts the pass budget, the next pass moves to the following project
    first so a large project cannot starve a small one; Worker keeps that state across ticks."""
    monkeypatch.setattr(attachments, "ROWS_PER_LOOK", 2)
    monkeypatch.setattr(attachments, "KEYS_PER_PASS", 2)
    agent_a = flow.agent(stored, owner)
    seed_a = upload(agent_a, "a.txt")
    send(agent_a, owner.id, [seed_a])
    with migrated.connect() as conn:
        proj_a = conn.execute(select(t.project.c.id)).scalar_one()

    # Create a second project that sorts after proj_a (or before — we pick its id explicitly).
    proj_b = f"{proj_a}-z"
    with migrated.begin() as conn:
        row_a = conn.execute(select(t.project).where(t.project.c.id == proj_a)).one()._asdict()
        conn.execute(
            t.project.insert().values(
                **{**row_a, "id": proj_b, "slug": "second-proj", "name": "Second Project"}
            )
        )

    store = attachment_store.LocalStore(blobs)
    for i in range(4):
        key = attachment_store.key_of(proj_a, f"att-a-{i:02d}")
        store.put(key, b"stray-a")
        _old(blobs / proj_a / f"att-a-{i:02d}")
    key_b = attachment_store.key_of(proj_b, "att-b-00")
    store.put(key_b, b"stray-b")
    _old(blobs / proj_b / "att-b-00")

    worker = attachments.Worker(migrated, store)
    import threading

    from maity_hub import worker_runs

    claim = worker_runs.Claim(None, "attachments", "test-pod", threading.Event())
    # Pass 1: spends its budget of 2 keys in proj_a (seed_a + att-a-00), leaving proj_b untouched.
    worker.step(claim)
    assert (blobs / proj_b / "att-b-00").exists()
    assert proj_a in worker._state.cursors
    assert worker._state.after_project == proj_a

    # Pass 2: starts after proj_a -> visits proj_b first and cleans att-b-00 right away!
    worker.step(claim)
    assert not (blobs / proj_b / "att-b-00").exists()

    # Remaining passes finish proj_a without deleting its live blob.
    for _ in range(4):
        worker.step(claim)
    assert sorted(p.name for p in (blobs / proj_a).iterdir()) == [seed_a]
    assert worker._state.cursors == {}
