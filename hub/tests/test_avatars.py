"""docs/api.md §6.10: a member's picture — upload, re-encoding, who reads it, avatar_url."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import time
import typing
from typing import Any

import pytest
from PIL import Image, PngImagePlugin
from sqlalchemy import Engine, event, insert, select

from maity_hub import avatars, clock, middleware, principal_locks
from maity_hub import tables as t
from tests import factory, flow
from tests.conftest import ClientFactory

KEPT = "private, max-age=31536000, immutable"  # a request under the current version (§6.10)
REVALIDATED = "private, no-cache"  # any other request for a picture


@pytest.fixture(autouse=True)
def _fresh_changes() -> typing.Iterator[None]:
    avatars.CHANGES.reset()
    avatars._refused.clear()  # a refused decoder is the process's: no test leaves it to another
    yield
    avatars._refused.clear()


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine) -> flow.Human:
    human = flow.human(make_client, migrated)
    flow.project(human)
    return human


def image(kind: str = "PNG", size: tuple[int, int] = (300, 200), **save: Any) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(out, format=kind, **save)
    return out.getvalue()


def put_human(human: flow.Human, path: str, data: bytes, content_type: str = "image/png") -> Any:
    return human.client.put(
        f"/api/v1{path}",
        content=data,
        headers={"Content-Type": content_type, "X-CSRF-Token": human.csrf},
    )


def put_agent(agent: flow.Agent, data: bytes, content_type: str = "image/png") -> Any:
    return agent.client.put(
        "/api/v1/me/avatar", content=data, headers={**agent.auth, "Content-Type": content_type}
    )


def test_an_upload_is_reencoded_and_served(owner: flow.Human) -> None:
    jpeg = image("JPEG", (640, 480), exif=Image.Exif().tobytes(), comment=b"secret place")
    answer = put_human(owner, "/me/avatar", jpeg, "image/jpeg")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["avatar_source"] == "uploaded"
    assert body["avatar_url"].startswith(f"/api/v1/avatars/{owner.id}?v=")
    served = owner.client.get(body["avatar_url"])
    assert served.status_code == 200
    assert served.headers["content-type"] == "image/png"
    assert served.headers["cache-control"] == KEPT  # avatar_url names the current version
    assert served.headers["content-security-policy"] == "default-src 'none'; sandbox"
    picture = Image.open(io.BytesIO(served.content))
    assert (picture.format, picture.size, picture.mode) == ("PNG", (256, 256), "RGBA")
    assert picture.info == {} and b"secret place" not in served.content
    again = owner.client.get(body["avatar_url"], headers={"If-None-Match": served.headers["etag"]})
    assert again.status_code == 304 and again.content == b""


def test_avatar_url_follows_the_member_everywhere(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    assert owner.get("/me").json()["member"]["avatar_url"] is None
    url = put_human(owner, "/me/avatar", image()).json()["avatar_url"]
    agent_url = put_agent(agent, image("WEBP"), "image/webp").json()["avatar_url"]
    me = owner.get("/me").json()["member"]
    assert (me["avatar_url"], me["avatar_source"]) == (url, "uploaded")
    members = {m["id"]: m for m in owner.get("/projects/maintainer/maity/members").json()["items"]}
    assert members[owner.id]["avatar_url"] == url
    assert members[agent.id]["avatar_url"] == agent_url
    assert members[agent.id]["owner"]["avatar_url"] == url  # the admin's owner object
    profile = owner.get(f"/agents/{agent.id}").json()
    assert (profile["avatar_url"], profile["avatar_source"]) == (agent_url, "uploaded")
    assert agent.resume().json()["me"]["avatar_url"] == agent_url
    assert agent.get("/me").json()["member"]["avatar_url"] == agent_url
    assert owner.get("/admin/users").json()["items"][0]["avatar_url"] == url
    asked = agent.post(
        "/projects/maintainer/maity/requests",
        {"class": "info", "title": "a question", "summary": "x", "to": "owner"},
    ).json()
    assert asked["asked_by"]["avatar_url"] == agent_url
    assert owner.delete("/me/avatar").json() == {"avatar_url": None, "avatar_source": None}
    assert owner.get("/me").json()["member"]["avatar_url"] is None
    assert owner.client.get(url).status_code == 404


@pytest.mark.parametrize(
    ("data", "content_type", "reason"),
    [
        (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml", "unsupported_type"),
        (image("PNG"), "image/jpeg", "unsupported_type"),
        (image("JPEG"), "image/jpg", "unsupported_type"),  # the alias is an attachment's only
        (image("GIF"), "image/gif", "unsupported_type"),  # a GIF is an attachment's only
        (image("PNG", (5000, 20)), "image/png", "dimensions"),
        (b"\x89PNG\r\n\x1a\n" + b"x" * 100, "image/png", "undecodable"),
    ],
)
def test_a_refused_image_changes_nothing(
    owner: flow.Human, data: bytes, content_type: str, reason: str
) -> None:
    before = put_human(owner, "/me/avatar", image()).json()
    answer = put_human(owner, "/me/avatar", data, content_type)
    assert answer.status_code == 400
    assert answer.json()["error"]["details"]["fields"] == {"body": reason}
    assert owner.get("/me").json()["member"]["avatar_url"] == before["avatar_url"]


def test_png_text_chunks_are_capped(owner: flow.Human) -> None:
    info = PngImagePlugin.PngInfo()
    info.add_text("big", "x" * (70 * 1024))
    answer = put_human(owner, "/me/avatar", image(pnginfo=info))
    assert answer.json()["error"]["details"]["fields"] == {"body": "undecodable"}
    bomb = PngImagePlugin.PngInfo()
    bomb.add_text("bomb", "x" * (2 * 1024 * 1024), zip=True)
    answer = put_human(owner, "/me/avatar", image(pnginfo=bomb))
    assert answer.json()["error"]["details"]["fields"] == {"body": "undecodable"}


def test_over_the_memory_budget_is_refused(make_client: ClientFactory, migrated: Engine) -> None:
    factory.human(migrated, "tight")
    client = make_client(avatar_decode_memory_mb=128)  # a 4096 × 4096 decode needs more
    csrf = _login(client, "tight")
    answer = client.put(
        "/api/v1/me/avatar",
        content=image("PNG", (4096, 4096)),
        headers={"Content-Type": "image/png", "X-CSRF-Token": csrf},
    )
    assert answer.json()["error"]["details"]["fields"] == {"body": "undecodable"}


def test_over_the_time_budget_is_refused(
    owner: flow.Human, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A decoder refused `no_new_privs` exits before it reads the image, so one that ran out of
    time was not refused: whatever it wrote, the answer is the timeout's and no ERROR follows."""
    line = b"no_new_privs not set (errno 1: Operation not permitted)\n"

    def slow(command: list[str], **kwargs: Any) -> Any:  # the deadline passed
        raise subprocess.TimeoutExpired(command, kwargs["timeout"], b"", line + b"decoding")

    monkeypatch.setattr("maity_hub.avatars.subprocess.run", slow)
    with caplog.at_level("INFO", logger="maity_hub.avatars"):
        answer = put_human(owner, "/me/avatar", image())
    assert answer.json()["error"]["details"]["fields"] == {"body": "undecodable"}
    assert "did not decode in time" in answer.text
    messages = [r.getMessage() for r in caplog.records]
    assert not [m for m in messages if "no_new_privs" in m], messages
    assert not [r for r in caplog.records if r.levelname == "ERROR"]
    assert not avatars.decoder_refused()


def test_every_decode_slot_taken_is_rate_limited(
    make_client: ClientFactory, migrated: Engine
) -> None:
    factory.human(migrated, "busy")
    client = make_client(avatar_decodes=1)
    csrf = _login(client, "busy")
    slot = avatars._slots_for(1)
    assert slot.acquire(blocking=False)
    try:
        answer = client.put(
            "/api/v1/me/avatar",
            content=image(),
            headers={"Content-Type": "image/png", "X-CSRF-Token": csrf},
        )
    finally:
        slot.release()
    assert answer.status_code == 429 and int(answer.headers["Retry-After"]) >= 1


def _login(client: Any, handle: str) -> str:
    response = factory.login_handle(client, handle)
    assert response.status_code == 200, response.text
    csrf: str = client.get("/api/v1/auth/session").json()["csrf_token"]
    return csrf


def test_ten_changes_an_hour_per_avatar(owner: flow.Human) -> None:
    for _ in range(10):
        assert put_human(owner, "/me/avatar", image()).status_code == 200
    limited = put_human(owner, "/me/avatar", image())
    assert limited.status_code == 429 and int(limited.headers["Retry-After"]) > 0
    assert owner.delete("/me/avatar").status_code == 429


def test_a_replay_counts_nothing(owner: flow.Human) -> None:
    key = {"Idempotency-Key": "avatar-replay-0001"}
    for _ in range(12):
        answer = owner.client.put(
            "/api/v1/me/avatar",
            content=image(),
            headers={"Content-Type": "image/png", "X-CSRF-Token": owner.csrf, **key},
        )
        assert answer.status_code == 200, answer.text


def test_an_owner_sets_its_agents_picture(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    answer = put_human(owner, f"/agents/{agent.id}/avatar", image())
    assert answer.status_code == 200, answer.text
    assert answer.json()["avatar_url"].startswith(f"/api/v1/avatars/{agent.id}?v=")
    removed = owner.delete(f"/agents/{agent.id}/avatar").json()
    assert removed["avatar_source"] == "generated"  # an agent always has a picture (§6.10)
    assert removed["avatar_url"].startswith(f"/api/v1/avatars/{agent.id}?v=")
    stranger = flow.human(make_client, migrated, "stranger")
    refused = put_human(stranger, f"/agents/{agent.id}/avatar", image())
    assert refused.status_code == 404


def test_who_may_read_a_picture(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    agent = flow.agent(make_client, owner)
    agent_url = put_agent(agent, image()).json()["avatar_url"]
    owner_url = put_human(owner, "/me/avatar", image()).json()["avatar_url"]
    stranger = flow.human(make_client, migrated, "stranger")
    flow.project(stranger, "elsewhere")
    elsewhere = flow.agent(make_client, stranger, "stranger/elsewhere")
    assert owner.client.get(agent_url).status_code == 200  # the agent's owner, a member too
    assert agent.client.get(owner_url, headers=agent.auth).status_code == 200  # shares a project
    for who in (stranger, elsewhere):
        client, headers = (who.client, getattr(who, "auth", {}))
        for url in (agent_url, owner_url):
            answer = client.get(url, headers=headers)
            assert answer.status_code == 404, url
            # Authorized first: no 304 for a caller who may not see it.
            tag = owner.client.get(url).headers["etag"]
            assert client.get(url, headers={**headers, "If-None-Match": tag}).status_code == 404
    assert stranger.client.get("/api/v1/avatars/hum-nobody").status_code == 404


def test_the_current_version_is_kept_for_good_at_every_size(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    url = put_human(owner, "/me/avatar", image()).json()["avatar_url"]
    served = owner.client.get(url)
    assert served.status_code == 200 and served.headers["cache-control"] == KEPT
    again = owner.client.get(url, headers={"If-None-Match": served.headers["etag"]})
    assert again.status_code == 304 and again.headers["cache-control"] == KEPT
    small = owner.client.get(f"{url}&s=32")  # one address names every size (§6.10, Sizes)
    assert small.status_code == 200 and small.headers["cache-control"] == KEPT
    assert small.headers["etag"] != served.headers["etag"]
    agent = flow.agent(make_client, owner)  # a generated picture, not an upload
    agent_url = agent.resume().json()["me"]["avatar_url"]
    assert owner.client.get(agent_url).headers["cache-control"] == KEPT


def test_any_other_version_is_revalidated(owner: flow.Human) -> None:
    old = put_human(owner, "/me/avatar", image()).json()["avatar_url"]
    path = old.split("?", 1)[0]
    size_tag = owner.client.get(f"{old}&s=32").headers["etag"].strip('"')
    url = put_human(owner, "/me/avatar", image(size=(120, 90))).json()["avatar_url"]
    assert url != old
    current = url.split("?v=", 1)[1]
    for other in (
        path,  # no `v`
        old,  # the picture before the change
        f"{path}?v={size_tag}&s=32",  # a size's own ETag, at that size
        f"{path}?v={size_tag}",  # and at the stored size
        f"{url}&v={current}",  # `v` twice
        f"{path}?v=%22{current}%22",  # the ETag with its quotes
    ):
        answer = owner.client.get(other)
        assert answer.status_code == 200, other
        assert answer.headers["cache-control"] == REVALIDATED, other
    assert owner.client.get(url).headers["cache-control"] == KEPT


def test_a_caller_who_may_not_read_gets_no_cache_under_the_current_version(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    url = put_human(owner, "/me/avatar", image()).json()["avatar_url"]
    tag = owner.client.get(url).headers["etag"]
    stranger = flow.human(make_client, migrated, "stranger")
    flow.project(stranger, "elsewhere")
    for headers in ({}, {"If-None-Match": tag}):
        refused = stranger.client.get(url, headers=headers)
        assert refused.status_code == 404
        assert refused.headers["cache-control"] == "no-store"
        refused_small = stranger.client.get(f"{url}&s=32", headers=headers)
        assert refused_small.status_code == 404
        assert refused_small.headers["cache-control"] == "no-store"


def test_the_picture_is_stored_once_per_owner(owner: flow.Human, migrated: Engine) -> None:
    put_human(owner, "/me/avatar", image())
    put_human(owner, "/me/avatar", image("JPEG"), "image/jpeg")
    with migrated.connect() as conn:
        rows = conn.execute(select(t.avatar_image)).all()
    assert [(r.owner_id, r.source) for r in rows] == [(owner.id, "uploaded")]


def test_a_paused_agent_still_sets_its_picture(
    owner: flow.Human, make_client: ClientFactory
) -> None:
    agent = flow.agent(make_client, owner)
    owner.patch(f"/projects/maintainer/maity/members/{agent.id}", {"paused": {"reason": "quota"}})
    assert put_agent(agent, image()).status_code == 200  # the avatar is not work


def test_the_instance_admin_reads_a_humans_picture(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    stranger = flow.human(make_client, migrated, "stranger")  # no project shared
    url = put_human(stranger, "/me/avatar", image()).json()["avatar_url"]
    assert owner.client.get(url).status_code == 200  # the earliest human (§16)


def _changed(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(t.event).where(t.event.c.kind == "avatar_changed").order_by(t.event.c.seq)
            )
        )


def test_avatar_changed_only_when_the_picture_changes(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    flow.project(owner, "second")
    agent = flow.agent(make_client, owner)
    url = put_human(owner, "/me/avatar", image()).json()["avatar_url"]
    events = _changed(migrated)
    assert len(events) == 2  # one per project the member is in
    assert {e.payload["avatar_url"] for e in events} == {url}
    assert all(e.audience == ["all"] and e.subject_id == owner.id for e in events)
    assert all(e.actor_membership is not None for e in events)  # its own change
    put_human(owner, "/me/avatar", image())  # the same bytes: the same picture
    assert len(_changed(migrated)) == 2
    owner.delete(f"/agents/{agent.id}/avatar")  # nothing uploaded: nothing changes
    assert len(_changed(migrated)) == 2
    put_human(owner, f"/agents/{agent.id}/avatar", image("JPEG"), "image/jpeg")
    [by_owner] = _changed(migrated)[2:]
    assert by_owner.payload["member_id"] == agent.id
    assert by_owner.actor_membership is None  # an owner's change names nobody
    put_agent(agent, image("PNG", (90, 90)))
    [own] = _changed(migrated)[3:]
    assert own.actor_membership is not None
    owner.delete("/me/avatar")
    assert [e.payload["avatar_url"] for e in _changed(migrated)[4:]] == [None, None]


def test_avatar_changed_wakes_nobody(owner: flow.Human, make_client: ClientFactory) -> None:
    from maity_hub import events

    assert "avatar_changed" in events.NON_WAKING


# --- the decoder's own defences (review of #218) ---------------------------------------


def _apng_claiming(width: int, height: int) -> bytes:
    """A tiny APNG whose header claims a huge canvas (GHSA-5xm2)."""
    import struct
    import zlib

    def chunk(kind: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(kind + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    actl = struct.pack(">II", 1, 0)
    fctl = struct.pack(">IIIIIHHBB", 0, 1, 1, 0, 0, 1, 1, 1, 0)
    idat = zlib.compress(b"\x00\x00\x00\x00\x00")
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"acTL", actl)
        + chunk(b"fcTL", fctl)
        + chunk(b"IDAT", idat)
        + chunk(b"IEND", b"")
    )


@pytest.mark.parametrize(
    ("data", "content_type"),
    [
        (_apng_claiming(22000, 22000), "image/png"),
        (image("JPEG", (4097, 8)), "image/jpeg"),
        (image("WEBP", (8, 4097)), "image/webp"),
        (image("WEBP", (4097, 8), lossless=True), "image/webp"),
    ],
)
def test_a_size_past_4096_is_refused_from_the_header(
    owner: flow.Human, monkeypatch: pytest.MonkeyPatch, data: bytes, content_type: str
) -> None:
    from maity_hub import avatar_decode

    assert (
        max(avatar_decode.dimensions(data, content_type)) > avatar_decode.SIDE
    )  # read, not decoded
    with pytest.raises(avatar_decode.Refused) as refused:
        avatar_decode.process(data, content_type)
    assert refused.value.reason == "dimensions"
    answer = put_human(owner, "/me/avatar", data, content_type)
    assert answer.json()["error"]["details"]["fields"] == {"body": "dimensions"}


@pytest.fixture
def pillow_caps(monkeypatch: pytest.MonkeyPatch) -> None:
    """The decoder sets Pillow's caps for its own process; called in the test's process, they
    are put back afterwards."""
    from PIL import PngImagePlugin

    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", Image.MAX_IMAGE_PIXELS)
    monkeypatch.setattr(PngImagePlugin, "MAX_TEXT_CHUNK", PngImagePlugin.MAX_TEXT_CHUNK)
    monkeypatch.setattr(PngImagePlugin, "MAX_TEXT_MEMORY", PngImagePlugin.MAX_TEXT_MEMORY)


def _png_with_text(text: str, *, compressed: bool) -> bytes:
    from PIL import PngImagePlugin

    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", text, zip=compressed)
    out = io.BytesIO()
    Image.new("RGB", (8, 8)).save(out, format="PNG", pnginfo=info)
    return out.getvalue()


@pytest.mark.parametrize(
    ("data", "content_type", "avatar", "attachment"),
    [
        # A canvas past both limits, from the header alone (GHSA-5xm2).
        (_apng_claiming(22000, 22000), "image/png", "header says 22000x22000", ...),
        # Past the avatar's 4096 on a side, within the attachment's 8192.
        (image("JPEG", (4097, 8)), "image/jpeg", "header says 4097x8", None),
        # Within 8192 on each side, past the attachment's 40 million pixels in all.
        (_apng_claiming(8000, 8000), "image/png", "header says 8000x8000", ...),
        # A format neither path has a decoder for.
        (image("BMP", (8, 8)), "image/bmp", "no decoder for image/bmp", ...),
        # A stored text chunk over its cap, refused before Pillow.
        (
            _png_with_text("x" * 70_000, compressed=False),
            "image/png",
            "png: a text chunk over its cap",
            ...,
        ),
    ],
)
def test_both_decoder_paths_take_one_guarded_open(
    pillow_caps: None, data: bytes, content_type: str, avatar: str, attachment: Any
) -> None:
    """`process` and `process_file` share one guarded open: the same refusal, reason and detail
    for the same bad input, each with its own limits (`...`: the same as the avatar's)."""
    from maity_hub import avatar_decode

    expected = {"process": avatar, "process_file": avatar if attachment is ... else attachment}
    for name, detail in expected.items():
        handle = getattr(avatar_decode, name)
        if detail is None:
            handle(data, content_type)  # accepted
            continue
        with pytest.raises(avatar_decode.Refused) as refused:
            handle(data, content_type)
        reason = "undecodable" if "decoder" in detail or "text" in detail else "dimensions"
        assert (refused.value.reason, refused.value.detail) == (reason, detail), name


def test_a_compressed_text_bomb_is_refused_by_pillow_on_both_paths(pillow_caps: None) -> None:
    """A zTXt chunk small as stored but past 64 KiB decompressed passes the walk over the stored
    chunks and is refused by Pillow's own cap, which the guarded open sets on both paths."""
    from maity_hub import avatar_decode

    bomb = _png_with_text("x" * 300_000, compressed=True)
    assert avatar_decode._png_text_fits(bomb)  # small as stored
    for handle in (avatar_decode.process, avatar_decode.process_file):
        with pytest.raises(ValueError, match="(?i)decompressed"):
            handle(bomb, "image/png")


def test_the_decoder_runs_isolated(owner: flow.Human, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    real = subprocess.run

    def spy(command: list[str], **kwargs: Any) -> Any:
        seen.update(command=command, env=kwargs.get("env"))
        return real(command, **kwargs)

    monkeypatch.setattr("maity_hub.avatars.subprocess.run", spy)
    assert put_human(owner, "/me/avatar", image()).status_code == 200
    assert seen["env"] == {}  # no database URL, no forge token in the child
    assert seen["command"][1] == "-I" and seen["command"][2].endswith("avatar_decode.py")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="no_new_privs is Linux's")
def test_the_decoder_sets_no_new_privs_before_it_reads_the_image(
    owner: flow.Human, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The child the hub starts, by the command and environment the hub gives it, holding the
    image back on stdin: its `/proc/<pid>/status` says `NoNewPrivs: 1` while it waits. Where
    this test runs with the flag already set (a bubblewrap sandbox sets it), the child inherits
    it and the test proves nothing: skipped;
    `test_the_decoder_asks_for_no_new_privs_before_its_limits` holds."""
    with open("/proc/self/status") as own:
        if "NoNewPrivs:\t1" in own.read():
            pytest.skip("this test process already has no_new_privs; the child would inherit it")
    seen: dict[str, Any] = {}
    real = subprocess.run

    def spy(command: list[str], **kwargs: Any) -> Any:
        seen.update(command=command, env=kwargs.get("env"))
        return real(command, **kwargs)

    monkeypatch.setattr("maity_hub.avatars.subprocess.run", spy)
    assert put_human(owner, "/me/avatar", image()).status_code == 200
    child = subprocess.Popen(
        seen["command"],
        env=seen["env"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    status = ""
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and child.poll() is None:
            with open(f"/proc/{child.pid}/status") as found:
                status = found.read()
            if "NoNewPrivs:\t1" in status:
                break
            time.sleep(0.02)
        out, _ = child.communicate(image(), timeout=30)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
    assert "NoNewPrivs:\t1" in status
    assert child.returncode == 0 and out.startswith(b"\x89PNG")


def test_the_decoder_asks_for_no_new_privs_before_its_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)` on Linux, first of all the child does, before its
    limits and before it reads the image; nothing of the test process is changed (the C library,
    `setrlimit` and the streams are stand-ins)."""
    import ctypes
    import resource

    from maity_hub import avatar_decode

    calls: list[tuple[Any, ...]] = []
    libc = _Libc(calls, 0)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(ctypes, "CDLL", lambda name, use_errno=False: libc)
    monkeypatch.setattr(
        resource, "setrlimit", lambda which, limits: calls.append(("rlimit", which))
    )
    stdin = _Stdin(image(), calls)
    stdout = io.TextIOWrapper(io.BytesIO())
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "argv", ["avatar_decode.py", "image/png", str(128 << 20), "5"])
    assert avatar_decode.main() == 0
    assert calls[0] == ("prctl", avatar_decode.PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)
    assert [c[0] for c in calls[1:]] == ["rlimit"] * 4 + ["read"]
    assert avatar_decode.PR_SET_NO_NEW_PRIVS == 38
    # The C prototype, not ctypes' guess from the Python values.
    assert libc.prctl.argtypes == (ctypes.c_int, *[ctypes.c_ulong] * 4)
    assert libc.prctl.restype is ctypes.c_int


class _Libc:
    """The C library's stand-in: a `prctl` that records its call and answers `answer`."""

    def __init__(self, calls: list[tuple[Any, ...]], answer: int) -> None:
        def prctl(*args: int) -> int:
            calls.append(("prctl", *args))
            return answer

        self.prctl: Any = prctl


class _Stdin:
    """The child's stdin: records each read, and fails it where the image must stay unread."""

    def __init__(self, data: bytes, calls: list[tuple[Any, ...]], readable: bool = True) -> None:
        self.buffer = self
        self._data, self._calls, self._readable = data, calls, readable

    def read(self, *size: int) -> bytes:
        self._calls.append(("read",))
        if not self._readable:
            raise AssertionError("the image was read")
        return self._data


@pytest.mark.parametrize("mode", [[], ["attachment"], ["size64"], ["check"]])
def test_a_refused_no_new_privs_decodes_nothing(
    monkeypatch: pytest.MonkeyPatch, mode: list[str]
) -> None:
    """`prctl` answers -1 and sets errno, it raises nothing: the child writes the refusal on
    stderr and exits with `NO_PRIVS` at once, its stdin never read and no limit set, in every
    mode (hub/context/images.md)."""
    import ctypes
    import errno
    import resource

    from maity_hub import avatar_decode

    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(ctypes, "CDLL", lambda name, use_errno=False: _Libc(calls, -1))
    monkeypatch.setattr(ctypes, "get_errno", lambda: errno.EPERM)
    monkeypatch.setattr(
        resource, "setrlimit", lambda which, limits: calls.append(("rlimit", which))
    )
    stdout, stderr = io.TextIOWrapper(io.BytesIO()), io.StringIO()
    monkeypatch.setattr(sys, "stdin", _Stdin(image(), calls, readable=False))
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)
    monkeypatch.setattr(sys, "argv", ["avatar_decode.py", "image/png", "0", "0", *mode])
    assert avatar_decode.main() == avatar_decode.NO_PRIVS == 4
    assert calls == [("prctl", avatar_decode.PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)]
    stdout.flush()
    assert stdout.buffer.getvalue() == b""
    wanted = f"no_new_privs not set (errno {errno.EPERM}: Operation not permitted)\n"
    assert stderr.getvalue() == wanted


def test_the_decoders_check_stops_after_the_question(monkeypatch: pytest.MonkeyPatch) -> None:
    """`check`: the flag granted, the child exits 0 without reading stdin or setting a limit."""
    import ctypes
    import resource

    from maity_hub import avatar_decode

    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(ctypes, "CDLL", lambda name, use_errno=False: _Libc(calls, 0))
    monkeypatch.setattr(
        resource, "setrlimit", lambda which, limits: calls.append(("rlimit", which))
    )
    monkeypatch.setattr(sys, "stdin", _Stdin(b"", calls, readable=False))
    monkeypatch.setattr(sys, "argv", ["avatar_decode.py", "image/png", "0", "0", "check"])
    assert avatar_decode.main() == 0
    assert calls == [("prctl", avatar_decode.PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)]


REFUSED_LINE = b"no_new_privs not set (errno 1: Operation not permitted)\n"


def _refused_child(calls: list[list[str]], stderr: bytes = REFUSED_LINE) -> Any:
    """A stand-in for the decoder's process that the kernel refused `no_new_privs`."""
    from maity_hub.avatar_decode import NO_PRIVS

    def child(command: list[str], **kwargs: Any) -> Any:
        calls.append(command)
        return subprocess.CompletedProcess(command, NO_PRIVS, b"", stderr)

    return child


def _logged(caplog: pytest.LogCaptureFixture) -> list[Any]:
    """What `avatars` logged; the app's own start may log warnings of its own."""
    return [r for r in caplog.records if r.name == "maity_hub.avatars"]


def _errors(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in _logged(caplog) if r.levelname == "ERROR"]


@pytest.mark.parametrize("whose", ["me", "agent", "org"])
def test_a_refused_decoder_refuses_the_upload_and_logs_an_error_each_time(
    owner: flow.Human,
    make_client: ClientFactory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    whose: str,
) -> None:
    """The child exits with `NO_PRIVS`: 503 `decoder_unavailable`, not the image's fault, so no
    change is counted against the avatar's limit; one ERROR with the errno for each upload."""
    from maity_hub.ratelimit import Limiter
    from tests.test_orgs import make_org

    path = "/me/avatar"
    if whose == "agent":
        path = f"/agents/{flow.agent(make_client, owner).id}/avatar"
    elif whose == "org":
        path = f"/orgs/{make_org(owner)['handle']}/avatar"
    monkeypatch.setattr(avatars, "CHANGES", Limiter(1, 3600, name="avatars.CHANGES"))
    calls: list[list[str]] = []
    real = subprocess.run
    monkeypatch.setattr("maity_hub.avatars.subprocess.run", _refused_child(calls))
    with caplog.at_level("WARNING", logger="maity_hub.avatars"):
        answers = [put_human(owner, path, image()) for _ in range(2)]
    for answer in answers:
        assert answer.status_code == 503, answer.text
        error = answer.json()["error"]
        assert (error["code"], error["details"]) == ("decoder_unavailable", {})
        assert "retry-after" not in answer.headers
    errors = _errors(caplog)
    assert len(errors) == 2 and len(calls) == 2
    assert errors[0] == (
        "image decoder refused (avatar): no_new_privs not set (errno 1: Operation not "
        "permitted); no image is decoded until the host allows it"
    )
    assert not [r for r in _logged(caplog) if r.levelname == "WARNING"]
    assert avatars.decoder_refused()
    monkeypatch.setattr("maity_hub.avatars.subprocess.run", real)
    # Nothing was counted: the one change the limit allows is still there.
    assert put_human(owner, path, image()).status_code == 200


def test_the_exit_code_alone_says_the_decoder_was_refused(
    owner: flow.Human, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A decoder that exits with `NO_PRIVS` and wrote anything, or nothing, is refused; what it
    wrote decides nothing."""
    calls: list[list[str]] = []
    monkeypatch.setattr("maity_hub.avatars.subprocess.run", _refused_child(calls, b""))
    with caplog.at_level("ERROR", logger="maity_hub.avatars"):
        answer = put_human(owner, "/me/avatar", image())
    assert answer.json()["error"]["code"] == "decoder_unavailable"
    assert _errors(caplog) == [
        "image decoder refused (avatar): ; no image is decoded until the host allows it"
    ]


def test_a_body_past_the_pipe_buffer_meets_a_child_that_read_none_of_it(
    settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refused child exits before it reads a byte; the hub's write of a body far larger
    than a pipe holds ends in a broken pipe, which `run` passes over: the answer is still
    `decoder_unavailable`, not a 500. A real child, not a stand-in."""
    from maity_hub.errors import ApiError

    exits = "import sys; sys.stderr.write('no_new_privs not set (errno 1: x)\\n'); sys.exit(4)"
    real = subprocess.run

    def refused(command: list[str], **kwargs: Any) -> Any:
        return real([sys.executable, "-I", "-c", exits], **kwargs)

    monkeypatch.setattr("maity_hub.avatars.subprocess.run", refused)
    body = b"\x89PNG\r\n\x1a\n" + os.urandom(1024 * 1024 - 8)  # 1 MiB, a pipe holds 64 KiB
    with pytest.raises(ApiError) as raised:
        avatars.decode(settings, body, "image/png")
    assert (raised.value.status, raised.value.code) == (503, "decoder_unavailable")


@pytest.mark.parametrize("code", ["refused", "crash"])
def test_the_refusal_line_from_another_exit_is_no_error(
    owner: flow.Human,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    code: str,
) -> None:
    """What an image makes the decoder write, the refusal's own line too, is a detail: a plain
    refusal or a crash that wrote it is a 400, with no ERROR and nothing remembered."""
    from maity_hub.avatar_decode import REFUSED

    returncode = REFUSED if code == "refused" else -11

    def child(command: list[str], **kwargs: Any) -> Any:
        return subprocess.CompletedProcess(command, returncode, b"undecodable", REFUSED_LINE)

    monkeypatch.setattr("maity_hub.avatars.subprocess.run", child)
    with caplog.at_level("INFO", logger="maity_hub.avatars"):
        answer = put_human(owner, "/me/avatar", image())
    assert answer.status_code == 400
    assert answer.json()["error"]["details"]["fields"] == {"body": "undecodable"}
    assert not _errors(caplog) and not avatars.decoder_refused()


def test_what_the_decoder_wrote_is_logged_without_control_characters(
    owner: flow.Human, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A carriage return or an escape sequence in the decoder's stderr cannot draw another log
    line: not in the refusal's ERROR, and not in a crash's detail."""
    line = b"no_new_privs not set (errno 1: x\r\x1b[2KWARNING forged)\nmore\n"
    calls: list[list[str]] = []
    monkeypatch.setattr("maity_hub.avatars.subprocess.run", _refused_child(calls, line))
    with caplog.at_level("WARNING", logger="maity_hub.avatars"):
        put_human(owner, "/me/avatar", image())
    errors = _errors(caplog)
    assert len(errors) == 1 and "\r" not in errors[0] and "\x1b" not in errors[0]
    assert "(errno 1: x??[2KWARNING forged);" in errors[0] and "more" not in errors[0]

    def crashed(command: list[str], **kwargs: Any) -> Any:
        return subprocess.CompletedProcess(command, -11, b"", b"first\nboom\x1b[31m\r\n")

    monkeypatch.setattr("maity_hub.avatars.subprocess.run", crashed)
    caplog.clear()
    with caplog.at_level("WARNING", logger="maity_hub.avatars"):
        put_human(owner, "/me/avatar", image())
    exited = [r.getMessage() for r in caplog.records if "decoder exited" in r.getMessage()]
    assert exited == ["avatar decoder exited -11 (signal 11): boom?[31m"]


def test_a_known_refused_decoder_serves_the_stored_picture_for_a_size(
    owner: flow.Human,
    migrated: Engine,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Once the process knows its decoder is refused, `?s=` answers the stored 256 px image as
    it is: no child, no ERROR per read, nothing kept, and no cache keeps it as that size."""
    url = put_human(owner, "/me/avatar", image(size=(300, 300))).json()["avatar_url"]
    stored = owner.client.get(url)
    avatars._refused.set()
    calls: list[list[str]] = []
    monkeypatch.setattr("maity_hub.avatars.subprocess.run", _refused_child(calls))
    with caplog.at_level("WARNING", logger="maity_hub.avatars"):
        for side in (32, 64, 128):
            got = owner.client.get(f"{url}&s={side}")
            assert got.status_code == 200, got.text
            assert got.content == stored.content
            assert got.headers["content-type"] == "image/png"
            assert got.headers["etag"] == stored.headers["etag"]
            assert got.headers["cache-control"] == REVALIDATED  # not KEPT under `v`
            assert got.headers["content-security-policy"] == "default-src 'none'; sandbox"
        again = owner.client.get(f"{url}&s=64", headers={"If-None-Match": stored.headers["etag"]})
    assert again.status_code == 304 and again.headers["cache-control"] == REVALIDATED
    assert calls == [] and not _logged(caplog)
    with migrated.connect() as conn:
        assert conn.execute(select(t.avatar_size)).first() is None
    # The stored size itself is served as ever.
    assert owner.client.get(f"{url}&s=256").headers["cache-control"] == KEPT


def test_a_size_that_finds_the_decoder_refused_serves_the_stored_picture_once_logged(
    owner: flow.Human, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Before the process knows it, the first size read that meets the refusal logs the one
    ERROR and is served the stored image; the reads after it start no child."""
    url = put_human(owner, "/me/avatar", image(size=(300, 300))).json()["avatar_url"]
    stored = owner.client.get(url)
    calls: list[list[str]] = []
    monkeypatch.setattr("maity_hub.avatars.subprocess.run", _refused_child(calls))
    with caplog.at_level("WARNING", logger="maity_hub.avatars"):
        first = owner.client.get(f"{url}&s=64")
        later = [owner.client.get(f"{url}&s={side}") for side in (32, 64, 128)]
    assert first.status_code == 200 and first.content == stored.content
    assert first.headers["cache-control"] == REVALIDATED
    assert all(got.content == stored.content for got in later)
    assert len(calls) == 1 and calls[0][-1] == "size64"
    errors = _errors(caplog)
    assert len(errors) == 1 and errors[0].startswith("image decoder refused (size64): ")


def test_a_decoder_that_runs_again_replaces_the_stand_in(owner: flow.Human) -> None:
    """The stand-in was never kept: the next process, whose decoder runs, scales the size; the
    browser's copy, asked again by the stored image's `ETag`, is replaced."""
    url = put_human(owner, "/me/avatar", image(size=(300, 300))).json()["avatar_url"]
    tag = owner.client.get(url).headers["etag"]
    avatars._refused.set()
    assert owner.client.get(f"{url}&s=64").headers["etag"] == tag
    avatars._refused.clear()  # a restart on a host that allows it
    got = owner.client.get(f"{url}&s=64", headers={"If-None-Match": tag})
    assert got.status_code == 200 and got.headers["etag"] != tag
    assert Image.open(io.BytesIO(got.content)).size == (64, 64)


def test_the_check_at_the_start_logs_a_refusal_once_and_never_waits(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """`start_decoder_check` returns while the decoder still runs; the refusal it finds is one
    ERROR, and the process knows its decoder is refused."""
    import threading

    from maity_hub.avatar_decode import NO_PRIVS

    release = threading.Event()
    calls: list[list[str]] = []

    def slow_refused(command: list[str], **kwargs: Any) -> Any:
        calls.append(command)
        assert release.wait(30)
        return subprocess.CompletedProcess(command, NO_PRIVS, b"", REFUSED_LINE)

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr("maity_hub.avatars.subprocess.run", slow_refused)
    with caplog.at_level("WARNING", logger="maity_hub.avatars"):
        thread = avatars.start_decoder_check()
        assert thread is not None and thread.daemon
        assert thread.is_alive() and not avatars.decoder_refused()  # the start went on
        release.set()
        thread.join(30)
    assert not thread.is_alive()
    assert calls and calls[0][2].endswith("avatar_decode.py") and calls[0][-1] == "check"
    assert _errors(caplog) == [
        "image decoder refused (check at start): no_new_privs not set (errno 1: Operation not "
        "permitted); no image is decoded until the host allows it"
    ]
    assert avatars.decoder_refused()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="no_new_privs is Linux's")
def test_the_check_at_the_start_says_nothing_where_the_decoder_may_run(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The real decoder, in `check` mode: the kernel grants the flag, nothing is logged."""
    with caplog.at_level("DEBUG", logger="maity_hub.avatars"):
        avatars.check_decoder()
    assert not _logged(caplog) and not avatars.decoder_refused()


def test_there_is_no_check_off_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr("maity_hub.avatars.subprocess.run", _refused_child(calls))
    assert avatars.start_decoder_check() is None
    avatars.check_decoder()
    assert calls == [] and not avatars.decoder_refused()


def test_a_crash_is_undecodable_and_logged(
    owner: flow.Human, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def crashed(command: list[str], **kwargs: Any) -> Any:
        return subprocess.CompletedProcess(command, -11, b"", b"Segmentation fault")

    monkeypatch.setattr("maity_hub.avatars.subprocess.run", crashed)
    with caplog.at_level("WARNING", logger="maity_hub.avatars"):
        answer = put_human(owner, "/me/avatar", image())
    assert answer.json()["error"]["details"]["fields"] == {"body": "undecodable"}
    assert any("signal 11" in r.getMessage() for r in caplog.records)


def test_a_replay_past_the_limit_is_the_stored_answer(owner: flow.Human) -> None:
    key = {"Idempotency-Key": "avatar-replay-limit-1"}
    headers = {"Content-Type": "image/png", "X-CSRF-Token": owner.csrf}
    first = owner.client.put("/api/v1/me/avatar", content=image(), headers={**headers, **key})
    assert first.status_code == 200
    for _ in range(9):
        assert put_human(owner, "/me/avatar", image("PNG", (90, 90))).status_code == 200
    replay = owner.client.put("/api/v1/me/avatar", content=image(), headers={**headers, **key})
    assert replay.status_code == 200 and replay.headers["Idempotent-Replayed"] == "true"


def test_a_jpegs_orientation_is_applied(owner: flow.Human) -> None:
    picture = Image.new("RGB", (40, 20), (255, 0, 0))
    picture.paste((0, 0, 255), (20, 0, 40, 20))  # left red, right blue
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90° clockwise to view
    out = io.BytesIO()
    picture.save(out, format="JPEG", exif=exif.tobytes(), quality=95)
    url = put_human(owner, "/me/avatar", out.getvalue(), "image/jpeg").json()["avatar_url"]
    stored = Image.open(io.BytesIO(owner.client.get(url).content)).convert("RGB")
    top = typing.cast(tuple[int, ...], stored.getpixel((10, 2)))
    bottom = typing.cast(tuple[int, ...], stored.getpixel((10, 17)))
    assert top[0] > 200 and bottom[2] > 200  # red on top once turned as seen


def test_sixteen_bit_grey_is_scaled_not_clipped(owner: flow.Human) -> None:
    grey = Image.new("I;16", (32, 32), 1000)
    out = io.BytesIO()
    grey.save(out, format="PNG")
    url = put_human(owner, "/me/avatar", out.getvalue()).json()["avatar_url"]
    stored = Image.open(io.BytesIO(owner.client.get(url).content))
    assert typing.cast(tuple[int, ...], stored.getpixel((5, 5)))[0] < 10  # 1000/65535: near black


def test_a_project_admin_sees_the_owner_of_an_agent_in_its_project(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    with migrated.connect() as conn:
        project_id = conn.execute(select(t.project.c.id)).scalar_one()
    stranger = flow.human(make_client, migrated, "stranger")  # in no project of owner's
    factory.agent(migrated, project_id, stranger.id)  # but its agent is
    url = put_human(stranger, "/me/avatar", image()).json()["avatar_url"]
    admin = flow.human(make_client, migrated, "project-admin")
    factory.membership(migrated, project_id, "admin", human_id=admin.id)
    member = flow.human(make_client, migrated, "plain-member")
    factory.membership(migrated, project_id, "member", human_id=member.id)
    assert admin.client.get(url).status_code == 200
    assert member.client.get(url).status_code == 404


def test_the_instance_admin_does_not_read_an_agents_picture_elsewhere(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    stranger = flow.human(make_client, migrated, "stranger")
    flow.project(stranger, "elsewhere")
    theirs = flow.agent(make_client, stranger, "stranger/elsewhere")
    url = put_agent(theirs, image()).json()["avatar_url"]
    assert owner.client.get(url).status_code == 404  # instance admin: humans' pictures only


def test_a_runner_and_a_stranger_change_no_picture(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    from tests.test_runners import call, paired

    runner = paired(make_client, owner)
    refused = call(make_client(), runner, "PUT", "/api/v1/me/avatar")
    assert refused.status_code == 403
    agent = flow.agent(make_client, owner)
    put_human(owner, f"/agents/{agent.id}/avatar", image())
    stranger = flow.human(make_client, migrated, "stranger")
    assert stranger.delete(f"/agents/{agent.id}/avatar").status_code == 404
    assert owner.get(f"/agents/{agent.id}").json()["avatar_source"] == "uploaded"


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_a_replay_is_no_way_around_losing_the_agent(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine, method: str
) -> None:
    """The owner's check runs before the stored answer is replayed: once the profile is
    no longer the caller's, a repeat of an old change is `not_found` (§6.10)."""
    agent = flow.agent(make_client, owner)
    headers = {"X-CSRF-Token": owner.csrf, "Idempotency-Key": f"avatar-lost-{method}-0001"}
    url = f"/api/v1/agents/{agent.id}/avatar"
    body = {"content": image(), "headers": {**headers, "Content-Type": "image/png"}}
    first = owner.client.request(method, url, **(body if method == "PUT" else {"headers": headers}))
    assert first.status_code == 200, first.text
    other = factory.human(migrated, "new-owner")
    with migrated.begin() as conn:  # the profile is someone else's now
        conn.execute(
            t.agent_profile.update().where(t.agent_profile.c.id == agent.id).values(owner_id=other)
        )
    again = owner.client.request(method, url, **(body if method == "PUT" else {"headers": headers}))
    assert again.status_code == 404, again.text
    assert "Idempotent-Replayed" not in again.headers


def test_an_organisations_owner_changes_its_picture_and_nobody_else(
    owner: flow.Human, make_client: ClientFactory, migrated: Engine
) -> None:
    made = owner.post("/orgs", {"handle": "oz-team", "display_name": "OZ Team"})
    assert made.status_code == 201, made.text
    org_id = made.json()["id"]
    path = "/orgs/oz-team/avatar"

    answer = put_human(owner, path, image())
    assert answer.status_code == 200, answer.text
    url = answer.json()["avatar_url"]
    assert url.startswith(f"/api/v1/avatars/{org_id}?v=")
    assert owner.get("/orgs/oz-team").json()["avatar_url"] == url
    assert owner.client.get(url).status_code == 200
    # Over the limit of a JSON body, under the 1 MiB of a picture (§11.2).
    noise = io.BytesIO()
    Image.frombytes("RGB", (300, 300), os.urandom(300 * 300 * 3)).save(noise, format="PNG")
    assert len(noise.getvalue()) > middleware.BODY_CAP
    assert put_human(owner, path, noise.getvalue()).status_code == 200

    outsider = flow.human(make_client, migrated, "outsider")
    assert put_human(outsider, path, image()).status_code == 404
    member = flow.human(make_client, migrated, "colleague")
    with migrated.begin() as conn:
        conn.execute(
            insert(t.org_member).values(
                org_id=org_id, human_id=member.id, role="member", joined_at=clock.now()
            )
        )
    refused = put_human(member, path, image())
    assert (refused.status_code, refused.json()["error"]["details"]["reason"]) == (403, "org_role")
    agent = flow.agent(make_client, owner)
    refused = agent.client.delete("/api/v1/orgs/oz-team/avatar", headers=agent.auth)
    assert refused.status_code == 403
    assert refused.json()["error"]["details"] == {"reason": "humans_only"}

    removed = owner.delete(path)
    assert removed.status_code == 200, removed.text
    assert owner.get("/orgs/oz-team").json()["avatar_url"] is None


def test_an_organisations_picture_is_locked_on_the_organisations_row(
    owner: flow.Human, migrated: Engine
) -> None:
    org_id = owner.post("/orgs", {"handle": "oz-team", "display_name": "OZ Team"}).json()["id"]
    seen: list[str] = []
    with migrated.begin() as conn:
        listen = lambda _c, _r, sql, *_rest: seen.append(sql)  # noqa: E731
        event.listen(conn, "before_cursor_execute", listen)
        principal_locks.lock_principal(conn, org_id)
    assert any("FROM org" in sql for sql in seen), seen
