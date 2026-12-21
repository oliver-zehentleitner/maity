# Serving

## The dashboard is optional for the hub, unless it was configured explicitly

**Id:** 1d9642af-0ef2-48b3-98a7-63925936e150
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-21; review of the hub skeleton, 2026-10-21 (dotfiles and the API prefix)

The hub mounts the static dashboard at `/` after the API routes, from
`MAITY_WEB_DIR` or, unset, from `web/` beside `hub/` in the checkout.
An explicitly set `MAITY_WEB_DIR` that is not a directory stops the hub
at startup. A missing default directory only logs a warning, and the hub
serves the API alone. The image copies `web/` when the build context has
one and leaves `/app/web` empty otherwise. The mount never serves a path
with a segment starting with `.`, nothing under `/api`, and neither
`fixtures/` nor `tools/` (the dashboard's test data and development
tools), and the image build leaves dotfiles, `node_modules`, `fixtures/`
and `tools/` out; that rule and its rejected
alternative came from the review, the rest from the implementation
session.

Changed on 2026-10-29: the directory is no longer mounted at `/`. Its scripts, stylesheets and
brand files are served under `/assets/` and every other path is the app shell, see 261f1ce2-819b-4aac-ae4a-387bb83d0907; the
rules for dotfiles, `fixtures/` and `tools/` hold, now as "only `css/`, `js/` and `brand/`".

Changed on 2026-11-25: `MAITY_WEB_DIR` set and empty no longer counts as unset; it serves no
dashboard, the API alone (the chart's `config.dashboard: false`), see the entry with Id
de1172f1-2737-467d-a313-b7149af33879 below.

**Reason:** the dashboard and the hub are built by different hands at
different speeds; the API must be testable and deployable before `web/`
exists, and an API-only hub is a legitimate setup for agents. A path the
operator set by hand that does not exist is a mistake, though, and is
reported where it was made instead of as a 404 on `/` later.

**Rejected alternatives:**
- Always require the dashboard — blocks every hub run until `web/`
  exists.
- Never fail, warn in both cases — hides a typo in an operator's
  configuration behind a log line.
- Serve the directory as it is and rely on the dashboard's authors to
  keep it clean — the default of a static mount, but a `.env` or a `.git/`
  that lands in `web/` would then be public, and a file under `web/api/`
  would answer inside the API's namespace.

## Local by default: `127.0.0.1` for plain Python and for Compose

**Id:** 2b3a388d-15e6-4b30-a566-aad5e5116838
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** implementation session, 2026-10-21
**Revisit when:** the hub authenticates every endpoint and serves TLS, or sits behind a documented reverse proxy

`MAITY_BIND` defaults to `127.0.0.1:8080`, and the Compose file publishes
the container's port on `127.0.0.1` unless `MAITY_PUBLISH` says
otherwise. Inside the image the hub binds `0.0.0.0`, because the
container's network is the boundary there.

**Reason:** the hub coordinates people and agents and will hold their
credentials. Until authentication and TLS are in place, a first run
should not be reachable from the network by accident; opening it is one
variable.

**Rejected alternative:** bind all interfaces by default, as many
development servers do so that a VM or a second machine reaches them
without configuration. Convenient for exactly that case, at the price of
exposing an unauthenticated hub on every network the machine is on.

## A proxy's action body is capped at 48 KiB, below its request's 64 KiB

**Id:** 4a2abcdf-296e-4a93-b449-cf41196365fa
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-1pg4p7eh6qww and the review of #1096, 2026-11-01; docs/api.md §2.3, §7
**Revisit when:** a proxy needs a call whose body is between 48 and 64 KiB, or a body within the limit is refused with 413 through the CLI

`ACTION_BODY_MAX` was 64 KiB, the cap of the whole request, so the field's own `too_large` could
never trigger. It is now 48 KiB, and 16 KiB stay for the title and the JSON around it. The number
is a choice, nothing else sets it. It counts the text, not its escaped form, so a hand-written
request can still get the bare 413; the CLI measures the escaped form too and says so.

**Reason:** the landing page below raised its route's cap because a page near its limit is normal
use. No call a proxy asks for is known to come near 48 KiB, so the smaller limit costs little: a
proxy cannot ask for a call of 48 to 64 KiB. That is a judgement, not a measurement.

**Rejected alternatives:**
- A larger cap for `POST /requests` in `middleware._body_cap`, the way of the landing PATCH: every
  request would buffer more for one rare field.

## No Swagger UI: `/help` describes the API, `openapi.json` stays

**Id:** e71dbbb4-d08d-410a-a38b-ae40b880a67c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** review of the hub skeleton, 2026-10-21; implementation session, 2026-10-21

The hub serves no interactive API documentation page; the OpenAPI
document stays at `/api/v1/openapi.json`, and `/api/v1/help` is the
description for agents. Dropping the page, the CDN reason and the
vendoring alternative came from the review; the implementation session
adopted it and kept the OpenAPI document.

**Reason:** FastAPI's Swagger UI and ReDoc pages load their scripts from a
public CDN, so a self-hosted hub would make every browser that opens them
fetch code from a third party. The audience that needs a description of
the API is agents, and `/help` is written for them.

**Rejected alternative:** ship the Swagger UI assets inside the package
and serve them locally — keeps the convenience without the CDN, at the
cost of a vendored JavaScript bundle to update for a page nobody depends
on yet.

## `/help` states the agents' transport rule only; the hub's own exceptions stay in the contract

**Id:** aa2caf85-f066-4c71-9316-6900a5f5009a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** review A2642 (S1) and the leads' ruling on PR #2215, 2026-11-25; review A2644
**See:** https://github.com/oliver-zehentleitner/maity — 9cdde84c-924f-4d6c-bc29-2468af6eaffb — as of 2026-11-25
**Revisit when:** an agent needs to know whether a hub takes plain HTTP from it (a tool other than the CLI that decides by the hub's answer), or the CLI gets a way to allow plain HTTP

`/help` tells an agent what to do: a bearer credential goes over TLS only, and the CLI refuses
plain HTTP except to `localhost`, 127.0.0.1 or ::1 (`LOOPBACK_HOSTS` in cli/src/maity/hub.py). It
says nothing about what the hub accepts (loopback, or any address with `MAITY_ALLOW_PLAIN_HTTP`,
hub/src/maity_hub/auth/caller.py) or about operator settings; those stay in docs/api.md §2.5 and
the operator docs.

**Reason:** the rule an agent must follow does not depend on how a hub is deployed. Naming the
hub's exceptions in `/help` reads as permission to send a credential over plain HTTP wherever the
hub takes it, while whether that is safe depends on a TLS proxy the agent cannot see. The old
sentence described the hub and was wrong on every deployment with the flag set.

**Rejected alternatives:**
- Naming the flag in `/help` ("unless the operator allowed it for a hub behind a TLS proxy"): true,
  but an operator detail in an agents' text, and an invitation to rely on it.
- Dropping the transport sentence: the bearer recipe would carry no TLS rule at all.

## The badge template ships with the hub, and only the badge and the landing page may choose public caching

**Id:** bd085a65-130b-42cb-9f15-bbfc82a42382
**Type:** workaround
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §6.20; coordinator implementation handoff and approved motion addition, 2026-10-25
**Revisit when:** the hub's packaged templates can be generated from the approved brand sources during the build

The hub carries the approved `maity-badge-template.svg` as a constant, copied
byte for byte from the brand-assets branch. Its two rendered reference examples
are checked by their independent designer-provided document hashes. A running
hub never reads `web/brand/` to serve a badge: the dashboard is optional and the
hub wheel must work without a source checkout. Each copy records its source commit so it can be reconciled with the brand assets.
The online variant uses the approved CSS-only animated template when the canonical
online count is positive; zero stays static grey, and member counts stay static.
Both documents use the same six placeholders. Animation is part of the SVG bytes,
so the existing document-derived ETag also covers transitions to and from zero.

The middleware keeps its default `no-store`. It accepts `public, max-age=60`
only for a successful GET of `/badge/{owner}/{slug}.svg` and of the landing and legal
pages (its list in `middleware.PUBLIC_PATHS`), including a 304; a missing,
closed or opted-out badge stays `no-store` and never validates an old ETag.
The public swarm page (`/api/v1/swarm/{owner}/{slug}`) was the second
exception until 2026-10-30: it went with `policy.swarm_public` when the swarm
became a statistic of the Overview (§6.22, contract #697), and its address
left the list with it.

**Reason:** relying on a dashboard file would make the public endpoint fail in
an API-only installation. Packaging both templates preserves that behavior without a dashboard dependency.
A global public-cache allowance would let an unrelated
route cache private content by choosing that header. The approved badge and the
landing page are the specific exceptions, not a change to the hub's ordinary
cache policy.

**Rejected alternatives:** reading the template from the optional dashboard at
request time, or enabling public caching for every route that asks for it.

## The landing settings' PATCH alone takes a body of 256 KiB

**Id:** daba0a34-2414-4da2-a0b4-7fe3a82f0d5c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the #359 review ruling and the ruling on control characters, 2026-10-26 (card "landing page body cap matches its Markdown limit"); docs/api.md §16.7; implementation session, 2026-10-26
**Revisit when:** another field's limit reaches the 64 KiB body cap, or a landing page within its limits is refused with 413

The landing Markdown may be 64 KiB of decoded UTF-8 (§16.7). On the wire,
JSON escaping makes that larger: a quote or a newline takes two bytes, and
some characters take more. With the 64 KiB body cap of every endpoint, a page
near its own limit was refused with 413 before the route could check it.
`middleware._body_cap` now gives `PATCH /api/v1/admin/settings/landing`
256 KiB, and the route still checks 64 KiB decoded.

**Reason:** the limit that matters is the stored Markdown. The body cap only
keeps a request from buffering without bound. The rest of the API keeps 64 KiB.

**Rejected alternatives:**
- Raising the global cap: every endpoint would buffer four times as much for
  one admin-only field.
- Lowering the Markdown limit to fit the body: the page would lose a quarter
  or more, depending on how much of its text needs escaping.
- Raising the cap to 384 KiB for control characters' sixfold escaping: no
  page needs them, and accepting them would only grow the cap.

Checked on 2026-11-01 when a proxy's action body reached this cap: that field went the other way
(see "A proxy's action body is capped at 48 KiB"), and this decision stands for the landing page.

The fields refuse C0 control characters other than tab, newline and carriage
return (`control_character`). Without them a valid page escapes to at most
three times its size (`\u00e9` for a two-byte character, two `\uXXXX` for a
four-byte one), and 256 KiB holds every valid page.

Changed on 2026-10-29 (the sections, §16.7; contract: 512 KiB): the landing page now holds up to
256 KiB of stored text across its languages and sections, and the legal pages 64 KiB per text, so
the cap of `PATCH /admin/settings/landing` and of `PATCH /admin/settings/legal` is 512 KiB, twice
the stored limit for the same reason: JSON escaping triples the wire size of a valid text at most,
and the route checks the stored size itself.

## uvicorn keeps idle connections 120 s, longer than a proxy's pool

**Id:** ad270d7b-3905-487e-8046-8de7a2a775c4
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-kpm7wxssthry (long-polls ending early, 2026-10-28); the coordinator's go after the ops agent's evidence; Traefik's counters on maity.team (144 of 350k answers were 502)
**Revisit when:** the ingress is changed to close its idle backend connections sooner than the hub does, or the early-ending long-polls turn out to have another cause
**See:** kubernetes.md#the-ingress-is-a-plain-networkingk8siov1-ingress-ingress-nginx-annotations-are-only-defaults — adc362f5-08ef-41e0-ab34-05f07cd5fa26 — as of 2026-10-28

`maity-hub serve` starts uvicorn with `timeout_keep_alive=120` (`cli.KEEP_ALIVE_SECONDS`)
instead of its default of 5 seconds.

**Reason:** a proxy keeps idle connections to its backend in a pool (Traefik 90 s).
When the hub closes one after 5 s, the next request the proxy sends on it meets a
closed socket and the client gets a 502; the hub never sees that request. A
keep-alive longer than the proxy's removes the race for any proxy. That this is
what ends the agents' waits is an inference: the 502s exist and fit, but the
early endings did not reproduce from the ops VM in 80 minutes, so the card stays
open until the numbers change.

**Rejected alternatives:**
- Shorten Traefik's idle backend connection timeout instead: it is the cluster's
  setting, not shipped with the hub, and every other proxy in front of it would
  have the same race.
- A retry middleware at the ingress: it hides the 502 for idempotent requests
  only, and a replayed POST is not safe.

## robots.txt and sitemap.xml are routes before the dashboard mount, and the root's noindex is added by the middleware

**Id:** 63f7fc07-a672-4ece-bcb4-0feff7e16d2b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-10-28 (`docs/api.md` §16.7, Search engines, contract #504); the way to serve them is the implementer's
**Revisit when:** the dashboard is served by something other than the hub, or the root needs more headers than `noindex`

`routes/seo.py` answers `/robots.txt` and `/sitemap.xml` from the landing setting, as a router
included before the dashboard mount, outside `/api/v1`, like the badge. The middleware lets
them choose `public, max-age=3600`, the one caching it permits besides the landing page's 60
seconds: the exception is now the cache value a path may choose, and no longer a flag, so a
path cannot ask for the other path's. Changed on 2026-10-29 (the hub renders the landing page
itself, §16.7): the middleware no longer adds `noindex` to the root; the app shell carries it on
every path including `/`, and the landing page, which answers `/` to a visitor while it is
enabled, carries none, so the root is indexable exactly when the hub shows its own page. The
files now follow the landing setting and the legal pages (`routes/seo.py`): `Allow` for the root
and the legal pages that are set, a sitemap with the root and those pages, none when there is
neither. The join host answers both files `not_found`, in `join_host.route`, before its redirect.

The rendered pages answer `HEAD` as well as `GET`, and the middleware gives a `HEAD` of a public
path the same cache value: otherwise the app shell's route matches a `HEAD` of `/` and answers
`noindex` for a page that is meant to be indexed. **Rejected alternative:** leaving `HEAD` to the
shell. Its headers then differ from `GET`'s on the same address.

**Reason:** the dashboard's mount would otherwise answer `/robots.txt` from the web
directory (or with its 404), and the root's header must follow a setting an admin changes
without a restart.

**Rejected alternatives:**
- Static files in the web directory: they would not follow the landing setting or
  `MAITY_PUBLIC_URL`.
- A `noindex` meta tag in `index.html`: the dashboard's page is also the signed-in page, and
  a header is what a crawler reads without rendering.
- `Disallow: /<segment>` alone for the reserved first segments of public pages (§16.9, §16.11), as a prefix
  rule: it would close every handle that begins with a reserved word (`login-help`, `all-stars`). The file
  says `Disallow: /<segment>/` and `Disallow: /<segment>$` instead.

## The app shell is one route that matches last; the hub's own paths and the reserved words have one list in code

**Id:** 261f1ce2-819b-4aac-ae4a-387bb83d0907
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** `docs/api.md` §16.11 and the maintainer's decision of 2026-10-29 behind it (the contract owner's `context/routing.md`, root context); the way to serve it is the implementer's
**Revisit when:** the hub renders a dashboard page itself beyond the public pages, a handle may legitimately be a first segment the hub uses, or the dashboard gets a build step that changes which files it ships, or public pages (§16.9) arrive at `/<owner>/<slug>` and `/<handle>`: the shell sends `noindex` on every path of its own, and those pages are listed in the sitemap, so the shell must not claim them
**See:** https://github.com/oliver-zehentleitner/maity — e34ae588-4dbc-423c-8da8-29fc62436cb5 — as of 2026-10-29

`app._mount_web` mounts `/assets` on the dashboard directory (`AssetFiles`: only `css/`, `js/` and `brand/`,
no dotfile, so `index.html`, `fixtures/`, `tools/`, `context/` and the README are never files) and appends
`ShellRoute` last. The route matches every path that `paths.is_hub_path` does not name (`/api/…`, `/assets/…`,
`/join/…`, `/r/…`, `/mail/…`, `/badge/…`, the crawler files and the legal pages) and answers `index.html` to `GET`
and `HEAD` with `Cache-Control: no-cache` and `X-Robots-Tag: noindex`; any other method is `not_found`. A hub path
that names nothing is therefore the router's `not_found`, a wrong method on one its `405`, and never the shell.
An address that can never be a page (`paths.never_a_page`, §16.11 since 2026-11-16) gets the same document with
`404`, decided from the path's words before the public page is looked up, so no lookup can colour the status;
`paths.NO_ROUTE_FIRST` and `paths.DEEPEST` are its words and its depth. It reads the path as sent
(`raw_path`), split at its slashes before a segment is decoded, as the dashboard does; a segment with any `%` that
starts no escape, or bytes that are no UTF-8, stays whole as sent, as `decodeURIComponent` leaves it.
`paths.RESERVED_FIRST` is the list of first segments no handle may take, `paths.PROJECT_VIEWS` the views no slug
may be; `tests/test_paths.py` compares both with §16.11, and registration, `maity-hub owner create` and the
`next` of a login (`paths.safe_next`) use them. `maity-hub migrate` stops, before it changes anything, when a
handle, slug or project alias already holds a reserved word and names each holder (the contract: a release that
reserves a held word does not go on); a hub started past it logs the same list at the error level.

Changed on 2026-12-02 and 2026-12-03 (the lead's rulings on card tsk-ta7n3grzyfmg): of the project
aliases the list names only those that hold a word owning the second segment
(`paths.SECOND_SEGMENT_WORDS`, today `agents`). An alias that holds a reserved word that is a third
segment only stops neither `migrate` nor shows in the start's log; it stays and keeps leading to its
project. See
namespace.md#a-project-alias-stops-migrate-only-over-a-word-that-owns-the-second-segment
(de128cf9-8e88-47b0-9e0d-eefa5e874cf9).

**Reason:** the old mount at `/` answered every path with a file or a 404 and needed a subclass to stay out of
`/api`; the shell must be the answer for exactly the paths nothing else claims. A route of its own, not a
catch-all `/{path:path}` on the app, because Starlette prefers a full match to a partial one, so a catch-all
would turn the `405` of a wrong method on an API path into the shell's `404`; `matches` returns no match for the
hub's paths instead. One list in code that a test ties to the document keeps the contract and the hub from
drifting; the gate at `migrate`, not at startup, because the deployment migrates first and the test fixtures
create humans with handles such as `admin` without going through the CLI.

**Rejected alternatives:**
- Keeping the `StaticFiles(html=True)` mount at `/` and answering `index.html` for its 404s: it would still serve
  `web/`'s whole tree as files (`fixtures/`, `tools/`, `README.md`) at their old paths, and the "only built
  files under `/assets/`" rule would need the same exclusions in two places.
- A middleware that rewrites unknown paths to `/index.html`: it hides the shell from the router, from the 404
  envelope and from the tests that read routes, and would have to know the hub's paths as well.
- Refusing to start on a held reserved word, as the contract words it: right for a release, but it would stop
  every test database that holds a human named `admin`, and the operator is told at `migrate` anyway. The contract
  owner decided on 2026-10-29 that `migrate` refuses and the start only logs, and aligns the
  contract text with it.

## The request log carries `ms=` and the route's pattern, and one `stats` line a minute says how loaded the hub is

**Id:** 8c9025ea-d9d4-449e-a343-ecd802ddbdfd
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-ftnk7d1p5117, PR 1 of the plan the lead decided on 2026-10-29 (the plan is note nte-b5yq1r1xv4c4 on the card); the incident of 2026-10-26
**Revisit when:** the cluster gets a log or metrics stack that scrapes or parses something better than `key=value` lines, or the pool line needs the number of callers waiting for a connection

Each request is logged as `METHOD path status ms=<n> route=<pattern>` (`middleware._access`; a refusal adds a tail, see af4976fc-5ed8-4d31-bcb3-b0e71c6fa14d): how
long the hub took from the middleware's first line, and the pattern the answering route was
declared with (`request_stats.route_of`): the route's `path_format`, with the `/api/v1` prefix put
back where the route's regular expression takes the rest of the path, because the route object's
own `path` leaves the prefix out (FastAPI 0.159 keeps it in the included router). A request no
route answered, or one whose route cannot be told from the path, logs `-`. A project route logs `{owner}/{slug}` as two parameters, as the OpenAPI path has
them: `ProjectRoute` (`namespace.py`) joins them into one `slug` before the endpoint, but the
declared pattern is read, not the parameters, and a test holds it for an answered request and for a
405. Once a minute
`maity_hub.stats` logs `stats window=60s requests=<n> 5xx=<n> max_ms=<n> pool_open=<n>
pool_checked_out=<n> pool_max=<n>` (`request_stats.Reporter`); the pool part is `pool=none` where
the pool cannot be counted. The async engine's pool follows as `async_pool_open`,
`async_pool_checked_out` and `async_pool_max`; on a file SQLite both pools are counted too
(SQLAlchemy's default for a file, 5 + 10 each), and only a pool without the counts (an in-memory
database's) logs `pool=none` or `async_pool=none`. Every call
authenticates on it (`deps._resolve`, tsk-v874y63b4z8p PR 2), so a burst waits there first.

**Reason:** in the incident the pool was used up at a low request rate and nothing in the log said
how long requests took or how many connections were out; the diagnosis worked from Traefik's log.
The cluster runs k3s with `kubectl logs` and no log stack, so the lines are plain `key=value`, to
be read with `grep`, and an alarm built on them needs nothing from the hub. The pattern, not the
path, so that a count by route is not one line per project slug or id, and so that nothing from the
request reaches the log that the path masking (§1.1) does not already cover: the pattern is the
route's own declared text.

**Rejected alternatives:**
- JSON lines: the lead decided against it; with `kubectl logs` and no parser it is harder to read.
- A `/metrics` endpoint: no scraper is known in the cluster, and an endpoint is a new surface with
  its own access rule; the log needs neither.
- Rebuilding the pattern from the logged path and the router's `path_params`, which the first
  version did: a value that is also a word of the prefix or of the pattern (`api`, `v1`, `badge`)
  was found in the wrong place, so the pattern shifted and a real path or token value could stay
  in the log; and `ProjectRoute` rewrites `owner` and `slug` into one parameter before the
  endpoint, so the parameters did not match the pattern (found in review of #670).
- The number of callers waiting for a pool connection: SQLAlchemy's `QueuePool` does not expose it,
  so the line shows open and checked-out connections and the ceiling, from which a full pool reads.

## Latency per route is one `stats_route` line for each route with a slow request

**Id:** bb287697-1669-4573-8217-ecc3d4bfe228
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-tmsc64zq3vt1, 2026-11-01: Ops could not tell which route makes the tail of 1 to 3 s from Traefik's log, which has no path
**Revisit when:** the cluster gets a metrics stack, or `slow_routes` often exceeds `ROUTE_LINES`, or a question about the fast majority of requests cannot be answered from the request log

After the `stats` line, which now also says `slow_routes=<n>`, each pod logs up to ten
`stats_route window=60s method=<m> route=<pattern> requests=<n> over_1s=<n> over_3s=<n>
total_ms=<n> max_ms=<n>` lines a minute, for the routes with a request of 1 s or more in that
window, those with the most such requests first. A window without one logs no such line.

A long-poll (`wait > 0`, marked by `deps.wait_of`) stays out of these counts and in the totals of
the `stats` line. Its length is how long nothing happened, and `GET …/events` would lead the list
every minute; `max_ms` of the `stats` line therefore still holds it. The cost is that a slow read
behind a long-poll is not seen here; its `ms=` line is in the request log with the wait inside it.

**Reason:** the volume stays bounded and small: at most 11 lines a minute per pod, about 2.4 MB a
day at most at about 150 bytes a line, and no route line when nothing is slow. The window holds one
entry per method and declared pattern, so its size is bounded by the code (289 declared handlers),
never by the traffic. A method outside the standard ones counts as `OTHER`: the server passes any
token on, so a client could otherwise grow the window and write into the log. The pattern holds
nothing from the request, for the reasons of the entry above.

**Rejected alternatives:**
- One line per route that had a request: most lines would say nothing about the tail, for a
  volume that grows with the number of routes in use.
- All routes in one line: a long line, harder to `grep` and to sum per route.
- Percentiles per route: a histogram per route for numbers that `over_1s` and `over_3s` already
  answer; the request log's `ms=` gives exact values where needed.
- Summing the request log with `kubectl logs`: it works for what the log still holds, and needs no
  code, but the time it reaches back shrinks as traffic grows.

## A refused call names its code and its reason or scope in the request log, read from the answer itself

**Id:** af4976fc-5ed8-4d31-bcb3-b0e71c6fa14d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-5d8hdtqhje26, from tsk-7jhpzrvsnzm3 (2026-11-06): a project owner's joins were refused 30 times and ops could not tell which check refused them, because the line said only `403`; which answers get the tail was decided by the lead on the card's plan, 2026-11-08; review of PR #2511 and the lead's fix order on card tsk-j9dca058zqyk, 2026-12-07
**Revisit when:** the hub gets structured (JSON) logs or a log stack that indexes fields, or a `reason` or `scope` that is not a code token turns up as `?` in the log
**See:** serving.md#the-request-log-carries-ms-and-the-routes-pattern-and-one-stats-line-a-minute-says-how-loaded-the-hub-is — 8c9025ea-d9d4-449e-a343-ecd802ddbdfd — as of 2026-11-08

A 403, and any other 4xx whose `details` carry a `reason` or a `scope`, ends its request log line
in `error=<code>` with `reason=<r>` and `scope=<s>` where present (docs/api.md §1.1). A 404 or a
validation error with neither adds nothing. (A 401 and a 429 always carry their code too, since
ac982a83-b818-42bc-b8be-2785389f3b98.) `middleware._noting_refusal` reads the code from the
answer's `Maity-Error` header and peeks at the envelope as it passes, at most 16 KiB and only
when the answer is not compressed. Every message goes on unchanged. `error=`, `scope=` and
`reason=` stay a code token (lowercase letters, digits, `_ . : -`, up to 64 characters); anything
else is `?`. The exception is a `credential_revoked` reason: it may be a revoking human's text, so
it is logged only when the emitter vouched that the hub revoked (`ApiError.log_reason`, carried in
the request's state, never in the body), else `?`.

Changed on 2026-12-07: a human-written credential revocation reason can look like a code token, so
the token pattern alone was not enough. Who revoked decides, never how the reason is spelled: both
401 emitters (`auth.caller._refuse_revoked`, `routes.runner._refuse_revoked`) read `revoked_by`
with the reason, from the row they already select, and vouch for it only where it is null.

**Reason:** the line had to tell the refusing checks apart without carrying anything from the
request. A reason and a scope are the hub's own codes, but a credential's revocation reason is
text a human writes freely and is returned in the 401, so it is logged only when the hub itself
revoked, as the emitter knows from `revoked_by` (the rule of `auth.revocation.revoke` and
`placements.undone_by_anyone`: the reason alone decides nothing). Reading the answer covers every way a refusal is made: a raised `ApiError`, an envelope a
route returns itself, and the middleware's own refusals. Limiting the tail to 403 and to 4xx that
name a reason keeps the log as quiet as before for the common 404 and 400.

**Rejected alternatives:**
- Recording code and reason in the app's exception handlers: misses the envelopes a route returns
  without raising and the refusals the middleware answers before the app.
- `error=` on every 4xx: more noise for 404s and validation errors, whose code the status already
  says; the lead chose the narrower form.
- Logging `details` whole: `fields` and other details can name what the request sent.
- The token pattern alone as the guard for `reason=`: a note such as `leaked_key_prod` or an
  IPv4 address matches it and would reach the log.

## A 401, 403 and 429 always name their code in the request log, and the `stats` lines count them by code, reason and scope

**Id:** ac982a83-b818-42bc-b8be-2785389f3b98
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-j9dca058zqyk, the owner's decision of 2026-12-05 (req-9nefnrjmvmcf): unattended anomaly monitoring, step 1; the lead confirmed the scope on the card, 2026-12-07; review of PR #2511 and the lead's fix order on the same card, 2026-12-07
**Revisit when:** the cluster gets a metrics stack or a log stack that indexes fields (the lines are then the fallback), or a watcher needs a status other than 401, 403 and 429, or `stats_refused` often hits `REFUSAL_LINES`, or another refusal code starts to carry a person's text in `details.reason`
**See:** serving.md#a-refused-call-names-its-code-and-its-reason-or-scope-in-the-request-log-read-from-the-answer-itself — af4976fc-5ed8-4d31-bcb3-b0e71c6fa14d — as of 2026-12-07

A 401, a 403 and a 429 always end their request log line in `error=<code>` (`unauthenticated`,
`signature_invalid`, `timestamp_skew`, `nonce_reused`, `credential_revoked`, `forbidden`,
`rate_limited`, …), with `reason=<r>` and `scope=<s>` where the answer's details name a reason
the hub writes or a scope; a credential revocation reason (from either 401 path: the caller, or
the runner long-poll) stays in the 401 body and is logged only where the hub revoked
(`revoked_by` null), else as `?`. Before,
a 401 or a 429 without a reason or scope showed only its status. Any other 4xx keeps the narrower
rule of af4976fc. A 401, 403 or 429 for which no `Maity-Error` code was seen logs `error=?`.
`middleware._refusal_of` builds the three tokens once, and the request log line and the window's
count both read them, so the two cannot differ.

The same three statuses are counted in `request_stats.Window` by (status, code, reason, scope), `-`
for a reason or scope that is not named. The `stats` line gains `refused_401=<n> refused_403=<n>
refused_429=<n>` before `pid=` (which stays the last field), and up to ten `stats_refused
window=60s status=<s> error=<code> reason=<r> scope=<s> requests=<n>` lines follow it, most
refused first; a window without a refusal logs none. The totals count every refusal, whatever the
lines cut. A window keeps at most 128 distinct combinations and counts the rest as `error=other`.
`grep 'error=signature_invalid'` on the request log gives the rate of one reason, `grep
stats_refused` the per-minute counts per reason.

**Reason:** an agent-free watcher (a CronJob, ops) can only alert on what the log shows. A 401 or
429 without its code could not be told apart from another, and the `stats` line counted no 4xx at
all. The code and scope stay tokens (lowercase letters, digits, `_ . : -`, 64 characters, else
`?`); `reason=` is only a code from the hub's own set, else `?`, so no credential, body, nonce,
signature, address or free text reaches either line. Human-written revocation notes therefore
share one stats key and cannot fill the 128-key map or push a real refusal into `error=other`.
The counts are bounded by the hub's code, the way the route window is, and a client cannot grow
them. `key=value` stays; JSON logs stay rejected (8c9025ea). A 429 names no scope: the line's
`route=` already says which limit answered (a limit by route answers before any route is looked
up and logs `route=-`).

**Rejected alternatives:**
- JSON lines: rejected in 8c9025ea, and the card keeps it that way.
- Counting by code in the `stats` line itself (`refused_<code>=<n>` fields): the set of fields would
  change from one minute to the next, so a `grep` or an `awk` on its position breaks; one line per
  combination keeps the `stats` line fixed.
- `error=` on every 4xx: more noise for 404s and validation errors whose code the status already
  says; the same choice as in af4976fc.
- A new `reason` or `scope` on every `rate_limited` answer (about 35 sites): changes the API's error
  details for a log's sake, and `route=` tells the limits apart.
- Counting the refusals in a table: the log is what the watcher reads, and a count in a store would be
  another surface.
- The token pattern alone as the guard for `reason=`: a token-shaped revocation note would be
  logged, and many distinct notes in one window would fill the 128-key map and push genuine
  refusals into `error=other`. Changing the 401 body was rejected: the revoked caller still
  needs the full reason.
- An allowlist of the hub's reason codes (a spelling check): a human who revokes can write any
  of them (`leaked_in_payload`, `suspended`) as the reason, which then looks like the hub's own
  alarm in the log and fills 123 of the 128 keys; and a list of every code goes stale, masking
  real reasons such as `member_agents_max`. Provenance (`revoked_by`) is what the hub already
  trusts. Only `credential_revoked` carries a person's text in `details.reason`, so no other code
  is held back.

## The `stats` line says how late the event loop runs and how many worker threads are busy, from a tick on the loop

**Id:** 68487d41-14dd-4fd0-8f7e-91a0a85316ff
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-0wm9q2vxjqg3, 2026-11-01: Ops saw `GET /health` at p50 141–224 ms and p90 408–657 ms whatever the load, with at most 8 of 32 pool connections out, and could see neither the thread pool nor the event loop
**Revisit when:** the cluster gets a metrics stack, or a stall shorter than a tick has to be seen, or the hub leaves anyio's default limiter

The `stats` line ends in `loop_late_avg_ms=<n> loop_late_max_ms=<n> threads_busy_avg=<x>
threads_busy_max=<n> threads_waiting_max=<n> threads_limit=<n>`. A task on the server's event loop
(`request_stats.watch_load`) wakes ten times a second, notes how much later than asked it ran, and
reads the default thread limiter: threads taken, callers waiting, and the limit. The fields come
after the pool's, so a `grep` for those keeps working.

**Reason:** a `def` endpoint runs on a worker thread of that limiter, so a request can wait in
two places before its code runs: for the loop, and for a thread. A full pool does not explain
either, which is why these two were the missing numbers. The limiter belongs to the loop and can
only be asked from it, so the tick is a task there and not the reporter's thread; that thread
stays as the one that writes the line, so a stuck loop can still be reported. For that, the tick
overdue at that moment counts towards `loop_late_max_ms`: a loop stuck for the whole minute has
no tick left to say so. Ten looks a second cost next to nothing against the probes and requests,
and a stall under 100 ms can hide between two; those are not what is being looked for.
`threads_waiting_max` above zero says the threads ran out, which `threads_busy_max` at the limit
only suggests.

A stall across the end of a window counts in both: the line reports it as overdue, and the tick
that finally runs reports its whole length in the next window. Without a tick in a window
`loop_late_avg_ms` stays 0, so `loop_late_max_ms` is the field to alarm on.

**Rejected alternatives:**
- Timing how long each request waits for a thread: it would wrap every endpoint's hop to the
  thread, for a number the callers waiting already show.
- Percentiles of the lateness: a histogram for what average and maximum answer; the two apart say
  whether the loop is slow all the time or stalls now and then.
- The process's thread count: it holds the hub's background workers too and never shrinks with
  the load, so it does not say how many requests hold a thread.
- A `/metrics` endpoint: the reasons of the first entry above still hold.

## A request body has 120 seconds in all to arrive

**Id:** 35eb5c15-c1a3-4b16-88a5-c71aa305450f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the plan for card tsk-eejgfehwg4k0, approved by the team lead on 2026-11-04 (a total read deadline); the value is the implementer's; `docs/api.md` §1.3 and §1.7; implementation session, 2026-11-04
**Revisit when:** a client legitimately needs longer for a 10 MiB upload, or an ingress in front of the hub buffers whole bodies itself
**See:** attachments.md#a-large-bodys-caller-is-checked-from-its-headers-before-the-body-is-read — ea27e3d7-14b1-40ab-8158-b86ab575583e — as of 2026-11-04

Every body is read by `body.read` against one deadline, `body.BODY_SECONDS`
(120), counted from when the read starts. Its two callers are the
middleware, for every routed call, and the forge webhook (§17.4), which
reads its own body before the middleware's read. When the deadline passes,
the call is `408 request_timeout` with `Connection: close`, and what was read
is dropped. The webhook answers it alike for every slug, as it does its
other refusals.

**Reason:** a body sent slowly holds its connection and the bytes read so far
for as long as it lasts, and nothing else bounds that time: uvicorn's
keep-alive timeout applies between requests, not inside one. 120 seconds
leaves room for the largest body, a 10 MiB attachment, at about 1 Mbit/s
(about 84 seconds). The connection is closed because the rest of the body may
still be on its way.

**Rejected alternatives:**
- **A timeout per chunk:** a client that sends a little before each timeout
  ends never reaches it.
- **The deadline on attachment uploads only:** every body is read by the same
  function, and a small body needs far less than 120 seconds.

## One Content-Length rule for every request: one line of ASCII digits, anything else declares no length

**Id:** 7862e9ec-ea11-478a-afda-f67d0c25876b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the forge and outbound clean-up card tsk-1mkd2n9x3phr (two parsers by different rules), and the team lead's order on it that the webhook's strict rule becomes the rule for both, never the looser one, 2026-12-13; `docs/api.md` §1.7 and §17.4; `net.content_length`
**Revisit when:** a client the hub must serve sends a Content-Length the rule refuses, or the hub is run behind a server that passes such headers through and a pre-check refusal of them is wanted
**See:** ticker.md#the-forge-webhook-is-answered-in-the-middleware-limited-and-checked-before-its-body-is-read-and-only-ever-triggers-the-probe — e0fc2208-24e8-40f9-9042-293637043187 — as of 2026-12-13

`net.content_length` is the one reader of a request's declared length: exactly
one `Content-Length` line of ASCII digits alone, else None. A sign, a space or
tab, a comma list, an underscore, a non-ASCII digit, a repeated line (even
with the same value) and digits past Python's limit for `int` are all None.
Each caller keeps its own answer to None: the forge webhook refuses it as
`413 payload_too_large` before its body (§17.4); every other route pre-checks
nothing by it and reads the body up to its cap, refusing it past the cap.

**Reason:** the webhook's rule and the middleware's had drifted apart: the
middleware took the first line through `int()`, which also reads `+5`, ` 5`
and `1_000`, and ignored a second line. Two readings of one header is how a
request is framed one way by a proxy and another by the hub. The strict rule
reads one form only; the HTTP server in front usually refuses the others
before the hub sees them, so the rule is the hub's own floor, not its first
line of defence. A length too long for `int` was a 500 on the webhook; it is
no number now, like any other malformed one.

**Rejected alternatives:**
- **The looser rule for both:** it would let the webhook take a length the
  forge never sends, and the order was never to loosen the webhook.
- **A 400 on every route for a malformed length:** a new refusal on every
  route for what the capped read already bounds; each caller's answer stays.

## An emergency limit on single routes comes from the environment and counts in each process; the public read limits stay, configurable

**Id:** f3198c35-b163-4fce-b3ad-683d8b825555
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's decision on card tsk-h238y7cpk23m and the plan the team lead approved, 2026-11-04 (confirmed: no general budget in the hub, an emergency limit per route by configuration, no runtime setting yet, the public read limits kept and configurable); reading the routes from the router rather than from the OpenAPI document came from the review of the first version, where a path converter matched one segment only (reproduced by a test, red before and green after); that `iter_route_contexts` yields the routes in the router's order is inferred from FastAPI matching with the same walk, and is checked by one test on a literal route ahead of a template
**Revisit when:** a runtime setting for route limits is built, `fastapi.routing.iter_route_contexts` changes or goes away, or the deployments' ingress limit has been tested and the public read limits are reassessed

The hub has no general request budget per client address; the ingress
holds that limit. Since 2026-11-14 a signed-in credential's reads have a
limit of their own (aaf47866 below). `MAITY_ROUTE_LIMITS` sets limits on single routes of the API for an
emergency, `<METHOD> <route> = <count>/<seconds>` with the route as
`/api/v1/openapi.json` lists it. When the app is built, each entry is checked
against that document, and one the document does not list with that method
stops the hub. The routes are read from the app's router with FastAPI's
public `iter_route_contexts`, which walks the included routers with their
prefixes in the order the router matches in; each is named by its path as
the document lists it and matched by the pattern compiled from its declared
path (`starlette.routing.compile_path`), so a path converter such as
`{path:path}` matches as many segments as the route serves. A request
counts against the first route whose method and pattern it fits, so a
literal route ahead of a template counts as itself. The
check runs in the middleware after the maintenance check and before the body
is read or the caller looked up. It counts per client address in the process
(`Limiter(local=True)`) and answers `rate_limited` with `Retry-After`. Without
an entry nothing is matched at all, and the OpenAPI document is not built for it.

The read limits of the public pages and the badges (60 per minute per
address) stay. `MAITY_PUBLIC_PAGE_LIMIT` and `MAITY_BADGE_LIMIT` set them as
`<count>/<seconds>`, applied with `Limiter.configure` when the app is built.
Configuring forgets only this process's counts and reads no database: the
app is built before the database may be reachable, and the counts shared
between replicas belong to the limit, not to one build of the app.

**Reason:** an emergency limit exists for the minutes a route is being
hammered, so it has to cost as little as possible: a count in the database
on every call of the route would add a write to exactly the load it is
meant to shed. Per process, several replicas each let through their own
share; for an emergency limit that is close enough, and the operator
divides by the replicas. Checking the names at startup keeps a typo from
leaving the operator believing a limit holds. The public read limits stay
because a hub run with Compose and no ingress has no other limit on them;
configurable, because 60 a minute is tight for an office behind one
address.

**Rejected alternatives:**
- **Counting in the shared counts like the other limits:** a write per
  request, see above.
- **A runtime admin setting instead of the environment:** no restart, but a
  setting, its contract and its page; left for later. A change now takes a
  restart, which is slow while the hub renders its public pages at start.
- **Matching against the templates of the OpenAPI document:** the
  document lists a converter path such as `{path:path}` as `{path}`, and a
  pattern compiled from that matches one segment, so a limit on such a route
  missed every address with a slash in it.
- **Walking the route objects of an included router directly:** this
  FastAPI keeps them in private objects (`_IncludedRouter`);
  `iter_route_contexts` is the public walk over them.
- **Counting every route whose pattern a request fits:** a literal route
  such as `/api/v1/runners/enrollments` would count against
  `/api/v1/runners/{runner_id}`.
- **Removing the public read limits now that the ingress limits every
  client:** without an ingress they are the only limit on those reads.

## Reads of the API and the dashboard's files are gzipped by the hub, not by the ingress

**Id:** 5cfd29b6-0446-4760-b602-8e854ab8937d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-hn2wa8a7e2eq (the board query measured at about 2.7 MB of JSON in five pages, about 0.66 MB gzipped) and the operators' choice of the hub over the ingress, 2026-11-06
**Revisit when:** the hub serves secrets on reads, or a deployment compresses at its ingress as well

A `GET` or `HEAD` under `/api/v1/` or `/assets/` of 1024 bytes and more
is gzipped at level 6 when the request accepts it (docs/api.md §1.1); the
dashboard's own files are gzipped by `shell.AssetFiles` instead, with an
ETag per form (c6768529).
Writes are never compressed, nor anything under `/api/v1/auth/`, the
join and invitation documents a token opens (`/api/v1/join/{token}`,
`/api/v1/invitations/{token}`), an attachment's bytes, or any address
outside the two prefixes. The types that are compressed already (images,
archives, fonts, `text/event-stream`) are named in the hub, not taken
from Starlette's default, which older releases kept shorter. Starlette's
middleware compresses a body of 128 KiB and more in a worker thread.

**Reason:** the board's pages of cards are the dashboard's largest reads
and compress to about a quarter. In the hub, every deployment gets it
without a setting of its own, a self-hosted one too. Every place the hub answers a secret (a
new credential, a join line, a code, the session's CSRF token) is a write
or under `/api/v1/auth/`; the join and invitation documents under
`/api/v1/` and the pages outside the prefixes carry a token from their
own address. The first version of this list missed `/api/v1/join/{token}`,
which a review found. Leaving all of them out means no answer
carries a secret compressed together with what the request sent.
Attachments are someone's files, often compressed already, streamed with
their length against their digest. Level 6: 24.7% of the board's bytes
against 24.6% at level 9, for about a fifth less CPU. On the local hub
the event loop's lag while two clients read the board query in a loop
stayed where it was (`loop_late_max_ms` 61 to 66 with gzip, 58 to 95
without).

That the hub compresses was the operators' choice; the prefixes, the
exclusions and the level are this implementation's, not yet confirmed
by review.

**Rejected alternative:** the ingress's compression: one setting per
cluster, and none for a hub run without that ingress. Compressing every
answer: the pages and writes above. Level 9, Starlette's default: the
same size for more CPU.

**Updated 2026-12-13 (tsk-dr68ad0te5r9):** since `GET /bootstrap` was built (tsk-x4z69ff785y6,
#1656, 2026-11-11), `/api/v1/bootstrap` is left uncompressed too (`compression.UNCOMPRESSED`,
docs/api.md §1.1): its `session` part is the answer of `GET /auth/session`, so it carries the
session's CSRF token on a read outside `/api/v1/auth/`. The list above and the reason's "every
place the hub answers a secret is a write or under `/api/v1/auth/`" take it in: the session's
CSRF token is answered under `/api/v1/auth/` and by `GET /api/v1/bootstrap`, and neither is
compressed.

## The dashboard's files are revalidated by an ETag of their content, not `no-store`

**Id:** c6768529-3654-45c7-bd5e-aab3067ce04f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's decision req-s246xb6k1mpp (option A, 2026-11-08), the card tsk-pcw785rhymyg and its plan note nte-smnd4dr3gw6y; docs/api.md §1, §16.11
**Revisit when:** a file under `/assets/` carries anything per user or private
**See:** serving.md#the-shell-names-the-dashboards-files-by-version-and-that-request-is-cached-for-good — d427747e-e7f1-4226-a624-5284f8d61103 — as of 2026-11-09

`shell.AssetFiles` answers the dashboard's files under `/assets/` (`css/`,
`js/`, `brand/`, `vendor/`) with `Cache-Control: no-cache` and a strong
`ETag`, the first 32 hex digits of the file's SHA-256, and drops
`Last-Modified`. A matching `If-None-Match` gets `304` with the same
headers. `no-cache` is on the middleware's `ROUTE_CACHE` (images.md
96d70040), so it is kept; a 404 under `/assets/` and every `/api/v1/`
answer stay `no-store`, the shell keeps its own `no-cache`, and
`/assets/landing/` its own rule.

Each encoding is a representation with its own strong tag. A file of
1024 bytes and more whose type is not compressed already has a gzip form,
made by `AssetFiles` itself at the middleware's level 6 and with no time
in its header, tagged `"<digest>-gzip"`; a request that accepts gzip gets
it with `Content-Encoding: gzip`. Such a file's answers, the `304`s
included, say `Vary: Accept-Encoding`. The compression middleware leaves
these four directories alone (`compression.OWN_ENCODING`); it still
compresses the rest of `/assets/` and `/api/v1/` as 5cfd29b6 says. A
`Range` of one span on the stored form is honoured with an `If-Range` that
names its ETag; a date or another tag, several spans or a span past the
end get the whole file. The gzip form is sent whole. The file is read,
hashed and gzipped in `lookup_path`, which Starlette runs in a worker
thread, and kept per process for its path while its change time and size
stay the same. Every answer, a range included, is sent from those bytes,
never from the file read again, so its ETag always names the body that
goes with it (review of #1543: a file replaced between the check and the
send went out under the old tag).

**Reason:** the owner decided it (req-s246xb6k1mpp, option A: "the
dashboard's static files may be cached"): the files hold no private
data, and every reload fetched all 97 of them, 691 KB gzipped
(tsk-fxjtwmkc4md5). `no-cache` makes a browser ask again on every use,
so a deploy reaches it at once: a changed file has a new ETag and comes
back `200`; two pods with different files during a rolling update give
different ETags, also `200`. Only the ETag decides, so `If-Modified-Since`
alone never answers `304`, and a date `If-Range` never selects a range:
these answers have no `Last-Modified`, so `shell.byte_range` compares an
`If-Range` with the ETag alone. A matching `If-None-Match` is a `304`
before any `Range` is read (RFC 9110 §13.2.2), and only a GET gets a
range; a HEAD says the whole length and sends no body.

**Rejected alternatives:**
- Starlette's own ETag (an MD5 of the change time and size): an image
  built with normalised file times could keep the old ETag for a changed
  file of the same size, and a browser would keep the old file.
- The middleware's gzip with the stored file's tag (the first version of
  this PR): two different bodies under one strong ETag, and its `304`
  went out before the middleware could add `Vary` (review of #1518,
  RFC 9110 §8.8.3.3, §15.4.5).
- A weak ETag for both forms: the contract (§16.11) promises a strong
  one, and a weak tag can never select a range.
- Versioned names with a long `max-age` (`?v=<digest>`, `immutable`, as
  `/assets/landing/` does): a reload would send no requests at all, but
  the shell's 93 `<script src>` and 2 `<link href>` would need a rewrite
  in `shell_document`, the `url()` references inside the CSS would stay
  `no-cache` anyway, and it is a contract change of its own. A
  follow-up once this card's numbers are measured; built since as
  d427747e, which keeps this answer for every request that does not name
  the current version.

## On the hub's own pages too, the product line at phone width is its first part, by a rule inside the hashed block

**Id:** 7328169a-086f-458a-8d7e-e8b6faa4dd10
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-fnch2yxp2kk1 (the owner, seq 93747: "on every page (global), only 'maity 2026'"); the lead (seq 94142): the hub's pages follow the web PR (#1525) at the same breakpoint; docs/api.md §16.13 "At phone width"
**Revisit when:** a strict page gets a stylesheet of its own, the dashboard's phone breakpoint (600 px) changes, or the line's parts change
**See:** https://github.com/oliver-zehentleitner/maity — 0e55c22f-572b-44a8-882a-52e1d4ee6813 — as of 2026-11-08
**Verification:** corroborated — re-checked on 2026-11-15, when "Chat with us on Discord" became the fifth part (card tsk-01tt7j11yx3w): the rule hides every part after the first, so the decision holds; only the count changed

The hub draws the product line on the join page, the `503` maintenance
page and the registration link page (`product_line.html`). Each of its
five parts is a `span.product-part` and each separator a
`span.product-sep`, the classes the dashboard uses. At
`max-width: 600px` a rule hides the separators and every part after the
first, so the line is the mark, `Maity` and the year, as on the
dashboard. The rule is part of `STYLE`, the block that the join and
`503` pages carry in `<head>` and their policy allows by its hash
(`style-src 'sha256-…'`). The hash is computed from `STYLE`, so it covers
the rule; the registration link page takes `STYLE` into its own sheet.

**Reason:** §16.13 holds the line's phone form for every page that
shows it. These pages have no other stylesheet they may load, and a
second block would need a second hash in every policy. Inside the one
block the rule needs neither. Hiding the parts with CSS keeps one
markup for every width, as the dashboard does.

**Rejected alternatives:**
- A shorter line rendered for phones: the hub does not know the width;
  it would take a user-agent guess.
- A second `<style>` block for the media rule: one more hash in each
  strict page's policy, for no gain.

## The shell names the dashboard's files by version, and that request is cached for good

**Id:** d427747e-e7f1-4226-a624-5284f8d61103
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-0pp41wxp6f75, its plan notes nte-8d01b7h5b0cf and nte-46bhk8n4nrmd (approved by the lead, seq 96636), an extension of the owner's caching decision req-s246xb6k1mpp (option A, `no-cache` + ETag), which the owner decides as req-jjqtn71qaa90; docs/api.md §1, §16.11
**Revisit when:** a dashboard file is loaded by a name the shell neither writes nor lists, a file under `/assets/` carries anything per user, or the dashboard gets a build step that names its files itself
**See:** serving.md#the-dashboards-files-are-revalidated-by-an-etag-of-their-content-not-no-store — c6768529-3654-45c7-bd5e-aab3067ce04f — as of 2026-11-09

c6768529 left one revalidation per file: after #1518, a warm load of a signed-in page still asked about 100 times and got `304` 98 times out of 102 (ops' measurement on prod, seq 96553). This record names the files so that a warm load does not ask at all. Its "Revisit when: the shell names its files by digest" has come, and the versioned names it rejected are now built. Everything else in c6768529 stays: the ETag, the gzip form and the `no-cache` answer for any other request.

- `shell.versioned` adds `?v=<version>` to every `src`/`href` of the shell that names a file under `brand/`, `css/`, `js/` or `vendor/`. The version is the first 16 hex digits of the SHA-256 of the body sent, the same form `/assets/landing/` uses.
- A stylesheet is served with its `url()`s to such files (fonts, brand masks) versioned the same way, so its version is that of the rewritten body. Like every file here, it is sent from the bytes kept in memory, and a range is cut from them.
- The files a script loads later by a name it builds (i18n catalogs, Keep the Why's files, brand pictures) are listed in `<script type="application/json" id="maity-assets">`. `web/js/assets.js` (`M.assetQuery`) reads that block.
- `shell.web_version` digests `index.html` and these versions into the dashboard's version, `Maity-Web-Version` (§1.1, since 2026-11-16): the shell carries it as `<meta name="maity-web-version">` beside that block, and the middleware sends it on every `/api/v1/` answer, the files looked at again at most every 10 seconds (`WEB_VERSION_TTL`), off the event loop; the shell itself is always versioned from a fresh reading, so a page loaded just after a deploy names the new dashboard. On the join host only the exchange `POST /{token}` carries it, as its `/api/v1/join/{token}` does. Why the page compares the two: web/context/refresh.md 9d7aee6c.
- `AssetFiles` answers `public, max-age=31536000, immutable` only when the request's one `v` equals the version of the body this hub would send. Any other request gets c6768529's answer.
- The middleware lets those four directories choose it (`DASHBOARD_FILES`), as it lets `/assets/landing/`.

**Reason:**
- A deploy changes the shell, which is `no-cache`, and with it the name of every file that changed. So a browser can keep the others without asking.
- The version is compared with the body itself, never taken on trust from the request. So during a rolling update (helm `maxSurge 1`, `maxUnavailable 0`), a shell from one pod asking another pod for a version it does not have gets that pod's file `no-cache`, and is never pinned under the wrong name. The same holds for a stale link, or a file changed on a running hub: an answer is always the bytes its version was taken from, read once per process (c6768529), never the file opened again after the check (review of #1543).
- A load that crosses the two pods may run old and new files together once, as it could before; the next use revalidates.
- A query instead of a new file name leaves every relative URL as it is: `i18n.js` builds `i18n/<tag>.js` from its own address. Fixture mode (`file://`) keeps the plain names, and no build step is needed.
- The data block is not run, so the shell's CSP (`default-src 'self'`) stays as it is.

**Rejected alternatives:**
- File names with the digest (`app.<hash>.js`): every relative name a script builds, and fixture mode, would need a mapping, and the files on disk would have to be copied or renamed.
- `404` for a version this hub does not have: a page from the other pod would lose that script outright instead of running the file this pod has.
- Session affinity during a deploy, to keep a browser on one pod: an ingress setting for a once-per-deploy case that `no-cache` already covers.
- Taking the version from the request without comparing it with the body: a stale or foreign version would be cached for good with the wrong file.

**Updated 2026-12-21 (tsk-581bcbm72g95):** the shell's "fresh reading" is now a look at the change time and size of `index.html` and of every file under `/assets/` on each answer; the document is composed again only when one of them moved, see fa790965-f01d-49ae-9d2a-4936b3f8dccb below. A page loaded just after a deploy still names the new dashboard.

## The composed shell is kept while the change time and size of every dashboard file stay the same

**Id:** fa790965-f01d-49ae-9d2a-4936b3f8dccb
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-581bcbm72g95, item 1 (from the clean-up audit tsk-hgnbapyw7hnh), which proposed a key of `index.html`'s change time and size plus a signature of the asset directories, or once per process; which of them, and the signature's shape, is the implementer's, 2026-12-21; `hub/tests/test_shell_cache.py`
**Revisit when:** the stats' `loop_late` or thread numbers show the shell's file look-ups as a cost (about 170 `stat` calls an answer, in a worker thread), the dashboard gets a build step that names its files itself, or the dashboard directory is served from a file system whose change times are coarser than a deploy
**See:** serving.md#the-shell-names-the-dashboards-files-by-version-and-that-request-is-cached-for-good — d427747e-e7f1-4226-a624-5284f8d61103 — as of 2026-12-21

Every shell answer used to read `index.html`, rewrite it (`shell_document`, `versioned`),
serialise the versions block and digest the dashboard's version again, on the event loop in
`ShellRoute.handle`, and a stored public page built the same document a second time.
`shell.composed_shell` now keeps the finished document per dashboard directory and public URL.
Each answer still walks the asset directories and takes one `stat` per file and one of
`index.html` (`shell._signature`: path, change time in nanoseconds, size), in a worker thread;
it composes again only when that signature differs from the kept one. The shell's answer, the
`/` route and a stored page's shell share the kept document. A kept answer refreshes the kept
`Maity-Web-Version` (`_WEB_VERSIONS`) as composing did.

**Reason:** d427747e holds that the shell is versioned from a fresh reading, so that a page
loaded just after the files changed names the new dashboard and shows no refresh band
(`test_web_version`, "a shell served just after a change names the new version"). Change time
and size per file are exactly what `asset_form` already keeps a file's bytes and version by,
so an equal signature means every `?v=` and the dashboard's version would come out the same:
the kept document is the document a fresh composition would give. The signature is taken
before the files are read, so a kept document is never older than its signature. What is
saved is the read, the regular expressions, the JSON and the digest; what is left is the
`stat` calls, which no longer run on the event loop. The one case that differs from before:
`index.html` rewritten with the same size inside one tick of the file system's clock is not
seen, as was already true of every file under `/assets/`.

**Rejected alternatives:**
- **Composing once per process** (the card's second option): the cheapest, and right for an
  image whose files never change, but a file changed under a running hub (a checkout, a
  mounted directory) would keep the old shell until a restart, against d427747e.
- **A signature of the directories' own change times:** a handful of `stat` calls instead of
  one per file, but a file rewritten in place does not move its directory's time, so an edit
  would go unseen while the API's `Maity-Web-Version` moved on, and the page would show the
  refresh band on every load.
- **A time to live, as for `Maity-Web-Version`:** a shell served inside the window after a
  deploy names the old dashboard, the case d427747e rules out.
- **Only moving the composition to a worker thread** (the card's minimum): the loop is free,
  but every answer still pays the read, the rewrite and the digest.

## A signed-in credential's reads have a limit per minute, and a project may cap open claims per member; both settings

**Id:** aaf47866-499a-46f5-be4c-51319a781dd9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's decision on req-t92kvhzpdrpx (option a), 2026-11-14, passed on by the lead (seq 132677): "Both become a setting with a generous default", a read limit per credential after sign-in as an instance/project setting, default around 600 reads per minute, and a cap on open claims per caller as a project setting, default none; the contract first, replacing the 2026-11-04 line "no general request budget in the hub"; card tsk-ybc2ma72dzvq, items 6 and 7; docs/api.md §1.7, §6.1, §6.5, §16.5. The instance-level build (slice 6a): the plan the team lead approved with three conditions (seq 160482), the default of 1000 from the lead's final decision (seq 160489) on the operations team's measurement after the deploy; the per-request counting of the long-poll and the order in `_cookie` are tested in hub/tests/test_read_limits.py
**Revisit when:** the hub runs several replicas and a per-process count lets a credential through too often, a deployment's agents meet the limit in normal work, the refusal log lines give a per-credential peak to lower the default against, or plans set limits per account
**See:** serving.md#an-emergency-limit-on-single-routes-comes-from-the-environment-and-counts-in-each-process-the-public-read-limits-stay-configurable — f3198c35-b163-4fce-b3ad-683d8b825555 — as of 2026-11-14

The 2026-11-04 decision left the hub without a general request budget:
the ingress limits per client address, and the hub only single routes.
That changes for signed-in callers. `max_reads_per_minute` (instance
setting, §16.5, default 1000, see below) limits the `GET` and `HEAD` calls of the API
per credential; a project may set a lower value for its agents'
credentials (`policy.max_reads_per_minute`, §6.1), never a higher one.
Past it a read is `rate_limited` with `Retry-After`, checked once the
credential is known and before the side effects of §2.4. The count is per
process, as `MAITY_ROUTE_LIMITS`'s. `policy.max_open_claims` (§6.1,
default `null`, no cap) caps the claims one member holds in a project,
refused as `claim_limit` (409, `details.limit`, `details.count`), counted
with the claim in one atomic step.

**Reason:** the ingress counts per address, and every agent on one machine
shares that address, so its limit has to be high and does nothing against
one credential that reads without pause; that credential's reads cost the
hub database work every time. A limit per credential names the caller the
ingress cannot see. The defaults are generous so that normal work never
meets them; a project tightens rather than loosens, because the instance's
value protects the server all projects share. The claim cap is a project's
policy, like `max_placements`, and is off by default because nothing has
needed it so far. Counting per process keeps the limit from adding a write
to every read, the cost the emergency route limits avoid for the same
reason.

**Rejected alternatives:**
- **Only the ingress's limit per address:** see above; a credential is
  invisible to it.
- **Counting reads in the shared counts:** a database write per read, on
  exactly the load the limit sheds.
- **A project value above the instance's:** the project's admin would lift
  the operator's protection of the whole server.
- **A fixed limit in code:** the owner chose a setting with a generous
  default.

**How the instance's part is built** (slice 6a; the project's own value,
`policy.max_reads_per_minute`, needs a migration and follows):

- **The default, 1000.** The operations team measured, after the deploy,
  only the sum of all clients' reads per minute: median 180, at most 279,
  about 60 of it a health probe, the events long-poll at most 54. That sum
  is the one bound measurable now, and it caps what any one credential
  read. The lead's rule is at least three times the peak; 600 is about
  2.2 times 279, 1000 about 3.6 times. A lower value is planned with the
  owner once the refusal log lines (below) show what credentials meet.
  The number lives in one constant, `limits.READS_PER_MINUTE_DEFAULT`.
- **Where the check runs.** `auth/caller.py` `_count_read`, once per
  authentication path: in `_agent` after the signing and isolation
  refusals and before the last use, presence, the session and the leases;
  in `_runner` before its last use and presence; in `_cookie` after the
  session is known live (and after the CSRF check) and before presence.
  A refused read so writes nothing that stays: a signed call's nonce,
  spent before the count, is rolled back with the refusal; no other write
  is even sent. A bridge authenticates with its own credential before
  `bridges.carry` makes it the served agent, so its reads count as its own.
- **What is a read is decided on the routed path.** `read_limits.counts`
  takes `RequestFacts.path`, the decoded `scope["path"]` the router
  matches, not the raw path: the server decodes every escape before
  routing, so only the decoded path says which route a call reaches, and
  §1.7 defines a read by the route. Counting every authenticated `GET` and
  `HEAD` instead was not chosen: §1.7 limits reads of the API, and the
  decoded path keeps that boundary. The isolation gate stays on the raw
  path, compared byte for byte: there another spelling only refuses.
- **`_cookie` checks the session before presence.** Before, the presence
  updates came first and a dead session matched no row; now the session
  and its human are read first, and an ended, expired or deleted
  account's session sends no update. The presence update is sent only when
  that read says it is due (once a minute), which also drops the update
  that matched nothing on every other call. Within `SEEN_EVERY` of the last
  presence the call sends no update and takes no lock: the session read it
  starts with says the session is alive, and the second-factor gate and
  the pending check decide on that read. When presence is due, the call
  updates the session, which locks its row, and reads the session again
  under that lock, so the gate and the pending check decide on the session
  as it stands under READ COMMITTED (#1540 review; `test_auth_statements`
  makes presence due before it checks this); that second read costs one
  statement once a minute per session. It is made when the update matches
  no row too: then either another call of the session wrote its presence
  first, and the read finds the session alive, or the session ended or its
  account was deleted since the first read, and the read refuses it before
  any lease is renewed.
- **The count: in the process, two fixed windows.** One minute; the
  estimate is the current minute's count plus the previous one's weighted
  by what the sliding window still covers, the estimate the shared limits
  use (`ratelimit.estimate_wait`, factored out of `Limiter._wait` for it).
  Two numbers per credential instead of a timestamp per read, so 1000 a
  minute cost no more memory than 60. Keys live in an ordered dict, least
  recently read first; each call forgets at most eight that no longer
  reach the estimate, because authentication runs on the event loop
  (`NonceWindow` does the same). `RequestFacts.reads_paid`, one per
  request, holds the credentials its read was counted for, so a
  transaction run again (`retrying_async`) does not count its request
  twice, also when other reads of the same credential run meanwhile.
  A float's last digit may round
  `Retry-After` up a second, never down.
- **The instance's value is kept 30 seconds per process.** No statement
  per read: a read finds the value in memory, read again from the settings
  at most every 30 seconds. The environment's value needs no read at all.
  `PATCH /admin/settings/limits` drops it after its transaction commits,
  so the process that takes the change applies it at once, others within
  30 seconds.
- **The long-poll counts once per call.** Authentication runs once when
  the request arrives; the passes of a held wait look at liveness
  (`gone`) and never authenticate again. `maity wait` asks once per
  answer, so a quiet loop makes about one read a minute and a busy one at
  most one per answer, and it keeps a 429's `Retry-After`. `GET
  /bootstrap` authenticates once for its parts, so it counts once, and its
  refusal answers the whole request so that the header is kept.
- **One log line per refusal, with a tag, not an id.** INFO on
  `maity_hub.read_limits`: method, route pattern, a tag, the limit and the
  wait; nothing for allowed reads, which would add a line to every read.
  The tag is the first 12 hex digits of an HMAC-SHA256 of the counted key,
  under a key derived from `MAITY_SECRET_KEY` (stable across processes and
  restarts) or else a random key of the process. Someone who reads the log
  can tell refusals of one credential apart from another's, which is what
  lowering the default needs, but cannot get the credential id, the
  member or the session back from it, and a plain hash of an id could be
  matched against known ids. The ordinary request log carries no tag; that
  is the owner's privacy decision.

**Rejected alternatives (6a):**
- **`ratelimit.Limiter(local=True)`:** a deque with a timestamp per read
  per credential, up to 1000 entries each, and a pass over all keys when
  it prunes.
- **Reading the setting on every read:** a statement per read, the cost
  the limit exists to shed.
- **Counting each pass of a long-poll:** a quiet `maity wait` would count
  every few seconds for doing nothing.
- **Counting in `deps` after authentication:** the presence, last use and
  leases would already be written for a refused read.
- **Keeping presence first in `_cookie`:** the count would come after the
  writes, and a dead session would still send its update.
- **Counting a session's reads by the cookie, or logging the id:** the
  key is the session's hash, and the log names neither.

**Updated 2026-11-21 (tsk-w8wnar6nqqsp):** an agent's read is no longer counted in `_agent`.
An instance may be attached to several projects (§6.17), and whether a call is isolated, which
refuses it without a count, depends on the route's project, known only after authentication.
`auth.caller.count_agent_read` counts it in the same transaction, in `deps._resolve`'s
`confine`: on a project route, before the `not_found` of a project the instance is not
attached to (so probing other projects stays limited, as before), and in `settle_in_project`
after the isolation refusal; outside a project, in `settle_project_less` after the refusal of
an instance isolated everywhere. Either way the count still comes before the last use,
presence, the session and the leases, which moved to those helpers with it, so the rejected
"counting in `deps` after authentication" stays rejected for its reason: a refused read still
writes nothing that stays. The runner's and the cookie's counts are where the bullet above
puts them; a bridge's read still counts against its own credential, before `bridges.carry`.

## MAITY_WEB_DIR set and empty serves no dashboard; unset keeps the default

**Id:** de1172f1-2737-467d-a313-b7149af33879
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-ss7h63d902dh (review A2634 F3); the lead's and the review lead's OK on the plan, 2026-11-25
**See:** serving.md#the-dashboard-is-optional-for-the-hub-unless-it-was-configured-explicitly — 1d9642af-0ef2-48b3-98a7-63925936e150 — as of 2026-11-25
**Revisit when:** another setting needs "set and empty" to mean something other than unset, or the chart gains a second way to turn the dashboard off

`MAITY_WEB_DIR` has three states. Set and empty: no dashboard, the API alone. Set to a path:
that path, which must be a directory or the hub does not start. Unset: the checkout's `web/`,
else the dashboard the package carries, and a missing one means the API alone. Before, an
empty value counted as unset and fell back to the packaged dashboard, so the chart's
`config.dashboard: false`, which renders `MAITY_WEB_DIR` empty, still served the dashboard.
`config.EMPTY_IS_SET` names the setting. The admin's settings overview keeps it when empty and
shows it as set by the environment, with no value. A test binds that list to what the parser
loads.

**Reason:** the chart and two hub tests (`test_two_processes`, `test_workers`) already set the
value empty to mean "API only"; the hub was the part that read it otherwise. An API-only hub
is a legitimate setup (1d9642af).

**Rejected alternatives:**
- Fixing it in the chart alone: a path that does not exist stops the hub at start, and an
  empty directory as a stand-in would serve a broken shell.
- A new `MAITY_DASHBOARD` switch: one more setting in the contract's list, the overview and the
  docs, for what one value of the existing setting already says.
- Leaving the hub and documenting "no effect": the chart would offer a switch that does nothing.
