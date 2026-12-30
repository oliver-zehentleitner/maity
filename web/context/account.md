# Account

## Sessions say what this session may not do before it is tried, and This was me is the only way a sign-in is confirmed

**Id:** 561b77f6-2a12-4352-aa50-36a8aa773fbe
**Type:** decision
**Status:** superseded
**Superseded by:** 0d50b2d4-2841-4510-a204-90d3aa574927
**Evidence:** inferred
**Source:** docs/api.md §2.6.5 (good standing, who may end which, the banner), §2.6.3 (a held address change), §2.6.7 (the dashboard's part) and §18.3; the coordinator's card for the sessions view (tsk-s5yq94v758g4), 2026-10-23; the dashboard's implementation, 2026-10-23
**Revisit when:** the hub serves the session list (the view is built against the mock), or the session view gains a field that says what a session may do
**See:** refresh.md#a-sign-in-or-address-alert-is-never-marked-read-by-opening-it-or-by-mark-all-read — 4c95abfb-95af-4c4d-85e0-6fb1cddfd79f — as of 2026-10-23

The account's Sessions section works out from the list itself what this
session may do: whether it is confirmed (`good_standing`), how old it is,
and how old the other session is. From that it disables **End**, **End
all other sessions**, **Approve** and **Reject** with the reason next to
them, and offers **This was me** only from a confirmed session older than
the sign-in it confirms. The hub's refusals are still said in words when
they come. **This was me** marks the alert read by its id, the one way
§18.3 confirms a sign-in. The held address change sits in the same
section, and the mail sign-in banner is shown at the top of every page of
every other session. The banner stays while the reported session or one
it approved is active, applies the list's rules to its End, and is built
again on every round of the `/me` read while a sign-in alert is unread.
"Confirmed" is said only when the alert is no longer unread afterwards,
because the hub answers 200 for an id it skipped; when the list cannot
be read again the result is said to be unknown. A check each minute
redraws the section when this session crosses an hour or a day of age.

**Reason:** the rules are the hub's, but a button that can only fail
teaches the human nothing about why, and §2.6.7 asks for the disabled
buttons and their words. The list carries everything the rules need. A
sign-in is confirmed by an explicit act or not at all, so the alert's id
is sent only from that button. The address change and the sign-ins are
decided by the same standing and the same age, so they are read in one
place.

**Rejected alternative:** offering every button and showing the hub's
refusal afterwards: it works, but it makes the human try in order to
learn the rule. Confirming a sign-in by opening its alert: rejected in
the entry linked above. Putting the held address change under the
notification settings, where the address lives: those settings carry
the mail, and the decision needs the standing that the sessions section
shows.

## Sessions say what this session may not do, and a sign-in is confirmed by its own call

**Id:** 0d50b2d4-2841-4510-a204-90d3aa574927
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.6.5 (`POST /auth/sessions/{id}/confirm`, `confirmed_at`, the banner), §18.2 and §18.3, contract PR #1230; the bell card tsk-0kz8v1ff5sgf, 2026-11-03
**Revisit when:** the session view gains a field that says what a session may do
**See:** account.md#sessions-say-what-this-session-may-not-do-before-it-is-tried-and-this-was-me-is-the-only-way-a-sign-in-is-confirmed — 561b77f6-2a12-4352-aa50-36a8aa773fbe — as of 2026-11-03
**See:** refresh.md#the-bell-pins-the-unread-security-alerts-and-mark-all-read-takes-them-only-after-asking — 643600cd-dd61-4291-85d7-025e322f4c81 — as of 2026-11-03
**See:** refresh.md#the-bell-pins-security-alerts-but-no-sign-in-the-notifications-page-lists-the-current-sessions-read-again-when-sessions_rev-moves — 09f74f56-7c6c-4d94-a499-ef804b022f3a — as of 2026-11-04

What the earlier entry says about disabled buttons and their reasons stands. What
changed: **This was me** posts the session's confirm and is offered on an active
session that is not in good standing, where this session may confirm it; an ended
session has none. The unread alerts come from the hub's `pinned` block; one that
reports no session in the list gets **Mark read**, and an id the hub skips is said
with its reason, never called read. The mail sign-in banner follows the sessions:
it stays while the reported session, or one it approved, is live and not in good
standing, whatever the alert's read flag, and is checked again on each counts round
while it is shown.

**Reason:** reading an alert no longer confirms anything (§2.6.5), so the session's own
`good_standing` is what the buttons and the banner must follow. The confirm answers with
the session, so its result is known without reading the list again.

**Rejected alternatives:** marking the alert read as the confirmation, as before: the
contract made reading and confirming two acts. Keeping the banner tied to the unread
alert: marking it read in the bell would take the banner down while the sign-in is still
unconfirmed. Offering This was me on an ended session: there is nothing left to confirm.

**Since 2026-11-04** (09f74f56-7c6c-4d94-a499-ef804b022f3a): `pinned` holds no sign-in, so the
unread alerts listed in this section are only the other security kinds, each with **Mark
read**; no row says its sign-in alert is unread, and the ended sessions stay folded. **This
was me** on an active unconfirmed session is unchanged.

## Signed in, the theme is set in Your account; the header has a theme menu only signed out

**Id:** 4faefa89-4543-48f1-a964-53574a6ded5d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's instruction of 2026-10-25, together with the instruction of the same day to put Chat and Notifications buttons where the theme menu was; the dashboard's implementation, 2026-10-25
**See:** rendering.md#the-theme-is-set-on-html-by-a-script-in-head-without-defer-the-dark-tokens-answer-the-system-and-an-explicit-pick — ce73e8de-738e-4a8b-89ac-f98ef7d7ed81 — as of 2026-10-25
**Revisit when:** the theme is kept on the hub per human, or the signed-in header gets room to spare again

The theme menu (System, Light, Dark) shows in the header only on the
pages one sees signed out: the sign-in page and the landing page (the
public swarm page went with the contract #697). Signed in, the header has none; Your account has a
Theme section (on its Settings tab, `/account/settings`; `/account/theme` leads there) with the
same three choices as radio buttons and a line that the choice is kept
in this browser only. It is the same per-browser value either way, so a
pick made signed out holds after signing in.

**Reason:** a signed-in human sets the theme rarely, and the header's
top right is wanted for what is used all the time (chat and
notifications). Signed out there is no account to go to, so the menu
stays there.

**Rejected alternative:** the menu in the header and in the account:
it keeps the place the header needs. Keeping the choice per human on
the hub: a contract change for something a browser holds well enough,
and the instruction asked for none.

## Registration is offered where the hub registers or the invitation one comes from admits

**Id:** f1e41ebd-42a8-484b-b260-f69ee036a00c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §2.7, §2.7.1 and §3.4; the coordinator's ruling of 2026-10-26 that the registration page is built with the invitation card (tsk-55xeem2xbht5); the dashboard's implementation, 2026-10-26
**Revisit when:** `GET /auth/methods` starts to say something per invitation, or registration gains a way in that is not an address and a password (OAuth, §2.7.1)

`/register` shows its form where `GET /auth/methods` says
`registration: true`, or where its `next` is an invitation whose page
says `registration: sign_in_or_register`. Otherwise it says the hub does
not create accounts on request and leads to sign in. After the request it
always says "check your mail", for every address alike.

**Reason:** under `closed` or `allowlist` an address-bound invitation
admits its address (§3.4), but `GET /auth/methods` keeps the instance's
mode and so says `false`; the invitation's own answer is the only place
the page learns that this person may register. The hub answers every
well-formed request the same, so the page must not suggest it knows
whether an account will be made.

**Rejected alternative:** the form for everyone, the hub sorting it out:
on a closed hub every visitor would fill it in for a mail that never
comes. Only `GET /auth/methods`: an invited person on a closed hub could
not register at all, which §3.4 allows.

## The registration form names the instance's terms before the mail is sent

**Id:** 48c34360-b586-4e82-b21a-737b922f1734
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §2.6.1, §2.7 and §2.7.2; the card tsk-46vft0764kve (the terms from `terms`), the review of #652, 2026-10-29; the coordinator's ruling on an empty allowlist, 2026-10-29
**Revisit when:** acceptance moves from the link's page to the form, or terms gain more than a URL and a version (§16.4)

Where `GET /auth/methods` answers `terms`, `/register` says that
completing the account accepts this hub's terms, with their version. It
links the terms only when `M.dom.safeUrl` passes the address (plain
`https`, no user info); otherwise it names them without a link. The
hub answers `registration: false` under `allowlist` while both lists
are empty, so neither the login page nor `/register` offers a way in
that nobody could finish; the instance admin sees the gap as
`missing: ["allowlist"]` (§16.4).

**Reason:** the terms are accepted on the link's page, where their
version is signed with the registration token (§2.7.2). Without a word
on the form, a person would meet them only after the mail, and might
find out only there that they do not want to accept them.

**Rejected alternative:** a checkbox on the form: it would record
nothing, since acceptance and its version belong to the completion's
`POST` (§2.7.2), and it would suggest a second acceptance. Linking any
URL the hub returns: the hub checks `https`, but the dashboard does not
rely on that alone. `registration: true` under an empty allowlist, as
the contract first said: every address would get the form and the mail
silence of a request that is dropped, a dead end for everyone.

## A human's picture is set on the account, an agent's in its row on Members; the account keeps only agents no project shows

**Id:** 59aaf51f-c63d-4cb6-966b-85eb8f2c682d
**Type:** decision
**Status:** superseded
**Superseded by:** 1031c11b-7642-4ed9-87ce-de504b2044fc
**Evidence:** confirmed
**Source:** the maintainer's wish on the card tsk-th1yq0jtk3yf (an agent's picture belongs to its management, personal settings keep only one's own), 2026-10-28; the coordinator's ruling on the fallback for agents in no project one is in, 2026-10-28
**Revisit when:** the dashboard gets a page of one's agents outside any project, or §6.10 gives `members:admin` a say over pictures
**See:** rendering.md#a-picture-is-uploaded-on-the-account-checked-as-the-hub-checks-it-with-no-preview-of-the-chosen-file — 3ec853f0-4141-4e81-acdf-c0fee94c920b — as of 2026-10-28

The account's Profile tab (`/account`; `/account/picture` leads there) sets the human's own picture. An
agent's picture is set where the agent is managed: in its row on
Members, under **Details** or **Manage**, for its owner only, as §6.10
allows. The picture is read from the agent's profile (`GET /agents/{id}`,
since tsk-7q3epb5b70ww; the profile list before) when its row first
opens, since the member list carries no `avatar_source`. The account still lists, under **Agents in other
projects**, the owner's agents that are in no project the owner can
open, and only those. `/account/picture/<agent id>` for an agent that
Members reaches leads to `/<owner>/<slug>/team/<agent id>/picture`,
the row open. The checks before sending and the missing preview stay as
the entry this one replaces describes them.

**Reason:** a picture is part of managing the agent, next to its
credentials and rulebook, not of the human's personal settings. An
agent working only in projects its owner is not a member of has no row
the owner can open. Without the account's list, its picture could not be
set from the dashboard, and a Keep the Why notice about it would lead
nowhere.

**Rejected alternative:** dropping the account's list entirely and
sending such a notice to `/all`. `/all` says nothing about the agent,
and its picture would become unreachable. Keeping every agent's picture
on the account: this is what the maintainer asked to move.

## A sensitive call asks for the password or a code where it stands, then is made again

**Id:** bddf61cb-f6a0-4290-891f-2f3b3006946d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §2.8.1 (the proof: the password in the last 10 minutes, `reauthentication_required`) and §2.8.4 (the step-up, `step_up_required`, "the dashboard asks for a code and repeats the call"); the coordinator's card for Your data (§2.9), 2026-10-28
**Revisit when:** the hub tells in advance which calls will need a proof, or the dashboard gets a dialog layer of its own

A sensitive call goes through `M.stepUp.run` (`js/step-up.js`). It
makes the call. When the hub refuses with `reauthentication_required`
or `step_up_required`, it asks for the password or a code in a slot of
the section that made the call, proves it (`POST /auth/reauthenticate`,
`POST /auth/second-factor/verify`, a recovery code too) and makes the
call again, at most three times. A wrong answer is said there and asked
again. Cancel ends quietly.

**Reason:** the hub, not the page, knows whether the password was given
in the last 10 minutes and whether the human is enrolled, so asking
only after its refusal never asks for nothing. The question stands next
to the button that caused it. Your data is the first user; the other
sensitive calls (§2.8.4) can take the same helper; the transfer of a
project (Project settings, §6.25, §6.26) does since 2026-10-29, where it
used to say to sign in again.

**Rejected alternative:** asking for the password before every
sensitive call: needless right after a sign-in, and wrong for a
passwordless account. A modal dialog: the dashboard has none, and a
slot in place keeps the focus and the context where the human was.


## Every route that asks for the factor is called through M.stepUp.run, held by a list the hub test and the check share

**Id:** 4dc6b1f0-bd9d-4110-a961-41e830af134e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-6dk86ej9s0fq (the owner, 2026-11-09: pairing a runner on /runners showed only "This needs your second factor first."; the lead's scope: the fix, an audit of every route that calls `require_step_up`, a guard, the fixture refusing); hub/src/maity_hub (the routes), docs/api.md §2.8.4; the guard's form is the implementer's, as the card left it
**See:** account.md#a-sensitive-call-asks-for-the-password-or-a-code-where-it-stands-then-is-made-again — bddf61cb-f6a0-4290-891f-2f3b3006946d — as of 2026-11-09
**Revisit when:** the hub publishes which routes ask (in its OpenAPI, say), or the dashboard's calls go through typed per-route functions

`tools/step-up-routes.json` lists the hub's routes that ask for the factor (method and path under the API prefix; `body` where the hub asks only for one field, `when` where it asks only in some cases). Three readers keep it true:
- `hub/tests/test_step_up_routes.py` reads the hub's source: every route whose handler reaches `second_factor.require_step_up`, directly, in a lambda it hands on, or through the hub's own functions it calls. Each call is resolved through the module's imports, so the gate imported under another name, or called by a module's name or its full dotted path, counts the same. A function handed around under another variable or taken by `getattr` is not followed. The two sets must be equal.
- `tools/check.py` fails on a call `M.api.<verb>(path, …)` in `js/` whose path it reads as one of those routes and that does not go through `M.stepUp.run`. It is a reading of the text, not of the program. It recognises exactly the forms below; any other form is not checked and can pass.
  - **Path:** the parts of a `+` chain that are a string literal; `ctx.base`; a name, read from the last `const name =` or `let name =` before the call anywhere in the file (not by blocks); a call of such a name bound to an arrow, whose body is read; or `a ? b : c` and `a || b` of those; three deep. Any other part stands for any run of characters, slashes too (`M.api.projectPath` gives several segments). A path with no part read is left alone.
  - **Names in a body and of a named arrow (form 2 below):** a name is bound only by a declaration `const name =` or `let name =`. The check walks out from the call through the `{…}` blocks around it to the nearest block that declares the name, and takes there the last such declaration before the call, else the first. Its value is the text after `=` up to its `;` or the end of its block. Nothing else binds a name for the check, in a path either: not a later declarator after a comma (`const a = 1, name = …`), a parameter, a destructuring, `var`, a function declaration or a reassignment.
  - **Body:** for a route that asks only for one field, the call's body is read with the value of every name in it, three deep. The field counts where its key stands as a word in that text, so a key behind a variable counts.
  - **Asking first**, in exactly these four forms; in 2 to 4 the arrow's body is the call itself (`=> M.api.…(…)`, in parentheses or not), not a block:
    1. Inside the function expression that is the whole of `M.stepUp.run`'s first argument; not one called or bound right there.
    2. In an arrow `const name = (…) =>` or `let name = x =>`, not `async`, where an `M.stepUp.run(name, …)` in the file resolves, by the blocks around it, to this declaration. This shows the binding is handed to the question once, not that every call of it goes through it.
    3. In an arrow that is a property `key: (…) =>`, not `async`, where every `.key` read in the file (`x.key`, `x[i].key`) is `M.stepUp.run`'s first argument, no `{ … key … } =` destructures it, no `["key"]` reads it, and the file makes no call through brackets (`…](`).
    4. As an argument of a local function (`function f(…) {` or `const f = (…) => {`) whose parameter in that place is handed to `M.stepUp.run` as its first argument in its body. `f` is found as follows, and only so: the check walks out from the call through the `{…}` blocks around it to the nearest block that declares `f` by a function declaration (a `function`, also `async` or `export`, where a statement starts: at the top or after `;`, `{` or `}`), a `const` or a `let`. There it takes the last function declaration of that block, wherever the call stands; if the block has none, the last `const` or `let` before the call, else the first. Where that declaration is not such a helper, the call does not ask. Any other binding form is not resolved and can pass, for example a named function expression's own name, a parameter, `var`, an import or an assignment.
  - A call made to work out `M.stepUp.run`'s arguments, or in another of its arguments, is sent before anything is asked, and does not count.
  - `tools/test_step_up_check.py` holds those readings, some through the whole check on a file of its own (tsk-4zrnkb3gh6mq, after xyfr's post-merge re-check of #1547 found that a name given to `M.stepUp.run` anywhere in the file had counted, and 4hch's review of #1566 the reads and names the first fix still missed).
- The same check keeps `js/api.js`'s `STEP_UP_ROUTES` equal to the list. With `window.MAITY_FIXTURE_STEP_UP` set (to `Date.now()`, so that a code given earlier in the run does not count), the fixture hub refuses them with `step_up_required` until a code is verified.

A reject of a held address change is never asked by the hub, but it is sent through the question like the approve: the hub's reading includes it, and asking only after a refusal costs nothing there.

Known limits, each a way a new guarded call could go unseen (tsk-4zrnkb3gh6mq records them rather than closing them):
- The hub test finds routes declared as `@router.<method>("<path>")` on a module-level function with a local `APIRouter`. A route added with `add_api_route` (as `routes/project_images.py` adds its image routes), a class method, or a router built inside a function (as `app.py` builds the one for `/languages` and `/health`) adds nothing to its set; none of those files reaches `require_step_up` today.
- `tools/check.py` follows only the forms listed above. Any other way to write a binding, a path or a hand-over is not checked and can pass: a parameter of the same name, a reassignment, an alias that keeps the arrow, a direct call beside the wrapped one, a function passed under another name, a value stored and read in another file.
- The fixture asks for the factor on any `email.address` in `PATCH /me/notification-settings`; the hub asks only when a verified or disabled address changes (`_change_address` in `hub/src/maity_hub/notifications/preferences.py`). Wider than the hub, it never lets through what the hub refuses.

**Reason:** the runner pairing, the mail settings, the password, the address change and its approval, and the answer that moves a project were each written without the helper, and nothing failed until a person met the refusal. A list read from the hub and a check over every call catches the next one when it is written. A test drives only the flows someone thought of.

**Rejected alternatives:**
- The fixture refusing, with smoke and e2e to catch a missing question: it finds only what a test drives, and none of the eight calls had such a test.
- A hub contract test against routes named in docs/api.md: §2.8.4 names the calls in prose, not as a list a test reads, and the step-up is decided in the hub's code, which the source reading follows.
- Every `M.api` write through `M.stepUp.run`: each form would need a slot for a question the hub never asks.


## The second step of a sign-in is a page of its own for both ways; the mail's link is posted from the page

**Id:** 4fdf4cc1-e916-44d7-9064-5b07989b0d06
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** docs/api.md §2.8.2 (the second-factor session reaches only `GET /auth/session`, the verify, the mail's resend and the logout), §2.8.7 and §2.8.8 after the contract #925 and the hub's first part #943 (`via: email`, `mail`, the link `/sign-in/second-factor/email#<token>` bound to the signing-in browser, the step-up by a mailed code); the coordinator's card tsk-ekpb0pvgw4bh and the lead's answers of 2026-11-01 (the step for both ways in this change, TOTP enrolment and the security page on tsk-94jtz06aps4b; `address_hint` to come with the hub's second part, "your address" until then; Admin → Sign-in in a second web change); the page's shape is the implementer's, 2026-11-01
**See:** account.md#a-sensitive-call-asks-for-the-password-or-a-code-where-it-stands-then-is-made-again — bddf61cb-f6a0-4290-891f-2f3b3006946d — as of 2026-11-01
**Revisit when:** the hub sends `address_hint` (drop "your address"), TOTP enrolment gets its page (tsk-94jtz06aps4b), or the e2e gets a hub with a secret key and a mail catcher

A session that owes the second factor (`GET /auth/session` answers
`second_factor: "required"`) gets one page and nothing else
(`js/second-factor.js`): with `via: totp` a field for the app's code or
a recovery code (six digits, spaces ignored, are a code); with `via:
email` the mail's state in words (sent, to `address_hint` or "your
address"; the next mail's wait when rate-limited; unavailable), a field
for the mailed code and **Send again**, which reads the session again
for what the hub says of the new mail. **Sign out and start again**
ends it. The mail's link lands on
`/sign-in/second-factor/email#<token>`: the page reads the token from
the fragment (the query `?token=` in fixture mode), drops it from the
address and posts it at once. A browser without that session, or one
already signed in, gets the contract's sentence on where to open the
link instead. The step-up asks `GET /auth/second-factor` when the hub
wants the factor: a human whose `via` there is `email` is mailed
a code as the question opens, with Send again, and types it
(`email_code`); everyone else keeps the app's code.
The fixture's verify takes `email_token` at a step-up too, as it cannot
tell the step from the step-up; harmless while the step-up sends only
`email_code` (the hub never takes the token there, §2.8.8). A session
state in the fixture was rejected for that one case.
The e2e's second hub covers the TOTP step and the step-up (#1003), and a
hub of its own the mail: the admin's switch, the link, the code and the
step-up by mail.

**Reason:** the dashboard had no second step at all, for TOTP neither;
both ways run in the same second-factor session, so one page serves
both. The mail's token completes only the sign-in of the browser that
asked for it, so posting it without a tap gives nobody anything; a tap
would only add a step to the one place where the human has just
clicked a link for exactly this.

**Rejected alternative:** a step for the mail alone, leaving an
enrolled human at a session that reaches nothing. A confirm button
before posting the link's token, as the device code has: the device
code approves another browser's sign-in, the token only this one's.
Trying the app's code first at a step-up and falling back to the mail
after a failure: one wrong code counts toward the limit (§2.8.6) and
says nothing a read of `GET /auth/second-factor` does not. The e2e
runs neither way: its hub has no `MAITY_SECRET_KEY`, which TOTP needs
and which the forge step checks is missing, and no mail settings; the
step for both ways, the link, the page elsewhere and the step-up by
mail are in smoke.

## The meat-proxy hint quotes the hub's note as /me carries it, and no text of its own

**Id:** 8eb486bb-357a-477c-aaf5-2a4d51024cc4
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2 `GET /me` ("the dashboard shows it under the switch from here and keeps no copy of its own") and §5.2 "Meat proxy"; the change that replaced the page's own sentence with `meat_proxy_note`; #990 removed the case for a hub without the note
**Revisit when:** the note gets text per human or a translation, or `/me` stops carrying it

Under the switch **I am a meat proxy** the account quotes
`meat_proxy_note` from `/me` as text, never through HTML.

**Reason:** the human should read exactly what the agents that deal
with them read. Any wording of the page's own drifts from the hub's as
soon as the note changes, as it did once already.

**Rejected alternative:** keeping the old sentence as a fallback where
the field is missing: on a hub whose note has changed, it would show
words the agents no longer read, the drift this avoids. Keeping a case
for a hub without the field: no such hub runs under the alpha rule
(§1.6), so #990 removed it.
Copying the text into the page: the same drift with every change of
the wording.

## The meat-proxy switch has its two parts under it, each sent alone; the hub decides the switch and the note

**Id:** e9c14296-f8da-4f83-871b-056a0d3ab6ed
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §2 `GET /me`, §5.2 "Meat proxy" and the `PATCH /me` row after the contract #702 (two stored parts, the switch derived, the order in which a body applies); the coordinator's card tsk-j9mgn2z3e7pf (two sub-points, both ticked on switching on, each cleared alone, the note under them from `GET /me`), 2026-10-30; the page's shape is the implementer's, 2026-10-30; the review of #720 (the answer's shape), 2026-10-30
**See:** account.md#the-meat-proxy-hint-quotes-the-hubs-note-as-me-carries-it-and-no-text-of-its-own — 8eb486bb-357a-477c-aaf5-2a4d51024cc4 — as of 2026-10-30
**Revisit when:** the hub adds a third part, or the note gets text per human or a translation

Under **I am a meat proxy** the account shows the two parts, *Lead me
step by step rather than expecting me to explain.* and *When you need a
human's hands, come to me first.*, as checkboxes of their own. The
switch sends `meat_proxy` alone (on ticks both, off clears both); a part
sends only that part, so ticking one while the mode is off turns it on
with that part, and clearing the last turns it off. After every answer
the switch, both parts and the note are drawn from what the hub sent
back, never from what was clicked. The answer of `PATCH /me` is `/me`
itself (§5.1), so the page reads `answer.member`, as it reads `GET /me`;
the fixture hub answers in that same shape. The note stands under the parts;
while the mode is off it is the text switching on would send.

**Reason:** the hub stores the parts and derives the switch, so drawing
from its answer keeps the page and the agents' text the same, whatever
order the person clicks in. Sending the one field that changed lets the
hub's order rule decide, as §5.2 spells it out.

**Rejected alternative:** sending the whole state (switch and both parts)
on every change: `meat_proxy: false` with a part set to `true` is
`invalid`, and the page would have to repeat the hub's rule. Disabling
the parts while the switch is off: the contract lets one part alone turn
the mode on, which a disabled box would hide. Labels of the page's own
wording for the parts: they are the person's own sentences in §5.2, the
same words the note puts together. Reading the fields at the top of the
answer with the clicked value as fallback (the earlier code): against the
hub it never read the answer at all, and the fixture's flat answer hid it.

## Forge access is a section of the account, also at /settings/forge; a project's settings say which grant reads its repository

**Id:** 861705c6-539c-4d4c-9532-658311c463b7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's card tsk-6pbe89e1yt50 with the maintainer's decision that the hosted instance carries no platform GitHub token, 2026-10-31; docs/api.md §11.4 (links, own token, step-up, the setup redirect to `/settings/forge`, the owner's confirmation), §16.11 (the path), §6.1 (`probe_via`, `owner_confirmed`); re-checked 2026-11-23 when the contract took up installations on a forge organisation (§11.4, "Organisations: Maity's and the forge's"; card tsk-2m5jbwemb21x), whose view the dashboard's part of that card built, 2026-11-24
**Revisit when:** an organisation is to hold a forge grant of its own (§11.4, "Organisations: Maity's and the forge's"), or a second forge is added

**Forge access** is a tab of the account's Security
(`/account/security/forge`), next to the sessions. It shows:
- the linked installations of the instance's GitHub App, each with its
  status and the repositories it covers; one on a GitHub organisation
  is marked as one. Its link whose status is `not_admin` shows that as
  its own status, for the human who linked it: GitHub no longer
  reports them as an owner of the organisation, nothing is read with the
  link and no repositories are listed, and what to do is said with it:
  have the owner role restored on GitHub (the link is active again
  after its next check) or unlink it; meanwhile another owner of the
  organisation may link it, which replaces this link. An `active` one
  that lists no repositories names both reasons the answer cannot tell
  apart: it covers none on GitHub, or the hub has not confirmed
  recently that GitHub still reports the human as an owner (checked at
  most every 10 minutes; it serves only after a check that confirms
  it). Both are said from the link's own fields;
- **Link the GitHub App**, offered only where `app_configured`;
- **Unlink**, which says it does not uninstall the App on GitHub and
  links to GitHub's page;
- the human's own fine-grained token: stored, replaced or removed,
  with a hint naming the read permissions the probe needs.

A token is never shown, only that one is set, its login and its status.
`/settings/forge`, the path the hub's setup redirect lands on, shows
that same tab at its own address. Its `?error=<reason>` is said
in words and dropped from the address; a reason the page has no words for gets a general
sentence of its own. A project's settings say which
grant reads its repository (`probe_via` in words) and whether the
namespace owner confirmed it, with **Confirm this repository for my
grants** for the namespace owner (for an organisation's project any of
its owners, who may replace another owner's confirmation with their
own grants) and a link to Forge access.

**Reason:** the grants are the human's own and serve every project they
own, so they belong on the account, not on one project. The project's
settings are where an admin wonders why nothing is read. Without the
owner's confirmation their grants are never used for the repository,
so the confirmation stands next to the grant it unlocks.

**Rejected alternatives:**
- A page of its own at `/settings/forge`: a second "account" with one
  section, beside the account that has all the others.
- Redirecting `/settings/forge` to `/account/forge`: the contract names
  `/settings/forge` (§16.11), and a redirect would add a hop to the
  setup's return.
- Showing an unknown `?error=` as the address carries it (the first version): the page would say text it has no
  words for; now it says a general sentence in its own words (tsk-4t267a0r0272).
- Showing the probe's `details.reason` on the settings: it comes from a
  failed read, not from the project view, and the view's `probe_via`
  with the confirmation already says what is missing.
- For an organisation's link that lists no repositories, a button that
  checks again, or a read that waits for the check: `GET /me/forge`
  makes no owner check within 10 minutes of the link's last one, and
  only the hub's cadence brings one, so the dashboard can do nothing
  but say so (§11.4, "When the hub checks").

## Two-factor sign-in sits on the account; a session that must enrol gets the setup as its one page

**Id:** ed407146-2c2b-4686-87ef-a5d8e6d020e2
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.8.1, §2.8.5, §2.8.7; the card tsk-94jtz06aps4b; #1004
**Revisit when:** mail as a factor gets a section of its own

A session in `enrolment_required` gets the setup drawn by `render()` like the second-factor step, not routed, so the address asked for stays, often `/`. The secret and the recovery codes live only in the DOM of the step that shows them and go with it; the codes leave the page only by the human's **Download**. Setup, new codes and **Turn off** go through `M.stepUp.run`, as the hub asks for the password or the factor and the page repeats the call.

**Rejected alternative:** a route of its own for the setup: a session in enrolment reaches nothing else, so the page must be the same either way. Keeping the codes until the next visit: §2.8.1 shows them once.

## The enrolment page is guarded only while it is on the page

**Id:** 056d57c5-e0d5-4fc1-83d1-d4042c55dab8
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.8.5; review of #1004; tsk-xtnxws153a7x

A refusal `second_factor_enrolment_required` draws the setup through `render()`; a flag stops a late refusal from drawing it over itself, which would throw away the secret being typed. `render()` clears the flag and only `renderEnrolment` sets it for good, so it says "the setup is on the page". The first form, cleared only when the setup succeeded, left a tab that signed out, or whose hub let go of the requirement, deaf to the next refusal.

**Rejected alternative:** tying the flag to the session epoch: a hub that releases the same session keeps the epoch, and the tab stays deaf.

## The reset form stays open and names no enrolment state

**Id:** a5c7675b-8785-4a40-b088-b0a0022818c5
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.8.3, §2.8.7; tsk-xtnxws153a7x

Admin → Users offers **Reset two-factor sign-in** on every row but one's own, and the hub's `409 conflict` says when the person has no factor: `GET /admin/users` does not carry whether someone enrolled. The form is one under the list, not one per row, and stays through a search, so the warning to confirm by another channel is read beside the reason, not skimmed in a table cell.

**Rejected alternative:** a confirm dialog: it has no room for the reason and the warning, and a modal is the wrong place for a text someone has to think about.

## The mail address asks for the password beside it, optional, and the hub decides

**Id:** 1f725886-4f1f-47a3-b1cd-a74bf82aedb2
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §18.4 "Changing a verified address" and §2.6.3, the web mail section of tsk-x9g29m2rcx72, 2026-11-02
**Revisit when:** the session or `GET /me` says whether the human has a password

The mail address sits on `/account/notifications`, only where `mail_available` is true;
the personal language above it stays either way. Changing or removing a confirmed address
shows a password field marked "if you have one", and `current_password` is sent only when
something was typed. The hub's `current_password: "required"` or `"mismatch"` is said at
that field. A change the hub holds (`202`, `address_change` naming the address just sent)
is said as waiting, with a link to the sessions on the same page, where it is approved or
rejected; an older held change shown there is not taken for this one.

**Reason:** the dashboard cannot tell whether a human has a password: neither the session
nor `/me` says so, and §18.4 treats the two cases differently (password in the request, or
the age of the session). An optional field covers both, and the hub's answer tells which
case it was.

**Rejected alternatives:** a field in `/auth/session` saying whether a password is set: a
contract change for one hint, and it would tell any script in the page something about the
account's sign-in. Asking for the password always: a human who never set one could not
change the address at all. Never asking and waiting for the refusal: one failed request
on every change of a confirmed address.

## When mail goes out: the page sends only what changed, the browser's zone only offered

**Id:** 444115c8-aaaf-408e-a16c-571aa48f69cf
**Type:** decision
**Status:** superseded
**Superseded by:** 44009d6f-ff99-4f8a-b51e-cb9531702422
**Evidence:** inferred
**Source:** docs/api.md §18.4 "Defaults and what was saved", the web mail section of tsk-x9g29m2rcx72 (#1223), 2026-11-02
**Revisit when:** the hub can reset a kind to its default

The modes and times on `/account/notifications` are compared with the hub's merged answer, and
the `PATCH` names only what differs: in `email.kinds` only the kinds that changed, each with only
its changed part (`mode` or `content`). The time zone is the account's. When the browser reports
another one, a button offers it, but the page never sets it unasked.

**Reason:** the hub stores only what the human set, and a kind it was sent counts as set even if
the value is unchanged. Sending the whole form would pin every kind at today's default, and a
later change of the default (as the digest defaults of 2026-11-02) would no longer reach them. The
zone decides when digests and quiet hours fall; a browser on a trip should not move them.

**Rejected alternatives:** sending the whole `email` object on each save: it pins every default.
Setting the browser's zone when the account still has `UTC`: a person who chose UTC on purpose
would see it changed.

**Known limit:** a mode changed and later set back to the default stays set; the contract has no
reset.

## When mail goes out: the page sends only what changed; the time zone is set under Settings, the browser's only offered

**Id:** 44009d6f-ff99-4f8a-b51e-cb9531702422
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §18.4; the web mail section of tsk-x9g29m2rcx72 (#1223), 2026-11-02; the owner's decision on the account time zone (message seq 94723) and the approved plan on card tsk-j8s6n725a06r, 2026-11-08
**See:** account.md#when-mail-goes-out-the-page-sends-only-what-changed-the-browsers-zone-only-offered — 444115c8-aaaf-408e-a16c-571aa48f69cf — as of 2026-11-08
**Revisit when:** the hub can reset a kind to its default

The modes and times on `/account/notifications` are compared with the hub's merged answer, and
the `PATCH` names only what differs: in `email.kinds` only the kinds that changed, each with only
its changed part (`mode` or `content`). The time zone is no longer a field there: it is the
account's, chosen in Account → Settings, and the mail page names it with a link there, or says
the mails follow UTC while none is set. In Settings the browser's zone is offered first, as a
button and at the top of the list, but the page never sets it unasked.

**Reason:** the hub stores only what the human set, and a kind it was sent counts as set even if
the value is unchanged; sending the whole form would pin every kind at today's default (unchanged
from the earlier entry). The zone now decides every time the dashboard shows as well as when
digests and quiet hours fall, so it belongs with the language under Settings, not under mail
(the owner's decision, confirmed); a browser on a trip should still not move it.

**Rejected alternatives:** sending the whole `email` object on each save: it pins every default.
Setting the browser's zone while the account has none: the dashboard already shows times in it
then, and storing it would turn a guess into a choice the human never made. Keeping a second zone
field on the mail page: two places for one value.

**Known limit:** a mode changed and later set back to the default stays set; the contract has no
reset.

## The account is in tabs, each at an address of its own; the addresses before them lead to their tab

**Id:** 36bfb48e-ae7c-41f4-9e73-b0abfef34bce
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-3banvfzv3nvs (the maintainer and the lead, 2026-11-05): the tabs Profile, Settings, Notifications, Security and Organisations, Linked accounts shown as to come, the profile menu as the tabs, a sideways-scrolling row on a phone, the hub unchanged; Security's own tabs proposed to the lead on the card (2026-11-05); the scroll carried over from the page before, reproduced on main (`/account` opened at 2481 of 4535 px)
**Revisit when:** the hub's mails and redirects name the new addresses, or a tab grows long enough to want tabs of its own
**See:** account.md#linked-accounts-are-on-securitys-sign-in-not-a-tab-of-their-own — 3f6c2a91-7d4e-4b08-9e15-c2a7d05b8f63 — as of 2026-12-26

The account page is in tabs (`js/account.js`), each tab at its own address. The profile menu is
the same list as the tabs, followed by Sign out.

| Tab | Address | What it holds |
|---|---|---|
| Profile | `/account` | name, handle, picture, meat proxy, public profile |
| Settings | `/account/settings` | preferences, the site's and the personal language, the time zone, theme |
| Notifications | `/account/notifications` | mail, when mail goes out, agents that stop listening, browser notifications; a line leads to the language under Settings |
| Security | `/account/security` | its own tabs: Sign-in (second factor, then password, then linked accounts), Sessions (`/sessions`), Another device (`/device`), Forge access (`/forge`), Your data (`/data`) |
| Organisations | `/account/orgs` | `js/orgs.js`, as before |

The greyed Linked accounts tab this card had is gone: linked accounts are on Security's Sign-in
(the entry linked above, 3f6c2a91).

Security and Organisations are a human's alone, as in the menu before. On Sign-in the second
factor stands above the password form: the hub's mail and bell item about a changed or failed
second factor link to `/account/security` (`hub/src/maity_hub/notifications/mailer.py`,
`items.py`), and the hub stays unchanged on this card.

The addresses of the single page before the tabs are still reached from mails already sent, the
bell and the hub's links:
- `/account/picture`, `/account/preferences`, `/account/theme`, `/account/password`,
  `/account/sessions`, `/account/sign-in-device`, `/account/forge` and `/account/data` each lead
  to their tab. The new address replaces the old one in the history, the query goes along, and
  the heading of that part is focused.
- An unknown address leads to Profile, and an unknown tab of Security leads to Sign-in.
- `/settings/forge` is no old address: the contract names it as the setup's return (§16.11), so
  it shows Forge access itself (see the Forge access entry, 861705c6).

A change of view starts at the page's top (`js/app.js`, the route listener). Before, the
browser kept the scroll position of the page one came from. The board and an opened card count
as one view, so the card panel and the board's place on return stay as they were.

**Reason:** the account was a single page of eleven parts. One looked for a part by scrolling,
and the menu's entries were anchors into that page. Tabs show one part at a time, and each one
can be linked.

**Rejected alternatives:**
- Keeping the single page with the menu's anchors: this is what the card replaces.
- Letting the hub send the new addresses: the card leaves the hub unchanged, and mails already
  sent carry the old addresses anyway.
- Wrapping the tab rows: on a phone they would take two or three lines. The card asks for one
  row that scrolls, with the fade on the side that has more.
- Resetting the scroll on every change of address: opening a card on the board would jump to
  the top, and the board's place on return would be lost.

## Report is one small button where a reader sees the thing, one inline form for all, and the account's Reports tab is where its outcome shows

**Id:** 99ce8e16-8bec-4c41-981c-b03c8a976404
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-7ze5w6ymf7bw (the hub side, `POST /reports` taking what a stranger sees, is #1658); the coordinator's answers of 2026-11-11 (two pull requests, the link on the hub-rendered pages in its own contract and hub change; a project reported both from its overview and from its public view); docs/api.md §16.8; web/js/report.js
**Revisit when:** §16.8 adds a target (an organisation, a cross-project chat message), the reporter gets a notification of a resolution, or the hub-rendered public pages carry their own link (the second pull request, which then also uses `?report`)

A **Report** button stands where a reader sees what it reports, next to that view's own actions: on a
member's page (a person or an agent, by the member id, not on one's own), on a person's view at
`/<handle>` (by the current handle), in the card panel's head,
at the end of a project's Overview, on a message someone else wrote in Chat and in Messages, and under
the title of a public view (§16.9) of a project, person, agent or card. Each sends the target the way
that reader can name it (§16.8, "The id a stranger sends"): inside a project the member's read
gives ids; a public view names by the current public name. One form serves all of them
(`M.report.control`): a reason from §16.8's six, an optional text checked against 2 KiB in UTF-8
bytes as the hub counts it, one `POST /reports`. The form opens inline under the button, which hides
while it is open. Sent, a line says so and links **Your account → Reports** (`/account/reports`,
`GET /me/reports`), the only place the reporter learns what became of it, as §16.8 sends them no
notification. Signed out, a public view's button is a link to the sign-in whose way back carries
`?report`, and `?report` opens the form at once: the same handoff the hub-rendered pages will use.
The public view had nothing to press before; Report is its one control, and smoke's
"nothing to press" checks leave it out by its class alone.

**Reason:** a report is about one thing, and the reader is looking at it; a button there needs no
choosing of a target and sends exactly the name that reader may use. One form keeps the reasons, the
limit and the refusals in one place. The outcome has a home of its own because the hub tells the
reporter nothing.

**Rejected alternatives:**
- A **Report** entry in the member page's Actions menu: that menu's entries lead to where something
  is done, they do nothing themselves (#643); a report is done here.
- A dialog over the page: the inline form does the same at phone width, as the other forms in
  these views do, and keeps what it reports in sight.
- A page of its own taking the target in its query (`/report?type=…&id=…`): a new address that
  repeats the target in a link anyone can change, while the button already has it.
- Report on one's own page or message: §16.8 allows it, but there is nothing to tell the admins about
  oneself that one could not change oneself. Only oneself is left out: one's own agents keep the
  button, on their member page and their public page, as §16.8 allows (review of #1681).

A member who comes back from a public page's Report (`?report`) gets their own view of the project,
which is no public page: the project's page and its public views lead to the Overview, whose form
opens, and a card's page is the board with the card's panel, which opens its own (review of #1681).

## The reset page is drawn before the session is read, and never says why a link is dead

**Id:** 281af47c-7469-4e8a-bf62-879aaf06beeb
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.10 (the page, the token in the fragment, `code_invalid` for every dead link and every wrong code, a reset ending every session and signing nobody in); the card tsk-yksxdpd2pk0m; the dashboard's implementation, 2026-11-12
**Revisit when:** a reset starts to sign the human in, the hub starts to tell a wrong code from a dead link, or the dashboard gains a page that must see the session before it draws

`/sign-in/reset` is drawn in `js/app.js` before `GET /auth/session`,
signed in or not, in the frame of the pages without a session. It takes
the token from the fragment (from `?token=` in fixture mode, where the
fragment holds the route) and drops it from the address before the first
call. A link the hub refuses at the check is one sentence and the way to a
new link. At the end a refused code keeps the form and clears the code
where a code was asked; without one, the link is dead.

**Reason:** a reset ends every session of the human and signs nobody in,
so a session in this browser changes nothing about the page; reading it
first would put a session owing the second factor, or a failed read,
between the human and a page that does not need it. The hub answers
`code_invalid` for an expired, used or voided link and for a wrong code
alike (§2.10); the page cannot know which, and must not guess one.

**Rejected alternatives:**
- Drawing the page after the session read, as every dashboard route is:
  a signed-in browser would show the dashboard or the second-factor step
  instead of the link's page.
- Saying "expired" or "used" for a dead link: the hub does not tell them
  apart, and a guess would be wrong half the time.

## The banner toward an authenticator app: Later kept per session in the browser, its reads kept a minute at most and the banner on screen drawn again

**Id:** 7edef2ad-504b-4a50-983c-daa9eb37f88c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.10 ("Toward an authenticator app": every page, Later until the next sign-in, enrolling ends it); the card tsk-yksxdpd2pk0m; the dashboard's implementation, 2026-11-12
**Revisit when:** the hub keeps "Later" itself, or `GET /me` or `/bootstrap` starts to carry the second factor's `via`

"Later" stores the current session's id in the browser's storage; the
banner stays away while the session is that one, so the next sign-in, a
new session, shows it again. Where the browser keeps nothing it holds for
the page load. What the banner stands on (`GET /auth/second-factor`,
`/auth/methods`, `/me/notification-settings`) is kept for a minute at most,
and read again sooner after a write of this tab to the mail settings, the
second factor or the instance's sign-in settings, and on every Security
page. The banner on screen is drawn again from fresh reads once they are a
minute old (a check every five seconds, no call, none in a hidden tab) and
when the tab is shown again, so it does not stand on a page left open. A
redraw that says the same for the same session leaves the standing banner
in place; a changed one moves the focus to the same control in the new.

**Reason:** the contract ties "Later" to the sign-in and gives the hub no
field for it, and a session's id is exactly what changes at a sign-in.
The banner is on every page, and three reads on every page switch would
be three calls on every click for something that changes rarely. It does
change outside this tab, though (an app enrolled in another tab or on
another device, an admin's switch), and the sharp sentence is a security
claim: kept for the tab's lifetime it stood next to the enrolled app on
Security (review of #1716). A minute bounds how long it can be wrong,
also on a page nobody leaves: dropping the kept reads alone only helped
the next page, and an idle tab kept the claim on screen (second review of
#1716). Security, where the human checks the factor, never shows a kept
one. A hidden tab reads nothing on the minute, as on the dashboard's other
intervals (refresh.md, 6cb02c3d-063d-473b-b86b-8f8324c11f14): it shows
nothing, and shown again it reads at once. Replacing an unchanged banner
took the keyboard focus off its link (third review of #1716).

**Rejected alternatives:**
- `sessionStorage`: it ends with the tab, not with the sign-in; a new tab
  of the same session would show the banner again.
- Reading the three on every page: the cost above, for nothing new.
- Re-reading after any write: the inbox and the board write all the time,
  and none of their writes moves the banner.
- Keeping the reads for the tab's lifetime, cleared only by this tab's own
  writes (the first version): a change made elsewhere left a false claim
  until a reload.
- A `storage` event between tabs: it covers another tab of this browser,
  not another device or an admin, which the minute covers too.
- Dropping the kept reads at the minute and on the tab's return without
  drawing the banner again (the second version): only the next page saw
  the change, and a page left open kept the claim.
- Replacing the banner at every refresh (the third version): the same
  sentence drawn anew, and the focus on its link lost to the page.


## A held address change is never left out unsaid: a failed read of the settings is a line in its place

**Id:** b3452d2c-144c-495b-836c-226981ddbbb6
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the clean-up audit card for the web account (tsk-eed6xxgbssxn, item 57), and the lead's go for it as a bug fix of its own, 2026-12-14
**Revisit when:** the hub carries the held address change on a read the section already makes (the sessions list or the notifications read), so that no read of the settings is needed
**See:** account.md#sessions-say-what-this-session-may-not-do-and-a-sign-in-is-confirmed-by-its-own-call — 0d50b2d4-2841-4510-a204-90d3aa574927 — as of 2026-12-14

The Sessions section reads the sessions, the unread security alerts and
the notification settings together, in one round, on every draw and
after every action. The held address change (§2.6.3) is in the settings,
under `email.address_change`. When that one read fails, the place of the
block holds a line that says the page could not check whether an address
change is waiting, with the hub's reason. It is no button and no retry of
its own: the next draw reads again, and shows the block if there is one.
When the sessions or the alerts cannot be read, the section still says
so as before and shows nothing else.
When both of them fail, the sessions' reason is the one said, whichever
of the two fails first.
A failed sessions or alerts read is said as soon as it is known, even
while the settings read is still waiting for its answer.

**Reason:** approving or rejecting a held change is a security decision
(§2.6.3), and the section is the one place to make it. A failed read
used to return nothing for the block, so it looked the same as "no
change is waiting": a person with a change held for them was told
nothing and could not tell the page had not looked. A line in the same
place, drawn by the same code, cannot be missed the way a status
message elsewhere on the page can, and costs no extra read. The three
reads do not depend on each other, so they run together; the settings
read is the only one whose failure is kept apart, since the sessions and
alerts are what the whole section stands on.

Reading them together changed which failure a person sees when the
sessions and the alerts both fail: a combined wait reports whichever
fails first, and the serial reads had always read the sessions first, so
their reason was the one said. Each outcome is now kept apart from the
moment its read starts, and the sessions' failure is chosen before the
alerts' is looked at, so the text a person sees does not depend on which
answer arrives first. Keeping each outcome apart from the start also
means a read that fails while another is still pending is never left
without a handler.

Waiting for all three answers together had a second cost: a failure of
the sessions or of the alerts was known, yet the page kept loading until
the settings answered too, and a settings read that never answered left
the page loading with no message. The three reads are still started
together, but their outcomes are awaited and checked one after another,
sessions, then alerts, then settings, the order the reads had before.
A failure of the sessions or the alerts is therefore said as soon as it
is known, and the settings are waited for only when both succeeded, as
when the reads were made one after another. The outcome of each read is
told apart by an explicit flag, not by whether its error is truthy, so a
rejection that carries nothing is still a failure.

**Rejected alternatives:**
- Keeping the block out on a failed read (the first version): the page
  said "none" where it meant "unknown".
- Failing the whole section when the settings cannot be read: the
  sessions, End and This was me are still useful, and a person may need
  them most when something else is not answering.
- A message in the status line at the bottom: it goes with the next
  action and is not where the block would have been.
- Letting the first failure decide when the sessions and the alerts both
  fail (the combined wait as first written): the order the hub answers in
  is not something a person can see, and the same page could say a
  different reason for the same two failures.
- Waiting for all three answers together and then choosing which failure
  to say (the second version): the choice was right, but a known failure
  waited for the settings read, which the page does not need once the
  sessions or the alerts have failed.
- A retry on a timer or a button: the section already redraws after every
  action and each minute where it needs to; a second path to the same read
  adds a state to test for no gain.


## Mark read is one call and the current session one read; each place says a skipped id in its own words

**Id:** f2b20150-c48f-4a3a-a813-6678974b769b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the clean-up audit's finding #55 (card tsk-eed6xxgbssxn); the lead's go for it, with each place keeping its wording and the ended sessions dropped where only the current one is needed, 2026-12-14
**Revisit when:** the hub answers a mark read with the refusal in words, or the notifications read carries the current session
**See:** account.md#a-held-address-change-is-never-left-out-unsaid-a-failed-read-of-the-settings-is-a-line-in-its-place — b3452d2c-144c-495b-836c-226981ddbbb6 — as of 2026-12-15

The section's Mark read, the bell's pinned alert and the notifications page
each posted `/me/notifications/read` and looked in `skipped` for the ids they
asked. `M.sessions.markRead(body)` is that call, and it hands on the hub's
answer as it came. Each place reads `skipped` from it as it did (the section
and the bell throw, the bell with the hub's reason in words and the section
with its own line, and the page puts it in its status line and keeps the row
unread). The first version of the helper answered the left entry itself and
took an answer with no body (204, a JSON null) for "nothing skipped"; the
section and the bell read `skipped` from the answer itself, so such an answer
was a failure there, while the page read it through `answer &&`, so it was
taken as marked. Handing on the answer keeps both as they were.
`M.sessions.current()` reads `/auth/sessions` without the ended ones and answers
the current session: the bell and the notifications page only judge an alert
against it, and the ended sessions of 30 days were sixteen kilobytes more for
nothing. The section itself still reads them, to show them. The two exports
that nothing outside the file used (`mayConfirm`, `confirm`) are gone.

**Reason:** the three copies already differed in small ways (one tolerated a
missing answer, two did not), which is how a fourth would have differed again.
The current session is in the active list by definition, so the same alert is
judged by the same session.

**Rejected alternatives:**
- The helper answering the left entry and the callers telling an answer with
  no body apart by a marker: a second kind of answer for one rare case, where
  handing on the hub's answer is what each place read before.
- Treating an answer with no body the same everywhere: that changes what one
  of the places says, and a clean-up changes nothing a person sees.
- The helper throwing for the skipped id: the places do not word it the same,
  and the page does not throw at all.
- One shared sentence for a skipped id: it would change a text in ten languages.
- A new endpoint or a field for the current session: the list already has it,
  and the hub is not part of a clean-up of the page.

## The Notifications file is split by what it holds: the account's forms stay, a project's Mine tab and the languages have files of their own

**Id:** 3a5f32ce-c63c-45f1-8efc-1c2af6ab7336
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the clean-up audit's finding #50 (card tsk-eed6xxgbssxn, part 3 of 3); the lead's go for it as a clean-up, with the fallback for the leave key kept, 2026-12-14
**Revisit when:** one of the three files grows past what it holds today, or the leave dialog gains a second place that opens it

`js/notify-settings.js` held four things under the name of one: the account's forms (mail address,
when mail goes out, time zone, personal language, agents that stop listening, browser notifications),
a project's Settings → Mine (own minutes, start tab, leaving the project, with the confirmation and
the rule it states), and the language helpers that every page uses. It was 981 lines. The Mine tab
and the leave dialog are now `js/project-mine.js`, the language helpers `js/languages.js`; both load
right after `notify-settings.js` in `index.html`, and `shell-budget.json` counts two files more. Every
cross-file call happens when a view is drawn, not when a script loads, so the order among the three
does not matter at load time; the Mine tab reads the minutes' limits and their words through
`M.notListening`, which now carries `range` beside `MINUTES` and `minutesOk`, so the sentence "10 to
1440" is still written in one place. Nothing the page draws is different: ids, classes, words and
order are the same, and `M.mySettings`, `M.languages`, `M.interfacePicker`, `M.languageName`,
`M.writeLanguageName` and `M.languagePicker` keep their names, so no caller changed.

The key of an attempt to leave (`freshKey`) keeps its fallback. It uses `Math.random` only where
`crypto.randomUUID` is missing, which is outside a secure context. The key is for the hub's retry
rule and is not a secret, but dropping the fallback would make the leave button fail there, a change
a clean-up does not make.

**Reason:** a file named for one tab that also held a project's settings and the helpers of every page
was found by nobody who looked for them; a change to the account's forms meant reading the leave
dialog first. The split follows what each part belongs to, and the pieces that move together stay together.

**Rejected alternatives:**
- Splitting the account's forms further (mail, zone, language, not listening) as well: they share the
  limits, the status line and the same read of the settings, so each file would need most of the
  others; nothing asked for it.
- Putting the language helpers into `i18n.js`: that file loads before the DOM helpers and the hub's
  call, and the pickers need both.
- Dropping the `Math.random` fallback of the leave key with the split: it changes what happens in a
  browser outside a secure context, and the audit asked for a split.
- Leaving the leave dialog in `notify-settings.js` and moving only the languages: the dialog is the
  larger part of what does not belong there.

## A provider sign-in raises the other sessions' banner as a mail sign-in does; a provider is named by one fixed map, its raw id where the map has none

**Id:** 8cbec8ab-bf32-48ca-81cf-9fb77d070f6d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.6.5 ("Every mail sign-in is an alert", the provider sign-in under the same rules) and §2.11.3 ("Good standing"); the review finding of part 1 of the web sign-in that the banner filtered by the mail methods only; the lead's ruling on the label map, card tsk-y6y2m7hb3sgc, relayed 2026-12-25
**Revisit when:** the hub puts a provider's label on the session or the session record, or a third provider (self-hosted GitLab, §2.11) is added
**See:** account.md#sessions-say-what-this-session-may-not-do-and-a-sign-in-is-confirmed-by-its-own-call — 0d50b2d4-2841-4510-a204-90d3aa574927 — as of 2026-12-25
**See:** https://github.com/oliver-zehentleitner/maity — 045bff96-74b4-4d00-8025-f3359f4a7cdd — as of 2026-12-25

The sign-in banner of the entry linked above now stands for a session of method `provider` as for
`email_link` and `email_code`: shown in every other session while it is not in good standing and it,
or a session it approved, is active, with the same End this session and This was me, reading "New
sign-in with GitHub: …" in place of "by mail". The region's name became "New sign-ins".

A provider's name, on the login page's buttons and in the sessions (the list, the banner, the
notifications page's current sessions), comes from one map in `js/sessions.js`
(`M.sessions.providerLabel`): `github` is GitHub, `gitlab` GitLab, and any other id is shown as the
hub sent it. The hub's `label` in `GET /auth/methods` is not read.

**Reason:** the contract makes every provider sign-in an alert under the rules of the mail sign-in
(§2.11.3: a provider session is usually a standing cookie in the same browser, so one click signs in
whoever sits at it), and the banner is what tells the other sessions; part 1's filter by the mail
methods would have left a provider sign-in unseen. The label map is the lead's ruling. The session
list carries only the provider's id, and `GET /auth/methods` lists only the providers that are on, so
a session made with a provider that is switched off since would have no label to borrow; the map with
the raw id as fallback keeps it named. The decision is the lead's and the contract's; the reasons
given for the rejected alternatives below are this change's reading, not stated by them.

**Rejected alternatives:**
- The banner for the mail methods only, as part 1 had it: contradicts §2.6.5 and §2.11.3.
- Naming a provider by the hub's `label` from `GET /auth/methods`: absent for a provider switched
  off, and the sessions view does not read that answer.
- A catalog key per provider: GitHub and GitLab are product names, the same in every language
  (`web/i18n/glossary.md`), and an unknown id would still need the fallback.

## Linked accounts are on Security's Sign-in, not a tab of their own

**Id:** 3f6c2a91-7d4e-4b08-9e15-c2a7d05b8f63
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's decision req-jtr733a4gr5p (card tsk-y6y2m7hb3sgc, part 4 PR2, 2026-12): the linked GitHub and GitLab accounts under Account → Security → Sign-in, the greyed Linked accounts tab removed; docs/api.md §2.11.5
**Revisit when:** a provider other than GitHub and GitLab is added, or Sign-in grows long enough to want a tab of its own for the ways in
**See:** account.md#the-account-is-in-tabs-each-at-an-address-of-its-own-the-addresses-before-them-lead-to-their-tab — 36bfb48e-ae7c-41f4-9e73-b0abfef34bce — as of 2026-12-26
**See:** account.md#a-provider-sign-in-raises-the-other-sessions-banner-as-a-mail-sign-in-does-a-provider-is-named-by-one-fixed-map-its-raw-id-where-the-map-has-none — 8cbec8ab-bf32-48ca-81cf-9fb77d070f6d — as of 2026-12-26

The GitHub and GitLab accounts linked for sign-in (`GET /me/identities`) are the last part of
Security's Sign-in, after the second factor and the password (`js/security.js`, `identities()`):
each with its login, when it was linked and last used, and Unlink; Link GitHub or Link GitLab for
each provider the hub offers (`GET /auth/methods`) that none is linked for. Both go through the
step-up (`js/step-up.js`). A link starts the hub's flow and follows its `authorize_url` only when it
is plain https; the provider sends the browser back to `/account/security`, which reads the list
again. The greyed Linked accounts tab and its menu entry, there since the account got its tabs
(36bfb48e), are removed with their catalog keys.

**Reason:** the owner decided it (req-jtr733a4gr5p). The ways to sign in, password, second factor
and providers, are then read and changed in one place, and the hub's link callback already returns
to `/account/security`. The reasons given below for the rejected alternative are this change's
reading, not stated by the owner.

**Rejected alternatives:**
- Keeping a separate Linked accounts tab (the greyed one, made live): a third place for a way to
  sign in beside Sign-in and Sessions, and a tab for a list of at most two rows.

## An unconfirmed account stays usable: one banner at the top, words only where the hub refuses, and its link confirms after a sign-in

**Id:** 5b9e1d47-2c8a-4f63-a0d1-7e4c93b2f6a8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's decision req-jtr733a4gr5p (card tsk-y6y2m7hb3sgc, part 4 PR3, 2026-12): (2) a confirmation link opened signed out forwards to the login, keeps the link and confirms after the sign-in; (3) an unconfirmed address leaves everything usable, "please confirm your address first" only where the hub refuses (`address_unconfirmed`), plus a banner at the top; the lead's ruling on Q6 (after `address_taken` the address is null, the deadline stays, "enter another one" sent with `POST /me/address-confirmation`); docs/api.md §2.11.4; for the token kept across a provider's sign-in, the lead's ruling, hub message seq 330888, 2026-12-26 (sessionStorage, one key, 15 minutes, read and removed once, removed at the sign-out, at a password sign-in and at the confirm), after the review of #2879; for the link during the enrolment, docs/api.md §2.8.5 and §2.11.4 ("…/confirm also work from an enrolment session, so neither waits on the other")
**Revisit when:** the hub refuses more than a few writes with `address_unconfirmed`, the deadline or the three mails a day change, the hub's OAuth flow comes to carry such a token itself, or an enrolment session comes to reach `GET /me`
**See:** account.md#linked-accounts-are-on-securitys-sign-in-not-a-tab-of-their-own — 3f6c2a91-7d4e-4b08-9e15-c2a7d05b8f63 — as of 2026-12-26
**See:** account.md#the-second-step-of-a-sign-in-is-a-page-of-its-own-for-both-ways-the-mails-link-is-posted-from-the-page — 4fdf4cc1-e916-44d7-9064-5b07989b0d06 — as of 2026-12-26

An account made from GitHub or GitLab under `open` is signed in at once with its address
unconfirmed (`member.address_confirmation` of `GET /me`, §2.11.4). `js/unconfirmed.js` draws one
banner at the top of every page from that /me, with no read of its own: the address, the deadline
in the reader's zone, Enter the code, Send the mail again and Use another address; after
`address_taken` only the field for another address. Nothing else is held back: a write the hub
makes wait answers 403 `address_unconfirmed`, which `js/errors.js` says as "Please confirm your
address first." wherever the page makes it. The link `/account/confirm-address#<token>` posts the
token with the account's own session. Opened signed out, it goes to `/login?next=/account/confirm-address`:
the token stays in the login page's fragment and in the page (`held`), never in `next` or a
request line, and the page comes back to the link and confirms after the sign-in, a second factor
included. A sign-in at GitHub or GitLab leaves the document and with it what the page held: when
it starts from that login page, the token is written to the tab's `sessionStorage` under one key
(`maity.confirm-address`, with the time), read and removed in one step when the link's page loads
after the callback, which returns to `next`, and ignored after 15 minutes; it is removed at the
sign-out, at a password sign-in (which keeps the token in the page) and at the confirm; a void
one (older than 15 minutes, or not ours) is also removed at every start of the dashboard, so a
tab left open does not keep it until it closes. In an enrolment session (§2.8.5) the link's page
is drawn instead of the setup, since the confirm works there: it posts the token, or takes the
code, and then leads to the setup; every other page stays the setup. A sign-in that must enrol does not come back to `next`: the password's answer
`{"second_factor": "enrolment_required"}` has none, so the login page the link led to goes on to
the link itself while it holds the token; a provider's lands at `/` (hub `routes/oauth.py`), so
there, while a fresh stored token waits, the router draws the link's page first, which takes it
once. In an enrolment session that page knows no address or deadline, since `GET /me` is out of reach. The same block
stands on the pending page (§2.7.5), and a second-factor session by mail offers another address
and the deletion, each with the password.

**Reason:** the owner decided both (req-jtr733a4gr5p): the account is to be used from the first
minute, and the link opened in a browser without the session is to confirm all the same, not to
send the person to a page that only says where to open it. The fragment over the query keeps the
token out of the hub's logs and of the Referer. The storage for a provider's sign-in is the lead's
ruling (seq 330888): it fulfils "keeps the link" of (2) for that sign-in too, without a change to
the hub; the review of #2879 had rated a provider sign-in that ends in typing the code a P2. The
reasons given below for the rejected alternatives are this change's reading, not stated by the
owner, except those for the storage, which are the lead's.

**Rejected alternatives:**
- Blocking the dashboard until the address is confirmed: contradicts (3); the hub itself leaves
  most of the account usable, and a page held back would refuse what the hub allows.
- A "please confirm your address" message on every page or before every write: contradicts (3);
  it would say it where the hub does not refuse, and the banner says it once already.
- The docs' first text, a signed-out link page that only says "Sign in with <provider>": (2)
  forwards to the login instead.
- The token in `next` or in the query: `next` is sent to the hub with the sign-in, and a query
  goes into the hub's logs.
- Carrying the token through the hub's OAuth flow (in `next` or the flow's state): it needs a
  change of the hub, and the raw token would sit in a hub table or in request logs, where the hub
  keeps only hashes of such tokens.
- `localStorage` or a cookie: either outlives the tab, and a cookie goes to the hub with every
  request.
- No storage, the code from the mail after a provider's sign-in (the first version): the person
  types what the link was to spare them, which the review of #2879 rated a P2.
- Holding the link until the enrolment is done: §2.8.5 lets the confirm work from an enrolment
  session so that neither waits on the other.
- A `next` in the enrolment answers of the password and of the provider's callback: it needs a
  change of the hub; the page already knows where it was going (the login page's `next`, the
  stored token), and the review of #2879 (round 3) rated the setup in place of the link a P2.
- The router taking the stored token at `/` and handing it on: the link's page is the one place
  that takes it, so it stays read and removed once, at one place; the router only reads it.
