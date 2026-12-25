# Authentication

## A call's side effects commit before the endpoint runs, in their own transaction

**Id:** d9800cc1-6d12-481a-a039-f389d758b11b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-21 (the authentication slice)

Resolving the caller (`maity_hub.auth.caller.authenticate`) and the side
effects every authenticated call has (`docs/api.md` §2.4) — `last_seen_at`
on the human, the membership, the session and the credential, the
renewal of the caller's leases, the move of its claims to the live
session — run in one transaction that commits before the endpoint's own
transaction starts.

**Reason:** presence and leases say that the caller is alive and working,
which is true whether or not the call itself succeeds: an agent whose
claim attempt answers `already_claimed`, or whose report is refused, has
still been heard from. In the endpoint's transaction an error would roll
the renewal back, and an agent that keeps hitting errors would lose its
leases while it works.

**Rejected alternative:** one transaction per request, side effects
included — one commit fewer per call, but a failed call would then erase
the evidence that the caller is alive.

**Updated 2026-11-21 (tsk-w8wnar6nqqsp):** for an agent these side effects are no longer
written inside `authenticate`. An instance may be attached to several projects (§6.17), and
which memberships a call is present in depends on the route's project, so `authenticate`
resolves only the credential, its profile and its owner, and `deps._resolve`'s `confine`
writes the agent's last use, presence, session and leases after it
(`auth.caller.settle_in_project` in the route's project's attachment alone,
`settle_project_less` in every live attachment that is not isolated). Both run in the same
transaction as the authentication (`deps.authenticated`), which still commits before the
endpoint's own, so the decision and its reason hold unchanged. A human's and a runner's side
effects stay inside `authenticate`.

## A runner caller is confined in one place, before any route runs

**Id:** 1d62b2f2-abdb-4470-91dd-8de0517f21b9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** runner design review with the coordinating agent, 2026-10-22

A runner credential (`docs/api.md` §15.1) authenticates like an agent's,
and right after authentication `deps._resolve` decides whether the path is
one a runner may call at all: `/runner/*` passes, a `/projects/*` path
answers `not_found`, everything else `forbidden`. `access.membership`
answers `not_found` for a runner as a second line, so a project route
never finds a membership for one.

**Reason:** about seventeen places branch on `caller.kind` as if there
were two kinds (`principal_id`, `access.membership`, the members,
requests and conversations routes): "not human" means agent, "not agent"
means human. A runner reaching any of them would be taken for the other
kind. Excluding it before the route runs makes those branches
unreachable for a runner, instead of correct only where someone
remembered to add a third case. Raising inside the authentication
transaction also undoes the call's last-use update, as the agent's
other-project refusal does.

**Rejected alternative:** a third case in every branch on `caller.kind`.
Each route would have to be right on its own, and a route added later
without the case would serve a runner as an agent or a human.

## An admin agent's members:admin is a path of its own, not the scope

**Id:** 1a2db596-5fb3-48b0-baa9-2cac8372cc3d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** contract #139 (`docs/api.md` §2.3 ᵃ) and the plan agreed with the contract owner, 2026-10-23

`members:admin` stays human-only in the scope table (`scopes.HUMAN_ONLY`),
so every `require("members:admin")` and `may("members:admin")` in the hub
still refuses an agent. `PATCH` and `DELETE …/members/<built-in function id>` take an
explicit path for an agent with the `admin` role (`maity_hub.admin_agents`).
It decides per target and field, and files a `member_change` proposal where
the owner's go is needed. Only the scope list in the resume packet shows
the limited scope (`scopes.listed_scopes`). The human-only refusals answer
`details.reason: humans_only` and are checked before the scope, so the
answer is the same for an agent of any role.

**Reason:** `members:admin` guards joins, runners, attachments,
placements, the member details and `spawn_consent_by`, more than twenty
checks. Granting the scope and narrowing it everywhere would open each
check that is missed; keeping it closed and opening two endpoints fails
closed.

**Rejected alternative:** granting `members:admin` to admin agents in the
scope table and adding a `kind == "agent"` refusal at every other use. The
table would then say more than the hub allows, and each new use of the
scope would have to remember the exception.

## A session shows a public id, named browser and system, and keeps no address once it ends

**Id:** 3a06ee98-93d4-470d-a749-4ec0d5cf5039
**Type:** decision
**Type:** constraint
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.6.5; the hub owner's notes on the session list (`maity say`, card tsk-bjmkt2akq5dn), 2026-10-23; the implementation, 2026-10-23
**Revisit when:** the hub needs a sign-in history beyond the 90-day account records, or a reverse proxy setup where `net.resolve` cannot tell the client address

`human_session` carries a public id from `ids.new_id` (`hss-…`), never
derived from the cookie's value, which is stored only as its hash. The
browser and the operating system are names from a fixed list, matched
against the `User-Agent` at the sign-in and capped at 64 characters
(`auth.sessions.describe`); the header itself is not stored. `ip` is the
address of the latest call as the trusted-proxy resolution gives it,
and it and `source` (the start address) are set to NULL when the
session ends: by a write for a logout, a revocation, `end-others`, a
password change or a new login in the same browser; for sessions that
expired, one statement clears them all whenever anyone signs in or
reads a session list. The backfill keeps no address for a session that
had already ended. The list shows no `ip` for an
ended session. Existing sessions were backfilled with method `password`
and a fresh public id.

**Reason:** the hub owner asked for the public id, the parsed names and
the end of the addresses (confirmed); the reasons below are this
entry's reading of that. An address is personal data, and a table that kept the
address of every session ever made would be an address history of each
human that nothing needs. While a session is live the address helps its
human tell sessions apart. A name from a list cannot carry a header's
text into the dashboard.

**Rejected alternatives:**
- Keeping the raw `User-Agent`: more detail, but unbounded text from
  the client, and personal data beyond what the list shows.
- Keeping the addresses of ended sessions for the 30 days the list shows
  them: the sign-in record of §2.6.5 keeps where a session started, so
  a second copy is not needed.

## Until the other sign-in methods exist, every session is in good standing and the mail link reports `not_implemented`

**Id:** a6967e81-d77f-45dd-b5ab-dbd5628d7c8a
**Type:** workaround
**Status:** superseded
**Superseded by:** 36284c53-8139-4c41-99c0-9123e9e2c4f2
**Evidence:** inferred
**Source:** docs/api.md §2.6.5, §2.6.6; the implementation of tsk-bjmkt2akq5dn, 2026-10-23
**Revisit when:** the device code (§2.6.2) or the sign-in link (§2.6.3) lands, or account records (§18.1) exist

`auth.sessions.good_standing` is true for a session made by password and
false for every other method; with only the password built, every
session is in good standing. The rules for sessions that are not
(`not_in_good_standing`, `session_too_new`, `end-others` ending only the
others that are not either, the approval chain on `DELETE`) are written
and tested on rows of the other methods already. The marking of a
`session_created` item that grants good standing to those, and the
`created` record in the list (null for now), come with account records.
`GET /admin/settings/sign-in` lists `not_implemented` in `missing`, so
`email_link_available` stays false until the hub serves the link.

**Reason:** the web's session view calls these routes now, so the list
had to come before the methods that make sessions out of good standing.
Saying `not_implemented` is the honest answer while the switch is on and
the mail settings are complete but nothing would send the link.

**Rejected alternatives:**
- Answering `email_link_available` from the setting and the mail
  settings alone, as §2.6.6 reads: it would report a method the hub
  cannot perform.

## A device code's long-poll looks at its row every quarter second, and the device cookie holds one value per human

**Id:** c84e1ec4-84b4-4f1b-a72f-ce33c7939014
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.6.2, §2.6.4, §2.6.5; the implementation of tsk-03ak6rjn2mfd, 2026-10-23
**Revisit when:** device codes get many concurrent waiters, or the hub runs more than one replica

`GET /auth/device-codes/{id}?wait` and `GET /auth/device-login?wait`
read the code's row again every 0.25 seconds until its status changes
or the wait ends. A second long-poll of the same session or pending
cookie takes the key over and the first answers with `superseded:
true`, as §8.3 does for events. The device cookie `maity_device` holds
up to four dot-separated random values, one per human who signed in on
that browser, each stored as `sha256` with its human. A new sign-in adds
a value only when none of them belongs to that human. Codes that die
with their session or with the method switched off become `denied`.

**Reason:** a code lives five minutes, has at most two waiters, and
changes state three times. Reading one row by primary key a few times a
second costs less than a wake path from the committing thread into each
waiter's loop, the way events have one, and a status written by any
thread or a second replica is seen without it. One cookie with a value
per human is what §2.6.5 asks of a shared browser. A single value would
make every second human's browser look new.

**Rejected alternatives:**
- Waking device-code waiters through the events notifier: the codes are
  no events and belong to no project.
- One cookie per human (`maity_device_<id>`): it would put the human's
  id in a cookie name that every request to the hub carries.

## A pending account is confined in one place, and registration waits for the operator's account

**Id:** 3018018e-1537-40d7-afef-661e68fdad90
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation of §2.7.5 and §16.4 (docs/api.md), 2026-10-25; review of #381, 2026-10-25

An account that waits for approval is confined in `deps._resolve`, in
the same transaction as authentication and before any route runs, the
way a runner caller is. Only the calls §2.7.5 lists pass (`PENDING_MAY`);
everything else is `account_pending`. The refusal also rolls back the
call's presence side effects.

**Rejected alternative:** a check in each route, or in `human_caller`
alone. Every route added later would need to remember it, and a route
that takes `AnyCaller` would let a pending account through. One place
that sees every human call cannot be forgotten.

Completion refuses with `closed` while no human exists. The instance
admin is still the earliest human (§16), so the first registered account
would otherwise become the instance admin, with `approval: automatic`
at once. With `approval: operator` it would wait for a decision nobody
can make.

**Reason:** the confinement follows the runner's precedent in the same
module. Refusing before the operator exists follows from how
`instance_admin_id` is defined today; it was required in review and is
not stated in the contract itself (inferred). The `account_registration`
row of a deleted account keeps the decision and a rejection's reason,
not the address or the source.

## The login page is offered registration only where someone could finish it

**Id:** 01d0f6ab-e4f6-48c8-9a28-4e89f0b43c35
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's ruling on an empty allowlist, 2026-10-29 (follow-up to #652, card tsk-46vft0764kve); docs/api.md §2.7 "What the login page learns", §16.4; the review of #657
**See:** https://github.com/oliver-zehentleitner/maity — 48c34360-b586-4e82-b21a-737b922f1734 — as of 2026-10-29
**Revisit when:** registration gains a way in that needs no list entry (an invitation is already one, §3.4), or `missing` gains a reason that also makes registration impossible

`GET /auth/methods` answers `registration: true` only when
`effective_mode` is `allowlist` or `open` and `missing` does not name
`allowlist`. So an allowlist with both lists empty answers `false`;
the instance admin sees the gap in `GET /admin/settings/registration`
as `missing: ["allowlist"]`. `POST /auth/register` is unchanged: it
answers `202` and drops the request, as for any address not on the list.

**Reason:** under an empty allowlist every visitor would get the form
and then the silence of a dropped request, a dead end for everyone.
Telling an anonymous visitor that the allowlist is empty reveals no
entry and no account.

**Rejected alternative:** `registration: true` under an empty
allowlist, as the contract first said (the dead end above). Refusing a
`PATCH` that leaves the allowlist empty: §16.4 calls it valid, and an
admin may set the mode before the entries.

## Two-factor sign-in: whether a session must enrol is worked out per call, and the second step re-keys the session in place

**Id:** ff8b8099-8384-4d68-906a-1b4d7b17bc47
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-25 (card tsk-rnchtdn1ffhe; contract `docs/api.md` §2.8)
**Revisit when:** the hub runs more than one replica (the wrong-code counts are in the process), or a role change gains a hook every path goes through

Three choices of the implementation that the contract leaves open:

- **Enrolment is a derived state.** A session stores `full`,
  `second_factor` or `enrolment`, but whether a full session must enrol
  (`required_admins` for an admin or owner, or, once the reset lands, after a reset) is
  computed on every call in the gate (`auth.second_factor.gate`, run in
  `deps._resolve` before any route). So a session the human held when
  the policy was switched on, or when they became an owner, is held at
  enrolment from its next call without anything writing to it, and is
  released the moment the reason goes away — except an enrolment session
  whose human enrolled elsewhere meanwhile, which ends rather than
  becoming full without ever giving a code. The gate refuses inside the
  authentication transaction, as the other-project check does, so a
  refused call leaves no presence behind; for the same reason the gate
  cannot write: a session it has to end is ended by `deps` in a
  transaction of its own before the 401, or the end would be rolled
  back and the session revive.
- **The second step re-keys the row.** Completing a sign-in replaces the
  session's `id_hash` and CSRF token in a conditional update (the row
  must still owe the step), instead of making a new row. The fresh
  cookie value is what the fixation rule asks for; the public id, the
  `approved_by` lineage and `created_at` stay, which the session list,
  "End this session" and the age rules of §2.6.5 read. The conditional
  update is also what makes one of two concurrent verifies win.
- **A code counts only for the factor it was checked against.** The
  check locks the factor's row first (as a confirmation, a reset and new
  recovery codes do, so they wait for one another in one order: factor,
  then recovery codes), and the step is consumed by an update that also
  names the factor's generation and sealed secret. The lock alone would
  serialize on a server database; the condition keeps a code of a factor
  replaced between read and consume from counting even where no lock is
  taken.
- **Wrong codes are counted in the process**, per second-factor session
  (five end it) and per human (ten in 15 minutes lock the checks), like
  every other limit of the hub in V1 (`ratelimit.Limiter`). A restart
  forgets the counts. With several worker processes the limits multiply,
  so the hub runs one worker per process.
- **The admin's reset of someone's factor (§2.8.3) is a decision of its own**
  (the entry below); the step-up of address changes and held approvals is
  in `notifications.md`.

**Rejected alternatives:**
- Writing the enrolment state when the policy or a role changes: every
  path that makes someone an owner or an admin, or flips the policy,
  would have to find and rewrite the human's sessions; a missed path
  would leave a session unrestricted.
- A new session row at the second step: it would lose the lineage and
  the age the standing rules read, or have to copy them.
- Counting wrong codes in the database: one replica is the V1 limit for
  every limiter; a durable count only for this one would buy little
  while the per-address and per-human limits elsewhere stay in memory.

## A reset of a second factor takes effect when the human presses the button; the factor's generation is what kills the other links

**Id:** 7d2b4c9e-3a15-4c6f-8e07-b9a1d5f06c42
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.8.3, §18.6; the implementation of #380, part 2, 2026-10-28
**Revisit when:** the instance audit log exists (a request should be written there, §2.8.3), or the notification mail of `second_factor_changed` is derived and the effect's own mail is checked against it

`POST /admin/users/{id}/second-factor/reset` (`auth/second_factor_reset.py`) writes one row of
`second_factor_reset` and mails the human's verified address a link; nothing about the human
changes. The row's id is the hash of the link's nonce, so the table holds nothing that opens a
link. The page `/mail/second-factor-reset/{token}` (`routes/mail_links.py`, no cookie, like the other
link pages) shows the account, the admin and the reason as quoted text; its `POST` is the effect:
under the factor's row it claims the link with a conditional update of `used_at`, checks that the
link's generation is still the factor's, and then removes the enrolment and the recovery codes
with `reset_required`, moves the generation, ends every session of the human
(`second_factor_reset`) and writes `second_factor_changed {change: reset, by: <admin handle>}`.
The operator's `maity-hub second-factor reset --handle` runs the same effect at once with `by:
operator`. A link is dead when it was used, expired, or the generation moved: a recovery code
that was used, a new enrolment, turning the factor off and another reset all move it, so no list
of links has to be voided. The request is limited to three an hour per human (in process, like
the other limiters) and needs the admin's own step-up; the admin's own account is refused
(`own_account`), a human without a verified address `address_unverified`, an instance
without mail `mail_not_configured`.

**Reason:** the mail proves the mailbox, not the person, so the admin alone must never strip a
factor: the human's button is the second party. Tying the link to the generation reuses what
every change of the factor already does, instead of a second bookkeeping that could miss a path.
Storing only the hash of the nonce keeps a leaked table from holding a link that works. The
effect and the operator's command share one function so that the record, the session end and
`reset_required` cannot drift apart.

**Rejected alternatives:**
- The reset taking effect at the request: the contract forbids it, and a stolen admin session
  would then remove every factor it names.
- Marking the other links of the human as used when one takes effect: the generation already does
  it, in the same transaction, for every way the factor can change.
- Resetting a human who has no factor: nothing would change and a mail would go out for nothing;
  it is a conflict.

## A forgotten password is reset by mail, also where the mail is the second factor

**Id:** 2caa97c3-3a24-401b-a29f-02579a503559
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision on req-s113f1gsd892 (seq 109195, 109226, confirmed in seq 109283, 2026-11-11), docs/api.md §2.10, tsk-pk755085ctff
**Revisit when:** an account is taken over through its mailbox; or passkeys (§2.8) give humans without TOTP another factor to require at a reset

A reset link to the verified address sets a new password (§2.10). With TOTP enrolled the reset
also needs a TOTP or recovery code. Without TOTP the mailbox is enough, and that includes
`second_factor: email`, where the next sign-in's mail factor is the same mailbox again. For those
humans the hub says so and pushes toward an authenticator app: a dashboard banner, a sentence in
the reset mail and one on the reset page. A per-human switch (`email.password_reset`) and an
instance switch (`password_reset`), both on by default, turn it off.

**Reason:** a team instance needs a way back in without an admin for every forgotten password. Under
mail as the second factor the sign-in link is already off (§2.8.8), so without the reset such a
human had no self-service way at all. The maintainer chose the mailbox as enough and a strong
nudge toward TOTP over a gate.

**Rejected alternatives:**
- Under mail as the second factor, no self-service: an instance admin sends the reset mail after
  checking with the person by another channel (as the second-factor reset, §2.8.3). An admin for
  every forgotten password.
- A 24-hour hold, announced in every live session with "Cancel": a human who forgot the password
  usually has no live session, so it mostly delays the honest one.
- No reset at all under mail as the second factor, only the operator: too hard for a team
  instance.
- One switch for the sign-in link and the reset together: the reset is the stronger way in, and
  a human may want the link off and the reset on.
- Reset mails from the sign-in budget (`sign_in_max_per_hour`): the mail factor's mails came from
  it too at the time, so anonymous reset requests could have stopped them for an hour, and with
  them the sign-in of every human without TOTP. Reset mails got `password_reset_max_per_hour`
  instead (review of the contract PR). The mail factor's mails have since a budget of their own
  (mail.md 443bdca8-64b0-4a07-9ea5-daf368945d35).
- Wrong TOTP codes at a reset counted only in the per-human limit: whoever holds the mailbox could
  keep guessing with fresh links unreported. Nor per link: four wrong codes on each of several
  links never reach a fifth on any one. The fifth wrong code at resets of one human in 24 hours,
  across links, voids every open reset link and writes `second_factor_failed`, as the sign-in
  step does (reviews of the contract PR). A code under a dead token is neither compared nor
  counted, so a former reader of an old mailbox cannot void the human's new links, and every
  further wrong code in the window alarms again rather than restarting the count. Nor are coded
  resets refused for the rest of the day after the fifth: whoever reads the mailbox could then
  lock the honest human out of the reset for 24 hours with five wrong codes, while voiding and
  alarming keeps a right code working (review of the contract PR).
- Under the instance's `second_factor: off`, a reset that follows the sign-in and asks for no
  TOTP code: the mailbox alone would then set the password of a human who enrolled an
  authenticator app. `off` turns the sign-in step off, not the enrolment the human made, and a
  password outlives a link session. An enrolled human who lost the app gets out through the
  admin's second-factor reset or the operator, since their own removal is refused under `off`
  (review of the contract PR).

## The reset's request limits are buckets of their own, and an empty code is no guess

**Id:** 0e98bef7-6601-4f00-b10c-6c1a4c19222e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.6.4 ("as `POST /auth/email-link`"), §2.10; tsk-tadt2vw7589n; `hub/src/maity_hub/auth/password_resets.py` `RequestLimits`, `hub/src/maity_hub/routes/password_reset.py` `_code_right`
**See:** auth.md#a-forgotten-password-is-reset-by-mail-also-where-the-mail-is-the-second-factor — 2caa97c3-3a24-401b-a29f-02579a503559 — as of 2026-11-12

`POST /auth/password-reset` has the numbers of the sign-in link's request (10 per hour per
source address, 3 per 15 minutes and 10 per day per address and source), counted in limiters
of its own. At `complete`, an enrolled human's call without a TOTP or recovery code is refused
like a wrong code, but neither compared nor counted.

**Reason:** the reset has its own mail budget so that anonymous reset requests stop nothing but
reset mails (2caa97c3); one set of request buckets shared with the sign-in link would undo that
one step earlier, since reset requests from an address would then refuse its sign-in links. A
call without a code is no guess at the factor: counting it would let a client that has not yet
asked for the code, or a mailbox reader who never tries one, spend the human's five wrong codes
of the day and raise the alarm for nothing.

**Rejected alternatives:**
- The sign-in link's own limiters, shared: one kind of request would refuse the other.
- An empty code counted as a wrong one: alarms that say nothing about the factor.

## A human's cookie call renews the leases of the memberships that hold an open claim, and reads no others

**Id:** 659d15cb-6c9b-4e06-8fec-164368951df4
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.5; tsk-dfatkddmt565; `hub/tests/test_human_lease.py` and the cost found while measuring `GET /me/conversations` (tsk-45vs1hdzswjs)
**Revisit when:** a human's lease is to be renewed for something other than a claimed card, or a hold (`availability.hold_cap`) is to cover a membership with no claim
**See:** availability.md#a-limit-only-ever-lengthens-a-lease — 98ea3f6d-dbc2-4163-92e2-e2717c794b9b — as of 2026-10-29
**See:** auth.md#a-calls-side-effects-commit-before-the-endpoint-runs-in-their-own-transaction — d9800cc1-6d12-481a-a039-f389d758b11b — as of 2026-10-29

`auth.caller._cookie` renewed, on every request of a human with a session, the leases of all the
human's active memberships: per membership three reads in `availability.hold_cap` (the
membership, the human, the project) and an `UPDATE` of the claimed cards, so four statements
for each project the human is in, whether or not a card was held. A human holds a claim rarely.
Measured with 1 and with 7 projects and no claim: 11 and 35 statements for the sign-in alone;
now 11 and 11. The membership query got an `EXISTS` on open cards whose `claim_holder` is the
membership, and the loop runs over those memberships only, with the same `renewed_lease`, hold
and 24-hour cap as before, so a claim that exists is renewed exactly as it was.
The `EXISTS` and the `UPDATE` must keep the same predicate (the holder and an open status): if
one gains a condition, such as an instance, the other needs it too, or a claim is skipped or a
membership is read for nothing.

**Reason:** the cost was linear in the human's projects on every dashboard poll and bought
nothing, because a renewal with no card to update changes no row. Narrowing the set where it is
chosen keeps §6.5 untouched; nothing the contract says depends on the renewal of a membership
without a claim.

**Rejected alternatives:**
- Renewing at most once a minute per session: it would shorten the visible renewal of a held
  claim and change what §6.5 says an ordinary call does.
- One `UPDATE` for all memberships: the lease length and the hold are per membership
  (`hold_cap` reads the human's and the project's limit and absence), so the reads would stay.
- Caching the memberships of a session: the answer is a function of rows another request can
  change (a claim taken, a membership ended), and a stale set would skip a renewal.

## The mail factor is a second-factor session like TOTP's, with its link and code bound to that session's row

**Id:** 3c5c1c16-9ed6-4c48-8b08-6346159398a5
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §2.8.8 (#925, #930); the card tsk-qawqnetfhn6m and the maintainer's five rules of 2026-10-31 (every new session, TOTP before mail, no sign-in link as first factor, step-up by mail, no silent fallback); the implementation of `auth/mail_factor.py`
**See:** auth.md#two-factor-sign-in-whether-a-session-must-enrol-is-worked-out-per-call-and-the-second-step-re-keys-the-session-in-place — ff8b8099-8384-4d68-906a-1b4d7b17bc47 — as of 2026-10-31
**Revisit when:** a second mailed factor (a passkey recovery by mail, say) needs the same storage, or the mail must be sent from a worker instead of the sign-in's transaction, or code rollbacks without a database downgrade become a supported path, since the limit named below then matters

Under `second_factor: email` the hub does not add a new kind of session: a human without TOTP gets the same `second_factor` session an enrolled human gets, with `via: email` read from the account (`second_factor.via`: TOTP before mail), and a life of 15 minutes instead of 5. The mail goes out in the transaction that makes the session (`second_factor.begin`), through the outbox, so it is sent only if the sign-in commits. The token and the code are stored as HMAC-SHA-256 under `MAITY_MAIL_SIGNING_KEY` on that session's own row (`mail_token_mac`, `mail_code_mac`), not in a table of their own: they are valid only while the session lives, single use by one conditional update that clears both, and a new mail overwrites them, so the earlier link and code die with no further step. `mail_sent` counts the mails of the session (three), taken in the update itself (`mail_sent < 3` in its `WHERE`), so two sends at once cannot both take the third; the human's ten an hour are a limiter. A human who never had a verified address enrols (`must_enrol`); one whose address was verified and is lost (`address_ever_verified`) stops at the second step, where a send answers `409 address_unverified` and an account record `second_factor_failed` `email_unavailable` is written after the commit. Switching the policy away from `email` ends an open mail session at its next call, as switching to `off` does.

**Reason:** a mail factor that lived beside the session would need its own expiry, its own single-use rule and its own cleanup, and every one of them is already the session's. Keeping the secret material on the session row means nothing outlives the sign-in it was for.

**Rejected alternatives:**
- A table of mail challenges: a second life to keep in step with the session's, and a place a code could outlive it.
- Sending the mail after the response, as the sign-in link does: that mail answers an anonymous request and must not reveal whether an account exists; this one goes to a human who already proved the first factor, so it belongs in the transaction.
- The sign-in link's own code and token tables: the same mailbox twice would be one factor, which is why §2.8.8 switches the link off under `email` (not yet built here, see below).

The mail gives no standing of its own (§2.8.2): `sessions.good_standing` counts TOTP and a recovery code as the second factor that confers it, not `email`, which proved the mailbox only. Under `email` a reset does not send a human with a verified address to enrolment (`must_enrol` is false for them whatever the reset flag says): the reset went through that mailbox, and an enrolment on the password alone would let its holder install their own app; the operator's reset sends only an account without a verified address there. An enrolment session that the policy now asks a second factor of ends instead of becoming full (`state` asks `asks`, not only `enrolled`). A mailed code lives 15 minutes from `mail_sent_at`, in a full session that steps up as in a second-factor one, and the wrong codes of a session are counted over the longest session life, 15 minutes.

The session's three mails count for a second-factor session only; a full session that steps up is held by the hour's ten alone. The hour's ten are counted after the update that stores the mail, so the loser of a race for the third mail spends none of them; two sends at once may pass the check together and go one over, which the session's three still bound.

**Turning it on:** the code that confirms `email` lies on the admin's session row like a step-up's, under a MAC domain of its own, so neither code does the other's work; a nonce in the instance setting `sign_in.second_factor_pending` is part of the MAC, so a newer `PATCH` by any admin voids every open confirmation. A confirmation table was rejected: it would need a migration for what the session's row and one setting already hold.

**No way to lock yourself out:** the confirmation checks the mail settings and the admin's verified address again, since both can change in its 15 minutes. Under `email` removing the verified address is refused without TOTP, also when a held removal is approved, and turning TOTP off is refused without a verified address: either step alone looks harmless, and together they leave the human at a second step nothing can complete.

**Downgrade:** the `downgrade()` of `20261031191500_mail_factor` refuses while `sign_in.second_factor` is stored as `email`, so the operator switches first and rule 5's silent drop cannot come from a database downgrade. **Known limit:** a rollback of the code alone, with the database left as it is, cannot be refused, since old builds cannot be changed: a build below #943 reads the value as unknown and falls back to the environment's policy, and a build from #943 up to this change keeps `email` with the sign-in link on, which breaks rule 3. Switch away from `email` before such a rollback.

## A request run again after a deadlock is still the first user of its nonce

**Id:** 05c462cb-0a99-41e7-98d3-c226c085a697
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-q18vgx41yr5f, from a note of the #92 review; checked on 2026-11-01 by injecting a transient failure after the nonce is spent
**Revisit when:** the process's nonce window goes away, or SQLite and MariaDB keep their nonces in the database as PostgreSQL does

`NonceWindow` remembers which request spent a nonce (`RequestFacts.request`, one object per request),
and the same request counts as the first again. On PostgreSQL nothing changes: the nonce is a row in
the transaction, and a retry's rollback takes it back.

**Reason:** `retrying` runs the whole authentication again, and the nonce is spent before it ends. The
process's window is not part of the transaction, so on SQLite and MariaDB a deadlock in the
authentication's side effects answered `401 nonce_reused` to a request that had done nothing wrong,
which defeated the retry on signed requests. Only the object is compared and only the object is kept, so
the window holds nothing of the request.

**Rejected alternatives:**
- Giving the nonce back when the attempt fails: between the failure and the repeat a replay of the same
  request would count as the first, and every path out of the transaction would have to do it.
- Spending the nonce after the commit: two copies of a request could both authenticate before either
  spends it.
- Moving the nonces into the database on every engine: a table and a write per signed request on the
  engines that run one replica, for what one comparison solves.


## A refused request keeps its nonce spent: the nonce is claimed again after the rollback

**Id:** fbc8c3e0-d945-4237-89dc-0a4cc8e1282d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-thjx5bdqnq9f; review of pull request #2074; checked on 2026-11-20 on SQLite and PostgreSQL with `tests/test_refused_nonce.py`
**See:** auth.md#a-request-run-again-after-a-deadlock-is-still-the-first-user-of-its-nonce — 05c462cb-0a99-41e7-98d3-c226c085a697 — as of 2026-11-20
**Revisit when:** the nonce claim moves out of the authentication transaction, or the process's nonce window goes away; or the hub runs behind another HTTP server: the canonical string relies on no line feed appearing in a header value or in the raw path, which the current server refuses

A signed request spends its nonce inside the authentication transaction, and several refusals
come after that in the same transaction: an isolated agent, a read past the limit, another
project, a bridge's `Maity-For` refusal, a runner outside `/runner/*`. Their rollback undid the
spend on PostgreSQL, where the nonce is a row; in the process's window (SQLite, MariaDB) it
stayed spent. Now `RequestFacts.nonces_spent` keeps what the request spent in the database
across its runs, and `deps.authenticated` claims those nonces again in a committed transaction
of their own whenever the authentication ends in an exception, before the refusal is answered
(`caller.keep_nonces_spent`). A nonce the process's window holds is not recorded, so a refusal
on SQLite or MariaDB opens no such transaction. If the claim again still fails after its
retries, a warning without nonce or credential is logged and the original refusal is answered
all the same, never a 500; that nonce then stays unspent on PostgreSQL, as it was before. That
is the accepted limit, set in the pull request's review: the refusal never turns into a 500.

**Reason:** a refused request sent again unchanged inside the timestamp window was accepted on
PostgreSQL once the refusal's condition had ended, while SQLite and MariaDB answered
`nonce_reused`: the engines disagreed, and a refusal is no reason to hand a nonce back (05c462cb
already rejects giving one back). Claiming again on the error path changes nothing on the
accepted path, the one every signed request takes: no extra commit, no second connection. It
lives in the one function every authentication runs through, beside the two other writes that
commit on their own after a refusal (a due runner revocation, an ended second-factor session),
and it leaves 05c462cb intact: a deadlock's retry still rolls the claim back and is the first
user again. A copy of the request that arrives while the original is still authenticating, or
between its rollback and the new claim, can claim the nonce first; it meets the same state, and
so the same refusal, unless the refusal's condition ends within that time.

**Rejected alternative:** claiming the nonce in its own committed transaction before the rest
of the authentication. It closes that window too, but costs every signed request one more
transaction; claiming it from inside the authentication transaction would hold two pooled
connections per request (a pool exhausted by requests each waiting for their second), and
claiming it before the transaction would mean verifying the signature in a transaction of its
own first. A committed claim would also make a deadlock's retry find its own nonce spent on
PostgreSQL, which needs the request identity 05c462cb gives only the process's window.

**Updated 2026-12-07 (tsk-epffstkdjc91, the lead's go):** the canonical string's reliance on the
server now includes the raw path itself: a server that passes no ASGI `raw_path`, or an empty one,
has every request that passes the query's credential check refused with `500 internal` naming the
cause (`caller.raw_path_of`, checked in the middleware right after that check and before the
decoded path is read, and again in `RequestFacts.from_scope`), never served from the decoded path, where
`%2F` would be a slash and `/api/v1/m%65` would be `/me` for the signature and the isolation gate.
uvicorn always passes it, so nothing changed there; the two decoded fallbacks of the pre-check and
`deps.facts_of` are gone with the one builder. A request without a raw path gets no
`Maity-Web-Version` (docs/api.md §1.1), whichever answer it gets, the query check's `400` or that
`500`: with no path as sent there is none to tell it by, and the decoded path is not read for it.
With a raw path, the query's refusal chooses the header on it, decoded as uvicorn decodes `path`
(`middleware._header_path`), for that header only.


## "End my other sessions" reads its candidates once, holds their rows, and ends them by their public id

**Id:** 78dddeda-1d28-4349-b73a-333c5a29ab89
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-3bbsg1esb6nv and the review of its pull request, 2026-12-06; `docs/api.md` §2.6.5, §2.8.2, §2.8.5
**Revisit when:** something other than `sessions.complete_sign_in` rewrites a session's `id_hash`, completion takes a lock of the human's, or a second step's own life becomes part of `live_session_clause`

`POST /auth/sessions/end-others` (`end_other_sessions` in `routes/auth.py`) ends the caller's other
sessions, the ones that still owe the second factor or the enrolment included: they are in no session
list, and whoever holds one holds a first factor of the account. It reads the others in one statement,
finished or not, live by `live_session_clause`, with a row lock (`FOR UPDATE`, ordered by `public_id`),
decides `sessions.refusal` on the held rows, and ends them by `public_id`.

**Reason:** a second step that completes (`sessions.complete_sign_in`) gives the session a new
`id_hash`, the table's key, and holds nothing but its own row's lock while it does. Two reads under
READ COMMITTED (the session list, then the unfinished sign-ins) leave a session that completes between
them in neither, and an end by the hash that was read matches nothing once the hash has changed, so an
eligible session stayed live. The row lock is the one thing this call and a completion share: a
completion that committed first is ended as the session it became, a later one waits and finds the
session ended. `public_id` never changes. Only live rows are read, so a sign-in that already expired
keeps `expired` as its end.

The other completion, a parked enrolment that completes in place once the policy no longer asks
(`sessions.complete_in_place`, run by the gate on the row authentication read), is conditional on
`ended_at IS NULL` as `complete_sign_in` is: without it a session ended in between became a recorded
sign-in and its call was served. A call that finds its session ended there is refused
`unauthenticated`, as authentication refuses an ended session.

The lock itself is shown only by a two-writer test that runs on PostgreSQL and MariaDB (SQLite ignores
`FOR UPDATE`); the end by `public_id` and the expired rows are tested on every database. Chosen while
building, not confirmed by a maintainer.

**Rejected alternatives:**
- One `UPDATE` that restates who may end which session in SQL: a second copy of `sessions.refusal`,
  and the end's other effects (waits, device codes, records) need the rows anyway.
- The human's row or the account lock as the serialiser: a completion takes neither before it writes
  its session, so it would have to change, and it would add an order of human before session.
- Ending by the hash under the row lock: right on a server database, but it keeps the stale-key
  pattern and cannot be shown on SQLite.

**Known and left:** a session that signs in after the read is no candidate and stays; a second-step
session past its step life (5 or 15 minutes) but inside its session life is still live by the shared
condition and is ended as `end_others`.

## A sign-in's confirmation is stored on its session, carried over from the read marks once

**Id:** f5611a2e-9219-4e5e-a816-5700da32a47c
**Type:** decision
**Status:** active
**Evidence:** confirmed

"This was me" (`POST /auth/sessions/{id}/confirm`, §2.6.5) writes `confirmed_at` and
`confirmed_by` on the confirmed session's `human_session` row. `sessions.good_standing` reads
the row alone: password or registration, a TOTP or recovery-code second factor, or
`confirmed_at`. Since tsk-0baaez2895sb a new sign-in is no bell item at all (§2.6.5, root
`context/notifications.md` feb34f93): the confirm marks nothing read, and no read mark of a
`session_created` record is written any more. The migration
`20261103100000_session_confirmed` carries over every `session_created` record that a session
marked read (`read_by` set) as a confirmation at that read's time by that session. Before, only
an allowed session could mark one, so each such mark was a confirmation. A record read without
`read_by` confirms nothing. The carry-over is one `UPDATE … FROM account_record`, joined on the
record's `session_id`, because the column change holds an exclusive lock on `human_session`
until the migration commits.

The confirm checks run in one transaction. A target not yet in good standing is confirmed by a
conditional `UPDATE` on `ended_at IS NULL`; then every target, in good standing or not, is read
again with a row lock (`SELECT … FOR UPDATE`), and if it ended meanwhile the call is
`not_found` with nothing confirmed. A concurrent `DELETE` therefore either waits and
ends a confirmed session, or leaves the confirm `not_found`. A target already in good standing
keeps its standing as it is; only its liveness is held.

Who may mark a security item read is `listing.refusal`. Only `email_address_changed` is
guarded; every other security kind may be marked from any session (§18.3). `not_earlier` is
checked before `not_in_good_standing`, in the confirm's order, and each skipped item is answered
in `skipped`.

The bell leaves new sign-ins out where it reads its records: `records.SECURITY` no longer holds
`session_created`, so the list, the counts and the pinned block never read one, and records
written before the change, read or not, drop out the same way without a migration. The mailer
alone asks for them (`items.derive(sign_ins=True)`), for the sign-in mail of the `security`
mode, which stays. `sessions_rev` (§18.2) is `acr-<n>` of the newest live `session_created` or
`session_ended` record (`records.sessions_rev`), the number the session list already gives as
`created.record`; a held long-poll also answers when it moves, though it lists no item; a
session record already past `after` when the request comes answers at once, as an item past
`after` does, so a sign-in between two answers is not seen only after the full wait. A confirm
writes no record and so moves nothing: another tab's banner of that sign-in goes at its next
read of the sessions, not at once.

The pinned block (`items.pinned`) reads the unread security records alone, newest first, up to
50. Security items come only from account records, so it reads no project's events. The 50 are
taken in SQL, so the records that give no item (a forge access that went, §18.1) are left out
in SQL too (`items.records_without_item`): counted against the limit, 50 newer ones would hide
an older alert that `counts.security` still counts. A session
moved into enrolment (§2.8.5) keeps `GET /me/notifications`, `POST /me/notifications/read` and
the confirm only while its sign-in was complete and it is in good standing; a fresh enrolment
sign-in keeps none of them.

**Reason:** with the confirmation derived from the record's read flag, any change to how items
are read changed who is in good standing, and an expired record silently took the standing
away. A column on the session makes standing one row's fact, readable where the session is read,
and lets the bell mark alerts read without touching it.

**Rejected alternatives:**
- Keeping the derivation from `account_record.read_at` and adding a separate "read only" flag:
  two flags on the record for one decision, and the standing still depends on a record that
  expires after 90 days.
- Carrying the old read marks over as `confirmed_at: null` with good standing kept another way:
  the session list could not say when or by whom such a session was confirmed, although the
  record holds both.
- Carrying the read marks over one `UPDATE` per record: every sign-in waits on the exclusive
  lock for N round trips (measured on PostgreSQL: 50 000 marks, 9.9 s).
- Holding only the target that still needs confirming: a target in good standing then had no
  liveness check, and a concurrent `DELETE` and the confirm both answered 200 with the alert
  marked read on an ended session (shown on PostgreSQL in review).
- Refusing to mark the alert of a session whose row is gone (the old behaviour): such an alert
  could then never be cleared until its record expired, the very thing the bell change set out to
  end. Moot since card tsk-0baaez2895sb: a sign-in is no bell item, so there is no such
  alert to mark.

## A password attempt takes its place in the count before the compare; the known sources' fingerprints are keyed from the lock's first-use pepper

**Id:** d12ec062-8d9e-4357-916a-a2f1a1bc3bd1
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §2.1 and §2.8.6 (count before compare, keyed fingerprint), root `context/sign-in.md` 01029c7f; the review of the contract PR, which pointed at the lock entry below for the pepper
**See:** notifications.md — 25f27b8d-6405-400f-b2f0-c561a4dce360 — as of 2026-11-05

Every bucket of wrong passwords (`auth/password_limits.py`) records the attempt first, the
compare runs, and a right answer gives its place back. The password change, the
re-authentication, the address change and the second-factor check do it through
`ratelimit.Attempt` (`place`, then `release`); the login's two buckets, per account and per
account and source, use `place` and `release` directly in `LoginAttempt`, because a refusal there
depends on the source. `LoginAttempt` places in both login buckets and refuses with `email_link` or `password_paused` when the account's bucket is full and the
source is not a known one or has spent its own five. An address of no account counts in a bucket
keyed by its fingerprint, never the address or a plain hash; since tsk-2y0qbc1zm7r1 that is the
key every limit keyed by an address takes (7d3f0a52).

`known_source` holds an HMAC-SHA-256 of the source address per human. Its key is derived by HKDF
(purpose `sign_in.known_source`) from `MAITY_SECRET_KEY`, or without one from the per-address
lock's pepper `address.lock_pepper`, which `addresses.prepare` makes at first use; the login
runs `prepare` before its transaction. Until the pepper exists, no source is remembered or known.
`sessions._signed_in` remembers the source, so every completed sign-in counts, whatever its
method.

**Reason:** checked first and counted after a wrong compare, as before, parallel attempts all
pass the check and the limit is a suggestion: five in the window must mean five. The pepper is
the lock's because a row a migration makes is gone after the table is emptied and nothing makes
it again (the lock entry's reason), and the first-use pepper already exists on every hub that
has locked an address; a derived key per purpose keeps the two uses apart. One class for every
kind of attempt does not fit the login, which places in two buckets and refuses on their
combination.

**Rejected alternatives:**
- A pepper of its own made by the migration of `known_source`: written first, it failed the
  lock entry's reason; the contract review caught it before the hub PR.
- A pepper of its own made at first use: a second `prepare` before the transaction of every way
  of signing in, for a value one HKDF step gives from the existing pepper.
- A plain SHA-256 of an unknown address as its bucket key: guessable, as the lock entry says of
  lock rows.

## A known source's fingerprint is deleted by a sweep at 30 days, not only when someone signs in

**Id:** 4c40c003-542f-4884-8975-08fa04925ec0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §2.1 ("A fingerprint goes 30 days after its last sign-in and with the account"), the review of the hub PR of the sign-in hardening
**See:** auth.md — d12ec062-8d9e-4357-916a-a2f1a1bc3bd1 — as of 2026-11-06

A row of `known_source` is deleted 30 days after its last sign-in by `known_sources.Worker`,
which runs `forget_old` every hour on its own (one pod per pass, `worker_runs`), and
`known_sources.remember` still deletes the old rows when a sign-in completes. `known_sources.known`
already ignores a row past 30 days, but ignoring is not deleting.

**Reason:** the contract promises the fingerprint goes after 30 days. A delete that runs only
inside a sign-in leaves a source's pseudonym in the table for as long as nobody signs in, which
on a quiet hub, such as one person's, is for ever; the check in `known` hides the row, it does not
remove it.

**Rejected alternatives:**
- Deleting only inside `remember`, the first form of the PR: the retention above.
- Relying on `known` to ignore old rows: the same retention, and a copy of the database shows the
  pseudonyms.


## The session sweep `forget_expired_addresses` gets no index until prod numbers show its cost

**Id:** 87cd9a5c-af3b-4a06-a007-6898feadc9f0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the measurement on tsk-6srccd2r1h62 (step 1, local PostgreSQL), the lead's decision on its PR 4
**See:** events.md — 483be046-dbf5-4c2f-a9d4-cc18dfb09469 — as of 2026-11-09
**Revisit when:** the `maity_hub.timing` line of a prod password login or session list shows a `db_ms` worth a look; the line is the request's total over all its statements, so the sweep's share needs a statement-level measurement on prod data (EXPLAIN ANALYZE of the sweep) before an index is built

`auth/sessions.forget_expired_addresses` is one UPDATE over the sessions of every human on the
instance: `ended_at IS NULL`, past `expires_at` or idle past `SESSION_IDLE`, with an address or a
source still set. It runs on every password login (`POST /auth/login`, `routes/auth.py`) and
every session list (`sessions.listing`); the device-code and mail sign-ins do not call it. It has no `human_id` filter, so no index on the human serves it. Run
through EXPLAIN with `enable_seqscan=off` on local PostgreSQL, it was the one statement of the four
measured routes with no index path: a scan that grows with all sessions on the instance. No index
was added.

**Reason:** the one index that would serve the sweep's filter without also covering the ended
sessions is partial, and a partial index is not portable to MariaDB: the hub has none (no
`postgresql_where` in `tables.py` or the migrations). A PostgreSQL-only index would split the
schema by dialect and leave MariaDB and SQLite on the scan. A plain index over `ended_at` and the
two times is portable, but locally the whole session list spends about 2 ms in the database over
its 17 statements, the sweep included, and only prod has the session counts that could make the
sweep matter. So it is built when prod numbers show the cost, not
before.

**Rejected alternatives:**
- A partial index on open sessions (PostgreSQL): the dialect split above.
- A plain index now, without numbers: a migration and a write cost on every session row, for a
  cost not shown.

## Presence and a session's address are written at most once a minute, not on every call

**Id:** dea949c1-d5ec-4781-b618-884abfd151d0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decisions on req-79cbqd7dcpps (seq 109161, 2026-11-11) and on req-xkwfa78akg93 (2026-11-11, "never early"), docs/api.md §2.4, §2.6.5 and §5.3, `seen.SEEN_EVERY`, `seen.latest_call`
**Revisit when:** presence (§5.3) reads against a window shorter than 120 s, a reader needs a `last_seen_at` or session `ip` fresher than a minute, or a new reader turns `last_seen_at` into a state without `seen.latest_call`

Every authenticated call used to write `last_seen_at` on the session and on the member or human,
and a human session's `ip`: two or three UPDATEs, with their row locks, on every request. The hub
now writes them only when the stored `last_seen_at` is at least `SEEN_EVERY` (60 s) old; the
condition sits in the UPDATE's WHERE, so two calls racing in the same minute write once. An agent's
claim leases still renew on every call, since a lease is not presence. A human cookie call that
wrote nothing still checks that the session is open and alive, so a session ended within the
minute is refused. A completed sign-in writes the human's `last_seen_at` as a call does.

The latest call then lies anywhere from the stored time to a minute after it, so no reading of the
stored time is exact. Every reader that turns it into a state reads it from `seen.latest_call`, a
minute after it: membership presence (`member_views`), the landing's people online, a session's idle
end (`session_alive`, the cookie update, the address sweep) and the digest's stalled holder.
`online`, `away`, the stalled holder's threshold and the idle end come up to a minute late after
the last call, never early (§2.4, §5.3). The jour fixe's minutes online and its instance choice
read an instance's latest call from its credential's `last_used_at` instead, which every call
writes, as the instances' presence always has.

**Reason:** the writes were most of the per-request database work on the auth path. With them
gone, a reader must err one way: a caller shown away, expired or stalled while it still calls, or
a state that holds up to a minute longer after the last call. The maintainer chose the second, so
that a member that calls is never shown away.

**Rejected alternatives:**
- Writing on every call: the per-request UPDATEs and row locks above.
- Reading the stored time as the latest call: a member that called 62 s ago showed `away` (a
  write at T, a call at T + 59 that wrote nothing, a read at T + 121), and a session in use could
  expire up to a minute early.
- Other options of the first request: unknown.

**Updated 2026-12-04 (tsk-gccb30n012ea):** an agent credential's `last_used_at` is no longer
written by every call but at most once a minute too, and its readers count from
`seen.latest_call` as the others do ("An agent's call sends its side-effect writes only when a
row it has read says one is due", below). The decision and its reason hold unchanged; only the
last sentence of the second paragraph above describes the state before.

## The daily cap of wrong second-factor codes is a row per human and UTC day, refuses before the compare, and its alert mail carries the one link that lifts it

**Id:** bdb3d207-90bb-4f5c-999c-110a8a9f10fb
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-8mgb85ne0nrq, 2026-11-13 (a daily cap per human, a setting with default 50, refused until the next day or a mail confirmation); review of #1756 by a reviewer, 2026-11-13 (the link outlived a password change; a lowered cap refused without an alert); `auth/second_factor.py` `refuse_over_day`, `_count_day`, `unlock`; `auth/password_resets.py` `password_changed`; docs/api.md §2.8.6, §18.6
**Revisit when:** the 15-minute window or the per-session limit changes, a human asks for the cap per instance in the admin settings rather than the environment, or the hub keeps a sliding day for another limit
**See:** auth.md#two-factor-sign-in-whether-a-session-must-enrol-is-worked-out-per-call-and-the-second-step-re-keys-the-session-in-place — ff8b8099-8384-4d68-906a-1b4d7b17bc47 — as of 2026-11-13

Every wrong TOTP or recovery code of an enrolled human (`second_factor.check`: the sign-in step,
a step-up, a password reset) adds one to `second_factor_day(human_id, day)`, the UTC date, under
the factor's row lock the check already holds. At `MAITY_SECOND_FACTOR_WRONG_PER_DAY` (default
50) the check refuses with `rate_limited` (`reason: daily_limit`) before it compares anything, so
a right code is refused too, until the UTC day ends. The first wrong code at or over the cap
writes `second_factor_failed` with `method: daily_limit`, the day, `unlocks` and the human's
`password_generation`, and sets the row's `alerted`; the refusal needs `alerted` as well as the
count. The mailer's at-once mail of that record carries `/mail/second-factor-unlock/{token}`, a
signed token of the human, the day, `unlocks` and the password generation. Its `POST` resets the
day's count to zero, clears `alerted` and moves `unlocks` in one conditional update, so the link
works once and dies with the day. A password change moves the generation, which kills the link,
and clears `alerted`, so the next wrong code mails a link of the new password. The mail factor's
codes and an enrolment's confirm do not count: neither is a guess at an enrolled secret. Rows are
locked in one order: the factor, the human, then the day. `_count_day` locks the human before it
touches the day row, because the alert's record locks the human and a password change updates
the human before it clears `alerted`; the other order lets the two wait on each other. A reset by
mail locks the factor before the human (`routes/password_reset._live`), since its code is
checked after the token: the human's lock first would cross a wrong code counted elsewhere.

**Reason:** the 15-minute window alone lets 960 guesses through a day. A count in the database,
unlike the in-process limiters, survives a restart, which a limit over a whole day must; and
lifting it needs one human's count reset, which a row gives directly. Comparing a code after the
cap would answer whether it was right, so the refusal comes first. The calendar day follows the
card ("until the next day") and `email_sign_in_day`, and gives one `Retry-After`. Putting the
link into the alert's own mail sends one mail, not two, and the `unlocks` counter makes it
single-use without a table of nonces. Refusing only once the alert is written keeps the promise
that the refused human holds a way back: a count over a cap the operator lowered during the day,
or one whose link a password change voided, would otherwise refuse with no mail at all; the cost
is one more compared code in those two cases. The link carries the password generation as the
reset links do (§2.10): a link mailed under a password someone else may have known should not
outlive the human's change of it.

**Rejected alternatives:**
- A `Limiter` with a 24-hour window: shared across replicas only on PostgreSQL, forgotten on a
  restart on SQLite and MariaDB, and no way to lift one human's count but clearing its bucket.
- A sliding 24 hours: the count of a refused human would never fall to a clear moment for the
  `Retry-After` and the mail's "until the end of the day".
- Comparing the code at the cap and only refusing a wrong one: an oracle for the guesser.
- A separate unlock mail beside the alert: two mails for one event, and the alert's mail would
  still say nothing about the way back.
- A stored nonce per link (as the admin's reset keeps): one more table where a counter on the
  day's row already decides "once".
- Alerting only on the code that hits the cap exactly (`==`): a lowered cap is passed without
  ever being hit, and the human is refused with neither notice nor link.
- Leaving the reset by mail to lock the human first and the factor at its code check (review A308
  of #1756): a wrong code elsewhere holds the factor and waits for the human, so the two cross.
- Clearing `alerted` before the password change updates the human: `POST /auth/password` has
  already written the new password, and with it locked the human, by then; the count moves
  instead (review A215 of #1756, a deadlock reproduced on PostgreSQL).
- Leaving the link alive across a password change: it is single-use and dies with the day, but
  every other mailed link of the human dies with the old password, and this one should not be
  the exception.

`password_changed` is a record type of its own rather than `password_reset` with a method: the
text differs (every other session ends, not every one), and the bell and the mail name what the
human did in the account apart from a reset by mail.

## The mail links and the second-factor resets of another human take that human's account lock first, as the deletion does

**Id:** 8dfeeba9-9c68-4fab-a06c-3cc457abdd49
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-a9jk1ec1frgk, from review A319 of #1756, 2026-11-14, and review A543 of #1827, 2026-11-15; each deadlock reproduced on PostgreSQL by the race tests in `test_account_deletion.py` (`test_a_mail_link_pressed_first_…`, `test_a_second_factor_reset_by_the_admin_or_the_operator_…`); `write_guard.share`, `routes/password_reset._live`, `auth/second_factor._unlockable`, `auth/second_factor_reset._alive`, `request`, `operator_reset`
**Revisit when:** a path locks a human's factor, human or day row without that human's account lock, or the deletion stops taking `account_lock` before everything else
**See:** auth.md#the-daily-cap-of-wrong-second-factor-codes-is-a-row-per-human-and-utc-day-refuses-before-the-compare-and-its-alert-mail-carries-the-one-link-that-lifts-it — bdb3d207-90bb-4f5c-999c-110a8a9f10fb — as of 2026-11-15

The `POST` of a password reset link (§2.10), of the link that lifts the daily cap (§2.8.6) and
of an admin's second-factor reset link (§2.8.3) takes the human's `account_lock` shared
(`write_guard.share`) before any other lock, as the address's confirmation link already did.
So do an admin's request for that link and the operator's reset (`maity-hub second-factor
reset`), before they lock the other human's factor: the admin's own write guard holds only the
admin's account lock, the operator's command none. One order for every path: the account lock,
then the factor, the human, the day. The deletion's confirmation takes the account lock
exclusively before anything else (`lock_account`), so these paths and a deletion run one after
the other. A path that came first commits, and the deletion then goes on: after a password reset
it deletes nothing, since the reset withdrew the pending deletion; after the unlock link or a
second-factor reset it deletes the account. A link that came second waits for the deletion's
commit and then finds nothing left to change (its `POST` answers as a dead link).

**Reason:** these paths ran without the human's account lock (the links carry no session, the
admin's guard is the admin's, the command has none), and the deletion's later locks crossed
theirs. The reset link held the factor and the human and then withdrew the pending deletion,
whose row the confirmation held while it waited for the human; the unlock link held the factor
and then wrote the day's row, which the deletion had already deleted on its way to the factor;
the admin's reset link held the factor and its reset row and then wrote the human's record,
while the deletion held the human and waited for that row; the admin's request and the
operator's reset held the factor and then wrote rows that wait for the human's row or its
sessions, which the deletion held while it waited for the factor. Each deadlocked on PostgreSQL.
A lock in front of both sides removes every such crossing at once, whatever the deletion locks
later.

**Rejected alternatives:**
- The deletion locking the factor's row right after the account lock, so it follows "the factor,
  the human, the day" too: a human without TOTP has no factor row to lock, and the reset link
  still crossed the deletion on the human's row and the deletion request's row.
- The deletion locking the human's row early: ordinary work locks it after project locks, and the
  deletion takes its project locks after the account lock (`confirm`), so that would invert the
  order against every other write.

## A path without the human's session takes the account lock before it locks a row of that human's

**Id:** 20c2cbdf-3159-4ed6-889f-18dc7d1302f2
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-srrd56vs9h99, from review A551 of #1827, 2026-11-15: an audit of every path that locks a human's row (`records.lock_human`, `email_links.lock_human`, a record written) for a human other than the bound caller; each deadlock reproduced on PostgreSQL by the race tests in `test_account_deletion.py` (`test_a_way_in_racing_the_deletion_…`, `test_the_hourly_digest_pass_…`, `test_a_worker_writing_the_humans_record_…`); `not_listening_digest.reconcile`, `routes/auth.login`, `routes/email_sign_in._lock`, `routes/password_reset.deliver`, `outbox._settle`, `ForgeAccess._token_rejected_owner`, `forge_links.set_status`
**Revisit when:** a path without the human's session locks the human's row or another row of the account before that human's account lock
**See:** auth.md#the-mail-links-and-the-second-factor-resets-of-another-human-take-that-humans-account-lock-first-as-the-deletion-does — 8dfeeba9-9c68-4fab-a06c-3cc457abdd49 — as of 2026-11-15
**See:** auth.md#the-deletion-locks-every-project-and-organisation-it-locks-later-in-its-first-sorted-pass — 7835ed73-66eb-4f79-b235-c03b8c254cd0 — as of 2026-11-15

A transaction that changes a human's account without that human's session takes the human's
`account_lock` shared (`write_guard.share`) before its first lock, as the mail links of #1827
do. These now do so too:

- the sign-ins that have no session yet: the password (`POST /auth/login`, after the password is
  checked), the mailed link's `POST` and its code (`email_sign_in._lock`);
- the mails of a sign-in link and of a password reset link, sent after the response
  (`email_sign_in.deliver`, `password_reset.deliver`);
- the hourly pass of the agents that do not listen (`not_listening_digest.reconcile`), which then
  leaves a deleted owner alone;
- the mail worker's outcome of a mail to a human (`outbox._settle`), whose third hard failure
  writes the human's record;
- the forge's refusal of an owner's token and a link's new status (`ForgeAccess._token_rejected_owner`,
  `forge_links.set_status`), which write the owner's record;
- a sign-in in a browser that presents another account's live session (`auth.end_presented`),
  which ends that session and writes that account's record; it runs before the addresses' pass
  (`sessions.forget_expired_addresses`), which may lock an expired session of the same account.

A path whose caller is the human (the write guard holds that account lock already) or that
takes the target's lock already (an invitation by handle, a moderation, a contact, a chat access
entry, a join's or a runner's owner, a device code's sign-in through `moderation.refuse_suspended`)
needs nothing more. A registration's record for the instance admin locks nothing of the admin's
the deletion touches before it, and an approval changes an account that has none to delete.

**Reason:** the deletion's confirmation holds the human's rows in two orders. It ends the
memberships, removes the sign-in and reset links and withdraws the human's open personal requests
before it writes the human's row at its end, and it writes the human's record (locking the row)
for a withdrawn request or an ended session before it removes the mails, the forge rows and the
sign-in rows. A sign-in or a link's mail locks the human's row and then a membership, the mail
settings or a link row; the hourly pass locks the human's row and then the digest request; the
mail and forge workers lock the mail, the token or the link and then the human's row. Each crossed
the deletion and deadlocked on PostgreSQL. A shared account lock in front of them makes them wait
for the deletion's exclusive lock, or the deletion wait for them, whatever either locks later.

**Closed (2026-11-15, card tsk-nt30de6r799x):** this entry first recorded as open that the deletion
itself takes a project's lock after it first locks the human's row (`_withdraw_personal`,
`invitations.invitee_deleted`), against writers that hold that project's lock and then lock the
human's row. Those writers find the human only under the project's lock, so the account lock
cannot go first there; the deletion's order changed instead (7835ed73). `auth.end_presented`, the
corner named with it, is in the list above.

**Rejected alternatives:**
- Taking the account lock inside `records.lock_human` or `email_links.lock_human`: most callers lock
  a project or a row of the account before they write a record, and a shared account lock taken
  there would wait for a deletion while holding what the deletion waits for.
- Retrying the deadlock (`db.TRANSIENT`): the workers and the mails after a response run once, and
  a sign-in answered 503 is a failed sign-in; the order removes the cycle instead.

## The deletion locks every project and organisation it locks later in its first sorted pass

**Id:** 7835ed73-66eb-4f79-b235-c03b8c254cd0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-nt30de6r799x, the open case of 20c2cbdf (#1841), design accepted by the lead, 2026-11-15; each deadlock reproduced on PostgreSQL by the race tests in `test_account_deletion.py` (`test_a_writer_holding_a_project_lock_meets_the_deletion_…`, `test_an_organisations_invitation_meets_the_deletion_…`, `test_a_sign_in_ending_the_presented_session_…`); `account_deletion.lock_first`, `_orgs_to_lock`, `_projects_to_lock`, `routes/auth.end_presented`
**Revisit when:** `delete_account` gains a step that locks a project or an organisation, a step's query changes which ones it locks, or a writer finds the human under a lock other than a project's or an organisation's
**See:** auth.md#a-path-without-the-humans-session-takes-the-account-lock-before-it-locks-a-row-of-that-humans — 20c2cbdf-3159-4ed6-889f-18dc7d1302f2 — as of 2026-11-15

`account_deletion.confirm` takes, right after the account lock and before it writes anything, the
rows of every organisation and then of every project whose lock the deletion takes later
(`lock_first`), each set in the order of its ids. The organisations: those the human belongs to,
those with a live invitation to or from the human, those a transfer the human started goes into.
The projects: the namespace's, those the removal of the runners locks, those of the placements and
invitations the human made, of the decisions their memberships hold, of their agents' and their own
memberships, of the transfers they started, of the repositories they confirmed, of the forge tokens
they set, of the invitations by handle to them and of the personal requests to them. Each part
reads what the step that locks it reads.
`test_the_deletion_takes_no_project_or_organisation_lock_after_its_first_pass` checks, from the
statements, that nothing is locked later that the pass did not lock.

**Reason:** the deletion writes the human's record for each withdrawn request and each ended session,
so it holds the human's row from its first record to its commit. Writers that file to the human or
notify them (a personal request, a chat request, a restricted card's notice, a jour fixe filing, an
organisation's invitation and its revocation) hold their project's or organisation's lock and then
lock the human's row; they find the human only under that lock, so the account lock cannot go first
there (20c2cbdf). With every such lock taken before the first record, a writer either holds its lock
first and the deletion waits for it in the pass, holding no row of the human's, or it waits for the
deletion's commit. The ids' order keeps two deletions, or a deletion and a runner's removal, from
crossing in the pass.

A request filed to the human in a project outside the pass, and committed after the pass and before
the deletion's first record, is withdrawn under a project lock taken after the human's row; a second
writer in that project at that moment can still meet it. The database then rolls one back as a
transient deadlock, and the confirmation is run again (`db.retrying`).

**Rejected alternatives:**
- Locking the human's row at the end of the pass as well, to keep new filings out: it narrows the
  window above, but moves the human's row ahead of every row the deletion locks later, and each of
  those would need the audit of #1841 again.
- Taking the human's account lock in the writers: they find the human under the project's lock, and
  a shared account lock taken there waits for a deletion while holding what it waits for.

## The credential filter has no boundary in front, and reads a JSON body's decoded strings too

**Id:** d539d36c-45e7-4178-8428-835e67549e0f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-bg5f4cv0894w (credential filter hardening), 2026-11-13
**Revisit when:** a body arrives in an encoding other than JSON that can escape characters, or the filter's matches start revoking credentials nobody leaked

`credentials.PATTERN` (§2.2) matches `mty1.<id>.<secret>` whatever
character stands right before it, and `find_all` scans a JSON body twice:
the raw bytes, and every key and string value it decodes to. The CLI's
check before sending (`sign.CREDENTIAL_IN_TEXT_RE`, `hub._guard_payload`)
does the same, so it refuses what the hub would refuse.

**Reason:** with a word boundary in front, a credential right after a
letter, a digit or `_` did not match, and in a JSON body that includes
every escape that ends in a letter: the `n` of `\n`, the `t` of `\t`.
Dropping the boundary costs nothing in safety: a match is refused, and
only a credential whose secret verifies is revoked, so a false match
only refuses a request. Escapes such as `\u006d` change the bytes of
the credential itself, which no pattern over the raw bytes can see.
Reading the decoded strings catches them. The body is decoded as the
app's JSON parser decodes it (`json.detect_encoding`: a UTF-8 byte
order mark, UTF-16 and UTF-32), since a body the app reads as JSON
but the scan does not would carry an escaped credential past it.

**Rejected alternatives:**
- Keeping the boundary and scanning only the decoded strings: a
  credential right after a letter in plain text, or in a body that is
  no JSON, would still pass.
- Scanning only the decoded strings: the raw scan is what covers a
  body that is not JSON, or JSON that does not decode, and the query.

## Anonymous mail requests are capped per recipient in source networks, and limits per source address count an IPv6 client by its /64

**Id:** ad4dc104-7b44-4049-a9e4-ebcf7aef9dd2
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §2.5, §2.6.4, §2.7.3; tsk-q4zynccy5t0b and its review (a single source spent an address's hour under the first design), counting in networks decided by the maintainer on 2026-11-17, counting at request time on 2026-11-18; `hub/src/maity_hub/net.py` `Origin.limit_key`, `hub/src/maity_hub/auth/single_use.py` `recipient_over`; tests in `hub/tests/test_email_link_state.py`, `test_password_reset.py` and `test_registration.py`, red when every mail counts
**See:** auth.md#the-resets-request-limits-are-buckets-of-their-own-and-an-empty-code-is-no-guess — 0e98bef7-6601-4f00-b10c-6c1a4c19222e — as of 2026-11-13

`POST /auth/email-link`, `POST /auth/password-reset` and `POST /auth/register` each keep, beside the pair limits, a silent limit per recipient, in buckets of each path's own: 5 places per hour and 20 per day, counted in source networks, not in mails, and at most 50 mails queued for the address in any hour and 200 in any day from all networks together. Places and mail counts are taken when the request is answered and its mail queued, not when the outbox delivers it: the outbox checks only the path's instance-wide hourly budget, so mails queued in different windows can go out together after a delay. A network is `Origin.limit_key` (an IPv4 address as it is, an IPv6 address as its /64, an IPv4-mapped address as its IPv4); its first mail to the address in a window takes a place, its further ones take none and are held by its pair limit alone. A request counts only once its pair limit let it through. The places are taken first, then the mails, and the mark that a network holds a place is set only after both, at its place's own moment and in the same window, so that it ends with the place, and never given back; two or three concurrent first requests of one network (its quarter limit) each take a place, and each that finds the mark set gives its own back. The two mail counts keep a row per mail across replicas (`Limiter(exact=True)`). Every limit keyed on the caller's address takes `Origin.limit_key`; the session's address, a mail's text and the known sources keep the whole address.

**Reason:** the pair limits bound one source, not the mails one address receives from many. Counted in mails, the cap let one source spend the address's hour with its pair limit's 3 + 2 requests, and two sources asking all day kept the owner from ever getting a link. Counted in networks, one to four networks cannot stop the owner's own network through these limits, but for the moment two or three first requests of one network run at once (each holds a place until all but one gave theirs back), longer when such a request stalls. The path's instance-wide hourly budget is a separate cap and stays the accepted denial the contract names: at the defaults, three networks at their 10 requests an hour spend the 30 reset or registration mails of an hour. The windows slide, so places alone let a place pass from one network to the next inside a window (60 mails in one hour and 380 in one day were measured in review); the count of the mails makes the bound on what is queued true, and four networks at their pair limits (10 a day each, at most 40 requested in any hour or day) never reach it, so it adds no lock-out. What stays: requests from five distinct networks in an hour (twenty in a day) leave a further network without a place, or reach the count, until the window has passed — any fixed per-address cap allows that; sessions, the password and the device code are unaffected. The price is the mailbox: at most 50 mails queued in any hour and 200 in any day for one address, and each path's instance-wide hourly budget as the outer bound on what is sent. The mark is set after the places because a mark set first and given back on refusal let concurrent requests of the same network through without a place (31 of 90 on PostgreSQL in review). It takes the place's moment because a mark that ended earlier, 10 seconds before its place (an intermediate version), let a network take a second place in that gap, so that three networks could leave the owner without a mail; one taken at its own later moment would outlive the place after a stalled request. One bucket per path keeps the reset and the sign-in link apart as before (0e98bef7). A /64 is what one IPv6 client is usually given, so a limit per full IPv6 address would count one client as many.

**Rejected alternatives:**
- Counting mails against the recipient, only those the pair limit passed (the first design): one source spends the address's hour, two its day.
- A lock per address (in the process and a PostgreSQL advisory lock) around mark and places: heavier, and nothing else in the hub's limiters takes one; taking the places first and the mark after needs none, at the price of a brief over-count under concurrency.
- Stating the sliding-window worst case (about 100 an hour, 400 a day) instead of counting the mails: a bound twice the places' product, and no smaller one would be true.
- Counting every request against the recipient, refused by the pair limit or not: one source alone could then stop the address's mails at once.
- One mail per network and hour to the address: the owner gets no second link within the hour, and one network would still spend 24 of the day's 20 without a separate day share.
- No per-recipient cap at all: no lock-out, but no bound on a stranger's mailbox beyond the instance budget.
- A per-recipient check at delivery too, in the outbox, so that the windows bound what arrives: the maintainer decided on 2026-11-18, in the review of PR #1797, that these limits apply at request time and the code stays as it is; the contract says so.
- One recipient bucket shared by the three paths: requests of one kind would refuse the mails of another.
- /56 or /48: wider prefixes put unrelated customers of one provider into one count; /64 is the smallest prefix a client is commonly handed whole.

## The in-process limiter keeps its keys in order of their newest attempt and forgets idle ones from the front

**Id:** 6112b6e6-f3b7-481b-911e-d6bab311242d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** tsk-q4zynccy5t0b; `hub/src/maity_hub/ratelimit.py` `Limiter._prune`

`Limiter._hits` is an `OrderedDict`; an attempt moves its key to the end, and every take first drops keys from the front while their newest attempt is outside the window. Each attempt costs the keys it forgets and one look more. A key whose newest attempt was given back (`release`) may stay behind a live key a little longer.

**Reason:** a pass over every key once more than 1024 were live cost each attempt time in the number of keys, exactly when many keys are live.

**Rejected alternatives:**
- Prune at most once per N calls or per part of the window: bounded on average, but memory still grows between passes and the pass itself stays a scan of all keys.

## Every anonymous sign-in and sign-up call keeps one rule, `same-site` refused too

**Id:** 5c274a37-aec7-45d5-86e6-49bbee326b87
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-hkgnd1dp0c9c (sign-in routes clean-up), the lead's ruling 2026-11-14; docs/api.md §2.1, §2.6.5
**Revisit when:** the dashboard is served from a host other than the hub's own, or an anonymous call has to be started from another site on purpose

The password login, the registration, the device login and its
completion, the mail link and code and the password reset all call
`auth.anonymous.entry` first: an `Authorization` header is `forbidden`
with `humans_only`, plain HTTP is refused as §2.5 says, and a
`Sec-Fetch-Site` of `cross-site` or `same-site` is `forbidden`. The mail
link's `GET` page only shows a form and keeps `anonymous.no_credential`
without the site check.

**Reason:** these calls run before a session exists, so neither the
`SameSite` cookie nor `X-CSRF-Token` protects them, and a sibling host
under the same registrable domain counts as the same site for
`SameSite`; refusing `same-site` keeps such a host from signing a
visitor into an account of its choosing or starting a registration in
their name. Nothing legitimate is lost: the dashboard posts
same-origin, the hub has no separate web origin, and the CLI sends no
`Sec-Fetch-Site` at all. One guard with no switch per route, because
each route's own copy is how the registration and the login came to
refuse only `cross-site` while §2.6.5 asked for both.

**Rejected alternatives:**
- Keeping the login at `cross-site` only and rewording §2.6.5: it
  leaves login CSRF from a sibling host open for no gain.
- A guard with a per-route switch for the site rule: the switch is the
  divergence this replaces.

## The permitted-call allowlists share one format and one matcher, each gate keeping the path it reads

**Id:** a8fd69cb-de04-4977-af4e-90a06ddc6415
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-f5sdcgr7vzj0, item 3 (clean-up audit tsk-hgnbapyw7hnh, area 14, finding #12), 2026-11-15; docs/api.md §2.7.5, §2.8.2, §2.8.5, §6.2

The lists of what an isolated agent (`caller.ISOLATED_MAY`), a
second-factor or enrolment session (`second_factor.SECOND_STEP_CALLS`,
`ENROLMENT_CALLS`, `MOVED_ENROLMENT_CALLS`) and a pending account
(`deps.PENDING_MAY`) may still call are `auth.permitted.Calls`: a
method and the path template below `/api/v1` as the router writes it,
`{name}` for one segment and `{name:path}` for the rest. A list refuses
an entry in another form when it is built, and a test holds every entry
to exactly one route of the router.

The matcher only compares. Each gate hands it the path it always read:
the isolated agent's authentication the raw request path (decoded
byte for byte as Latin-1, so `/api/v1/m%65` is not `/me`), the
second-factor gate and the pending check the decoded path. The
second-factor gate still takes `/api/v1` off only where it is there, so
a path without it reads as one below it; the other two refuse such a
path. The pending account's own-session delete is
`/auth/sessions/{public_id:path}`, the `startswith` it replaced.
`tests/test_permitted_calls.py` pins what each gate let through and
refused before the change, the edges included.

**Reason:** three formats for one concept (bytes with the prefix,
strings without it plus a regex, strings with it plus a `startswith`)
meant a path written in the wrong form opened or closed a call
silently, and nothing checked the lists against the router. One format
checked at build time and against the routes makes such a slip fail a
test instead.

**Rejected alternatives:**
- Matching on the router's own route (the matched `path_format`)
  instead of the path: the isolated agent is judged during
  authentication, on the raw path, and `GET /bootstrap` judges each
  part on a path no route matched for it; moving the gates would
  change what they see.
- Narrowing the pending delete to `{public_id}` and making the
  second-factor gate require the prefix: no route tells them apart
  today, but either is a change of an access gate, left to a card of
  its own.

## Every limit keyed by a mail address counts it by one keyed fingerprint, `known_sources.address_key`

**Id:** 7d3f0a52-1c4e-4b8a-9f6d-2e5b8c1a9d47
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-2y0qbc1zm7r1 (clean-up audit, limits and abuse), the follow-up agreed in tsk-q4zynccy5t0b (#1797) and named in notifications.md dc952df1; `hub/src/maity_hub/auth/known_sources.py` `address_key`; tests `test_*_counts_keep_the_address_only_as_its_keyed_fingerprint` in `test_email_sign_in.py`, `test_password_reset.py`, `test_registration.py`, `test_notification_address.py`, and `test_a_login_counts_an_address_of_no_account_only_by_its_keyed_fingerprint` in `test_auth_human.py`, all through `tests/stored_keys.py`
**See:** auth.md#a-password-attempt-takes-its-place-in-the-count-before-the-compare-the-known-sources-fingerprints-are-keyed-from-the-locks-first-use-pepper — d12ec062-8d9e-4357-916a-a2f1a1bc3bd1 — as of 2026-11-18

The login's bucket for an address of no account (`password_limits.account_key`), the pair and
per-recipient limits of `POST /auth/email-link` and `POST /auth/password-reset`
(`RequestLimits.take`, `single_use.recipient_over`), those of `POST /auth/register` and the
per-recipient limits of a verification mail (`notifications.address._recipient_over`) all count the
address by `known_sources.address_key`: an HMAC-SHA-256 of the address as each path normalises
it, under a key derived by HKDF (purpose `rate_count.address`) from `MAITY_SECRET_KEY`, else from
the per-address lock's pepper. A pair is that key, a space and the source network or the asking
account. The limits take the key, not the address; the route makes it, after `addresses.prepare`
before its transaction, and without the pepper `address_key` raises instead of counting every
address in one bucket. `shared_counts._key` is a guard of length (and of a NUL) only. On deploy
the counts of these limits start again once, as their keys changed.

**Reason:** `rate_count` keeps a key for up to two days, and a plain SHA-256 of an address (the
pairs of the link and the reset) or the address itself (the registration's pair, hashed only
for its NUL, and the address in process memory) lets a copy of the table confirm a guessed
address, which the login's bucket already ruled out (d12ec062). One helper makes the rule one
place to keep. A purpose of its own keeps the counts' keys apart from the known sources'
fingerprints, as every keyed value of the hub has one (notifications.md dc952df1). One bucket
for all when no key exists, as the login's bucket had, would let five networks stop the mails
to every address; a loud failure shows a path that forgot `prepare`.

**Rejected alternatives:**
- `shared_counts._key` refusing a key that holds an `@`: it runs only where the counts are
  shared, on PostgreSQL, so a regression would pass every SQLite test and turn into a `500` in
  production; and a plain hash has no `@`, so the guard misses the very case this entry is
  about. A test per limit that reads the stored keys, on both counting paths, catches both.
- The same check in `Limiter` for every key, also in the process: it would catch a raw address
  in a test on SQLite, but not a plain hash either, and it puts a rule about addresses into a
  generic limiter whose other keys are ids and source networks.
- `RequestLimits.take` and `recipient_over` taking a connection and the address: every unit test
  of the limits would need a database and a pepper, for a key they treat as an opaque string.
- Reusing `known_sources.fingerprint` (purpose `sign_in.known_source`): one key for two uses.

## Single-use mail links have one implementation, the table a parameter

**Id:** 3b8e5f21-9c47-4d6a-b0e3-71a2c9d84f56
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-pfjwgw5e94k1 (item 1 of the clean-up audit tsk-f5sdcgr7vzj0); `hub/src/maity_hub/auth/single_use.py`; tests in `test_single_use.py`, each for `email_sign_in` and `password_reset`, and the limiters' names pinned in `test_request_limits_keep_their_names`
**Revisit when:** a third kind of mailed single-use link comes, or one of the two needs a step of its own inside issuing, using or voiding that a column to clear cannot express

`auth/single_use.py` holds, once, what the sign-in link (`email_sign_in`) and the password reset
(`password_reset`) share: the human row lock (`lock_human`), issuing (`start`: under that lock,
None when a newer row from the same source exists or the request outlived a row's life, else
the earlier unused row from that source is voided; `add`: the new row; `issue`: both with a
fresh nonce), `use`, `void_human`, `void_open`, and `RequestLimits(prefix)` with the recipient's
limits (`recipient_over`, `RECIPIENT_*`). A `Kind` names the table, a row's life and the columns
a spent row clears with `used_at`: `email_sign_in` clears `code_mac`, so a used or voided link's
code dies with it. The statements, their order and the locks are those the two modules had.
`email_links` keeps the code, its MAC, the per-day count of wrong codes, `live` and the mail,
and draws the code between `start` and `add`, as before; `password_resets` keeps the token,
`live`, the password generation and the wrong codes at resets. Both kept their former names as
thin wrappers or re-exports (`RequestLimits` a subclass that passes `auth.email_links` or
`auth.password_resets`), so callers, tests and their monkeypatches were unchanged, and
`single_use` imports neither module. Nothing changes for users. The re-exports were dropped
later, the wrappers stay (de3ce123, below).

**Reason:** the two modules held the same issue, use and void code and the same nine limiters,
so a fix to one (a lock, a condition of single use) could miss the other on a security path.
The limiters' names key the shared counts (`rate_count`): built from the same prefix, they stay
exactly as they were, so no count starts again; the test pins every name. The audit's claim
that use and the voids differ only in the table did not hold: the sign-in row also clears
`code_mac`, hence `Kind.cleared`. `live` stays in each module, as the two read a row by
different keys (a nonce hash or a browser's pending value; a token's nonce and human).

**Rejected alternatives:**
- One `issue` with a callback for the kind's columns: the sign-in code is drawn (and the day's
  row read or written) after the void and before the insert, and also returned; a callback
  hides that step and its statement. `start` and `add` keep it visible in `email_links.issue`.
- Updating every caller to `single_use` and deleting the old names: a larger diff on a security
  path for no change in behaviour, and the conftest finds the limiters through the routes'
  `LIMITS` either way.
- Clearing `code_mac` chosen by the table's columns rather than named in `Kind`: implicit, and a
  later column of that name in another table would be cleared unasked.
- `RequestLimits` taking a full name per limiter: nine strings per path to keep in step, where
  one prefix cannot drift.

## Callers import `single_use` directly, and registration counts through its `RequestLimits` under one pair rule

**Id:** de3ce123-f49e-45f1-a1ec-90391721f492
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-w9wy6x7s3p5a (audit round 3, tsk-hgnbapyw7hnh); the lead's decisions of 2026-12-02 on its plan (accepting that the limiter names change and that one pair rule holds for all three paths); `hub/src/maity_hub/auth/single_use.py` `RequestLimits.take_source`, `take_pair_and_recipient`; `hub/src/maity_hub/routes/registration.py` `LIMITS`; tests `test_request_limits_keep_their_names` and `test_a_refusal_by_the_quarter_limit_counts_toward_the_pair_s_day` in `test_single_use.py`
**See:** auth.md#single-use-mail-links-have-one-implementation-the-table-a-parameter — 3b8e5f21-9c47-4d6a-b0e3-71a2c9d84f56 — as of 2026-12-02

The lock, `digest`, `recipient_over` and the recipient's limits are imported from
`auth/single_use.py` by every caller; `auth/email_links.py` no longer re-exports them. Its
wrappers that do work for its table (`issue`, `use`, `void_human`, `void_open`, `RequestLimits`)
stay. `POST /auth/register` counts through `single_use.RequestLimits("routes.registration")`:
`take_source` before the password's hash, `take_pair_and_recipient` after the answer, the split
of `take` that the sign-in link and the reset still call whole. Its nine module limiters are
gone, and with them their names (`routes.registration.BY_*`): the shared counts are keyed by
name, so the registration counts in flight started again once at the deploy. The pair rule is
now the class's for all three paths: both pair limits count every request, so a request the
quarter limit refuses also spends one of the pair's 10 a day. Registration counted the day only
past the quarter before, so it is a little stricter now.

**Reason:** 3b8e5f21 kept the old names so its diff stayed small on a security path; with the
implementation settled, the re-exports were a second spelling to keep in step and a test that
only asserted the aliases. Registration's limiters had exactly the class's numbers and repeated
its sequence, so a fix to one could miss the other, as 3b8e5f21 said of the two modules. One
pair rule for the three anonymous mail paths leaves one rule to reason about; the stricter day
only touches a source that is past three requests for one address in 15 minutes.

**Rejected alternatives:**
- A flag on `take_pair_and_recipient` that keeps registration's short-circuit (the day counted
  only when the quarter lets the request through): two rules again for the same nine limiters,
  for a difference that only a source already over its quarter limit can feel.
- Keeping registration's limiter names by passing them one by one: the class builds its names
  from a prefix (3b8e5f21), and a second way to name them would be the drift it ruled out; the
  counts start again only once.

## The forge's setup callback is the one cross-site cookie call, and only as a top-level navigation

**Id:** e3a7c1d5-4b62-4f09-9a8e-2c6d1f7b5034
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** card tsk-2vtm39ykr7k4 from the lead (found by the maintainer's own test of a11, ops 3yc2); docs/api.md §2.1, §11.4; `caller.CROSS_SITE_NAVIGATIONS`, `_cross_site_allowed`, `deps.forge_setup_caller`; tests in `test_forge_links.py` (the cross-site section) and `test_permitted_calls.py`
**Revisit when:** another forge or OAuth callback lands on the hub, or browsers stop sending `Sec-Fetch-*` on navigations
**See:** auth.md#the-permitted-call-allowlists-share-one-format-and-one-matcher-each-gate-keeping-the-path-it-reads — a8fd69cb-de04-4977-af4e-90a06ddc6415 — as of 2026-11-23

`_cookie_headers` refuses a cookie request with `Sec-Fetch-Site: cross-site` (§2.1) except
`GET /forge/github/setup` with `Sec-Fetch-Mode: navigate` and `Sec-Fetch-Dest: document`. The
call is a `Calls` list of one entry (`CROSS_SITE_NAVIGATIONS`), matched on the raw request
path as the isolated agent's gate is, so a percent-encoded spelling the router would still
route there stays refused. The route authenticates its caller without side effects
(`deps.forge_setup_caller`: `seen=False`, `renew_leases=False`, `counted=False`): no presence
is written, no lease renewed and no read counted, on any path to it. Those flags reach only the
cookie path, so `forge_setup_caller` first refuses an `Authorization` or `Maity-For` header
(`humans_only`, as `presence_caller` does) before any credential is looked up: an agent's
credential would otherwise have its last use (`last_used_at`), its presence (`last_seen_at` of
the membership, and of its live session if it has one) and its read count moved, and a
runner's or a bridge's (`Maity-For`) its read count. Its `state` (256 bits, stored as a hash,
bound to the session, 15 minutes, used once) is checked before any forge read or write; the
route's outcomes, and the refusals before it runs, are listed in §11.4.

**Reason:** the setup is an OAuth-style callback: GitHub sends the browser back after the
installation, so the request comes from github.com and is `cross-site` by design. §2.1 refused
every such cookie request while §11.4 had the browser arrive exactly that way, so linking an
installation in a browser always failed with `csrf_mismatch` on a11; the tests called the route
without `Sec-Fetch-Site` and never saw it. On this route the `state` does what the site check
does elsewhere: a request another site starts cannot carry a state of the victim's session,
and a state of the attacker's own session is `link_state` for anyone else. The exception stays
this narrow because a request the hub lets through cross-site carries the victim's cookie
(`SameSite=Lax` sends it on a top-level `GET` navigation): one method and path, as a top-level
navigation only. `SameSite=Lax` already withholds the cookie from a cross-site `fetch`, frame
or form's `POST`; the navigation test refuses those as well, as defence in depth, should a
browser or a later cookie setting send it after all.

A navigation another site forces onto the setup changes nothing before its `state` refuses it:
the caller is authenticated without presence, lease renewal or read count, so the attacker
cannot keep a victim's session alive, show them online or renew their claims' leases by
sending them there, nor spend their reads. The route loses nothing by it: it is only reached by
the forge's redirect, once per link, so the same-origin path changing too costs nothing; the
human's next dashboard call writes presence and renews leases as always.

**Rejected alternatives:**
- Letting every cross-site `GET` through: every read route would then answer with the cookie to
  a navigation another site starts, and the authentication's own effects (presence, the
  renewal of leases, the read count) would follow; the site check would protect nothing.
- Accepting `same-site` only: GitHub is never the hub's site, so the callback would still fail.
- Relying on `SameSite=Lax` alone, without the `Sec-Fetch-Site` gate: it sends the cookie on
  every cross-site top-level `GET` navigation, to every route, so it does not decide the
  navigation case at all; that is why §2.1 checks `Sec-Fetch-Site` on top of it.
- Dropping the check for the route altogether, `fetch` and frames included: no forge redirect
  needs a `fetch`, a frame or another method. `SameSite=Lax` would still withhold the cookie
  from them, but the gate refusing them too keeps a second barrier should that ever change,
  and the exception should admit only what the callback is.
- Matching the decoded path (as the router does): it would also admit `set%75p` and other
  spellings no forge redirect sends; the raw path is the narrower test.
- Accepting the effects of the ordinary authentication (`current_caller`: presence written at
  most once a minute, the leases of open claims renewed, the read counted against the session)
  on a forced navigation before the `state` refuses it: a navigation another site forces should
  leave no trace on the victim's session, and the route, only reached by the forge's redirect,
  loses nothing without them.
- Also requiring `Sec-Fetch-User: ?1`: not every browser sends it, and the forge's return need
  not be user-activated (the forge may redirect back without a fresh user gesture), so
  requiring it would refuse real links; it would add nothing the single-use, session-bound
  `state` does not already protect.

## An agent's call sends its side-effect writes only when a row it has read says one is due

**Id:** 90147887-ab10-465a-a60f-1e809a7d605e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-gccb30n012ea, 2026-12-04 (the agent sign-in check in a few statements); implementation session, 2026-12-04; closure reviews of the pull request, 2026-12-04; maintainer's decision, 2026-12-05; `auth/caller.py` `_present`, `attachments`, `_credential`; `hub/tests/test_agent_call_statements.py`; docs/api.md §2.4, §5.3, §10, §20.2
**Revisit when:** a reader needs an agent credential's `last_used_at` fresher than a minute (the order of two listening instances within one minute among them), a new reader turns it into a state without `seen.latest_call`, or a claim comes to be handed to an instance in a way the attachments' read cannot see
**See:** auth.md#presence-and-a-sessions-address-are-written-at-most-once-a-minute-not-on-every-call — dea949c1-d5ec-4781-b618-884abfd151d0 — as of 2026-12-04

After its authentication an agent's call used to send, on every call: an update of the
credential's `last_used_at`, the presence updates of the membership and the session (which
matched nothing within a minute and were sent all the same), for each attachment the two reads
of a limit's hold and the lease update, and the move of its claims to the live session: seven
statements for an instance in one project, most of them changing nothing. `_present` now
decides each of them from a row the call reads anyway:

- **The last use** from the credential row (`_credential` also selects `last_used_at` and
  `last_used_via`): written when it is at least `SEEN_EVERY` (60 s) old, never written, or the
  call authenticates another way than the stored `last_used_via`, and always when the verifier
  is resealed on use, which rides in this update (§2.2). The update repeats that test on the
  stored row in its WHERE (`_last_use`), as the presence updates do: two calls that overlap
  both read the same old row and both send the update, and the second matches nothing. For a
  reseal the WHERE also admits a row that still holds the plain verifier the call read, so
  the first call that verified a plain row seals it within the minute too, and a second
  overlapping one, which finds it sealed, writes nothing. The stored `last_used_via` is
  compared NULL-safely (`IS DISTINCT FROM`, which each engine spells its own way). Whether
  to send the update at all is decided from the row the call read, not from the row as it
  is when the call settles: of two calls that overlap, one signed and one Bearer, either's
  method may be the one stored, and the contract says so (§10, "Of two calls that overlap,
  either's may be the one stored."). A signed call that read a fresh signed row sends no
  update though a Bearer call's use was stored before it settled, and the other way round;
  the next call authenticated the other way than the stored one is written at once, within
  the minute, so the stored method follows the calls again.
- **The presence** of the membership and the session from the attachments' read
  (`membership.last_seen_at`) and the session's own read: sent when due, the stored-time test
  kept in the update's WHERE, as the human path does.
- **The leases and the move of the claims** from two EXISTS columns on the attachments' read:
  `holds` (the instance has an open claim in the membership) and `strays` (one of them is not at
  the credential's live session). No claim, no read of the hold and no update; a claim at the
  live session, no move. Only the two reads that settle a call ask for the columns
  (`deps._resolve` through `attachment_in(..., claims=True)`, and `settle_project_less`):
  every other reader of an attachment (a route outside a project that names one, the parts of
  `GET /bootstrap`, a cross-project chat) reads the row alone, and `_present` refuses rows
  read without the columns before it writes anything.

The credential's `last_used_at` is thereby written at most once a minute, as `last_seen_at`
has been. Its readers that turn it into a state read it from `seen.latest_call` now
(`instances.presence`, the round-robin's online test, the landing's and the statistics' counts
of instances online), so an instance is never shown away early and stays `online` up to a
minute longer after its last call, as §5.3 already said of every presence. The entry cited
above said the credential's last use is written by every call; that sentence no longer holds.
The two orderings by last use (the jour fixe's "most recent call" under `wake: all`, and "idle
longest", the tie of `next_free` in the jour fixe and in the team wake) compare the stored
times: two instances that called within the same minute are ordered by the write each made,
which need not be the order of their latest calls (one calls at 0 s and 40 s, its sibling at
20 s: the stored times are 0 s and 20 s, so the sibling reads as the most recent caller and
the first as idle longest). The project's lead decided for that order on the review of #2409
(as relayed to the fix session, 2026-12-04), with writing the last use on every call ruled
out, and the contract says so (§6.18, §20.2). No value
that is written anyway gives the exact order: the listening registry's `opened_at` is when a
long-poll opened, not when the instance last called (an instance works and calls while its
wait stays open), it exists on PostgreSQL only, and a wait of the reading process has none;
the session's and the membership's `last_seen_at` are written once a minute as well; a spent
nonce exists for signed calls on PostgreSQL only. Leases and the move stay exact: every
call that holds a claim renews it, and a claim handed over with no session (a takeover, a
cover, a replacement) moves on the instance's very next call.

**Reason:** the stored times are shared by every replica, so the test holds across them: a
call writes exactly when the stored time is a minute old, whichever pod it reaches and
whichever pod wrote last, and the bound every reader relies on (the latest call is at most
`SEEN_EVERY` after the stored time) holds without any state in the process. The columns come
from statements the call sends anyway, so the test itself costs no statement.

**Rejected alternatives:**
- Writing on every call: the statements above, on every agent request (7 of the 19 statements
  of a task list without a claim, measured on SQLite).
- A memo in the process of what it wrote for a credential and session in the last minute, which
  is what the card proposed: each of the four pods keeps its own, so a client whose calls
  spread over them writes up to four times a minute, or, if a pod skips after an update that
  matched nothing, the stored time can be up to two minutes behind the latest call and
  `latest_call` shows a calling member away. The memo also has to be bounded, and to be taken
  back when the authentication's transaction rolls back after the write. For the move of the
  claims it is wrong outright: a claim handed to the instance by another member's call is not
  something the instance's own process has seen, and would wait for the memo to lapse.
- A shared cache beside the database: a second store to run and keep consistent, for a fact
  the database already answers in the rows the call reads.
- Keeping the conditional updates and sending them every call (the state before, for
  presence): correct, and the statements this removes.
- Deciding the last use's method against the stored row as it is when the call settles, by
  sending the guarded update on every call and letting its WHERE decide (the closure
  reviews' first option for two overlapping calls, one signed and one Bearer): it gives
  back one statement on every agent call, about a tenth of what the change saves, for an
  order that does not exist outside the hub: two calls in flight at once have none a client
  or an admin could name, and the next call by the other method is written at once. The
  maintainer decided for the contract sentence instead, with no change of behaviour
  (2026-12-05).

**Not confirmed:** the choice against the in-process memo was made in the implementation
session and accepted by the project's lead on the push go request (2026-12-04). The contract
sentences on `last_used_at` (§10, §20.2) and on the order of two instances within a minute
(§6.18, §20.2) were adopted by the maintainer on 2026-12-04, and the sentence on two
overlapping calls (§10) on 2026-12-05, both as relayed to the fix sessions. The
statement counts are measured on SQLite; the PostgreSQL run was not available to that
session, so the update's WHERE was read as compiled for PostgreSQL and MySQL
(`test_the_last_use_s_update_compiles_on_every_engine`), not run there.

## A signed call reads the nonce epoch in the credential's own statement

**Id:** fff76771-4f5e-4b00-b42d-b40de14e7ef6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-gccb30n012ea, 2026-12-04; implementation session, 2026-12-04; review A3228 of #2409 and its fix session, 2026-12-04 (the window first); `auth/caller.py` `_signed_credential`, `auth/nonces.py` `stored_epoch`; `hub/tests/test_agent_call_statements.py`
**Revisit when:** the epoch moves out of the database, or a runner's signed calls are to save the statement too
**See:** replicas.md#nonces-in-an-unlogged-table-claimed-by-insert--on-conflict-do-nothing — 1c65bb74-d5a1-41ff-8741-dafd80ce449f — as of 2026-12-04

Where the nonces are shared (PostgreSQL), every signed call read `nonce_epoch` in a statement
of its own before it read the credential. An agent's signed call now reads it as a scalar
subquery of the credential's read. The refusals keep their order: a request signed before the
epoch is `timestamp_skew` before an unknown credential is `unauthenticated` (for an unknown
credential the epoch is read on its own, as before) and before the signature is looked at; a
missing epoch row is set by `nonces.epoch`, with the database's clock, before the request is
refused for it or spends a nonce. A runner's signed call keeps the separate read.

The window itself (`|Maity-Timestamp - server time| <= 300 s`) is tested before all of that,
from the clock alone and on every engine: a request outside it is `timestamp_skew` without a
statement. The first version of this change tested the window together with the epoch, behind
the credential's read, so a request with any timestamp cost the credential's statement (and,
for an unknown credential, the epoch's as well) before it was refused; before this change it
cost the epoch's read. Both refusals are `timestamp_skew` with the same details, and both came
before the credential's, so testing the window first changes no answer. One thing it does
change is invisible: a request outside the window no longer sets a missing epoch, which it
used to set and lose again with the rollback of its own refusal.

Inside the window an unknown credential still costs two statements where a known one costs
one (before this change both cost two). That tells nothing the answer does not: an unknown id
is `unauthenticated` and a known one with a wrong signature is `signature_invalid` (§2.2).

**Reason:** one statement less on every signed agent call, with the same check in the same
transaction and before the nonce is spent; and no statement at all for a request that the
clock alone refuses, which anyone can send without a credential.

**Rejected alternative:** reading the epoch in the nonce's insert, the card's other option:
the insert runs only once the signature has verified, so the skew refusal would move behind
the credential's and the signature's, and a request signed before the epoch would be answered
`signature_invalid` or `unauthenticated` first.

## An agent's project route resolves its project's name once, at authentication

**Id:** 9157690d-963b-444d-89b5-29f20881abb9
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-gccb30n012ea, 2026-12-04; implementation session, 2026-12-04; review A3227 of #2409 and its fix session, 2026-12-04; `deps._resolve`, `Caller.project_id_named`, `namespace.resolve_known`, `access.membership`, `idempotency.fingerprint`; `hub/tests/test_agent_call_statements.py`, `hub/tests/test_restricted_text.py`
**Revisit when:** a human's project route is to save the statements too, a name's resolve comes to cost one statement (the id then saves nothing), or a reader of the fingerprint comes to decide an access on the project it names

`deps._resolve` resolves the route's `<owner>/<slug>` to find the agent's attachment. It
keeps the name and the id of the project it found on the caller (`Caller.route_project_id`),
the id alone and never the row. `access.membership`, asked for that very name
(`Caller.project_id_named`), reads the project's row in the route's own transaction with one
statement (`namespace.resolve_known`): the row with that id, where the name is still its
current one (its owner's current handle and its slug). When that matches nothing (an alias, a
project renamed or transferred since) the name is resolved in full, as it is for any other
name, for another spelling of the same project, and for every call that bound none (a human's,
a call outside a project, the parts of `GET /bootstrap`). `idempotency.fingerprint` takes the
id and reads nothing.

**Reason:** a name's resolution is two statements or more (the owner's handle, the project;
four for an organisation's project), sent two or three times per agent request for the same
name; the read by id is one. The row itself has to be read by the route: a project's settings
decide what a route admits (the restricted-access set, the state, the policy), and a setting
read before the route's transaction can be stale for that decision. A member removed from
the restricted set by a change that committed after the call's authentication, and before the
route took the project's lock and checked again, would still have been admitted to read or
write a restricted text. So every `Membership.project` is read in the transaction that uses
it, as it was before the name was resolved once, and a route that checks again under the
project lock sees what was committed before the lock.

**What the id may decide:** nothing by itself. `resolve_known` returns exactly what `resolve`
returns in the same transaction: the fast read matches only the row `resolve` would find for
that name (a current handle belongs to one owner, `handle_register` and the unique handles; a
slug to one project of an owner), and anything else goes through `resolve`. A name that has
come to mean another project since the authentication therefore gives that other project,
where the agent's membership (bound to the attachment the authentication found) does not
exist: `not_found`, as before the id was kept. The fingerprint uses the id unchecked, which
admits nothing: the action reads its membership through `resolve_known`, and a replay checks
the caller against the stored resource's own project (`may_see`).

**Rejected alternatives:**
- Keeping the project row on the caller and handing it to the route (the first version of
  this change): two statements less per use than a resolve, one less than now, and the stale
  setting described above. Found by the review of #2409.
- Reading the row by its id alone, without the name: the same one statement, but a name that
  no longer means that project would still act on it.

## An agent's session `supervisor` comes with the session row authentication reads

**Id:** 3833718a-b4b9-4343-a410-c1cacf28ac04
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-j8fccggzb6ev, part (a), from the analysis on tsk-xgtzhy14nz2b and the owner's decision req-460mg43h0j6r (2026-12-11), as relayed by the project's lead; implementation session, 2026-12-11; `auth/caller.py` `_present`, `Caller.supervisor`; `routes/events.py` `read_events`; `hub/tests/test_agent_call_statements.py`, `hub/tests/test_bridge_reads.py`
**Revisit when:** a session's `supervisor` can change after the session opens, or a reader needs it as of a moment later than the call's authentication
**See:** auth.md#an-agents-call-sends-its-side-effect-writes-only-when-a-row-it-has-read-says-one-is-due — 90147887-ab10-465a-a60f-1e809a7d605e — as of 2026-12-11

`_present` reads the live session's `supervisor` (§15.11) with its id, harness, model and
`last_seen_at`, and keeps it on the caller (`Caller.supervisor`). The events read and wait take
whether the session is supervised from there; before, `read_events` sent a SELECT of
`agent_session` of its own for it on every call but the head. A bridge's read for an agent
(`for`, `Maity-For`) is still never supervised: the runner supervises the bridge's session, not
the agent it reads for.

**Reason:** one statement less on every events call, the hub's most frequent request. The column
is written only by the resume that opens the session (`me_session`) and never changed, so the
value authentication read is the one the route would read in its own transaction.

**Rejected alternative:** keeping the route's own read, the state before: correct, and the
statement this removes. Other options: unknown.

## A pending account's session is never in good standing: the code follows the contract, and every reader is handed the account's status

**Id:** 895b4357-e9aa-4451-b7b5-fddd607afce8
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-ke9b6sc5cjfm (item 3 of tsk-fr6hmpdabmgr, a finding of the sign-in clean-up); the maintainer's decision, relayed by the project's lead, 2026-12-06; docs/api.md §2.7.5, §2.6.5; implementation session, 2026-12-06; `sessions.good_standing`, `caller.account_status_of`; `hub/tests/test_pending_good_standing.py`; the owner's decision on a request of card tsk-darqt21f0fpc (finding 3), 2026-12-07, for the first update; the owner's decision on request req-ahwa4wtmbyc3 (the same card, findings 1 and 4), 2026-12-09, for the second update; the owner's decision on request req-9jxp7eqnyktq (the same card, finding 2), 2026-12-09, for the last
**See:** auth.md#a-pending-account-is-confined-in-one-place-and-registration-waits-for-the-operators-account — 3018018e-1537-40d7-afef-661e68fdad90 — as of 2026-12-06
**Revisit when:** a way of signing in other than the password, the sign-in link by mail and the reset of a forgotten password aside, comes to work for a pending account, a call that needs good standing is added to `deps.PENDING_MAY`, a way is found that makes a pending session one in good standing, or an account can go from `active` back to `pending`

The contract said from the start that a session of an account that waits for approval is
never in good standing, however it was made (§2.7.5, an exception to §2.6.5's password
rule). The code did not: `sessions.good_standing` looked at the session alone, so the
password of the registration put a pending account's sessions in good standing. Since
2026-12-06 `good_standing` takes the account's status as a required keyword argument
(`account_status`) and answers false for `pending`; `sessions.view`, `sessions.refusal`,
`routes.auth.confirm`, `routes.auth.end_other_sessions`, `listing.mark` and
`listing.refusal` pass it on. A route takes the
status from `caller.account_status_of`: what authentication read with the session on this
call, else the account's row. Nothing is stored with a session, so an approval holds from
the account's next call on. The check itself is "not `active`" rather than "is `pending`":
the two statuses are all there are today, and a status added later then fails closed, with
no good standing until the rule names it (a reviewer's observation on the pull request,
decided by the project's lead on 2026-12-07).

**Confirmed (the maintainer's decision, 2026-12-06):** the code follows the contract, §2.7.5
stays as it is, and the change only narrows.

**Inferred (this implementation's reasons, nobody asked for them):**

- *A required keyword rather than a second function or a column on the row.* A caller that
  forgets the status is a type error (`mypy` found the four test files that called the old
  signature), where a default or an attribute read from whatever row was passed would have
  answered as before, silently, for the forgotten reader.
- *Every reader narrowed, not only the ones a pending session reaches.* The confinement
  (`deps._confine_pending`, the entry cited above) already refuses a pending account every
  call that needs good standing except ending a session, with `account_pending`. The checks
  behind it (confirming a sign-in, a held address change, a mail path, an address-change
  alert, restricted text, an invitation, the second factor's proof without a password)
  answer `not_in_good_standing` for a pending account as well, so a call added to
  `PENDING_MAY` later does not bring good standing with it.
- *What "only narrows" rests on.* The target of an end is not in good standing either
  while the account waits, so by §2.6.5 a pending session that is an hour old ends any
  other. That is wider than before only for a pending session not made by password ending
  one that was, and no such session exists: the sign-in link is refused for an account that
  is not `active` (`email_sign_in._eligible`), a device code by the confinement, and no
  account goes back to `pending`. What a pending account loses is ending an older session
  from one younger than an hour (`session_too_new`; `end-others` leaves them). Signing out,
  ending a newer session and the password change, which ends every other session without
  asking for good standing, are as they were.

**Rejected alternative:** changing §2.7.5 to say what the code did (a pending account's
password session is in good standing). Rejected by the maintainer's decision above; the
reason given was that the contract stays and the code implements it.

**Updated 2026-12-07 (tsk-darqt21f0fpc, finding 3; the owner's decision on a request of that
card, 2026-12-07):** `deps.PENDING_MAY` gained `POST /auth/second-factor/verify` and `POST
/auth/second-factor/email`, and §2.7.5 names them under "What it may do", so this entry's
"Revisit when" was read again. Why: where the mail is the second factor (§2.8.8) every new
session of every human owes that step, a pending account's too, and the confinement refused
both calls. A pending person who signed in again could then not finish and was locked out
until the approval, and the password change §2.7.5 allows asked for a step-up that could not
be given. What was decided above holds unchanged. Neither call needs good standing, and
neither gives any: the verify makes the restricted session the first factor would have made
(§2.8.2), the mail factor gives no good standing to any account, and `good_standing` still
answers false for every session of an account that is not `active`. The session keeps the
first factor's method, so "no such session exists" above still holds.
`hub/tests/test_pending_good_standing.py` ("the mailed code", "the mailed link", "the mail
sent again", "the step-up by mail") and the two entries in `hub/tests/test_permitted_calls.py`
pin it. Alternatives named in the finding and not chosen: letting a session through the
pending confinement only while it owes its second step (the password change's step-up would
have stayed refused), and asking no second factor of a pending account (it would take a case
out of §2.8.8's rule for every human). Why the owner chose this one over them beyond that:
unknown.

**Updated 2026-12-09 (tsk-darqt21f0fpc, findings 1 and 4; the owner's decision, request
req-ahwa4wtmbyc3, variant B):** the sign-in link by mail and the reset of a forgotten password
now also work for an account that waits for approval. `email_sign_in._eligible` admits `active`
and `pending`, and `password_reset._active` does the same, so the contract is followed as
written (§2.7.5 names the link as a way into a pending account, §2.10 asks only that the account
is "not disabled"). A suspended account (§16.8) and any other status still get neither mail, and
a link or a reset token of an account disabled since dies as before. Why: whoever mistyped
something at registration gets back in through the mailbox they already proved, and a pending
person who forgot the password otherwise had no way in until the approval. The session a link or
a code makes is the restricted pending session the password makes: the same confinement
(`deps.PENDING_MAY`), never good standing, the method `email_link` or `email_code`; a reset signs
nobody in, and the password login after it gives the same pending session. This entry's
"Revisit when" was read again: its first condition now holds, and the decision above is
unchanged, since `good_standing` still answers false for every session of an account that is not
`active`. One reading above no longer holds: "no such session exists" (a pending session not
made by password ending one that was) is now possible, since a mail-link session of a pending
account is one. The target of an end is not in good standing either, so by §2.6.5 such a session
an hour old can end the account's older password sessions, and a younger one cannot end an
older target. Nothing else of that rule moved, and the password change still needs the current
password. A suspension now also voids the account's open reset links, so a link asked for before
it stays dead after it is lifted (reports.md, a62e70ef).
`hub/tests/test_pending_mail_ways_in.py` pins it: the mail goes out, the link, the code and the
reset lead to a pending session, `GET /me` still shows `pending` and the session is not in good
standing, and a disabled account (suspended, or any status other than the two) gets neither mail
and its earlier link dies. Alternative named in the findings and not chosen: dropping the mail
link from §2.7.5 and saying "active" in §2.6.3 and §2.10 (variant A). Why the owner chose B
beyond the reason above: unknown.

**Updated 2026-12-09 (tsk-darqt21f0fpc, finding 2; the owner's decision, request
req-9jxp7eqnyktq, variant A):** the contract's reason why a pending account may not use device
codes is corrected, and nothing in the code changes. §2.7.5 said "creating or approving one needs
a session in good standing, and a pending session is never in good standing", which read as if
good standing were required for device codes and would wrongly bar an approved account signed in
by a mail link. No device-code route reads good standing; a pending session is refused on all five
`/auth/device-codes` calls by the confinement (`deps._confine_pending`, the entry cited above)
before the route runs. §2.7.5 now gives the reason: the account is not approved yet. An approved
account after a mail-link sign-in may still create and approve device codes, as before; §2.6.5
already assumes it ("a device code it approves"), and approving keeps §2.8.4's step-up where the
human is enrolled. The sentence that a pending session is never in good standing stays. The
decision above holds unchanged. `hub/tests/test_pending_device_codes.py` pins both cases: a
pending session is refused creating and approving (and the other three calls on a code) with
`account_pending`, and a mail-link session of an approved account, listed not in good standing,
creates a code, approves it and the new device completes. Alternative named in the finding and not
chosen: requiring good standing for device codes for everyone (variant B), which would change
behaviour for every mail-link session and cut against §2.6.5's design of making a mail sign-in
visible rather than stopping it (sign-in.md, 7865693c). Why the owner chose A beyond that:
unknown.

## A presented session cookie is read in one place: `presented_hash` names the session, `live_session_row` finds a live one

**Id:** 34ffba50-4c65-415e-88b2-c5d696c75a0f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-ftmhm1b15nek (finding of audit round 4, tsk-hgnbapyw7hnh, kind duplication) and the lead's order of 2026-12-07 (no change of any answer); code reading at e0f769a9; `hub/tests/test_presented_session.py`
**See:** auth.md#a-calls-side-effects-commit-before-the-endpoint-runs-in-their-own-transaction — d9800cc1-6d12-481a-a039-f389d758b11b — as of 2026-12-07
**Revisit when:** a place needs the live row of a session together with its human in one statement (`_cookie` and `access._session_human` join today), a cookie value gets another shape than an ASCII id, or a place that reads a presented value must tell "empty" from "absent"

A non-ASCII `maity_session` value names no session (#2040: `session_id_hash` encodes ASCII only
and would raise, a 500 for a value any browser can send). That guard was written at every
reader of a presented value, and the lookup of the live row twice. `auth.caller.presented_hash`
is now the one reader: it answers the hash, or `None` for an absent, empty or non-ASCII value,
and `_cookie`, `has_live_session`, `routes.auth.end_presented`, `email_sign_in._anonymous` and
`access._session_human` all take it. A new reader of a presented value takes its hash there,
not from `session_id_hash`.

`auth.caller.live_session_row(conn, value)` is the live-row lookup `has_live_session` takes:
the `human_session` row of a value that is not ended and `session_alive`, else `None`. The
places answer differently and kept their answers; the helper is cut so that none of them
changes:

- It does not look at the account. `has_live_session` asks whether the human is deleted after
  it. `email_sign_in._anonymous` does not ask that and holds a call with a session of a deleted
  account to its CSRF token, as before.
- `email_sign_in._anonymous` does not use it (review of #2530, Codex 293506 and Google 293520;
  the lead's order 293521). It runs before the IP limit of three public sign-in calls
  (`POST /auth/email-code`, `POST /auth/password-reset/check` and `/complete`). Handing it the
  helper meant connecting first and asking the helper after, so every cookieless, empty or
  non-ASCII request took a pool connection (with `pool_pre_ping`) before that limit, and the
  expiry was judged while the connection was held. It now takes `presented_hash` and returns
  before any connection when that is `None`; for a value that names a session it reads the row,
  gives the connection back and then judges `ended_at` and `session_alive`, the order it had
  before this change. Two tests pin it: the connections `_anonymous` takes, and the order of
  the connection's return and the clock read.
- `end_presented` does not use it. A login ends the session its browser presents even when it
  has expired but was never ended (the record says it ended by `logout`); a live-row lookup
  there would leave that row open. It takes only the hash.
- `_cookie` and `access._session_human` take only the hash: each joins the session with its
  human in one statement for its own reason (`_live_session`, tsk-6srccd2r1h62; the gate's
  single read).

**Reason:** a fifth reader that forgot the guard would raise on a non-ASCII value, in code that
decides who a caller is; one function is where that is read and tested once.

**Rejected alternative:** one `live_session_row` for all five places with a flag for the
account check: the flag would have moved the deleted-account question into a shared function
whose whole point is that its answer does not depend on the caller. Not chosen for
`end_presented` for the reason above.

An empty cookie in `_cookie` and `access._session_human` is an intended improvement, not a
restored read (the lead's ruling, 293521): `presented_hash` is `None` for it, so both refuse
before their joined query, one statement fewer with the same refusal.
`hub/tests/test_presented_session.py` pins that statement count.

`hub/tests/test_presented_session.py` pins each place's answer for a live, ended, expired and
deleted-account session and for an unknown, non-ASCII, empty and absent value.

## A provider's flow is a row keyed by its cookie's hash, used up by one conditional update before the provider is asked

**Id:** 759359dd-6421-484f-9062-7bcd477c8ff4
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-0w4vqp95bmfr, part 1 (the lead's go on the cut, 2026-12-12); docs/api.md §2.11.2, §2.11.6; `auth/oauth_flows.py`, `routes/oauth.py`; `hub/tests/test_oauth_sign_in.py`
**Revisit when:** several replicas show flows piling up between starts, or a third flow purpose is added
**See:** auth.md#the-forges-setup-callback-is-the-one-cross-site-cookie-call-and-only-as-a-top-level-navigation — e3a7c1d5-4b62-4f09-9a8e-2c6d1f7b5034 — as of 2026-12-12

`oauth_flow` is keyed by the `sha256` of the flow cookie `maity_oauth`, so "one flow per
browser" is the primary key: a new `start` deletes the row the presented cookie names before it
inserts its own. `COOKIE_PATH` is `/api/v1` (widened from `/api/v1/auth/oauth` in #2854) so
browsers send `maity_oauth` to both `POST /api/v1/auth/oauth/{provider}/start` and
`POST /api/v1/me/identities/{provider}/start`, retiring the previous flow across both flow
types. Since the round-2 review of #2854 (2026-12-25), both start responses and every callback that
consumed a flow also send `maity_oauth` with `Max-Age=0` on the old path `/api/v1/auth/oauth`
(`LEGACY_COOKIE_PATH`). A browser that started a flow before the upgrade still holds its cookie
there for up to 10 minutes. `POST /api/v1/me/identities/{provider}/start` never receives that
cookie, so it cannot retire the old flow by the presented cookie, and setting or clearing the
cookie on `/api/v1` leaves a cookie on the narrower path untouched, so without this the old
sign-in stayed usable until it expired. A callback that consumed nothing clears neither path, as
it leaves the flow. The old cookie goes away on its own within 10 minutes, so the expiry is only
needed while browsers from before the upgrade can still hold it; it is harmless afterwards.
The callback's checks are one `UPDATE … SET used_at` whose `WHERE` holds the
cookie's hash, the `state`'s hash, the provider, the purpose, `used_at IS NULL` and
`expires_at > now`, in a transaction of its own committed before any other query parameter is
read and before the provider is asked; a row count of 1 is the only way past. The callback
also takes `CROSS_SITE_NAVIGATIONS` (one more entry, `GET /auth/oauth/{provider}/callback`),
checked by the route itself, since it authenticates nobody; a raw path with a `%` is no
navigation of that list, and the route takes only its own path spelled exactly (the second
review of #2616: `git%68ub` matched the template's `[^/]+`). `consume` passes `sign_in` flows unconditionally and `link` flows only when
`flow.session_hash` matches the presented live session cookie's hash, inside the same
consuming conditional `UPDATE`, so a callback from another session or browser fails before the
flow is used and leaves both the flow and its cookie untouched (card tsk-442pn7s8vd3n,
2026-12-25). Expired flows are deleted
by the next `start` or callback (one set-based `DELETE`), not by a sweep.

**Reason:** one statement is the check and the consumption at once: of two callbacks with the
same flow one gets the row, and a callback that fails any part of it writes nothing, so a
navigation another site forces with a made-up `state` neither uses nor ends the human's flow
(§2.11.2). A flow holds no personal data (a verifier and a nonce, worthless without the
provider's `code`), so it may outlive its expiry until the next sign-in of anyone; a worker for
it would be a sweep loop for rows that are dead by their `WHERE` already.

**Rejected alternatives:**
- Keying the flow by `state`, the cookie a column: the cookie would be a second lookup, and a
  forged `state` would find a row before the cookie refused it.
- A `SELECT` and then an `UPDATE` by key: two callbacks could both read the row unused.
- Deleting the flow on use instead of marking it: the contract names the conditional update
  from unused to used; the row goes at its expiry either way.
- A sweep worker for expired flows: see the reason above.

## The sign-in's provider calls: one transport each, no budget source, the GitLab endpoints pinned, the ID token checked by hand

**Id:** e8a52d5a-d1d2-4a17-8087-b82e62f58aff
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-0w4vqp95bmfr, part 1; docs/api.md §2.11.1, §2.11.2, §11.1; `auth/oauth_providers.py`; the first and second reviews of #2616 (2026-12-12)
**Revisit when:** self-hosted GitLab sign-in is taken up, GitHub offers OpenID Connect for sign-in, or a JWT library joins the hub's dependencies for another reason
**See:** probe.md#one-transport-to-github-and-every-call-of-the-api-counts-against-its-sources-budget — ca19bd24-dbe1-410e-a90b-84eb94afc4e2 — as of 2026-12-12

GitHub's three calls (the code exchange on `github.com`, `GET /user`, `GET /user/emails`) go
through `forge.request`, the one transport to GitHub, with `source=None`: no budget source. The
gitlab.com reads go through `outbound.read` with `host="gitlab.com"` and `redirects=0`. The
authorization URL `start` hands out for GitLab is pinned (`https://gitlab.com/oauth/authorize`),
not read from discovery; the discovery document and the key set are read together and kept in
the process for at most an hour, a `kid` not kept reading them again at most every 5 minutes
after the last read begun, a failed one included: the attempt is taken under a lock before any
request, and one read runs at a time, a caller that waited taking what it brought (the first
review of #2616 found failed and concurrent reads unbounded). The GitHub code exchange takes
exactly `200` (`forge.request`'s opt-in `status`, which no other caller passes). The RS256 signature is verified with `cryptography` (RSA public numbers
from the JWK, PKCS #1 v1.5, SHA-256); the token's parts are decoded strictly (only the
base64url alphabet), the header only to choose the key, the claims only after the signature
(`decode_claims`, which a test watches). GitLab's `nickname` must be a non-empty string, as
GitHub's `login` must; the contract names both as the login name and every identity row keeps
one.

**Reason:**
- No budget source: a sign-in's token is used once and discarded (§2.11.2); `forge.source_of`
  would keep its digest in the process and, on PostgreSQL, in `forge_budget`, a stored trace of
  a token the contract says is never stored, for a budget no later call would read. ca19bd24
  names the code exchange as the one call without a source; the two reads with the user's token
  join it for that reason. Since 2026-12-13 the App's own exchange at linking has a source of
  its client (probe.md cac9016a); the sign-in's three calls keep none, for the reason above.
- Exactly `200`, as the contract says: the first draft let `forge.request` pass any 2xx,
  calling the difference nil in practice; the first review of #2616 held it to the contract.
  An opt-in parameter on the one transport keeps ca19bd24 and changes nothing for its other
  callers; a second GitHub transport would have broken it.
- Every error while a token's parts are read (a number past a float's range, a lone surrogate,
  JSON nested past the parser) is `Unavailable`, never a 500 past the callback's handling.
- The authorization endpoint pinned: `start` stays free of network calls, and only the two
  endpoints the hub itself calls need the discovery's check.
- By hand rather than a JWT library: the checks are the contract's list, the library would be a
  new dependency for one token, and its defaults (algorithms, `jku`, leeway) would each have to
  be turned off and tested anyway.

**Rejected alternatives:**
- `outbound.read` for GitHub too: a second transport to GitHub (ca19bd24).
- Reading the discovery at every callback: two requests to gitlab.com per sign-in for a document
  that changes rarely; the contract allows keeping the keys an hour.
- PyJWT or authlib: see the reason above.

## Until the sign-up is built, an identity no account has gets step 1's or step 2's page

**Id:** d48bebe0-0844-4c9a-8bb8-f75fc718ae41
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-0w4vqp95bmfr, part 1: the lead's cut (part 1 without sign-up, safe on its own), the order to answer an unknown identity as §2.11 does when sign-up is not offered, and the lead's decision on the card (2026-12-12) to keep this answer as built; docs/api.md §2.11.3; `routes/oauth.py` `_unknown`; `test_oauth_sign_in.py`, the test of the default settings
**Revisit when:** part 2 (the sign-up and unconfirmed accounts) lands, which builds steps 2 to 4 as the contract has them

Part 1 builds the sign-in of a linked identity and no sign-up. A callback whose identity no
account has answers step 1's page ("… has no verified address …") without a verified primary
address and step 2's page ("No Maity account uses this … account …") otherwise, whatever the
mail settings, both `404`; it stores nothing, looks up no account by address, and under a
running maintenance window answers `503 maintenance` instead (§2.11.2). No route makes a `link`
flow yet, so no callback of one reaches this code.

**Reason:** step 2 is the contract's own answer for an instance where the sign-up cannot
happen (no mail), and it discloses nothing; step 3's "this address already has an account" is a
named exception made for the sign-up, which part 1 does not offer, so it is left out with it.
The status `404` follows the dead flow's page: the contract names no status for steps 1 and 2.
Every provider is off by default and part 1 ships with none configured, so no human can reach
these pages before parts 2–4 are in.

**Rejected alternatives:**
- Step 3 already in part 1: it tells the holder of an identity that an address has an account,
  an exception the owner made for the sign-up's sake.
- The dead flow's page: it would tell a human whose provider sign-in worked to start again.

The choice was the coder's; the lead decided on the card to keep it as built.

## Unlinked identity ids are kept per human for idempotent DELETE, and unlink/sign-in check row counts

**Id:** aef2b037-3cb8-4402-8a15-1506755c5b7d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-442pn7s8vd3n, sign-in part 3 (plan approved 2026-12-25); docs/api.md §2.11.5; part-1 review (Google P3-3); `auth/identities.py`, `routes/oauth.py`, `tables.py` (`sign_in_identity_unlinked`); `hub/tests/test_oauth_identities.py`
**Revisit when:** identity rows become soft-deleted instead of deleted on unlink, or §2.11.5 drops the distinction between a caller's own unlinked id and an unknown id
**See:** auth.md#a-providers-flow-is-a-row-keyed-by-its-cookies-hash-used-up-by-one-conditional-update-before-the-provider-is-asked — 759359dd-6421-484f-9062-7bcd477c8ff4 — as of 2026-12-25

Unlinking (`DELETE /me/identities/{id}`) removes the row from `sign_in_identity` with a
conditional `DELETE` by `(id, human_id)`, checks `rowcount == 1`, and in the same
transaction records `(id, human_id, unlinked_at)` in `sign_in_identity_unlinked` before
writing `identity_unlinked`. A repeated `DELETE` of a human's own unlinked id finds it in
`sign_in_identity_unlinked` and answers `204` with no second record or mail; any unknown or
foreign id (live or unlinked) answers `404 not_found`. The table is deleted with the account
and omitted from the export as hub bookkeeping. Its migration declares `id` and `human_id` as
`String(40)`, the length of
every hub-generated id (`tables.ID`); it first said 32, which SQLite and PostgreSQL do not
report but MariaDB does, so `test_schema` failed there (CI, 2026-12-25). On the sign-in callback (`routes/oauth.py`
`_session_for`), the `UPDATE` that refreshes `sign_in_identity` likewise checks
`rowcount == 1` before ending any presented session or issuing a new one.

**Reason:** once an identity row is deleted, a repeated `DELETE` of the caller's own id cannot
be distinguished from an unknown or another human's id without keeping a record of the
unlinked id. Keeping only `(id, human_id, unlinked_at)` satisfies §2.11.5 ("idempotent for
the caller's own ids, `not_found` for any other") without retaining provider credentials,
logins, or user ids after unlink. Checking `rowcount == 1` on both the unlink `DELETE` and
the sign-in `UPDATE` (part-1 review, Google P3-3) ensures that a row removed between read and
write neither emits a duplicate `identity_unlinked` record nor completes a sign-in for an
identity that was just unlinked.

**Rejected alternatives:**
- Answering `404 not_found` on a repeated `DELETE` of the caller's own unlinked id: violates
  §2.11.5's explicit idempotency requirement for the caller's own ids.
- Soft-deleting rows in `sign_in_identity` with an `unlinked_at` column: keeps provider user
  ids and login names after unlink (against §2.11.6) and complicates the two unique
  constraints `(provider, provider_user_id)` and `(human_id, provider)` when re-linking.

## Linking locks the starting session row before the human row and re-checks liveness from the locked row

**Id:** 18085d42-f947-4641-8593-1d633556ee20
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-442pn7s8vd3n, review of #2854 (Codex 012 P2 security, 2026-12-25); `auth/identities.py` `link`, `routes/oauth.py` `_link`; `hub/tests/test_oauth_identities.py`
**Revisit when:** session revocation stops locking `human_session` before `human`, or link flows no longer commit in a separate transaction after the provider exchange
**See:** auth.md#a-providers-flow-is-a-row-keyed-by-its-cookies-hash-used-up-by-one-conditional-update-before-the-provider-is-asked — 759359dd-6421-484f-9062-7bcd477c8ff4 — as of 2026-12-25

`identities.link` resolves the session's `human_id` without locking, takes the shared
`account_lock` (`write_guard.share`), then locks and reads the `human_session` row with
`SELECT … FOR UPDATE`, re-checks `ended_at` and `session_alive` against `clock.now()` taken
under the lock, and only then locks the `human` row (`principal_locks.lock_human`) and checks
account status and `sessions.good_standing` from the locked rows. `routes/oauth.py` `_link`
wraps the transaction in `db.retrying`. In `routes/oauth.py` `_session_for`,
`principal_locks.lock_human` is likewise taken right after `write_guard.share` and before
updating `sign_in_identity` (Google review of #2854, 2026-12-25), matching `identities.unlink`
(`account_lock` shared -> `human` exclusive -> `sign_in_identity` exclusive) so concurrent
OAuth sign-in and unlink cannot AB/BA deadlock on PostgreSQL or MariaDB.

**Reason:** checking session liveness before acquiring locks lets a session revoked while the
callback waits on locks still authorise a lasting identity link from the stale snapshot.
Locking `human_session` `FOR UPDATE` serialises the final liveness check with
`sessions.end_where` (logout, session revocation, end-others, suspension), which updates
`human_session` before `records.session_ended` locks `human`. Matching that order avoids
deadlocks with ordinary revocation, while `db.retrying` handles the rare deadlock against
`change_password` or `password_reset` (which update `human` before calling
`sessions.end_where`).

**Rejected alternatives:**
- Checking `human_session` before `write_guard.share` and `lock_human`: leaves a race where a
  session revoked while waiting for the locks still links an identity.
- Locking `human` before `human_session`: inverts the lock order of `sessions.end_where` ->
  `records.session_ended` and can deadlock with concurrent logout or session revocation on
  PostgreSQL.
