"""Tests for tools/split_views_context.py.

Standard library only, so CI runs them without installing anything:
    python3 -m unittest discover -s tools -p 'test_*.py'

The pre-split inputs are checked in under tools/fixtures/split_views_context/.
They are the blobs of web/context/views.md (b7663908) and web/context/index.md
(d874c1e9) at 98fea7e70e7b3ce84b209441e38e43fde7c13919, the main commit this
split was last regenerated from. The changelog job checks out with the default depth
of 1, so that commit is not in the clone: git cannot read the object, and
git show of it exits 128 reporting the path as missing. The copies stay
under tools/, which --check already skips. A views.md outside that skip is
a live reference.

The post-split reference is checked in as well, under after/: the web/context
files the split produced, as main 3cd0bd635233e3dec65d7ef185197e3ab2c71ea5
(#1606) committed them. --check compares the rebuild with that frozen copy,
not with the live web/context, so a Keep the Why entry or index line added
there later does not fail this suite.
"""

from __future__ import annotations

import hashlib
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import split_views_context as split

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "split_views_context"
# git blob ids of the two files named in the module docstring.
BLOBS = {
    "views.md": "b76639081d4ba59d4d3432b85e96f63989079449",
    "index.md": "d874c1e959a795b3e9fcc57f9147afcebfeae581",
}
# git blob ids of web/context/<name> at 3cd0bd635233e3dec65d7ef185197e3ab2c71ea5,
# the files the split produced; after/ holds them.
AFTER_BLOBS = {
    "account.md": "6b35e1679bcb4511f7301995c5db44e7a43f05b5",
    "admin.md": "d2dad0541b693a8860bb0f2d5856bb96e045b612",
    "agents.md": "50758734edb848ebd2b72d14522bade675513e46",
    "board.md": "563170c68f2012234d6cf945d1fb0923bd0f1751",
    "chat.md": "8f6ee794be503f868c079edcbf9319e66dc30a90",
    "inbox.md": "45f293970b5d39cce51a5706ba091608e526134f",
    "jour-fixe.md": "41b98befb6df14008c1b7c8f6a2b887bb59193b7",
    "members.md": "2ff3573024f179b4fc2dee1f869082a7e53a81d9",
    "memory.md": "51a97e7df2d68a2de3ff7e384f01b02bd8a6b598",
    "messages.md": "3e0c1a91cc2678e2199a0c4d3275e2b8f3eff677",
    "organisations.md": "d75d8a15224e8daa2606a1404f6f75cd61f0b3ee",
    "overview.md": "1d3aba3d8ae342bb643378f49e17aab22fc1a02a",
    "people.md": "26fb4f3a9c3e5852a7dc7b9b5decc23c9ff250ae",
    "public-pages.md": "62d2441d48abedf09904c382eec55972ff7770c5",
    "runners.md": "9b383b1da475b1674188566a38b17f3bdd20ad28",
    "settings.md": "df4a83b0a22ad5259b0c581f344b3b6693c9bbd5",
    "shell.md": "95c4ace180aa9c5744ed9dcd1299cc77b0050c42",
    "ticker.md": "4fab1812ee806c390dbdee6ad64f23694df582b3",
    "why.md": "068dae82561fb71f757bbf930ce1f12383c72722",
    "index.md": "daa336697abe1ec962e21faa5c4d9f429bc4f81e",
    "refresh.md": "1470e52fa0dd7d17fd08d10a7a632e753d869967",
    "rendering.md": "77e1654d6363a6d51b9cbc42955bf79d74c822f4",
}
LIVE_CONTEXT = Path(__file__).resolve().parent.parent / "web" / "context"
EXTRA_ENTRY = (
    "\n## A later decision on the members page\n\n"
    "**Id:** 44444444-4444-4444-8444-444444444444\n"
    "**Type:** decision\n"
    "**Status:** active\n\n"
    "Added after the split.\n"
)


def pre_split(name: str) -> str:
    return (FIXTURE / name).read_text(encoding="utf-8")


def blob_sha1(path: Path) -> str:
    data = path.read_bytes()
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


class Split(unittest.TestCase):
    def test_fixtures_are_the_pre_split_blobs(self) -> None:
        self.assertEqual({name: blob_sha1(FIXTURE / name) for name in BLOBS}, BLOBS)

    def test_table_covers_the_views_file_it_was_built_from(self) -> None:
        table = split.load_table()
        entries = split.parse_entries(pre_split("views.md"))
        self.assertEqual(
            [entry_id for entry_id, _ in table],
            [split.id_of(entry) for entry in entries],
        )

    def check(self, *extra: str) -> int:
        return split.main(
            [
                "--views",
                str(FIXTURE / "views.md"),
                "--index",
                str(FIXTURE / "index.md"),
                "--check",
                *extra,
            ]
        )

    def test_frozen_reference_is_the_post_split_commit(self) -> None:
        after = FIXTURE / "after"
        self.assertEqual(
            {path.name: blob_sha1(path) for path in sorted(after.iterdir())}, AFTER_BLOBS
        )
        self.assertEqual(split.FROZEN, after)

    def test_check_reproduces_the_frozen_topic_files(self) -> None:
        self.assertEqual(self.check(), 0)

    def test_check_fails_when_a_byte_of_the_reference_differs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ref = Path(tmp) / "after"
            shutil.copytree(FIXTURE / "after", ref)
            with (ref / "members.md").open("a", encoding="utf-8") as handle:
                handle.write(EXTRA_ENTRY)
            self.assertEqual(self.check("--against", str(ref)), 1)

    def test_an_entry_added_to_a_live_topic_file_does_not_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(LIVE_CONTEXT, root / "web" / "context")
            members = root / "web" / "context" / "members.md"
            with members.open("a", encoding="utf-8") as handle:
                handle.write(EXTRA_ENTRY)
            index = root / "web" / "context" / "index.md"
            index.write_text(
                index.read_text(encoding="utf-8") + "- [later.md](later.md) — a later file\n",
                encoding="utf-8",
            )
            with mock.patch.object(split, "ROOT", root), mock.patch.object(
                split, "CONTEXT", root / "web" / "context"
            ):
                self.assertEqual(self.check(), 0)

    def test_a_standalone_write_keeps_the_live_side_files(self) -> None:
        note = "\n## A later refresh note\n\nAdded after the split.\n"
        with tempfile.TemporaryDirectory() as tmp:
            live = Path(tmp) / "live"
            shutil.copytree(LIVE_CONTEXT, live)
            refresh = live / "refresh.md"
            refresh.write_text(refresh.read_text(encoding="utf-8") + note, encoding="utf-8")
            out = Path(tmp) / "out"
            with mock.patch.object(split, "CONTEXT", live):
                code = split.main(
                    [
                        "--views",
                        str(FIXTURE / "views.md"),
                        "--index",
                        str(FIXTURE / "index.md"),
                        "--write",
                        str(out),
                    ]
                )
            self.assertEqual(code, 0)
            written = (out / "web" / "context" / "refresh.md").read_text(encoding="utf-8")
            self.assertTrue(written.endswith(note))
            self.assertEqual(
                (out / "web" / "context" / "rendering.md").read_text(encoding="utf-8"),
                (live / "rendering.md").read_text(encoding="utf-8"),
            )

    def test_an_unclassified_id_fails(self) -> None:
        entries = split.parse_entries(pre_split("views.md"))
        extra = (
            "## A new decision\n\n"
            "**Id:** 33333333-3333-4333-8333-333333333333\n"
            "**Status:** active\n\n"
            "Not classified.\n"
        )
        with self.assertRaises(split.Unclassified) as caught:
            split.classify(entries + [extra], split.load_table(), {})
        self.assertEqual(caught.exception.ids, ["33333333-3333-4333-8333-333333333333"])

    def test_a_given_family_classifies_the_new_id(self) -> None:
        entries = split.parse_entries(pre_split("views.md"))
        extra = (
            "## A new decision\n\n"
            "**Id:** 33333333-3333-4333-8333-333333333333\n"
            "**Status:** active\n\n"
            "Classified on the command line.\n"
        )
        grouped = split.classify(
            entries + [extra],
            split.load_table(),
            {"33333333-3333-4333-8333-333333333333": "shell"},
        )
        self.assertTrue(
            any(split.id_of(entry).startswith("33333333") for entry in grouped["shell"])
        )

    def test_live_scan_ignores_changelog_vendor_and_dashboard_views(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "changelog.d").mkdir()
            (root / "changelog.d" / "old.md").write_text("see web/context/views.md\n", encoding="utf-8")
            (root / "CHANGELOG.md").write_text(
                "released note still names web/context/views.md\n", encoding="utf-8"
            )
            vendor = root / "web" / "vendor" / "keep-the-why"
            vendor.mkdir(parents=True)
            (vendor / "README.md").write_text("docs/dashboard-views.md\n", encoding="utf-8")
            (root / "web").mkdir(exist_ok=True)
            (root / "web" / "README.md").write_text(
                "docs/dashboard-views.md is not ours\nsee context/views.md\n",
                encoding="utf-8",
            )
            (root / "tools").mkdir()
            (root / "tools" / "split_views_context.py").write_text(
                "the views.md it is given\n", encoding="utf-8"
            )
            self.assertEqual(split.live_views_references(root), ["web/README.md:2"])
        self.assertEqual(split.views_md_lines("docs/dashboard-views.md\n"), [])


if __name__ == "__main__":
    unittest.main()
