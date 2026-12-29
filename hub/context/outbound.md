# Outbound reads

## Reads whose host comes from data connect to the address that was checked

**Id:** a196b7db-8af0-4863-8852-031d4dbb35f8
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** implementation session, 2026-10-22 (logo and banner slice, docs/api.md §11.1)
**Revisit when:** the hub reads from a host the operator configures on a private network (a self-hosted forge), or a second HTTP client library enters the hub

`maity_hub.outbound.read` is the one way the hub reads from a host that
comes from data: a forge's image host and the Keep the Why export's
host. It resolves the host once, refuses the read when any resolved
address is not globally routable, and opens the TCP connection to the
address it checked, with TLS verified against the host name (SNI).
Redirects stay on the same host and reuse that address. The probe's reads
to the fixed forge API host stay on `forge._opener`, which satisfies the
rule as it is (§11.1).

**Reason:** checking the name and then letting `urllib` resolve it again
leaves a window in which the name can point at a private address (DNS
rebinding), which is exactly what the address rule exists to stop.
`http.client` with a socket the hub opened itself closes that window
without a new dependency. The ten seconds are a total deadline: a timer
closes the socket when they are up, because a per-`recv` timeout lets a
server that drips its headers one byte at a time hold the read open for
far longer. Python's `ipaddress.is_global` alone is not
the test: it counts multicast and the NAT64 prefix as global, so
`routable()` unwraps IPv4-mapped, 6to4, Teredo and NAT64 addresses and
refuses multicast explicitly.

**Rejected alternatives:**
- `urllib` with a check of `getaddrinfo` beforehand: resolves twice.
- Moving the probe onto the new helper: its host is fixed by the
  operator, its tests and rate-limit handling are tied to `urllib`, and
  §11.1 says it already complies. Its owner preferred to leave it.
- A real TLS server in the tests: it needs a certificate generated per
  run. The connection is a module-level seam (`outbound.connector`) that
  the tests replace with a fake socket, and `conftest.py` makes both seams
  refuse by default, so no test reaches the network.

## A GitLab host the operator lists may be read on a private address, by an allowlist of ranges

**Id:** e809e062-2935-4436-9141-482f077848f5
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** docs/api.md §11.1 and §17.4.1 (the owner's decisions of 2026-12-10 and 2026-12-11, contract card tsk-44qnhjh9nsdm); implementation card tsk-g415v56kvkyw, 2026-12-11
**See:** outbound.md#reads-whose-host-comes-from-data-connect-to-the-address-that-was-checked — a196b7db-8af0-4863-8852-031d4dbb35f8 — as of 2026-12-11
**Revisit when:** a host from data or a member's setting is ever to be read on a private address, the operator gets a CA bundle or a path prefix for a listed host, or an IPv6 transition form other than IPv4-mapped has to reach a self-managed GitLab

`outbound.read(..., operator_host=True)` lets the addresses of a host
also lie in `OPERATOR_NETWORKS`: 10/8, 172.16/12, 192.168/16, the
shared 100.64/10 and the unique local fc00::/7. Only `gitlab.py` passes
it, and only for a host on `MAITY_FORGE_HOSTS` that is not `gitlab.com`.
Every other read keeps `routable()`. An IPv6 address that wraps an IPv4
one counts only in the IPv4-mapped form (`::ffff:10.0.0.1`, the same
host); 6to4, Teredo and NAT64 forms of a private address stay refused.

**Reason:** §17.4.1 makes a self-managed GitLab on an internal network
readable once the operator lists it, while loopback, unspecified,
link-local and multicast stay refused for every host. An allowlist of
the named ranges refuses everything else by default, the documentation,
benchmarking and reserved ranges included, so nothing outside the
contract's words opens by accident. The transition forms send the
packet through a relay or translator, which reaches the address from
somewhere else; the mapped form is the same socket on a dual-stack
host. The flag is the caller's, never data's: what may reach an internal
address is the operator's list, read in code.

**Rejected alternatives:**
- "Anything `routable()` refuses except loopback, unspecified,
  link-local and multicast": a denylist, so every special range the
  contract does not name (192.0.2/24, 198.18/15, 240/4) would open.
- Taking the IPv4 address out of every IPv6 form and judging that: a
  6to4 or NAT64 address of 10.0.0.1 is not a read of the operator's host.

## A GitLab read follows no redirect, and a moved project is seen by its path

**Id:** fd6650f5-8775-4526-8b2d-d80ba6c3f18a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §17.4.1 ("No GitLab read follows a redirect", `repository_moved`); implementation card tsk-g415v56kvkyw, 2026-12-11
**Verification:** uncorroborated
**Revisit when:** GitLab's API answers a renamed project's old path with a redirect for every read, or the hub reads GitLab projects by numeric id instead of path

`gitlab.py` reads with `redirects=0`: a redirect (301, 302, 303, 307
or 308) is never followed. One to `https` on the same host and port, on
a read of the project or below it, is `repository_moved`
(`outbound.Refused.same_host`); one to another host, scheme or port, one
without a `Location`, and any redirect on the token's own read
(`/personal_access_tokens/self`, where a sign-in page or a path prefix
answers so) is GitLab not answering (`probe_unavailable`). Each client
reads the project itself first and compares `path_with_namespace` with
the stored path, both ASCII and ignoring case; another path is
`repository_moved` too, and no read below the project goes out.

**Reason:** a GitLab token must reach only `https://{host}/api/v4` of
the project's own listed host, so no redirect may carry it anywhere,
even to another path on the same host. GitLab keeps a renamed or moved
project reachable under its old path (its redirect routes), and for API
reads it can answer the old path with the moved project directly rather
than with a redirect, so a refused redirect alone would miss a move; the
path GitLab names is the check that sees both. One extra read per client
is the cost.

**Rejected alternatives:**
- Following same-host redirects as `outbound` does for image hosts: the
  token would follow the redirect, which the contract forbids.
- Every refused redirect as `repository_moved`, as first built: a
  sign-in page, a downgrade or a redirect to another host is no move of
  the project, and an operator would look for a rename that never
  happened (review of #2608).
- Reading by GitLab's numeric project id: it survives a rename, which is
  the opposite of what §11.4 wants (a moved repository is reported).

## A read's deadline shuts the sockets it holds, and never closes them

**Id:** 883479d2-17a6-4270-96cc-7815db851d4a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** review round 3 of #2608 (the SSLSocket shutdown race, the deadline and the unused `HTTPSConnection` context), as relayed by the lead; implementation card tsk-g415v56kvkyw, 2026-12-12
**See:** probe.md#a-forge-answer-is-read-within-a-size-cap-and-one-deadline-for-the-whole-body — e8417295-6766-4952-ac7b-a103d8d7d4a2 — as of 2026-12-12
**Revisit when:** a read here moves to another HTTP client, or Python's `SSLSocket.shutdown` stops dropping its TLS object

Each request of `outbound.read` has a `_Watch`: a timer at the read's
deadline and one lock over the sockets the reading thread holds (the TLS
socket before its handshake, the connection's socket once it stands), the
deadline, and the end of the request. At the deadline the watch shuts
each held socket through the plain socket's `shutdown`; it never closes
one. A socket held after the deadline is shut as it is held. The reading
thread ends the watch, or releases a socket, before it closes anything.
A body read to the end of its stream after the watch fired is `timeout`.
The connection is an `http.client.HTTPConnection` on port 443 over the
TLS socket `_connect` makes, given the read's absolute deadline, and it
connects with what is left of it then.

**Reason:** `SSLSocket.shutdown` sets the TLS object to None under the
reading thread, whose next `recv_into` then reads the raw TLS records as
plain bytes. A close from the timer thread frees the descriptor number
while the reading thread's OpenSSL still uses it, and the system can hand
it to another connection meanwhile. The handshake socket used to be found
through a per-thread table that it left before the connection took it, so
a deadline in that gap was lost and the headers could drip on. The
`HTTPSConnection` base built a default TLS context of its own that nothing
used, and its timeout was what was left when it was made, not when it
connected. The probe's `forge.bounded` already shuts through the plain
socket under one lock; this follows it.

**Rejected alternatives:**
- Shutting and closing from the timer (the first version): the races
  above.
- Keeping `HTTPSConnection` and passing it `tls_context()`: the TLS
  would then be made in two places, `_connect` and the connection, and
  the connector seam the tests replace returns a socket that is already
  TLS.

## The TLS floor only ever raises the minimum version

**Id:** bed8c9a4-dfd6-4372-8d22-3acc1829fd2b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** review round 3 of #2608, as relayed by the lead; CodeQL's finding on `ssl.create_default_context` (8138e1c5)
**Revisit when:** §11.1 names a TLS version of its own

`outbound.tls_context()` raises `minimum_version` to TLS 1.2 only when the
default context starts below it (or at `MINIMUM_SUPPORTED`). A system
policy or a Python that starts at TLS 1.3, or at `MAXIMUM_SUPPORTED`,
keeps it. The minimum is assigned on every path, from a computed value,
because the static analysis (CodeQL) needs to see it set wherever the
context is used; a conditional assignment failed its check.

**Reason:** the floor was named for CodeQL and to not depend on the
defaults of the Python and OpenSSL the hub runs on. Setting it
unconditionally would lower an operator's stricter system policy, which
the hub has no reason to override.

**Rejected alternatives:**
- Always setting TLS 1.2, as first built: it lowered a stricter minimum.
- `max(current, TLSv1_2)`: `MAXIMUM_SUPPORTED` is -1, so it would be
  lowered to 1.2.
- Setting `OP_NO_TLSv1 | OP_NO_TLSv1_1` as well: Python warns of them as
  deprecated on every read, and the warnings filter that could silence
  that is process-wide, not safe across the reading threads.

## A host is marked as the operator's when any of its addresses needs the list

**Id:** 0b084684-b568-4a3d-afe5-28245442d117
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** lead's ruling on card tsk-ga3pda67rq2x, 2026-12-29; docs/api.md §11.9 (the test call, `status: disabled`)
**See:** https://github.com/oliver-zehentleitner/maity — 04f0eee2-838a-421d-9389-3946af25baa3 — as of 2026-12-29
**Revisit when:** §11.9 says which address the test call's note is about, or `outbound.read` comes to connect to another address than the first one resolved

`outbound.read` sets `Answer.operator_network` when any address the host
resolved to fails `routable()` and so passed only `operator_reachable`,
not only when the address it connected to (the first one) does.
`decision_model.call` hands the flag on in its `Outcome`; by §11.9 the
test call records it, and such a stored row is `status: disabled` while
its host is not on `MAITY_DECISION_MODEL_HOSTS` (the store is not built
in D1). The contract says "an address that only the list allows" and
leaves open which one.

**Reason:** `read` refuses the whole read (`address_refused`) when any
resolved address fails the rule in force, so without the list a host
with one private address beside public ones is not read at all: it does
depend on the list. With the flag, a stored model whose host leaves the
list is disabled rather than silently called on.

**Rejected alternative:** only the address the connection used: a host
that resolves to public and private addresses could go unflagged, so
taking it off the list would not disable it, and which address comes
first can change between resolutions.
