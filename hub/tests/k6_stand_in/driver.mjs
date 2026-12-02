// Runs `hub/loadtest/run.js` under node with a stand-in for the k6 modules it imports, so that
// `tests/test_loadtest.py` sends the script's own requests to a hub on a machine without k6.
// Only what run.js uses is there, and only synchronously, one request at a time: no VUs, no
// executors, no thresholds. argv: the script, then the steps as JSON, each
// {"call": <exported function>, "iteration": n, "requests": budget, "write_before_wait": k,
// "write_iteration": m}: a waiter loops forever, so a step ends when its budget of requests is
// spent; `write_before_wait` runs `write` (iteration m) before the step's k-th long-poll, so the
// wait has something to wake for. An exec.test.abort ends the steps. The last line printed is the
// result as JSON, with the abort's reason in `aborted` (null without one).
import { execFileSync } from "node:child_process";
import { createHash, createHmac, randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";
import { register } from "node:module";
import { pathToFileURL } from "node:url";

register("./hooks.mjs", import.meta.url);

class Spent extends Error {}
// exec.test.abort: in k6 it ends the whole test, here it ends the steps; the result names it.
class Aborted extends Error {}

const state = { iteration: 0, budget: Infinity, before: null, inHook: false };
let aborted = null;
const metrics = {};
const answers = [];

// One request in a child node, as k6 sends it: synchronously.
const FETCH = `
let input = "";
for await (const chunk of process.stdin) input += chunk;
const r = JSON.parse(input);
const res = await fetch(r.url, {
  method: r.method, headers: r.headers, body: r.body ?? undefined, signal: AbortSignal.timeout(r.timeout),
});
const headers = {};
res.headers.forEach((v, k) => { headers[k.split("-").map((w) => w[0].toUpperCase() + w.slice(1)).join("-")] = v; });
console.log(JSON.stringify({ status: res.status, body: await res.text(), headers }));
`;

function request(method, url, body, params = {}) {
  if (!state.inHook) {
    if (state.budget <= 0) throw new Spent();
    state.budget -= 1;
    if (state.before) {
      state.inHook = true;
      try {
        state.before(method, url);
      } finally {
        state.inHook = false;
      }
    }
  }
  const timeout = parseFloat(params.timeout || "60") * 1000;
  const sent = { method, url, body, headers: params.headers || {}, timeout };
  const out = execFileSync(process.execPath, ["--input-type=module", "-e", FETCH], {
    input: JSON.stringify(sent),
  });
  const { status, body: text, headers } = JSON.parse(out.toString());
  const parsed = new URL(url);
  answers.push({ method, path: parsed.pathname, query: parsed.search, status, tags: params.tags || {} });
  return {
    status,
    url,
    body: text,
    headers,
    // As k6's: the whole body without a path, and a throw on a body that is not JSON.
    json: (path) =>
      path === undefined
        ? JSON.parse(text)
        : path.split(".").reduce((v, k) => (v == null ? v : v[k]), JSON.parse(text)),
  };
}

function metric(name) {
  metrics[name] ||= [];
  return { add: (value) => metrics[name].push(value) };
}

globalThis.__k6 = {
  sleep: (seconds) => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, seconds * 1000),
  http: {
    request,
    get: (url, params) => request("GET", url, null, params),
    post: (url, body, params) => request("POST", url, body, params),
    expectedStatuses: (...statuses) => ({ statuses }),
  },
  crypto: {
    sha256: (text, encoding) => createHash("sha256").update(text).digest(encoding),
    hmac: (algorithm, key, text, encoding) =>
      createHmac(algorithm, Buffer.from(key)).update(text).digest(encoding),
    randomBytes: (n) => {
      const bytes = randomBytes(n);
      return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length);
    },
  },
  execution: {
    test: {
      abort: (reason) => {
        throw new Aborted(reason);
      },
    },
    scenario: {
      get iterationInTest() {
        return state.iteration;
      },
    },
  },
  SharedArray: function SharedArray(_name, make) {
    return make();
  },
  Counter: function Counter(name) {
    return metric(name);
  },
  Trend: function Trend(name) {
    return metric(name);
  },
};
globalThis.__ENV = { ...process.env };
globalThis.__VU = 0;
globalThis.open = (path) => readFileSync(path, "utf8");

const [script, stepsJson] = process.argv.slice(2);
const run = await import(pathToFileURL(script).href);
for (const step of JSON.parse(stepsJson || "[]")) {
  state.iteration = step.iteration || 0;
  state.budget = step.requests ?? Infinity;
  let waits = 0;
  state.before = (method, url) => {
    if (!url.includes("wait=")) return;
    waits += 1;
    if (waits !== step.write_before_wait) return;
    const kept = state.iteration;
    state.iteration = step.write_iteration || 0;
    try {
      run.write();
    } finally {
      state.iteration = kept;
    }
  };
  try {
    run[step.call]();
  } catch (error) {
    if (error instanceof Aborted) aborted = error.message;
    else if (!(error instanceof Spent)) throw error;
  }
  state.before = null;
  if (aborted !== null) break;
}
console.log(JSON.stringify({ options: run.options, metrics, answers, aborted }));
