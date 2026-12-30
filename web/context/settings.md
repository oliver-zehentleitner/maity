# Settings

## Project settings are the project's last tab, not a panel from the gear menu

**Id:** ecbeaecb-2dcf-45ff-ae44-d8b2b455e218
**Type:** decision
**Status:** superseded
**Superseded by:** bc864bf2-d64b-4947-b3d6-3d3a2e500eea
**Evidence:** confirmed
**Source:** the maintainer's feedback of 2026-10-25 ("project settings da oben ist komisch, das muss eher runter auf die projekt ebene, z.B. nach Runners und Why ein Settings wäre logischer", tsk-r7qja01wwzvv) and bug report (a save in Project settings landed on the inbox, tsk-t407bnycxera); the dashboard's implementation, 2026-10-25
**Revisit when:** the settings grow enough to need sub-pages, or the designer renames the tab

The project's settings are a view, `/<owner>/<slug>/settings`, shown as the
last tab of the project's row, after Runners and Why, for every member:
what one may change is a form, the rest read only. The gear menu keeps
what is not the project's (runners, instance administration). A save
redraws the route it was made on, so it stays on Settings; the
overview's Set the repository goes there at the repository field.

**Reason:** the settings belong to one project, and every other thing of
the project is a tab; a panel opened from a global menu read as the
hub's. As a panel it lived under the header of whatever view was open,
and a save, which redraws that view, closed it and left the human on
the inbox.

**Rejected alternative:** keeping the panel and reopening it after a
save: it fixes the jump but not the place the maintainer found odd.

## A project's name is changed in Project settings; a card outside its project reads with it

**Id:** 9cf859f1-d5e0-420c-9ea3-d633cea94e33
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §6.25 (rename by a human owner, transfer by the namespace owner as a consent request, aliases, card references outside a project); the card tsk-cns4d1d7ht4j from the maintainer's chat; the hub's PR #487, 2026-10-28; the card tsk-9e5cd0b0hmzx, 2026-11-04 (the step-up entered in place)
**Revisit when:** another call of the section becomes sensitive (§2.8.4), or the transfer's targets change in §6.25/§6.26

Project settings has a **Project name** section for a human owner of
the project: the full name, the earlier ones, a rename of the slug that
follows the new address, and, for the namespace owner (for an
organisation's project, each of its owners), a transfer to another
human owner of the project, into an organisation the human owns or
administers, or, out of an organisation, into the human's own
namespace (KTW e47c8d0d says which of them moves at once), with the
request withdrawable from the same place. A step-up the hub asks for
is entered in place: the transfer goes through `M.stepUp.run`, which
asks for the code in the form and sends the transfer again once it is
given; Cancel ends it without a failure. A
card's or a request's id reads `<owner>/<slug>/<id>` wherever it is shown
outside its project (`M.ids.where` says so by the view's scope), written
by one helper (`M.ids.ref`). The hub never parses the prefix (§6.25:
the id stays the identifier); the dashboard reads `<owner>/<slug>/<id>`
in written text as a link into that project (KTW 50234f88 in
`rendering.md`, `js/ids.js`).

**Reason:** the name belongs with the project's other settings and to
the people the contract gives it to; one helper keeps the prefix in one
place, as the card asked, so a later change of its form is one edit.

**Rejected alternative:** a transfer that names anyone by handle: the
contract takes only a current owner of the project or an organisation
(§6.25, §6.26), so the list offers those owners and, of the
organisations, only the ones the human owns or administers, other than
the project's own and none that is suspended.

## A member's own settings in a project are a tab of their own, My settings, at `my-settings`

**Id:** df54f284-212c-4eab-995d-778dce37f7fb
**Type:** decision
**Status:** superseded
**Superseded by:** f37bbdb4-2ad3-432e-babf-dd58f6e3ff79
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-10-29 in docs/api.md §6.2 (personal settings are the defaults, a member overrides them per project); the card tsk-32g2cjbm52ft; the coordinator's ruling on the path, 2026-10-29; the coordinator's ruling in the review of #649 (no fallback), 2026-10-30
**Revisit when:** a member's own settings for a project grow beyond a few, or the project's Settings tab is offered to every member as their own

**My settings** (`/<owner>/<slug>/my-settings`, a project view in
§16.11) shows every human member their own settings for the project:
each either **Use my default**, the value from the account sent as
`null`, or a value for this project, with what applies now. The first
is how long one of one's agent instances here may stop listening
before one hears of it. The account's notification settings hold the
default and its mode (inbox, bell or off). A failed read of a
member's settings is shown as an error; there is no quiet note for a
hub without the route (e1699490 removes that mechanism everywhere).

**Reason:** the project's Settings are kept by its owner and admins;
one member's own choices are not the project's and must not sit under
them. A tab of its own makes them reachable from inside the project,
where one thinks of that project's agents.

**Rejected alternative:** `settings/me`, under the project's Settings:
no new word for the slugs to avoid, but its tab would be marked as the
one shown and mix the owner's page with a member's own. One list of
per-project overrides on the account: far from the project it is about. A quiet "this hub has
no settings of your own per project yet" (`M.dom.notOnHub`) where the
route is missing: the hub and the dashboard ship together, and such a
note would hide a broken deploy behind words that sound normal.

## Released is a mark beside the state, never a state; Project settings say it is never cleared

**Id:** 27ca6bd9-6e83-4a85-8620-f5e9f428362f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the released mark in the dashboard (PR #659, 2026-10-29) and the Grok review of it; contract in `docs/api.md` §6.1 and §6.9
**See:** https://github.com/oliver-zehentleitner/maity — de8abccf-94dc-4947-9926-463aa13edd8f — as of 2026-10-29
**Revisit when:** §6.1 lets the mark be cleared, or the hub's released rules text changes

The hub sets `released_at` once and keeps it through every state. The
dashboard therefore shows "Released" beside the state badge, in the
header and in the overview's State row, not as a sixth state. The
tooltip carries the released rules in the hub's words, so a reader sees
what the mark binds. Project settings say the mark holds "for good"
and offer no control for it. A project without `released_at`, or a hub
that does not send it, shows no mark.

**Reason:** no call clears the mark, so a control in the settings would
promise something the hub refuses. The overview is where a reader looks
up the state, so the mark belongs there as well as in the header.

**Rejected alternatives:**
- A `released` entry in the state select: it would be lost on the next
  move back to build, which the maintainer's decision rules out.
- The mark in the header alone: the overview is where the state is read.

## A project has one Settings view: Project for its admins, Mine at settings/mine for every human member

**Id:** f37bbdb4-2ad3-432e-babf-dd58f6e3ff79
**Type:** decision
**Status:** superseded
**Superseded by:** bc864bf2-d64b-4947-b3d6-3d3a2e500eea
**Evidence:** confirmed
**Source:** the maintainer's wish for only one Settings in a project (relayed on the card tsk-wzqeneerfacp, 2026-10-30); docs/api.md §16.11 after the contract #741 (the `settings` view with two tabs, the project's at `settings` for `project:admin`, the caller's own at `settings/mine` for every member, a caller without `project:admin` at `settings` gets `settings/mine`; `my-settings` is no project view any more); the alpha rule, no redirect from the old path
**Revisit when:** a member without `project:admin` needs to read a project setting the overview does not show, or one's own settings for a project grow into a page of their own
**See:** settings.md#a-members-own-settings-in-a-project-are-a-tab-of-their-own-my-settings-at-my-settings — df54f284-212c-4eab-995d-778dce37f7fb — as of 2026-10-30

The project's tabs end in one **Settings**, offered to its admins and to
every human member. Inside it two tabs, as links: **Project**
(`/<owner>/<slug>/settings`) for a member with `project:admin`, and
**Mine** (`/<owner>/<slug>/settings/mine`) for a human, one's own settings
for the project with one's default from the account. A member without
`project:admin` who opens `settings` is sent on to `settings/mine` and
sees no tab bar, having one tab. `/<owner>/<slug>/my-settings` is gone,
without a redirect.

**Reason:** two tabs called Settings and My settings side by side read as
one thing twice; one place with a part for the project and a part for
oneself is where a member looks for either.

**Rejected alternative:** keeping **My settings** as a tab of its own
(df54f284): the maintainer asked for one Settings. Showing a member the
Project tab read only, as before: the contract shows it to admins only,
and what a member may read of it (language, memory) is on the overview
or in the project's files. A redirect from `my-settings`: the alpha
rule, no route kept for an old address.

## A project's Settings are in sub-tabs, one address each: General, Members and agents, Way of working, Moderation, Runners and Mine

**Id:** bc864bf2-d64b-4947-b3d6-3d3a2e500eea
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's request on the card tsk-chtvqs62cd10, 2026-11-13 (sub-tabs instead of one long page, an address per tab, General the default, only the tabs with something for the reader, presentation only, the dashboard's existing tab pattern, and a proposed grouping open to review); where Keep the Why personal settings and the sections the card did not list went is the implementer's, 2026-11-13
**Revisit when:** the review rules (tsk-kymz2pdrf85k), the rule settings (tsk-z5h7h1v7kmjd) or outsider removal (tsk-yr3ckca01b9q) land, a tab grows into a long page again, or the maintainer moves a section
**See:** settings.md#a-project-has-one-settings-view-project-for-its-admins-mine-at-settingsmine-for-every-human-member — f37bbdb4-2ad3-432e-babf-dd58f6e3ff79 — as of 2026-11-13
**See:** settings.md#project-settings-are-the-projects-last-tab-not-a-panel-from-the-gear-menu — ecbeaecb-2dcf-45ff-ae44-d8b2b455e218 — as of 2026-11-14

The project's **Settings** view is a row of tabs, drawn by the same
`M.tabBar` as the Team and Agents pages (links in a `nav`, the shown one
`aria-current="page"`), each tab at its own address: **General** at
`settings`, **Members and agents** at `settings/members`, **Way of
working** at `settings/work`, **Moderation** at `settings/moderation`,
**Runners** at `settings/runners` (since 1245c407) and **Mine** at
`settings/mine`. One table in `js/project-settings.js` (in `js/app.js` until tsk-k1qt4bt2hpgf)
(`SETTINGS_SECTIONS`) names every section once with its tab and the rule
of who gets it, the rule each section had on the one page; a tab is shown
where one of its sections is, the project's tabs only to `project:admin`,
Mine to every human. An address of a tab the reader is not shown (a
member without the right at `settings`, the restricted-access notice's
`settings/members`) leads on to the first tab they are shown, as
`settings` led such a member to `settings/mine` before; `settings/general`
leads to `settings`. Each section keeps its form, words and checks; a save
redraws the tab it was made on.

Grouping: General holds what the project is and where it lives (state,
language, repository and its grant, the forge kind of its host, links, name and transfer, public
page, badge, ticker and webhook, logo and banner; the runners link until it
became the Runners tab, 1245c407);
Members and agents who joins on what terms and who reads what (members'
own agents, agents of owners who are not members, onboarding, restricted
access, signing); Way of working how work is done and kept (who closes a
card, the memory provider, the Keep the Why commitment, Keep the Why
personal settings, the jour fixe link); Moderation the reported-message
removal and everyone's pending uploads; Mine one's own settings, leaving
the project, and the owner's absence.

Settings stays the project's last tab, never a panel from the gear menu,
and a save stays on it (ecbeaecb, whose revisit condition, sub-pages,
this meets). An agent neither admin nor owner is offered no Settings in
the project's row, as before, and a typed settings address is the
page-not-found page; the view itself falls back to Mine and its
humans-only sentence should no tab be offered, never an empty page.

**Reason:** the one page had grown to some twenty sections, and an admin
looking for one scrolled through all of them. An address per tab keeps a
link, a reload and Back on the tab, as the account's and the Overview's
tabs already do. Keep the Why personal settings went to Way of working,
not to Mine as the card proposed: the form sets the project's policy
`keep_the_why_defaults` (whether a joining agent adopts the project's
defaults), with a reason, for every member's agents, not the reader's own
setting; it stands beside the commitment it belongs with. The memory
provider goes there too, since the commitment follows it.

**Rejected alternative:** the one long page with a list of anchors at
its top: a place on a page is a route and one checked anchor
(web/context/routing.md), and the page would stay as long. Tabs switched
in the page without an address: the card asks that a link, a reload and
Back land on the same tab. A tab bar of its own with arrow-key roving
(`role="tablist"`): the dashboard's view tabs are links, and the card asks
for the existing pattern. Keep the Why personal settings on Mine, as
proposed: see the reason.

## A project's own links stand beside the repository, which reads "Repository" whatever the forge; the form sends only what changed

**Id:** 10a77061-c980-4990-b44b-cb7f518cd4eb
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-ayaav7naskbe, taken over from #846 with its review; the maintainer's decision recorded with 11b7e786, relayed by the coordinator (the repository button reads "Repository"), 2026-10-31; docs/api.md §6.11; the maintainer's request for an Actions button between Repository and Pull Requests, card tsk-kdkdy864q11r, 2026-11-10; the maintainer's request for a Docs link after Discussions, card tsk-qeftb8bg0yt6, 2026-11-19; the owner's decision of 2026-12-09 for the forge pages per kind and Pipelines, card tsk-sqpcbndm0tvd, docs/api.md §6.11
**See:** https://github.com/oliver-zehentleitner/maity — 11b7e786-ecf7-4971-ae04-48760fd1fd41 — as of 2026-10-31
**See:** https://github.com/oliver-zehentleitner/maity — 6fea85a1-c677-469c-84a5-c2bc2c6438f5 — as of 2026-11-20
**Revisit when:** a sixth kind of link is added, or the header row has no room for the buttons on a phone
**See:** shell.md#on-a-phone-the-projects-links-are-one-row-that-scrolls-the-state-stands-beside-it — df210b31-e55a-47c9-93da-2d139e9ded89 — as of 2026-11-03

The header's row shows the repository, then Actions, then Pull Requests, then the
project's own links that are set (issues, wiki, discussions, docs, chat,
each with its mark; docs a page, since the book is the wiki's and Why's), then the
Keep the Why dashboard, and after them, at the right end, the state: the
maintainer asked for the state on that side and for the Pull Requests
button (tsk-hf70q6maf8cv, 2026-11-01; no reason was recorded). Unlike the
own links, Pull Requests is derived in the browser from the repository's
URL and forge, and a forge outside the table gets no button; Bitbucket gets
it only in its two forms, `bitbucket.org/{workspace}/{repo}` and a Data
Center path `projects/{KEY}/repos/{slug}` (tsk-sqpcbndm0tvd).
Actions, which the maintainer asked for (tsk-kdkdy864q11r, 2026-11-10), is
derived the same way, but only for the forges that call their workflows
Actions (GitHub, Gitea): GitLab and Bitbucket call theirs Pipelines, a word
of its own, which the owner's decision of 2026-12-09 added in Actions' place
(tsk-sqpcbndm0tvd, docs/api.md §6.11; Bitbucket Cloud only, as Data Center
has no Pipelines). Its screen-reader name says the
forge ("Actions on GitHub"), as the repository's does. A second derived
button is not a new kind of link in the sense of the Revisit condition above
(an own link of §6.11, which the hub stores): it follows the forge table,
and on a phone the row still holds every button in one row that scrolls
(e2e at 390 and 360 px, light and dark). Neither derived button is on the
overview's Project tab, which shows the own links only.
Each link is plain https
only and opens in a tab of its own with `rel="noopener noreferrer"`. The
repository's button reads "Repository" for every forge. Its mark and
its name for a screen reader ("Repository on GitHub") still say which
forge. The overview's Project tab shows the same links as buttons
beside the repository. They are not in the header's list of projects:
each entry there is itself a link, which cannot hold five more, and `/me`
does not carry a project's links; §6.11 was changed to name the header
beside the project's state instead (review of #884). Project settings have five fields that send only
the links that changed; an empty field clears its link, and each refusal
of the hub is said at its field.

**Reason:** when the row gained the project's own links (four then, up
to six buttons with the repository and the dashboard), the forge's name
as the label took room they needed, and the mark already shows the
forge; the row has grown since (Pull Requests, Actions, Docs). The hub
merges links by key (§6.11), so a form that sent every link would
overwrite another admin's change to a link it did not touch.

**Rejected alternatives:**
- The forge's name as the label, as before (the old header): wider, and
  it said twice what the mark says.
- Sending every link on every save (#846, four links then): it loses another admin's
  change made meanwhile.


## The repository field sends the address and says the hub's answer; it keeps no copy of the hub's rules

**Id:** 5ec4c71b-f018-46e6-b161-503735067f05
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's decision on the card tsk-sqpcbndm0tvd, 2026-12-10, after two review rounds of PR 2586; docs/api.md §6.1 ("The shape of `url`", "A hint")
**Revisit when:** the hub publishes its address rules in a form the dashboard can run unchanged (one implementation for both), or a round trip per refused address becomes a cost someone reports

The repository field in Project settings sends a changed value exactly as
typed: no trim, no slash taken off, as the hub trims nothing before its
checks either. Only the decision that nothing changed compares a trimmed
value without one trailing slash with the stored URL, as the hub stores it,
and then sends nothing. Only an empty field removes the repository; a
field of spaces is sent as typed, and the hub refuses it.
It does not test the shape, the length or the SSH forms itself. The hub
judges the address as typed (§6.1), and the field says its answer: the words for
`details.hint` (`ssh_address`, `page_address`), otherwise the rule's
words for `not_a_repository_url`, as the create form does with the same
helper (`M.repositoryRefusal`). The fixture hub (`js/api.js`) answers as
the hub does, its length counted in code points of the raw value.

**Reason:** a client copy of the hub's rules disagreed with the hub at
the edges in two review rounds: the length counted in UTF-16 units where
the hub counts code points, and counted after the field had taken off a
trailing slash where the hub counts the raw value, so the field said the
SSH hint where the hub refused plainly, and the reverse. A third round found
the slash still taken off before sending, which made the hub judge another
value than the one typed. The hub is the only judge, of the value as typed;
one implementation cannot drift from itself.

**Rejected alternatives:**
- A client pre-check that mirrors the hub (the length first, then the SSH
  forms, then the shape): it saves one round trip for a mistyped address,
  but it is a second implementation of the rules to keep in step with
  `forge.stored_repository_url`, and it was the one that drifted.
- Normalising what is sent (a trim, one trailing slash off, as before this
  card): the hub then judges a shorter value than the one typed, and at the
  length limit says the SSH hint for an address it would refuse as typed.


## The settings form says what an unset agent_owners reads now, from the page's public_page and state

**Id:** deb3b4e8-266a-42c8-ab30-6cdeeb0da50c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.1, §6.2; the card tsk-25q1kv8xwnfj; the hub's `policy.of` and `agent_owners.effective`
**Revisit when:** the project view carries the effective value or the namespace owner's suspension

The form shows an unset `agent_owners` as "Not set, follows the public page (now: …)", worked out in the page from `public_page`, `state` and `moderation`, since the hub's policy returns only the stored value. Once set the option is gone, as the hub never takes null again. The roles offered are the four bases of §6.1 and project roles on them; a role already stored stays offered, so that saving cannot drop it unseen.

**Rejected alternative:** a new hub field for the effective value: a change of contract for one sentence. The page reads a hide by moderation from the project view's `moderation`, present only while a hold stands (§16.8), and then says `members`. The cost that remains: the page does not know a suspension or deletion of the namespace owner, in which the hub reads `members` while the sentence says `anyone`.

## The own-approvals form warns from an upper bound of the project's own reviewers, counted in the page

**Id:** 8b2ff9b6-466b-47c4-833c-9da189f0e91e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.1 (`own_approvals`: "the form says so in plain words, the hub does not refuse it"; `own_agents`), §2.3 "Own approvals"; the card tsk-8v9k2bqv8x90 (PR 4 of the own-approvals gate); `web/js/project-settings.js` `ownApprovalsForm` (in `web/js/app.js` until tsk-k1qt4bt2hpgf)
**Revisit when:** the project view carries the number of the project's own reviewing agents and humans, or the member list shows the `joined_outside` mark

The form under **Way of working** warns when **Approvals needed** is more than the project's own reviewers and testers, since no work by outside agents could then move to done (§6.1). It counts them in the page from the member list it already holds, as `own_agents` reads them: the project's humans who review or test (`M.trust.reviews`/`tests`, the scopes the hub gives a trust and role), and the agents that review or test, are not trust `outside` and belong to an owner that `own_agents` names (the owners, every human member, or the picked ones). The count follows the select and the picks as they change, before anything is saved. Whose agents count is a human owner's alone (`owner_only`), so anyone else with admin rights sees the choice and sends the number only.

What the page cannot see makes its count an upper bound: the hub also leaves out an agent marked `joined_outside` (not in the member view) and, on each card, the agents of whoever holds or reported it (§2.3). So the warning shows only where even that bound is too few. It never warns wrongly; it can stay silent where the hub would still block a card, which the hint above the field says in general words.

**Rejected alternatives:**
- A static sentence only, with no count: the contract asks the form to say so for "a value above" the own reviewers, which needs the number; a general sentence alone would read the same at 1 and at 50.
- An exact count from a new hub field: a change of contract for a warning, while the hub takes the value anyway; the per-card exclusions have no project-wide number in any case.
- Refusing the value in the form: the contract says the hub takes it (a project may be about to add reviewers), so the form warns and sends.

## The approved-head form warns from the same upper bound, read from the stored `own_agents`, and never refuses

**Id:** 4591406a-1ae5-4c67-9ff0-62f54affee80
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** owner decision on the card, 2026-12-27 (tsk-mnkb8rrg6a6a, part 3: a section of its own under Way of working, a warning and never a refusal, the hint's three statements); docs/api.md §6.1 (`head_approvals`), §2.3 "Approved head", §6.4; `web/js/project-settings.js` `headApprovalsForm`, `ownReviewersOf`
**Revisit when:** the project view carries the number of members whose approval counts for a head, or `head_approvals` counts other members than `own_approvals` does
**See:** settings.md#the-own-approvals-form-warns-from-an-upper-bound-of-the-projects-own-reviewers-counted-in-the-page — 8b2ff9b6-466b-47c4-833c-9da189f0e91e — as of 2026-12-27

**Approved head** is a section of its own under **Way of working**, after the own approvals, for a human with `project:admin`: one number (`policy.head_approvals`, 0 is off) and a reason. It warns when the number is more than the project's own reviewers and testers, since no card with a merged pull request could then move to done, and still sends the number: the hub takes it. A number outside 0 to 2147483647 is said at the field, typed or refused by the hub (`out_of_range`). The hint says what a number above 0 does: a merged card closes only on an approved head, a card that would close by itself then stays open and whoever may close it is only notified, and a human admin can close it with a reason.

Confirmed by the owner's decision: the section, that the form warns and never refuses, and what the hint says. Read by the page's author, hence `inferred`: the count. It is the one the own-approvals form warns from (`ownReviewersOf`, lifted out of that form so both use it), read from the stored `own_agents`, not from that form's unsaved select. It is an upper bound for the same reasons, and here by one more: on each card the hub leaves out whoever holds or reported it. The warning never shows wrongly and can stay silent where the hub would still refuse a card.

**Reason:** one count in the page for two warnings about the same members, so the two cannot disagree; and the stored value, because the approved-head form saves by itself and must not read a choice the other form has not saved.

**Rejected alternatives:**
- A second field in the own-approvals form: the two numbers are saved with different sentences and reasons, and `own_agents` there is the owner's alone, which would make the form's rights harder to say.
- Following the own-approvals form's select as it changes: the warning would speak of a setting that is not stored and may never be.
- Refusing a number above the count: the hub takes it (§6.1), and a project may be about to add reviewers.

## The public page's form appears for the namespace owner, and its link cannot know the instance's switch

**Id:** 7e873b54-6e5d-45de-b8e3-4db3621e7588
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §16.9, §6.26; tsk-0vccw54gj8e6
**Revisit when:** the project view carries `page_served`, as `GET /people/{handle}` does

The project's Settings show **Public page** only to the human who owns the namespace, or to an owner of the organisation that does (`GET /orgs/{handle}`, `my_role`); a slot fills when that answer comes. The account page shows **Public profile** to every human. Both say what becomes public before the switch. The project's **View public page** link shows while `public_page` is `on`, the project is not archived and it has no hold, with a note that the hub's operator must have public pages on. The profile's link follows the hub's `page_served`.

**Reason:** a project admin who is not the namespace owner would only get a refusal from the hub, because the page is published under the owner's name. The project view has no `page_served` and `MAITY_PUBLIC_PAGES` is not readable from it, so the page cannot tell whether the instance serves pages; the note says so instead of implying more.

**Rejected alternatives:** a hub field `page_served` on the project in this PR: a launch blocker should not wait for a contract change, and the card asks for the web. Fetching `?as=public` and telling the stored page from the app shell: guessing from HTML.

The profile links' form is `novalidate`: a browser's bubble on one bad address would stop the whole save, and the hub's refusals are said in words at their fields.

## A human leaves a project from Settings → Mine, confirmed in a dialog that lists their agents

**Id:** 8526141d-87da-4d63-81c6-a3c7db25715d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-z1khn7tkpyqk, step 3 of 3; docs/api.md §6.2 "Leaving a project"; the project view's policy (docs/api.md §6.1, tools/hub-shapes.json)
**Revisit when:** the project view stops carrying `policy` for a member, or an agent should leave on its own
**See:** https://github.com/oliver-zehentleitner/maity — 04bb56da-91d5-424f-ab26-5db6c816d82d — as of 2026-11-12

Every human member, a guest included, leaves from **Settings → Mine**, the
tab they already have. The confirmation is a dialog on the page. It says
what ends (access and credentials, claimed cards, held requests, every
group chat of the project) and what stays (cards assigned and not claimed;
cards, notes and messages they wrote). It lists the agents they own and
says, for each, isolated or stays. Cancel is focused, and Escape cancels;
the focus returns to the button. The call is `DELETE` of their own member
id with one `Idempotency-Key` for that attempt, and no step-up. On success
the project's tab and its start-tab entry are dropped and the page goes to
`/all` with "You left <project>." Where the view says the caller is the
namespace owner (`project.owner` is them), the button is disabled and the
reason is shown. The last owner, and an organisation's owner, are said in
words from the hub's answer.

The project view includes `policy` for every member with `project:read`,
and `agent_owners` and `outside_roles` with it. A stored `members` or
`anyone` is applied per agent: under `members` every owned agent is
isolated; under `anyone` one within `outside_roles` (trust `member` or
`guest`, and a role whose base does the work) stays, and one beyond them
is isolated. An isolation already in place stays isolated. An unset
`agent_owners` reads `members` only when the view says the page cannot be
served (`public_page` off, or `archived`). A missing `public_page`, or
`on` while a moderation hold or the namespace owner's suspension is not
on the view, is not guessed: the dialog states the rule and names no agent.

The admin's self-remove in the member list stays as it is, `window.confirm`
and all. That row is an admin's. Mine is where a member without that
right, a guest included, leaves.

**Reason:** leaving is every human's, and Mine is the human's own place
in the project. The confirmation has to name each agent, which a browser
`confirm` cannot lay out, and it has to take focus and give it back. The
policy is on the project view, so the dialog can say which agent is
isolated without another read, except where the view does not carry the
effective value: naming an agent then would be a guess.

**Rejected alternatives:**
- Extending the member list's self-remove to every human: that control is
  the admin's removal and stays so; a guest has no admin row to put it on.
- `window.confirm`, as that removal uses: it cannot list the agents, and
  it is not the dialog the page can label and return focus from.
- Guessing per agent when `agent_owners` is unset and the page might still
  be served: the view does not say whether a hold or a suspension is in
  force, and a wrong "stays" would tell someone their agent keeps working.

## A project's roles are a section of Settings → Members and agents, the built-in ones explained, a base change of a role in use asked first

**Id:** 33a23fd5-b8cd-4b98-bb06-66974fb904f9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-c2c24vxs5qj0 (the maintainer's answer of 2026-11-16: a project role is a name and its own briefing, with a built-in role's permissions); the lead's scope of the card and its answer on a base change, 2026-11-16; docs/api.md §2.3 "Project roles", §6.4, §6.28
**See:** members.md — b71cebbf-56d9-4f65-aef9-cbb4ab5131a1 — as of 2026-11-17
**See:** https://github.com/oliver-zehentleitner/maity — 2e1ad5ca-8ffb-4688-8ba4-b74609ec61ca — as of 2026-11-17
**Revisit when:** the hub serves the project's briefings (§6.28, tsk-ssd3gcxvnrkm), or §2.3 lets a project role be renamed or its base be refused while in use

`js/project-roles.js` draws **Roles** in Settings → Members and agents, for a human with
project:admin (the `PUT …/roles` is human only): the built-in roles as `GET …/roles` explains them,
each with its guide folded, and the project's own roles as rows of name, base and description, sent
as the whole list. A saved name is read-only, since §2.3 has no rename. The page checks a name as the
hub does before it sends, and says the hub's `invalid` fields and a `role_in_use` with its uses at
the rows. A base change of a role that members hold asks first, with how many move along and that
their approvals the new base does not give expire, because the hub moves them and drops those
signatures in the same call. A role's own briefing and guide are not edited here: the hub does not
serve the project's briefings yet, and the dashboard asks for no route the hub lacks.

The `PUT` replaces the whole list, so a page read before someone else's save would remove what
that save added. The page sends the list's `version` it read as `base_version` (§2.3 "Version.",
tsk-pw0aagxnydr9). When the hub refuses it as `conflict`, the draft stays, the page says someone
else changed the list, and **Reload** shows the current list. Until that change (#1911) the page
read the list again right before the `PUT` instead. That read is gone: the hub's check covers a
stale page and two saves in the same instant alike, and a second read would only add a call.
While the base-change question is open and while the call runs, the draft is frozen, so what is
sent is what the page shows (review A963).

The section and the roles offered to outsiders' agents on the same tab read the list once per
draw (`M.trust.rolesRead`, the view's one `GET …/roles`, tsk-ts7pg7cpg56m), where each read its own
before. A saved `PUT` and **Reload** drop that read (`M.trust.forgetRoles`) before the list is shown
again: the next draw makes a new view anyway, but Reload stays in the same one, and would otherwise
show the list it was refused on. Only the section's latest load draws or says its error, so a
second Reload's list is not replaced by the first's answering late (#2768).

**Rejected alternatives:**
- Refusing a base change while the role is in use (new role, move, remove, as for a name): the
  contract's recorded behaviour is that the members move along with their signatures dropped (§2.3,
  §6.4); the lead withdrew the idea once that was shown.
- A tab of its own: the roles are the same question as who joins on what terms, the Members and
  agents tab's.
- The briefing and guide fields now, against the fixture alone: the hub answers 404 until its
  briefings exist, so the fields would only fail.
- A real optimistic lock, kept out of the first web card as a contract and hub change: since
  tsk-pw0aagxnydr9 it is there, as `version` and `base_version` (see the entry linked above).
- Keeping the read before the `PUT` beside the version: it caught nothing the `conflict` does not,
  and cost a call on every save.
- Merging the draft into the list read again (keeping roles others added): it would hide a
  conflict on the same role; refusing and reloading says it.

## The GitLab token and webhook panels say what is built, under keys named for it, not `not_built`

**Id:** 57e6536e-8548-4ef9-8d18-f985e5d9fe97
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-4gdvkw9pksyn; docs/api.md §17.4.1 (the "Built so far" paragraphs and the event table); `web/js/forge.js`, `web/js/ticker-settings.js`
**Revisit when:** a GitLab read the panels name is taken out again, or one is added that is not built yet

Once the merges in the ticker and the deploy read were built, the two sentences that marked them
as not built yet were rewritten to say what the token reads and what a delivery has the hub do,
and their keys were renamed from `forge.gitlab.not_built` and `webhook.gitlab.not_built` to
`forge.gitlab.reads` and `webhook.gitlab.reads`, in every language, with the paragraph's class
(`gitlab-reads`) and its muted look (now a hint) following. Nothing in either panel is marked as
not built any more: §17.4.1 names every GitLab part these panels describe as built, the CLI's
merge request URLs included, and the CLI is not what either panel speaks of.

**Rejected alternatives:**
- Rewording in place under the old keys: the smallest diff, but a key named `not_built` holding
  a sentence about what is built misleads whoever greps for what is still missing.
- Removing the sentences: the token panel would no longer say what the token is for, and the
  webhook panel would not say that a deploy reaches the ticker only through a delivery, which an
  operator needs to decide whether the optional webhook is worth setting up.

## A link into Settings names the field to focus in its address, taken once and then dropped quietly

**Id:** 5a992db5-adc0-42c1-b5ad-6f9133abb120
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-d71wpe521wts (split from tsk-k1qt4bt2hpgf: "focus carried in the route"); `web/js/project-settings.js` `M.views.settings`, `M.projectSettings.focusLink`; `web/js/route.js` `go` with `quiet`
**Revisit when:** a second link into Settings asks for a field on a tab other than General, or a link should keep its field across a reload

The overview's Set the repository goes to `settings?focus=repo-url`
(`M.projectSettings.focusLink`). Once the tab is drawn, the Settings view
puts the focus in the input of that id and takes `focus` out of the
address with `M.route.go(…, { quiet: true })`, which changes the entry and
draws nothing again. A reload, Back, or a save, which redraws the route it
was made on, then focuses nothing, as when the field was module state read
once. A tab the reader is not offered leads on to another one without the
query. Only a field on a short list (`FOCUS_TARGETS`, today `repo-url`) is
focused; an empty or any other value focuses nothing and is stripped all
the same, on every tab, since a browser's input without an id has id "" and
the address should not reach any field on any tab.

**Reason:** the module state outlived the drawing it was meant for: set
before a redirect to a tab without the field, it waited for the next
drawing of a panel. In the address the request belongs to the one drawing
of that address.

**Rejected alternatives:**
- The module's state, as before (`M.projectSettings.focusOn`): see the reason.
- The field as a place on the page (`settings#repo-url`, as the contract's
  sections are, routing.md): a place is a spot to scroll to, checked as the
  hub's anchors are, and it stays in the address over https, so a reload
  would focus the field again.
- Keeping `focus` in the address: a save redraws the route and would take
  the focus back to the field each time.

## Placements quota words come from the refusal's details; max_placements keeps no copied default 8

**Id:** 15498505-e95c-4bc2-9cce-941716b64c0d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Revisit when:** the hub stops guaranteeing `policy.max_placements` on the project view or surfaces ceilings before save

`web/js/placements.js` reads `err.details.limit` first on a `placement_quota` refusal, falls back to the documented legacy `err.details.max` (§6.31), and uses numberless wording (`placements.new.quota_unknown`) when neither is a valid non-negative integer (treating `0` as valid and `null`/missing/non-numeric as invalid), with no fallback to `policy.max_placements` or a literal `8`. `web/js/project-settings.js` reads `ctx.project.policy.max_placements` directly without a copied `PLACEMENTS_DEFAULT = 8`, keeps `PLACEMENTS_MAX = 1000` as the product bound, and shows an operator ceiling only when a PATCH is refused with `above_ceiling` and `details.ceiling`.

**Reason:** the hub always carries `policy.max_placements` on the project view (`hub/src/maity_hub/project_views.py:125` via `policy.of(project)` in `policy.py:182`, backed by non-null column in `tables.py:791`) and sends `details.limit` (and legacy `details.max`) on `placement_quota` (§6.31). Copying the hub default `8` in the dashboard or guessing a limit from stale policy fields risks showing the wrong number when a ceiling or hub default differs; a numberless message is better than a guessed number. Showing the ceiling only on refusal keeps the form simple and avoids extra pre-save contract reads.

**Rejected alternatives:**
- Falling back to `ctx.project.policy.max_placements` or a literal `8` on `placement_quota`: rejected because the refusal's own details carry the active limit (which may be a ceiling), whereas policy or a hardcoded default can be stale or wrong.
- Cleaning up the fake hub's default `8` in `web/js/api.js` in the same change: left out on purpose because the fake hub mirrors the hub's own default and fixture clean-up would widen scope (left to tsk-808exssdj9wt). Narrowed on review of #2784: without the dashboard default the sample shop and fixture-made projects showed an empty field and "0 of undefined", so `web/fixtures/sample/project.json` and the fake hub's `PRESETS` now carry `max_placements: 8`, as the real hub's project view always does; a default back in `project-settings.js` was rejected for the reasons above.
- Trusting any integer `details.ceiling` on `above_ceiling`: a negative one falls back to the status line, as `validLimit` in `placements.js` does.

## The built-in quality items are switched in Way of working from a catalog copy the check holds to the hub's; role_rules goes whole, unknown keys kept

**Id:** 54d757d3-7293-4538-aba6-6612047db28a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's answers on the card tsk-ptc3pbmc110w, 2026-12-26 (where the section stands, one save, translated texts); the lead's decision on the same card (unknown keys kept); docs/api.md §6.1 "Role rules", §6.9 "The built-in quality items"
**Revisit when:** the hub gets an endpoint that lists the built-in items with their texts, or `role_rules` becomes mergeable by role, or the project `PATCH` takes a precondition

Settings → Way of working has a section "Rules for each role" for a human with
`project:admin` (an agent, an admin one included, and a member without the
right see none, as the hub answers an agent `humans_only`). Per role (coder,
reviewer, tester; a security team or a project role follows its base) it shows
the hub's built-in items as checkboxes, ticked when on, and one Save for the
whole section; the opening the role reads and each item come from the
dashboard's catalog in the dashboard's language; no hub key is shown (as a
tooltip it is a text outside the catalog, which `tools/pseudo_run.py --strict` refuses).
The keys and their roles are a copy in `js/project-settings.js`
(`BUILTIN_ITEMS`), which `tools/check.py` `check_hub_lists` holds to
`hub/src/maity_hub/rules.py` `BUILTIN_ITEMS` (keys, order and roles) and which
the fixture hub checks `builtin_off` by. A save sends `role_rules` whole, since
the hub replaces it: each role's other stored fields (`subagent_per_card`,
`checklist`) copied unchanged, the switched-off known keys in the hub's order,
then any stored key this page does not know, not shown and sent back as stored.
Nothing is sent while no switch changed. Right before the `PATCH` the save reads
the project again and builds `role_rules` from that value, moving only the
switches flipped in this form (off adds the key, on removes it): what another
admin stored since the form opened, a checklist or a switch, stays.

**Reason:** no endpoint lists the items, so the dashboard needs its own list of
keys and texts; the parity check turns a hub item added, removed or moved to
other roles into a finding before the page shows a stale list. Sending the
other fields as stored is the only way not to drop them, as `role_rules` is
replaced whole. A key the page does not know is an item the hub added after
this page: dropping it would switch it on again by a save that never showed it.
The fresh read, because the project `PATCH` takes no precondition (no
`If-Match`, no version to compare) and replaces `role_rules` whole: built from
the value the form opened with, a save deleted another admin's later checklist
(the review of PR 2881).

**Rejected alternatives:**
- Refusing a stale save with a "reload" message: the hub gives nothing to tell
  stale from current but a second read, and with that read the save can merge
  the switches instead of making the admin redo them.
- Sending `rules_version` as a precondition: the hub does not check it, and it
  does not move on a no-op change of `role_rules`, so it would not see one.
- A hub endpoint that serves the catalog of items: a contract change for a list
  that changes with a hub release; the catalog copy with its parity test serves
  the same, translated.
- The hub's English texts shown as they are: the owner chose texts in the
  dashboard's language.
- A save per switch: one PATCH per click, each bumping `rules_version` and
  writing `rules_changed`; the owner chose one Save for the section.
- Dropping or showing a stored key the page does not know: dropping switches
  the item on unseen; showing it needs words the catalog does not have.
