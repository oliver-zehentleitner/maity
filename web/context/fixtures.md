# Fixtures

## Fixture mode: JSON files shaped like the API, a committed bundle for file://, no silent fallback

**Id:** 19d4c8bf-f100-479a-a052-12d3c7fd48ed
**Type:** decision
**Status:** superseded
**Superseded by:** beba53ac-5380-42e4-bae7-fbc33afe83ed
**Evidence:** confirmed
**Source:** the coordinator's task brief, 2026-10-21; the dashboard's first implementation, 2026-10-21
**Revisit when:** `docs/api.md` is published and the hub answers every endpoint the views use — fixture mode then becomes a development aid only

The views read through one small fetch layer (`js/api.js`) that answers
either from `/api/v1/...` or from fixtures. The fixtures are JSON files in
`web/fixtures/`, one per endpoint, shaped like the API answer the views
expect, so they can be diffed against the contract when it lands.
Because a page opened from `file://` cannot `fetch()` a local file,
`tools/check.py --write` also generates `fixtures/fixtures.js`, which
holds the same JSON in one global; it is committed and `make check` fails
when it is stale. The source is chosen once per page load: `file://`
means fixtures, a page served over HTTP means the API, `?source=` forces
either. When the API fails, the page says so on screen; it never falls
back to fixtures on its own, and fixture mode is labelled on every screen.

**Reason:** the brief asks for a page that renders before the API exists
and that opens from the file system; JSON keeps the fixtures readable as a
contract proposal for the server's owner. The no-fallback rule follows
from what the dashboard is for: the human answers agents' requests from
it, and an answer given to a fixture shown as if it were live is lost
without anyone noticing.

**Rejected alternative:** fetching the JSON files directly — fails on
`file://`. Requiring a local web server during development — contradicts
the file-system requirement. Fixtures written only as JavaScript — loses
the plain JSON the API contract is reconciled against. A fallback from a
failing API to fixtures — rejected for the reason above.

## Fixture mode only on file://: an http(s) origin never loads the fixtures

**Id:** beba53ac-5380-42e4-bae7-fbc33afe83ed
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's review of the dashboard pull request, 2026-10-21
**Revisit when:** development needs fixture data on an http origin, for example to test with a real browser's CSP — then a flag the hub cannot serve, not a query parameter

The views read through `js/api.js`, which answers from `/api/v1/...` or,
only when the page was opened from the file system, from the fixtures in
`web/fixtures/`: one JSON file per endpoint in the shapes of
`docs/api.md`, plus the generated `fixtures/fixtures.js` bundle that
`make check` keeps current, because `file://` cannot `fetch()` JSON. The
bundle is not referenced from `index.html`; `api.js` loads it on the
first fixture request, so a page served over HTTP never has it. There is
no query parameter or other switch into fixture mode, an API error
offers no way into it, and fixture mode is labelled on every screen.

**Reason:** the hub serves this directory at `/`, so whatever switch a
developer could use would also work on the production origin. A human
who reached fixture mode there — from an error page's link, a bookmark,
a pasted URL — would answer fixture requests and believe the agents got
the answers. The earlier rule "never fall back to fixtures on its own"
stopped the silent case but not the one-click one.

**Rejected alternative:** `?source=fixtures` on any origin, the previous
entry's design — the case above. A development flag the hub never serves
(a dotfile, a header) — workable, but `file://` already covers
development, and every extra switch is one more thing to keep out of
production.

## The fixtures' shapes are compared with recorded hub answers, not with response models

**Id:** a1733a10-7836-48d8-930e-ba4a85aa72ed
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-eqgmjm5vcwam and the lead's approval of its plan, 2026-11-02; card tsk-zhypjk5k6h60 (jour fixe proposal req-grd7hspd3ke5, adopted 2026-11-05) for the 202 answers and value forms
**Revisit when:** the hub declares response models on its routes — then the check can read the models' schema instead of a recorded file

`hub/tests/test_web_shapes.py` seeds a project, sends the requests listed
in `web/tools/shape-requests.json` and records the form of each answer
(keys and types, items of lists merged, `maps` for objects whose keys are
data) in `web/tools/hub-shapes.json`; the test fails when the hub's
answers no longer match that file, and `make -C web shapes` records it
again. `tools/check.py` sends the same requests to the fixture hub
(`tools/fixture_answers.js`, which runs `js/api.js` on the fixtures) and
reports every difference that is not in
`tools/fixture-shapes-baseline.json`: a key the fixture has and the hub
does not, a key the hub has and the fixture lacks, another type. A
request may name the `status` the hub must answer it with, so a listed
`202` is a consent filed instead of the change, never the change itself;
and `forms`, paths where a string is compared by its value with every id
written `<id>`, so a request's `to` of `owner` and one of `human:<id>`
differ (they reach different people) while two ids of either side do not.
A `{placeholder}` in a body is filled like one in a path. Where the
fixtures hold nothing for a list, `tools/fixture_answers.js` seeds it as the
hub test does (a waiting claim request, so the cards' `claim_requests` and
the lists of §6.5 are compared with an item), since an empty list compares
with any form. The
baseline holds today's differences; for a request already listed it only
shrinks (`make fixtures` drops what no longer differs); a request added
to the list has its differences written into the baseline by hand, since
`--write` only drops entries. Writes (`POST` and `PATCH` with the
request's `body`, and `DELETE`) come after every read in the list, and
the hub test fails on a read after a write: both sides send the requests
in order to one seed, so a read sees the seed before any write changed it. It started with about ten routes; more
come one at a time, and a test keeps the two copies of the form functions
(the hub test's and `check.py`'s, which uses the standard library only)
equal.

**Reason:** the hub declares no `response_model`; its answers are dicts
built by view functions. A check against models would first need models
for about 200 routes, a hub-wide change for a web check. And the fixture
answers are not only the JSON files: `js/api.js` computes them in about
220 handlers, so comparing JSON files with a schema would miss most of
what the dashboard reads in fixture mode. Recording keeps the hub
unchanged and compares what each side actually answers.

**Rejected alternative:** response models on every hub route — the cost
above. Comparing the fixture JSON files with `docs/api.md` — the
contract is prose, and the files are not the answers. Treating every
missing key as a finding at once — about 80 today; the baseline lets the
check land and the fixtures catch up route by route. Comparing every
string by its value — ids, times and texts differ between any two seeds,
so nearly every string would differ. Keys and types alone — they cannot
tell a consent the fixture addresses to `owner` from the hub's to
`human:<id>`, a string either way, the case the card names.

**Consequence:** a key the hub sends only in some states is missing
from the record when the seed lacks that state, and an empty list says
nothing about its items. So the seed fills what is cheap: settings,
mentions, a note, a link, a dependency, a request. `banner.etag` and
`logo.etag` (only with an image) stay in the baseline as keys "the hub
sends no such key" (`owner_preferences` in the answer to
`PATCH …/members/{agent}` was one until that answer became the member view
as `GET` gives it, members.md 76f27814 in the root context); a personal request from a project the reader is no
member of is seeded because only its notification carries
`project.member`; without that state the record reads as if the hub never
sent the key, and a fixture "fixed" to match would be wrong.
Lists the seed
leaves empty (aliases) are not compared; the seed holds a file in a chat and an agent's pending
upload since the files view (docs/api.md §8.7.1, tsk-yn7n6w9snsmm), so the files list and its
usage are compared with both forms of a row. The seed's runner has
said hello, is attached and runs an agent in a project whose
`on_runner_revoke` is `stop`, as the fixture project's is, so a runner's
`capabilities` and `projects` and the `DELETE`'s `still_running` and
`on_runner_revoke` (with `stopped`) are compared with their items.

## A web change that adds a hub route or a non-admin caller path brings its fixture route and smoke cases in the first push

**Id:** 482e14f4-f255-4a94-b8e2-9affae1b91a5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** jour fixe of 2026-11-08 (round jfx-x83wyff3vxm0, proposal r7, adopted by the maintainer as req-xe7zx286qefx); card tsk-4npgz5hvsx3e; `CONTRIBUTING.md` ("Before the first review")
**Revisit when:** the smoke derives its caller paths from the fixtures or the hub's routes by itself

A web pull request that adds a hub route or a non-admin caller path adds, in its first push, the route to the
fixtures and one smoke case per caller path (the in-memory "mock as an owner with trust `member`" pattern from
#1472). Its review request names the caller paths the smoke covers.

**Reason:** #1472 needed three review rounds for fixture gaps rather than product code, and #1479 had a gate
test that could not fail.

**Rejected alternatives:**
- The reviewers finding the gaps in round one, as before: the extra rounds above.

## The smoke runs on a clock that starts at a fixed moment, not at the day it runs on

**Id:** 3f9c2e71-8b4d-4a6e-9d15-c7e0a2b4f863
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's order of 2026-12-01 after the red web smoke on #2317 and on main 2036918f
**Revisit when:** a smoke case needs a later "now" than `CLOCK_START`, for example a fixture dated after it; then move `CLOCK_START` forward with the fixtures, never back to the real date

`web/tools/smoke.js` replaces the host `Date`, before the page's scripts load, with one whose
`now()` and argument-less `new Date()` read `CLOCK_START` plus the real time elapsed since the run
began. The page reads that `Date` through the vm context, so every window it measures from now (the
board's and the Overview's 14 closed days, a session younger than an hour, a credential revoked in
the last 30 days, "yesterday" in chat, relative times) is measured against the same moment on every
run. A case that sets `Date.now` itself still does so.

**Reason:** the fixtures carry fixed dates and the windows roll with the real clock, so a check
passed until its fixture's date left a window and then failed on every branch at once. The
outsider's done card tsk-t003, closed 2026-11-17T09:00Z, left the 14-day window at
2026-12-01T09:00Z and blocked every web pull request. The clock still moves with the time elapsed,
so waits, timeouts and "a minute later" cases behave as before.

**Rejected alternatives:**
- Fixture dates relative to now (`closed_at` computed when the fixture loads): it fixes only the
  dates someone thinks of, each the next time one tips over; the fixtures in `js/api.js` are
  dashboard code under the shell budget; and dates that change on every run break the cases that
  compare drawn text.
- A clock pinned around the outsider block alone: the other windows would tip one by one.
- A clock frozen at one instant: the waits and expiry cases need time to pass.

## A fixture dataset for manual checks is loaded on request by `?dataset=`, over the default fixtures, and stays out of the default bundle

**Id:** a9559405-d40e-4e4a-95c9-fe5f7aeba00f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-sptbjst8cwgt, from the deviation noted in #2891 (tsk-mnkb8rrg6a6a): the approved-head views could be reached only inside the smoke run
**Revisit when:** fixture mode becomes possible on an http origin, or a dataset needs to change fixture files of more than whole files (for example add to a list without replacing it)
**See:** fixtures.md#fixture-mode-only-on-file-an-https-origin-never-loads-the-fixtures — beba53ac-5380-42e4-bae7-fbc33afe83ed — as of 2026-12-30

`web/fixtures/datasets/<name>.json` holds whole fixture files keyed as in the default bundle
(`maity/tasks.json`, ...). `tools/check.py --write` bundles every dataset into
`fixtures/datasets/datasets.js` (`window.MAITY_FIXTURE_DATASETS`) and leaves `fixtures/datasets/`
out of `fixtures/fixtures.js`. `js/api.js` loads that bundle only on `file://` and only when the
page address carries `?dataset=<name>`, and lays the named dataset over its copy of the default
fixtures; an unknown name changes nothing. `approved-head` sets `head_approvals` to 2, marks
tsk-0005 merged on an unapproved head, and gives tsk-0003 a history entry with an override and
tsk-0012 one whose reason was removed. How to load it is in `web/README.md`, "Fixture mode".

**Reason:** #2891 left the fixture card and the override entries out because new default fixture
data shifts counts that smoke cases assert. A dataset loaded only on request leaves the default
set, and so every count, as it is. `head_approvals` is 2 because the fixture reader is a human
who reviews, and the reader's own move counts as one approval of the merged head, so with 1 the
move to Done would pass and the form would not open. The dataset sits under `fixtures/`, which the
image build leaves out (`deploy/Dockerfile.dockerignore`), and the query is read only in fixture
mode, which exists on `file://` alone, so nothing of it reaches a served dashboard.

**Rejected alternatives:**
- Adding the card and the entries to the default fixtures and adjusting the smoke counts, as the
  plan of #2891 had it: changes the default set the card asks to keep, and every later fixture
  change would carry those cases.
- A second fixture project directory: it would show up in the project list and counts of the
  default set.
- Keeping the dataset inside `fixtures.js` under keys the page skips: the default bundle grows
  and is parsed on every fixture page load, and a skipped key is easy to mistake for a project.
- A separate bundle per dataset, loaded by name: one bundle for all datasets keeps the loader
  simple while there are few.
