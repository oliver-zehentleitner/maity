// Where the project's agents run (docs/api.md §15.5–§15.7): one list of running agents (`list`)
// for the Managed agents tab (/<owner>/<slug>/placements), /agents/placements (js/agents-page.js)
// and each runner of one's own on Runners (js/runners.js), only what it lists differs:
// one row per placement — agent, runner, harness and model,
// what is wanted (`desired`), what the runner last reported, the
// generation — with Stop for the runner's owner and the agent profile's
// owner, Start and Restart for the runner's side only (§15.6: the runner's
// owner, with members:admin or as the profile's owner) — Reset beside Restart, a
// restart on a fresh harness session (`fresh_session`) — and Remove for the
// runner's owner and the profile's owner, an own placement as much as a
// `foreign` one (DELETE, §15.6; tsk-44x5grp6fcsq). Stop
// asks nothing, it is the safe direction; a restart and a reset are confirmed
// with one more click. A placement waiting for consent links to
// its request in the inbox, which answers it. Every action is one contract
// call; a refusal is the hub's words with its code, and the list is read
// again after it as after a success. Placement events (§15.10) read the
// project's list again, the others are read every 30 s. Starting an agent on one of one's own
// runners is the runner part of the one Join an agent form (`runnerPart`,
// js/join.js; §15.6, tsk-dsp6htj4c686, tsk-hdczmsq2r431).
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatAgo, formatTime } = M.dom;

  // A refusal as the hub sends it; the fields it names, each with its code. The code is kept, so a
  // call that was cancelled (a second factor not given) is told from a refusal.
  const said = (err) => {
    const named = M.dom.invalidFields(err);
    const list = named ? Object.entries(named).map(([k, v]) => M.t("placements.new.field", { field: k, why: v })).join("; ") : "";
    const text = err.code ? M.t("placements.refusal", { reason: err.message || M.t("placements.an_error"), code: err.code }) : err.message || M.t("placements.an_error");
    return { message: list ? text + " — " + list : text, code: err.code };
  };

  // A placement's states and §15.7's reasons, in words from the catalog when
  // drawn; any other value is shown as it comes.
  const STATES = {
    pending: () => M.t("placements.state.pending"), starting: () => M.t("placements.state.starting"),
    running: () => M.t("placements.state.running"), stopping: () => M.t("placements.state.stopping"),
    stopped: () => M.t("placements.state.stopped"), exited: () => M.t("placements.state.exited"),
    failed: () => M.t("placements.state.failed"), rate_limited: () => M.t("placements.state.rate_limited"),
  };
  const stateWords = (x) => (Object.hasOwn(STATES, x) ? STATES[x]() : x);
  const REASONS = {
    capacity: () => M.t("placements.reason.capacity"),
    awaiting_operator: () => M.t("placements.reason.awaiting_operator"),
    harness_refused: () => M.t("placements.reason.harness_refused"),
    repository_refused: () => M.t("placements.reason.repository_refused"),
    project_refused: () => M.t("placements.reason.project_refused"),
    harness_missing: () => M.t("placements.reason.harness_missing"),
    hung: () => M.t("placements.reason.hung"),
    clone_failed: () => M.t("placements.reason.clone_failed"),
    workspace_in_use: () => M.t("placements.reason.workspace_in_use"),
    join_failed: () => M.t("placements.reason.join_failed"),
    crash_loop: () => M.t("placements.reason.crash_loop"),
    quota: () => M.t("placements.reason.quota"),
    agent_credential_revoked: () => M.t("placements.reason.agent_credential_revoked"),
    oom_killed: () => M.t("placements.reason.oom_killed"), evicted: () => M.t("placements.reason.evicted"),
    image_pull: () => M.t("placements.reason.image_pull"),
    stopped_by_hub: () => M.t("placements.reason.stopped_by_hub"),
    adopted: () => M.t("placements.reason.adopted"),
    orphaned: () => M.t("placements.reason.orphaned"),
  };
  // A detail that changes what its reason says (§15.7), as "reason/detail": `harness_missing` reads
  // "not installed", which a tool that is installed and waits for its login (§15.16) is not. Its
  // words stand in place of the reason's and of the code; any other detail is shown as its code.
  const DETAILS = {
    "harness_missing/login_needed": () => M.t("placements.reason.harness_missing.login_needed"),
  };
  // The causes of a runner's finding (§15.7); a code the web has no words for is shown as it comes.
  const CAUSES = {
    harness_exited: () => M.t("placements.finding.cause.harness_exited"),
    not_waiting: () => M.t("placements.finding.cause.not_waiting"),
    wait_deaf: () => M.t("placements.finding.cause.wait_deaf"),
    never_joined: () => M.t("placements.finding.cause.never_joined"),
    usage_limit: () => M.t("placements.finding.cause.usage_limit"),
    login_invalid: () => M.t("placements.finding.cause.login_invalid"),
    pickup_refused: () => M.t("placements.finding.cause.pickup_refused"),
    unknown: () => M.t("placements.finding.cause.unknown"),
  };
  const EVENTS = /^placement_(created|updated|reported)$/;

  // Why the runner acted (§15.7, `reported.finding`): the cause in words, when it was seen and the
  // signals that say something, then the runner's own log lines under a closed disclosure, only
  // when the hub sent them (the runner's owner, the profile's owner, project owner and admin).
  // Nothing for a placement without a finding. The lines are shown as text, never as markup.
  function finding(p) {
    const f = p.reported_current && p.reported ? p.reported.finding : null;
    if (!f || typeof f !== "object") return null;
    const s = f.signals || {};
    const cause = typeof f.cause === "string" && f.cause
      ? (Object.hasOwn(CAUSES, f.cause) ? CAUSES[f.cause]() : f.cause) : M.t("placements.finding.cause.unknown");
    const said = [];
    if (typeof s.pickup_code === "string" && s.pickup_code) said.push(M.t("placements.finding.pickup_code", { code: s.pickup_code }));
    // A refused pickup never ran the harness, so "gone" says nothing there.
    if (Number.isInteger(s.exit_code)) said.push(M.t("placements.finding.exit_code", { code: String(s.exit_code) }));
    else if (s.process === "gone" && !s.pickup_code) said.push(M.t("placements.finding.gone"));
    if (s.login === "needed") said.push(M.t("placements.finding.login_needed"));
    const lines = Array.isArray(f.log) ? f.log.filter((l) => l && typeof l.line === "string") : [];
    return [
      h("dt", null, M.t("placements.finding")),
      h("dd", { class: "placement-finding" },
        h("span", { class: "placement-finding-cause" }, cause),
        f.seen_at ? h("span", { class: "muted" }, " · ", M.t("placements.finding.seen", { ago: formatAgo(f.seen_at, M.api.now()) })) : null,
        said.map((x) => [" · ", x]),
        lines.length ? h("details", { class: "placement-log" },
          h("summary", null, M.t("placements.finding.log")),
          h("pre", null, lines.map((l) => (l.at ? formatTime(l.at) + "  " : "") + l.line).join("\n"))) : null),
    ];
  }

  // What the runner says, or that it has not acted on this generation yet.
  function stateLine(ctx, p) {
    const a = p.approval || {};
    const ask = (text) => h("span", { class: "placement-consent pill pill-warn" }, text,
      a.request_id ? [" — ", h("a", { href: ctx.link("inbox", a.request_id) }, M.t("placements.consent.answer"))] : null);
    if (a.status === "pending") return ask(M.t("placements.consent.start"));
    const r = p.reported;
    const change = a.pending_change ? [" · ", ask(M.t("placements.consent.change"))] : null;
    if (!p.reported_current) {
      return h("span", { class: "placement-waiting" }, r
        ? M.t("placements.waiting.last", { generation: String(p.generation), last: stateWords(r.state) })
        : M.t("placements.waiting", { generation: String(p.generation) }), change);
    }
    const detailed = typeof r.reason === "string" && typeof r.detail === "string" && Object.hasOwn(DETAILS, r.reason + "/" + r.detail)
      ? DETAILS[r.reason + "/" + r.detail]() : null;
    const why = detailed || (r.reason ? (Object.hasOwn(REASONS, r.reason) ? REASONS[r.reason]() : r.reason) : null);
    const loop = r.reason === "crash_loop" && r.crash_count
      ? M.t("placements.crash_loop", { count: r.crash_count, min: Math.round((r.crash_window_seconds || 0) / 60) }) : null;
    const bad = ["failed"].includes(r.state) || r.reason === "crash_loop";
    // A pill with a dot, so a failure stands out of the row (the
    // designer's pass part 3): running ok, failed bad, the rest grey.
    const tone = bad ? "pill-bad" : r.state === "running" ? "pill-ok" : "pill-idle";
    return h("span", { class: "placement-state pill " + tone + " state-" + r.state + (bad ? " flag-inline" : "") },
      why ? (loop ? M.t("placements.state_why_loop", { state: stateWords(r.state), why, loop }) : M.t("placements.state_why", { state: stateWords(r.state), why })) : stateWords(r.state),
      r.detail && !detailed ? " · " + r.detail : "",
      r.retry_at ? [" · ", M.t("placements.again", { when: formatTime(r.retry_at) })] : "",
      " · ", M.t("placements.since", { ago: formatAgo(r.since, M.api.now()) }), change);
  }

  // A command to type on the runner's machine: its name, the command in a
  // box that scrolls sideways rather than running past the row, and Copy.
  // `words`: the command's name, its label as a region and its Copy's label.
  function command(words, text) {
    const copy = M.dom.copyButton(() => text, {
      label: () => M.t("placements.copy"), done: () => M.t("placements.copied"), failed: () => M.t("placements.copy_failed"), revert: 2000,
      attrs: { class: "small", "aria-label": words.copy } });
    // A box that scrolls sideways is reachable by keyboard, and named.
    return h("div", { class: "placement-command" }, h("span", { class: "muted" }, words.name, ": "),
      h("code", { tabindex: "0", role: "region", "aria-label": words.region }, text), copy);
  }

  // A placement's path (§15.6) from its project's full name and its id.
  const placementPath = (full, id) => "/projects/" + M.api.projectPath(full) + "/placements/" + encodeURIComponent(id);

  // Stop, Start, Remove, Restart, Reset and Rejoin on one placement, for the one list of running
  // agents (list, below; tsk-tty3c3yrs62v, tsk-aftskyej45ma): the request (PATCH of desired,
  // DELETE, POST …/restart), Remove's question and the buttons.
  // - path: the placement's path, or a function giving it, read when a call is sent.
  // - words: { stop, start, remove }, each { button, label, busy, failed }, functions giving the
  //   button's text, its aria-label and the status line's words while it runs and when refused;
  //   remove has `ask`, its question too. Only the ones built need theirs.
  // - act(busy, failed, call): runs the call (a function returning the request's promise).
  // - opts (all optional, each off by default):
  //   guard: one call at a time from these buttons, which are disabled while it runs and free
  //     again however it ends: answered, refused, or a throw from act or its words before any
  //     promise, which is thrown on (off: each press sends its call);
  //   refusal(err): what a refused call hands act instead of the hub's error;
  //   key: with guard, the placement's id: while a call of any controls with that key runs, a
  //     press here sends nothing either, so one placement drawn twice (two lists on one page, or
  //     a row drawn again while its call runs) is still sent one call at a time.
  // Returns { stop, start, remove, restart }: each builds its button. restart(w, ask): a restart
  // asks once more in place: its button calls ask(yes) with the yes button built here, which sends
  // w.body to …/restart through the same guard; w has `yes` and `body` beside the words above.
  function controls(path, words, act, opts) {
    opts = opts || {};
    const at = () => (typeof path === "function" ? path() : path);
    const built = [];
    let running = false;
    const held = () => opts.guard && (running || (opts.key !== undefined && sending.has(opts.key)));
    const run = (w, request) => {
      if (held()) return null;
      const call = opts.refusal ? () => Promise.resolve().then(request).catch((err) => { throw opts.refusal(err); }) : request;
      if (!opts.guard) return act(w.busy(), w.failed(), call);
      running = true;
      if (opts.key !== undefined) sending.add(opts.key);
      built.forEach((b) => { b.disabled = true; });
      const free = () => {
        running = false;
        if (opts.key !== undefined) sending.delete(opts.key);
        built.forEach((b) => { b.disabled = false; });
      };
      // act starts here, at once; a throw before it hands back a promise frees the buttons too.
      let done;
      try {
        done = act(w.busy(), w.failed(), call);
      } catch (err) {
        free();
        throw err;
      }
      return Promise.resolve(done).finally(free);
    };
    const button = (w, danger, onclick) => {
      const b = h("button", { type: "button", class: danger ? "danger" : null, "aria-label": w.label(), onclick }, w.button());
      built.push(b);
      return b;
    };
    const desired = (w, value) => button(w, false, () => run(w, () => M.api.patch(at(), { desired: value })));
    return {
      stop: () => desired(words.stop, "stopped"),
      start: () => desired(words.start, "running"),
      remove: () => button(words.remove, true, () => {
        if (held()) return null;
        if (!window.confirm(words.remove.ask())) return null;
        return run(words.remove, () => M.api.del(at()));
      }),
      restart: (w, ask) => button(w, false, () => {
        if (held()) return null;
        const yes = h("button", { type: "button", class: "primary", onclick: () => run(w, () => M.api.post(at() + "/restart", w.body)) }, w.yes());
        built.push(yes);
        return ask(yes);
      }),
    };
  }

  // The placements whose call runs now, by id, across every controls on the page (opts.key).
  const sending = new Set();

  // How the global list groups, remembered per viewer in this browser, under a key with the
  // viewer's id, so another account signed in on the same browser keeps its own: a list of the
  // projects or of the runners. A browser that keeps nothing groups by project.
  const groupKey = (ctx) => "maity.placements.group." + ctx.me.id;
  function storedGroup(ctx) {
    try { return window.localStorage.getItem(groupKey(ctx)) === "runner" ? "runner" : "project"; } catch { return "project"; }
  }
  function keepGroup(ctx, group) {
    try { window.localStorage.setItem(groupKey(ctx), group); } catch { /* the list still regroups */ }
  }
  // Presence and reports reach a page outside a project by no event: the global list reads again
  // as often as Runners reads its runners (js/runners.js PRESENCE_MS).
  const READ_MS = 30000;

  // The one list of running agents (the owner's decision of 2026-12-22, req-kat6251eefr4,
  // tsk-aftskyej45ma), read and drawn for the three places that show it; only what is listed
  // differs, each row has the same buttons, words and lock (controls, above):
  // - scope "project", the project's Managed agents (ctx is the project's): every placement of the
  //   project, read again on its placement events (§15.10);
  // - scope "global", /agents/placements: one's own agents' placements in `projects` (full names;
  //   the projects one reads where one of them is a member), and every agent on one's own runners
  //   (GET /runners/{id}/placements, §15.3: the runner owner's short row, without approval, reason
  //   or harness, drawn with what it carries; one in a project's list too is drawn from that full
  //   row). Grouped by project or by runner, a choice remembered per viewer; read again every
  //   READ_MS;
  // - scope "global" with `runner`, the card of one's own runner on Runners: that runner's short
  //   rows alone, read again every READ_MS.
  // opts (all optional besides scope): `credentials(projectCtx)`: for whether a placement's
  // credential was revoked (§15.6 `rejoin`), a function asked for the credentials of the agents
  // placed there only, once each ((ids) => {agentId: [credential]}): a project with many agents and
  // few placements reads few lists (tsk-d61rvjm6gteh); `title` (words, or a function giving them)
  // replaces the heading's words; `id` makes the headings' ids unique where one page holds several
  // lists; `level` is the heading's element, `h2` where the list is the page itself (the project's
  // tab), else `h3` (`h4` on a runner's card); `runners` is GET /runners as the page read it (a
  // promise), not read again here.
  async function list(ctx, opts) {
    opts = opts || {};
    const global = opts.scope === "global";
    const titleId = "placements-title" + (opts.id ? "-" + opts.id : "");
    let groupBy = !global ? null : opts.runner ? "runner" : storedGroup(ctx);
    // Gone with its page (review of #2806), as Runners' `gone`: the router disposes the page's
    // context when it leaves it. A list whose first reads answer after that starts no timer and
    // draws nothing, and a late read or tick of one that stood changes nothing either.
    let disposed = false;
    if (ctx.onDispose) ctx.onDispose(() => { disposed = true; });
    // Credentials per project, keyed by the project's context: one loader each.
    const creds = new Map();
    const credentialsFor = async (rows) => {
      if (!opts.credentials || disposed) return;
      const wanted = new Map();
      rows.forEach((e) => {
        const id = e.at && e.p.agent && e.p.agent.id;
        if (!id) return;
        if (!creds.has(e.at)) creds.set(e.at, { load: opts.credentials(e.at), asked: new Set(), got: {} });
        const c = creds.get(e.at);
        if (!c.load || c.asked.has(id)) return;
        c.asked.add(id);
        if (!wanted.has(c)) wanted.set(c, []);
        wanted.get(c).push(id);
      });
      await Promise.all([...wanted].map(async ([c, ids]) => {
        try { Object.assign(c.got, await c.load(ids)); } catch (err) { /* no rejoin offered where they are unknown */ }
      }));
    };
    const status = M.statusLine();
    // The rows drawn ({p, at, project}: `at` the project's context of a full row, null for a
    // runner's short row) and the reads that failed (by project or runner).
    let rows = [];
    let failed = new Map();
    // The runners this human owns: their placements are theirs to steer.
    // GET /runners also lists runners attached where one is an admin, so
    // only those whose owner one is count (placements.py _has_right).
    let mine = new Set();
    let ownRunners = [];
    if (opts.runner) {
      mine = new Set([opts.runner]);
      ownRunners = [{ id: opts.runner, name: null }];
    } else {
      try {
        const own = (await (opts.runners || M.api.getAll("/runners"))).items.filter((r) => r.owner_id === ctx.me.id);
        mine = new Set(own.map((r) => r.id));
        ownRunners = global ? own.filter((r) => !r.removed_at) : [];
      } catch (err) { /* no runner of one's own known */ }
      // Left while GET /runners ran: no further read is sent (review of #2806).
      if (disposed) return h("div");
    }
    // The agent profile's owner. A placement that admits a profile that is not a member yet
    // (§15.6) runs no membership to name the owner until its first pickup; only that profile's
    // owner creates such a placement, so its creator is the owner (§15.5 `created_by`). One that
    // creates its profile (`agent.id` null) has its creator for the owner, as the hub's
    // profile_owner counts it for the stop, the DELETE and `foreign` (§15.5, §15.6).
    // Not M.trust.ownAgent (tsk-kgph82yystd8): a removed agent's placement stays one's own here,
    // with its actions, and the `created_by` fallback is this list's alone.
    const owns = (at, p) => {
      const id = p.agent && p.agent.id;
      if (!id) return p.created_by === at.me.id;
      const m = at.memberById ? at.memberById[id] : null;
      if (m) return m.owner_id === at.me.id;
      return !p.proposed_by && p.created_by === at.me.id;
    };
    // `logs_hint` reaches the runner's owner only (§15.5): the hub's own word on it.
    const ownsRunner = (p) => ctx.me.kind === "human" && (mine.has(p.runner.id) || !!p.logs_hint);
    // Start and restart: the runner's side only (runner_owner_only, §15.6).
    const mayStart = (at, p) => ownsRunner(p) && (at.canAdmin || owns(at, p));
    // Waiting for consent, the inbox answers: a stop here would withdraw
    // the request and a restart approve it, unasked (§15.6, settling). A short row, another
    // owner's agent on one's runner among them, gets only what §15.6 gives the runner's owner on
    // any placement, member of the project or not: Stop (`desired: stopped` alone) and Remove
    // (DELETE). It says nothing of consent, and the runner owner's stop or DELETE withdraws a
    // pending request (§15.6, settling), so both stay.
    const pending = (p) => !!(p.approval && (p.approval.status === "pending" || p.approval.pending_change));
    const mayAct = (e) => (e.at ? e.p.active && !pending(e.p) && (ownsRunner(e.p) || owns(e.at, e.p)) : mine.has(e.p.runner.id));
    // A row asking for a restart, or waiting for the hub: a redraw from an
    // event or the periodic read waits until it is done, so neither is wiped. `busy` holds the
    // rows whose call runs, `asking` those with a restart's question open (review of #2806): a
    // full draw (Cancel, a regroup) drops every open question and clears `asking`, while a call
    // that runs stays in `busy` and keeps its lock (controls' key).
    const busy = new Set();
    const asking = new Set();
    const revoked = (e) => {
      const c = creds.get(e.at);
      const list = (c && e.p.agent && e.p.agent.id && c.got[e.p.agent.id]) || [];
      const one = list.find((x) => x.id === e.p.credential_id);
      return !!(one && one.revoked_at);
    };

    // A row's call; its buttons are held by controls' guard until it is answered. Read again
    // after a success and after a refusal alike, as the hub has it; a cancelled call says nothing.
    // busy and failed: the status line's words while it runs and when it is refused.
    async function act(p, busyWords, failedWords, call) {
      asking.delete(p.id);
      busy.add(p.id);
      status.busy(busyWords);
      let refused = null;
      try {
        await call();
      } catch (err) {
        refused = err;
      }
      busy.delete(p.id);
      await reread();
      if (!refused || refused.code === "cancelled") status.done();
      else status.fail(failedWords, refused);
    }
    const path = (e) => (e.at ? e.at.base + "/placements/" + encodeURIComponent(e.p.id) : placementPath(e.project, e.p.id));

    function actions(e) {
      if (!mayAct(e)) return null;
      const p = e.p;
      const name = e.at ? p.agent.display_name || p.agent.handle : p.agent.handle;
      // In the global list the labels and Remove's question name the project too.
      const v = { name, project: e.project };
      const row = h("div", { class: "placement-actions" });
      // A restart re-runs the agent: one more click says so. A new join is a restart
      // with `rejoin`, a reset one with `fresh_session` (§15.6): the agent starts on a fresh
      // harness session instead of resuming the last one, the clone and its branches kept.
      // Each with its words: the button, its label, the question, the yes, and the status line's.
      // Every button of the row through one controls, so one guard holds the whole row.
      const ctl = controls(path(e), {
        stop: { button: () => M.t("placements.stop"),
          label: () => (global ? M.t("placements.stop.label_in", v) : M.t("placements.stop.label", v)),
          busy: () => M.t("placements.stopping"), failed: () => M.t("placements.not_stopped") },
        start: { button: () => M.t("placements.start"), label: () => M.t("placements.start.label", v),
          busy: () => M.t("placements.starting"), failed: () => M.t("placements.not_started") },
        remove: { button: () => M.t("placements.remove"),
          label: () => (global ? M.t("placements.remove.label_in", v) : M.t("placements.remove.label", v)),
          busy: () => M.t("placements.removing"), failed: () => M.t("placements.not_removed"),
          ask: () => (global ? M.t("placements.remove.ask_in", v) : M.t("placements.remove.ask", v)) },
      }, (busyWords, failedWords, call) => act(p, busyWords, failedWords, call), { guard: true, refusal: said, key: p.id });
      const RESTARTS = {
        restart: { body: {}, button: () => M.t("placements.restart"), label: () => M.t("placements.restart.label", v),
          ask: () => M.t("placements.restart.ask", v), yes: () => M.t("placements.restart.yes"),
          busy: () => M.t("placements.restarting"), failed: () => M.t("placements.not_restarted") },
        rejoin: { body: { rejoin: true }, button: () => M.t("placements.restart_rejoin"), label: () => M.t("placements.restart_rejoin.label", v),
          ask: () => M.t("placements.restart_rejoin.ask", v), yes: () => M.t("placements.restart_rejoin.yes"),
          busy: () => M.t("placements.restarting"), failed: () => M.t("placements.not_restarted") },
        reset: { body: { fresh_session: true }, button: () => M.t("placements.reset"), label: () => M.t("placements.reset.label", v),
          ask: () => M.t("placements.reset.ask", v), yes: () => M.t("placements.reset.yes"),
          busy: () => M.t("placements.resetting"), failed: () => M.t("placements.not_reset") },
      };
      const restartWith = (kind) => ctl.restart(RESTARTS[kind], (yes) => {
        asking.add(p.id);
        const no = h("button", { type: "button", onclick: () => draw() }, M.t("placements.cancel"));
        append(clear(row), h("span", null, RESTARTS[kind].ask(), " "), yes, " ", no);
        yes.focus();
      });
      // Ended by the runner's owner or the profile's owner, who places it again on a
      // runner of their own (§15.5, §15.14): its instance stops counting toward the agent's
      // max_instances, which the start form (`runnerPart`) counts, once its credential is
      // revoked. Whoever may act on a row here may delete it (§15.6 DELETE: the runner's
      // owner with any trust, members:admin with the runner included, or the profile's
      // owner): `mayAct` above. A short row is the runner owner's: Stop and Remove only.
      const starts = !!e.at && mayStart(e.at, p);
      append(row, p.desired === "running" ? ctl.stop() : starts ? ctl.start() : null,
        starts ? [" ", restartWith("restart"), " ", restartWith("reset"), revoked(e) ? [" ", restartWith("rejoin")] : null] : null,
        " ", ctl.remove());
      return row;
    }

    // The project a row is in, where the list is grouped by runner.
    const inProject = (e) => (groupBy === "runner" ? h("span", { class: "muted placement-project" }, " ", M.t("placements.in_project", { project: e.project })) : null);

    // A runner's short row (§15.3): the agent's handle with its instance, what is wanted and the
    // state the runner last reported, as it carries them.
    function shortRow(e) {
      const p = e.p;
      const tone = p.state === "failed" ? "pill-bad" : p.state === "running" ? "pill-ok" : "pill-idle";
      return h("li", { class: "placement placement-short", "data-placement": p.id },
        h("div", { class: "placement-head" },
          h("strong", { translate: "no" }, p.agent.handle, p.instance ? h("span", { class: "member-instance muted" }, "#" + p.instance) : null),
          groupBy === "runner" ? null : h("span", { class: "muted" }, " ", M.tn("placements.on", { runner: h("strong", null, p.runner.name) })),
          inProject(e),
          p.instance ? null : h("span", { class: "muted placement-no-instance" }, " · ", M.t("placements.no_instance")),
          p.foreign ? h("span", { class: "muted" }, " · ", M.t("placements.foreign")) : null),
        h("dl", { class: "facts" },
          h("dt", null, M.t("placements.wanted")), h("dd", null, p.desired === "running" ? M.t("placements.state.running") : M.t("placements.state.stopped")),
          p.state ? [h("dt", null, M.t("placements.reported")),
            h("dd", null, h("span", { class: "placement-state pill " + tone + " state-" + p.state }, stateWords(p.state)))] : null),
        actions(e));
    }

    function fullRow(e) {
      const p = e.p;
      const at = e.at;
      return h("li", { class: "placement", "data-placement": p.id },
        h("div", { class: "placement-head" },
          // The object, not the id: before its first pickup a profile is no member here and is
          // named by the placement's display_name, not its id (review A1878 of #2085).
          // Which instance runs here, `handle#id` as the board names it (§15.5, §6.17): two
          // placements of one agent on one runner are told apart; none before the first pickup.
          p.agent.id ? M.dom.memberRef(at, p.agent, { instance: p.instance }) : h("span", null, p.agent.display_name),
          h("span", { class: "muted" }, " ", p.target
            ? M.tn("placements.on_target", { runner: h("strong", null, p.runner.name), target: p.target })
            : M.tn("placements.on", { runner: h("strong", null, p.runner.name) })),
          inProject(e),
          p.instance ? null : h("span", { class: "muted placement-no-instance" }, " · ", M.t("placements.no_instance")),
          p.foreign ? h("span", { class: "muted" }, " · ", M.t("placements.foreign")) : null),
        h("dl", { class: "facts" },
          h("dt", null, M.t("placements.runs")), h("dd", null, p.harness + (p.model ? " · " + p.model : "") + " · " + p.mode,
            p.workspace && p.workspace.clone ? [" · ", M.t("placements.clone", { clone: p.workspace.clone })] : null),
          h("dt", null, M.t("placements.wanted")), h("dd", null, p.desired === "running" ? M.t("placements.state.running") : M.t("placements.state.stopped")),
          // The generation is for the curious: folded into the reported line, muted.
          h("dt", null, M.t("placements.reported")), h("dd", null, stateLine(at, p),
            h("span", { class: "muted placement-generation" }, " · ", M.t("placements.generation", { generation: String(p.generation) }),
              p.fresh_session ? [" · ", M.t("placements.fresh_session")] : null,
              p.reported && p.reported.reported_at ? [" · ", M.t("placements.last_report", { ago: formatAgo(p.reported.reported_at, M.api.now()) })] : null)),
          finding(p)),
        actions(e),
        // The runner's owner sees how to look at it (§15.5: theirs only),
        // each command in a box of its own that scrolls, with Copy.
        p.session_hint || p.logs_hint ? h("div", { class: "placement-hints" },
          p.session_hint ? command({ name: M.t("placements.session"), region: M.t("placements.session.region"), copy: M.t("placements.session.copy") }, p.session_hint) : null,
          p.logs_hint ? command({ name: M.t("placements.logs"), region: M.t("placements.logs.region"), copy: M.t("placements.logs.copy") }, p.logs_hint) : null) : null);
    }
    const rowOf = (e) => (e.at ? fullRow(e) : shortRow(e));
    const empty = (words) => h("li", { class: "empty muted" }, words);

    // The global list's groups, each { key, title, rows, empty, err }: by project, the projects read
    // first, then those of the runners' rows; by runner, one's own runners first, then the others
    // the projects' rows name, and a project whose read failed with its error. On a runner's card,
    // that runner alone.
    const projectTitle = (full) => {
      const known = (ctx.projects || []).find((x) => x.full_name === full);
      return [known && known.name ? known.name : full, h("span", { class: "muted" }, " " + full)];
    };
    function groups() {
      const by = new Map();
      const add = (key, title, words) => { if (!by.has(key)) by.set(key, { key, title, rows: [], empty: words, err: failed.get(key) || null }); return by.get(key); };
      if (opts.runner) {
        const title = typeof opts.title === "function" ? opts.title() : opts.title;
        add(opts.runner, title, M.t("runners.placements.empty")).rows = rows;
        return [...by.values()];
      }
      if (groupBy === "project") {
        (opts.projects || []).forEach((full) => add(full, projectTitle(full), M.t("placements.own.empty")));
        rows.forEach((e) => add(e.project, projectTitle(e.project), M.t("placements.own.empty")).rows.push(e));
        return [...by.values()];
      }
      const runnerTitle = (name) => M.t("runners.placements.title", { name });
      ownRunners.forEach((r) => add(r.id, runnerTitle(r.name), M.t("runners.placements.empty")));
      rows.forEach((e) => add(e.p.runner.id, runnerTitle(e.p.runner.name), M.t("runners.placements.empty")).rows.push(e));
      (opts.projects || []).filter((full) => failed.has(full)).forEach((full) => add(full, projectTitle(full), ""));
      return [...by.values()];
    }

    // The project's list: one list under one heading, kept across draws. The global list: the
    // groups, each a section with its heading, drawn anew.
    const items = h("ul", { class: "placement-list" });
    const grouped = h("div", { class: "placement-groups" });
    function draw() {
      if (disposed) return;
      // A full draw drops every open restart question; a call that runs keeps its lock.
      asking.clear();
      if (!global) {
        append(clear(items), rows.length ? rows.map(rowOf) : empty(M.t("placements.empty")));
        return;
      }
      const all = groups();
      append(clear(grouped), all.length ? all.map((g, i) => {
        const id = titleId + "-" + i;
        return h("section", { class: opts.runner ? "placements runner-placements" : "placements", "aria-labelledby": id },
          h(opts.level || (opts.runner ? "h4" : "h3"), { id }, g.title),
          g.err ? M.errorBox(g.err) : h("ul", { class: "placement-list" }, g.rows.length ? g.rows.map(rowOf) : empty(g.empty)));
      }) : h("p", { class: "muted" }, M.t("placements.own.none")));
    }
    // Group by project or by runner: two pressed buttons in a named group, as the organisation's
    // faces (js/org.js). The buttons stay; only aria-pressed changes, so the focus stays on the
    // one pressed.
    function toggle() {
      const label = h("span", { class: "muted", id: titleId + "-group" }, M.t("placements.group.label"), " ");
      const buttons = ["project", "runner"].map((g) => h("button", { type: "button", class: "small", "data-group": g,
        "aria-pressed": groupBy === g ? "true" : "false",
        onclick: () => {
          if (groupBy === g) return;
          groupBy = g;
          keepGroup(ctx, g);
          buttons.forEach((b) => b.setAttribute("aria-pressed", b.getAttribute("data-group") === g ? "true" : "false"));
          draw();
        } },
      g === "runner" ? M.t("placements.group.runner") : M.t("placements.group.project")));
      return h("div", { class: "placement-group-by", role: "group", "aria-labelledby": label.id }, label, buttons[0], " ", buttons[1]);
    }

    // The global list's sources: the projects' contexts (members and role), each made once it
    // succeeds, and in each read their placements, one's own agents' and those on one's own
    // runners, and the short rows of each runner of one's own. A read that fails is said in its
    // group. A context that could not be made is not kept: the next read tries it again (review
    // of #2806), so a project's rows come back without reloading the page.
    const contexts = new Map();
    const contextOf = async (full) => {
      if (!contexts.has(full)) contexts.set(full, await M.projectContext(ctx, full, M.projectChatLink));
      return contexts.get(full);
    };
    async function read() {
      if (!global) return { rows: (await M.api.getAll(ctx.base + "/placements")).items.map((p) => ({ p, at: ctx, project: p.project })), failed: new Map() };
      const lost = new Map();
      const full = await Promise.all((opts.projects || []).map(async (name) => {
        try {
          const at = await contextOf(name);
          // Left while the project's context was made: its placements are not read.
          if (disposed) return [];
          return (await M.api.getAll(at.base + "/placements")).items.filter((p) => owns(at, p) || mine.has(p.runner.id))
            .map((p) => ({ p, at, project: name }));
        } catch (err) {
          lost.set(name, err);
          return [];
        }
      }));
      // Left while the projects were read: the runners' lists are not read either.
      if (disposed) return { rows: [], failed: lost };
      const short = await Promise.all(ownRunners.map((r) => M.api.getAll("/runners/" + encodeURIComponent(r.id) + "/placements").then(
        (a) => a.items.map((p) => ({ p: Object.assign({}, p, { runner: { id: r.id, name: r.name } }), at: null, project: p.project })),
        (err) => { lost.set(r.id, err); return []; })));
      // One row per placement id. Both answers come from this same read, and the short row carries
      // no time of its own to compare, so the project's full row is kept: it says more, and what
      // one may do on it is decided from it (consent, the profile's owner), never from owning the
      // runner alone. Only the projects in `projects` are read: those one reads as a member.
      const seen = new Set();
      const kept = [];
      full.flat().concat(short.flat()).forEach((e) => { if (!seen.has(e.p.id)) { seen.add(e.p.id); kept.push(e); } });
      return { rows: kept, failed: lost };
    }

    // One read at a time; an event that comes while one runs asks for one more after it, since that
    // read may have fetched the list before the change (web roll-up 3, after #1533's startup fix).
    let reading = null;
    let again = false;
    async function reread() {
      if (disposed) return Promise.resolve();
      if (reading) { again = true; return reading; }
      reading = (async () => {
        try {
          do {
            again = false;
            const got = await read();
            if (disposed) return;
            ({ rows, failed } = got);
            await credentialsFor(rows);
          } while (again && !disposed);
          // Not over a row whose call runs, nor over an open restart question.
          if (!busy.size && !asking.size) draw();
        } catch (err) {
          if (!disposed) status.fail(M.t("placements.read_failed"), err);
        } finally {
          reading = null;
          again = false;
        }
      })();
      return reading;
    }

    // Listening before the first read (review of #1533): the project's feed hands an event to the
    // listeners there are when it comes, so one that comes while the placements or their credentials
    // are read would be lost. It is kept, and the list read again once the section stands.
    let loaded = false;
    let missed = false;
    if (!global) {
      ctx.onEvents((events) => {
        if (!events.some((e) => EVENTS.test(e.kind))) return;
        if (loaded) reread(); else missed = true;
      });
    }
    const heading = () => h(opts.level || "h3", { id: titleId }, opts.title || M.t("placements.title"));
    const box = global ? h("div", { class: "placements-all" })
      : h("section", { class: "placements", "aria-labelledby": titleId });
    let first;
    try {
      first = await read();
    } catch (err) {
      if (!disposed) append(box, heading(), M.errorBox(err));
      return box;
    }
    // Left while the first reads ran: no timer, nothing drawn (review of #2806).
    if (disposed) return box;
    ({ rows, failed } = first);
    await credentialsFor(rows);
    if (disposed) return box;
    draw();
    loaded = true;
    if (missed) reread();
    if (global) {
      append(box, opts.runner ? null : toggle(), grouped, status.el);
      // A timer of this drawing (ctx.every): the router stops it when the page is left. A tick
      // while a read still runs starts none, so the periodic reads never overlap.
      ctx.every(READ_MS, () => (reading || disposed ? null : reread()));
    } else {
      append(box, heading(), h("p", { class: "muted" }, M.t("placements.hint")), items, status.el);
    }
    // A start from the page's Join an agent form lists its placement at once, not only on its event.
    sections.set(box, reread);
    return box;
  }

  // The repository as a runner names it, and the hub's match of it against a runner's advertised
  // patterns (`check_repository` in hub/src/maity_hub/placements.py: the URL without `https://`
  // and trailing slashes, Python's `fnmatch.fnmatchcase`: `*` and `?` across `/` too, `[…]` and
  // `[!…]` a set, case kept). A set is read as Python 3.12's `fnmatch.translate` reads it: split
  // at the hyphens that make ranges, a reversed range dropped, so `[z-a]` matches nothing and
  // `[!z-a]` any one character, never a set JS cannot compile. The name is read by Unicode code
  // point, as Python counts characters: `?` takes a character beyond U+FFFF whole, not half of it.
  // An advertised pattern is printable ASCII on the hub; the port reads any pattern the same way.
  const repositoryName = (url) => url.replace(/^https:\/\//, "").replace(/\/+$/, "");
  const inSet = (s) => s.replace(/[\\\]\[^-]/g, "\\$&");
  function charSet(pattern, i, j) {
    const at = (a, b) => pattern.slice(a, b).join("");
    let chunks;
    if (!pattern.slice(i, j).includes("-")) chunks = [at(i, j)];
    else {
      chunks = [];
      let k = pattern[i] === "!" ? i + 2 : i + 1;
      for (;;) {
        k = pattern.indexOf("-", k);
        if (k < 0 || k >= j) break;
        chunks.push(at(i, k));
        i = k + 1;
        k = k + 3;
      }
      const chunk = at(i, j);
      if (chunk) chunks.push(chunk);
      else chunks[chunks.length - 1] += "-";
      for (let k = chunks.length - 1; k > 0; k--) {
        const last = Array.from(chunks[k - 1]), next = Array.from(chunks[k]);
        if (last[last.length - 1].codePointAt(0) > next[0].codePointAt(0)) {
          chunks[k - 1] = last.slice(0, -1).join("") + next.slice(1).join("");
          chunks.splice(k, 1);
        }
      }
    }
    const stuff = chunks.join("-");
    if (!stuff) return "(?!)";
    if (stuff === "!") return "[\\s\\S]";
    const not = stuff[0] === "!";
    if (not) chunks[0] = chunks[0].slice(1);
    return "[" + (not ? "^" : "") + chunks.map(inSet).join("-") + "]";
  }
  // Each `*` is matched by going back only to the last `*` seen, never by a RegExp over the whole
  // pattern: a pattern of many stars against a long name stays linear in each, as on the hub
  // (4hv7 at #1567), where a backtracking RegExp took seconds. A set is tested as one character.
  const STAR = {};
  function fnmatch(name, text) {
    const pattern = Array.from(text);
    const n = pattern.length;
    const tokens = [];
    let i = 0;
    while (i < n) {
      const c = pattern[i++];
      if (c === "*") {
        if (tokens[tokens.length - 1] !== STAR) tokens.push(STAR);
      } else if (c === "?") tokens.push(() => true);
      else if (c === "[") {
        let j = i;
        if (j < n && pattern[j] === "!") j++;
        if (j < n && pattern[j] === "]") j++;
        while (j < n && pattern[j] !== "]") j++;
        if (j >= n) tokens.push((x) => x === "[");
        else {
          let one;
          try {
            one = new RegExp("^" + charSet(pattern, i, j) + "$", "u");
          } catch (e) {
            return false; // a set this port cannot read is no match; the other patterns still count
          }
          tokens.push((x) => one.test(x));
          i = j + 1;
        }
      } else tokens.push((x) => x === c);
    }
    const chars = Array.from(name);
    let p = 0, at = 0, star = -1, mark = 0;
    while (at < chars.length) {
      if (p < tokens.length && tokens[p] !== STAR && tokens[p](chars[at])) {
        p++;
        at++;
      } else if (p < tokens.length && tokens[p] === STAR) {
        star = p++;
        mark = at;
      } else if (star >= 0) {
        p = star + 1;
        at = ++mark;
      } else return false;
    }
    while (p < tokens.length && tokens[p] === STAR) p++;
    return p === tokens.length;
  }

  // Start on a runner instead of a join line: the section at the end of the one Join an agent
  // form (js/join.js, tsk-hdczmsq2r431; once a form of its own behind a menu). For a human with
  // members:admin, or a member who brings agents of their own (`startOffered`; hooks.member:
  // then only a profile of their own that is not in the project yet, §15.6 "A profile that is
  // not a member yet", tsk-at3gnzqd8svy), over the runners of their own that are attached here
  // with a live credential (§15.4, §15.6) and offer this project's repository (the hub's
  // `repository_not_offered`); none, and why, with the way to allow one, and the join line stays.
  // The form holds the agent and its place in the team; this part holds what the runner
  // advertises (§15.3) and the workspace, and is read when it is turned on. Returns null for
  // whom it is not offered, else:
  // - el: the section; on(): turned on; ready(): on, read, with a tool to start;
  // - follow(agentId, member, handle): the agent the form chose, for what it says about it;
  // - blocked(): why that agent cannot start here now (words), else null;
  // - body(): the runner's part of POST …/placements;
  //   refuse(status, err): a refusal into a status line, placement_quota with its link;
  // - reread(): read again while it is on (the panel opened anew, a placement made).
  // hooks.changed(): turned on or off, or read; the form shows and hides its fields.
  // The tools that start only on a model named in the placement: opencode without `--model`
  // runs opencode's own default, an opencode-hosted model, and the clone's conversation would go
  // to opencode's servers (docs/api.md §15.3, docs/runners.md "OpenCode (Grok)"). The form
  // offers such a tool only with the models its runner names, with no "runner's default", and
  // leaves it out where the runner names none (web/context/agents.md, the opencode model entry).
  const MODEL_NAMED = new Set(["opencode"]);

  // An outsider's own runners, none attached here (§15.4 "The runner's owner chooses its
  // projects", tsk-s80r0zyp5ya3): each live one with Attach here, which attaches it and reads
  // the part again (`again`); none paired, the way to pair one on Runners.
  async function attachOffer(ctx, again) {
    let own;
    try {
      own = (await M.api.getAll("/runners")).items.filter((r) => r.owner_id === ctx.me.id && r.credential_state === "active" && !r.removed_at);
    } catch (err) {
      return h("p", { class: "send-status failed" }, M.t("placements.new.runners_failed", { reason: err.message }));
    }
    if (!own.length) {
      return h("p", { class: "hint placement-new-none" },
        M.tn("placements.attach.none", { link: h("a", { href: "/runners" }, M.t("placements.attach.none_link")) }));
    }
    const status = M.statusLine();
    return h("div", { class: "placement-attach" },
      h("p", { class: "hint" }, M.t("placements.attach.intro")),
      h("ul", { class: "placement-attach-list" }, own.map((r) => h("li", { "data-runner": r.id }, r.name, " ",
        h("button", {
          type: "button",
          class: "small placement-attach-button",
          onclick: async (e) => {
            e.target.disabled = true;
            status.busy(M.t("placements.attach.busy"));
            try {
              await M.api.post(ctx.base + "/runners", { runner_id: r.id });
            } catch (err) {
              e.target.disabled = false;
              status.fail(M.t("placements.attach.failed"), err);
              return;
            }
            status.done();
            again();
          },
        }, M.t("placements.attach.button", { name: r.name }))))),
      status.el);
  }

  function runnerPart(ctx, hooks) {
    if (!M.placements.startOffered(ctx)) return null;
    // A member bringing their own agent, as the join form has it (js/join.js): its callers set it
    // only without members:admin (M.trust.bringing, or the Agents page's !M.trust.governs).
    const own = !!hooks.member;
    // An outsider (hooks.outsider, js/join.js): a profile of theirs not in the project yet, or
    // their agent here with trust `outside`, placed again by its id as another instance within
    // its limit (§3.1, §15.6, the ruling of 2026-11-29 Q5; review A2925). Their member or guest
    // agent kept here is not theirs to place.
    const outsider = !!hooks.outsider;
    const words = M.runnerWords;
    const id = (x) => "placement-new-" + x;
    const field = (key, label, control, hint) => h("div", { class: "field" },
      h("label", { for: id(key) }, label), control, hint ? h("p", { class: "hint", id: id(key) + "-hint" }, hint) : null);
    const select = (key) => h("select", { id: id(key) });
    const input = (key, attrs) => h("input", Object.assign({ id: id(key) }, attrs || {}));

    const offer = h("input", { type: "checkbox", id: id("on"), "aria-describedby": id("on") + "-hint" });
    // What the read brought: the fields, or a line saying why there are none.
    const box = h("div", { class: "join-runner-box" });
    // What the chosen agent means here: not in the project yet, or at its instance limit.
    const why = h("p", { class: "hint join-runner-why", role: "status", hidden: true });
    // An agent that runs already and has room: the next one is another instance (§15.5).
    const another = h("p", { class: "hint join-runner-another", role: "status", hidden: true });
    const el = h("fieldset", { class: "join-runner wide" },
      h("legend", null, M.t("placements.new.legend")),
      h("div", { class: "join-offer" }, offer, " ", h("label", { for: id("on") }, M.t("placements.new.offer"))),
      h("p", { class: "hint", id: id("on") + "-hint" }, M.t("placements.new.hint")),
      why, another, box);
    box.hidden = true;

    let fields = null;          // the controls, once one's runners were read and one offers the repository
    let current = [];           // the project's active placements, read with the runners (§15.5)
    let chosen = { id: "", member: null, handle: "" };
    let round = 0;              // each turning on reads anew; an answer after it was turned off draws nothing

    function build(runners) {
      const runner = select("runner");
      append(runner, runners.map((a) => {
        const c = a.runner.capabilities || {};
        return h("option", { value: a.runner.id }, M.t("placements.new.runner_option", { name: a.runner.name, presence: words.presenceText(a.runner),
          running: String(c.running || 0), max: String(c.max_agents || 0) }));
      }));
      runner.value = runners[0].runner.id;
      const target = select("target");
      const tool = select("tool");
      const mode = select("mode");
      const model = select("model");
      // No tool to start: said with each listed tool's reason (§15.3), not an empty choice alone.
      const noToolWhy = h("ul", { class: "placement-new-no-tool-why" });
      const noTool = h("div", { class: "hint", id: id("tool") + "-none", hidden: true }, h("p", null, M.t("placements.new.no_tool")), noToolWhy);
      // A tool left out because its runner names no model for it (MODEL_NAMED, above).
      const noModel = h("p", { class: "hint placement-new-no-model", id: id("tool") + "-no-model", hidden: true });
      const modelHint = h("p", { class: "hint", id: id("model") + "-hint", hidden: true }, M.t("placements.new.model_named"));
      // A control is described only by the hints shown now: a screen reader reads a hidden
      // element named in aria-describedby too, so a hint that does not apply is not named.
      const describe = (control, hints) => {
        const shown = hints.filter((x) => !x.hidden).map((x) => x.id).join(" ");
        if (shown) control.setAttribute("aria-describedby", shown);
        else control.removeAttribute("aria-describedby");
      };
      const caps = () => (runners.find((a) => a.runner.id === runner.value).runner.capabilities || {});
      const installed = () => (caps().harnesses || []).filter((x) => x.available !== false && (!target.value || (x.targets || []).includes(target.value)));
      const tools = () => installed().filter((x) => !MODEL_NAMED.has(x.id) || (x.models || []).length);
      const harness = () => tools().find((x) => x.id === tool.value);
      const fillModes = () => {
        const x = harness();
        const modes = x ? x.modes || [] : [];
        append(clear(mode), modes.map((m) => h("option", { value: m }, Object.hasOwn(words.MODES, m) ? words.MODES[m] : m)));
        mode.value = x && modes.includes(x.default_mode) ? x.default_mode : modes[0] || "";
        // A tool of MODEL_NAMED starts only on a model chosen here: no "runner's default", and
        // the placeholder keeps the required select empty until one is.
        const named = !!x && MODEL_NAMED.has(x.id);
        append(clear(model), h("option", { value: "" }, named ? M.t("placements.new.model_choose") : M.t("placements.new.model_default")),
          (x ? x.models || [] : []).map((m) => h("option", { value: m }, m)));
        model.required = named;
        modelHint.hidden = !named;
        describe(model, [modelHint]);
      };
      const fillTools = () => {
        const kept = tool.value;
        const list = tools();
        append(clear(tool), list.map((x) => h("option", { value: x.id }, words.toolName(x.id) + (x.version ? " " + x.version : ""))));
        tool.value = list.some((x) => x.id === kept) ? kept : list.length ? list[0].id : "";
        // Nothing to start with: the hub would refuse it (harness_not_offered).
        // An installed tool left out only for its missing model is said by noModel below, not
        // as "no tool installed" (review A2144).
        noTool.hidden = !!list.length || installed().length > 0;
        const listed = (caps().harnesses || []).filter((x) => !target.value || (x.targets || []).includes(target.value));
        const chosenRunner = runners.find((a) => a.runner.id === runner.value).runner;
        append(clear(noToolWhy), noTool.hidden ? [] : !chosenRunner.capabilities ? h("li", null, M.t("runners.caps.unreported"))
          : listed.length ? listed.filter((x) => x.available === false).map((x) => h("li", null, words.unavailableText(chosenRunner, x)))
            : h("li", null, M.t("placements.new.no_tool_listed")));
        noToolWhy.hidden = !noToolWhy.childNodes.length;
        const left = installed().filter((x) => !list.includes(x)).map((x) => words.toolName(x.id));
        noModel.hidden = !left.length;
        noModel.textContent = left.length ? M.t("placements.new.no_model", { tools: M.fmt.list(left) }) : "";
        describe(tool, [noTool, noModel]);
        fillModes();
      };
      const fillTargets = () => {
        append(clear(target), h("option", { value: "" }, M.t("placements.new.target_any")),
          (caps().targets || []).filter((x) => x.reachable !== false).map((x) => h("option", { value: x.name }, x.name)));
        fillTools();
      };
      runner.addEventListener("change", fillTargets);
      target.addEventListener("change", fillTools);
      tool.addEventListener("change", fillModes);
      const clone = input("clone", { pattern: "[a-z0-9][a-z0-9\\-]{0,62}", autocomplete: "off", "aria-describedby": id("clone") + "-hint" });
      const branch = input("branch", { autocomplete: "off" });
      // A reason is required while the project plans or is in review (§6.1).
      const needsReason = ["plan", "review"].includes(ctx.project.state);
      const reason = h("textarea", { id: id("reason"), rows: "2", required: needsReason || null });
      // Disabled while the part is off: a disabled fieldset's controls are not validated, so a
      // required reason or a clone's pattern cannot block a join line unseen.
      const set = h("fieldset", { class: "join-runner-fields" },
        field("runner", M.t("placements.new.runner"), runner),
        field("target", M.t("placements.new.target"), target),
        h("div", { class: "field" }, h("label", { for: id("tool") }, M.t("placements.new.tool")), tool, noTool, noModel),
        field("mode", M.t("placements.new.mode"), mode),
        h("div", { class: "field" }, h("label", { for: id("model") }, M.t("placements.new.model")), model, modelHint),
        field("clone", M.t("placements.new.clone"), clone, M.t("placements.new.clone_hint")),
        field("branch", M.t("placements.new.branch"), branch),
        h("div", { class: "field wide" }, h("label", { for: id("reason") },
          needsReason ? M.t("placements.new.reason_required", { state: ctx.project.state }) : M.t("placements.new.reason")), reason));
      fillTargets();
      return { set, runner, target, tool, mode, model, clone, branch, reason };
    }

    // One's runners here and the placements, read each time the part is turned on.
    async function load() {
      const mine = ++round;
      fields = null;
      const say = (node) => { if (mine === round) append(clear(box), node); };
      const repo = ctx.project && ctx.project.repository && ctx.project.repository.url;
      // An outsider reads no repository URL (§2.3): the hub decides whether it is public
      // (`repository_not_public`) and offered (`repository_not_offered`) when the start is sent.
      const outsider = M.trust.outsider(ctx);
      // A project without a repository: the hub refuses every placement, so nothing is read.
      if (!repo && !outsider) { say(h("p", { class: "hint placement-new-none" }, M.t("placements.new.no_repository"))); return; }
      say(h("p", { class: "muted", role: "status" }, M.t("placements.new.reading")));
      let runners;
      let placements;
      try {
        // With the closed ones too (§15.6 closed=true): a clone a closed placement still holds on a
        // runner is one the hub will not give a start of another member (cloneFor).
        // An outsider with no runner attached and no agent here yet reads no placements (§2.3,
        // the hub's not_found): none of theirs to count.
        const listing = M.api.getAll(ctx.base + "/placements?closed=true");
        const [attached, listed] = await Promise.all([M.api.getAll(ctx.base + "/runners"),
          outsider ? listing.catch((err) => (err && err.status === 404 ? { items: [] } : Promise.reject(err))) : listing]);
        if (mine !== round) return;
        runners = attached.items.filter((a) => a.runner.owner_id === ctx.me.id && a.runner.credential_state === "active" && !a.runner.removed_at);
        placements = listed.items;
        // The project's list names a runner's capabilities to members:admin only (§15.4); a
        // member reads what their own runners advertise from their own runner views (§15.3).
        if (runners.some((a) => !a.runner.capabilities)) {
          const views = new Map((await M.api.getAll("/runners")).items.map((r) => [r.id, r]));
          if (mine !== round) return;
          runners = runners.map((a) => (views.has(a.runner.id)
            ? Object.assign({}, a, { runner: Object.assign({}, a.runner, { capabilities: views.get(a.runner.id).capabilities }) }) : a));
        }
      } catch (err) {
        say(h("p", { class: "send-status failed" }, M.t("placements.new.runners_failed", { reason: err.message })));
        return;
      }
      if (!runners.length && outsider) {
        // An outsider attaches a runner of their own here (§15.4, tsk-s80r0zyp5ya3): no Runners
        // tab of the project is theirs, so their own paired runners are offered in place.
        say(await attachOffer(ctx, load));
        return;
      }
      if (!runners.length) {
        // The project's Runners tab and attaching a runner are members:admin's (app.js, §15.4):
        // a member is told to ask an admin, with no link to a tab they cannot open.
        say(h("p", { class: "hint placement-new-none" }, ctx.canAdmin
          ? M.tn("placements.new.none", { link: h("a", { href: ctx.link("settings", "runners") }, M.t("placements.new.none_link")) })
          : M.t("placements.new.none_member")));
        return;
      }
      const name = repo ? repositoryName(repo) : null;
      if (name) runners = runners.filter((a) => ((a.runner.capabilities || {}).repositories || []).some((p) => typeof p === "string" && fnmatch(name, p)));
      if (!runners.length) {
        say(h("p", { class: "hint placement-new-none" }, M.tn("placements.new.no_runner_offers", { repository: h("code", null, name) })));
        return;
      }
      current = placements;
      fields = build(runners);
      fields.runner.addEventListener("change", () => follow(chosen.id, chosen.member, chosen.handle));
      // The clone decides whether a start takes up a credential (carriesCredential): both lines again.
      fields.clone.addEventListener("input", () => follow(chosen.id, chosen.member, chosen.handle));
      say(fields.set);
      follow(chosen.id, chosen.member, chosen.handle);
      hooks.changed();
    }

    offer.addEventListener("change", () => {
      box.hidden = !offer.checked;
      if (offer.checked) load();
      else { round += 1; fields = null; current = []; clear(box); }
      follow(chosen.id, chosen.member, chosen.handle);
      hooks.changed();
    });

    // How many instances a member holds as the hub counts them for a new placement (§15.5): its
    // active instances, plus its active placements that hold no instance yet (no credential
    // before the first pickup), against its `max_instances` (1 when its view names none, §6.18).
    // A placement holds no instance yet when it has no credential, or when the instance its
    // credential made is not among the member's live ones (a revoked credential, waiting to
    // rejoin): the hub counts both (`instances_held`, review A1746 of #2058).
    function instancesOf(member) {
      const liveInstances = (member.instances || []).filter((i) => !i.revoked_at);
      const liveIds = new Set(liveInstances.map((i) => i.id));
      // A members:admin view names each instance's credential (review A1745 of #2058): then a
      // placement's credential among the live ones is what makes it hold a live instance; else
      // its instance id among the live ones.
      const byCredential = liveInstances.some((i) => i.credential_id);
      const liveCredentials = new Set(liveInstances.map((i) => i.credential_id).filter(Boolean));
      // Without credentials named, its instance id among the live ones; with no live instance at
      // all, no placement holds one (review A1815 of #2058).
      const holdsLive = (p) => (byCredential ? liveCredentials.has(p.credential_id) : liveIds.size > 0 && (!p.instance || liveIds.has(p.instance)));
      const mine = current.filter((p) => p.active && p.agent && p.agent.id === member.id);
      const waiting = mine.filter((p) => !p.credential_id || !holdsLive(p)).length;
      const live = liveIds.size;
      // The stored maximum, a hint: a ceiling or the owner's account override can hold the limit
      // in effect lower (§6.31). The member view does not name that one, GET …/limits does
      // (tsk-9zssa5a9fq34 reads it); until then the hub's instance_quota says it (review A1816).
      const max = member.team && Number.isInteger(member.team.max_instances) ? member.team.max_instances : 1;
      const where = [...new Set(mine.map((p) => p.runner && p.runner.name).filter(Boolean))];
      // Its credential is live when a live instance names it, else when the instance it made is.
      const isLive = (p) => (byCredential ? liveCredentials.has(p.credential_id) : !!p.instance && liveIds.has(p.instance));
      const carried = carriesCredential(member, isLive);
      return { count: live + waiting, max, where, carried, adding: carried ? 0 : 1 };
    }
    // Whether a start of `member` on the chosen runner and clone takes up a credential, as the
    // hub does (`carried_credential`, §15.5 "Carried-over credential"): the latest closed
    // placement of that (member, runner, clone) holds a credential that is live and that no
    // active placement runs. Such a start is an instance already and adds none, so it passes at
    // the limit: removing a placement and placing the agent there again (review A1815 of #2058).
    // The hub orders by the stored closing time; the list gives closed_at to the second. Closes
    // within the newest second cannot be told apart here, so when any of them would carry the
    // check is unsure: the start is let through and the hub's answer decides. The form is a hint
    // and never blocks what the hub would take (review A1816 of #2058, the lead's ruling).
    function carriesCredential(member, isLive) {
      if (!fields) return false;
      const clone = fields.clone.value.trim() || cloneFor((member && member.handle) || chosen.handle);
      const closed = current.filter((p) => !p.active && p.agent && p.agent.id === member.id && p.runner
        && p.runner.id === fields.runner.value && p.workspace && p.workspace.clone === clone);
      if (!closed.length) return false;
      const at = (p) => Date.parse(p.closed_at || 0) || 0;
      const newest = Math.max(...closed.map(at));
      const carries = (p) => !!p.credential_id && isLive(p) && !current.some((q) => q.active && q.credential_id === p.credential_id);
      return closed.filter((p) => at(p) === newest).some(carries);
    }
    // §15.6: an agent by id is an active member of the project with room under its instance
    // limit for one more (§15.5: one placement per instance, several per membership), or a
    // profile of the caller's own that is not a member yet, which the placement admits with a
    // first join's fields (the join form offers only the caller's own profiles, GET /agents).
    // A member without members:admin: only that profile of their own; an agent already here, or
    // a new profile, needs members:admin.
    const listsInstances = (m) => m.instances !== null && (!outsider || Array.isArray(m.instances));
    function blocked() {
      if (outsider && (!chosen.id || (chosen.member && chosen.member.trust !== "outside"))) return M.t("placements.new.own_only");
      if (own && !outsider) return chosen.id && !chosen.member ? null : M.t("placements.new.own_only");
      // A member that lists no instances (null: the join line's member by the hub's word; none at
      // all for an outsider: the member list gives them an outsider's keys, no instances, review
      // A2925) gives nothing to count: the hub's instance_quota answers, as the join's quota line
      // leaves it unsaid. The hub's member view of an agent always carries the list
      // (member_views.py).
      if (!chosen.id || !chosen.member || !listsInstances(chosen.member)) return null;
      const n = instancesOf(chosen.member);
      if (n.count + n.adding > n.max) return M.t("placements.new.instance_full", { name: chosen.member.display_name || chosen.member.handle, active: String(n.count), max: String(n.max) });
      return null;
    }
    // An agent that runs already, with room: what the start adds and where the others run. A
    // start that takes up a credential adds no instance, so nothing is said.
    function anotherText() {
      // Not before the placements are read: where the others run is not known until then.
      if (!fields || !chosen.member || !listsInstances(chosen.member) || blocked()) return null;
      const n = instancesOf(chosen.member);
      if (!n.count || n.carried) return null;
      const where = n.where.length ? M.t("placements.new.instance_where", { runners: M.fmt.list(n.where) }) : M.t("placements.new.instance_where_none");
      return M.t("placements.new.instance_room", { name: chosen.member.display_name || chosen.member.handle, active: String(n.count), max: String(n.max), where });
    }
    // The clone a start without one gets, as the hub picks it (§15.5 `workspace`): the handle,
    // else the first `<handle>-N` that on the chosen runner no active placement names, nor a
    // closed one of another member whose clone the runner has not reported removed (the member's
    // own closed clone is taken up again; review A1746 of #2058).
    function cloneFor(handle) {
      if (!fields || !handle) return handle;
      const holds = (p) => p.active || ((!p.agent || p.agent.id !== chosen.id)
        && !(p.workspace_outcome && p.workspace_outcome.state === "removed"));
      const taken = new Set(current.filter((p) => p.runner && p.runner.id === fields.runner.value && holds(p))
        .map((p) => p.workspace && p.workspace.clone).filter(Boolean));
      if (!taken.has(handle)) return handle;
      let n = 2;
      while (taken.has(handle + "-" + n)) n += 1;
      return handle + "-" + n;
    }
    function follow(agentId, member, handle) {
      chosen = { id: agentId || "", member: member || null, handle: handle || "" };
      const text = offer.checked ? blocked() : null;
      why.hidden = !text;
      why.textContent = text || "";
      const more = offer.checked ? anotherText() : null;
      another.hidden = !more;
      another.textContent = more || "";
      if (fields) fields.set.disabled = !offer.checked;
      // The clone the hub would give: for an agent here or a new profile's handle alike.
      const named = (member && member.handle) || chosen.handle;
      if (fields) fields.clone.setAttribute("placeholder", named ? cloneFor(named) : M.t("placements.new.clone_placeholder"));
    }

    function body() {
      const f = fields;
      const b = { runner: f.runner.value, target: f.target.value || null, harness: f.tool.value };
      if (f.mode.value) b.mode = f.mode.value;
      b.model = f.model.value || null;
      const workspace = {};
      if (f.clone.value.trim()) workspace.clone = f.clone.value.trim();
      if (f.branch.value.trim()) workspace.branch = f.branch.value.trim();
      if (Object.keys(workspace).length) b.workspace = workspace;
      if (f.reason.value.trim()) b.reason = f.reason.value.trim();
      return b;
    }
    // A refusal into the form's status line: the project's limit of placements reached by name,
    // with where a human admin raises it (§6.1 max_placements, tsk-6s5n7egy4e5r); else said(err).
    const refuse = (status, err) => {
      // The agent at its instance limit, by the hub (a start that raced another, §15.5): the
      // limit in effect and who raises it, as the form says before sending (blocked()).
      // The owner's instances across all their agents and projects (§6.31 "The owner's
      // instances"): the operator's value, which no rulebook raises.
      if (err.code === "instance_quota" && err.details && err.details.scope === "human") {
        status.fail(M.t("placements.new.failed"), { message: M.t("quota.instances_per_human", { count: err.details.count, max: err.details.limit }) });
        return;
      }
      if (err.code === "instance_quota") {
        const n = chosen.member ? instancesOf(chosen.member) : { max: 1 };
        const max = err.details && Number.isInteger(err.details.max) ? err.details.max : n.max;
        status.fail(M.t("placements.new.failed"), { message: M.t("placements.new.instance_quota", { max: String(max) }) });
        return;
      }
      if (err.code !== "placement_quota") { status.fail(M.t("placements.new.failed"), said(err)); return; }
      const d = err.details || {};
      const validLimit = (v) => Number.isInteger(v) && v >= 0;
      const limit = validLimit(d.limit) ? d.limit : (validLimit(d.max) ? d.max : null);
      status.fail(M.t("placements.new.failed"), {
        message: limit === null ? M.t("placements.new.quota_unknown") : M.t("placements.new.quota", { max: limit }),
      });
      // Settings, Members and agents is an admin's tab (app.js): a member asks an admin instead.
      append(status.el, " ", ctx.canAdmin
        ? M.tn("placements.new.quota_raise",
          { link: h("a", { href: ctx.link("settings", "members"), class: "placement-quota-link" }, M.t("placements.new.quota_link")) })
        : M.t("placements.new.quota_ask"));
    };
    return {
      el,
      on: () => offer.checked,
      ready: () => offer.checked && !!fields && !!fields.tool.value,
      // A tool that needs a model named (MODEL_NAMED) without one chosen: words, else null.
      unnamed: () => (fields && fields.model.required && !fields.model.value ? M.t("placements.new.model_missing", { tool: words.toolName(fields.tool.value) }) : null),
      first: () => (fields ? fields.runner : offer),
      model: () => (fields ? fields.model : offer),
      follow, blocked, body, refuse,
      reread: () => { if (offer.checked) load(); },
    };
  }

  // The sections drawn, each with its way to read the list again (`reread(box)`).
  const sections = new WeakMap();
  const reread = (box) => (sections.has(box) ? sections.get(box)() : Promise.resolve());
  // A human with members:admin, or a member who brings agents of their own here (§3.1, §15.6;
  // M.trust.bringing in js/trust.js: trust member, the policy's member_agents not off).
  // An outsider while the project takes outsiders' agents (`ctx.outsiderJoins`, set by
  // js/members.js `outsiderJoin` from …/contribution): on a runner of their own (§3.1 "An outsider's
  // agent on their own runner", §15.4; tsk-s80r0zyp5ya3).
  const startOffered = (ctx) => ctx.me.kind === "human" && (!!ctx.canAdmin || M.trust.bringing(ctx).memberAdds
    || (M.trust.outsider(ctx) && ctx.outsiderJoins === true));
  M.placements = { list, runnerPart, startOffered, reread, fnmatch, controls, placementPath };
})(window.Maity);
