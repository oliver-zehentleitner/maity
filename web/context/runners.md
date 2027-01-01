# Runners

## Project → Runners is the project admin's tab; refreshes redraw in place, and a missing list fails loud

**Id:** 1cf107b2-991d-42e4-aa35-9dd8f84216eb
**Type:** decision
**Type:** constraint
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §15.3 and §15.4; the review of web PR #96, 2026-10-22; the dashboard's implementation, 2026-10-22
**Revisit when:** a runner's owner who is no admin asks to detach from the dashboard, or the hub sends events for runners' presence or placements

The tab is offered to owner and admin only (`members:admin`), although
the hub also lets a runner's owner detach it. A runner's owner who is no
admin of the project is left out of this tab. Allowing is the hub's grant; the
runner checks its own `[limits] projects` again. A runner the hub allows
but whose configuration does not list the project is therefore warned
about: it starts nothing here.

Presence and placements send no events, so the view re-reads every 30
seconds. A card is redrawn only when its data changed, the focus stays
on the same control, and the Allow form is rebuilt only when the set of
free runners changes, keeping the runner chosen. Detach reads the count
of agents again before it asks. A 404 on the list is an error like any
other: the dashboard ships with its hub, which has attachments.

**Reason:** a redraw every 30 seconds that rebuilds the form takes the
choice and the focus away from someone using a keyboard or a screen
reader, and an Enter after it could allow the wrong runner. A 404 that
reads as "not yet" would hide a broken route now that the hub has it.

**Rejected alternative:** the tab for every member, with Detach where
the hub allows it. In V1 that only adds a view nobody else can use, and
an Allow nobody but the admin may send. Treating a 404 as an older hub:
that was right before the hub had attachments, and today it only
covers a regression.

## Runners in the gear menu, not in the projects' row

**Id:** a6c7bf3a-9742-4535-ae21-110bd809dc47
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request (tsk-cb6myw32def0), 2026-10-27

The link to `/runners` sits in the header's gear menu, beside the
instance administration, and no longer in the row that lists the
projects. The menu marks it as the page shown.

**Reason:** a runner belongs to the person who runs it, not to a project;
the projects' row lists projects, and the gear menu holds what is not a
project's.

**Alternatives:** unknown.

## The project's runners are a tab of its Settings at settings/runners; the old /runners view is gone without a redirect

**Id:** 1245c407-69b3-4219-b052-b7b74c8a9c6b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the owner in the project chat, 2026-11-19, relayed on the card tsk-ert2k23kr5m4 (the Runners page "should become a tab of settings"; asked about keeping the old address: no, no legacy); the tab's place, its permission and the hub's `404` are the implementer's, 2026-11-20
**Revisit when:** a runner's owner who is no admin gets a way to detach from the dashboard (1cf107b2), or the Settings tabs are regrouped
**See:** settings.md#a-projects-settings-are-in-sub-tabs-one-address-each-general-members-and-agents-way-of-working-moderation-runners-and-mine — bc864bf2-d64b-4947-b3d6-3d3a2e500eea — as of 2026-11-20
**See:** shell.md#the-header-gets-a--menu-to-bring-someone-in-invitations-get-their-own-page-runners-lose-their-tab — 3f6eadd3-d1d5-4389-bb65-626e9cdbc1dc — as of 2026-11-20
**See:** runners.md#project--runners-is-the-project-admins-tab-refreshes-redraw-in-place-and-a-missing-list-fails-loud — 1cf107b2-991d-42e4-aa35-9dd8f84216eb — as of 2026-11-20
**See:** https://github.com/oliver-zehentleitner/maity — e34ae588-4dbc-423c-8da8-29fc62436cb5 — as of 2026-11-20

What `/<owner>/<slug>/runners` showed (the attached runners, Allow it here,
Detach, the 30-second refresh, the "runners changed" notice) is the
**Runners** tab of the project's Settings, at `settings/runners`, between
Moderation and Mine, drawn by `js/project-runners.js` under the Settings
heading and tab row. It is offered to `project:admin` alone, the rule the
old route had (1cf107b2); anyone else who types the address is led to the
first tab they are shown, as for every Settings tab. The link "This
project's runners" on General is gone, and every in-app link (the start
on a runner's "Allow one under …") points at the tab. `runners` is no
project view any more: the dashboard's NAV has no entry for it, and the
hub's `never_a_page` answers `/<owner>/<slug>/runners…` with `404` and the
shell, as it answers `members` (§16.11). The word stays reserved as a
slug, so no project can take it.

**Reason:** the tab and the removal without a redirect are the owner's
(confirmed); why he wanted a tab was not said (unknown). Read from the
code (inferred): since the Settings became sub-tabs (bc864bf2) the
runners were the one project-admin part reached by a link out of
Settings to a page of their own, under a Settings tab mark that was not
a tab. The `404` follows the alpha rule (e34ae588): an address the
dashboard no longer serves is not found, not kept alive.

**Rejected alternative:** keeping `/<owner>/<slug>/runners` as an alias
or a redirect to the tab: the owner's "no legacy". A tab back in the
project's row: taken out on 2026-10-31 (3f6eadd3). A section among the
General forms: the runners are a list with its own reads, refresh and
status line, not a form saved through the project's `PATCH`. Leaving the
hub's shell at `200` for the old address: the dashboard would say "not
found" where the hub says the page exists, against the rule that the
path's words alone decide the status.

## Pair a runner offers the service way first, chosen by the person; its file replaces install's after install

**Id:** 108b029e-4a36-4b22-ae92-f3a72afb4d7d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-2k0jcaxfd0ja (the owner's request req-0d53nenzt328, 2026-11-22: a fresh Debian 13 runner host was paired by the terminal steps, had no service, and `install` then refused a hand-made `maity-runner` user; the card names the two ways, the service recommended, macOS terminal only, the file at `/etc/maity-runner/runner.toml`); `cli/src/maity/runner/install.py`. How the choice is made and the file's order and contents are the implementer's. The re-pair's ways, the order of `check`, the starting directory and the pairing lines built by the page follow review A2144 of #2123 (2026-11-23).
**Revisit when:** `maity-runner install` writes `[limits]` and a harness itself, adopts an existing user, or a launchd service exists; or the hub learns the runner host's system before pairing

The Runners view's pairing panel offers two ways as radio buttons, **As a service on Linux
(recommended)**, checked, and **In a terminal** (the only way on macOS). Both step lists are drawn
once; the choice hides one, so the pairing line in either is cleared by the same "paired" or
"expired" update. A re-pair offers the same two ways (review A2144 of #2123): as a service, the
service is stopped, its credential moved aside (`pair` refuses while one is there) and `pair` run as
`maity-runner` with `--config /etc/maity-runner/runner.toml`, so the new credential lands in
install's state directory. Rejected: the terminal's steps only, as first built, which on a service
paired into the person's own `~/.local/state` and left the service on its revoked credential.

- **The person chooses; nothing is detected.** The browser's system says nothing about the machine
  the runner goes on (a Mac's browser pairing a Linux server is the usual case). Rejected: choosing
  from `navigator.platform`/`userAgentData`, which would pick the wrong way exactly then.
- **On the service way the file is written after `install`, replacing install's file**, with a
  copy of it kept as `runner.toml.install`. `install` writes its own file, pairs and enables the
  service but starts it only once `[limits]` and a harness are there; the dashboard's file then
  completes it, and a restart starts it. Rejected: writing the file first, which `install` would
  keep (it keeps a file that differs) and start at once, but which moves the one step that can fail
  on the person's own file (`install` refuses a file whose `state_dir` or hub is not its own) before
  the pairing, and an `install` run again over it would only say "kept". Rejected: the terminal's
  `set -C`, since the file to replace always exists by then.
- **The service's file keeps install's `state_dir` and `workspaces`.** The terminal's file holds
  only keys without a default; here the defaults resolve under the service user's home to other
  directories than the ones install paired in, and `serve` would not find the credential.
  `web/tools/starter_configs.py` checks both paths against install's.
- **`install = true` for Claude Code on the service way**: the service user has no Claude Code of
  its own, and the runner's managed copy (from the vendor, checked) is the one tool of the two it can
  install that the starter names. The login then comes as its own step, with the managed binary's
  path. Rejected: asking the person to install Claude Code for `maity-runner` by hand, which on the
  host this card came from was the step that went wrong. (The file's contents, "only keys without
  a default" and Claude Code alone, are superseded by 5c634cc4: the proposal is the complete file.)
- **Every pairing line pipes the code to `--code-file -`.** `printf` is a shell builtin, so the code
  is in no process's arguments. The terminal's and the re-pair's `pair` lines are built by the
  dashboard from the enrollment's `pair_url` and `code` too (review A2144). Rejected: showing the
  hub's `pair_line`, which carries `--code`; changing it would be a hub change for what the page
  can say itself. The URL and the code go in single quotes, a quote in them escaped.
- **`check` comes last on the service way, after the tool's and the forge's login** (review A2144).
  With `install = true`, `serve` installs Claude Code in the background after its start: a `check`
  run before that skips the sandbox checks ("not installed yet"), and one run before the login fails
  on its headless probe run. Rejected: `check` right after the restart, as first built.
- **Commands as `maity-runner` start in a directory that user can enter**: `cd / &&` for `check`
  and gh, and Claude Code in `maity-runner`'s home (`sh -c 'cd && exec …'`), since `sudo` keeps the
  caller's directory, which an Ubuntu home (0750) keeps `maity-runner` out of, and Claude Code asks
  to trust the folder it starts in. Rejected: `sudo -D`, which sudoers allow only with a `runcwd`
  setting; starting Claude Code in `/`, which would make the person trust `/`.
- **The configuration's command writes with `tee` into install's file, mode untouched.** `tee`
  keeps an existing file's owner and mode (root, 0644, as install writes it) whatever the umask, and
  `cp -p` fails without install's file, so nothing is written then; `starter_configs.py` runs the
  command under umask 002 against a 0644 stand-in, twice. Install's copy is made only once
  (`test -e … ||`), so a second paste keeps it. Rejected: a `chmod` after `tee`, which would only
  repeat what the file already is; `cp -n`, whose exit status differs between coreutils versions.

## Pair a runner is one button at the Runners page's head, its form open at once without a runner or at /runners/pair

**Id:** a7a3cb2a-317f-4939-b18b-8a74dd87856e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's card tsk-raghxwjf3e0e, 2026-11-28 (the panel works like Join an agent: one button at the head, the panel hidden until pressed; every way it opens today stays; the empty state left to the implementation to decide and say in the pull request); the dashboard's implementation, 2026-11-28; the review of pull request #2263, 2026-11-28 (the menu's Runner did nothing after a Cancel; keep the address consistent or reopen the form)
**See:** agents.md#join-an-agent-is-one-form-the-agents-profile-first-a-start-on-a-runner-its-last-part — 6a3baa58-467c-4e73-855b-9e8447854738 — as of 2026-11-28
**Revisit when:** the Runners page gets tabs or a second form at its head, the empty state gets its own words about pairing, or the project's Agents page stops opening its join panel without an agent of one's own

On `/runners`, **Pair a runner** is a button at the page head (`M.pageHead`, as on the Agents
and Team pages). It is a disclosure for the pairing form under the head: `aria-expanded`,
`aria-controls`, the focus in the name field when pressed, **Cancel** or a second press closes it
and gives the focus back to the button. The form is the one shown before, and what is typed stays
across a close. It is closed by default and open at once in two cases: at `/runners/pair`, where
the header's **"+"** › **Runner** and a project's **Pair one on the Runners page** now lead (the
name focused, since the person asked for the form), and when no runner is paired yet (no focus
move, since nothing was pressed) — on the first drawing, and again when a later read finds the
last runner gone; only on that change, so a Cancel on the empty page holds through the periodic
reads.

The address follows what the person does with the form: the button opens it at `/runners/pair`,
**Cancel** or the second press closes it at `/runners`. The entry is changed in place
(`M.route.go` with `quiet`): nothing is drawn again, what is typed stays, and Back leaves the page
as it would have before. The form opened at once on an empty page leaves the address as it is.

**Reason for the address:** the router skips a link to the address one is at (`js/route.js` go,
as a browser does with the same fragment). With the address left at `/runners/pair` after a
Cancel, **"+"** › **Runner** led nowhere and the form stayed closed (review of #2263). With the
address following the form, a link to `/runners/pair` is a real change whenever the form is closed
by the person.

**Reason:** the maintainer asked for the Join an agent behaviour. The empty state, "No runner
yet. A runner is a small service on your machine that starts agents for you.", says what a runner
is but not how to get one, and on an empty page the only thing to do is to pair. The project's
Agents page opens its join panel at once without an agent of one's own; the Runners page does
the same, so the two pages behave alike. The "+" menu's Runner, and the project's link to
pairing, used to land on a form that was always open; with the form closed by default, a plain
`/runners` link would have needed a second click, so they lead to an address that opens it.

**Rejected alternatives:**
- The form closed on an empty page as well, with only the button: the empty state does not point
  to the button, so a first-time visitor reads a definition and has to find the way to pair
  themselves.
- A new sentence in the empty state pointing to the button: new text in ten catalogs for what
  opening the form says without words, and still one click more.
- A query (`/runners?pair`) instead of a path: the dashboard's other "open this form" addresses
  are paths (`/<owner>/<slug>/agents/join`), and the hub already serves the shell under
  `/runners/…`.
- The address left at `/runners/pair` after a Cancel, and the form reopened when the menu's
  Runner is chosen at that address: it needs a same-address exception in the router or a click
  hook on one menu item, and the address would still claim an open form that is closed.
- A new history entry for each open and close (`pushState`): Back would draw the view again and
  lose what is typed, and opening a form is no stop a person expects Back to step through.

## The dashboard proposes the complete runner.toml, built in the browser from what the person sees, text only

**Id:** 5c634cc4-0e9c-417d-8ae6-a74415efa3c5
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-9s7wtctmpc67 (the owner's decision req-rh7yrgswcwam, 2026-12-03, after setting up a runner by the hub's own guide: the minimal file lacked `[git]`, the repository grants and the models, which were copied from another runner by hand; the card names the contents, text only with a copy button, no secrets, `install` only where the runner has an installer, no hub-side storage or push); `cli/runner/src/maity_runner/config.py`; where the identity comes from, which tools are offered and the card's place are the implementer's, 2026-12-04
**Revisit when:** the hub learns a project-level git identity or a project's check commands, the runner gets or drops an installer for a tool it offers, opencode runs in a sandbox the runner switches on, or the runner's reader accepts or refuses another key
**See:** runners.md#pair-a-runner-offers-the-service-way-first-chosen-by-the-person-its-file-replaces-installs-after-install — 108b029e-4a36-4b22-ae92-f3a72afb4d7d — as of 2026-12-04

At pairing (and, as settings to merge, under **Proposed configuration** on one's own runner's
card; see below) the Runners page shows the whole file a working runner needs: `[limits]` with the projects, their
repositories and `max_agents = 4`; `[git]`; the tools the person ticks (Claude Code, Codex,
Antigravity) with modes and models, and on the service way `install = true` and
`update = "daily"` for those the runner has an installer for; a grant with
`pull_requests = true` per repository, its `allow` list a comment. It replaces the earlier rule
that the file holds only the keys without a default (108b029e, cli/context/runner.md f2a34d72).

- **Built in the browser, never stored or sent.** Its sources are reads the page already makes:
  the chosen projects (`GET /projects`), one's own agents' profiles (`GET /agents`, their
  `git_identity`), and on the card the runner's advertised tools and models. The person copies
  it. Rejected: a hub endpoint that renders or keeps a runner's configuration, which the card's
  boundary excludes and which would make the hub a party to what a runner may do (the runner's
  file is its own, `docs/api.md` §15).
- **`[git]` from one's own agents' profiles.** The hub holds no other git identity: a runner's
  is its configuration (§15.1). The identities of one's own live agents that are members of the
  chosen projects are offered, the most common first, in a list with "Nobody yet"; none, or
  Nobody yet, leaves `[git]` a comment that says what the agents commit as without it.
  Rejected: a placeholder identity written as a value, which `check` would accept silently and
  every commit would carry.
- **Never a file the runner refuses.** Every key is one `config.py` reads; a repository is
  written as `normalise_repository` names it, once, and one that is no host/owner/name is left
  out; an identity the runner's `_git_name`/`_git_email` would refuse is not offered; the last
  ticked tool cannot be unticked (`harness: required`); `install` only for `INSTALLERS`.
  `tools/starter_configs.py` (CI, `maity-runner check`) and `cli/tests/test_dashboard_proposal.py`
  (the runner's reader) load every case the page can write.
- **No secret.** The credential is written by pairing; the tools' and the forge's logins stay
  with the agents' user. The file's first comment says so. Nothing secret has a key in it.
- **OpenCode is not offered.** It has no sandbox the runner switches on and docs/runners.md asks
  for an OS user of its own, which the service's `single` layout is not; it also needs a model
  the page cannot know. Rejected: offering it with an installer like Codex, which would put an
  unsandboxed harness next to sandboxed ones by default.
- **`allow` stays a comment.** Which commands a project's checks need is not data the hub has.
  Rejected: proposing `make *`, which would grant a command the project may not use.
- **The file's comments stay English and outside the catalog** (rendering.md: the starter
  configuration is no text of the page), so `tools/strings-baseline.json` allows `runners.js`
  nineteen such literals (seven, then the card's merge header and comments, then its opt-in
  and suggestion comments, then its `# models: keep yours`, then agy's update-only comment).
  Rejected:
  translating them, which would make the file differ by the viewer's language and leave
  `starter_configs.py` checking only English.
- **On a paired runner's card: settings to merge, never a replacement** (review A3212, 2026-12-04).
  The page sees only what the runner reports, not its file: a replacement built from that
  dropped `require_local_approval` (the runner reads an absent key as false) and forced
  `kind = "local"`, `layout = "single"` over whatever backend and isolation the runner has. So
  the card names neither `[hub]` nor `[backend]`, has no command that writes the file (the copy
  button stays), says to change or add only its keys, and keeps every restriction the runner
  reports that has a key: `require_local_approval = true`, `max_agents`, its own `projects` and
  `repositories` (the hub's beyond them in a comment), each tool's `modes`, `default_mode` and
  `efforts`, and `install`/`update` from its `tools`. A runner that has not reported leaves
  approval and `max_agents` to its file in a comment, and so does a report without
  `require_local_approval` (review A3213: read as false, it dropped the comment). **The card never widens a local permission
  it cannot see** (review A3212 closure, 2026-12-04): merged into a file with
  `pull_requests = false`, the card's active `pull_requests = true` turned it on, since the
  runner does not report that setting; and before a report, the hub's attachments put in as the
  lists turned empty `projects` and `repositories` into two of each. So on the card each grant's
  `pull_requests` is an opt-in comment, and an unreported list or tool's `modes` (absent means
  supervised only) is a comment naming the hub's suggestions; when in doubt, a comment.
  `lead` and `allow` are never active either. Models follow the same rule (review A3213
  second closure): pairing's `opus` and `sonnet` for Claude Code, active on a card, widened a
  file's `models = ["haiku"]` (the supervisor refuses a model not in them) or broke its
  `default_model = "haiku"`, and widened the empty list a runner from before models were
  proposed reports. So a card writes a tool's `models` only as the runner reports them, none
  when it reports none, and `# models: keep yours` before it reports; `default_model`, which it
  does not report, never, and `default_mode` only beside the modes it reports. Rejected: an active key with the hub's values as a
  default, which a key-by-key merge applies over the runner's stricter one. Pairing, a new
  runner with no file but install's, keeps the complete file and its command. `cli/tests/test_dashboard_proposal.py`
  reads the card's cases merged key by key into a complete file. Rejected: the replacement with
  the reported values filled in, which still cannot know `[backend]`, ssh hosts, `agent_path`,
  `[limits.restart]` or any key the runner does not report; a diff command run on the runner's
  machine, which would be a second command to get right for both ways for little over a copy.
- **The service way's login step names the tools ticked there**: each one's version and login
  lines (docs/runners.md step 6); agy's starts the managed binary with no subcommand, since agy
  signs in when it is run. It is drawn again when the ticks change. **agy is installed like the
  others** (review A3231, 2026-12-04): main's runner gained an installer for it
  (`installers.py`, `antigravity`), so `INSTALLERS` names it and a service proposal gives it
  `install = true` and `update = "daily"`, with a comment that agy is an unsigned download (its
  SHA-512 comes from the vendor's own servers), needs a CPU with PCLMULQDQ (the install refuses
  one without) and updates itself (review A3213's security note). Rejected: keeping the earlier comment
  and words-only login, which told an operator on the documented managed setup to install a
  second binary.
- **A card writes `install` and `update` exactly as reported, off too** (review A3231 closure,
  2026-12-04). It wrote only `install = true` and `update = "daily"` and dropped a reported
  `install = false` or `update = "never"`: merged key by key over a file with them on, a runner
  reporting false/daily came out true/daily (an unsigned first download it had refused), and
  true/never came out true/daily. So each tool the runner reports gets both keys as reported;
  one it does not report gets neither, left to the file as other unreported fields are. agy's
  comment follows the pair: install = true has the full caveat; install = false with daily
  updates says the runner only updates an agy it installed earlier (keeper.py skips a missing
  one) and keeps all three caveats, since an update downloads like an install behind the same
  PCLMULQDQ gate (installers.py, review A3213) and agy still updates itself; false/never has none. Rejected:
  writing only the keys that enable, which a merge cannot tell from "keep yours".
- **At pairing, a way's proposal is drawn when the way is first shown**, so the terminal starts
  from what was ticked on the service way, as on the card (review A3213).
- **On the card, the page's own origin is the hub's URL**, since the dashboard is served by its
  hub; at pairing it is the enrollment's `pair_url` origin as before. The card keeps whether it
  is open, the way and what is ticked per runner across the 30-second redraw.

## Edit projects on the runner's card: one call per project through the existing routes, a partial save said per project

**Id:** 84b61f6c-0837-4030-9b4d-601186d2f7b4
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-8s2je4hdksx6 (the maintainer, 2026-11-17: with 20 projects a runner's projects should be changed in one place, not in 20; the card names the projects one administers, the existing routes, one confirm with the agents per project, the partial failure shown, the `[limits] projects` reminder and marks, and no new hub route unless reviewers find atomicity needs one); docs/api.md §15.4; the order, the data behind "may attach" and the marks' source are the implementer's, 2026-12-05
**Revisit when:** the hub gets a route that sets a runner's attachments in one call, the dashboard lets a member who is no admin attach a runner where the hub allows it (§15.4's join right), or the runner reports `[limits] projects` in another form
**See:** runners.md#project--runners-is-the-project-admins-tab-refreshes-redraw-in-place-and-a-missing-list-fails-loud — 1cf107b2-991d-42e4-aa35-9dd8f84216eb — as of 2026-12-05

On one's own runner's card, **Edit projects** lists the projects one administers
(`M.trust.governs` on the session's projects as `GET /me` last read them, at each drawing, at
Save, again once the agents for the question are read and before each write; a change on a
project no longer listed is dropped, neither asked about nor sent, and a save it leaves out says
so per project (review A3247): the hub lets the owner detach anywhere) with a box each,
ticked from the runner view's `projects`. What is not saved yet is only the boxes one changed;
**Save** sends `POST …/runners` for each of them newly ticked and `DELETE …/runners/{id}` for
each unticked, one after the other, attaches first, and holds the form (boxes, Save, Cancel)
from the press until it ends. Before any detach one `confirm` names, per project, the agents it
closes: each attachment's `active_placements` read at that moment, as the Settings tab's Detach
reads it, the runner's own list of agents there when that read fails, and that the count is
unknown when both failed. Afterwards the card lists per project what changed
and what the hub refused (its `code` and words), `already_attached` counted as done, and the
boxes are drawn from what the answers say and then from the next read. Projects the runner is
attached to that one does not administer are not listed and not touched. A project missing from
the runner's reported `capabilities.projects` is marked; a runner that reported nothing marks
none and says it cannot tell.

**Reason:** the card asks for the existing routes and no hub route. Without one there is no
transaction, so a save can go through in part; saying it per project with the hub's reason, and
drawing the boxes from what is attached now, leaves nothing the person has to guess. Calls one
after the other keep the result's lines in the boxes' order and send no second request while a
refusal comes in. The admin set is the card's (`members:admin`) and the one the dashboard
already uses for attaching at pairing and on the Settings tab (1cf107b2).

**Rejected alternatives:**
- A hub route that sets all of a runner's attachments at once: the card excludes a new route
  unless the review finds atomicity needs one. Each attach and detach is complete on its own
  (§15.4), so a partial save leaves a consistent state, only not the whole one asked for.
- Undoing the changes that went through when one fails: a detach has closed placements and
  stopped agents already, which an attach does not bring back.
- Every project where the hub would let the owner attach (the join right of §15.4): the card
  names the projects one administers, as the rest of the dashboard does; the API still takes
  the others.
- Parallel calls: the result's order would follow the answers, not the list.
- Keeping every box's tick as the draft (review A3248): after a periodic read, a project attached
  or detached elsewhere that one never touched would be detached or attached again by Save.

## Every command of the pairing steps is a line of its own with a copy button; the service is the normal way, serve the foreground try-out

**Id:** 77f557bb-a56c-42f1-aa7c-48da3c47ce54
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer, chat of 2026-11-17, via card tsk-vg1yqpf586wq (the step "Start it: maity runner serve." is not good: the command stood in the sentence with its full stop, and `serve` was shown as the way to run a runner); which steps got which lines, and the wording, are the implementer's, 2026-12-05
**See:** runners.md#pair-a-runner-offers-the-service-way-first-chosen-by-the-person-its-file-replaces-installs-after-install — 108b029e-4a36-4b22-ae92-f3a72afb4d7d — as of 2026-12-05
**Revisit when:** a launchd service exists for macOS, or the pairing steps get a command that only makes sense inside a sentence

In the pairing steps a command the person is to run is never part of a sentence: it is a
`pre.paste-line` with its copy button (`pasteLine` in `js/runners.js`), and the sentence before
it ends in a colon. A copy button names its line in its `aria-label`, which starts with the
visible "Copy", since a step may hold several; the pairing line's name is fixed words and never
holds the code or the URL (review A3246). No catalog text of a step has a `{command}` placeholder. The terminal way's
last two steps, `maity-runner check` and `maity-runner serve`, were the last ones written as
`<code>` inside "Check it: … says …" and "Start it: … ." and are lines now. The forge step's
`sudo apt install gh`, which stood in that step's sentence in parentheses, is a line of its own
too: optional, under a sentence of its own that says when it is needed and on which systems,
first in the step, and the login's sentence then stands directly above its two lines, so each
sentence introduces the lines under it (review A3245). Its exact literal is named in `NOT_PROSE` of
`tools/check.py`, because the shell pattern there takes `sudo apt install` as a command only
with three or more package names.

The service (`maity-runner install`, 108b029e) is the normal way on Linux. Its start step also
gives `systemctl status maity-runner` and `journalctl -u maity-runner`, and under a sentence of
its own `sudo journalctl -u maity-runner --no-pager`: the system journal is read by root and the
groups `systemd-journal`, `adm` and `wheel` only (journalctl(1)), so a person who installed with
sudo but is in none of them gets no entry of the service from the plain line, and the pager is
off because it would run as root. A service's re-pair restarts the service too, so its start
step has the same three lines (review A3245), under a sentence of its own: the re-pair's tools and
logins are there already, so it does not say the first pairing's installs and logins (review of #2123). The terminal's start is
said to be the foreground try-out, and `caffeinate -i maity-runner serve` stands beside it under
a sentence that names macOS, since the page does not know the runner's machine (108b029e: the
person chooses, nothing is detected).

**Reason:** a selection or a double click on a command inside a sentence takes the full stop
along, and the shell then gets `serve.`; a line of its own is copied whole and alone. A runner
started with `serve` in a terminal is only there while that terminal's command runs, which is
not how a machine that should start agents is set up; the project's own runner is a service.

**Rejected alternative:** keeping the command in the sentence and dropping the full stop in
the ten catalogs: the next sentence written around a command brings the punctuation back, and
there is still no copy button. `serve` as the main way with a pointer to `maity-runner unit`,
as the steps and docs/runners.md had it when the card was written: it leaves a first-time
person with a runner that ends with their terminal. A second sentence per system chosen from
the browser's platform: the browser is often not the runner's machine (108b029e).
