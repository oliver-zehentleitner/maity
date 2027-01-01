# People

## A person or an organisation at /<handle> is one read of GET /people/{handle}, shown as the hub answers it

**Id:** 63efb194-f0ff-4137-bb1f-fb4265356e3b
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the maintainer's report that a manager's page (`/<handle>`) showed nothing (seq 15767) and the card tsk-dnxgm9k0f317, 2026-10-30; the read the dashboard lacked, proposed with the card and settled by the coordinator as docs/api.md §6.27 (#738), with its later changes (`page_served`, `projects` with `shared` and `projects_total`, a placeholder for a `null` picture, `not_found` for whoever shows the reader nothing), 2026-10-30; §6.27's `agents` and the tab **Agents** at `/<handle>/agents` (§16.11), built for the card tsk-zrjxhxanfwzd, 2026-11-11, the tab taken back for the card tsk-2t7efzj1p8zt, 2026-11-15
**Revisit when:** §6.27 changes its answer, the hub serves a person's page images, or follows (`friends`) exist

`/<handle>` (one segment, not one of the dashboard's own words) is the
person or organisation view (`js/person.js`). It reads `GET
/people/{handle}` once and shows only what that answer holds for this
reader: the name, `@handle`, the picture, for a person the bio and the
links (each sent by the hub already built from the name, #764, so the
page builds none; Discord's name as text), the projects, for an
organisation its members. **View public
page** is there only while `page_served`, and opens `/<handle>?as=public`
in a new tab. A picture the answer gives no address for is a neutral
placeholder, not §6.10's generated avatar. A shared project leads to its
Overview, any other to its address, where the dashboard draws the dashed
outsider tab (tsk-4hh2y1na7mjx; 3b0c64fc below). An alias answers with the
current handle and the address follows it; `not_found` says that there
is nobody to see, as for an unknown name.

A person's view lists the same answer's `agents` (§6.27) under the
projects, as their public page lists them (§16.9). With none listed it
draws no Agents part, the heading included, as that page draws none
(since tsk-bxem0rpt0vbf; until then a heading over one sentence that
none are listed). From 2026-11-11 (card
tsk-zrjxhxanfwzd) to 2026-11-15 they were a tab **Agents** at
`/<handle>/agents`; the maintainer took the tab back (root
`context/members.md`, "A person's agents stand on their one page"), and
that address is now the dashboard's "not found", read from nothing.

**Reason:** what a reader may see of another person (the bio only while
the page is public, the links by `links_visible`, a picture by §6.10)
is the hub's to decide per reader; one read that already answers that
keeps the view from guessing it from member lists, which would show a
bio or a link to the wrong reader or miss the public projects. The
generated avatar needs the account id, which the answer leaves out on
purpose.

**Rejected alternative:** building the view from the member views of
the shared projects: no bio, no public page, nothing for a person one
shares no project with, and no organisation for a non-member. A
generated avatar from the handle: it would differ from the one every
other view draws for the same person, and change with a rename. Hiding
the picture's place: the layout would jump from one person to the next.
For the person's agents (once a tab, on the page itself since
tsk-2t7efzj1p8zt), reading the visitors' route signed in as well: §6.27
names `GET /people` as the dashboard's read of a person, and gives the
same list there (the hub's `listed_agents` serves both), so a second
route would add a read without adding anything to see.

## A person's page links a project one does not share to its address, not to its public page

**Id:** 3b0c64fc-efc3-4321-840b-e2f0f5967b62
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-4hh2y1na7mjx (the maintainer saw a project as its stored page while signed in as a non-member, 2026-11-25); PR #2223 and its review; the outsider tab of #1996
**Revisit when:** the stored page starts handing a signed-in reader over to the dashboard

On a person's or an organisation's page (`js/person.js`), a listed project the reader is no
member of links to `/<owner>/<slug>` in the same tab. Signed in, the dashboard draws the dashed
outsider tab there; signed out, the hub serves the stored page at that address as before. The signed-in Explore tab
(621d3034) now opens the same outsider tab, so project links on person and organisation pages still use this address.

**Reason:** `?as=public` answers the stored page even to a signed-in reader, and every link
inside it keeps the query, so the old link (`?as=public` in a new tab) never reached the
dashboard and hid the outsider tab.

**Rejected alternatives:**
- Keeping `?as=public`: the stored page for a signed-in reader, with no way back into the
  dashboard.
- Changing the stored page's cache header `public, max-age=60`: the case reported with the card
  was no cache (production ran hub a11, without #1996), and the header touches the contract, a
  middleware allowlist and many tests.
- Changing the other `?as=public` links (View public page, the public-page setting, the landing
  editor): they are previews on purpose.

## Follow and Unfollow live on a person's page; Following and Followers share an Account tab at /account/following

**Id:** 6bdaa606-e606-4b51-b3cc-a140a41801c5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §6.29 (owner decision req-bm0xjjr028q3, 2026-12-11); build plan note nte-senhg6jg4t6d and lead ruling on Q2, 2026-12-30; card tsk-1e08x3z7023g
**See:** people.md#a-person-or-an-organisation-at-handle-is-one-read-of-get-peoplehandle-shown-as-the-hub-answers-it — 63efb194-f0ff-4137-bb1f-fb4265356e3b — as of 2026-12-30
**Revisit when:** §6.29 adds follower removal or a separate social view

A signed-in human follows or unfollows another human directly on their
`/<handle>` view (`js/person.js`) via `PUT` and `DELETE
/people/{handle}/contact`, initialized from `GET /people/{handle}`'s
`contact` flag. Both lists — **Following** (`GET /me/contacts`, with
per-row Unfollow) and **Followers** (`GET /me/contact-of`, read-only) —
live together on one human-only Account tab at `/account/following`
(`js/account.js`, `M.following.view` in `js/person.js`), with no counts
shown. The API keeps its `/contact` and `/me/contacts` names while every
user-facing label uses "Follow" / "Unfollow" / "Following" / "Followers"
("Folgen" / "Entfolgen" / "Folge ich" / "Folgen mir" in German).

**Reason:** following in Maity is private, one-way consent to be invited
and to share `friends` links, not a public social graph. Placing both
lists under Your account keeps them private to the account owner alongside
Reports and Organisations, and housing the Account tab helper in
`js/person.js` shares the neutral-placeholder picture helper without
adding another script to the shell budget.

**Rejected alternatives:**
- Putting Following or Followers lists on `/<handle>`: rejected because
  the lists are strictly private to the signed-in human and `/<handle>`
  mirrors what a reader sees of a profile (§6.29).
- Showing follower/following counts or a "followed by" badge on `/<handle>`:
  rejected by §6.29 to avoid turning invitation consent into a reach metric.

**Row errors and focus after a refusal (review of PR #2924, 2027-01-01):**
each row of the Following list has its own status line for its Unfollow
(a direct child of `.follow-item` in `js/person.js`); the section's status line says only
what reading the list says, its loading and a failed page. A row's failure
stays in that row until that row is tried again or removed. When a Follow,
a list Unfollow or Load more is refused, the focus goes back to the button
that started it if the focus is still on that button or on the body (a
browser drops it from a button while the button is disabled), and stays
where it is if the user moved it elsewhere meanwhile.

**Reason:** one shared status line let a later success on another row, or a
page load, erase a row's failure while that row stayed in the list, so the
reader lost the only sign that the Unfollow had not happened. A refusal
that arrives after the press left keyboard users on the body, away from the
button they would retry with.

**Rejected alternative:** serialize the list's actions, so one Unfollow or
page load runs at a time and its result stays until the next one starts.
Rejected because it makes independent rows wait for each other, and a
failure would still be replaced once the next action starts; a line per row
keeps each failure with the row it belongs to and lets rows act in parallel.

**Row status layout (review of PR #2924, 2027-01-01):** both rules for a
row's status line in `css/app.css` — the full-width line below the person
and hiding an empty line — target the direct child
`.follow-item > .send-status`. The shared `M.statusLine()` in `js/app.js`
replaces the whole `className` on every change and keeps `send-status`, so
the layout holds while the line is empty, busy and failed. The section's
own status line is not inside a row and is unaffected.

**Reason:** an additional `follow-row-status` class was dropped as soon as
the line became busy or failed, exactly when it was visible. At narrow
widths the status then shared the row with the person's name and squeezed
the name into a column one character wide.

**Rejected alternative:** preserve additional classes in `M.statusLine()`
or restore the row class after each update. Rejected because changing the
shared helper would affect every form that uses it, and restoring the class
would require each caller to remember to do so; the stable selector needs
neither.
