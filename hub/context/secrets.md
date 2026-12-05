# Secrets

How the hub changes its instance key (`MAITY_SECRET_KEY`) without losing what it sealed or
keyed with it.

## The instance key is rotated by reading with the old key next to the new one, and `maity-hub rekey` reseals

**Id:** bdbdb2e1-5ae2-4886-94ff-489b70425dbf
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-xa7wf47nw7r6 (the maintainer's go of 2026-12-02 on the lead's option A, for 0.1.2), and the lead's answers on its open points (seq 258861: recovery codes counted, not refused; a value that opens with neither key refuses the run; the command modelled on `seal-verifiers`)
**See:** credentials.md#sealing-a-credentials-verifier-is-opt-in-behind-maity_seal_verifiers-default-off-seal-verifiers-seals-older-rows — 0ce47fbe-77f9-4576-8e20-bb7f4d2a4ff2 — as of 2026-12-02
**Revisit when:** a sealed value gets a key id of its own, the hub keeps more than one previous key, or a new user of the instance key is added (it must join `rekey.SEALED_KINDS` or say why not)

`MAITY_SECRET_KEY_OLD` holds the key being replaced while the operator rotates. While it is
set, every read of a value sealed with the raw instance key tries the new key, then the old
one (`secretbox.open_either`), and the derived-key readers (notification positions, known
sources, recovery codes, address locks) try both forms. Every write uses the new key only.
`maity-hub rekey` then reseals, in batches each in a short transaction of its own, writing a
row only while it still holds the value read: the verifiers of agent and runner credentials,
second-factor secrets and pending ones, human forge tokens, forge webhook secrets and a
stored SMTP password. A value the new key opens is skipped, so a second run reseals nothing.

- **Wrong old key:** before writing, the command opens every sealed value. One that opens
  with neither key refuses the run with nothing written, naming the kind and the count. That
  also catches an altered row: the operator looks at it instead of the run skipping it. A
  value that opens with neither key in the scan after the run (a pod on a third key wrote
  meanwhile) stops the run before it deletes anything, is named in the output and exits 1;
  it is not in `left with old key`, so that line alone is never the all-clear.
- **What cannot be resealed:** a recovery code's HMAC and a known source's fingerprint, since
  neither input is stored. Recovery codes are counted per human and never resealed; such a
  code works under either key during the rotation and then gets the answer of any wrong code.
  Its human is told at the rotation's start (6ce83df5, below).
  Fingerprints not under the new key are deleted. Notification positions are not stored and
  open under either key until the old key goes. Counts keyed by an address and the read
  limit's log tags start fresh.
- **Out of scope:** everything keyed with `MAITY_MAIL_SIGNING_KEY` (mail links and codes) is a
  key of its own and untouched.
- **Without the old key** the command reseals nothing: it checks that the new key opens
  everything, and deletes lock rows and fingerprints not under it. That is the run after the
  old key is removed.
- **Going back:** after `rekey` ran, the old key alone opens nothing it resealed, so a
  rollback of the settings is no way back. Swapping the two keys and running `rekey` again is
  (chart README, "Rotating the instance key"). Adopting a first key on an instance with none is
  not a rotation: the fallback keys are replaced as before.
- **A lock row deleted under a live lock:** `rekey` deletes each row at most once per run,
  and `addresses.take_lock` makes a row deleted between its insert and its lock again once,
  so a request that meets the deletion still locks.
- **Memory:** both passes, the check before the first write and the reseal, read each kind
  `rekey.PAGE` rows at a time by keyset on its one-column key and keep only counts between
  pages, so the run holds one page with its plaintexts, never the whole table. The check
  still covers every page of every kind before the first write. The first version kept every
  scanned row until the run ended; the lead left paging to a card of its own
  (tsk-5vh7k71e1gfw, review A3156) rather than reworking the write path in the pull request
  that brought the command. Paging reads each page again for the reseal, so a value written
  between the check and its page is judged as it then stands, and the scan after the run
  still catches one under a third key.
- **No secret in output:** keys are named by `secretbox.key_id`, the first 6 bytes of HKDF of
  the key under its own purpose, public. The startup log of a pod in a rotation names both.
- **A TOTP check at the instant of its reseal:** the check consumes a code only while the
  row still holds the secret it read (`second_factor._consume_totp`), so a right code checked
  while `rekey` reseals that human's secret fails once and counts as a wrong one; the next
  code works. Left as it is: it takes the same millisecond, once per human per rotation.

**Reason:** rotating the key was a normal operator need with no path: a changed key made
every sealed value unreadable and every agent join again (credentials.md 0ce47fbe, "Key
changed or lost", before this entry). Reading with both keys lets the rollout and the run happen while the hub
serves. Sealing in batches with a compare-and-set lets the command stop and run again, as
`seal-verifiers` does.

**Rejected alternatives:**
- A key id stored in each sealed value: a new format for every sealed column, and a value
  would still be read by trying keys during the change of format.
- Resealing in `migrate` or at a pod's start: a data step in the schema step, and several
  pods would race on it (credentials.md 0ce47fbe rejected the same for sealing).
- A `--drop-recovery-codes` flag, or refusing the run while old-key codes exist: the lead
  chose the count and the documentation (seq 258861); a refusal would hold the rotation
  hostage to every human's next visit.
- Counting and skipping a value that opens with neither key: it would hide a wrong old key
  behind a successful-looking run.
- Keeping a list of previous keys: one rotation at a time is the operator task the card asks
  for; nothing needs an older key once `left with old key 0` is reached.

## A keyed row that cannot be recomputed names its key in a `key_id` column

**Id:** 9f976457-c4e9-4799-9ba9-6abb8d157915
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-xa7wf47nw7r6; the lead's agreement (seq 258867) with the reminders: revision id of at most 32 characters, nullable, no backfill, tested on SQLite, PostgreSQL and MariaDB
**See:** secrets.md#the-instance-key-is-rotated-by-reading-with-the-old-key-next-to-the-new-one-and-maity-hub-rekey-reseals — bdbdb2e1-5ae2-4886-94ff-489b70425dbf — as of 2026-12-02
**Revisit when:** another HMAC whose input is not stored is added under the instance key, or the hub keeps the input of one of these

`recovery_code.key_id` and `known_source.key_id` (migration `20261202130000_key_ids`) hold
`secretbox.key_id` of the key the row's HMAC is under, written with every new row. A row from
before the column holds None, which stands for the key in force when it was written, the old
key at the first rotation. A rotation's start writes that key's id into such recovery-code
rows (6ce83df5, below), so after the rotation None means "no rotation since", and a code
under any other key than the one in force is not counted as left. `rekey` counts the humans with unused recovery codes whose
`key_id` is not the new key's, and deletes such fingerprints. The label only sorts rows: a
code or fingerprint is accepted by digest equality, a sealed value by decryption. A label is
48 bits, so two keys may share one; then the hub does not start with the pair, and `rekey`
refuses before it reads or writes anything, since old rows would pass as new. The start
refuses too, not only `rekey`: pods on such a pair would stamp one label under both keys,
and no later run, forward or back, could sort those rows (review A3157).

**Reason:** an HMAC does not reveal its key. Without a marker the command could neither give
the count the lead asked for nor delete only the old fingerprints: it would reset all of
them, and a second run would reset the new ones too.

**Rejected alternatives:**
- Resetting every fingerprint and counting every human with codes: not idempotent, and a
  count that never reaches zero tells the operator nothing.
- Telling old rows from new by time (`last_at`, a creation time): a pod's clock and the
  moment the new key reached every pod are not one point.
- Backfilling the column: the key in force is not known to a migration, and None already
  says "from before". The rotation's start knows it (the old key) and labels the recovery
  codes then; the fingerprints need no label, since `rekey` deletes every one not under the
  new key.

## During a rotation an address lock takes both rows, in the digests' sorted order

**Id:** bab6d77c-9887-4a7c-984c-1e892a232c5a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-xa7wf47nw7r6; the lead's agreement (seq 258865) on deleting the old-key lock rows, taking both rows, and testing two pods on different key sets on one pending registration; the sorted order and the cleanup's one row per transaction: review A3157 of PR #2381 (it found that old first deadlocks during an aborted rotation)
**See:** notifications.md#a-lock-row-holds-the-addresss-hmac-never-the-address — 25f27b8d-6405-400f-b2f0-c561a4dce360 — as of 2026-12-02
**Revisit when:** the lock rows come to hold data, or a pod can hold more than two keys

A lock row's digest depends on the key (notifications.md 25f27b8d), so while pods with the
old key alone and pods with both keys serve side by side, one address has two rows and the
two kinds of pod would not serialise; pending-registration changes (§2.7.1) have no unique
constraint behind them. While both keys are set, `addresses.lock_keys` returns both rows
in the digests' sorted order, and `lock` and `lock_address` take them in that order. A pod
with one key takes one row and holds nothing while it waits, so it closes no cycle; pods
with both keys take the pair in one order whichever key they call old, so an aborted
rotation (the keys swapped, `rekey` run back) does not deadlock the pods of its rollout
against those still on the forward settings. `forget_locks` deletes both rows of an
address. `rekey` deletes every lock row that is not the new key's row of an address the
database holds, one row per transaction: a request locks an address's rows and then the
registration budget's, so a delete holding two rows at once could close a cycle with it.
The rows allow the deletion, since they only serialise and are made again at their next
use; the run after the old key is removed deletes the rows taken under it during the
rotation. The lock rows do not count in `left with old key`: pods take them under both
keys until the old key goes.

**Reason:** a rotation must not open a window in which two registrations of one address both
pass. Deleting the old rows takes away what a retired, possibly leaked key would confirm
about a guessed address.

**Rejected alternatives:**
- Taking only the new-key row: an old pod and a new pod would each hold a different row for
  the same address.
- Recomputing the old rows under the new key in `rekey`: the rows hold no data, and those of
  addresses no longer stored cannot be recomputed anyway.
- Counting lock rows in `left with old key`: during the rotation pods take them again by
  design, so the number would not reach zero before the old key goes.
- The old-key row first: one order while the keys keep their roles, but an aborted rotation
  swaps them, and pods on the two settings would take the pair in opposite orders.
- Deleting the lock rows in batches, as the sealed values are resealed: a batch holds several
  rows at once, against requests that take two.

## The rotation's rollout has a short gap on several replicas; the docs advise one replica for it

**Id:** 7009857d-3bd3-4c30-b64a-42115e8e21c5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-xa7wf47nw7r6; the lead's choice of option A (seq 258889): document the gap and recommend Recreate or one replica, no third setting
**See:** secrets.md#the-instance-key-is-rotated-by-reading-with-the-old-key-next-to-the-new-one-and-maity-hub-rekey-reseals — bdbdb2e1-5ae2-4886-94ff-489b70425dbf — as of 2026-12-02
**Revisit when:** a rotation in production shows the gap mattered (refused joins or second factors during the rollout), or the chart's default leaves one replica with Recreate

The new key and the old one arrive in one rollout. While it rolls, a pod that has not
restarted holds only the old key and cannot open what an updated pod sealed with the new one:
an agent or runner that joined there (with sealing on), a second factor enrolled, recovery
codes made, a forge token, webhook secret or SMTP password set. It heals once the rollout is
through. With the chart's default of one replica the pod is replaced (Recreate), so there is
no gap; with more, the chart README advises running that upgrade with one replica, or at a
quiet time.

**Reason:** a rotation is rare and short, and one replica for one upgrade is simpler and
safer than a setting the operator can get wrong.

**Rejected alternatives:**
- A third setting (`MAITY_SECRET_KEY_NEXT`, read with, not written with) and two rollouts: no
  gap, but a second setting and an order of steps the operator must get right (the lead's
  choice, seq 258889).

## A rotation tells each human whose recovery codes it ends, once per human and old key

**Id:** 6ce83df5-d051-45a6-bf92-e97257c9955a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-zrq6xd39axpw (the owner's condition for adopting the rotation, 2026-12-03: a warning in the web and a mail, once per rotation, keyed by the old key's id, not per restart); the design note to the lead before building (seq 267491); reviews A3215 and A3220 of #2403, whose findings the lead ordered fixed (seq 277023); the owner's decision that the warning repeats about every 90 days as a reminder (req-8bwzmrgc0dbh, relayed by the lead, seq 278181)
**See:** secrets.md#the-instance-key-is-rotated-by-reading-with-the-old-key-next-to-the-new-one-and-maity-hub-rekey-reseals — bdbdb2e1-5ae2-4886-94ff-489b70425dbf — as of 2026-12-04
**Revisit when:** recovery codes come to be stored so that a rotation can reseal them, the hub keeps more than one previous key, a rotation's start gets a record of its own, or the account records' retention changes from 90 days (the reminder's interval follows it)

A recovery code cannot be resealed (bdbdb2e1), so a human who does not know finds out only
when they need the code. `second_factor.tell_rotation` runs in `start_once` when both keys
are set, and in every `rekey` run that is not a dry run. Under an advisory lock it labels the
recovery codes from before key ids with the old key (9f976457), then writes
`second_factor_changed` with `change: recovery_codes_expiring`, by `operator` and with
`rotation` set to the old key's id, for every enrolled human with unused codes under the old
key who has no such record for that id yet. The record is a security notification whose mail
goes at once, in the human's language, to a verified address, with its own text (why, and
where to make new codes, no takeover wording) and a link to Security. `GET
/auth/second-factor` gives `recovery_codes_expiring`; the dashboard warns on Security and in
the banner of `factor-banner.js` until new codes are made, not while the instance has the
factor off. After the rotation `recovery_codes_left` counts only codes under the key in force
(or from before any rotation), which is how Security can say that none works. An aborted
rotation swaps the keys, so its old key's id is another one, and the humans whose newer codes
it ends are told. `rekey` counts the humans with codes on the old key apart from those with
codes under a key an earlier rotation removed, and a dry run says how many it would tell.

**Reason:** the owner adopted the rotation on the condition that this loss is told loudly
and early. Telling at the rotation's start gives the humans the whole window to make new
codes. Keying the record by human and old key's id makes it once per human and rotation,
whatever the number of pods, restarts or runs, and lets every later start and run catch a
human whose codes a pod with the old key alone made after an earlier run. The existing record
and its at-once mail already carry the language, the verified address, the quiet-hours
exemption and the link, as for `instance_off`.

**Rejected alternatives:**
- One mark per rotation in the instance settings (`secret_key.rotation_told`), as
  `sign_in.second_factor_seen` remembers a told switch: the first version of this entry.
  During the rollout a pod with the old key alone can still make codes after the first pod
  with both keys set the mark, and every later run then skipped those humans (review A3220).
- A table of rotations, or of the humans told, with a migration: the warning record itself
  already names the human and, with `rotation`, the old key.
- Telling only in `rekey`: the operator may run it late, or more than once; the start is when
  the window opens.
- A mail of its own outside the notification records: it would repeat the language, the
  address check and the budget the security mail has, and leave no notice in the bell.
- Judging a code from before key ids by its age: a pod's clock and the moment the new key
  reached every pod are not one point (9f976457).

The record is the only memory of who was told, and retention deletes it after 90 days like
every account record. So while the old key stays set, a human still holding an unused code under
it is told again at the first start or run after that: a reminder about every 90 days, which
the owner wants (decision of 2026-12-04, after a review found the repeat). Keeping the record
while its codes are held was built and dropped for that reason: one reminder per quarter is
the point, not a defect.
