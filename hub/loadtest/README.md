# Hub load test

The plan, its assumptions and its targets are in `hub/context/replicas.md` cac80c88. Nothing runs
against a hub its operator has not named. `LOADTEST_CONFIRMED_TEST_SYSTEM` names a test system's
host. `maity.team` and every name under it may be production: only `LOADTEST_CONFIRMED_PRODUCTION`
names one, and `run.js` then reaches it through its one public address, never pod by pod.

**State:** `sign.js`, the target check and the seed are checked by `tests/test_loadtest.py`. So is
`run.js` itself, under node with a stand-in for the k6 modules (`tests/k6_stand_in`): its waits,
writes and reads against a running hub, one at a time, and the options it builds. It has not run
under k6 yet, so VUs, executors and thresholds are untried. Start with a small run.

**Waits per human:** one wait per agent credential and one bell wait per dashboard session, as the
hub ends the older of two waits of one key as superseded. A seed smaller than the scale asks for
(three waits per human) holds three waits per human and no more, and writes and reads at the plan's
rate for the waits it holds: 500 humans are 1500 waits, 17 writes and 25 reads a second. The first
line `run.js` logs names what this generator holds. To carry more, seed more humans.

**Settings for a short or local try:** `LOADTEST_RAMP_MINUTES` (10) and `LOADTEST_HOLD_MINUTES` (20)
set the ramp of the waits and the hold in which writes and reads run; `LOADTEST_WAIT` (55) shortens
the long-polls; `LOADTEST_READ_LIMIT` (1000) is the hub's reads per credential and minute, and
`run.js` refuses a plan whose busiest credential would come near it. It refuses an invalid setting
before the first request: a wait that is not a whole number of seconds from 1 (more than 55 counts
as 55), a read limit or scale that is not a positive number, a ramp or hold under a second.

**What the summary counts:** `server_errors` (every 5xx), `rate_limited` (every 429 not expected),
`unexpected_answers` (every answer not expected), of every request in every scenario;
`superseded_waits`; `http_req_duration{held:yes}` for the long-polls, which answer by their `wait`;
p95 and p99 for each trend. In `limits` a login expects 401 or 429 and a replay 401 (a 200 is
`replay_accepted` instead); its 5xx are counted, but fail nothing, as the database restarts during
it. The other scenarios fail on any count but 0.

**A 429 of a wait, write or read ends the run.** The waits, readers and writers of one credential are different VUs, and k6
VUs share no memory, so no VU can hold the others back for a `Retry-After`. A run that reaches a
limit of the hub measures the limit, not the hub: the first 429 of a wait, write or read ends the
whole test (`exec.test.abort`), and the log names its URL. Seed more humans. `limits` ends on none: a login's 429 is what it
measures, and a replay's is only counted.

A wait's 200 without the fields it reads (a cursor and a list of items for an event wait, a
`next_after` for the bell) is an unexpected answer; the wait tries again in its place.

`mixed` stops the run once the writes' p95 is over 1 s, read from 2 minutes after the writes
started. k6 reads that p95 over all writes so far, not over the last 2 minutes.

**One address:** where the ingress limits requests per client address (`ingress.requestLimit`,
hub/context/kubernetes.md), one generator is held to that limit, about 100 open connections, long
before the hub is. Turn it off for the run, or run from more addresses.

## Run

1. Seed where the hub runs, with its own configuration: the hub's `MAITY_PUBLIC_URL` is what the
   name is checked against. Each account is `lt-<n>`, a human without a mail address and without a
   password, with its own project and two agents. The output holds session cookies and signing
   keys: it is created new with mode 0600, never reused, and stays out of the repository.

       LOADTEST_CONFIRMED_TEST_SYSTEM=<host> maity-hub loadtest seed --humans 20000 --out /secure/accounts.json
       # on production instead: LOADTEST_CONFIRMED_PRODUCTION=<host>

   One human for three waits, at the scale of the run. A second seed adds accounts after the last.

2. Run one scenario per generator. `LOADTEST_TARGETS` lists each pod's address when pods can be
   reached one by one, so that a write and its wake-up land on different pods; through a balancer
   alone, the wake-up scenario does not prove that.

       SCENARIO=idle LOADTEST_SCALE=0.25 LOADTEST_GENERATOR=0 LOADTEST_GENERATORS=2 \
       LOADTEST_TARGETS=https://a,https://b LOADTEST_CONFIRMED_TEST_SYSTEM=<host> \
       LOADTEST_ACCOUNTS=/secure/accounts.json k6 run loadtest/run.js

   `LOADTEST_CONFIRMED_TEST_SYSTEM` lists every host of `LOADTEST_TARGETS`, comma separated. On
   production, `LOADTEST_CONFIRMED_PRODUCTION` lists the names of its balancers, and
   `LOADTEST_TARGETS` has exactly one target for each of them, never a pod by itself and never
   beside another system. With a second balancer for the run, under a name of its own:

       LOADTEST_TARGETS=https://maity.team,https://<second name> \
       LOADTEST_CONFIRMED_PRODUCTION=maity.team,<second name> k6 run loadtest/run.js

   Each human's waits stay on one target, the humans are spread over the targets in turn.

| `SCENARIO` | Plan | Note |
|---|---|---|
| `idle` | 1 | held waits only |
| `wakeup` | 2 | few writes, so a wake-up's time is the hub's and not a queue's; clocks: run it on one generator |
| `mixed` | 3 | writes and reads at the assumed peak beside the waits |
| `limits` | 4 | login burst and one request replayed on every pod for 280 s; restart the database and fail it over during it. The join exchange burst is not in yet |
| `mixed` plus an operator | 5 | kill a pod, then a `RollingUpdate`; a threshold fails on the kill's errors, read them against the 10 s of the plan |

## Afterwards

Delete the accounts where the hub runs, with the same name confirmed as for the seed. Without
`--apply` it only counts, per table, what it would delete:

    LOADTEST_CONFIRMED_TEST_SYSTEM=<host> maity-hub loadtest purge
    LOADTEST_CONFIRMED_TEST_SYSTEM=<host> maity-hub loadtest purge --apply

It deletes every row of the `lt-<n>` accounts in every table, their keys included, so the output
file of the seed is worthless afterwards; delete it too. It refuses when an account shares a project
or a row with anyone else.

## Read on the server, not by k6

Memory, CPU and connections per pod; on PostgreSQL `pg_stat_activity` (connections against the
limit), `pg_notification_queue_usage()`, the commit time of notifying writes and reads per second
while idle; the probe's and the image refresh's forge reads per interval at 1, 2 and 4 pods.

## Generators

Own machines, not the cluster that is measured and not the CI runners. One source address has about
64 000 ports, so several generators with their own addresses carry the 60 000 waits. The number per
generator, its memory and its `ulimit -n` come from the first small run; none is measured yet.
