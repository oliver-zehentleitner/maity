# Sign-in

## Humans may sign in without a password — a device code approved on a signed-in device, or a link by mail — and no agent credential yields a human session

**Id:** ce4670d6-650f-4cac-9a44-a1b28797f333
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** the maintainer's request and decision, 2026-10-22 (a magic-link or code login for the phone; SMS codes and an OAuth-only login rejected, OAuth through a forge a later design of its own); contract in `docs/api.md` §2.6
**Revisit when:** the OAuth design (GitHub, GitLab) is taken up, or a sign-in method is found to grant a session without the approval or the mailbox it is meant to require, or the mailbox it requires is found to be held by an agent in practice more often than the per-human switch can cover

Besides the password, which stays, a human signs in two more ways. A
**device code**: a human signed in on one device asks the dashboard for
a short code and a QR of it, enters it on the new device, and the
signed-in device approves the new one after seeing its browser and
address; only then does the new device get a session of its own. A
**sign-in link by mail**, offered only when the instance's mail is set
up and the human has a verified address: the link signs in the browser
that opens it, behind a page with a button, and a six-digit code in the
same mail signs in the browser that asked for it. Both are single use
and short-lived (5 and 15 minutes), rate-limited, switchable per method
by the instance admin (the mail link also by each human for their own
account). Every new session, whichever the method, shows up in the
human's session list. The list offers End for each other active
session where the ending rule allows it: a session not in good standing
cannot end one in good standing, nor, in its first hour, an older one
(the good-standing entry below). A sign-in by mail also
shows a security banner in the human's other sessions while it is not
in good standing and it, or a session it approved, is still active. And
every new session sends a security mail to the human's verified
address, at once by default; the human may move that mail into a digest
or turn it off, and without a verified address or instance mail there
is none. A new session is not in the notifications list. The new device
learns which account it joins only after the approval. The hub refuses
every agent and runner credential on these endpoints; it cannot refuse
an agent that calls them without one, and for the mail link that limit is stated rather than claimed away (next
entry).

Which parts are confirmed and which are inferred: the two methods, the
password staying, and the rejected alternatives are the maintainer's.
The reasons below and the safety rules — the approval on the signed-in
device, the button page, the code bound to the asking browser, the
uniform answer for unknown addresses — are this contract's proposal,
written for the maintainer to confirm on the pull request.

**Reason:** typing a 12-character password on a phone is the friction
the maintainer named. The device code reuses the device the human is
already signed in on as the second factor, so it needs no mail, no
phone number and nothing outside the hub; the approval step means a
code that leaked (read over a shoulder, from a screenshot) grants
nothing unless the signed-in human also says yes to that exact device.
The mail link covers the case where no device is signed in, and rests
on the mail setup and verified addresses the notifications contract
introduces instead of adding a second mail path. A `GET` never signs in
because mail scanners open links before the human does.

**Rejected alternatives:**
- SMS codes: the hub would need a paid SMS gateway and would store
  phone numbers it has no other use for, and SMS codes are open to SIM
  swapping (reason inferred).
- Third-party OAuth as the only passwordless way: a self-hosted
  instance would depend on an outside provider to let its humans in,
  and not every human of an instance has an account there (reason
  inferred). OAuth through GitHub or GitLab is not rejected as such; it
  is a separate design for later.

## A sign-in link is only as strong as the mailbox — the hub says so, and makes a mail sign-in visible instead of claiming to stop it

**Id:** 7865693c-fe02-4df8-ac9e-ebb1bbf8cf20
**Type:** decision
**Type:** constraint
**Status:** active
**Evidence:** inferred
**Source:** security reviews of the sign-in contract and the contract owner's rulings on them (four rounds), 2026-10-22 and 2026-10-23; contract in `docs/api.md` §2.3 and §2.6.3–§2.6.5
**Revisit when:** the hub gains a way to tell an agent from a browser on an unauthenticated call, or the mail link is made weaker than a full session
**See:** sign-in.md#humans-may-sign-in-without-a-password--a-device-code-approved-on-a-signed-in-device-or-a-link-by-mail--and-no-agent-credential-yields-a-human-session — ce4670d6-650f-4cac-9a44-a1b28797f333 — as of 2026-10-22

The humans-only rule is enforced against agent and runner credentials.
The sign-in endpoints are unauthenticated, and an agent that leaves its
credential out looks like a browser; an agent that can read its human's
mail (a mail connector is common for personal agents) can request a
sign-in link and use it. The hub cannot stop that, and the contract
says so in §2.3 instead of promising it. What the hub does: sign-in by
mail is a per-human switch, on by default and switchable off in the
account, with the advice to switch it off when an agent can read the
mailbox; every mail sign-in, whatever browser it comes from, appears at
once as a banner with a one-click "End this session" in every other
session of the human, and only a session that existed before that
sign-in (and is itself signed in by password or already confirmed) can
mark it read, explicitly and one by one, never by "mark all read" or
by age — it stays unread until such a session reads it or its record
expires; a session is in good standing once signed in by password or
by a completed registration, once its sign-in was confirmed, or once it
completed a TOTP or recovery-code check; a session in good standing may end
any other, one not in good standing never ends one in good standing
and, in its first hour, no older session at all;
(Since 2026-11-02 reading an alert no longer confirms a sign-in:
"This was me" is its own call, good standing follows from it, and
"mark all read" may include security alerts after a confirm —
notifications.md, d01ba62b-7acc-471c-b8d0-65c6d60209cc. Since 2026-11-04
a sign-in is no notification at all; the banner, the mail and "This was
me" stay — notifications.md, feb34f93-e450-4c29-abc2-b525f20e7bb7.)
changing the verified address needs the account password in the same
request, or, for a human without a password, approval from a session
in good standing at least a day old for exactly the change it was
shown (only such a session may also reject or replace a held change),
and tells the
old address; sign-in mails, which
anyone can trigger, have a cap of their own, and security alerts have a
budget that queues instead of dropping.

The decision is the contract owner's rulings (four rounds); the reasons
below are this contract's reading of them.

**Reason:** an overclaimed invariant is worse than a stated limit — an
operator who believes the hub keeps agents out of human sessions makes
choices on that belief. The banner answers the specific weakness that
the mail warning of a new sign-in lands in the same mailbox the agent
reads and can delete; the dashboard is a channel the agent does not
control. It holds only if the obtained session can neither dismiss it
— itself or through a second session it makes — nor end the sessions
that show it, hence the read rule and the rules on ending sessions.
Those rules hang on good standing rather than on age because an age
rule alone turns against the human: an intruding session older than
an hour could end every session, and the human's fresh password
session, being the younger, could not end it. The password
is the one factor neither a mailbox nor a moment at an unlocked
dashboard provides, so it, and not the age or method of a session,
guards the address.

**Rejected alternatives:**
- Sign-in by mail off by default: the maintainer decided it is on by
  default (2026-10-22); the per-human switch carries the choice.
- Making a mail sign-in a weaker session until it is re-confirmed by
  password or a device approval: offered by the review, not chosen in
  the ruling; reason not recorded (unknown).
- A sign-in within the last 10 minutes as the condition for changing
  the address (the first round): a device-code session approved on an
  unlocked dashboard, and any mail-link session, is fresh by
  definition, so the condition stopped neither case it was meant for.
- A pure age rule for ending sessions — no session younger than an hour
  ends an older one (the second round): it locked the human out once
  the intruding session was an hour old.
- Letting "mark all read" mark sign-in alerts: one tidy-up of the bell
  would have confirmed an intruding session and given it good standing.
  That held while reading confirmed; since 2026-11-02 confirming is a
  call of its own and "mark all read" may include them after a confirm
  (notifications.md, d01ba62b-7acc-471c-b8d0-65c6d60209cc).
- Alerting only mail sign-ins from a browser without the device cookie
  (the first round): the cookie a first mail sign-in leaves behind made
  the next one from the same place silent.

## A device-code approval uses number matching and shows what the hub observed

**Id:** 4af71207-7635-46b1-a943-72575a7e13dc
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** security review of the sign-in contract and the contract owner's ruling on it, 2026-10-22; contract in `docs/api.md` §2.6.2
**Revisit when:** a GeoIP database is added (the dialog would then show an approximate location), or approvals are found to be given without reading the number
**See:** sign-in.md#humans-may-sign-in-without-a-password--a-device-code-approved-on-a-signed-in-device-or-a-link-by-mail--and-no-agent-credential-yields-a-human-session — ce4670d6-650f-4cac-9a44-a1b28797f333 — as of 2026-10-22

After a redemption the new device shows a two-digit number, the
approving screen offers three, and only the right pick approves; a
wrong pick kills the code. The dialog leads with the IP address and the
time the hub saw, and labels browser and operating system as what the
device claims.

**Reason:** a code on a shared or recorded screen can be typed first by
someone else, and a dialog that names a browser and an operating system
proves nothing, since the `User-Agent` is chosen by the caller; the
human approves the one prompt they expected. A number the human's own
phone does not show makes the wrong device visible.

**Rejected alternatives:**
- Approving after seeing the device's browser and address only (the
  first draft): the browser is chosen by the caller, and a mobile
  carrier's address means nothing to most humans.
- Hiding the code during screen sharing: the dashboard cannot detect
  screen sharing; number matching covers the case without it.

## A device code is 12 characters in three groups of four

**Id:** f74e7ab6-027b-47bc-906a-35e2e1892ec6
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision, 2026-10-27; contract in `docs/api.md` §2.6.2
**Revisit when:** codes are typed wrong noticeably more often than before, or a sign-in method without number matching is added
**See:** sign-in.md#a-device-code-approval-uses-number-matching-and-shows-what-the-hub-observed — 4af71207-7635-46b1-a943-72575a7e13dc — as of 2026-10-27

The code shown for "Sign in another device" is 12 characters of
Crockford's base32 (60 bits), shown as `XXXX-XXXX-XXXX`, instead of 8
(40 bits, `XXXX-XXXX`).

**Reason:** the maintainer found eight characters too short to trust at
a glance. The code was already safe against guessing — short-lived,
rate-limited, and useless without the approval and number matching on
the signed-in device — so the length is for the confidence a human
puts in it, kept at a length a phone user still types.

**Rejected alternatives:**
- Keeping 8 characters: technically sufficient, but did not read as
  strong enough.
- 24 characters (six groups): the maintainer's first ask; dropped in
  favour of three groups because six are tedious to type on a phone,
  where the QR code is not always usable.

## A mailed code is six digits without a space, so a double-click selects it

**Id:** 353d4bce-e52b-4fde-9ab4-cbb486555296
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request of 2026-11-10 (the code in the second-factor mail has a space, which breaks copying it with a double-click), card tsk-x518vbkcxwvj; contract in `docs/api.md` §2.6.3
**Revisit when:** humans are seen mistyping mailed codes noticeably more often, or a mail shows a code longer than six digits

The three mails that carry a code (the sign-in link's alternative code,
mail as the second factor, and the mail that confirms mail as the second
factor) write it as `482913`, not `482 913`.

**Reason:** a double-click selects one word, and the space split the
code into two, so copying it took a drag or two copies. Six digits read
well enough without a group break.

**Rejected alternatives:**
- Keeping `482 913`: easier to read aloud, but not selectable with a
  double-click. Why the space was chosen originally is not recorded.

## Registration verifies the address before an account exists

**Id:** f592cf44-de6c-4eca-b83f-7c4125729373
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the maintainer's direction in the project chat, 2026-10-23, recorded in `scope.md`; contract in `docs/api.md` §2.7 and §16.4
**Revisit when:** a registration path is added that verifies the address elsewhere (OAuth with a provider's verified address), or pending registrations are found to be abused as stored state
**See:** scope.md#one-codebase-three-ways-to-run-it-alone-at-home-a-teams-own-instance-and-an-open-hosted-instance — 930cc491-24f2-4dbe-94b6-b5b49e7e2fb2 — as of 2026-10-23

`POST /auth/register` creates no account. It stores a pending
registration for at most 24 hours and mails a signed link; the account
is made only when the link is followed and completed. The checks that
look at no account come first: without mail the hub refuses every
registration, and an invalid or rate-limited request is refused. Every
request past them gets the same `202`, whether or not the address has
an account; only the mail differs. Registration is `closed` by default, and opening it
needs mail.
(Since 2026-12-11, a sign-up through GitHub or GitLab under `open` makes
an account at once. The account is unconfirmed and limited until the
hub's mail is confirmed, and it is deleted after 7 days if it never is.
An address that already has an account gets a "sign in and link" answer
instead of the uniform one. Both are the owner's decisions and named
exceptions to this entry: sign-in.md, 045bff96-74b4-4d00-8025-f3359f4a7cdd.
This entry is in review because its Revisit-when, a registration path
that verifies the address elsewhere, has fired.)

**Reason:** the maintainer's direction names it — on a team's own
instance the address is verified before an account exists. An
allowlist by domain means nothing if the account exists before anyone
proved the address, and an open instance must not hand accounts to
addresses nobody controls. Making no account before the proof also
keeps handles and rows free of squatters and leaves nothing to clean up.

**Rejected alternatives** (weighed while writing the contract; the
maintainer's direction settled the choice, not each reason):
- An account at once, unusable until verified: every request with any
  address would leave a row and could take a handle, and the
  anti-enumeration answer would have to cover a half-made account too.
- An account usable at once, verified later: defeats the allowlist and
  gives an open instance accounts for addresses nobody controls.
- Completing only in the browser that registered (a pending cookie):
  breaks reading the mail on another device; asking again for the
  password chosen at registration proves the same person instead.

## A second factor for humans starts with TOTP and recovery codes, asked after every first factor; passkeys come later

**Id:** 3ec96221-b8f8-49d4-951f-9cbc9fc39d91
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's go on the two-factor sketch and his acceptance of the contract's seven proposed defaults, both 2026-10-25; the contract arbiter's rulings and two review rounds the same day; contract in `docs/api.md` §2.8
**Revisit when:** passkeys (WebAuthn) are taken up, a human CLI login is added, or the second factor is found to be skipped by a sign-in method or by a call that should have asked for it
**See:** sign-in.md#a-sign-in-link-is-only-as-strong-as-the-mailbox--the-hub-says-so-and-makes-a-mail-sign-in-visible-instead-of-claiming-to-stop-it — 7865693c-fe02-4df8-ac9e-ebb1bbf8cf20 — as of 2026-10-25

An enrolled human gives a six-digit code from an authenticator app, or
one of ten single-use recovery codes, after the first factor of every
new session — password, device code or mail link alike — and again
before a short list of sensitive calls (address and password changes,
changes of the factor itself, minting a credential, instance settings).
The instance setting takes `off`, `optional`, `required_admins` or
`email`; a
lost factor is reset by the instance admin only when the human confirms
it by mail, or by the operator on the server.

Which parts are confirmed and which are inferred: the factor types, the
three policy values, step-up, agents being unaffected and passkeys
later are the maintainer's go; asking after every first factor, the
device code included, `optional` as the default, the admin reset with
proof by mail and the operator command, good standing after the factor,
the step-up list and window and the limits are defaults this contract
proposed and the maintainer accepted. Every account may enrol, with or
without a password (the arbiter's ruling; the go had named password
accounts). The proof for enrolling, turning the factor off and new
recovery codes is the password re-given within 10 minutes, or, for an
account without one, a session in good standing at least 24 hours old
(the arbiter's ruling after the second review round). The reasons below
are this contract's reading.

**Reason:** TOTP needs nothing from the browser or the operating
system and nothing outside the hub — no relying-party binding to a host
name that a self-hosted instance may change, no SMS gateway — so it
works on every device a human uses with the dashboard, and the
recovery codes cover the lost phone without the operator. Asking after
every first factor, not only after the password, is what closes the
limit the mail-link entry states: an agent that reads its human's
mailbox can obtain a sign-in link, but not the code from the human's
app. The reset needs the human's mailbox as well as the admin so that
neither alone removes a human's second factor.

The proof keeps a fresh session from the mailbox out of enrolment:
otherwise temporary access to the mailbox would install a factor of its
holder's choosing, which gives good standing at the next sign-in and
with it the power to end the human's trusted sessions — and on a
password account would lock out the human who holds the password.
How an account without a password first gains good standing, and so
enrols for the first time, is left to the accounts design (pending): no
such account can exist yet (registration and `maity-hub owner create`
both set a password).

**Rejected alternatives:**
- SMS codes: a paid gateway, stored phone numbers the hub has no other
  use for, and SIM swapping (as in the passwordless entry).
- Any first factor given in the last 10 minutes as the proof (the
  arbiter's first ruling): a fresh mailbox session could then enrol and
  gain standing through its own factor.
- A factor enrolled outside good standing that stays "unconfirmed" and
  gives no standing until a trusted session confirms it (proposed in
  the second review round): the arbiter chose the 24-hour guard
  instead, which keeps such a factor from being installed at all; an
  account without a trusted session that old waits.
- An exception letting a passwordless human with no session in good
  standing enrol from the session at hand (offered after the third
  round, first for `required_admins`, then generally): before the first
  enrolment such an account never has a session in good standing, so
  one stolen sign-in mail could enrol a factor, reach good standing
  with it, lock the human out and, after 24 hours, move the address;
  withdrawn by the arbiter after the final review.
- Accepting that a mailbox session enrols a factor that gives standing:
  it turns the stated mailbox limit into a takeover of the trusted
  sessions.
- A code by mail as the second factor: mail is already a first factor
  (§2.6.3), so for a mail sign-in both factors would be the same
  mailbox.
- Passkeys first: not rejected, scheduled as the second stage in the
  maintainer's go; TOTP comes first because it has no browser or host
  dependency (reason inferred).
- Asking only after the password, leaving the device code and the mail
  link as they are: the mail link would stay a way around the factor
  (reason inferred). The device code was a close call, since its
  approval already comes from a signed-in device; the maintainer
  accepted asking after it too.

## An instance may make mail the second factor for everyone; then the sign-in link is off as a first factor

**Id:** 04a233ef-5d92-43f3-a3b6-0421171027f8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request on 2026-10-31 (a magic link by mail after every sign-in, switched on in the instance settings) and his go the same day on five proposed defaults; contract in `docs/api.md` §2.8.8
**Revisit when:** passkeys arrive and could replace mail as the factor for everyone, or mail outages lock humans out in practice
**See:** sign-in.md#a-second-factor-for-humans-starts-with-totp-and-recovery-codes-asked-after-every-first-factor-passkeys-come-later — 3ec96221-b8f8-49d4-951f-9cbc9fc39d91 — as of 2026-10-31

The setting `second_factor: email` asks every human for a second factor
at every sign-in without anyone enrolling: after the password or the
device code, the hub mails a link and a six-digit code to the verified
address, and only that completes the session. The five defaults, all
confirmed: every new session of every human; TOTP where enrolled
instead of mail; sign-in links by mail off as a first factor while it
holds; step-up by a code by mail for humans without TOTP; switchable
only with complete mail settings and a mail that arrived, with TOTP
and the environment as the way back in when mail fails.

**Reason:** TOTP protects only those who enrol; the maintainer wants a
factor for everyone on an instance without asking each human to set up
an app. Mail is what every account already has, verified at
registration. Turning the sign-in link off is what answers the earlier
entry's objection to a code by mail (both factors would be the same
mailbox): with the link off, the first factor is always the password or
a device approved on a signed-in device. The rest of the shape is this
contract's reading: the link works only in the browser that did the
first factor, so whoever holds the password cannot get the human to
complete the attacker's sign-in with a click; the switch-on mails the
admin a code, because a server accepting a test mail (§16.3) does not
show that mails arrive; a mail outage fails closed rather than falling
back to no factor.

**Rejected alternatives:**
- Mail as the second factor with the sign-in link left on: for a mail
  sign-in both factors would be one mailbox (the earlier entry's
  objection); proposed as rule 3 and confirmed.
- Mail instead of TOTP for everyone: TOTP is the stronger factor (an
  agent reading the mailbox cannot read the app); proposed as rule 2
  and confirmed.
- A link that confirms the sign-in from any device, as a device-code
  approval does: one careless click on a phone would complete a sign-in
  started by whoever holds the password (this contract's reading).
- Falling back to no second factor while mail is down: silently weaker
  than the setting promises (this contract's reading).
- The mail factor giving good standing: it is the mailbox, which good
  standing exists to distrust (§2.6.5; this contract's reading).
- Enrolling TOTP on the first factor alone when a verified address is
  lost (bounced to `disabled`, or removed): whoever holds the password
  would install their own TOTP exactly where the mail was the factor.
  Such an account fails closed and the operator lets it enrol once; only
  an account that never had a verified address enrols on the first
  factor, an accepted risk as under `required_admins` (this contract's
  reading, after review).
- `MAITY_SIGN_IN_SECOND_FACTOR=email` taking effect while the mail
  settings are incomplete: it would lock out every human without TOTP,
  the admins included; the hub refuses to start with that combination
  instead (this contract's reading, after review).


## The password signs in by the verified address; only wrong passwords count, and past the limit only known sources keep the password

**Id:** 01029c7f-2cd1-4285-b9b1-d4da3f3c48f1
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision on 2026-11-05 (sign-in hardening), with four values he set; contract in `docs/api.md` §2.1, §2.6.5, §2.7.4, §2.8.6, §2.9, §18.4
**Revisit when:** passkeys arrive, or the instance admin becomes a flag that several accounts hold (§16)
**See:** sign-in.md#an-instance-may-make-mail-the-second-factor-for-everyone-then-the-sign-in-link-is-off-as-a-first-factor — 04a233ef-5d92-43f3-a3b6-0421171027f8 — as of 2026-11-05

`POST /auth/login` takes the account's verified address instead of a
handle. Only wrong passwords count: 5 in 15 minutes per account. Past
that, for the rest of the window, the password still signs in from a
known source, an address from which the account completed a sign-in in
the last 30 days and which has itself sent fewer than 5 wrong
passwords in the window; the hub keeps a keyed fingerprint of it, not
the address. Every other source gets `unauthenticated`, with
`email_link` where the instance offers the sign-in link, and with
`password_paused` and the seconds to wait otherwise. The password
change, the re-authentication and the address change count in buckets
of their own. `maity-hub owner create` takes the address and stores it
as verified. The instance admin's verified address can be replaced but
not removed. A second-factor check takes its place in the count before
it compares the code.

**Reason:** the maintainer's decision, as hardening of the password
sign-in. A known source is defined by the account's own completed
sign-ins, so an address the account has never signed in from can never
become one, and a session waiting at the second factor makes none. The
fingerprint keeps that working after the sessions have ended, which
erase their addresses (the maintainer's choice of the two options).

**Limit:** the fingerprint is pseudonymous, not anonymous: whoever
holds the key, or without `MAITY_SECRET_KEY` a copy of the whole
database (the pepper sits there), can test a guessed source address,
and the whole IPv4 range is few enough to try. Setting, changing
or removing `MAITY_SECRET_KEY` gives every address a new fingerprint,
so every account has no known source until its next sign-in.

**Rejected alternatives (storage):**
- Only the start addresses of the account's live sessions: no new data,
  but whoever has a live session in that browser is signed in already;
  it would have helped another device on the same network only.

**Rejected alternatives:**
- Keeping the handle (or the handle or the address) at login: dropped
  by the maintainer's decision; its reasons are not recorded here.
- 3 wrong passwords in 15 minutes, as proposed: the maintainer set 5.
- A sign-in link past the limit under the second factor `email`: the
  mailbox is the second factor there and cannot be the first as well
  (as 04a233ef); such an instance behaves as one without mail.
- A command to give an existing admin account an address later
  (`owner set-email`): not needed for the existing instance; the
  warning at start is enough.
- The source of the first wrong attempt as the one that keeps the
  password: that is the address the wrong passwords come from.

## GitHub and GitLab are a linked alternative to mail and password; a new human may start with a provider alone, in an account that stays limited until the hub's mail is confirmed

**Id:** 045bff96-74b4-4d00-8025-f3359f4a7cdd
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the owner's topic of 2026-12-09 (card tsk-0w4vqp95bmfr); the owner's answers of 2026-12-11 on the ten decision points sent for the card (req-wjzm93crm2pf: points 1, 2 and 8 in the owner's words, the others as recommended), on the binding of the confirmation (req-4a00ascq5x8n) and on three follow-up points (req-gc08yn279hn1: "1A, 7 Tage, 3B"); the lead's acceptance the same day of the rules proposed for unconfirmed accounts; contract in `docs/api.md` §2.11
**Revisit when:** self-hosted GitLab sign-in is taken up; the accounts design adds accounts without a password; GitHub offers OpenID Connect for sign-in; unconfirmed accounts are seen abused within their 7 days; or a provider's own "verified" address is to stand in for the hub's mail
**See:** sign-in.md#humans-may-sign-in-without-a-password--a-device-code-approved-on-a-signed-in-device-or-a-link-by-mail--and-no-agent-credential-yields-a-human-session — ce4670d6-650f-4cac-9a44-a1b28797f333 — as of 2026-12-11
**See:** sign-in.md#registration-verifies-the-address-before-an-account-exists — f592cf44-de6c-4eca-b83f-7c4125729373 — as of 2026-12-11
**See:** sign-in.md#a-second-factor-for-humans-starts-with-totp-and-recovery-codes-asked-after-every-first-factor-passkeys-come-later — 3ec96221-b8f8-49d4-951f-9cbc9fc39d91 — as of 2026-12-11
**See:** sign-in.md#a-sign-in-link-is-only-as-strong-as-the-mailbox--the-hub-says-so-and-makes-a-mail-sign-in-visible-instead-of-claiming-to-stop-it — 7865693c-fe02-4df8-ac9e-ebb1bbf8cf20 — as of 2026-12-11

A human may sign up and sign in with github.com or gitlab.com, each off
by default, with its client secret from a Secret. Every account has an
address the hub verified and a password, so it can always sign in by
mail and password; a provider is linked as an alternative. A new human
may still start with the provider alone.

The sign-up page after the callback asks for the handle, the display
name, the password and the terms. The password signs in only once the
address is verified. Under `open` the account then exists at once, and
it is **unconfirmed**:
- its address is `pending` and reserves nothing;
- it may not reach other people or the public, or link and unlink
  providers;
- it confirms the address only from a session of its own, and the
  confirm gives no session good standing;
- its second factor works as for any account:
  - under `second_factor: email`, the mail factor goes to the
    unconfirmed address and also confirms it. A second-factor session
    may replace that address or delete the account with the password,
    so a taken or bouncing address does not hold the identity for 7
    days;
  - under `required_admins`, it may enrol TOTP with its password and
    confirm from the enrolment session;
- it is deleted after 7 days if still unconfirmed, with a reminder 24
  hours before. The handle is freed and the address is not blocked.

Under `allowlist`, and `closed` with an invitation, no account exists
before the address is proved, as in registration: there the password
chosen on the sign-up page is asked again at completion. An address that
is already another account's verified address gets "sign in and link"
on the page, and nothing is created. That is a named exception to
registration's uniform answer.

The points the owner left as recommended:
- A provider sign-in is a first factor, with TOTP or the mail factor
  after it.
- A provider session is in good standing only with TOTP or "This was
  me", and is alerted like a mail sign-in.
- Linking needs good standing, the password within 10 minutes and
  step-up.
- GitHub uses an OAuth App with `user:email` only, and GitLab uses
  OpenID Connect.
- The switch lives in the environment or the instance admin's settings,
  with the environment winning.
- The callback is the second cross-site navigation, with a `Lax` flow
  cookie, `state`, PKCE and `nonce`.

An identity is matched only by the provider's user id, never by address
or login name. No provider token outlives the callback.

Which parts are confirmed and which are inferred:
- **Confirmed (the owner's):**
  - "always an address we hold and verify" with a provider start;
  - "keine passwortlosen Konten";
  - self-hosted GitLab later;
  - the password on the first page, 7 days, and "sign in and link";
  - the points kept as recommended;
  - from the card: the providers, "not a replacement", default off, no
    takeover by address, no stored tokens.
- **Inferred:** the reasons below, and the limits of an unconfirmed
  account: the lead accepted them, and the owner did not rule on each.
  The first review round on the contract pull request (2026-12-11)
  tightened them. The confirm no longer gives good standing; the list
  of what waits covers reports, contacts, joins and runners outside its
  own projects, address edits, handle renames and being found by
  others; and the second factor's calls stay open so that no setting
  locks it out. The second round settled the rest:
  - the mail factor under `email` and the ways out of a second-factor
    session;
  - the flow cookie cleared only by a callback that consumed the flow;
  - a maintenance window keeps the sign-in of linked accounts and
    refuses sign-up and linking, as for the password and registration.

  The third round made the ways out of a `via: email` second-factor
  session complete. The password in the body suffices there, without
  re-authentication or step-up, which such a session cannot give; this
  holds only for unconfirmed accounts without TOTP. `GET /auth/session`
  also says whether the account is unconfirmed and whether its address
  was taken, without a member or an unmasked address.

  The fourth round:
  - an unconfirmed account waiting for approval reaches `POST
    /auth/reauthenticate`, so its own deletion has a proof it can give;
  - in a second-factor session the password is checked before the
    handle in `confirm`, so the deletion cannot be used to probe the
    handle.

  The Codex review (2026-12-11):
  - GitLab's missing or false `email_verified` means "no usable
    address": the identity still signs in or links, and only a sign-up
    needs the address;
  - the ID token's signature must verify with the selected key before
    any claim counts;
  - a replaced address shows the same in every case until proof;
  - a rejection mails and blocks only a proved address, since an
    unproved one may be another person's mailbox.

  The sixth round:
  - that exception reaches §2.7.5 and the retention row of §1.7;
  - every mail to an unconfirmed address (confirmation, resend,
    reminder, mail factor at sign-in, resend and step-up) is checked
    again at sending. A blocked address, or another account's verified
    one, gets no link or code, and the buckets are spent as usual, so
    the answers stay uniform;
  - a blocked address can never be confirmed, even with a link or code
    issued before the block. Without this, a throwaway address replaced
    by a blocked one would get around the registration block.

  The seventh round named each route's real answer for the suppressed
  path: `202` for the address confirmation, `200 {"mail": "sent"}` for
  the mail factor's resend, and the callback's `303` for a sign-in. A
  status that differed would itself tell what the uniform answer hides.

  So the entry's grade is inferred.

**Reason:**
- The owner wants a start that feels like "just GitHub" without ever
  giving up an address the hub verified, or a password.
- An account before the address is proved is the exception f592cf44's
  rule makes room for here. It holds only under `open`, where no
  allowlist or invitation depends on the address.
- github.com keeps an address verified after its owner has lost the
  domain. So under `allowlist` an account before the hub's mail would let
  a former member of the domain in, and a confirmation that worked in
  any browser would let a mailbox owner, or whoever a link is forwarded
  to, confirm an account whose provider way in is someone else's.
  Binding the confirmation to the account's own session, and asking the
  password again on the mail path, closes both. This is why the binding
  survived after self-hosted GitLab, its first reason, went.
- The confirm proves the mailbox, inside a session from the provider.
  Those two together are what an agent holding both the browser and the
  mailbox has, and good standing exists to distrust them (7865693c). So
  the confirm gives no standing; a later sign-in by password does, as
  for every human.
- An unconfirmed account reaches nobody else, so a throwaway provider
  account cannot use the instance against its people. The expiry and
  `max_new_accounts_per_hour` bound what it holds.
- The "sign in and link" answer tells the holder of a provider identity
  with that verified address what they almost always know already. The
  owner preferred it to a confusing empty account.
- Keeping a password on every account leaves the proofs that assume one
  as they are (enrolment, address change, unlink), and leaves accounts
  without a password to the pending accounts design (3ec96221).
- The factor after every first factor is what closes a way around it
  (3ec96221).
- Good standing stays away from a provider session because that session
  is usually a standing cookie in the same browser. One click there is
  the "moment at an unlocked dashboard", or the agent driving the
  browser, that good standing exists to distrust (7865693c). The limit
  is stated in §2.3 rather than claimed away.
- Linking adds a lasting way in, so it needs the proof that keeps a
  mailbox session from installing a factor.
- A sign-in app needs neither the GitHub App's repository reach nor its
  setup, and the probe's own reason against an OAuth App (its `repo`
  scope) does not apply to `user:email`.
- OpenID Connect binds the answer to the request (`nonce`, `aud`) with a
  narrower grant than GitLab's `read_user`.
- The callback arrives cross-site by design, as the forge setup does, so
  the `state` does what the site check does elsewhere.

**Rejected alternatives:**
- Trusting the provider's verified address with no mail of the hub's
  own: the owner requires an address the hub holds and verifies, and
  the allowlist and the address's uniqueness would rest on the
  provider.
- Mailing the address before any account exists under `open` too (this
  contract's first recommendation): the owner wants a new human to
  start with the provider alone.
- Accounts without a password made through a provider: the owner ruled
  them out ("keine passwortlosen Konten"). They would also pull the
  pending accounts design into this card, and a lost provider account
  would lock the human out.
- Setting the password in the confirmation step (proposed as B): the
  owner chose the sign-up page, so no account is without a password even
  while unconfirmed.
- Confirming the address from any browser that opens the link: a
  mailbox owner, or whoever a link is forwarded to, would confirm an
  account whose provider way in is someone else's, for an address the
  provider still shows as verified after its domain changed hands.
- A confirm that gives the session good standing as a completed
  registration does (the first draft of the rules): without the
  password it rests on the mailbox and the provider's browser alone.
- Asking the password at the confirm and giving good standing then:
  offered by the review. It is not needed, since a password sign-in
  gives the same standing once the address is verified, and it would
  add a field to a step the owner wanted light.
- Sending the sign-up through the mail-first path under `second_factor:
  email` (offered by the review): the owner wanted a start with the
  provider alone under `open`, and under `email` the mail factor that
  every sign-in waits for can carry the confirmation, so the start stays
  as it is.
- A cookie binding the mail path to the starting browser for 1 hour
  (the first draft): asking the password chosen at sign-up again proves
  the same person, as §2.7.1 does, and works on any device.
- Starting at once under `allowlist`: a former member of a listed domain
  whose provider still shows the old address as verified would get an
  account on the team's instance.
- An unconfirmed account deleted after 24 hours: the owner chose 7 days,
  with a reminder and a resend.
- Staying uniform for an address that already has an account, and making
  an empty account that can never confirm (proposed as A): the owner
  chose "sign in and link".
- Self-hosted GitLab sign-in in this change: deferred by the owner, not
  rejected. The draft gave it a sign-in list of its own, apart from the
  forge list, because every admin of a listed GitLab can make
  identities on it.
- Trusting the provider's own two-factor sign-in and skipping the hub's
  factor: the hub cannot see whether the provider asked for one.
- A provider session in good standing like a password sign-in: one click
  in a signed-in browser could end the human's trusted sessions and
  confirm others.
- Linking with step-up alone: a mailbox session of a human without TOTP
  could link its own provider account and keep it past a password
  change.
- Reusing the instance's GitHub App for sign-in: its user token acts
  within the App's repository permissions, and sign-in would depend on
  the probe's setup.
- Plain OAuth with `read_user` for GitLab: a wider grant, without
  `nonce` or `aud`.
- Keeping the flow cookie `Strict` and adding a "Continue" page after the
  callback: it adds no safety beyond `state`, PKCE and the flow cookie,
  and costs a click on every sign-in.
- Matching an identity by address or login name: an address is the
  takeover the card rules out, and a login name can be renamed and then
  taken by someone else.
- A provider sign-in replacing the password: the owner's card asks for an
  alternative; ce4670d6 already rejected an outside provider as the only
  way in for a self-hosted instance.

## A provider sign-up answers like the paths it follows: step 3 is `409 address_has_account`, the mail path `202`, and the sign-up page has a limit of its own

**Id:** 8d238784-b74f-46f8-bff1-748c424910ed
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner decision req-rn5403w6k9na, 2026-12-25 (points 1 to 3 of the part 2 proposal, card tsk-wycwxdrk1y0q, taken as proposed); contract in `docs/api.md` §2.11.3 and §2.11.7
**Revisit when:** the callback's step-3 page or the race of the `open` path changes; `POST /auth/register` answers otherwise than `202`
**See:** sign-in.md#github-and-gitlab-are-a-linked-alternative-to-mail-and-password-a-new-human-may-start-with-a-provider-alone-in-an-account-that-stays-limited-until-the-hubs-mail-is-confirmed — 045bff96-74b4-4d00-8025-f3359f4a7cdd — as of 2026-12-25

- The callback for an identity no account has answers steps 1 and 2
  with `404 not_found`, as part 1 builds them, and step 3 ("this address
  already has an account here") with `409 conflict`,
  `details.reason: address_has_account`.
- `POST /auth/oauth/signup` under `allowlist` and `closed`, and for a
  blocked address under any mode, answers `202 {"expires_in": 86400}`,
  the same in every case; the draft is used and its cookie cleared.
- `GET /auth/oauth/signup` is limited to 10 per minute per source
  address, in a bucket of its own.

**Reason:** each follows a rule that already stands, as the proposal
argued. The `POST` that loses the race under `open` shows step 3's text
with `409`, and one page keeps one status wherever it appears. The mail
path runs `POST /auth/register`'s background step 3, so it answers as
that call does (§2.7.1, step 2), which tells nothing about the address.
The sign-up page is, beside the callback, the other unauthenticated read
of the section, so it takes the callback's limit; not the login bucket,
since loading the page again is no sign-in attempt.

**Rejected alternatives:**
- No limit of its own for `GET /auth/oauth/signup`, as `GET
  /auth/session` names none: this read has no session and answers on a
  cookie alone.
- For the step-3 status and the `202`, the proposal named no other
  option beyond keeping each page's or path's existing answer;
  alternatives: unknown.

## A sign-up draft lives 10 minutes and dies with the visit; a pending registration outlives its provider being turned off

**Id:** 76500e7a-7af3-49e5-a8b2-346bf90159c6
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner decision req-rn5403w6k9na, 2026-12-25 (points 4 and 9 of the part 2 proposal, card tsk-wycwxdrk1y0q; point 9 offered as two parts, both taken); for the clause that turning the provider on again restores no link, lead ruling, seq 329079, 2026-12-25; contract in `docs/api.md` §2.1, §2.11.1, §2.11.2, §2.11.3 and §2.11.6
**Revisit when:** the sign-up page gains steps that need more than 10 minutes; a provider's switch keeps drafts across an off and on
**See:** sign-in.md#github-and-gitlab-are-a-linked-alternative-to-mail-and-password-a-new-human-may-start-with-a-provider-alone-in-an-account-that-stays-limited-until-the-hubs-mail-is-confirmed — 045bff96-74b4-4d00-8025-f3359f4a7cdd — as of 2026-12-25

- A sign-up draft and its cookie `maity_signup` live 10 minutes, the
  same as a flow, and `POST /auth/logout` clears that cookie, so the
  draft can no longer be used.
- A new `start` voids the browser's draft, as it replaces the flow.
- Turning a provider off voids its drafts at once, as it voids its
  flows. A pending registration made from that provider stays, but the
  identity is stripped from it at once: its completion makes the account
  without the link, and the human links the identity later. Turning the
  provider on again before the completion does not restore the link;
  the completion links only an identity the pending registration still
  carries. That clause is the lead's ruling (seq 329079, 2026-12-25),
  given after a review of the contract pull request asked how a
  re-enable applies; the human links the identity later under §2.11.5.

**Reason:** a draft should not outlive the visit that made it; 10
minutes leave room to fill in four fields, and a human who runs out
starts again from the login page. Turning a provider off stops new ways
in and keeps what exists, and a completion that linked would add one.
The pending registration's address and password are proved by the hub's
own mail, not by the provider, so nothing about it depends on the
provider being on; only the link does, and stripping the identity when
the provider goes off settles it then, so a later re-enable cannot add
a way in that the switch-off had removed.

**Rejected alternatives:**
- A draft of 30 minutes (the earlier contract text): it outlives the
  visit.
- Only one of the two parts (10 minutes, or clearing at logout): the
  owner took both, as recommended.
- Voiding the pending registration when its provider is turned off: its
  proof is the hub's mail, not the provider.

**Accepted limit:** an unconfirmed account whose provider is turned off
cannot sign in once its sessions have ended, since its password signs
in only after the address is verified, and it expires at its deadline.

## What a provider answered acts only while its used flow or draft stands, read under lock where it acts

**Id:** 0863d7b3-f2f8-4221-9df7-504818ad3f22
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** two reviews of pull request #2855 at 89357f60 (Security P1: a switch-off between the draft's use and the background insert left the identity in memory; and a switch-off during the callback's provider exchange left a new draft behind), the lead's fix orders of 2026-12-25 naming the options; contract in `docs/api.md` §2.11.1 and §2.11.3
**See:** sign-in.md#a-sign-up-draft-lives-10-minutes-and-dies-with-the-visit-a-pending-registration-outlives-its-provider-being-turned-off — 76500e7a-7af3-49e5-a8b2-346bf90159c6 — as of 2026-12-25

The `POST /auth/oauth/signup` of the mail path uses the draft and
answers `202`; §2.7.1's step 3 inserts the pending registration after
the answer, with the identity copied at the use. In the insert's
transaction the hub reads the used draft again, locked
(`oauth_signups.carried`), and the registration carries the identity
only when the draft still stands. A provider switch-off deletes its
drafts, used ones included, in the transaction that strips its pending
registrations, so the two serialize: the insert commits first and the
switch-off strips it, or the switch-off commits first and the insert
finds no draft and goes ahead without the identity. Turning the
provider on again brings no draft back. A used draft is kept 10 minutes
past its use, so expiry does not remove it before that read. The
provider's availability is checked in the same transaction as well, a
second check that alone would miss an off and on again.

The callback has the same gap one step earlier: it consumes its flow,
then waits for the provider's answer. The same pattern closes it: a
switch-off deletes the provider's flows, consumed ones included, and
the transaction that makes the sign-up draft or a linked identity's
session reads the consumed flow again, locked (`oauth_flows.standing`),
and makes nothing when it is gone: the dead flow's page. That read comes
first, before any answer that depends on the identity (no address at
the provider, no mail, an address that is an account's) or on the
provider's outage, and the lock is held until the decision commits, so
a switch-off during the exchange is never told apart by the page (a
third review of #2855, at b4bb18fc).

The callback of a link flow (§2.11.5, pull request #2854) has the same
gap, and merging #2866 into that branch closed it the same way: the
transaction that links reads the consumed flow again, locked, before
`identities.link`, and links nothing when it is gone, so a provider turned
off while it answered links no identity, also when it is on again by
then. The flow is read before the account's lock, as the lock order
above has it.

Every writer takes these locks in one global order: the flow
(`oauth_flow`), then the draft (`oauth_signup`), then the pending
registrations and the per-address lock, then the account (its
unconfirmed row, the human). The switch-off already deletes drafts
before it touches pending registrations; the insert's transaction
(`routes/registration.py`, `_store`) now locks the used draft before it
takes the address's lock and updates earlier pending registrations of
that address, and the `open` sign-up (`routes/oauth.py`,
`_open_signup`) uses its draft before it takes the address's lock. In
the other order a same-address retry and a switch-off could deadlock
on PostgreSQL or MariaDB; SQLite takes no row locks, so no test shows
it, and a comment at each writer states the order (a review of #2855
at 3ea2408d).

**Reason:** the draft row is already the one thing a switch-off deletes
and a re-enable never restores, so it answers "was the provider turned
off after this use" with no new state, and its row lock orders the
insert against the switch-off on every database. The answer stays the
uniform `202`; the identity is dropped silently.

**Rejected alternatives:**
- A per-provider generation counter written by every switch-off and
  compared at insert: the same guarantee, but new stored state that
  every path turning a provider off (the admin's `PATCH`, the
  environment at start) must remember to bump, plus a lock of its own.
- Inserting the pending registration in the transaction that uses the
  draft: step 3 runs after the answer so that the allowlist, the
  existing account and the block do not show in the response time
  (§2.7.1); moving it before the answer would undo that.
- Taking a per-provider lock in both places: it serializes the two, but
  still needs a record that a switch-off happened in between, which is
  what the draft's absence already is.

## The handle suggestion looks nothing up; under `allowlist` and `closed` a taken handle is decided at completion

**Id:** 619386b3-4d69-4aa6-bc25-304e06b7f84a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner decision req-rn5403w6k9na, 2026-12-25 (points 5 and 8 of the part 2 proposal, card tsk-wycwxdrk1y0q, taken as proposed); contract in `docs/api.md` §2.11.3
**Revisit when:** handles gain a reservation that needs a lookup; the `allowlist` path makes the account before the mail is proved

- `handle_suggestion` is the provider's login name in lower case when it
  fits §2.7.4's syntax and fixed reservations, else `null`. It looks at
  no account, organisation or alias; a taken handle is answered later
  (the `POST` under `open`, the completion otherwise), and nothing is
  numbered or appended.
- Under `allowlist` and `closed` the `POST` checks only the handle's
  syntax and fixed reservations; whether it is taken is decided at
  completion, which asks for a new handle whenever the chosen one is
  taken then, whether it was taken before or after the `POST` (the
  `POST` did not look). Under `open` the account is made at once, so
  the `POST` checks a taken handle.

**Reason:** whether a handle is taken is the completion's answer in
§2.7.4 and §2.7.1, and the sign-up follows it. Lower case only in the
suggestion, since both providers compare login names without case and
what the human types is never changed.

**Rejected alternative:** a free variant such as `ada-2`: it needs a
lookup at every page view and offers a name the human did not choose.

## Until part 2b-ii, the sign-up under `open` ends at the callback with step 2's page

**Id:** 4bdf2811-48fa-4952-9850-5619a3f4d057
**Type:** workaround
**Status:** superseded
**Superseded by:** none — part 2b-ii lifted the guard (`OPEN_BUILT` and the exclusion of `second_factor: email` are gone); the contract, `docs/api.md` §2.11 and §2.11.4, is the record of the path as built
**Evidence:** inferred
**Source:** the lead's split of card tsk-wycwxdrk1y0q into 2a and 2b ("the `open` path stays unreachable until 2b is in"), and of 2b into 2b-i and 2b-ii (seq 329382: 2b-i builds the path behind the guard, 2b-ii lifts it); `docs/api.md` §2.11; `hub/src/maity_hub/routes/oauth.py` (`OPEN_BUILT`, `open_built`, `_before_the_draft`, `_usable_draft`)
**Revisit when:** part 2b-ii lifts the guard; this entry is then superseded

- Under `open` the callback runs steps 1 to 3 as under the other modes,
  then answers step 2's page (`404`) where step 4 would store a draft,
  and stores nothing.
- A draft read when the mode is `open` (it changed after the callback)
  is `not_found` to `GET` and `POST /auth/oauth/signup` and is not used.
- Part 2b-i builds the `open` path behind this guard: `oauth.OPEN_BUILT`
  is `False` as shipped, and tests switch it on to test the path. Even
  switched on, the path stays off under `second_factor: email`, since
  the mail factor to an unconfirmed address is part 2b-ii's.

**Reason:** under `open` the contract makes the account at once, before
the hub's mail proves the address (§2.11.4, part 2b). Ending at the
callback keeps that path closed without building half of it: no draft
exists that 2b would have to honour, and steps 1 to 3 already answer as
the contract says.

**Rejected alternatives:** sending `open` through the `allowlist` mail
path: it would build an answer the contract does not have, which 2b
would then change. Storing the draft and refusing only at the `POST`:
the human fills in a page that cannot succeed.

## Every write that verifies an address voids another account's unconfirmed copy of it; the hourly count is of accounts made

**Id:** 7ff0f265-78c2-4ade-9f02-7388ce968cfa
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner decision req-rn5403w6k9na, 2026-12-25 (points 6 and 7 of the part 2 proposal, card tsk-wycwxdrk1y0q, taken as proposed); contract in `docs/api.md` §2.11, §2.11.4 and §18.4
**Revisit when:** a new path writes a verified address; `max_new_accounts_per_hour` changes what it counts
**See:** sign-in.md#github-and-gitlab-are-a-linked-alternative-to-mail-and-password-a-new-human-may-start-with-a-provider-alone-in-an-account-that-stays-limited-until-the-hubs-mail-is-confirmed — 045bff96-74b4-4d00-8025-f3359f4a7cdd — as of 2026-12-25

- Every write that makes an address verified on another account voids
  an unconfirmed account's copy of it, in that write's transaction,
  under the per-address lock. The contract lists today's writers
  (registration completion, §18.4's verification, another unconfirmed
  account's confirm, `maity-hub owner create --email`), and a later one
  joins the list.
- `max_new_accounts_per_hour` counts accounts made; a deletion gives no
  place back.
- The contract gives the pages' and mails' words in English and the
  catalogs translate them; the reminder mail carries a new link and
  code, the deadline and two sentences, and nothing the account chose.

**Reason:** the writers are the ones §18.4's "One account per address"
already names as taking the lock, so voiding rides on the claim that
already happens. The hourly limit and §2.7.3 count what was made, not
what exists. The reminder carries nothing the account chose because,
like §18.4's verification mail, it goes to an address nobody has
confirmed yet.

**Rejected alternatives:** unknown; the proposal named none for these
points.

## An unconfirmed account's end deletes everything it made, but never a record against it: a hold blocks, a closed report keeps a tombstone

**Id:** d98faf05-cca3-48eb-a9e8-0835d5fbbb14
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** lead ruling, seq 329699 (the deletion's proposal 1–4 approved, the open point with (b) and the own-settings exception) and lead ruling, seq 329731 (what blocks, the tombstone, a rejection and an own deletion during a hold); card tsk-wycwxdrk1y0q part 2b-ii; contract `docs/api.md` §2.11.4; `hub/src/maity_hub/unconfirmed_purge.py`, `hub/src/maity_hub/row_purge.py`
**Revisit when:** a table is added that names an account and only describes it (it joins `OWN_SETTINGS`), or a new record against an account joins abuse reports and holds
**See:** sign-in.md#github-and-gitlab-are-a-linked-alternative-to-mail-and-password-a-new-human-may-start-with-a-provider-alone-in-an-account-that-stays-limited-until-the-hubs-mail-is-confirmed — 045bff96-74b4-4d00-8025-f3359f4a7cdd — as of 2026-12-26

- At the deadline, by its own deletion, or by a rejection before the
  address is proved, an unconfirmed account ends: everything it made
  goes, found by the foreign-key walk the load test's purge uses
  (shared in `row_purge`, the load test's behaviour unchanged), and
  its handle is free at once, with no alias kept. The address is not
  blocked; §16.4's registration row stays without address and source.
- Rows that only describe the account's own settings go with it even
  when they name someone else (an instance admin's `limit_override` on
  it or on one of its projects), decided by what the row describes, not
  by who wrote it: a limit the account wrote on someone else stays,
  without its writer. Every other row that is another account's refuses
  the end, which is logged and retried at the next pass.
- A registration still pending closes with the end (`rejected`,
  `deleted` or `expired`); §2.7.5's day-30 expiry never takes up an
  unconfirmed account's registration, so a hold keeps it and no unproved
  address is blocked (Codex 001's review of #2866, seq 329790).
- An open abuse report or a moderation hold blocks the end and the pass
  retries it: an account under moderation is purged only once the hold
  is resolved. Once nothing is open the end runs; a closed report keeps
  pointing at a tombstone human row (deleted, no name, password,
  address or handle), with everything else gone.
- During a hold, an admin's rejection is `409 conflict`
  `moderation_hold` and the registration stays pending. The account's
  own deletion answers as an accepted one, ends its sessions, removes
  its runners, revokes its agents' credentials and locks it at once;
  the pass deletes it once the hold is resolved.
- The end takes the account's lock first, then the organisations' and
  projects' locks of a §2.9 deletion, then the account's rows; the
  runners go through `DELETE /runners/{id}` with `agents: stop`.

**Reason:** letting a deadline pass must never erase a record against
the account (seq 329699), and a closed report is such a record, so it
needs a row to point at (seq 329731). An account nobody proved reached
nobody, so everything it made can go, and its handle is no one's alias.

**Rejected alternatives:** keeping a tombstone for every ended account,
as a §2.9 deletion does: the handle would stay taken by an account that
proved nothing. Purging past an open report: the deadline would become
a way to escape moderation. Refusing an own deletion during a hold:
the account would stay usable against its owner's wish.
