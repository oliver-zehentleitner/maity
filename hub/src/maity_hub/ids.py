"""Opaque ids: a readable prefix and 12 random Crockford base32 characters.

Clients never parse them (docs/api.md §1.1); the prefix only helps a human
reading a log. 60 random bits keep collisions out of reach for one
instance; the primary key catches the impossible case.
"""

from __future__ import annotations

import hashlib
import re
import secrets

CROCKFORD = "0123456789abcdefghjkmnpqrstvwxyz"

PREFIXES = {
    "human": "hum",
    "agent": "agt",
    "project": "prj",
    "join": "join",
    "credential": "crd",
    "session": "ses",
    "task": "tsk",
    "release": "rel",
    "contract": "ctr",
    "request": "req",
    "runner": "rnr",
    "runner_enrollment": "renr",
    "runner_credential": "rcrd",
    "runner_attachment": "ratt",
    "runner_session": "rses",
    "placement": "plc",
    "memory": "mem",
    "conversation": "cnv",
    "cross_chat": "xch",
    "cross_message": "xmsg",
    "agent_chat": "ach",  # a room for two agents of two owners (§9.8)
    "agent_message": "amsg",
    "human_session": "hss",
    "device_code": "dvc",
    "notification_position": "npos",
    "link": "lnk",
    "forge_link": "fgl",
    "forge_credential": "fcr",  # a human's forge write credential (§11.8)
    "chat_access": "cha",
    "chat_access_history": "chh",
    "history": "hst",
    "note": "nte",
    "pending_registration": "preg",
    "invitation": "inv",
    "jour_fixe": "jfx",
    "jour_fixe_series": "jfs",
    "jour_fixe_answer": "jfa",
    "takeover": "tko",
    "attachment": "att",
    "org": "org",
    "org_invitation": "oiv",
    "abuse_report": "rpt",
    "bridge": "brg",
    "maintenance_window": "mnt",
    "maintenance_change": "mnc",
    "claim_request": "clr",  # an outsider's claim request (§6.5; the lead's ruling Q18)
    "sign_in_identity": "idn",  # a sign-in provider's identity linked to an account (§2.11.5)
    "duty": "dty",  # an agent's duty in the calendar (§21.1)
    "duty_occurrence": "doc",  # one due time of a duty (§21.2)
}


RANDOM_LENGTH = 12


def new_id(entity: str) -> str:
    return f"{PREFIXES[entity]}-{''.join(secrets.choice(CROCKFORD) for _ in range(RANDOM_LENGTH))}"


def derived_id(entity: str, seed: bytes) -> str:
    """An id of `new_id`'s form that `seed` decides: each of the first 12 bytes of its SHA-256
    picks one Crockford character (byte mod 32). Two transactions that derive from the same
    seed get the same id and collide on the key instead of writing two rows."""
    digest = hashlib.sha256(seed).digest()
    tail = "".join(CROCKFORD[b % len(CROCKFORD)] for b in digest[:RANDOM_LENGTH])
    return f"{PREFIXES[entity]}-{tail}"


def has_shape(entity: str, value: str) -> bool:
    """Whether `value` is an id `new_id(entity)` could have made: the hub checks an id a
    request presents before it asks the database for it. A change of `new_id`'s form must
    keep accepting the ids made before it (hub/context/credentials.md dcc12e31)."""
    prefix = f"{PREFIXES[entity]}-"
    random = value[len(prefix) :]
    return (
        value.startswith(prefix)
        and len(random) == RANDOM_LENGTH
        and all(c in CROCKFORD for c in random)
    )


# An agent instance's id (docs/api.md §6.17): no 0, 1, i, l or o, so that it reads
# aloud and types without doubt. Four characters now; the pattern takes five.
INSTANCE_ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"
INSTANCE_LENGTH = 4
# The one pattern of an instance id in the hub: INSTANCE_ALPHABET as a class, four or five long.
# `INSTANCE_RE` for a pattern that embeds it (a mention's `#<instance>`), `INSTANCE_PATTERN` to
# match one alone. The CLI keeps its own copy (`maity.commands.join`), another package.
INSTANCE_RE = r"[2-9a-hjkmnp-z]{4,5}"
INSTANCE_PATTERN = re.compile(INSTANCE_RE)


def new_instance_id(taken: set[str]) -> str:
    """An id not in `taken`: every id the membership ever gave, revoked ones included."""
    while True:
        candidate = "".join(secrets.choice(INSTANCE_ALPHABET) for _ in range(INSTANCE_LENGTH))
        if candidate not in taken:
            return candidate
