# Images

## The forge's images are rows next to the uploads, refreshed by a worker that needs no token

**Id:** d97dc547-7576-42ea-a9a5-8aee4fcf57c0
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-10-22 (logo and banner slice, docs/api.md §11.2), with the hub owner's review notes
**See:** outbound.md#reads-whose-host-comes-from-data-connect-to-the-address-that-was-checked — a196b7db-8af0-4863-8852-031d4dbb35f8 — as of 2026-10-22
**Revisit when:** a second replica runs (each would refresh the same images), or images grow past what a row should hold

`project_image` holds one row per project, kind and source: the upload,
and the forge's image as the hub last read it. A forge row without bytes
records that the forge had none. The project view reads these rows and
nothing else. `GET …/logo` reads through to the forge only when no row
exists yet. A daemon thread (`images.Worker`, every ten minutes)
refreshes forge rows older than six hours. It runs whether or not the hub
holds a forge token, because a public repository's avatar can be read
without one. A refresh that fails keeps the stored image; an answer of
"none" drops it.

A read-through runs once per project and kind at a time; other requests
wait for it. After a failure, `GET` answers `probe_unavailable` for a
minute without reading. The worker backs off per project and kind after
failures, doubling from ten minutes up to six hours. A forge outage then
neither ties up the request threads nor spends the rate limit that the
probe shares on the same API host.

**Reason:**
- Building a project view must never wait on the network (latency, and
  a lever for anyone who can list projects), and neither should a `GET`
  of an image that is merely stale.
- Rows survive a restart, so the dashboard keeps its images rather than
  showing monograms until a cache refills.
- The probe's worker exists only with a token, and images need no
  token.

**Rejected alternatives:**
- An in-memory cache of forge images: lost on every restart, and every
  project would read its images again at once.
- Refreshing a stale image inside the `GET`: up to two reads of ten
  seconds each on a request that has an image to serve.
- A table of its own for the forge cache: the same columns twice, and
  the precedence (upload over forge) would need two queries.

## An answer is `no-store` unless its caching is on the middleware's list; uploads have a cap of their own

**Id:** 96d70040-21c8-4c0f-9d75-0b7a5802ef4c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-10-22 (docs/api.md §1.1, §1.7, §11.2)
**Revisit when:** `no-store` stops being the default, or an upload's cap has to apply after the route has seen the body

The middleware writes `Cache-Control: no-store` on every answer, except that it keeps a
route's own value when that value is on its list (`ROUTE_CACHE`: the images'
`private, max-age=21600` on the image and on its `304`, the avatars' and attachments'
`private, no-cache`, the dashboard's files' `no-cache` (serving.md c6768529), and a few more), or the request is a `GET` or `HEAD` on the public host (never
the join host) of a path a visitor may cache: `PUBLIC_PATHS` (`public, max-age=60`), a public
avatar, a member's picture under its current version (`private, max-age=31536000, immutable`,
which only `routes.avatars.get_avatar` sets), `robots.txt` and the sitemaps, the landing page's files, and a stored public page (§16.9),
each list with its own value. A route with a new value must add it there, or it is served `no-store`.
The body cap is 64 KiB except for image uploads (logo, banner and avatars: 1 MiB, a larger
body answers `invalid` with `fields.body: too_large`, as §11.2 says, rather than 413),
attachments (10 MiB, 413), and the landing, legal and auth-pages settings with their
previews (512 KiB, 413). The forge webhook checks its own 1 MiB (413) before it reads the body.

**Reason:** the contract makes the image the one exception to
`no-store`, and the 304 has no `Content-Type` to recognise it by. A rule
on "a route that chose its caching" covers both. The cap has to apply
before the route sees the body, so it lives where the 64 KiB cap does.

**Rejected alternatives:**
- Keeping `Cache-Control` for `image/*` answers only: misses the 304.
- Raising the global cap to 1 MiB: every other endpoint would buffer
  1 MiB from anyone who can reach it.

## An avatar is decoded in a process of its own that limits itself

**Id:** 28da8cdf-5d46-4306-a49a-9ef02bb2185d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation of avatars (`docs/api.md` §6.10, contract #136), 2026-10-22

The upload is handed on stdin to `avatar_decode.py`, run by its path under
`python -I` with an empty environment, so neither the hub's settings (the
database URL, the forge token) nor its `sys.path` reach it. The child
imports Pillow, then sets its own limits before it reads the image:
`RLIMIT_AS` to the operator's memory budget, `RLIMIT_CPU` to the time
budget, no file to write, 16 descriptors. It reads width and height from
the image's own header (PNG's IHDR, JPEG's SOF, WebP's VP8/VP8L/VP8X) and
refuses past 4096 before Pillow opens the bytes, because Pillow's size
check comes after `Image.open` and an APNG allocates its claimed canvas
inside it. It answers the PNG on stdout, or one of §6.10's reasons with
exit code 3 and a detail on stderr. The parent waits at most the time
budget and kills it past that; a timeout, a kill past a limit or a crash is
`undecodable` to the client, and logged with its exit code, signal and the
last line of stderr, so an operator can tell a crash from a plain refusal.
It keeps the hub's user, so this narrows what an exploited decoder holds;
it is not a sandbox. `MAITY_AVATAR_DECODES` slots admit the decodes;
with every slot taken, or the caller's share of them (c7e48df4), the call
is `rate_limited`. The decode
runs before the transaction, so no lock is held while it runs. The
answer is rebuilt with `Image.frombytes` before it is saved, because
Pillow's PNG writer copies an `icc_profile` from the source image's
`info`; and PNG text chunks over 64 KiB are refused by walking the chunk
headers first, because Pillow caps a `tEXt` chunk only in the sum.

**Reason:** the contract asks for a memory budget per decode, which only
a process can enforce, and a time budget that a killed process ends for
certain where a thread cannot. Starting Python per decode (about 0.2 s)
is affordable at 10 changes an hour per avatar. A 4096 × 4096 image
needed between 256 and 384 MiB of address space when measured, so the
default budget is 512.

**Rejected alternatives:**
- Running the child as `python -m maity_hub.avatar_decode` with the
  hub's environment: it would inherit the database URL and the forge
  token, and `-m` reads the package from wherever `sys.path` finds it.
- A `multiprocessing` forkserver, whose children are forked from one
  clean process. It is quicker per decode, but it re-imports the hub's
  `__main__` in its server. That depends on how the hub was started, and
  it failed outright when the main script came from stdin.
- `subprocess` with `preexec_fn` setting the limit. Python warns against
  it in a threaded server, which uvicorn's worker is.
- Decoding in a thread with Pillow's own limits only. There is no memory
  budget, and an overrunning decode cannot be stopped.

## The hub's process is not dumpable, drops its secret settings once read, and the decoder sets no_new_privs

**Id:** 4929313f-5800-437e-a95c-245d6562a745
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** security round 5, finding S184 (card tsk-edsfwhqd2rw4), 2026-12-02; the refused decoder (refuse rather than warn, the size fallback, the check at the start, the code's name): the maintainer's decision on the plan for PR #2350, 2026-12-02
**See:** images.md#an-avatar-is-decoded-in-a-process-of-its-own-that-limits-itself — 28da8cdf-5d46-4306-a49a-9ef02bb2185d — as of 2026-12-02
**Revisit when:** the decoder gets a user of its own, seccomp or landlock (the card's follow-up), image uploads are needed on hosts whose seccomp profile forbids `prctl`, the hub starts another child process, uvicorn's supervisor stops building its workers by the name `multiprocess.Process`, stops passing the worker object as the spawn target or starts it other than through `Process.start`

The decoder child runs as the hub's user, and the empty environment it
is given (28da8cdf) did not keep it from the hub: a process of the same
user reads `/proc/<hub>/environ`, the environment the hub started with,
the database URL and keys included, and `maps`, `fd`, `mem` as far as
ptrace rules let it. Three changes close that, in `process_guard`,
`cli`, `serving` and `avatar_decode`:

- Every serving process calls `prctl(PR_SET_DUMPABLE, 0)` (Linux) at its
  start: `cli._serve` for one process and for the supervisor of several
  workers, and each worker first thing in `cli._WorkerProcess.target`
  (or in `serving.app` for a worker uvicorn runs without the hub's
  supervisor; a worker of the hub's supervisor does not try twice, so a
  refusal is logged once per worker), since a spawned worker is a fresh `exec`, which
  sets the flag back to dumpable. Its `/proc/<pid>/`
  entries then belong to root; a same-user child is refused `environ`,
  `maps`, `mem` and `fd` (`test_process_guard`, against a stand-in hub
  and with a counter-test that the same child reads the secret without
  the flag). Only `serve` and `quickstart` set it; `migrate` and the
  other commands start no decoder.
- After `Settings.from_env`, a serving process removes from `os.environ`
  the settings the admin overview lists as secret
  (`settings_overview.ENTRIES`, one list). `os.environ.pop` does not
  change the kernel's copy behind `/proc/self/environ` (the test shows
  the process still finds its secret there), so the flag is what
  protects the starting environment; the removal keeps the secrets out
  of whatever the hub starts later without `env={}`. This includes the
  supervisor of several workers, before uvicorn's `Multiprocess` starts
  anything. It holds the secrets in memory only, and `cli._supervise`
  binds uvicorn's `multiprocess.Process` name to `_WorkerProcess` with
  them, for its run only (bound back afterwards, also when the run
  fails). So every worker uvicorn builds hands them on: the first ones,
  one started again after a crash, and those of SIGHUP and SIGTTIN.
  The secrets do not travel with the worker object `spawn` writes for
  the child (`_WorkerProcess.__getstate__` leaves them out; a test
  pickles it as `spawn` does and finds no marker): the child reads that
  object while it is still dumpable. Each worker has a channel of its
  own instead, a pipe only it inherits. The worker first tries to make
  itself not dumpable, then says it is ready on the channel; only then
  does the supervisor (a thread per worker start, `_hand`) write the
  secrets on it. A worker that does not say so in time gets nothing
  and is killed, and uvicorn starts another; a worker whose channel
  closes without the secrets exits with uvicorn's start failure rather
  than serve without them. The word only says the worker *tried*: where
  the kernel refuses the flag (the seccomp case below), the worker gets
  the secrets all the same and serves dumpable, with the warning, so the
  protection holds where the kernel allows it. Nothing passes through
  the child's environment or arguments. The worker hands them to
  `serving.worker_settings` (`serving.hand_over`), which builds
  `Settings.from_env` from its environment plus them and drops them
  once read, also when they do not make settings.
- The process inventory of a multi-worker hub: the supervisor (not
  dumpable, its starting environment holds the secrets), each worker
  (started without them; not dumpable from its target's first line on
  where the kernel allows it, and handed them only after that), and
  CPython's resource tracker. `spawn` starts the tracker on the first
  worker and again at the next worker start if it died. It is a fresh
  `exec` of `python -c "from multiprocessing.resource_tracker import
  main..."` with the supervisor's environment at that moment. It stays
  dumpable and lives as long as the supervisor does. It holds no secret
  only because the supervisor's environment holds none when it is
  started. `test_worker_secrets` runs a real supervisor with a marker
  made at run time. It kills the tracker and both first workers, so that
  the tracker and every worker are replacements. A same-user process
  with an empty environment then finds the marker in no readable
  environment of that supervisor's family, before or after. It reads
  only the test's own processes: the supervisor and what descends from
  it, found from the supervisor's list of children before any of them
  is opened, never the machine's other processes. Each worker, the
  replacements too, built its settings with the marker and serves. A
  counter-test that leaves the secrets in the supervisor's environment
  finds the marker in the first and in the relaunched tracker.
- The decoder child asks for `PR_SET_NO_NEW_PRIVS` itself, first of
  all, before it imports Pillow, sets its limits or reads a byte of the
  image. `prctl` refuses with -1 and `errno` rather than an exception.
  Refused, the child writes `no_new_privs not set (errno N: ...)` to
  stderr and exits with an exit code of its own (`NO_PRIVS`), its stdin
  unread: it processes no image. The hub answers that exit with `503
  decoder_unavailable` and logs an ERROR with the child's line, cut
  short and its control characters replaced; the exit code alone
  decides, so what an image makes a running decoder write is never
  taken for a refusal. An avatar upload so refused counts nothing
  against the per-avatar limit (only a 400 does), and an attachment's
  image gives its upload-rate charge back, as a call without a free
  slot does: nothing was decoded. A decode killed at its deadline is
  `undecodable` as ever and logs no refusal, since a refused child
  never gets as far as the image.
- The process remembers a refusal (`avatars._refused`, set for the
  process's life, as the kernel's answer stands). While it is set, a
  smaller size (`?s=32/64/128`, a member's address and the public one)
  that is not kept yet is served as the stored 256 px image: no child,
  no ERROR, nothing kept, with `Cache-Control: private, no-cache` and
  the stored image's `ETag`, so no cache keeps it as that size and the
  scaled size takes its place once a decoder runs again. A size read
  that meets the refusal before the process knew it logs the one ERROR
  and is served the same way.
- Each serving process asks once at its start whether the decoder may
  run (`avatars.check_decoder`, the child in a `check` mode that stops
  right after the question): `cli._serve` for one process, `serving.app`
  for each of several workers, since what it learns is per process. It
  runs in a daemon thread with its own timeout, so it never delays or
  stops the start; Linux only; the test app factory does not run it.
  A refusal is the ERROR in the log right after a deploy, before any
  upload, and sets the process's latch.

**Reason:** nothing needs the removed values after parsing. Every reader
of `os.environ` in `hub/src` was listed: `Settings.from_env` (at the
start of `maity-hub` and of each worker), and `cli._loadtest_refusal`
(the `loadtest` commands, `MAITY_PUBLIC_URL`, not a secret). The admin
overview reads `Settings.environment`, kept at parse time; alembic's
`env.py` takes the engine from its caller; the Helm probes and the
Compose health check are HTTP requests from other processes; no uvicorn
reload is used; the hub's child processes are the decoder, and with
several workers those workers and the resource tracker above; boto3
and libpq read `AWS_*` and `PG*`, which are not removed. A failed
`prctl` (a seccomp profile that forbids it) is logged and the hub serves
anyway: the flag narrows what a compromised child reaches, and a hub
that stopped for it would turn a hardening into an outage. A refused
`no_new_privs` in the decoder is the other way round, on the
maintainer's decision: the decoder is the hub's most exposed parser,
and running it without a hardening the operator believes is in place
is worse than one feature being off and loudly reported. The trade is
deliberate: the hub serves on dumpable with a warning, because
stopping it would be an outage of everything, while a refused decoder
turns off image uploads only. `503` rather than `400 invalid
undecodable`: the kernel's refusal is not the caller's image, a 400
would blame the image and count against the per-avatar limit, and no
existing 503 code (`maintenance`, `forge_unavailable`,
`probe_unavailable`, `ktw_unavailable`, `database_unavailable`,
`upload_expired`, `schema_outdated`) names this cause. No
`Retry-After`: only the operator's change helps. One ERROR per refused
upload, since each is a failure a user may ask the operator about, and
the decode slots, the per-avatar limit and the upload rate bound them.
Size reads are the exception: anonymous on a public picture and
without a limit, so the latch keeps them at one ERROR per process, and
the stored image (already re-encoded, nothing new decoded) is a better
answer than broken pictures across the dashboard and the public
pages. Off Linux
`sys.platform` is checked first and `ctypes` is not loaded (tested by
setting it to `darwin` and `win32`). `ctypes` and the C library's
`prctl` rather than a dependency: two calls, no new package.

**Consequences:** no core dump of the hub, and `gdb`, `py-spy` and the
like attached as the hub's user are refused; an operator attaches as
root or with `CAP_SYS_PTRACE` (hub/README.md; in Kubernetes an
ephemeral debug container running as root). There is deliberately no
setting to keep the hub dumpable: a switch an operator turns on to
debug would also reopen the hub to the decoder it guards against, and
root already gets in. A non-dumpable process
cannot open its own `/proc/self/environ` either; nothing in the hub
reads it. Tests that run `main(["serve"])` in the test process leave
that process not dumpable, which no other test depends on. In a
bubblewrap sandbox every process already has `no_new_privs`, so the
end-to-end decoder test skips there and a unit test holds the call.

**Rejected alternatives:**
- `preexec_fn` to set `no_new_privs` in the child: not safe in a
  threaded server (as for the limits in 28da8cdf).
- Keeping the secrets in the supervisor's environment, so that a worker
  started again finds them (this change's first version). `spawn`'s
  resource tracker inherits that environment and stays dumpable for the
  supervisor's lifetime: a same-user process reads every secret in it
  (found in review, reproduced by `test_worker_secrets`'s counter-test).
  Each worker was also dumpable with the secrets in its starting
  environment until its app was built.
- Prestarting the resource tracker while the environment holds no
  secrets, and putting them back into `os.environ` only around each
  worker's start. That would close the tracker's first start and a
  relaunch, but every worker would still start with the secrets in its
  kernel-held environment, dumpable until its first line runs. It would
  also depend on when the standard library decides to (re)start its
  helper. A pipe keeps the secrets out of every child's starting
  environment, whatever `spawn` starts.
- Handing the secrets inside the worker object `spawn` pickles for the
  child (this change's second version): the child reads it before its
  first line of code runs, while it is still dumpable, so the secrets
  sat in a dumpable worker for that moment (found in review). The
  channel of its own costs one pipe and one short-lived thread per
  worker start.
- Waiting for the worker's word inside `start`, in uvicorn's supervisor
  loop: workers would start one after another, each through its
  imports, and a hung worker would hold up the loop's health checks.
- A file for the secrets: it would have to be written, protected and
  removed, and it outlives a crash.
- Warning and decoding on when `no_new_privs` is refused (this change's
  earlier, provisional versions: a WARNING on every decode, a timed-out
  one included): superseded on the maintainer's decision. It ran the
  most exposed parser without a hardening the operator believes is in
  place, and a WARNING beside successful uploads is easy to miss.
- `400 invalid undecodable` for a refused decoder: blames the user's
  image and counts against the per-avatar limit (see the reason).
- `503` for a size read under a refusal: every smaller picture in the
  dashboard and on the public pages would break, though the stored
  image needs no new decode; and an ERROR and a child per read of a
  public picture would be unbounded.
- A check at the start that blocks the start or stops the hub on a
  refusal: the same outage as stopping on a failed `prctl`; the check
  only tells the operator sooner.
- One check by the supervisor of several workers: the latch it sets
  would not reach the workers, which are spawned processes; each worker
  checks for itself, so a hub of N workers logs the ERROR N times at
  its start.
- Only removing the secrets, without the flag: `/proc/<pid>/environ`
  keeps the starting values whatever Python does to `os.environ`.
- Stopping the hub when `prctl` fails: see above.
- A user of its own, seccomp or landlock for the decoder: the card's
  follow-up, not this change.

## The avatar change limit is checked before decoding and counts refused images

**Id:** b293dec9-60d0-4e36-b0e9-1c136e04377f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation of avatars (`docs/api.md` §6.10, contract #136), 2026-10-22; confirmed by the contract owner in the review of PR #218

A request repeating a stored `Idempotency-Key` gets the stored answer
first, before the limit and before any decode, so a replay is free, as
the contract says. Otherwise the 10 changes an hour per avatar are read
(without counting) before an upload is decoded, so a member over its
limit costs no decode. A stored upload or a removal counts inside the
transaction and is given back if the transaction rolls back or is
retried; an image the decoder refused counts as well. Up to
`MAITY_AVATAR_DECODES` uploads running at once can pass the read before
any of them counts, which bounds the overshoot.

**Reason:** the limit is what keeps one credential from feeding the most
exposed parser of the hub an image a minute. If refused images did not
count, a stream of malformed ones would decode for free; checking before
the decode keeps the limit in front of the parser rather than behind it.

**Alternatives:** counting only accepted changes. It is closer to the
wording "changes", but it leaves the decoder unguarded.

## One human takes at most all but one decode slot

**Id:** c7e48df4-a6af-4461-8c3d-3ee153adee1b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-x2gd2w0146jm, hardening from the security rounds (tsk-v9kheekgq115), 2026-11-13; the share and its key are the implementer's choice
**Revisit when:** decodes move out of the hub's process (a pool or a service), or one human's decodes have to be bounded across serving processes (`MAITY_WORKERS`) or replicas
**See:** images.md#an-avatar-is-decoded-in-a-process-of-its-own-that-limits-itself — 28da8cdf-5d46-4306-a49a-9ef02bb2185d — as of 2026-11-13

The decode slots of one process (`avatars.DecodeSlots`, `MAITY_AVATAR_DECODES`
of them) count who holds each: the human behind the call, for an agent its
owner, so one person's sessions and agents share one share. A holder takes
at most all but one of the slots (one when there is only one); a call past
its share, like a call that finds every slot taken, is `rate_limited` at
once, never queued, and an attachment upload refused so is not counted
against the upload rate. The size mode, which the hub starts itself for a
stored picture, takes a slot with no holder. The slots and the share are
per serving process, so with several `MAITY_WORKERS` (or replicas) each
process gives a holder its own share; that is accepted, as the slots
themselves were already per process.

**Reason:** the slots were one try-once semaphore, so a few slow images
from one account could hold every slot for seconds at a time and every
other upload, an avatar included, got `rate_limited`. Keeping one slot out
of any single holder's reach means another human's decode still finds room.
Keying by the human and not the membership keeps one person from getting a
share per project or per agent.

**Rejected alternatives:**
- A waiting queue with fair turns: a request would hold a worker thread
  while it waits, and the contract already answers a busy decoder with
  `rate_limited` and `Retry-After`.
- A share per membership or per credential: one human with several projects
  or agents would hold several shares and could still take every slot.
- Half the slots per holder: with the default of two it is the same; with
  more slots it would turn away a lone uploader while slots stand idle.

## A GitHub logo is the owner's avatar only for an organization

**Id:** de2d0f63-233e-4245-930a-007d42ce0a20
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's report and the contract owner's ruling, 2026-10-23 (card tsk-r0g494zg1qyp; `docs/api.md` §11.2)

GitHub has no repository avatar, so the hub takes the owner's
(`owner.avatar_url` of the repository) as the square logo, but only when
`owner.type` is `Organization`. A repository a user owns has no forge
logo: `logo` is `{available: false, source: null}` and the dashboard
draws the monogram; an uploaded logo still wins. A logo stored under the
old rule goes on the next refresh, since a refresh replaces what is
stored with the forge's answer, an image or none.

**Reason:** for a repository under a person's account the owner's avatar
is that person's photo. The maintainer saw his own photo as the logo of
two projects on every page of the dashboard; a person's photo is not a
project's logo.

**Rejected alternative:** the owner's avatar for every repository, as
§11.2 said before. It gives an organization's repositories their logo
and a person's repositories that person's face.


## An attachment's image goes through the avatar decoder's child process, in a mode of its own

**Id:** d5b69637-6f20-4b71-a9c7-213a87f171d8
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-10-27 (`docs/api.md` §8.7, which names the avatar decoder's rules and two differences); the way to share the process is the implementer's
**Revisit when:** attachments take another image format, or the avatar decoder moves out of its single file
**See:** images.md#an-avatar-is-decoded-in-a-process-of-its-own-that-limits-itself — 28da8cdf-5d46-4306-a49a-9ef02bb2185d — as of 2026-10-27

`avatar_decode.py` takes `attachment` as a fourth argument and then runs
`process_file` instead of `process`: the limit is 8192 pixels on a side and
40 megapixels in all, read from the header before Pillow opens the file, GIF
is a fourth format (its size from the logical screen), and the image keeps
its size. EXIF orientation is applied, a colour profile that describes the image's own
space (RGB, CMYK or grey) is applied from the source mode to sRGB before the
image is flattened to RGB (a palette image is expanded first, with its
transparency; a profile of another space is ignored), and the
image is built again from raw pixels, so nothing of
the input but its pixels survives: PNG and GIF come out as PNG (alpha kept
only when the source had it), JPEG as JPEG at quality 90, WebP as WebP,
lossless when the source's first image was (read from its chunks, not from a
guess). `avatars.decode_attachment` runs the same child under the same
settings and the same decode slots, as the contract says, and reads the
stored file's size from its own header.

**Reason:** the decoder is the most exposed parser of the hub, and its
protections (isolated interpreter, empty environment, memory and CPU limits,
no file writes, header checks before decoding) are tuned once. A mode keeps
one file to audit and patch.

**Rejected alternatives:**
- A second decoder file for attachments: two copies of the parser that every
  Pillow advisory would have to be applied to.
- A second child that imports the avatar module's helpers: `python -I` leaves
  the script's directory off `sys.path`, so the child could not import it
  without widening what it loads.

## A smaller size runs through the same child in a size mode and is kept next to the picture it was made from

**Id:** 76c6f13e-6c46-4d71-bc4e-3eb93b7c7ff8
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation of card tsk-q155psrk6tzz, 2026-11-07 (`docs/api.md` §6.10, Sizes: every size scaled once and kept, its own `ETag`, dropped with any change of the picture); how a size is made and kept is the implementer's
**Revisit when:** the stored side changes from 256, a size is added, or the hub stores pictures outside its database
**See:** images.md#an-attachments-image-goes-through-the-avatar-decoders-child-process-in-a-mode-of-its-own — d5b69637-6f20-4b71-a9c7-213a87f171d8 — as of 2026-11-07
**See:** https://github.com/oliver-zehentleitner/maity — 294d6f7b-2701-4cb0-a0b4-11430b34f246 — as of 2026-11-07

`?s=32`, `64` and `128` are made at the first request for the size by
the decoder's child in a mode `size<side>` (`avatar_decode.process_size`):
the stored PNG goes through the upload's checks again and is scaled
down, never up. The result is a row of `avatar_size` keyed by owner,
source and size, with the stored image's `ETag` as `base_etag`. A row
is written only while that `ETag` is still the stored one, and only a
row whose `base_etag` matches is served, so a size made from a picture
replaced meanwhile is never kept or shown. An upload or a delete drops
the sizes of its source. The decode runs outside a transaction: the
read of a kept size and the write of a new one each take their own.

**Reason:** a size request is open to anyone on the public address, so
it must cost a decode once and never again, and the stored picture is
bytes the hub wrote but still goes through the one guarded parser
(entry d5b69637). Checking `base_etag` on write and on read makes the
race between a scale and a new upload harmless without a lock on the
owner for the length of a decode.

**Rejected alternatives:**
- Scaling every size at upload time: three more decodes inside every
  `PUT`, under the per-avatar limit, for sizes most pictures are never
  shown in; the contract allows either.
- Scaling in the hub's own process with Pillow: it would open stored
  bytes outside the decoder's limits, the one place this file keeps
  Pillow.
- Holding the transaction across the decode: a database connection held
  for up to the decode budget on a request anyone can send.

## The motif set is decoded in the hub's own process at its start; the generated picture is drawn without Pillow

**Id:** 9cffca11-d24a-4b5b-9bd5-32297387343c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation of card tsk-q155psrk6tzz, 2026-11-07 (`docs/api.md` §6.10, "An agent's motif" and "An agent's generated picture": the set passes the upload's decoder and encoder, the generated picture is drawn at the profile's creation and by the upgrade for every existing one); where each runs is the implementer's
**Revisit when:** an operator may add motifs, a motif comes from anywhere but the hub's own code, or the generated picture's algorithm changes
**See:** images.md#an-avatar-is-decoded-in-a-process-of-its-own-that-limits-itself — 28da8cdf-5d46-4306-a49a-9ef02bb2185d — as of 2026-11-07
**See:** https://github.com/oliver-zehentleitner/maity — 11881a0c-f813-4182-84df-5fa1744f9082 — as of 2026-11-07

`maity_hub.motifs` reads `avatar_motifs/manifest.json` once per process,
checks it, and runs `avatar_decode.process` and `process_size` on each
file in the hub's own process, keeping the 256-pixel picture and its
three smaller sizes in memory; nothing of a motif is in the database,
and an agent stores only the name it chose. `maity_hub.avatar_generated`
draws the generated picture in plain Python and zlib and stores it as
the source `generated` when the profile is created; the migration that
brought it imports the same module.

**Reason:** the motif files are the hub's own code, not bytes a caller
sent, so the child process's limits guard against nothing here, while
36 children at every start would cost seconds and take the decode slots
an upload needs; the functions are the same, so the set is still stored
as an upload would be. The generated picture has no input but the
profile id: without Pillow its bytes depend on nothing a library update
changes, and the migration can draw it without the decoder or the
hub's settings.

**Rejected alternatives:**
- Each motif through the decoder's child, as an upload: same result,
  slower start, and the start competing with uploads for slots.
- Motif rows in `avatar_image` per agent: a copy of the same bytes per
  agent, to be rewritten whenever the set changes.
- Drawing the generated picture on each read instead of storing it:
  the contract stores it, and the public address finds a picture by its
  digest in the table.

## A member's picture under its current version is cached for good, privately, whatever its size

**Id:** 1774d1bb-64e4-4665-a177-3067ea8492aa
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-vvyqmk9vwg8e and the owner's caching decision (req-s246xb6k1mpp, option A), 2026-11-15 (`docs/api.md` §1, §6.10); `private` over `public` and the match at any size are the implementer's reading of the card
**Revisit when:** who may read a picture changes, `avatar_url` stops carrying the stored digest, a size can change without the stored picture changing, or access has to end at once for a picture already shown
**See:** images.md#an-answer-is-no-store-unless-its-caching-is-on-the-middlewares-list-uploads-have-a-cap-of-their-own — 96d70040-21c8-4c0f-9d75-0b7a5802ef4c — as of 2026-11-15
**See:** images.md#a-smaller-size-runs-through-the-same-child-in-a-size-mode-and-is-kept-next-to-the-picture-it-was-made-from — 76c6f13e-6c46-4d71-bc4e-3eb93b7c7ff8 — as of 2026-11-15

`GET /avatars/{id}` answers `Cache-Control: private, max-age=31536000,
immutable` when the request carries exactly one `v` and it is the stored
image's `ETag` without quotes, the value `avatars.url_of` writes into
every `avatar_url`, at any `s`. The check runs after `may_read` and after
the picture is found, so a refused caller still gets `not_found` with
`no-store`. Any other request keeps `private, no-cache`. The middleware
lets the long value through on `200` and `304` of that path only
(`AVATARS`); the public address by digest keeps its own caching.

**Reason:** about 28 avatars per board or card page each cost a
revalidation on every load; an address that names one picture and no
other can be kept by the browser without asking. `private`, because the
route answers only after `may_read`: a shared cache would hand the
picture to callers the hub refuses, which widens who can read it. `v` is
matched against the stored digest rather than per size, because a size
is made from the stored picture and dropped with it (entry 76c6f13e), so
`?v=<digest>&s=32` also names one picture for good, and `avatar_url`
carries only the stored digest.

**Trade-off accepted:** access no longer ends for a picture a browser
already holds. Before, `no-cache` made every use ask the hub, so a
picture stopped showing once the session, the membership or the account
ended. Now a browser holding the current address may keep showing that
picture until the picture changes and its `avatar_url` with it; it never
gets a new picture, nor this one again from the hub. `docs/api.md`
§6.10 says so.

**Rejected alternatives:**
- `public, max-age=31536000, immutable`: a proxy or CDN could serve the
  picture to anyone with the address, past `may_read`.
- Matching `v` against each size's own `ETag`: `avatar_url` never carries
  one, so it would only add addresses nothing links to; a size's `ETag`
  in `v` stays `no-cache`.
- Keeping `no-cache` everywhere: a warm load would still send every
  avatar request and wait for its `304`.
