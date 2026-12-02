// The load test of hub/context/replicas.md cac80c88. See README.md; SCENARIO names one of it.
import crypto from "k6/crypto";
import exec from "k6/execution";
import http from "k6/http";
import { SharedArray } from "k6/data";
import { Counter, Trend } from "k6/metrics";
import { sleep } from "k6";
import { canonicalQuery, signedHeaders } from "./sign.js";
import { targetsRefusal } from "./target.js";

const PODS = (__ENV.LOADTEST_TARGETS || "").split(",").filter(Boolean);
const SCALE = Number(__ENV.LOADTEST_SCALE || "0.25");
const GENERATOR = Number(__ENV.LOADTEST_GENERATOR || "0");
const GENERATORS = Number(__ENV.LOADTEST_GENERATORS || "1");
const SCENARIO = __ENV.SCENARIO || "idle";
// A long-poll's `wait`; the hub clamps it to 55 (deps.WAIT_MAX). Shorter only for a local try.
const WAIT = Math.min(55, Number(__ENV.LOADTEST_WAIT || "55"));
// The ramp of the waits and the hold after it, in minutes; writes and reads run in the hold.
const RAMP_SECONDS = Math.round(Number(__ENV.LOADTEST_RAMP_MINUTES || "10") * 60);
const HOLD_SECONDS = Math.round(Number(__ENV.LOADTEST_HOLD_MINUTES || "20") * 60);
// Reads one credential may make per minute (MAITY_MAX_READS_PER_MINUTE, 1000 by default).
const READ_LIMIT = Number(__ENV.LOADTEST_READ_LIMIT || "1000");

// The assumed peak (cac80c88), before SCALE and the share of this generator.
const EVENT_WAITS = 40000;
const BELL_WAITS = 20000;
const WRITES_PER_SECOND = 670;
const READS_PER_SECOND = (EVENT_WAITS + BELL_WAITS) / 60;
const LOGIN_LIMIT = 10; // routes/auth.py, per address and per handle, per minute
// The abort of stage 1 (the run of 2026-11-03): write p95 over 1 s, read 2 min after the writes
// started. k6 reads a threshold over the whole run so far, not over a sliding window.
const ABORT_WRITE_P95_MS = 1000;
const ABORT_AFTER_SECONDS = 120;

const refused = targetsRefusal(
  PODS,
  __ENV.LOADTEST_CONFIRMED_TEST_SYSTEM || "",
  __ENV.LOADTEST_CONFIRMED_PRODUCTION || "",
);
if (refused) throw new Error(refused);

const seeded = new SharedArray("humans", () => {
  const all = JSON.parse(open(__ENV.LOADTEST_ACCOUNTS));
  return all.filter((_, i) => i % GENERATORS === GENERATOR); // each generator its own humans
});

const wakeUp = new Trend("wake_up_across_pods", true);
const replayAccepted = new Counter("replay_accepted");
const loginsAccepted = new Counter("logins_accepted");
const unexpected = new Counter("unexpected_answers");
const serverErrors = new Counter("server_errors"); // every 5xx, of any request
const rateLimited = new Counter("rate_limited"); // every 429
const superseded = new Counter("superseded_waits"); // a wait another of its key ended

// Counts a 5xx and a 429 of every answer; after a 429 sleeps its Retry-After, so that a refused
// credential does not read again at once. True when the answer is the one expected.
function checked(answer, expected) {
  if (answer.status >= 500) serverErrors.add(1);
  if (answer.status === 429) {
    rateLimited.add(1);
    sleep(Number(answer.headers["Retry-After"]) || 1);
  }
  if (answer.status === expected) return true;
  unexpected.add(1);
  return false;
}

const hash = {
  sha256Hex: (text) => crypto.sha256(text, "hex"),
  hmacHex: (keyHex, text) => {
    const key = new Uint8Array(keyHex.match(/../g).map((b) => parseInt(b, 16))).buffer;
    return crypto.hmac("sha256", key, text, "hex");
  },
};

// Hex: the alphabet of a nonce is base64url, and hex is part of it.
function nonce() {
  return Array.from(new Uint8Array(crypto.randomBytes(16)), (b) => b.toString(16).padStart(2, "0")).join("");
}

function signed(account, method, pod, path, pairs, body, params = {}) {
  const text = body === null ? "" : JSON.stringify(body);
  const stamp = Math.floor(Date.now() / 1000);
  const headers = signedHeaders(account, method, path, pairs, text, stamp, nonce(), hash);
  if (body !== null) {
    headers["Content-Type"] = "application/json";
    headers["Idempotency-Key"] = nonce();
  }
  const query = canonicalQuery(pairs);
  const url = `${pod}${path}${query ? `?${query}` : ""}`;
  return { method, url, text, headers, send: () => http.request(method, url, body === null ? null : text, { headers, ...params }) };
}

const held = { timeout: `${WAIT + 30}s`, tags: { held: "yes" } };
// Three waits per human, two agents and the dashboard as the plan assumes, all on the human's pod; a
// message to the second agent comes through the next pod. A wait's place is the number of its
// iteration in the scenario, which runs for the whole test: unlike a VU's number, which writers and
// readers take as well, it counts up from 0 without gaps. Each wait keeps its iteration to the
// end, so no place is taken twice.
//
// One wait per credential and per dashboard session: the hub ends the older of two waits of one
// key as superseded (§8.3, §18.2), and both would re-poll at once, again and again, until the
// credential's reads are refused. So the waits are at most three per seeded human: a smaller seed
// holds fewer waits, and the writes and reads follow the waits held, at the plan's ratio.
const PLANNED_WAITS = Math.ceil((EVENT_WAITS + BELL_WAITS) * SCALE / GENERATORS);
const WAITS = Math.min(PLANNED_WAITS, 3 * seeded.length);
const HUMANS_WAITING = Math.min(seeded.length, Math.floor((WAITS + 1) / 3)); // with a place-1 wait
if (HUMANS_WAITING === 0) throw new Error("no human waits: seed more accounts or raise LOADTEST_SCALE");
const PER_WAIT = WAITS / (EVENT_WAITS + BELL_WAITS);
const eventsPath = (h) => `/api/v1/projects/${h.owner}/${h.slug}/events`;
const pod = (n) => PODS[n % PODS.length];

function latestCursor(account, h, target) {
  for (;;) {
    const answer = signed(account, "GET", target, eventsPath(h), [["after", "latest"]], null).send();
    if (checked(answer, 200)) return answer.json("cursor");
    sleep(1); // never from 0: that would read the project's whole history
  }
}

export function waiter() {
  const slot = exec.scenario.iterationInTest;
  const index = Math.floor(slot / 3) % seeded.length;
  if (slot % 3 === 2) bellWait(index);
  else eventWait(index, slot % 3);
}

function eventWait(index, which) {
  const h = seeded[index];
  const addressed = which === 1;
  const account = h.agents[which];
  const target = pod(index);
  let cursor = latestCursor(account, h, target);
  for (;;) {
    const answer = signed(account, "GET", target, eventsPath(h), [["after", String(cursor)], ["wait", String(WAIT)]], null, held).send();
    if (!checked(answer, 200)) {
      sleep(1);
      continue;
    }
    if (answer.json("superseded")) {
      superseded.add(1);
      sleep(WAIT); // not at once: the other wait would be superseded in turn
      continue;
    }
    cursor = answer.json("cursor");
    for (const item of answer.json("items") || []) {
      const sent = Number(String((item.payload || {}).body || "").split("sent:")[1]);
      if (sent && addressed) wakeUp.add(Date.now() - sent);
    }
  }
}

function bellWait(index) {
  const h = seeded[index];
  const target = pod(index);
  const params = { headers: { Cookie: `maity_session=${h.session}` } };
  let after = null;
  while (after === null) {
    const first = http.get(`${target}/api/v1/me/notifications?limit=0`, params);
    if (checked(first, 200)) after = first.json("next_after");
    else sleep(1);
  }
  for (;;) {
    const answer = http.get(`${target}/api/v1/me/notifications?limit=50&after=${encodeURIComponent(after)}&wait=${WAIT}`, { ...params, ...held });
    if (!checked(answer, 200)) {
      sleep(1);
      continue;
    }
    if (answer.json("superseded")) {
      superseded.add(1);
      sleep(WAIT);
      continue;
    }
    after = answer.json("next_after") || after;
  }
}

// The first agent writes through the pod after its human's, so a write and its wake-up are on
// different pods as soon as there are two. Clocks: the waiter reads the time this generator wrote.
export function write() {
  const index = exec.scenario.iterationInTest % HUMANS_WAITING; // someone waits for each message
  const h = seeded[index];
  const target = pod(index + 1);
  const body = { kind: "message", type: "notice", to: h.agents[1].agent_id, body: `load sent:${Date.now()}` };
  const answer = signed(h.agents[0], "POST", target, eventsPath(h), [], body, { tags: { kind: "write" } }).send();
  checked(answer, 201);
}

export function read() {
  const h = seeded[exec.scenario.iterationInTest % HUMANS_WAITING];
  const path = `/api/v1/projects/${h.owner}/${h.slug}/tasks`;
  const answer = signed(h.agents[0], "GET", pod(exec.scenario.iterationInTest), path, [], null, { tags: { kind: "read" } }).send();
  checked(answer, 200);
}

// One address over all pods: more than a limit's worth of logins must not get through.
export function logins() {
  const h = seeded[0];
  const answer = http.post(`${pod(exec.scenario.iterationInTest)}/api/v1/auth/login`, JSON.stringify({ handle: h.handle, password: "wrong" }), {
    headers: { "Content-Type": "application/json" },
    responseCallback: http.expectedStatuses(401, 429),
  });
  if (answer.status === 401) loginsAccepted.add(1); // past the limit, at the password
}

// One request, once accepted, replayed on every pod for the nonce's whole window; the operator
// restarts the database and fails it over meanwhile (README.md).
export function replay() {
  const h = seeded[0];
  const first = signed(h.agents[0], "GET", PODS[0], eventsPath(h), [["after", "latest"]], null);
  if (first.send().status !== 200) throw new Error("the request to replay was refused");
  const end = Date.now() + 280 * 1000; // inside the timestamp's window of 300 s
  while (Date.now() < end) {
    for (const target of PODS) {
      const again = http.get(first.url.replace(PODS[0], target), {
        headers: first.headers,
        responseCallback: http.expectedStatuses(401),
      });
      if (again.status === 200) replayAccepted.add(1);
    }
    sleep(5);
  }
}

const share = (n) => Math.max(1, Math.ceil((n * SCALE) / GENERATORS));
// The plan's rate for the waits held: the same writes and reads per wait as at the peak.
const perWaits = (n) => Math.max(1, Math.ceil(n * PER_WAIT));
const ramp = `${RAMP_SECONDS}s`;
const hold = `${HOLD_SECONDS}s`;
const holding = {
  waits: { executor: "ramping-vus", exec: "waiter", startVUs: 0, stages: [{ duration: ramp, target: WAITS }, { duration: hold, target: WAITS }] },
};
const rate = (fn, perSecond) => ({
  executor: "constant-arrival-rate",
  exec: fn,
  rate: perSecond,
  timeUnit: "1s",
  startTime: ramp,
  duration: hold,
  preAllocatedVUs: Math.max(10, perSecond),
  maxVUs: Math.max(50, perSecond * 5),
});
// Writes and reads a second per scenario. Wake-up: few writes, so that a wake-up's time is the
// hub's and not a queue's.
const RATES = {
  idle: { writes: 0, reads: 0 },
  wakeup: { writes: share(5), reads: 0 },
  mixed: { writes: perWaits(WRITES_PER_SECOND), reads: perWaits(READS_PER_SECOND) },
  limits: { writes: 0, reads: 0 },
};
if (!RATES[SCENARIO]) throw new Error(`no scenario ${SCENARIO}`);
const { writes: WRITES, reads: READS } = RATES[SCENARIO];

// Reads per minute of the busiest credential, the first agent's: its share of the reads, its
// event wait's re-polls and one more for each write that wakes it. Near the hub's limit the run
// would measure 429s, not the hub.
const CREDENTIAL_READS = Math.ceil(((READS + WRITES) * 60) / HUMANS_WAITING + 60 / WAIT);
if (CREDENTIAL_READS > READ_LIMIT / 2) {
  throw new Error(
    `about ${CREDENTIAL_READS} reads a minute per credential, over half of LOADTEST_READ_LIMIT=${READ_LIMIT}: seed more humans`,
  );
}

const SCENARIOS = {
  idle: holding,
  wakeup: { ...holding, writes: rate("write", WRITES) },
  mixed: { ...holding, writes: rate("write", WRITES), reads: rate("read", READS) },
  limits: {
    logins: { executor: "shared-iterations", exec: "logins", vus: 20, iterations: 200, maxDuration: "50s" },
    replay: { executor: "per-vu-iterations", exec: "replay", vus: 1, iterations: 1, maxDuration: "5m" },
  },
};

// The thresholds cac80c88 fixes before the run, for 100 % on 4 pods. The rest of its targets are
// read on the server (README.md).
// Every scenario with waits also counts 5xx, 429s and superseded waits, which the summary then
// lists; a held wait answers by its `wait` at the latest.
const ANSWERS = {
  unexpected_answers: ["count==0"],
  server_errors: ["count==0"],
  rate_limited: ["count==0"],
  superseded_waits: ["count==0"],
  "http_req_duration{held:yes}": [`p(99)<${(WAIT + 5) * 1000}`],
};
const THRESHOLDS = {
  idle: ANSWERS,
  wakeup: { ...ANSWERS, wake_up_across_pods: ["p(95)<1000", "p(99)<2000"] },
  mixed: {
    ...ANSWERS,
    "http_req_duration{kind:write}": [
      "p(95)<300",
      { threshold: `p(95)<${ABORT_WRITE_P95_MS}`, abortOnFail: true, delayAbortEval: `${RAMP_SECONDS + ABORT_AFTER_SECONDS}s` },
    ],
    "http_req_duration{kind:read}": ["p(95)<200"],
    wake_up_across_pods: ["p(95)<1000", "p(99)<2000"],
  },
  limits: { replay_accepted: ["count==0"], logins_accepted: [`count<=${LOGIN_LIMIT}`] },
};

export const options = {
  scenarios: SCENARIOS[SCENARIO],
  thresholds: THRESHOLDS[SCENARIO],
  summaryTrendStats: ["avg", "med", "p(90)", "p(95)", "p(99)", "max"],
  systemTags: ["status", "method", "scenario", "expected_response"], // no url: 60 000 series otherwise
};

// What this generator holds, so that the run's numbers can be read against it: once, in the
// first init (every VU runs the init code again, with its own number).
if (__VU === 0) console.log(
  `scenario=${SCENARIO} humans=${seeded.length} waits=${WAITS} (planned ${PLANNED_WAITS}) writes/s=${WRITES} reads/s=${READS} reads/min per credential≈${CREDENTIAL_READS}`,
);
