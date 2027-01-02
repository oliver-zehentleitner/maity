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
**Source:** hardening review of the hub's process isolation, 2026-12-02; the refused decoder (refuse rather than warn, the size fallback, the check at the start, the code's name): the maintainer's decision of 2026-12-02 on the decoder refusal
**See:** images.md#an-avatar-is-decoded-in-a-process-of-its-own-that-limits-itself — 28da8cdf-5d46-4306-a49a-9ef02bb2185d — as of 2026-12-02
**Revisit when:** the decoder gets a user of its own, seccomp or landlock, image uploads are needed on hosts whose seccomp profile forbids `prctl`, the hub starts another child process, or the way several workers are started changes

The decoder runs as the hub's user, and its empty environment (28da8cdf)
does not keep it from the hub: on Linux a process of the same user can
read the environment another such process started with, the database
URL and keys included, and, as far as the kernel's ptrace rules allow,
its memory and open files. Three behaviours narrow that:

- On Linux every serving process of `serve` and `quickstart` (one
  process, or the supervisor and each of several workers) marks itself
  not dumpable. Where the kernel refuses (a seccomp profile that
  forbids `prctl`), it logs a warning and serves without the mark. The
  other commands start no decoder and do not set it.
- Once a serving process has read its settings, it removes the secret
  ones (those the admin overview shows only as set or not set) from its
  environment, so no process it starts begins with them. With several
  workers, the supervisor hands them to each worker it starts, also one
  started again, privately, never through the worker's environment or
  arguments.
- The decoder asks for `no_new_privs` before it reads the image. Where
  the kernel refuses (a seccomp profile that forbids `prctl`), it
  decodes no image: avatar and attachment image uploads answer `503
  decoder_unavailable`, and the hub logs an ERROR at each serving
  process's start and for each refused upload. A refused upload counts
  nothing against the per-avatar limit or the upload rate. A smaller
  size of a picture that is not kept yet comes from the stored 256 px
  picture, marked so that no cache keeps it as that size; the scaled
  size takes its place once the decoder runs again.

**Reason:** nothing in the hub needs the secret settings once they are
parsed, so removing them from the environment costs nothing. A refused
not-dumpable mark is logged and the hub serves anyway: stopping it
would turn a hardening into an outage of everything. A refused
`no_new_privs` in the decoder is the other way round, on the
maintainer's decision: the decoder is the hub's most exposed parser,
and running it without a hardening the operator believes is in place
is worse than image uploads being off and loudly reported. `503`
rather than `400 invalid undecodable`: the host's refusal is not the
caller's image, and a 400 would count against the per-avatar limit; no
existing 503 code names this cause, and there is no `Retry-After`,
since only the operator's change helps. One ERROR per refused upload,
since each is a failure a user may ask the operator about. Size reads
are anonymous on a public picture and have no limit, so they add no
ERROR of their own, and the stored picture (nothing new decoded) is a
better answer than broken pictures across the dashboard and the public
pages. The check at each serving process's start only tells the
operator sooner, before any upload; it never delays or stops the
start. Off Linux none of this applies. `ctypes` and the C library's
`prctl` rather than a dependency: two calls, no new package.

**Consequences:** no core dump of the hub, and a debugger or profiler
attached as the hub's user is refused; an operator attaches as root or
with `CAP_SYS_PTRACE` (hub/README.md; in Kubernetes an ephemeral debug
container running as root). There is deliberately no setting to keep
the hub dumpable: a switch turned on to debug would also undo the
protection, and root already gets in. The operator keeps Yama's
`kernel.yama.ptrace_scope` at its default of 1 or higher, and allows
`prctl` in the seccomp profile for image uploads to work. In a sandbox
where every process already has `no_new_privs`, the end-to-end decoder
test skips and a unit test holds the call.

**Rejected alternatives:**
- Only removing the secret settings, without the not-dumpable mark: the
  environment a process started with stays readable whatever the
  process later does to its own.
- Leaving the secret settings in the environment of the supervisor of
  several workers, so that each worker inherits them: every process
  started beside the workers would begin with them too.
- Passing the secret settings to a worker in a file: it would have to
  be written, protected and removed, and it outlives a crash.
- Stopping the hub when the not-dumpable mark is refused, or blocking
  the start when the start check finds the decoder refused: an outage
  of everything for one hardening or one feature.
- Warning and decoding on when `no_new_privs` is refused (earlier
  versions of this change): it ran the most exposed parser without a
  hardening the operator believes is in place, and a warning beside
  successful uploads is easy to miss.
- `400 invalid undecodable` for a refused decoder: blames the user's
  image and counts against the per-avatar limit.
- `503` for a size read under a refusal: every smaller picture in the
  dashboard and on the public pages would break, though the stored
  picture needs no new decode.
- One start check for all of several workers: what it learns holds per
  process, so each serving process checks for itself, and a hub of N
  workers logs the ERROR N times at its start.
- A user of its own, seccomp or landlock for the decoder: a follow-up,
  not this change.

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

## Who may read a picture is one rule in a set form; `may_read` is one id of it

**Id:** bfafc5c9-6c23-441a-9316-750904c6efa0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Verification:** corroborated
**Source:** card tsk-m49x61yesmb6 (hub read slow paths), item 3, PR C of the split the lead approved, 2026-12-17; `hub/tests/test_avatar_sets.py`
**Revisit when:** §6.10 "Who may read an image" changes, a list shows pictures of more than one page at a time, or an agent's public picture is wanted on a list of many agents
**See:** public-pages.md — 4423561d-6f8e-4ad5-8729-0b896fb37e3c — as of 2026-12-17

`avatars.readable(conn, caller, ids)` answers which of these pictures the
caller may read (§6.10), and `avatars.may_read` is `readable` for one id:
the image route and every list decide by the same code. `avatars.shown`
gives a page's `avatar_url`s from it: one `urls` read for what the caller
reads, one `public_urls` read for the public pictures among the rest
(`public_ids`: the people's rows and holds at once; an agent one at a
time, by its owner's listed agents), null otherwise. A readable person
without a picture stays null; the public address is only for a caller
who may not read the picture. The contact lists, an organisation's page
and a person's listed agents use it.

Each branch reads all its ids in one statement per `chunks.CHUNK` ids:
the organisations (membership, then a project it owns), the agents'
owners (`agent_owners.owners_of`), the instance admin once, a shared
project, and an admin of a project where the human's agent is a member.
The last two, and an agent caller's shared project, read the caller's
memberships in the statement that reads the target's (a join), and
decide on the rows that statement returned.

What this guarantees, and no more: the caller's and the target's
memberships a branch compares come from one statement's snapshot. A
membership that ends after that statement, while the page is still being
built or sent, is not seen by this answer; the next read sees it, and
the image itself is decided again when it is fetched (`GET
/avatars/{id}`, `may_read`). The rule asked one id at a time was no
stronger: it read the caller's facts again for every id, but the
caller's and the target's memberships in two statements even for one id.

**Reason:** a list paid the whole rule per row: 7 statements a contact
(9 and 37 for 1 and 5 contacts, 8 and 8 now). The rule had to stay one:
a second copy for lists would drift from the image route's. Reading the
caller's memberships once at the start of the page and comparing them
with the targets' later would pair facts from two moments, further apart
for the later ids of a page; the join pairs facts from one.

**Rejected alternatives:**
- A batch helper beside `may_read`, the route keeping the old one: two
  rules for one question.
- The caller's memberships read once at the start of the page: cheaper
  by nothing (one statement either way), and it pairs the caller's
  memberships with targets' read later.
- Batching an agent's public picture too: no page lists many agents by
  that path (a person's page takes the picture from its listed agents).

## A public picture checks one agent by the rule of the person's list

**Id:** 8f2c4992-ab4c-4e29-a15a-5baea5056a8d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-nstm4qq579wc (audit round 3b), 2026-12-31
**Revisit when:** §6.10 "A public picture" or §16.9 "A person's agents" changes
**See:** images.md#who-may-read-a-picture-is-one-rule-in-a-set-form-may_read-is-one-id-of-it — bfafc5c9-6c23-441a-9316-750904c6efa0 — as of 2026-12-31
**See:** public-pages.md#a-public-project-shows-a-snapshot-of-its-ticker-and-who-is-online-rendered-on-a-timer-never-live — 65c0167c-f61c-419a-9506-8d9453edd482 — as of 2026-12-31

`public_people.lists_agent` holds the one rule for whether a person's
page lists an agent. `avatars.is_public` calls it for the single agent
whose picture is asked for; `listed_agents` reads the facts of all of the
person's agents at once and passes them to the same function in its loop.
`avatars.public` passes the picture it already read to `avatars.stored`.

**Reason:** a public page shows many pictures, each its own GET to a route
anyone can call. Building the owner's whole list for each picture read
every agent, its latest session and its pictures, so the cost of a page
grew with the owner's agents and their projects. The person's page, the
visitors' route, `GET /people` and the public picture must agree on which
agents are shown, so the rule stays in one place (confirmed by the card).
The list itself reads all agents in batches since tsk-8bckx5n50193, after
this card was written; passing those batched reads into the shared rule
keeps both paths cheap (inferred from that later change).

**Rejected alternatives:**
- A separate single-agent check in `avatars.is_public`: a second copy of a
  public visibility rule could drift from the list.
- `listed_agents` calling a self-contained `lists_agent` per agent: each
  agent would cost its own reads again, undoing the batching of the person's
  page.

## A reused picture row serves bytes only for the same ETag

**Id:** 35d96c0a-4383-4b80-95d8-1c288878376c
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** review of card tsk-nstm4qq579wc, 2026-12-31
**Revisit when:** the hub's transaction isolation or the way pictures are stored changes
**See:** images.md#a-public-picture-checks-one-agent-by-the-rule-of-the-persons-list — 8f2c4992-ab4c-4e29-a15a-5baea5056a8d — as of 2026-12-31

`avatars.stored` reads a picture's bytes only if the stored `ETag` is still
the one of the picture row read before, and answers nothing otherwise.

**Reason:** database servers run at READ COMMITTED, so each statement sees
what other transactions committed. Reading the reused row's bytes without
that condition failed on a concurrent deletion, and a concurrent replacement
paired new bytes with the old, publicly cached `ETag`, including bytes
uploaded after the owner hid the picture. Filtering in the same SELECT adds
no query and lets a public address fall through to the next owner sharing
the digest.
