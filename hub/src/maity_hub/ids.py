"""Opaque ids: a readable prefix and 12 random Crockford base32 characters.

Clients never parse them (docs/api.md §1.1); the prefix only helps a human
reading a log. 60 random bits keep collisions out of reach for one
instance; the primary key catches the impossible case.
"""

from __future__ import annotations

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
    "human_session": "hss",
    "device_code": "dvc",
    "notification_position": "npos",
    "link": "lnk",
    "forge_link": "fgl",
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
}


RANDOM_LENGTH = 12


def new_id(entity: str) -> str:
    return f"{PREFIXES[entity]}-{''.join(secrets.choice(CROCKFORD) for _ in range(RANDOM_LENGTH))}"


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


def new_instance_id(taken: set[str]) -> str:
    """An id not in `taken`: every id the membership ever gave, revoked ones included."""
    while True:
        candidate = "".join(secrets.choice(INSTANCE_ALPHABET) for _ in range(INSTANCE_LENGTH))
        if candidate not in taken:
            return candidate
