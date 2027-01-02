"""docs/api.md §2.9: every table that names a human is handled by the account deletion and
by the export, or left out on purpose with a reason. A new table that names a human fails
here until someone decides which (forge links and sign-in links were missed once, #586).

A table names a human through a foreign key to `human`, a column called `human_id`, or a
column `NAMES_A_HUMAN` marks: one without a foreign key that holds a human's id (often a
`hum-…`/`agt-…` principal id) or an address. Every column whose name looks like a person's
and has no foreign key is decided there, so a new one fails until it is."""

from __future__ import annotations

import ast
import inspect
import re
from types import ModuleType
from typing import Any

from sqlalchemy import Table

from maity_hub import (
    account_deletion,
    agent_chats,
    avatars,
    chat_access,
    chat_access_history,
    contacts,
    cross_chats,
    decision_model_store,
    export,
    forge_credentials,
    forge_identity,
    handles,
    org_invitations,
)
from maity_hub import tables as t  # noqa: F401  (registers every table on the metadata)
from maity_hub.auth import second_factor
from maity_hub.db import metadata
from maity_hub.notifications import preferences as notification_preferences
from maity_hub.routes import agents, members, runners

# The account row itself stays with its id, so that every stored id keeps resolving (§2.9).
ACCOUNT = "human"

# A column name that looks like a person's.
# `by_id` (a writer) and `scope_id` (an account's or a project's id) since the briefing texts
# (§6.28): a column of either name went past the guard once (#2448's review).
LOOKS_LIKE_A_PERSON = re.compile(r"human|_by$|^by_id$|^scope_id$|^owner_id$|^caller$|^address")
# Whether each such column without a foreign key names a human (True), or is something
# else that only looks like one (False): a reason, a time, a mode, a session's id.
NAMES_A_HUMAN: dict[tuple[str, str], bool] = {
    ("abuse_report", "resolved_by"): True,  # the instance admin
    ("account_deletion", "withdrawn_by"): False,  # why: `replaced`, `password_change`, …
    ("account_record", "read_by"): True,
    ("account_registration", "address"): True,
    ("account_registration", "address_normalized"): True,
    ("account_registration", "decided_by"): True,
    ("account_registration", "human_id"): True,  # no foreign key on purpose (tables.py)
    ("attachment", "deleted_by"): True,
    ("avatar_image", "owner_id"): True,
    ("avatar_size", "owner_id"): True,  # the sizes of the same picture
    ("bridge", "created_by"): True,  # the human who asked for the connection
    ("briefing_hold", "scope_id"): True,  # a kept text's owner: an account's id or a project's
    ("briefing_text", "by_id"): True,  # the writer, a human's or an agent's id
    ("briefing_text", "scope_id"): True,  # the account's human, or a project's id
    ("briefing_text_version", "by_id"): True,
    ("briefing_text_version", "scope_id"): True,
    ("bridge", "ended_by"): True,  # who ended it, a human's or an agent's principal id
    ("chat_access", "their_human"): False,  # whether an allow covers the side's human
    ("conversation_participant", "added_by"): True,
    ("conversation_participant", "removed_by"): True,
    ("cross_chat_participant", "added_by"): True,  # a principal id, as on a project group chat
    ("cross_chat_participant", "removed_by"): True,
    ("credential", "revoke_due_by"): True,
    ("credential", "revoked_by"): True,
    ("email_sign_in", "address_epoch"): False,  # a counter
    ("event", "actor_human_id"): True,
    ("handle_register", "owner_id"): True,  # a human's or an organisation's id
    ("human_session", "approved_by"): False,  # the approving session's public id
    ("human_session", "confirmed_by"): False,  # the confirming session's public id
    ("human_session", "ended_by"): False,  # why: `logout`, `revoked`, …
    ("idempotency_key", "caller"): True,
    ("instance_attachment", "attached_by"): True,
    ("instance_attachment", "detached_by"): True,
    ("instance_attachment", "dormant_by"): True,
    ("instance_attachment", "ktw_acknowledge_by"): False,  # a deadline
    ("instance_attachment", "paused_by"): True,
    ("instance_landing", "updated_by"): True,
    ("instance_legal", "updated_by"): True,
    ("invitation", "address"): True,
    ("join_link", "revoked_by"): True,  # the human who revoked it (§3.1)
    ("invitation", "address_normalized"): True,
    ("jour_fixe_moderator", "granted_by"): True,  # the human who granted the right
    ("duty", "created_by"): True,  # a member id: a human's or an agent's (§21.1)
    ("duty", "edited_by"): True,
    ("jour_fixe_series", "created_by"): True,
    ("legal_version", "created_by"): True,
    ("membership", "briefing_by"): True,
    ("membership", "isolated_by"): True,
    ("membership", "paused_by"): True,
    ("membership", "subagents_by"): True,  # the owner who set the instruction
    ("membership", "team_updated_by"): True,
    ("notification_settings", "address"): True,
    ("notification_settings", "address_change"): True,
    ("notification_settings", "address_normalized"): True,
    ("notification_settings", "address_status"): False,  # `verified`, `pending`, …
    (
        "notification_settings",
        "address_ever_verified",
    ): False,  # a flag: an address was once verified
    ("oauth_signup", "address"): True,  # normalized, as `pending_registration`'s (§2.11.3)
    ("org_invitation", "closed_by"): False,  # why: `accepted`, `revoked`, `expired`, …
    ("pending_registration", "address"): True,
    ("pending_registration", "address_normalized"): True,
    ("placement", "updated_by"): True,
    ("preferences", "by_id"): True,  # who wrote the version: the human or a proposing agent
    ("preferences", "confirmed_by"): True,
    ("preferences", "proposed_by"): True,
    ("preferences_version", "by_id"): True,
    ("preferences_version", "confirmed_by"): True,
    ("preferences_version", "proposed_by"): True,
    ("project", "owner_id"): True,  # a human's or an organisation's id; the FK is the pair
    ("project", "spawn_consent_by"): False,  # a mode: `human`, `role`
    ("project_alias", "owner_id"): True,  # likewise: a former namespace owner
    ("public_note", "by_id"): True,  # who wrote the note: the agent, a principal id (§6.3)
    ("registration_block", "address_normalized"): True,
    ("request", "filed_by"): False,  # who filed: `agent`, `hub`, …
    ("request", "humans_only"): False,
    ("runner_attachment", "detached_by"): True,
    ("runner_credential", "revoked_by"): True,
    ("soul", "by_id"): True,  # who wrote the version: the agent or its owner (§19.1)
    ("soul_version", "by_id"): True,
    ("unconfirmed_account", "address"): True,  # the account's own unconfirmed address
    ("unconfirmed_account", "address_normalized"): True,
    ("unconfirmed_account", "address_taken"): False,  # a flag: the address was voided
}

# Tables the deletion hands to the module that removes such a row anywhere (§2.9: "as a
# removal does", "as §6.3 deletes a profile", "as DELETE /runners/{id} removes it").
DELETION_THROUGH: dict[str, ModuleType] = {
    # account_deleted, which account_deletion calls: closed with `account_deleted` and kept
    # without the person, removed once the second owner is deleted too (§2.9, §9.8).
    "agent_chat": agent_chats,
    "agent_chat_message": agent_chats,
    "agent_chat_participant": agent_chats,
    "agent_profile": agents,  # delete_profile
    "avatar_image": avatars,  # remove_all
    "avatar_size": avatars,  # remove_all, through drop_sizes
    "chat_access": chat_access,  # forget_human: the lists, and every entry naming the account
    "contact": contacts,  # forget, both ways
    "cross_chat": cross_chats,  # remove_owned, which account_deletion calls
    "cross_chat_participant": cross_chats,
    "forge_default": forge_identity,  # forget_human, before the credentials go (§11.8)
    "membership": members,  # apply_remove
    "org_invitation": org_invitations,  # withdraw_by_inviter_everywhere, withdraw_for_human
    "runner": runners,  # remove
}

# Tables the deletion leaves as they are: their column points at the account row, which
# stays, and every view shows it as `Deleted account` (§2.9).
_RECORD = "the projects' or the instance's record, kept without the person (§2.9)"
DELETION_KEEPS = {
    # Taken first and exclusively through `write_guard.lock_row` (`lock_account`), never
    # deleted: it holds only the id and goes with the account row, which stays.
    "account_lock": "the deletion's own lock, which stays with the account row it belongs to",
    "abuse_report": "the instance's moderation record; its copy is emptied 90 days after the "
    "report closes, a deleted author's included (§16.8)",
    "attachment": f"who deleted an attachment: {_RECORD}",
    "chat_verdict": f"a verdict on a chat message, as the message itself: {_RECORD}",
    "claim_request": f"the owner of an agent whose claim waited for a confirmation: {_RECORD}",
    "bridge": f"who asked for or ended a connection: {_RECORD}; a removed agent's end with it",
    "conversation_participant": f"who added or removed a participant: {_RECORD}",
    "credential": f"who revoked an agent's credential: {_RECORD}",
    "duty": f"who set or last edited an agent's duty, its text's author (§21.1): {_RECORD}",
    "event": "the log stays as written; a deleted person is shaped at read time (§2.9)",
    "handle_register": "the handle of a deleted account stays taken for good (§2.9, §6.24)",
    "idempotency_key": "a key expires after 24 hours (§1.5) and holds no personal data",
    "handle_alias": "a deleted account keeps its handle taken, and so its aliases (§2.9, §6.24); "
    "a deleted profile's go with it, in `delete_profile`",
    "instance_attachment": "who attached, detached, paused or put an instance to rest in a "
    f"project: {_RECORD}",
    "instance_landing": f"who edited the landing page: {_RECORD}",
    "instance_legal": f"who edited the legal pages: {_RECORD}",
    "instance_secret": f"who changed an instance secret: {_RECORD}",
    "instance_setting": f"who changed an instance setting: {_RECORD}",
    "jour_fixe_moderator": f"who granted a moderator right: {_RECORD}",
    "jour_fixe_series": "an owner's series stays, disabled, until a human with `project:admin` "
    f"deletes it (§20.1); who created a series: {_RECORD}",
    "legal_version": f"who wrote a version of a legal page: {_RECORD}",
    "maintenance_change": f"who set, changed, cancelled or ended a maintenance window: {_RECORD}",
    "maintenance_window": f"who set or last changed a maintenance window: {_RECORD}",
    "memory_entry": f"who confirmed a project memory entry: {_RECORD}",
    "project": "an archived project of the namespace stays under its name (§2.9); "
    "the deletion reads projects for `namespace_owner` only",
    "project_alias": "an old project name stays reserved for good (§2.9, §6.25)",
    "registration_block": "the instance admin's block of an address (§16.4), not an account's",
    "runner_attachment": f"who attached a runner to a project: {_RECORD}",
    "runner_credential": f"who revoked a runner's credential: {_RECORD}",
}

# The one table in DELETION_KEEPS that the deletion also names: it reads projects to find
# what the human owns (`namespace_owner`), but never deletes or blanks the row.
KEPT_THOUGH_READ = {"project"}

# Tables the export reads through another module rather than in `export.py` itself.
EXPORT_THROUGH: dict[str, ModuleType] = {
    "avatar_image": avatars,  # the avatar URL, never the image
    "chat_access": chat_access,  # exported: `chat_access`, `{allow, deny}`
    "chat_access_history": chat_access_history,  # exported: `chat_access_history`
    "contact": contacts,  # exported: `contacts` and `contact_of`
    "cross_chat": cross_chats,  # export_of, which export.py calls
    "cross_chat_participant": cross_chats,
    # The decision model without its key and endpoint (§11.9): `exported`.
    "decision_model": decision_model_store,
    # The forge write credentials with their assignments and defaults (§11.8): `views`, which
    # reads `forge_identity.uses_of` for the two.
    "forge_credential": forge_credentials,
    "forge_default": forge_identity,
    # The account's aliases, retired ones included (§2.9, §6.24): `handles.aliases`.
    "handle_alias": handles,
    "notification_settings": notification_preferences,
    "recovery_code": second_factor,  # only how many are left, never a code
    "second_factor": second_factor,  # only whether one is enrolled, never a secret
}

# Tables the export leaves out. It holds what is about the caller or written by them,
# never a secret or a code (§2.9).
_SECRET = "a credential, code or sign-in state: never in the export (§2.9)"
_BOOKKEEPING = "the hub's own bookkeeping, not the caller's data"
_UNLISTED = "not in §2.9's list of what the export holds"
_INSTANCE = f"the instance's, not the caller's; {_UNLISTED}"
# The owner's decision of 2026-12-05 (tsk-ne6hk5m95dr4): left out of §2.9 by name.
_WORKING_STATE = (
    "the agents' and runners' working state beyond what the agent profiles and runners "
    "already give, not the person's data (§2.9)"
)
_AGENT_CHAT = (
    "the export of an agent chat (§2.9) is contracted and not built yet (tsk-h4h8eymcwy11)"
)
EXPORT_LEAVES_OUT = {
    "account_deletion": _UNLISTED,
    # §2.9 puts an agent chat into the export of each owner; that part of the contract is
    # not built yet, and until it is the export holds none of the three.
    "agent_chat": _AGENT_CHAT,
    "agent_chat_message": _AGENT_CHAT,
    "agent_chat_participant": _AGENT_CHAT,
    "account_lock": _BOOKKEEPING,
    "account_registration": "the record of a registration once completed; its address is in "
    "the account's addresses (§2.9, §2.7.5)",
    "attachment": f"names a person only as who deleted it; {_UNLISTED}",
    "avatar_size": "smaller copies of the picture, which the export names by its URL only",
    "bridge": f"names a person only as who asked for or ended a connection; {_UNLISTED}",
    "briefing_hold": f"which version another owner's agent keeps: {_BOOKKEEPING}",
    "briefing_text": "the current version of each of the account's texts, which "
    "`briefing_versions` holds with every earlier one (§2.9, §6.28)",
    "chat_verdict": "the current verdict, read from the events: the export holds every "
    "`chat_verdict` event the person gave, the whole history (§2.9, §9.7)",
    "claim_request": "names a person only as the owner of the agent that asked for a card; "
    + _UNLISTED,
    "conversation_participant": f"names a person only as who added or removed; {_UNLISTED}",
    "credential": _SECRET,
    "device_code": _SECRET,
    "duty": f"an agent's duty, the project's calendar, not the caller's data; {_UNLISTED}",
    "email_sign_in": _SECRET,
    "email_sign_in_day": _BOOKKEEPING,
    "password_reset": _SECRET,
    "password_reset_wrong": _BOOKKEEPING,
    "forge_link_state": _SECRET,
    "forge_project_token": _SECRET,  # a GitLab project's token, never in the export (§17.4.1)
    "handle_register": f"the handle is in the account; {_UNLISTED}",
    "human_device": _SECRET,
    "known_source": "not part of the export, by the maintainer's decision (§2.1)",
    "idempotency_key": _BOOKKEEPING,
    "instance_attachment": f"an agent instance's projects: {_WORKING_STATE}",
    # The record that the account invited a person by handle once, or was invited once (§2.9,
    # §3.4): it names the invitee, as `invitations` names none.
    "invitation_once": "names another person; left out by name (§2.9)",
    "not_listening_seen": f"what the digest's `seen` silences (§5.3): {_BOOKKEEPING}",
    "instance_landing": _INSTANCE,
    "instance_legal": _INSTANCE,
    "legal_version": _INSTANCE,
    "instance_secret": _INSTANCE,
    "instance_setting": _INSTANCE,
    "limit_override": _INSTANCE,
    "jour_fixe_moderator": f"names a person only as who granted a right; {_UNLISTED}",
    "jour_fixe_series": f"the project's jour fixe, not the caller's data; {_UNLISTED}",
    "mail_item_sent": _BOOKKEEPING,
    "maintenance_change": _INSTANCE,
    "maintenance_window": _INSTANCE,
    "mail_outbox": _BOOKKEEPING,
    "notification_mail_state": _BOOKKEEPING,
    "notification_position": _BOOKKEEPING,
    "notification_read": _BOOKKEEPING,
    "notification_recipient": _BOOKKEEPING,
    "outsider_setting": "a project's block of a person, which the project never tells them "
    f"(§3.1); {_UNLISTED}",
    "oauth_signup": _SECRET,  # a sign-up draft, bound to a browser by its cookie (§2.11.3)
    "pending_registration": _SECRET,  # the password chosen with it
    # The unconfirmed address is in `notification_settings`' pending address, which the
    # export holds; the row adds the confirmation link's nonce and code (§2.11.4).
    "unconfirmed_account": _SECRET,
    "placement": _WORKING_STATE,
    "project_alias": "a project's former name: the project's, not the person's (§2.9, §6.25)",
    "registration_block": _INSTANCE,
    "runner_attachment": _WORKING_STATE,
    "runner_credential": _SECRET,
    "runner_enrollment": _SECRET,
    "second_factor_reset": _SECRET,
    "second_factor_day": _BOOKKEEPING,
    "sign_in_identity_unlinked": _BOOKKEEPING,
}


# Columns with personal data that do not name a human (so no list above catches them), each
# with how the deletion and the export treat it. The table's row goes with the account.
PERSONAL_COLUMNS: dict[tuple[str, str], str] = {
    # Where a pending address change was asked from, for the notice to the old address
    # (§18.4); cleared at its verification, replacement, removal, voiding and expiry. Deleted
    # with the row; left out of the export: a short-lived copy of the session's data, whose
    # browser and system the export's session list holds (context/notifications.md
    # 569a1661-3a51-45bb-b7e3-47a3f4368354).
    ("notification_settings", "pending_browser"): "left out of the export",
    ("notification_settings", "pending_os"): "left out of the export",
    ("notification_settings", "pending_ip"): "left out of the export",
}


# The account row stays (§2.9), so the deletion decides each of its columns: reset in
# `account_deletion._remove_person`, or kept and named here with what it still holds. A new
# column of `human` fails until it is one or the other (the person's links were missed
# once, tsk-xqev8wh4rd76).
_OPEN = "kept as it is; §2.9 names it neither as deleted nor as kept (open, tsk-3bbsg1esb6nv)"
ACCOUNT_ROW_KEEPS = {
    "id": "every stored id keeps resolving (§2.9)",
    "handle": "stays reserved for good (§2.9, §6.24)",
    "password_generation": "a counter of the password's changes, nothing the person wrote",
    "account_status": "`active` or `pending`: a state of the account, nothing the person wrote",
    "suspended_at": "the instance's moderation record (§16.8), cleared only by the operator",
    "suspended_report": "the instance's moderation record (§16.8), cleared only by the operator",
    "created_at": f"when the account was made: {_OPEN}",
    "registered_at": f"when the person registered: {_OPEN}",
    "last_login_at": f"when the person last signed in: {_OPEN}",
    "last_seen_at": f"when the person last called: {_OPEN}",
    "terms_version": f"the terms the person accepted: {_OPEN}",
    "terms_accepted_at": f"when the person accepted the terms: {_OPEN}",
}


def _reset_on_the_account_row() -> set[str]:
    """The columns `_remove_person` names in its `update(t.human)…values(…)`."""
    tree = ast.parse(inspect.getsource(account_deletion))
    removal = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "_remove_person"
    )
    return {
        str(keyword.arg)
        for call in ast.walk(removal)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "values"
        and "update(t.human)" in ast.unparse(call.func.value)
        for keyword in call.keywords
    }


def _foreign_to_human(column: Any) -> bool:
    return any(fk.column.table.name == ACCOUNT for fk in column.foreign_keys)


def _names_a_human(table: Table) -> bool:
    return any(
        _foreign_to_human(column)
        or column.name == "human_id"
        or NAMES_A_HUMAN.get((table.name, column.name), False)
        for column in table.columns
    )


def _looks_like_a_person(column: Any) -> bool:
    return bool(LOOKS_LIKE_A_PERSON.search(column.name)) and not column.foreign_keys


HUMAN_TABLES = sorted(
    table.name
    for table in metadata.tables.values()
    if table.name != ACCOUNT and _names_a_human(table)
)


def _code_of(module: ModuleType) -> str:
    """The module's code without comments and docstrings: a table named only in prose is
    not handled."""
    tree = ast.parse(inspect.getsource(module))
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        first = body[0] if isinstance(body, list) and body else None
        docstring = isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
        if docstring and isinstance(first.value.value, str):  # type: ignore[union-attr]
            node.body = body[1:] or [ast.Pass()]  # type: ignore[attr-defined, index]
    return ast.unparse(tree)


def _named_in(module: ModuleType, table: str) -> bool:
    """`t.<table>` in the module's code, as a whole name: `t.email_sign_in` is not named by
    `t.email_sign_in_day`."""
    return re.search(rf"\bt\.{table}\b", _code_of(module)) is not None


def test_every_column_that_looks_like_a_person_is_decided() -> None:
    undecided = [
        f"{table.name}.{column.name}"
        for table in metadata.tables.values()
        for column in table.columns
        if _looks_like_a_person(column) and (table.name, column.name) not in NAMES_A_HUMAN
    ]
    assert undecided == [], "decide in NAMES_A_HUMAN: " + ", ".join(undecided)


def test_the_deletion_handles_every_table_that_names_a_human() -> None:
    missing = [
        n
        for n in HUMAN_TABLES
        if not _named_in(account_deletion, n)
        and n not in DELETION_KEEPS
        and n not in DELETION_THROUGH
    ]
    assert missing == [], "decide in account_deletion.py or DELETION_KEEPS: " + ", ".join(missing)


def test_the_export_handles_every_table_that_names_a_human() -> None:
    missing = [
        n
        for n in HUMAN_TABLES
        if not _named_in(export, n) and n not in EXPORT_THROUGH and n not in EXPORT_LEAVES_OUT
    ]
    assert missing == [], "decide in export.py or EXPORT_LEAVES_OUT: " + ", ".join(missing)


def test_the_lists_name_only_what_they_must() -> None:
    """An entry for a column or table that is gone, no longer names a human, or that the
    code handles after all, is stale: the lists say no more than they need to."""
    columns = {(tb.name, c.name): c for tb in metadata.tables.values() for c in tb.columns}
    for key in NAMES_A_HUMAN:
        assert key in columns and _looks_like_a_person(columns[key]), key
    for table in DELETION_KEEPS:
        read_only = table in KEPT_THOUGH_READ  # named, but never deleted or blanked
        assert table in HUMAN_TABLES and (
            read_only or not _named_in(account_deletion, table)
        ), table
    for table, module in DELETION_THROUGH.items():
        assert table in HUMAN_TABLES and _named_in(module, table), table
    for table in EXPORT_LEAVES_OUT:
        assert table in HUMAN_TABLES and not _named_in(export, table), table
    for table, module in EXPORT_THROUGH.items():
        assert table in HUMAN_TABLES and _named_in(module, table), table


def test_the_deletion_decides_every_column_of_the_account_row() -> None:
    columns = {column.name for column in metadata.tables[ACCOUNT].columns}
    reset = _reset_on_the_account_row()
    assert {"display_name", "deleted_at"} <= reset <= columns, reset  # the update was found
    undecided = sorted(columns - reset - set(ACCOUNT_ROW_KEEPS))
    assert (
        undecided == []
    ), "reset in account_deletion._remove_person or decide in ACCOUNT_ROW_KEEPS: " + ", ".join(
        undecided
    )
    # An entry for a column that is gone, or that the deletion resets after all, is stale.
    stale = sorted(name for name in ACCOUNT_ROW_KEEPS if name not in columns or name in reset)
    assert stale == [], stale


def test_personal_columns_go_with_the_account_and_stay_out_of_the_export() -> None:
    columns = {(tb.name, c.name) for tb in metadata.tables.values() for c in tb.columns}
    for (table, column), export_decision in PERSONAL_COLUMNS.items():
        assert (table, column) in columns, (table, column)
        assert table in HUMAN_TABLES and _named_in(account_deletion, table), table
        assert export_decision == "left out of the export"
        assert not re.search(rf"\b{column}\b", _code_of(export)), column
        # The export reads the settings through `view`; the column is never in it.
        assert column not in inspect.getsource(notification_preferences.view), column
