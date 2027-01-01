"""docs/api.md §8.7, hub/context/replicas.md: the `s3` attachment store, against a local S3
(moto's server on loopback, no network), and its settings."""

from __future__ import annotations

import hashlib
import logging
import os
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import boto3
import pytest
from moto.server import ThreadedMotoServer
from sqlalchemy import Engine, select, update

from maity_hub import attachment_store, attachments, clock
from maity_hub import tables as t
from maity_hub.attachment_store import S3Store, StoreError
from maity_hub.config import AttachmentS3, ConfigError, Settings, cluster_internal
from tests import flow
from tests.conftest import ClientFactory
from tests.test_attachments import _fresh_limits, put  # noqa: F401  (the autouse fixture)

KEY_ID, SECRET = "AKIAMAITYTEST0000000", "maity-test-secret-never-shown"


@pytest.fixture(scope="module")
def endpoint() -> Iterator[str]:
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    server.start()
    host, port = server.get_host_and_port()
    yield f"http://{host}:{port}"
    server.stop()


@pytest.fixture
def config(endpoint: str, request: pytest.FixtureRequest) -> AttachmentS3:
    """A bucket of its own for each test, made empty."""
    bucket = "maity-" + hashlib.sha256(request.node.nodeid.encode()).hexdigest()[:20]
    made = AttachmentS3(
        bucket=bucket,
        endpoint=endpoint,
        region="us-east-1",
        access_key_id=KEY_ID,
        secret_access_key=SECRET,
    )
    raw(made).create_bucket(Bucket=bucket)
    return made


def raw(config: AttachmentS3) -> Any:
    return boto3.session.Session().client(
        "s3",
        endpoint_url=config.endpoint,
        region_name="us-east-1",
        aws_access_key_id=KEY_ID,
        aws_secret_access_key=SECRET,
    )


# --- the store ----------------------------------------------------------------------------------


class _Headed:
    """A client whose HEAD answers with a fixed LastModified and `Date`."""

    def __init__(self, written: float, date: str | None) -> None:
        self.written, self.date = written, date

    def head_object(self, **_: Any) -> dict[str, Any]:
        import datetime

        answer: dict[str, Any] = {
            "LastModified": datetime.datetime.fromtimestamp(self.written, datetime.UTC)
        }
        if self.date is not None:
            answer["ResponseMetadata"] = {"HTTPHeaders": {"date": self.date}}
        return answer


def test_a_blobs_age_in_the_bucket_is_read_from_the_stores_clock_alone(
    config: AttachmentS3, caplog: pytest.LogCaptureFixture
) -> None:
    """LastModified and the answer's `Date` are both the store's: the hub's clock, an hour
    off here, plays no part (hub/context/attachments.md 7dcd4850)."""
    written = 1_800_000_000.0  # 2027-01-15T08:00:00Z
    date = "Fri, 15 Jan 2027 08:02:00 GMT"  # 120 s later on the store's clock
    store = S3Store(config, client=_Headed(written, date))
    assert store.age("prj-1/att-1", written + 3600) == 120.0
    assert store.age("prj-1/att-1", written - 3600) == 120.0
    without = S3Store(config, client=_Headed(written, None))  # no Date: the hub's clock
    assert without.age("prj-1/att-1", written + 50) == 50.0
    odd = S3Store(config, client=_Headed(written, "not a date"))
    assert odd.age("prj-1/att-1", written + 7) == 7.0
    asctime = S3Store(config, client=_Headed(written, "Fri Jan 15 08:02:00 2027"))
    zoneless = S3Store(config, client=_Headed(written, "Fri, 15 Jan 2027 08:02:00 -0000"))
    old = os.environ.get("TZ")
    os.environ["TZ"] = "America/Los_Angeles"  # a date without a zone is UTC, not the hub's zone
    time.tzset()
    try:
        assert asctime.age("prj-1/att-1", written) == 120.0
        assert zoneless.age("prj-1/att-1", written) == 120.0
    finally:
        if old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old
        time.tzset()
    with caplog.at_level(logging.WARNING, logger="maity_hub.attachment_store"):
        early = S3Store(config, client=_Headed(written + 600, date))
        assert early.age("prj-1/att-1", written) == -480.0
    assert "negative" in caplog.text


def test_the_s3_store_keeps_blobs_whole_and_refuses_odd_keys(config: AttachmentS3) -> None:
    store = S3Store(config)
    store.put("prj-1/att-1", b"one")
    store.put("prj-1/att-1", b"two")  # replaced whole
    assert store.get("prj-1/att-1") == b"two" and store.keys("prj-1") == ["prj-1/att-1"]
    store.put("prj-2/att-2", b"x")
    assert sorted(store.projects()) == ["prj-1", "prj-2"]
    age = store.age("prj-1/att-1", time.time())
    assert age is not None and -5 < age < 60
    store.delete("prj-1/att-1")
    store.delete("prj-1/att-1")  # a removal that finds nothing is done
    assert store.get("prj-1/att-1") is None and store.open("prj-1/att-1") is None
    assert store.age("prj-1/att-1", 0.0) is None and store.keys("prj-1") == []
    for key in ("../x", "prj-1/../x", "prj-1/a/b", "/abs", "prj-1/", ""):
        with pytest.raises(ValueError):
            store.put(key, b"x")


def test_a_blob_is_read_in_pieces_with_its_stored_size(config: AttachmentS3) -> None:
    store = S3Store(config)
    data = os.urandom(3 * attachment_store.CHUNK + 5)
    store.put("prj-1/att-1", data)
    blob = store.open("prj-1/att-1")
    assert blob is not None and blob.size == len(data)
    try:
        pieces = list(blob)
    finally:
        blob.close()
    assert b"".join(pieces) == data and all(len(p) <= attachment_store.CHUNK for p in pieces)
    assert len(pieces) > 1


def test_a_prefix_keeps_the_hubs_objects_apart_and_others_are_left_alone(
    config: AttachmentS3,
) -> None:
    store = S3Store(replace(config, prefix="maity/attachments"))
    store.put("prj-1/att-1", b"x")
    names = [o["Key"] for o in raw(config).list_objects_v2(Bucket=config.bucket)["Contents"]]
    assert names == ["maity/attachments/prj-1/att-1"]
    # Another tool's object under the prefix is not a blob key: not listed, never swept.
    raw(config).put_object(Bucket=config.bucket, Key="maity/attachments/prj-1/a/b", Body=b"y")
    raw(config).put_object(Bucket=config.bucket, Key="elsewhere/prj-9/att-9", Body=b"z")
    assert store.keys("prj-1") == ["prj-1/att-1"] and store.projects() == ["prj-1"]


def test_an_error_of_the_service_names_the_operation_and_code_never_a_credential(
    config: AttachmentS3, caplog: pytest.LogCaptureFixture
) -> None:
    missing = S3Store(replace(config, bucket="no-such-bucket-here"))
    caplog.set_level(logging.DEBUG)  # the root at DEBUG after the client was made
    with pytest.raises(StoreError) as raised:
        missing.put("prj-1/att-1", b"x")
    text = str(raised.value)
    assert "store a blob" in text and "NoSuchBucket" in text
    assert raised.value.__cause__ is None and raised.value.__suppress_context__
    assert SECRET not in text and KEY_ID not in text
    # botocore logs the request headers at DEBUG: the store never lets it below INFO.
    assert all(
        SECRET not in r.getMessage() and KEY_ID not in r.getMessage() for r in caplog.records
    )
    assert logging.getLogger("botocore").getEffectiveLevel() >= logging.INFO


def test_one_store_per_configuration_and_shared_only_for_s3(
    config: AttachmentS3, settings: Settings, tmp_path: Path
) -> None:
    s3 = replace(settings, attachment_store="s3", attachment_s3=config)
    assert attachment_store.store_of(s3) is attachment_store.optional_store(s3)
    assert isinstance(attachment_store.store_of(s3), S3Store)
    assert attachment_store.shared(s3) is True
    local = replace(settings, attachment_dir=tmp_path)
    assert isinstance(attachment_store.store_of(local), attachment_store.LocalStore)
    assert attachment_store.shared(local) is False
    assert attachment_store.optional_store(replace(settings, attachment_dir=None)) is None


# --- the routes on the s3 store -----------------------------------------------------------------


@pytest.fixture
def owner(make_client: ClientFactory, migrated: Engine, config: AttachmentS3) -> flow.Human:
    def stored(**overrides: Any) -> Any:
        return make_client(attachment_store="s3", attachment_s3=config, **overrides)

    owner = flow.human(stored, migrated)
    flow.project(owner, "maity")
    return owner


def _content(owner: flow.Human, attachment_id: str) -> Any:
    return owner.get(f"/projects/maintainer/maity/attachments/{attachment_id}/content")


def test_a_file_goes_to_the_bucket_and_comes_back_byte_for_byte(
    owner: flow.Human, config: AttachmentS3
) -> None:
    shown = put(owner, "a.txt", b"hello s3")
    assert shown.status_code == 201, shown.text
    attachment_id = shown.json()["id"]
    [obj] = raw(config).list_objects_v2(Bucket=config.bucket)["Contents"]
    assert obj["Key"].endswith(f"/{attachment_id}")
    read = _content(owner, attachment_id)
    assert read.status_code == 200 and read.content == b"hello s3"
    assert (
        owner.delete(f"/projects/maintainer/maity/attachments/{attachment_id}").status_code == 200
    )
    assert raw(config).list_objects_v2(Bucket=config.bucket).get("Contents") is None


def test_a_large_file_streams_with_its_length(owner: flow.Human) -> None:
    data = os.urandom(attachment_store.CHUNK * 20 + 7)  # past `WHOLE`: streamed
    attachment_id = put(owner, "big.bin", data, "application/octet-stream").json()["id"]
    read = _content(owner, attachment_id)
    assert read.status_code == 200 and read.content == data
    assert read.headers["content-length"] == str(len(data))


def test_bytes_that_do_not_match_their_digest_are_never_served_whole(
    owner: flow.Human, config: AttachmentS3
) -> None:
    small = put(owner, "a.txt", b"original").json()["id"]
    big_data = os.urandom(attachment_store.CHUNK * 20)
    big = put(owner, "b.bin", big_data, "application/octet-stream").json()["id"]
    objects = {
        o["Key"].rsplit("/", 1)[1]: o["Key"]
        for o in raw(config).list_objects_v2(Bucket=config.bucket)["Contents"]
    }
    raw(config).put_object(Bucket=config.bucket, Key=objects[small], Body=b"swapped!")
    broken = _content(owner, small)
    assert broken.status_code == 500 and broken.json()["error"]["code"] == "internal"
    # Same size, other bytes: the answer has begun, so it ends short and never whole.
    swapped = big_data[:-1] + bytes([big_data[-1] ^ 1])
    raw(config).put_object(Bucket=config.bucket, Key=objects[big], Body=swapped)
    with pytest.raises(StoreError):
        _content(owner, big)
    # A size other than the row's is refused before anything is sent.
    raw(config).put_object(Bucket=config.bucket, Key=objects[big], Body=big_data + b"x")
    longer = _content(owner, big)
    assert longer.status_code == 500 and longer.json()["error"]["code"] == "internal"


def test_an_s3_only_hub_sends_a_message_that_names_an_attachment(
    make_client: ClientFactory, migrated: Engine, config: AttachmentS3
) -> None:
    from tests.test_attachments_sent import send, upload

    def stored(**overrides: Any) -> Any:
        return make_client(attachment_store="s3", attachment_s3=config, **overrides)

    owner = flow.human(stored, migrated)
    flow.project(owner, "maity")
    agent = flow.agent(stored, owner)
    named = upload(agent, "a.txt", b"sent through s3")
    sent = send(agent, owner.id, [named])  # no MAITY_ATTACHMENT_DIR: still a store
    assert [a["id"] for a in sent["payload"]["attachments"]] == [named], sent
    assert _content(owner, named).content == b"sent through s3"


# --- the settings -------------------------------------------------------------------------------

BASE = {"MAITY_ATTACHMENT_STORE": "s3", "MAITY_ATTACHMENT_S3_BUCKET": "maity-files"}


def _env(tmp_path: Path, **more: str) -> dict[str, str]:
    return {"MAITY_DATABASE_URL": f"sqlite:///{tmp_path / 'x.db'}", **BASE, **more}


def test_the_s3_settings_need_a_bucket_and_take_credentials_as_a_pair(tmp_path: Path) -> None:
    ok = Settings.from_env(
        _env(
            tmp_path,
            MAITY_ATTACHMENT_S3_REGION="eu-central-1",
            MAITY_ATTACHMENT_S3_PREFIX="/maity/files/",
            MAITY_ATTACHMENT_S3_ACCESS_KEY_ID=KEY_ID,
            MAITY_ATTACHMENT_S3_SECRET_ACCESS_KEY=SECRET,
        )
    )
    assert ok.attachment_store == "s3" and ok.attachment_s3 is not None
    assert ok.attachment_s3.bucket == "maity-files" and ok.attachment_s3.prefix == "maity/files"
    assert ok.attachment_s3.endpoint is None and ok.attachment_s3.region == "eu-central-1"
    assert SECRET not in repr(ok) and KEY_ID not in repr(ok)
    chain = Settings.from_env(_env(tmp_path))  # no pair: boto3's own chain
    assert chain.attachment_s3 is not None and chain.attachment_s3.access_key_id is None
    unset = Settings.from_env({"MAITY_DATABASE_URL": f"sqlite:///{tmp_path / 'x.db'}"})
    assert unset.attachment_store == "local" and unset.attachment_s3 is None  # the default
    ignored = Settings.from_env(
        {"MAITY_DATABASE_URL": f"sqlite:///{tmp_path / 'x.db'}", "MAITY_ATTACHMENT_S3_BUCKET": "b"}
    )
    assert ignored.attachment_s3 is None  # read only when the store is `s3`
    for bad in (
        {"MAITY_ATTACHMENT_S3_BUCKET": ""},
        {"MAITY_ATTACHMENT_S3_BUCKET": "a/b"},
        {"MAITY_ATTACHMENT_S3_ACCESS_KEY_ID": KEY_ID},
        {"MAITY_ATTACHMENT_S3_SECRET_ACCESS_KEY": SECRET},
        {"MAITY_ATTACHMENT_S3_PREFIX": "a/../b"},
    ):
        with pytest.raises(ConfigError) as raised:
            Settings.from_env(_env(tmp_path, **bad))
        assert SECRET not in str(raised.value) and KEY_ID not in str(raised.value)


@pytest.mark.parametrize(
    ("endpoint", "allow_http", "kept"),
    [
        ("https://s3.example", "", "https://s3.example"),
        ("https://s3.example:9000/", "", "https://s3.example:9000"),
        ("http://127.0.0.1:9000", "1", "http://127.0.0.1:9000"),
        ("http://minio:9000", "1", "http://minio:9000"),
        (
            "http://minio.storage.svc.cluster.local:9000",
            "1",
            "http://minio.storage.svc.cluster.local:9000",
        ),
        ("http://10.0.0.5", "1", "http://10.0.0.5"),
    ],
)
def test_an_endpoint_is_https_or_plain_http_inside_the_cluster(
    tmp_path: Path, endpoint: str, allow_http: str, kept: str
) -> None:
    found = Settings.from_env(
        _env(
            tmp_path,
            MAITY_ATTACHMENT_S3_ENDPOINT=endpoint,
            MAITY_ATTACHMENT_S3_ALLOW_HTTP=allow_http,
        )
    )
    assert found.attachment_s3 is not None and found.attachment_s3.endpoint == kept


@pytest.mark.parametrize(
    ("endpoint", "allow_http"),
    [
        ("http://127.0.0.1:9000", ""),  # plain http needs the switch
        ("http://s3.example", "1"),  # and a host that stays inside
        ("http://203.0.113.9", "1"),
        ("ftp://s3.example", ""),
        ("https://s3.example/bucket", ""),
        ("https://user:pw@s3.example", ""),
        ("https://s3.example?x=1", ""),
        ("https://s3.example:port", ""),
        ("s3.example", ""),
    ],
)
def test_an_endpoint_that_could_leave_the_cluster_in_clear_stops_the_hub(
    tmp_path: Path, endpoint: str, allow_http: str
) -> None:
    with pytest.raises(ConfigError):
        Settings.from_env(
            _env(
                tmp_path,
                MAITY_ATTACHMENT_S3_ENDPOINT=endpoint,
                MAITY_ATTACHMENT_S3_ALLOW_HTTP=allow_http,
            )
        )


def test_cluster_internal_hosts() -> None:
    for host in (
        "localhost",
        "127.0.0.1",
        "::1",
        "10.1.2.3",
        "192.168.0.9",
        "fd00::5",
        "minio",
        "s3.ns.svc",
    ):
        assert cluster_internal(host), host
    for host in ("s3.example", "203.0.113.9", "s3.amazonaws.com", "8.8.8.8"):
        assert not cluster_internal(host), host


# --- the copy from a volume into the bucket ----------------------------------------------------


def test_the_copy_to_s3_is_idempotent_and_counts_first_without_apply(
    config: AttachmentS3, tmp_path: Path
) -> None:
    source = attachment_store.LocalStore(tmp_path)
    for key, data in (("prj-1/att-1", b"one"), ("prj-1/att-2", b"two"), ("prj-2/att-3", b"3")):
        source.put(key, data)
    target = S3Store(config)
    counted = attachment_store.copy_local_to_s3(source, target, apply=False)
    assert counted == {"copied": 3, "present": 0, "differs": 0, "skipped_deleted": 0, "failed": 0}
    assert raw(config).list_objects_v2(Bucket=config.bucket).get("Contents") is None
    first = attachment_store.copy_local_to_s3(source, target, apply=True)
    assert first == {"copied": 3, "present": 0, "differs": 0, "skipped_deleted": 0, "failed": 0}
    assert target.get("prj-1/att-2") == b"two" and target.get("prj-2/att-3") == b"3"
    again = attachment_store.copy_local_to_s3(source, target, apply=True)
    assert again == {"copied": 0, "present": 3, "differs": 0, "skipped_deleted": 0, "failed": 0}
    assert sorted(p.name for p in tmp_path.glob("*/*")) == ["att-1", "att-2", "att-3"]


def test_the_copy_never_overwrites_an_object_the_hub_wrote_with_other_bytes(
    config: AttachmentS3, tmp_path: Path
) -> None:
    """Keys are immutable attachment ids: other bytes under the same key mean the file changed,
    and after the switch the bucket is what the hub serves."""
    source = attachment_store.LocalStore(tmp_path)
    source.put("prj-1/att-1", b"one")
    target = S3Store(config)
    assert attachment_store.copy_local_to_s3(source, target, apply=True)["copied"] == 1
    source.put("prj-1/att-1", b"changed")
    again = attachment_store.copy_local_to_s3(source, target, apply=True)
    assert again == {"copied": 0, "present": 0, "differs": 1, "skipped_deleted": 0, "failed": 0}
    assert target.get("prj-1/att-1") == b"one"


def test_the_copy_checks_each_object_after_its_put(
    config: AttachmentS3, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = attachment_store.LocalStore(tmp_path)
    source.put("prj-1/att-1", b"one")
    target = S3Store(config)
    real = target.put
    monkeypatch.setattr(target, "put", lambda key, data: real(key, data[:-1]))  # cut short
    done = attachment_store.copy_local_to_s3(source, target, apply=True)
    assert done == {"copied": 0, "present": 0, "differs": 0, "skipped_deleted": 0, "failed": 1}


def _counting_reads(
    source: attachment_store.LocalStore, monkeypatch: pytest.MonkeyPatch
) -> dict[str, int]:
    """The bytes the copy reads from each file, by key."""
    read: dict[str, int] = {}
    real_open = source.open

    class Counted:
        def __init__(self, key: str, blob: Any) -> None:
            self.key, self.blob, self.size = key, blob, blob.size

        def __iter__(self) -> Iterator[bytes]:
            for chunk in self.blob:
                read[self.key] = read.get(self.key, 0) + len(chunk)
                yield chunk

        def close(self) -> None:
            self.blob.close()

    def counted_open(key: str) -> Any:
        blob = real_open(key)
        return None if blob is None else Counted(key, blob)

    monkeypatch.setattr(source, "open", counted_open)
    return read


def test_a_file_over_the_upload_cap_is_not_read_nor_copied_and_counts_as_failed(
    config: AttachmentS3,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The copy takes the cap uploads have (`middleware.ATTACHMENT_CAP`): a file at the cap is
    copied, a larger one is skipped before a byte of it is read, counted as failed and named in
    the log by its key, without its bytes."""
    from maity_hub import middleware

    monkeypatch.setattr(middleware, "ATTACHMENT_CAP", 8)
    source = attachment_store.LocalStore(tmp_path)
    source.put("prj-1/att-1", b"at-cap!!")  # 8 bytes
    source.put("prj-1/att-2", b"over-cap!")  # 9 bytes
    read = _counting_reads(source, monkeypatch)
    caplog.set_level(logging.ERROR, logger="maity_hub.attachment_store")
    target = S3Store(config)
    done = attachment_store.copy_local_to_s3(source, target, apply=True)
    assert done == {"copied": 1, "present": 0, "differs": 0, "skipped_deleted": 0, "failed": 1}
    assert read == {"prj-1/att-1": 8}  # not one byte of the larger file
    assert target.get("prj-1/att-1") == b"at-cap!!" and target.get("prj-1/att-2") is None
    assert "prj-1/att-2" in caplog.text and "over-cap" not in caplog.text
    counted = attachment_store.copy_local_to_s3(source, target, apply=False)
    assert counted == {"copied": 0, "present": 1, "differs": 0, "skipped_deleted": 0, "failed": 1}


def test_a_file_that_grows_past_the_upload_cap_while_it_is_read_is_not_copied(
    config: AttachmentS3, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The size checked on the open file may be older than the bytes: the read stops past the
    cap, and the file counts as failed."""
    from maity_hub import middleware

    monkeypatch.setattr(middleware, "ATTACHMENT_CAP", 8)
    source = attachment_store.LocalStore(tmp_path)
    source.put("prj-1/att-1", b"grown-past")
    real_open = source.open

    def stale_size(key: str) -> Any:
        blob = real_open(key)
        assert blob is not None
        blob.size = 1  # as it was when the size was taken
        return blob

    monkeypatch.setattr(source, "open", stale_size)
    target = S3Store(config)
    done = attachment_store.copy_local_to_s3(source, target, apply=True)
    assert done == {"copied": 0, "present": 0, "differs": 0, "skipped_deleted": 0, "failed": 1}
    assert target.get("prj-1/att-1") is None


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a folder without permissions")
def test_an_unreadable_folder_on_the_volume_fails_alone(
    config: AttachmentS3, tmp_path: Path
) -> None:
    source = attachment_store.LocalStore(tmp_path)
    source.put("prj-1/att-1", b"one")
    (tmp_path / "lost+found").mkdir(mode=0o000)
    try:
        done = attachment_store.copy_local_to_s3(source, S3Store(config), apply=True)
    finally:
        (tmp_path / "lost+found").chmod(0o700)
    assert done == {"copied": 1, "present": 0, "differs": 0, "skipped_deleted": 0, "failed": 1}


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a folder without permissions")
def test_a_folder_no_project_has_is_left_alone_not_failed(
    config: AttachmentS3, tmp_path: Path
) -> None:
    """`lost+found` on an ext4 volume is no project's: like the sweep, the copy leaves it alone
    before reading its keys, so a clean run ends with 0 (c47w at #1299)."""
    source = attachment_store.LocalStore(tmp_path)
    source.put("prj-1/att-1", b"one")
    (tmp_path / "lost+found").mkdir(mode=0o000)
    try:
        done = attachment_store.copy_local_to_s3(
            source,
            S3Store(config),
            apply=True,
            live=lambda project: {"att-1"} if project == "prj-1" else None,
        )
    finally:
        (tmp_path / "lost+found").chmod(0o700)
    assert done == {"copied": 1, "present": 0, "differs": 0, "skipped_deleted": 0, "failed": 0}


def test_the_live_attachments_of_a_folder_no_project_has_are_none(
    make_client: ClientFactory, migrated: Engine, tmp_path: Path
) -> None:
    from maity_hub import cli

    owner = flow.human(lambda **kw: make_client(attachment_dir=tmp_path, **kw), migrated)
    flow.project(owner, "maity")
    kept = put(owner, "a.txt", b"one").json()["id"]
    (folder,) = [p.parent for p in tmp_path.glob(f"*/{kept}")]
    assert cli._live_attachments(migrated, folder.name) == {kept}
    assert cli._live_attachments(migrated, "lost+found") is None


def test_a_blob_without_the_hubs_digest_is_copied_again(
    config: AttachmentS3, tmp_path: Path
) -> None:
    source = attachment_store.LocalStore(tmp_path)
    source.put("prj-1/att-1", b"one")
    raw(config).put_object(Bucket=config.bucket, Key="prj-1/att-1", Body=b"one")  # no metadata
    target = S3Store(config)
    assert target.stat("prj-1/att-1") == (3, None) and target.stat("prj-1/nope") is None
    assert attachment_store.copy_local_to_s3(source, target, apply=True)["copied"] == 1
    assert target.stat("prj-1/att-1") == (3, hashlib.sha256(b"one").hexdigest())


def test_the_copy_skips_a_file_whose_attachment_is_deleted_or_unknown(
    config: AttachmentS3, tmp_path: Path
) -> None:
    source = attachment_store.LocalStore(tmp_path)
    for key in ("prj-1/att-1", "prj-1/att-2", "prj-2/att-3"):
        source.put(key, b"x")
    alive = {"prj-1": {"att-1"}, "prj-2": set()}
    done = attachment_store.copy_local_to_s3(
        source, S3Store(config), apply=True, live=lambda project: alive[project]
    )
    assert done == {"copied": 1, "present": 0, "differs": 0, "skipped_deleted": 2, "failed": 0}
    assert [o["Key"] for o in raw(config).list_objects_v2(Bucket=config.bucket)["Contents"]] == [
        "prj-1/att-1"
    ]


def test_an_attachment_deleted_while_the_copy_runs_leaves_the_bucket_again(
    config: AttachmentS3, tmp_path: Path
) -> None:
    """The hub commits a deletion first and removes the bytes after: the copy asks again after
    each put, so a deletion it missed when it read the live ids does not stay in the bucket."""
    source = attachment_store.LocalStore(tmp_path)
    for key in ("prj-1/att-1", "prj-1/att-2", "prj-1/att-3", "prj-1/att-4"):
        source.put(key, b"x")
    target = S3Store(config)
    puts: list[str] = []
    real_put = target.put

    def put_counted(key: str, data: bytes) -> None:
        puts.append(key)
        real_put(key, data)
        if key == "prj-1/att-4":  # deleted during its put, and the hub removed it already
            raw(config).delete_object(Bucket=config.bucket, Key=key)

    target.put = put_counted  # type: ignore[method-assign]
    asked: list[str] = []

    def still(key: str) -> bool:
        asked.append(key)
        if key == "prj-1/att-2":  # deleted after the live ids were read, before its turn
            return False
        if key in ("prj-1/att-3", "prj-1/att-4"):  # deleted during its put
            return asked.count(key) == 1
        return True

    done = attachment_store.copy_local_to_s3(
        source,
        target,
        apply=True,
        live=lambda project: {"att-1", "att-2", "att-3", "att-4"},
        still=still,
    )
    # The object the hub removed first is no failure of the check after the put.
    assert done == {"copied": 1, "present": 0, "differs": 0, "skipped_deleted": 3, "failed": 0}
    assert puts == ["prj-1/att-1", "prj-1/att-3", "prj-1/att-4"]  # none for the one deleted before
    assert (
        asked
        == ["prj-1/att-1", "prj-1/att-1", "prj-1/att-2"] + ["prj-1/att-3"] * 2 + ["prj-1/att-4"] * 2
    )
    assert [o["Key"] for o in raw(config).list_objects_v2(Bucket=config.bucket)["Contents"]] == [
        "prj-1/att-1"
    ]


def test_the_copy_command_needs_both_stores_skips_what_was_deleted_and_fails_on_a_failure(
    config: AttachmentS3,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    make_client: ClientFactory,
    migrated: Engine,
    database_url: str,
) -> None:
    """Under `s3` the hub deletes only in the bucket: the volume keeps the file of a redacted or
    expired attachment, and the copy must not put it back."""
    from maity_hub import cli

    volume = tmp_path / "volume"
    volume.mkdir()
    owner = flow.human(lambda **kw: make_client(attachment_dir=volume, **kw), migrated)
    flow.project(owner, "maity")
    kept = put(owner, "a.txt", b"one").json()["id"]
    gone = put(owner, "b.txt", b"two").json()["id"]
    redacted = put(owner, "c.txt", b"three").json()["id"]
    assert owner.delete(f"/projects/maintainer/maity/attachments/{gone}").status_code == 200
    with migrated.begin() as conn:  # a tombstone, as a redaction or moderation leaves it
        conn.execute(
            update(t.attachment).where(t.attachment.c.id == redacted).values(deleted_at=clock.now())
        )
    (folder,) = [p.parent for p in volume.glob(f"*/{kept}")]
    (folder / gone).write_bytes(b"two")  # the file the hub under `s3` would have left behind
    (folder / "att-noroworphan").write_bytes(b"x")  # a file no row names
    env = {
        "MAITY_DATABASE_URL": database_url,
        "MAITY_ATTACHMENT_STORE": "s3",
        "MAITY_ATTACHMENT_S3_BUCKET": config.bucket,
        "MAITY_ATTACHMENT_S3_ENDPOINT": str(config.endpoint),
        "MAITY_ATTACHMENT_S3_ALLOW_HTTP": "1",
        "MAITY_ATTACHMENT_S3_REGION": "us-east-1",
        "MAITY_ATTACHMENT_S3_ACCESS_KEY_ID": KEY_ID,
        "MAITY_ATTACHMENT_S3_SECRET_ACCESS_KEY": SECRET,
    }
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("MAITY_ATTACHMENT_DIR", raising=False)
    assert cli.main(["attachments", "copy-to-s3", "--apply"]) == cli.EXIT_CONFIG  # no source
    monkeypatch.setenv("MAITY_ATTACHMENT_DIR", str(volume))
    capsys.readouterr()
    assert cli.main(["attachments", "copy-to-s3"]) == 0
    assert (
        "to copy: 1, already there: 0, different in the bucket: 0, deleted, not copied: 3, "
        "deleted, to remove from the bucket: 0, failed: 0" in capsys.readouterr().out
    )
    assert cli.main(["attachments", "copy-to-s3", "--apply"]) == 0
    assert "copied: 1" in capsys.readouterr().out
    listed = raw(config).list_objects_v2(Bucket=config.bucket)["Contents"]
    assert [o["Key"] for o in listed] == [f"{folder.name}/{kept}"]
    assert cli._live_attachments(migrated, folder.name) == {kept}  # the tombstone is not live
    # The hub still serves from the volume: what it deletes after a run goes from the volume
    # only. The next run removes it from the bucket too, as the sweep under `s3` would.
    late = put(owner, "d.txt", b"four").json()["id"]
    dropped = put(owner, "e.txt", b"five").json()["id"]
    assert cli.main(["attachments", "copy-to-s3", "--apply"]) == 0
    assert "copied: 2" in capsys.readouterr().out
    with migrated.begin() as conn:  # redacted after the copy
        conn.execute(
            update(t.attachment).where(t.attachment.c.id == late).values(deleted_at=clock.now())
        )
    (folder / late).unlink()
    assert owner.delete(f"/projects/maintainer/maity/attachments/{dropped}").status_code == 200
    before = {o["Key"] for o in raw(config).list_objects_v2(Bucket=config.bucket)["Contents"]}
    assert cli.main(["attachments", "copy-to-s3"]) == 0  # without --apply: counted, not removed
    assert "deleted, to remove from the bucket: 1," in capsys.readouterr().out
    assert {
        o["Key"] for o in raw(config).list_objects_v2(Bucket=config.bucket)["Contents"]
    } == before
    assert cli.main(["attachments", "copy-to-s3", "--apply"]) == 0
    assert "deleted, removed from the bucket: 1," in capsys.readouterr().out  # the tombstone's
    keys = {o["Key"] for o in raw(config).list_objects_v2(Bucket=config.bucket)["Contents"]}
    assert keys == {f"{folder.name}/{kept}", f"{folder.name}/{dropped}"}  # too young a stray
    monkeypatch.setattr(attachments, "BLOB_GRACE", -60)  # as if older than the grace
    assert cli.main(["attachments", "copy-to-s3"]) == 0  # the stray counted, and left
    assert "deleted, to remove from the bucket: 1," in capsys.readouterr().out
    assert {o["Key"] for o in raw(config).list_objects_v2(Bucket=config.bucket)["Contents"]} == keys
    assert cli.main(["attachments", "copy-to-s3", "--apply"]) == 0
    assert "deleted, removed from the bucket: 1," in capsys.readouterr().out  # no row: a stray
    # A project the database does not know (data the hub did not write): left alone, and the
    # rest of the pass goes on.
    raw(config).put_object(Bucket=config.bucket, Key="prj-unknown/att-foreign", Body=b"x")
    assert cli.main(["attachments", "copy-to-s3", "--apply"]) == 0
    assert "deleted, removed from the bucket: 0, failed: 0" in capsys.readouterr().out
    assert raw(config).head_object(Bucket=config.bucket, Key="prj-unknown/att-foreign")
    raw(config).delete_object(Bucket=config.bucket, Key="prj-unknown/att-foreign")
    listed = raw(config).list_objects_v2(Bucket=config.bucket)["Contents"]
    assert [o["Key"] for o in listed] == [f"{folder.name}/{kept}"]
    assert cli._still_live(migrated, f"{folder.name}/{kept}")
    for dead in (gone, redacted, "att-noroworphan"):
        assert not cli._still_live(migrated, f"{folder.name}/{dead}"), dead
    # The live ids would let a tombstone through: the check before the put (`_still_live`)
    # still keeps it out of the bucket, so the clean-up has nothing to remove.
    real_live = cli._live_attachments
    monkeypatch.setattr(cli, "_live_attachments", lambda engine, project: {kept, redacted})
    assert cli.main(["attachments", "copy-to-s3", "--apply"]) == 0
    printed = capsys.readouterr().out
    assert "copied: 0," in printed and "deleted, not copied: 3," in printed, printed
    assert "deleted, removed from the bucket: 0," in printed
    monkeypatch.setattr(cli, "_live_attachments", real_live)
    # A clean-up that fails, of the store or of the database: the copy's counts are printed,
    # and the run ends with exit 1.
    from sqlalchemy.exc import OperationalError

    real_sweep = attachments.sweep
    for failure in (
        StoreError("the attachment store could not list (x)"),
        OperationalError("SELECT", {}, Exception("server closed the connection")),
    ):

        def failing(*args: Any, error: Exception = failure, **kwargs: Any) -> Any:
            raise error

        monkeypatch.setattr(attachments, "sweep", failing)
        assert cli.main(["attachments", "copy-to-s3", "--apply"]) == cli.EXIT_FAILURE
        printed = capsys.readouterr().out
        assert "copied: 0, already there: 1," in printed and "failed: 1" in printed, printed
    monkeypatch.setattr(attachments, "sweep", real_sweep)
    (folder / kept).write_bytes(b"changed")  # other bytes than the bucket's: reported, exit 1
    assert cli.main(["attachments", "copy-to-s3", "--apply"]) == cli.EXIT_FAILURE
    assert "different in the bucket: 1" in capsys.readouterr().out
    monkeypatch.setenv("MAITY_ATTACHMENT_S3_BUCKET", "no-such-bucket-here")
    assert cli.main(["attachments", "copy-to-s3", "--apply"]) == cli.EXIT_FAILURE
    out = capsys.readouterr()
    assert "failed: 2" in out.out and SECRET not in out.out + out.err  # the copy and the clean
    monkeypatch.setenv("MAITY_ATTACHMENT_STORE", "local")
    assert cli.main(["attachments", "copy-to-s3"]) == cli.EXIT_CONFIG  # no target


def test_the_sweep_reads_nothing_in_a_folder_no_project_has(
    migrated: Engine, config: AttachmentS3
) -> None:
    """A folder no project has is skipped before its keys: no HEAD and no lock per object of
    it (attachments.sweep), only the one warning."""
    store = attachment_store.S3Store(config)
    raw(config).put_object(Bucket=config.bucket, Key="prj-unknown/att-foreign", Body=b"x")
    heads: list[str] = []
    head = store.client.head_object

    def counted(**kwargs: Any) -> Any:
        heads.append(kwargs["Key"])
        return head(**kwargs)

    store.client.head_object = counted
    try:
        attachments.sweep(migrated, store)
    finally:
        store.client.head_object = head
    assert not [k for k in heads if "prj-unknown/" in k], heads
    assert raw(config).head_object(Bucket=config.bucket, Key="prj-unknown/att-foreign")
    raw(config).delete_object(Bucket=config.bucket, Key="prj-unknown/att-foreign")


@pytest.mark.parametrize("non_blob", ["nested/not-a-blob", "000/nested"])
def test_s3_keys_page_and_budgeted_sweep_across_passes(
    make_client: ClientFactory,
    migrated: Engine,
    config: AttachmentS3,
    monkeypatch: pytest.MonkeyPatch,
    non_blob: str,
) -> None:
    """S3Store.keys_page pages with MaxKeys and StartAfter (skipping non-blob objects without
    stalling), and attachments.sweep stays within its key budget per pass without materializing
    the full bucket listing on the first pass."""
    monkeypatch.setattr(attachments, "ROWS_PER_LOOK", 2)
    monkeypatch.setattr(attachments, "KEYS_PER_PASS", 4)
    monkeypatch.setattr(attachments, "BLOB_GRACE", -60)  # every stray treated as old
    owner = flow.human(lambda **kw: make_client(attachment_s3=config, **kw), migrated)
    flow.project(owner, "maity")
    kept = put(owner, "kept.txt", b"live").json()["id"]
    tomb = put(owner, "tomb.txt", b"gone").json()["id"]
    with migrated.begin() as conn:
        project = conn.execute(select(t.project.c.id)).scalar_one()
        conn.execute(
            update(t.attachment).where(t.attachment.c.id == tomb).values(deleted_at=clock.now())
        )

    store = attachment_store.S3Store(config)
    # Seed a non-blob object under the project prefix + 9 old strays (> KEYS_PER_PASS = 4).
    raw(config).put_object(Bucket=config.bucket, Key=f"{project}/{non_blob}", Body=b"x")
    stray_ids = [f"att-s3-{i:02d}" for i in range(9)]
    for aid in stray_ids:
        store.put(attachment_store.key_of(project, aid), b"stray")

    list_calls: list[dict[str, Any]] = []
    listed: list[str] = []
    real_list = store.client.list_objects_v2

    def counted_list(**kwargs: Any) -> Any:
        list_calls.append(kwargs)
        page = real_list(**kwargs)
        if kwargs.get("Prefix") == f"{project}/":
            listed.extend(item["Key"] for item in page.get("Contents", []))
        return page

    store.client.list_objects_v2 = counted_list
    try:
        state = attachments.SweepState()
        initial = sorted(
            o["Key"]
            for o in raw(config).list_objects_v2(Bucket=config.bucket, Prefix=f"{project}/")[
                "Contents"
            ]
        )
        # Pass 1: budget is 4 keys (page size 2 -> 2 key-listing calls, not the whole bucket).
        pass1 = attachments.sweep(migrated, store, expiring=False, state=state)
        assert pass1["tombstoned"] + pass1["orphans"] <= 4
        key_list_calls_p1 = [c for c in list_calls if c.get("Prefix") == f"{project}/"]
        assert len(key_list_calls_p1) == 2
        assert all(c.get("MaxKeys") == 2 for c in key_list_calls_p1)
        assert project in state.cursors
        assert len(listed) == 4
        assert state.cursors[project] == listed[-1]
        if non_blob == "000/nested":
            # The first page is mixed: the non-blob object sorts before every blob.
            assert listed[0] == f"{project}/000/nested"
            # Attachment ids are random, so the first four keys vary between runs.
            assert listed == initial[:4]
        previous_cursor = state.cursors[project]
        resumed = len(list_calls)
        listed.clear()

        # Continue until the tombstone and all 9 strays are cleaned; StartAfter works even
        # though the cursor's own object was deleted in the previous pass.
        tombstoned = pass1["tombstoned"]
        orphans = pass1["orphans"]
        for _ in range(6):
            done = attachments.sweep(migrated, store, expiring=False, state=state)
            assert len(listed) <= 4
            listed.clear()
            tombstoned += done["tombstoned"]
            orphans += done["orphans"]
            if not state.cursors and state.after_project is None:
                break
        resumed_calls = [c for c in list_calls[resumed:] if c.get("Prefix") == f"{project}/"]
        assert resumed_calls[0].get("StartAfter") == previous_cursor
        assert tombstoned == 1
        assert orphans == len(stray_ids)
        assert state.cursors == {}
        # Live attachment and non-blob object were left alone.
        assert store.get(attachment_store.key_of(project, kept)) == b"live"
        assert raw(config).head_object(Bucket=config.bucket, Key=f"{project}/{non_blob}")
    finally:
        store.client.list_objects_v2 = real_list
        raw(config).delete_object(Bucket=config.bucket, Key=f"{project}/{non_blob}")


@pytest.mark.parametrize(
    ("first_keys", "second_removed"),
    [
        # Final mixed page: one non-blob and one blob consume both units of the budget.
        (["000/nested", "att-first"], False),
        # Final page of non-blobs only.
        (["000/nested", "001/nested"], False),
        # A short final page leaves one unit for the next project.
        (["000/nested"], True),
    ],
)
def test_s3_sweep_charges_raw_keys_of_a_final_page(
    make_client: ClientFactory,
    migrated: Engine,
    config: AttachmentS3,
    monkeypatch: pytest.MonkeyPatch,
    first_keys: list[str],
    second_removed: bool,
) -> None:
    """A final S3 page charges every raw key it returned, skipped non-blob objects included."""
    monkeypatch.setattr(attachments, "BLOB_GRACE", -60)
    owner = flow.human(lambda **kw: make_client(attachment_s3=config, **kw), migrated)
    flow.project(owner, "maity")
    with migrated.begin() as conn:
        row = conn.execute(select(t.project)).one()._asdict()
        first = row["id"]
        second = f"{first}-z"
        conn.execute(
            t.project.insert().values(
                **{**row, "id": second, "slug": "second-proj", "name": "Second Project"}
            )
        )

    prefixed = replace(config, prefix="maity/attachments")
    store = S3Store(prefixed)
    client = raw(prefixed)

    def keys() -> set[str]:
        found = client.list_objects_v2(Bucket=prefixed.bucket).get("Contents", [])
        return {o["Key"] for o in found}

    base = "maity/attachments/"
    try:
        for name in first_keys:
            client.put_object(Bucket=prefixed.bucket, Key=f"{base}{first}/{name}", Body=b"old")
        store.put(attachment_store.key_of(second, "att-second"), b"old")
        state = attachments.SweepState()
        attachments.sweep(migrated, store, expiring=False, state=state, keys_budget=2)
        assert f"{base}{first}/att-first" not in keys()
        assert state.cursors == {}
        assert (f"{base}{second}/att-second" not in keys()) is second_removed
        if second_removed:
            assert state.after_project == second
        else:
            assert state.after_project == first
            attachments.sweep(migrated, store, expiring=False, state=state, keys_budget=2)
            assert f"{base}{second}/att-second" not in keys()
        for name in first_keys:
            if "/" in name:
                assert f"{base}{first}/{name}" in keys()
    finally:
        for name in first_keys:
            client.delete_object(Bucket=prefixed.bucket, Key=f"{base}{first}/{name}")


def test_s3_keys_page_with_prefix_non_blob_pages_and_copy_to_s3_unbounded(
    make_client: ClientFactory,
    migrated: Engine,
    config: AttachmentS3,
    tmp_path: Path,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S3Store.keys_page works with a non-empty bucket prefix, skips a page made solely of
    non-blob objects without looping forever, and copy-to-s3 cleans the whole bucket even when
    it holds more keys than KEYS_PER_PASS."""
    from maity_hub import cli

    prefixed = replace(config, prefix="maity/attachments")
    store = S3Store(prefixed)
    # Two non-blob keys sorting before the real blobs, with limit=2 so page 1 has zero blobs.
    for extra in ("prj-p/a/not-a-blob-1", "prj-p/a/not-a-blob-2"):
        raw(prefixed).put_object(
            Bucket=prefixed.bucket, Key=f"maity/attachments/{extra}", Body=b"x"
        )
    for aid in ("att-b1", "att-b2", "att-b3"):
        store.put(attachment_store.key_of("prj-p", aid), b"blob")

    p1, c1, n1 = store.keys_page("prj-p", limit=2)
    assert p1 == [] and c1 is not None and n1 == 2
    p2, c2, n2 = store.keys_page("prj-p", after=c1, limit=2)
    assert p2 == ["prj-p/att-b1", "prj-p/att-b2"] and c2 is not None and n2 == 2
    p3, c3, n3 = store.keys_page("prj-p", after=c2, limit=2)
    assert p3 == ["prj-p/att-b3"] and c3 is None and n3 == 1

    # copy-to-s3 cleans unbounded (keys_budget=None) even when KEYS_PER_PASS is tiny.
    monkeypatch.setattr(attachments, "KEYS_PER_PASS", 1)
    monkeypatch.setattr(attachments, "BLOB_GRACE", -60)
    volume = tmp_path / "vol"
    volume.mkdir()
    owner = flow.human(lambda **kw: make_client(attachment_dir=volume, **kw), migrated)
    flow.project(owner, "maity")
    with migrated.connect() as conn:
        project = conn.execute(select(t.project.c.id)).scalar_one()
    target = S3Store(config)
    for i in range(4):
        target.put(attachment_store.key_of(project, f"att-cli-stray-{i}"), b"old")
    cleaned = cli._clean_bucket(migrated, target, apply=True)
    assert cleaned == {"tombstoned": 0, "orphans": 4, "failed": 0}
