# Stack

## No framework and no build step: static HTML, vanilla JavaScript as classic scripts, CSS

**Id:** bbf733b2-9b82-4c60-9857-4ee23849683b
**Type:** decision
**Type:** constraint
**Status:** active
**Evidence:** inferred
**Source:** the coordinator's task brief, 2026-10-21; the dashboard's first implementation, 2026-10-21; re-checked in the review of the first vendored library, 2026-11-03
**See:** stack.md#the-keep-the-why-views-are-vendored-from-the-pinned-pypi-wheel-by-their-manifest-and-hashes-not-taken-as-a-package-dependency — f3b6fe34-f86e-490c-afe6-f03ee3263ab3 — as of 2026-11-03
**Revisit when:** a view needs client-side state that hand-written DOM code cannot keep correct, or a dependency to be vendored needs a build step or is not classic scripts

The dashboard is a directory of static files the hub serves at `/`:
one `index.html`, plain JavaScript files, one stylesheet. No framework,
no bundler, no Node toolchain, no package manager; anything external
would be vendored into `web/` as a file. The scripts are classic
`<script defer>` files sharing one `window.Maity` namespace, not ES
modules, and the page opens from the file system as well as from the
hub. `make check` runs on Python's standard library alone.

**Reason:** no framework, no build step and no Node toolchain are set by
the brief; why is not recorded there. The inferred reason: the hub is a
Python service that must start with nothing else installed (root
`context/architecture.md`), and a dashboard that needs `npm install` and a
build before the hub can serve it would add a second toolchain to every
install path and to CI. Classic scripts instead of ES modules follow from
the file-system requirement, which is confirmed: browsers refuse module
scripts loaded from `file://` (opaque origin), so modules would force a
local web server for development.

**Rejected alternative:** a component framework (React, Vue, Svelte) with
a build step — excluded by the brief. ES modules without a bundler —
rejected for the `file://` reason above; the cost accepted is a load
order in `index.html` and one global namespace instead of imports.

## The behaviour smoke test runs on a bare node binary in CI; make check stays on Python alone

**Id:** ad2319c8-9158-483e-b180-ee88691c6b87
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the coordinator's review of the dashboard pull request, 2026-10-21
**Revisit when:** CI can run a real browser without adding a package manager to the repository, or the shim starts to need browser behaviour it does not have
**See:** stack.md#no-framework-and-no-build-step-static-html-vanilla-javascript-as-classic-scripts-css — bbf733b2-9b82-4c60-9857-4ee23849683b — as of 2026-10-21
**See:** stack.md#a-real-browser-end-to-end-test-runs-in-ci-with-playwright-for-python-next-to-the-smoke-test — fb1daf22-fe54-4073-b89e-9e099a5a389e — as of 2026-10-22

`tools/smoke.js` runs the page's scripts against a minimal DOM shim in
Node and walks every view, in fixture mode and against a fake hub
(`make smoke`). It uses Node's built-in modules only: no `package.json`,
no `npm install`, no dependency. CI runs it in the `web` job next to
`make check`, which stays on the Python standard library. Neither is a
browser test; what a change looks like in a browser is stated in its
pull request.

**Reason:** the structure checks cannot see behaviour (the inbox moving
to the next entry, a reply id turning into a class, fixture mode being
reachable), and the dashboard's scripts are JavaScript, so a JavaScript
runtime is the cheapest way to execute them. A node binary is on every
CI runner and on most developer machines; the toolchain the stack
decision excludes is the package ecosystem, not the runtime.

**Rejected alternative:** a headless browser (Playwright, Puppeteer) — it
brings a package manager and a browser download into the repository and
CI. Emulating the DOM in Python — no standard-library DOM, and a second
copy of the page's behaviour to keep in step. Keeping the test outside
the repository — nobody else could run it, and CI would not.

## The smoke test runs in CI's locale and time zone, whatever the machine's

**Id:** 386c533d-9cfe-4ce9-a2aa-3fa8ce61bc2c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-c3qrypstpk5h, a matrix of local runs on main ed9e23ff, 2026-11-03
**Revisit when:** a case needs the machine's own locale or time zone, or CI's environment changes
**See:** stack.md#the-behaviour-smoke-test-runs-on-a-bare-node-binary-in-ci-make-check-stays-on-python-alone — ad2319c8-9158-483e-b180-ee88691c6b87 — as of 2026-11-03

`tools/smoke.js` starts itself once more with `LANG` and `LC_ALL` set to
`en_US.UTF-8`, `LANGUAGE` to `en_US` and `TZ` to `UTC` when it was started
in any other environment, so a local run formats as CI does. A case about
another locale sets `M.i18n.locale` itself, as before.

**Reason:** Intl takes its default locale and time zone from the
environment when node starts, and the page formats with them wherever a
reader has chosen none. On a machine with `LANG=de_AT.UTF-8` the swarm
step read `2,4` for CI's `2.4`, and the campaign table `12 345`, so main
was red locally and green in CI, which misled every reviewer. The clock
was not the cause: with the time faked to just before midnight in UTC,
Vienna, Los Angeles and Kiritimati, every run was green.

**Rejected alternative:** fixing each expectation to the machine's locale
(as #1225 does for one line) — it holds only for the lines someone has
already seen fail, and every new number or date check has to remember it.
Setting the environment in the Makefile — `node tools/smoke.js .` run by
hand, as reviewers do, would still use the machine's. Setting
`M.i18n.locale = "en"` in each affected case, as the other thousands checks
do — the same gap: only the lines already seen failing. Pinning
`M.i18n.locale` in the shim — it would not cover `toLocaleDateString`
with an undefined locale, nor the time zone the page reads from Intl.

## A real-browser end-to-end test runs in CI with Playwright for Python, next to the smoke test

**Id:** fb1daf22-fe54-4073-b89e-9e099a5a389e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's request for real-browser end-to-end tests before the maintainer's first browser test, 2026-10-22; the VM's missing Chromium libraries (`ldd`), 2026-10-22
**Revisit when:** the dashboard gets a Node toolchain for another reason, or the CI job outgrows its time budget
**See:** stack.md#the-behaviour-smoke-test-runs-on-a-bare-node-binary-in-ci-make-check-stays-on-python-alone — ad2319c8-9158-483e-b180-ee88691c6b87 — as of 2026-10-22

`tools/e2e.py` starts a real hub on a free loopback port with a
throwaway SQLite file, serving this checkout's `web/`, and drives the
dashboard in headless Chromium through Playwright for Python, while the
agent side is the `maity` CLI in scratch clones: sign-in, create a
project, the join line, an agent joining, claiming a card, asking,
the answer in the inbox waking the agent's `maity wait`, a second
project, the switcher and the cross-project view. It takes a screenshot
of every step and fails on any console error, page error or failed API
call. CI runs it in its own job, `web-e2e`, and uploads the screenshots
also when a step fails. The smoke test stays: it is the fast check of
every view and branch the browser test does not walk.

**Reason:** the smoke test's DOM shim has no layout, focus, real timers,
CSP or browser `fetch`, and the shim's gaps had already hidden bugs. The
earlier entry rejected a headless browser because it brings a package
manager into the repository; Playwright for Python does not: it is one
more `pip install` next to the hub and the CLI, which the test needs
anyway, so `web/` still has no `package.json`, no `node_modules` and no
build step, and the browser download happens on the runner only. Python
also drives the hub's and CLI's processes directly. It runs in CI and
not only as a documented script because the shared VM's Chromium lacks
system libraries (`libnss3`, `libnspr4`, `libasound2`) and they cannot
be installed without root there, while the CI runner has them (the job
checks with `ldd` and installs a fixed minimal list only when one is
missing, since 2026-10-22; `--with-deps` before took 52 s to 5 min).

**Rejected alternative:** Playwright for Node — a `package.json` and a
lockfile in `web/`, the Node toolchain the stack excludes. Selenium —
a separate driver to match to the browser, and no waiting on the page's
state built in, which the feed's 5-second interval needs. Only a
documented local script — on this VM it could not run, so nobody would
have seen the dashboard in a browser before the maintainer.

## The browser test removes the caller's MAITY_* settings from its own environment

**Id:** 798f7da4-9902-4fbe-8c24-d96762ec0224
**Type:** incident
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-qxrsgcxc3n5g, 2026-11-01

`web/tools/e2e.py` deletes every `MAITY_*` variable from `os.environ` at
start, and every `subprocess` call in it still names its environment,
which `web/tools/test_e2e_harness.py` checks.

**Reason:** on 2026-11-01 a run started from an agent's shell inherited
`MAITY_STATE_DIR` through the one `subprocess.Popen` that named no
environment. Its CLI calls used the real credential and took over that
agent's `maity wait` (exit 6). A test run must not be able to act on the
real hub. Clearing the process's own environment also covers what the
harness does not start by name, such as Playwright's driver and browser.

**Rejected alternative:** only adding the missing `env=CLEAN_ENV`. It
fixes this call, and leaves Playwright's children inheriting the
settings.

## The browser test checks accessibility with axe-core from the npm tarball, pinned by its sha512 and read without npm

**Id:** fedb8f92-42ff-4918-9840-5bfcc6c7c6cb
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's request for an automated accessibility pass in the browser test, 2026-10-22
**Revisit when:** axe-core stops shipping `axe.min.js` in its npm package, or the dashboard gets a Node toolchain
**See:** stack.md#a-real-browser-end-to-end-test-runs-in-ci-with-playwright-for-python-next-to-the-smoke-test — fb1daf22-fe54-4073-b89e-9e099a5a389e — as of 2026-10-22

`tools/e2e.py` runs axe-core on each view as the scenario reaches it:
at 1280 and 390 px in the light scheme, and at 1280 px dark. A serious or
critical violation fails the run after the last step; every finding goes
to `a11y.json` and `a11y.txt` in the artifacts. The engine is the npm
package's tarball at a fixed version. The script fetches it from the
registry once, checks it against the registry's sha512 integrity on every
run, and reads `package/axe.min.js` from it in memory, without npm and
without extracting anything. It is evaluated into the page through the
DevTools protocol, so the hub's `default-src 'self'` CSP stays as served.

**Reason:** axe-core is the engine the usual accessibility tools build on,
and its npm package is its own release, signed and with provenance. The
sha512 pins exactly that file, the way a lock pins a Python dependency. No
`package.json`, no `node_modules` and no build step come into `web/`, which
the stack entries exclude.

**Rejected alternatives:**
- `axe-playwright-python` from PyPI: a third-party wrapper that bundles a
  copy of axe of its own choosing, so it adds a second party to trust for
  the same file.
- Vendoring `axe.min.js` into the repository: 650 KB of minified
  third-party code in every diff and review.
- Loading axe from a CDN in the page: the hub's CSP refuses it, and
  relaxing the CSP for the test would test a different page.
- `bypass_csp` in the browser context, to inject a script tag: the same
  objection, a page the hub does not serve.

## The QR code of a device-code URL is made by the dashboard's own encoder, checked against an independent one

**Id:** 0cbdffd3-1a72-4c65-af3a-cf3cbc2ddb0e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §2.6.7 ("made in the dashboard's own code, no third-party script", §1.1); the maintainer's wish for mobile sign-in by QR, 2026-10-23 (tsk-4nce5jy2axzp); the dashboard's implementation and its check against segno 1.6.6, 2026-10-25
**Revisit when:** the dashboard needs QR codes in another mode than bytes, or at another error correction level

`js/qr.js` encodes byte mode at error correction level M, every version
from 1 to 40 (up to 2331 bytes, so any public URL a hub may have fits),
with the eight masks scored by the four penalty rules of ISO/IEC
18004, and draws one SVG path of dark modules on a white ground in a
four-module quiet zone, dark on light in either theme. It was checked
module for module against segno, an independent encoder, for 117
symbols: five texts, versions picked and forced (7 and 10 carry version
information), each mask, and the mask chosen automatically. segno pads
an already byte-aligned stream with eight more zero bits, which the
standard does not ask for; with that one step set to the standard, every
symbol matched. A second run covered every version from 1 to 40, forced
with two masks each, and long texts up to the 2331-byte limit with the
mask chosen: 85 symbols, all equal. A smoke check keeps one symbol as a
fixed hash, so a change to the encoder shows. A URL no QR can hold leaves
the code and Cancel on the page without the QR.

**Reason:** the contract rules out a third-party script, and a sign-in
URL needs only a small part of QR: bytes and one error correction
level. All forty versions cost two tables, and a public host may have a
long name. The bit-exact comparison is what makes a
hand-written encoder trustworthy without a scanner in CI.

**Rejected alternative:** a QR library vendored into `web/`: third-party
code in the page the contract keeps it out of. A QR image made by the
hub: a server-side dependency and a second request for what the page can
draw. Only the code, no QR: the maintainer asked for sign-in on the phone
by scanning.

## The browser test moves the hub's clock as the page sees it whenever it moves the browser's

**Id:** 8c119e9f-9bc8-464f-8fae-54770977af9a
**Type:** incident
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-ekyd6skhtyp0 (the join-expiry step red on main a4f214a and on #560, green on other heads with no related change), 2026-10-30; web/js/api.js (every answer's `Maity-Server-Time` sets how far the browser is off the hub, `M.api.now()`); web/js/join.js (expiry judged by `M.api.now()` every 10 seconds); the step in web/tools/e2e.py
**Revisit when:** the hub gets a clock a test can move from outside, or the page stops judging expiry by the hub's clock

`join_expiry_step` moved only the browser's clock (`clock.fast_forward`)
past a join's 15 minutes. The page judges expiry by the hub's clock, and
every answer of the hub sets the browser's offset from it again: until
the next answer the page reckoned with the moved time and drew the join
as expired; after it, with the hub's real time, and the 10-second
re-judge drew the join as open again. Whether the check saw "expired"
depended on which came first. The step now routes the second tab's
calls to the hub and moves each answer's `Maity-Server-Time` by the same
16 minutes as the browser's clock, so both clocks the page reads agree
and nothing waits for real time. The route handler stays quiet only about a
tab ending while an answer was held; any other error is recorded as a
problem of the run where it happens, not seen later as a timeout. A tab
ends in two ways: closed, or its context taken down after the step with
a poll still held ("Request context disposed", red on #768). So the step
marks the end before it closes the context and removes the route
(`unroute_all`, ignoring errors), and the handler stays quiet from then on
whatever the error says. Rejected: matching one more message text, which
a Playwright release can word differently again.

**Reason:** the page is right to follow the hub's clock, so the test has
to move that clock too; a browser-only clock change contradicts every
next answer.

**Rejected alternative:** a join with the shortest TTL (60 seconds) and a
wait for it: a minute of real time per run, and still a race at the
edge. A clock the e2e hub takes from outside (an environment variable):
a way to set the hub's time in a running hub, for a test, which the hub
does not offer and should not need. Changing the page to keep its first
offset: the offset follows the hub on purpose, across a long session.

## The e2e waits for a kernel lock in `start_hub`

**Id:** 7d70baa3-950a-4895-bd61-65df6ee0f288
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the jour fixe of 2026-11-01; tsk-n2e2w72fd1vx

Runs on a shared machine overlapped, and agents gated them by hand with `pgrep`. `start_hub` now holds an `flock` on `/tmp/maity-e2e.lock` until the process ends, and waits for it without a limit, so a script that only borrows the hub queues too. The kernel drops the lock with the process, so a killed run blocks nobody.

**Rejected alternatives:** a PID file, which a crash leaves behind and which then needs checking; failing when the lock is taken, which hands the waiting back to whoever started the run; taking it in `main()`, which ad-hoc scripts never call.

**Known limits:** a script that starts a browser without `start_hub` does not wait. There is no timeout: a run that hangs, rather than dies, holds up every later one, and only the line each minute names its pid.

## A round with a mail catcher starts the catcher before it picks the hub's port

**Id:** 65a9e67e-f11f-4dac-8a90-65c613fb7608
**Type:** incident
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-vfdn98vwa0ym (web-e2e job 137502570723 on #2131: `http.client.BadStatusLine: 220 e2e catcher` in the mail factor round), found in review A2188, 2026-11-23; PR #2133 and its reviews A2195, A2196, A2197 and A2199

`free_port` binds port 0, reads the port and closes it; the hub binds it later. A `MailCatcher` that also bound port 0 in between could get that very port, and the hub's health check was answered by SMTP. The second hub, the mail factor and the password reset rounds now make the catcher first, which listens from its constructor on, and pick the hub's port with `free_port(avoid={catcher.port})`. A port with a listener is never handed out by bind(0), so the collision is impossible, not rarer. `test_e2e_harness.py` forces the old collision and holds every function of `e2e.py` that makes a catcher to that order: an AST check per function that names the round, sees a catcher the round makes by name, bound by assignment, annotation or `with`, and flags one bound to no name, charges a `free_port(` in a nested def, lambda or default argument of the round to the round, and checks that it still finds the three rounds.

**Rejected alternatives:** `start_hub` keeping its socket open and handing it to `maity-hub serve`: the hub takes `MAITY_BIND`, not a descriptor, so that is hub code; one allocator holding both ports: more code for the same guarantee.

**Known limits:** the hub's own pick-then-bind window against an unrelated process on the machine stays; it fails loudly (the hub exits, `start_hub` raises), it is not answered silently. The guard reads one function at a time: a pick or a catcher made through a module-level helper (a function that calls `free_port(` or returns a catcher it named) is not tied to the round that calls it, and the positive check catches that only for the three known rounds. A call graph over `e2e.py` was rejected as more code than three rounds need; the rule is to call `free_port(` and `MailCatcher(` in the round itself. A catcher made in a lambda or a class body inside the round, or through another name for `MailCatcher`, is not seen either; the positive check catches that only for the three known rounds.

## The browser test waits on the exact value each layout check reads, never on a sibling rule or a fixed time

**Id:** d5670c22-9262-46a1-8b89-1aa38d55be3d
**Type:** incident
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-5q7vxjm75t5v (#1958: `/owner at 390x844 light: the picture is 0 px` on #1938, a PR that did not touch the profile); the card tsk-z4ps7cg7ve25 (`/owner at 390x844 dark: the hero stacked is False` on #1983 at fb289e0c, line 5539 of e2e.py with #1958's picture wait already passed before it; `/owner/e2e-alpha for a visitor at 390x844 dark: the hero is not the dark zone` on #1942, its web/ byte-identical to main); the counter-check probe on #1992 (jobs 135203286573 and 135206781594: a frame stylesheet turned off for 3 s by a test-only hook; the old reads failed, and with the hero waits alone the agent page still read `1 project columns` at 1280); web/tools/e2e.py `settle`, `settle_columns`, `visitor_layout`, `profile_layout`
**See:** stack.md#a-real-browser-end-to-end-test-runs-in-ci-with-playwright-for-python-next-to-the-smoke-test — fb1daf22-fe54-4073-b89e-9e099a5a389e — as of 2026-11-19
**Revisit when:** the shell stops carrying the hub's stored page until the dashboard draws, or the frame's stylesheets stop being linked and switched by js/site-chrome.js

Each check in `visitor_layout` and `profile_layout` that reads a computed
value once (a size, `flexDirection`, a grid's `gridTemplateColumns`,
`overflowX`, a background, the list of enabled stylesheets, the page's
`scrollWidth`) first waits, through `settle`, for that same value on that
same element: the view of its kind that is not `inert`, looked up again on
each poll. The wait gives up after the timeout without failing, and the
unchanged assertion after it reads again and names what it found. Box
positions that follow from the page's order and widths that come from
css/app.css, which is never switched, are read without a wait.

**Reason:** a visitor's page is on screen before its rules are sure to
apply to the element read: the shell shows the hub's stored page until
the dashboard draws over it, the view being left stays until the next is
drawn, and the frame's stylesheets are taken over and switched by
js/site-chrome.js. A visible h1 proves no stylesheet. #1983 showed that
a wait on one rule proves nothing for a read after it either: the
picture's 96 px (`.av-128`) had been seen, and the stacked read right
after still found a row, although both rules stand in the same
`@media (max-width: 760px)` block of public-sections.css. The probe
showed the same for the grids: with the sheet off for a moment, the
picture, the colour and the stacked waits all passed (inferred: an
`<img>` keeps its 128 px from its `width` attribute), and the projects
grid read right after them found one column instead of three. So each
read gets its own wait on what it asserts, the grids included. The
probe shows that the old reads can fail when a sheet is late. Which lag
caused the original flakes on CI is inferred, not observed.

**Rejected alternatives:**
- A fixed sleep before the reads: slower on every run, and still a race on a slow runner.
- One wait (the picture's) taken as proof for every rule of its stylesheet: what #1983 failed on.
- `expect(...).to_have_css(...)` in place of the assertion: it waits too, but turns the check's own message into Playwright's, and for a size it checks the computed `width`, not the bounding box the assertion measures.


## The e2e steps register themselves beside their definitions, placed by an order key, not listed in scenario()

**Id:** 49a527a4-1e9b-42bb-a39d-9edc89eb54f4
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-pv5dbgabmr4m (five collisions in `scenario()` in one week, each a manual resolution and another review round); the lead's order of 2026-12-06 (a position written beside each step, no central list, a duplicate an error); implementation session, 2026-12-06; `web/tools/e2e_steps.py`, `web/tools/test_e2e_steps.py`
**See:** stack.md#a-real-browser-end-to-end-test-runs-in-ci-with-playwright-for-python-next-to-the-smoke-test — fb1daf22-fe54-4073-b89e-9e099a5a389e — as of 2026-12-06
**Revisit when:** two pull requests keep picking the same key, or a step needs to run under a condition or more than once

Each step of `web/tools/e2e.py` carries `@SCENARIO.step(<key>, <needs>)` or `@ROUNDS.step(<key>, <needs>)`
on the line above its `def`, and `scenario()` and `main()` run the registry: every step once, by key.
The keys started in steps of 100 in the order the old lists had (58 scenario steps, 28 rounds), so a new
step takes a free number between its neighbours and edits no other line. The needs are named in the
decorator and passed by position after `(run, page)` or `(run, browser)`; the scenario's first steps,
which were written inline in `scenario()`, became functions that set them on a context (`ctx`). A key two
steps share stops `e2e.py`'s import with both names. `make check` (which cannot import `e2e.py` without
Playwright) replays the decorators from the syntax tree into the same registry. It also fails on:
- needs that do not fit the parameters;
- a scenario step not on `page` or a round not on `browser`;
- keyword arguments to `step()`;
- a required keyword-only parameter;
- a registered step also called directly;
- a function shaped like a step that is neither registered nor called;
- a dispatch that is not exactly once where a normal run passes it.

The last rule: `SCENARIO.run`, `scenario()` and `ROUNDS.run` are each called once in the file. The first is
a statement of `scenario()`, and the other two are statements of `main()`, rounds after scenario. "Where a
normal run passes" means the function's statements in order, into `with` and `try` bodies, up to the first
`return` or `raise`; not into an `if`, a loop, an `except`, a `finally` or a nested def. Without that rule,
a duplicated dispatch would have doubled a suite and a dispatch in dead code would have skipped one, while
the check still said every step runs once (found in review). `Steps.run` refuses a `ctx` given to it, which
it would otherwise have dropped for its own. Which rejection reasons below were weighed when the card
was written is not recorded; they come from this implementation.

**Rejected alternatives:**
- A sorted `STEPS` table with one line per step: still one shared place; two additions next to each other
  meet in the same lines, and the table stands away from the step it orders.
- A decorator without a key, in definition order: the definitions are spread over a file of 10,000 lines
  in an order that is not the run order, and moving a function would change the run silently.
- An `after="<step>"` anchor: two pull requests anchored after the same step need a tie rule, and the
  merge would decide the order without an error; a renamed step breaks the anchors that name it.
- Passing the needs by parameter name: two steps call the first clone `clone`, so their code would change.
- Leaving the opening steps inline in `scenario()`: `warm_load_step` stands between them, so a step there
  would edit `scenario()` again.
- Ordering only `scenario()`: the card names it, but `main()`'s list of rounds collides the same way, and
  the same registry costs a second instance.

**Known limits:** two pull requests that pick the same key merge without a text conflict; the second to
merge fails `make check` on its own branch only once it has `main`'s side, otherwise on `main`. A
registration in another form than `@<REGISTRY>.step(<literal key>, ...)` is not seen by the check. The
dispatch rule takes a `with` body as run and does not check that `main()` itself is called (the
`__main__` guard), and a dispatch under a condition that is always true is refused like any `if`. The
target check knows only the two registries by name (`scenario` on `page`, `rounds` on `browser`). The
step functions' annotations are not read.

## The e2e suite counts lines and reads text heights through one helper, and a measurement in a PR text names its method and viewport

**Id:** c0cfe2fc-22df-4e3d-b720-9996bf84483e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-5p9ymqq3137g (a pull request once reported a wrong line count because its author measured with a different method than its reviewers); implementation session, 2026-12-06; the review of #2447 (the grouping by vertical overlap merged tight lines); `web/tools/e2e_measure.py`, `measure_lines_round` in `web/tools/e2e.py`, `measure_cases` in `web/tools/test_e2e_harness.py`
**See:** stack.md#a-real-browser-end-to-end-test-runs-in-ci-with-playwright-for-python-next-to-the-smoke-test — fb1daf22-fe54-4073-b89e-9e099a5a389e — as of 2026-12-06
**Revisit when:** a check needs the lines of something that is not DOM text (a textarea, a line of images), or the suite's checks of rows of boxes (`one_line`, `TABS_MEASURE`) are to count lines too

A line count ("stays on one line", "at most two lines") or a text's height in `web/tools/e2e.py` is
taken by `web/tools/e2e_measure.py`: `lines` from the client rects of a Range over each text node in
the element (`Range.getClientRects`), empty rects dropped, read in flow order, each held against the
one before it: a rect that starts left of where that one ended and lower (the line wrapped back), or
lies wholly below it, begins a new line. A nested inline element or a smaller font further along the
line counts once, a wrapped inline element counts each of its lines. Vertical overlap joins nothing:
the first version took rects whose middles lay in each other's extent as one line, and the review of
#2447 showed that this merges the lines of text whose line-height is under its font size, whose rects
overlap. Text-node identity alone is not the rule either, as one text node may give more than one rect
on a line where its text runs in different fonts (inferred, not observed); `height` is the element's `getBoundingClientRect().height` in
CSS px, the robust number since it needs no grouping. Each measurement carries its method and the
viewport (`innerWidth`, `innerHeight` in CSS px, `devicePixelRatio`). The page function is one string;
`with_measure` binds it into a check's own page function, so no caller writes its own count.
`measure_lines_round` runs first of the rounds and holds it to one line, two lines, a padded line, a
wrapped inline element whose first line mixes two font sizes, and 16 px text at a 6 px line-height
wrapped into three lines, in one text node and across nodes. On those rects the round also runs the
first grouping and requires it to count fewer than three lines, so every CI run shows the fixture
catches that bug; at 12 px apart both groupings counted three, which the closing review of #2447 found
(a synthetic control in `test_e2e_harness.py` repeats both groupings on the expected geometry). A
failure states the whole measurement
(count, height, method, viewport width, height and devicePixelRatio); `make check` fails when `e2e.py` counts
lines with `lineHeight` or a Range's rects outside that round. A measurement stated in a pull request
text or a review request names its method and viewport (CSS px width and height, devicePixelRatio);
the rule stands in `CONTRIBUTING.md`, "Evidence for tests and reports".

**Reason:** a wrapping claim compared between author, reviewers and CI is only a claim if all three
count the same way; the suite had three ways (distinct rounded tops of a Range's rects, an inline
element's fragment count, height over line-height), and the last counted the handle hints. The
viewport decides where a line breaks, so a number without it cannot be checked again.

**Rejected alternatives:**
- Height divided by line-height: padding and borders, a `normal` line-height and mixed font sizes
  make the quotient wrong (a padded one-line paragraph reads as two).
- `getBoundingClientRect` alone: one box, no lines; it gives the height, which the helper returns.
- `scrollHeight`: the content's height, the same division with the same faults.
- Distinct rounded tops of a Range's rects (the old `ONE_LINE_JS`): two font sizes on one line start
  at different tops and count as two lines.
- Rects joined into a line by overlapping vertical middles (this helper's first version): tight lines
  overlap and were counted as one (review of #2447).

**Known limits:** only text counts (a line of images or an empty inline-block is no line, a textarea's
text is not DOM text); text wrapping inside an inline-block or a flex item counts its own lines; text
laid out but not seen (visibility hidden, clipped) counts; left-to-right text only, right-to-left and
bidi text out of scope; a wrapped line that starts with an image or inline-block, whose text then
starts right of where the line before ended while still overlapping it vertically (a line-height under
the font size), is not seen as a new line. The grouping has no test without a browser: no JavaScript
engine runs in `make check`, so the browser round is its only test. Checks that sibling boxes share one row
(`one_line` in `header_rows`, `TABS_MEASURE`, the header's buttons beside the logo) and size or fit
checks (the composer at 1× and 3×, overflow and target sizes) are left as they were: they claim
something about boxes, not about lines of text. The guard sees only those two spellings of an own count.

## The Keep the Why views are vendored from the pinned PyPI wheel, by their manifest and hashes, not taken as a package dependency

**Id:** f3b6fe34-f86e-490c-afe6-f03ee3263ab3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** tsk-5tcq1t2vhh56 (KTW M1), 2026-11-03; the wheel instead of a release asset confirmed by the project's lead on that card the same day
**See:** stack.md#no-framework-and-no-build-step-static-html-vanilla-javascript-as-classic-scripts-css — bbf733b2-9b82-4c60-9857-4ee23849683b — as of 2026-11-03
**Revisit when:** Keep the Why publishes the views as a release asset of their own, or the dashboard gets a build step

The Why view mounts Keep the Why's views (timeline, graph, family, search, thoughts, pages). Their files sit in `web/vendor/keep-the-why/` as committed copies: `tools/vendor_ktw.py --version X` takes the `keep-the-why-dashboard` wheel of that version from PyPI, refuses it when its sha256 is not the one PyPI names, and writes exactly the files the wheel's `ktw-views.json` lists, the manifest itself and the licence from the release's tag. `VENDOR.json` keeps the version and every sha256; `make check` fails on a file that differs, a file the manifest does not list, or a script that uses a markup- or code-evaluating call or writes a style attribute. `tools/vendor_csp.py` mounts the views in Chromium under the hub's `default-src 'self'` in CI. `tools/vendor_ktw.py --verify` fetches the locked release again and compares every file byte for byte with it, in CI's `web-vendor` job whenever `web/vendor/` changes, because the lock alone would pass a hand-edited file whose hash was updated with it. The hub serves the directory under `/assets/vendor/` like `js/` and `css/`, and its wheel carries it. The `ktw-vendor` workflow opens a pull request for a newer release; nothing updates without review.

**Reason:** the views are classic scripts on one global, like the dashboard's own, so a copy loads with no build step and from `file://` (bbf733b2). Committed files are what the hub serves and what review sees: a change to the code that runs in Maity's pages shows up as a diff in a Maity pull request, with the release it came from. The wheel is the published, hashed artefact of a Keep the Why release; the `dashboard-v*` tags carry no release assets.

**Rejected alternatives:** a dependency of the hub's package on `keep-the-why-dashboard`, served from its installed directory: it brings the dashboard's Python server along, ties the hub's lock file to it, and leaves the dashboard's page (fixture mode, `file://`) without the files. Loading the files from a CDN or Keep the Why's site at run time: a second origin in the policy, and code that changes without a Maity review. Raw files from the repository at a tag: no published hash to check against. A release asset made for Maity: not published today; a Keep the Why change and release first, for no gain over the wheel's hash.

## The shell's script and style files are held to a committed budget: their count exactly, their bytes under a ceiling about 10 % over their size, raised only in a commit of its own

**Id:** 8d987126-7a4e-45b8-a704-2eee75ea87c2
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-xdn21ph67js9 (item 15 of the list in `context/performance.md`, the lead's go of 2026-11-18: a check in the web part of CI on the number and total size of the files the shell loads, against a committed budget a pull request raises on purpose); implementation session, 2026-11-20 (what is counted, the room left); card tsk-3jsat62x2nwv, 2026-12-01 (the owner's OK in req-cx8fcvje1bfn: a ceiling with headroom, raised only on purpose in a commit of its own with a reason, and the measured size and the distance to the ceiling in every CI run); `git log -p web/tools/shell-budget.json` from c7336913 to d39f3a0b (how the 5 % room was used up); `web/tools/shell_budget.py`, `web/tools/shell-budget.json`
**Revisit when:** the dashboard gets a build step (item 11 of the performance list), or the shell starts loading a file from another origin, or the ceilings are raised more often than about once a month, or two pull requests again conflict on `shell-budget.json` without either raising a ceiling
**See:** https://github.com/oliver-zehentleitner/maity — f81ab39d-1f35-40e2-bf25-aea0fa6fb102 — as of 2026-11-20

`make check` runs `tools/shell_budget.py`: it reads `index.html`'s `<script src>` and
`<link rel="stylesheet">`, follows the stylesheets' `@import`, and counts the files, their
bytes as stored and their bytes gzipped (level 9). A file from another origin, or one the
shell names that is missing, fails, since it cannot be measured. Files a script loads later
by a name it builds (another language's catalog, the fixtures, the Keep the Why views) are not
counted.

`bytes` and `gzip_bytes` in `tools/shell-budget.json` are ceilings. The check fails only
above them. Every run prints, for each, the measured size, the ceiling and what is left, in
bytes and as a share of the ceiling, so growth shows in each CI log. The ceilings set on
2026-12-01 are about 10 % over the size measured then (3,229,779 and 929,285 gzipped), rounded
up to the next 100,000 bytes and 10,000 gzipped bytes: 3,600,000 and 1,030,000. An ordinary
web pull request does not touch the file. A pull request that goes over the ceiling fails
with its size, the ceiling and how to raise it: in a commit of its own whose message says why,
again to about 10 % over the size measured then. Pull requests are squash-merged, so the
reason also goes into the pull request's description, which becomes the commit on `main`.

`files` stays the count itself, 106: more files fail, and so do fewer (review of #2039). A
pull request that adds or drops a file in the shell sets it in its own diff.

**Reason:** the cold load's cost is mostly these files (100–106 of them, item 1 of the
performance list), and nothing stopped a pull request from adding to them unseen. The bytes
change in nearly every web pull request. The 2026-11-20 budgets had about 5 % of room. Each
pull request that grew past them raised them to its own measured size, so the room was gone
by #2144 (2026-11-24): the shell grew about 13 % from 2026-11-20 to 2026-12-01. From #2240
(2026-11-30) the file's note said "no reserve", and the budgets stayed equal to the measured
size. No ruling chose that; the note followed what the numbers had become. With budgets equal
to the size, every web pull request re-measured and changed the same two lines, so once one
merged every other open web pull request failed or conflicted, had to merge `main`, measure
again and wait about an hour of CI. That serialized three pull requests on launch night.

A ceiling with headroom lets ordinary growth through without a change to the file, and a
raise only on purpose, with its reason in its own commit, keeps the raise meaningful. About
10 % is about 370,000 bytes and 100,000 gzipped. Most web pull requests from 2026-11-24 to
2026-12-01 added under 12,000 bytes each; the largest were #2183 with a new file (about
47,000) and #2312 (about 24,000). So the headroom holds many ordinary pull requests, but a vendored library or a large
new view meets the ceiling and its review. The log line keeps the growth visible before the
ceiling is reached. At the launch's pace (about 13 % in the eleven days to 2026-12-01) the
headroom lasts under two weeks, and the ceiling is then raised on purpose; a slower pace
makes it last longer.

The file count stays exact because a new file is a deliberate act and rare (three changes
in eleven days: #2144 and #2183 added one each, #2276 dropped one). A ceiling on `files` would let a pull request
that drops a file pass without a change, but then a later one could add a file up to the old
count unseen, and the guard against unnoticed growth would be weaker. Two pull requests that
each add a file still conflict; that is rare and worth the look.

Gzipped bytes are near what a browser receives since the hub compresses its answers; the
bytes as stored are what the browser parses. The check is in `make check` because CI's web
job runs that, for every change under `web/`.

**Rejected alternatives:**
- Budgets equal to the measured size (the 2026-12-01 state): every web pull request
  re-measures and conflicts with every other.
- About 5 % of room raised to the new size by each pull request that needs more (the
  2026-11-20 rule): the room was used up in four days, and it ended as the state above.
- A ceiling only, no log line: the growth would show only when the ceiling is reached.
- A ceiling on `files` too: a pull request that drops a file would not touch the JSON, but a
  later one could add a file back unseen.
- A much larger margin, such as 25 %: a vendored library would pass unseen.
- Counting what a browser actually fetches, in the e2e run: closer to the truth, but it
  needs the slower Playwright job, and the count would move with the page the run opens; the
  shell's own list is what a pull request changes.
- Only the file count: a single large file, as a bundle or a vendored library, would pass.

## An export only the smoke test reads stays where it is, with a comment naming its case

**Id:** 5c71b242-60e3-4c20-bf53-8240c1b84621
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the web clean-up audit's finding #49, which proposed grouping the exports only tests use (card tsk-tpm9f3ct6nnz); the decision of the coordinating agent on that card, 2026-12-07
**See:** stack.md#the-behaviour-smoke-test-runs-on-a-bare-node-binary-in-ci-make-check-stays-on-python-alone — ad2319c8-9158-483e-b180-ee88691c6b87 — as of 2026-12-07
**Revisit when:** such exports become many, or a view starts to call one of them

`M.ids.forgeBase`, `M.attachments.sizeOf`, `M.presence.running` and
`M.projectNames.said` are read outside their own file only by
`tools/smoke.js`. Each stays in its module's export, and a comment at the
export names the smoke case that reads it. An export nothing reads at
all is removed instead (`M.event`, `M.handles.FORMAT`).

**Reason:** the comment tells a reader why a name no view uses is exported,
at the cost of one line, and no test changes.

**Rejected alternative:** a sub-object per module for them
(`M.ids.forTests`): about nine smoke lines would follow for four names,
and the smoke test cannot be run where this was written (no node), so a
missed line would show only in CI.
