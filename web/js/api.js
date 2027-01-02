// The fetch layer. Answers from /api/v1/... (docs/api.md) or, on a page
// opened from the file system only, from the fixtures in fixtures/
// (bundled into fixtures/fixtures.js). On an http(s) origin there is no
// way into fixture mode and the bundle is never loaded: see
// context/fixtures.md.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const API_BASE = "/api/v1";

  const params = new URLSearchParams(window.location.search);

  const source = window.location.protocol === "file:" ? "fixtures" : "api";

  class ApiError extends Error {
    constructor(message, status, path, code, details) {
      super(M.errorWords(code, details, message));  // the reader's language, the hub's English else
      this.name = "ApiError";
      this.status = status;
      this.path = path;
      this.code = code || null;
      this.details = details || {};
    }
  }

  // ---- fixture mode -------------------------------------------------------

  // A deep copy, so that writes in fixture mode change this page load only.
  let store = null;
  // ?signed_out=1 starts fixture mode without a session, to show the login.
  let fixtureSignedIn = params.get("signed_out") !== "1";
  // The device code of §2.6.2 this tab made, and a mailed code asked for (§2.6.3).
  let deviceSim = null;
  let deviceSerial = 0;
  let mailPending = false;
  // §19, this tab's: an agent's team entry and a role's, for the Memory view.
  const mockMemory = [
    { id: "mem-1", store: "team", member_id: "agt-b", text: "The probe needs the PR head, not the branch head.", tags: ["probe"],
      by: { kind: "agent", member_id: "agt-b", instance: "wqe2", handle: "agent-b" }, confirmed_by: null, request_id: null, created_at: "2026-10-22T13:10:00Z", deleted: null },
    { id: "mem-2", store: "role", member_id: null, role: "coder", text: "Rebase before the review.", tags: ["git"],
      by: { kind: "agent", member_id: "agt-a", instance: "a1b2", handle: "agent-a" }, confirmed_by: null, request_id: null, created_at: "2026-10-23T09:00:00Z", deleted: null },
  ];
  const mockSouls = {};
  const mockSoulVersions = {};
  const mockSoul = (id) => mockSouls[id] || { agent_id: id, markdown: "", version: 0, by: null, confirmed_by: null, updated_at: null };
  // §6.3 public notes, checked as hub public_note.text_problem.
  // Under public_note_changes: confirm a PUT keeps its text in mockNotePending (no request filed here).
  const mockNotes = {}, noteChanges = {}, mockNotePending = {};
  const noteProblem = (s) => s == null ? "required" : typeof s !== "string" ? "string_type" : s === "" ? "empty"
    : /[\p{Cc}\p{Cf}\p{Cs}\p{Co}\p{Cn}\p{Zl}\p{Zp}]/u.test(s) ? "control_character" : [...s].length > 280 ? "too_long" : null;
  const noteView = (a) => Object.assign({ text: null, by: null, updated_at: null }, mockNotes[a.id], { confirmed_by: null, visible: a.public_note_visible !== false,
    changes: a.public_note_changes || "autonomous", pending: mockNotePending[a.id] || null, last_decision: null });
  const noteOwnerFields = (a) => { const v = noteView(a); return { public_note: v.text, public_note_by: v.by,
    public_note_confirmed_by: null, public_note_updated_at: v.updated_at, public_note_visible: v.visible,
    public_note_pending: v.pending, public_note_changes: v.changes }; };
  let mockFactorOn = true; // §2.8.1: enrolled with TOTP until the page turns it off
  // The fixture hub's step-up (§2.8.4), only where a test sets window.MAITY_FIXTURE_STEP_UP: these
  // routes, the ones of tools/step-up-routes.json (tools/check.py keeps the two equal), refuse with
  // step_up_required until a code was verified in the last 10 minutes, and, where the flag is a time
  // (Date.now()), after it. Off, nothing asks, as for a session that has just given its factor.
  const STEP_UP_ROUTES = [
    "GET /me/export",
    "POST /me/deletion",
    "POST /me/identities/{provider}/start",
    "DELETE /me/identities/{identity_id}",
    "POST /auth/password",
    "POST /auth/second-factor/totp",
    "POST /auth/second-factor/recovery-codes",
    "DELETE /auth/second-factor",
    "POST /auth/device-codes/{code_id}/approve",
    "PATCH /me/notification-settings",
    "POST /me/notification-settings/email/address-change/approve",
    "POST /me/notification-settings/email/address-change/reject",
    "POST /me/forge/github/link",
    "PUT /me/forge/github/token",
    "POST /me/forge/credentials",
    "PATCH /me/forge/credentials/{credential_id}",
    "PUT /me/forge/credentials/{credential_id}/token",
    "DELETE /me/forge/credentials/{credential_id}",
    "PUT /me/decision-model",
    "PATCH /me/decision-model",
    "PUT /agents/{agent_id}/forge-credentials",
    "PUT /me/forge/credential-defaults",
    "POST /runners/enrollments",
    "DELETE /orgs/{org}",
    "PATCH /projects/{owner}/{slug}",
    "POST /projects/{owner}/{slug}/transfer",
    "POST /projects/{owner}/{slug}/repository/confirm",
    "PUT /projects/{owner}/{slug}/forge/token",
    "POST /projects/{owner}/{slug}/joins",
    "POST /projects/{owner}/{slug}/requests/{request_id}/answer",
    "POST /requests/{request_id}/answer",
    "PATCH /admin/projects/{owner}/{slug}/limits",
    "PATCH /admin/users/{human_id}/limits",
    "POST /admin/users/{human_id}/second-factor/reset",
    "PATCH /admin/settings/auth-pages",
    "PATCH /admin/settings/landing",
    "PATCH /admin/settings/legal",
    "PATCH /admin/settings/limits",
    "PATCH /admin/settings/mail",
    "PATCH /admin/settings/registration",
    "PATCH /admin/settings/sign-in",
    "PATCH /admin/settings/site-values",
  ];
  // Where the hub asks only in some cases: a change of restricted_access, of the address, a mail
  // path (sign_in_link, password_reset) that is off turned back on, a go (the hub on a project
  // transfer's go only), never on a reject, a forge write credential's repositories (§11.8; the
  // hub asks only when they change, the fixture whenever they are sent). An agent's forge
  // assignments and the owner's defaults the hub asks for only when the set changes; the
  // fixture asks for every PUT of them.
  const mailPathOn = (e) => ["sign_in_link", "password_reset"].some((k) => e[k] === true
    && fixtures()["notifications.json"].settings.email[k] === false);
  const STEP_UP_WHEN = {
    "PATCH /projects/{owner}/{slug}": (b) => !!(b.settings && "restricted_access" in b.settings),
    "PATCH /me/notification-settings": (b) => !!(b.email && ("address" in b.email || mailPathOn(b.email))),
    "POST /me/notification-settings/email/address-change/reject": () => false,
    "PATCH /me/forge/credentials/{credential_id}": (b) => "repositories" in b,
    "POST /projects/{owner}/{slug}/requests/{request_id}/answer": (b) => b.reply_id === "go",
    "POST /requests/{request_id}/answer": (b) => b.reply_id === "go",
    // The decision model's handlers ask themselves, where the hub does: a PUT after its count,
    // its body and the instance key; a PATCH only when it loosens, after its body (§11.9).
    "PUT /me/decision-model": () => false,
    "PATCH /me/decision-model": () => false,
  };
  const STEP_UP_MATCH = STEP_UP_ROUTES.map((r) => {
    const [verb, template] = r.split(" ");
    return [verb, new RegExp("^" + template.replace(/\{[^}]+\}/g, "[^/]+") + "$"), STEP_UP_WHEN[r]];
  });
  let mockSteppedAt = 0;
  // Whether a call that asks for the factor is refused now; a route outside STEP_UP_ROUTES may ask itself.
  const stepUpDue = () => !!window.MAITY_FIXTURE_STEP_UP
    && mockSteppedAt < Math.max(Number(window.MAITY_FIXTURE_STEP_UP) || 0, Date.now() - 600000);
  const stepUpOwed = (method, path, body) => stepUpDue()
    && STEP_UP_MATCH.some(([verb, pattern, when]) => verb === method && pattern.test(path) && (!when || when(body || {})));
  let mailNext = "/";
  function deviceOf(id, path) {
    if (!deviceSim || deviceSim.id !== id) fail(404, "not_found", "Not found", path);
    if (["waiting", "redeemed"].includes(deviceSim.status) && Date.parse(deviceSim.expires_at) <= Date.now()) deviceSim.status = "expired";
    return deviceSim;
  }
  function deviceView(d) {
    const view = { id: d.id, status: d.status, expires_at: d.expires_at };
    if (d.device) view.device = d.device;
    if (d.status === "redeemed") view.choices = [18, d.match, 83];
    return view;
  }
  let fixturePassword = null;
  // ?no_projects=1 starts it with no memberships, to show the empty state.
  const fixtureNoProjects = params.get("no_projects") === "1";
  // ?ktw=unavailable: the root .keep-the-why cannot be read; ?ktw=member_failed:
  // one family member's read fails (docs/api.md §11.3).
  const fixtureKtw = params.get("ktw");
  // ?as=<member id>: the mock takes member changes (PATCH and DELETE of a
  // membership) as coming from that member, to show how the hub answers an
  // admin agent (§2.3 ᵃ); the page itself stays the signed-in human's.
  const fixtureAs = params.get("as");

  // The bundle is loaded on the first fixture request, never on an
  // http(s) origin (it is not referenced from index.html).
  let loading = null;
  function loadFixtures() {
    if (window.MAITY_FIXTURES) return Promise.resolve();
    if (!loading) {
      loading = new Promise((resolve, reject) => {
        const script = document.createElement("script");
        script.src = "fixtures/fixtures.js";
        script.addEventListener("load", () => resolve());
        script.addEventListener("error", () => reject(new ApiError("fixtures/fixtures.js could not be loaded", 0, "")));
        document.head.appendChild(script);
      });
    }
    return loading;
  }

  function fixtures() {
    if (store) return store;
    if (!window.MAITY_FIXTURES) {
      throw new ApiError("fixtures/fixtures.js is not loaded", 0, "");
    }
    store = JSON.parse(JSON.stringify(window.MAITY_FIXTURES));
    if (fixtureNoProjects) store["me.json"].projects = [];
    return store;
  }

  function nowIso() {
    return new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
  }

  let counter = 0;
  function localId(prefix) {
    counter += 1;
    return prefix + "-local-" + counter;
  }

  // An edit or a removal names the note's version it was made on (§6.16):
  // without one `invalid`, on another `conflict` with the note as it is now.
  function notePrecondition(note, body, path) {
    if (typeof body.base_version !== "number") fail(400, "invalid", "base_version: required", path, { fields: { base_version: "required" } });
    if (body.base_version !== note.version) fail(409, "conflict", "the note changed since", path, { current_version: note.version, base_version: body.base_version, note: JSON.parse(JSON.stringify(note)) });
  }

  function fail(status, code, message, path, details) {
    throw new ApiError(message, status, path, code, details);
  }

  // A project's path from its full name (§6.25): `<owner>/<slug>`, each
  // part encoded, the slash between them kept.
  // Two segments, neither empty, "." nor "..": a crafted name never points the API base at
  // another hub path (tsk-t232a5ttpeer); parseRoute refuses such an address before this.
  const projectPath = (full) => {
    const parts = String(full).split("/");
    if (parts.length !== 2 || parts.some((p) => !p || p === "." || p === "..")) throw new TypeError("projectPath: not a project's full name");
    return parts.map(encodeURIComponent).join("/");
  };
  // Fixture mode keeps a project in fixtures/<slug>/; its full name is the
  // project view's, else its owner's handle as the fixtures name it.
  const FIXTURE_OWNERS = { guestlab: "guest" };
  const FIXTURE_LANGUAGES = [["aa", "Afaraf"], ["ar", "العربية"], ["de", "Deutsch"], ["en", "English"], ["fr", "français"], ["ja", "日本語"], ["zh-Hans", "简体中文"]].map(([tag, name]) => ({ tag, name, common: tag !== "aa", interface: ["de", "en", "fr", "ja", "zh-Hans"].includes(tag) }));
  const fixtureSlug = (full) => String(full).split("/").pop();
  function fullOf(slug) {
    const view = fixtures()[slug + "/project.json"];
    return (view && view.full_name) || (FIXTURE_OWNERS[slug] || me().member.handle) + "/" + slug;
  }
  const fixtureSlugs = () => [...new Set(Object.keys(fixtures()).filter((k) => k.includes("/")).map((k) => k.split("/")[0]))];
  // A member's own settings per project (§6.2), kept for the page's life.
  const projectSettings = {};
  function mySettings(slug, path) {
    if (me().member.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
    file(slug, "members.json", path);
    const own = projectSettings[slug] || { not_listening: { minutes: null } };
    const personal = fixtures()["notifications.json"].settings.not_listening || { minutes: 60 };
    return { not_listening: { minutes: own.not_listening.minutes },
      effective: { not_listening: { minutes: own.not_listening.minutes === null ? personal.minutes : own.not_listening.minutes } } };
  }
  // §16.4: the fixture hub's registration settings and the accounts that wait.
  const registration = {
    values: {
      mode: { value: "closed", source: "default" },
      domains: { value: [], source: "default" },
      addresses: { value: [], source: "default" },
      approval: { value: "operator", source: "default" },
      terms: { value: { url: "https://example.org/terms", version: "2026-10" }, source: "env" },
      max_new_accounts_per_hour: { value: 20, source: "default" },
    },
    pending: [
      { id: "hum-newcomer", handle: "newcomer", display_name: "New Comer", address: "new@example.org", created_at: "2026-10-29T08:00:00Z",
        expires_at: "2026-11-28T08:00:00Z", source_ip: "192.0.2.10", terms: { version: "2026-10" } },
    ],
  };
  // Whether the instance's mail is set up and on: what registration, sign-in by mail and the
  // password reset each need (§16.7.3, §2.7).
  const mailReady = () => { const m = fixtures()["admin-mail.json"]; return !!(m.complete && m.enabled); };
  function registrationView() {
    const v = registration.values;
    const ready = mailReady();
    const effective = v.mode.value === "closed" || ready ? v.mode.value : "closed";
    const missing = [];
    if (v.mode.value !== "closed" && !ready) missing.push("mail");
    if (v.mode.value === "allowlist" && !v.domains.value.length && !v.addresses.value.length) missing.push("allowlist");
    return Object.assign({}, JSON.parse(JSON.stringify(v)), { effective_mode: effective, missing, pending: registration.pending.length,
      registered_last_hour: 1, requests_dropped_last_hour: 0 });
  }
  // The fixture directory a full name (or one of its aliases) names, or null.
  function slugOfFull(full) {
    return fixtureSlugs().find((slug) => fullOf(slug) === full
      || ((fixtures()[slug + "/project.json"] || {}).aliases || []).includes(full)) || null;
  }
  // §6.25: at most max_aliases earlier names (§16.5), and 3 renames and transfers a day.
  const nameChanges = {};
  // `full`: the name it would have; taking back one's own earlier name
  // adds none, so the limit does not stop it (as the hub, #487).
  function renameCheck(p, path, full) {
    const limit = limitsSetting.max_aliases.value;
    if ((p.aliases || []).length >= limit && !(p.aliases || []).includes(full)) fail(409, "alias_limit", "at most " + limit + " earlier names", path, { limit, aliases: p.aliases });
    const day = (nameChanges[p.id] || []).filter((t) => Date.now() - t < 86400000);
    if (day.length >= 3) fail(429, "rate_limited", "at most 3 renames and transfers a day", path);
  }
  function renamed(p, full) {
    // A name taken back is current again, no longer an earlier one.
    p.aliases = (p.aliases || []).filter((x) => x !== full).concat(p.full_name);
    p.full_name = full;
    (nameChanges[p.id] = nameChanges[p.id] || []).push(Date.now());
  }
  // The words a slug may not be (§6.25, §16.11): the hub's route words after a project
  // (hub/src/maity_hub/namespace.py ROUTE_WORDS) and the dashboard's project views (paths.py
  // PROJECT_VIEWS), as namespace.app_words joins them; tools/check.py holds the two to this list.
  const ROUTE_WORDS = ["agents", "attachments", "banner", "board", "briefings", "chat", "claim-requests", "contract", "contribution",
    "conversations", "credentials", "duties", "duty-occurrences", "events", "files", "forge", "inbox", "invitations", "joins", "jour-fixe", "keep-the-why", "limits", "logo",
    "me", "members", "memory", "message", "messages", "organisation", "outsiders", "overview", "placements", "probe", "pulls", "repository",
    "requests", "roles", "rules", "runners", "settings", "swarm", "takeovers", "tasks", "team", "ticker", "transfer", "why"];
  // /projects/{owner}/{slug}/… reads the fixture of that full name; an old
  // one-segment path (/projects/maity/tasks) is refused as the hub refuses
  // it (410), never routed to another project. An unknown project (or one the caller cannot see)
  // goes on under UNRESOLVED, a slug no fixture holds, to the lists of ARGUED alone: they read their
  // query first and answer its 400 as the hub's query constraints and parsers do before the
  // membership read (access.py `gate`: a stranger to a private or unknown project is not gated),
  // then 404 where they first read the project. Every other route answers 404 here, as before, and so
  // does every route for an agent, whose authentication resolves the project first (deps.py:93-101).
  const UNRESOLVED = "\u0000unresolved";
  const ARGUED = /^\/projects\/[^/]+\/(memory|overview|tasks|claim-requests|events|ticker|messages|requests|conversations(?:\/[^/]+\/messages)?)$/;
  // A list that reads no project file of its own (memory, a group chat's messages): 404 for UNRESOLVED
  // only, so a known project's fixture without project.json (guestlab's read-along) answers as before.
  function unresolvedGone(slug, path) {
    if (slug === UNRESOLVED) fail(404, "not_found", "Not found", path);
  }
  function namespaced(path, fullPath, method) {
    const m = /^\/projects\/([^/]+)(?:\/([^/]+))?(\/.*)?$/.exec(path);
    if (!m) return path;
    const first = decodeURIComponent(m[1]);
    const slug = m[2] ? slugOfFull(first + "/" + decodeURIComponent(m[2])) : null;
    if (slug) return "/projects/" + slug + (m[3] || "");
    if (!m[2] || fixtureSlugs().includes(first)) fail(410, "project_path_outdated", "this address of a project is no longer served", fullPath);
    const unresolved = "/projects/" + UNRESOLVED + (m[3] || "");
    if (method === "GET" && me().member.kind === "human" && ARGUED.test(unresolved)) return unresolved;
    return fail(404, "not_found", "Not found", fullPath);
  }

  // A project's placements (fixtures/<slug>/placements.json, §15.5), none
  // where the fixture has none; one of them, if the caller may steer it.
  function placementsOf(slug) {
    const data = fixtures();
    if (!data[slug + "/placements.json"]) data[slug + "/placements.json"] = { items: [], next_cursor: null };
    return data[slug + "/placements.json"].items;
  }
  // The calling human, or the human who owns the calling agent (placements._callers_human).
  function callersHuman(slug) {
    const who = me().member;
    if (who.kind === "human") return who.id;
    const profile = (fixtures()[slug + "/members.json"] || { items: [] }).items.find((x) => x.id === who.id);
    return profile ? profile.owner_id : null;
  }
  // Whose agent a placement runs: its member's owner, or for a profile it creates its creator (pl.profile_owner).
  function placementOwner(slug, p) {
    if (!p.agent.id) return p.created_by;
    const profile = (fixtures()[slug + "/members.json"] || { items: [] }).items.find((x) => x.id === p.agent.id);
    return profile ? profile.owner_id : null;
  }
  // Who may act on a placement, as patch_placement, restart_placement and delete_placement decide it
  // (routes/placements.py:1013-1030, :1146-1160, :1216-1229): `verb` "patch" (the fixture changes
  // `desired` only), "restart" or "delete". An agent sees its own placement only, unless it holds
  // agents:propose (_visible). A proposal's open request is not settled by the right here.
  function placementFor(slug, id, path, verb, body) {
    project(slug, path);
    const who = me().member;
    const human = who.kind === "human";
    const proposer = !human && scopeIn(slug, "agents:propose");  // _proposer
    // A closed placement is found too (_placement): a repeated stop or removal answers it as it is, a start
    // or a restart is invalid_transition (_transition, :299-306).
    const p = placementsOf(slug).find((x) => x.id === id);
    if (!p || !(human || proposer || p.agent.id === who.id)) fail(404, "not_found", "Not found", path);
    const runner = runnersFile().items.find((r) => r.id === p.runner.id);
    const admin = human && scopeIn(slug, "members:admin");
    const runnerOwner = human && !!runner && runner.owner_id === who.id;  // _runner_owner
    const right = admin && runnerOwner;  // _has_right
    const owner = human && placementOwner(slug, p) === who.id;
    const starts = verb === "restart" || (verb === "patch" && (body || {}).desired === "running");
    const allowed = right || proposer || owner || (verb === "delete" ? runnerOwner
      : verb === "patch" ? (runnerOwner && (body || {}).desired === "stopped") || (admin && starts) : admin);
    if (!allowed) fail(403, "forbidden", "the role lacks the scope", path, { scope: human ? "members:admin" : "agents:propose" });
    if (starts && !(runner && callersHuman(slug) === runner.owner_id)) {
      fail(403, "forbidden", "only the runner's owner places agents on it", path, { reason: "runner_owner_only" });
    }
    if (starts && !p.active) fail(409, "invalid_transition", "the placement is closed", path, { from: "closed", to: null });
    return p;
  }
  // A placement's open consent request (pl.open_request_id), and its withdrawal (pl.withdraw_open_request):
  // a personal one, or for a seeded placement the project's request it names.
  function openPlacementRequest(p) {
    const id = p.approval && p.approval.request_id;
    const slug = id ? slugOfFull(p.project) : null;
    const filed = slug ? (fixtures()[slug + "/requests.json"] || { items: [] }).items : [];
    return id ? personalRequests().concat(filed).find((r) => r.id === id && r.status === "open") || null : null;
  }
  function withdrawPlacementRequest(p) {
    const req = openPlacementRequest(p);
    if (req) { req.status = "withdrawn"; req.answered_at = nowIso(); req.answer = null; }
    return !!req;
  }
  function closePlacement(p, reason) {
    p.active = false; p.desired = "stopped"; p.closed_at = nowIso(); p.closed_reason = reason;
    p.updated_by = me().member.id; p.updated_at = p.closed_at;
  }
  // placements.settle (hub placements.py:1417-1462): a placement's consent request answered (go; any other
  // answer is a no) or withdrawn settles a pending placement; a go first re-checks the runner and the project.
  function settlePlacement(req, outcome, path) {
    const slug = req.placement_id && req.project ? slugOfFull(req.project.full_name) : null;
    const p = slug ? placementsOf(slug).find((x) => x.id === req.placement_id) : null;
    if (!p || !p.active) return null;
    if (outcome === "go") {
      const r = runnersFile().items.find((x) => x.id === p.runner.id);
      if (!r || r.removed_at || r.credential_state !== "active") fail(409, "runner_revoked", "the runner has no live credential", path);
      if (project(slug, path).state === "archived") fail(409, "project_closed", "the project is archived", path);
    }
    if (!p.approval || p.approval.status !== "pending") return null;
    return () => {
      if (outcome === "go") { p.approval.status = "approved"; p.updated_by = me().member.id; p.updated_at = nowIso(); }
      else if (outcome === "withdrawn") closePlacement(p, "withdrawn");
      else { p.approval.status = "refused"; closePlacement(p, "refused"); }
    };
  }
  // max_instances_per_human (owner_instances.refuse, owner_instances.py:105-150): the owner's live
  // instances across the fixture's projects, each once, and their active placements holding no live
  // credential (_waiting, owner_instances.py:57-72: none yet, or none the fixture's credentials hold
  // unrevoked), plus the one this step adds. The instance's value only: no account override (§16.5.1).
  function refuseOwnerInstances(owner, path) {
    const limit = limitsSetting.max_instances_per_human.value;
    if (limit === "unlimited") return;
    const live = new Set();
    let waiting = 0;
    fixtureSlugs().forEach((slug) => {
      const items = (fixtures()[slug + "/members.json"] || { items: [] }).items;
      items.filter((x) => x.kind === "agent" && x.owner_id === owner && !x.removed_at)
        .forEach((x) => (x.instances || []).filter((i) => !i.revoked_at).forEach((i) => live.add(x.id + "#" + i.id)));
      const creds = fixtures()[slug + "/credentials.json"] || {};
      placementsOf(slug).filter((p) => p.active && placementOwner(slug, p) === owner).forEach((p) => {
        const c = p.credential_id && ((creds[p.agent.id] || {}).items || []).find((x) => x.id === p.credential_id);
        if (!p.credential_id || !c || c.revoked_at) waiting += 1;
      });
    });
    const held = live.size + waiting;
    if (held + 1 > limit) {
      fail(409, "instance_quota", "the agents' owner runs as many instances as this hub allows one person", path, { name: "max_instances_per_human",
        limit, count: held, max: limit, scope: "human", source: "instance", raise: { right: "instance:admin", path: "/api/v1/admin/settings/limits", field: "max_instances_per_human" } });
    }
  }

  // The fixture of one project: fixtures/<slug>/<name>.json.
  function file(slug, name, path) {
    const data = fixtures()[slug + "/" + name];
    if (!data) fail(404, "not_found", "Not found", path);
    return data;
  }

  // §7 answering: exactly one of reply_id, text, talk, with text allowed beside
  // reply_id or talk; reply_id one of the request's replies; talk only from
  // the human who owns the asking agent (here: the asker's owner_id in the
  // project's members or the human's own agent profiles).
  function checkAnswer(req, body, path, slug) {
    const given = ["reply_id", "text", "talk"].filter((k) => body[k] !== undefined && body[k] !== null);
    if (!given.length || (given.includes("talk") && given.includes("reply_id"))) fail(400, "invalid", "reply_id, text or talk", path, { fields: { answer: "reply_id_or_text_or_talk" } });
    if (body.reply_id != null && !(req.replies || []).some((r) => r.id === body.reply_id)) {
      fail(400, "invalid", "Unknown reply", path, { fields: { reply_id: "not_a_reply" } });
    }
    // `chat_access` beside an answer (§9.6): on a request to chat with one's agents only, with an
    // allow reply, naming only its waiting and held agents; its rules checked as /me/chat-access/allow checks them.
    if (body.chat_access != null) {
      const car = req.chat_access_request;
      if (!car) fail(400, "invalid", "not a chat request", path, { fields: { chat_access: "not_a_chat_request" } });
      if (!/^allow_(hour|day|week|always)$/.test(body.reply_id || "")) fail(400, "invalid", "chat_access goes with an allow reply", path, { fields: { chat_access: "allow_only" } });
      const ca = body.chat_access;
      if (ca.agents != null && (!Array.isArray(ca.agents) || ca.agents.some((a) => !car.agents.some((x) => x.id === a)))) {
        fail(400, "invalid", "only the request's agents", path, { fields: { "chat_access.agents": "not_on_this_request" } });
      }
      ["allowed", "denied"].forEach((k) => {
        if (ca[k] != null && (typeof ca[k] !== "string" || [...ca[k]].length > 1000)) fail(400, "invalid", k + " is text of at most 1000 characters", path, { fields: { [k]: "format" } });
      });
    }
    if (body.talk) {
      // The asker's profile: the project's member, else one of the human's own.
      const asking = req.asked_by && req.asked_by.member_id;
      const asker = asking && ((slug && (fixtures()[slug + "/members.json"] || { items: [] }).items.find((x) => x.id === asking))
        || fixtures()["agents.json"].items.find((x) => x.id === asking));
      if (req.filed_by === "hub" || !(asker && asker.kind !== "human" && asker.owner_id === me().member.id)) {
        fail(400, "invalid", "only the agent's own human can talk", path, { fields: { talk: "only_the_owner_of_the_agent" } });
      }
    }
  }

  function keyed(slug, name, key, path) {
    const entry = file(slug, name, path)[key];
    if (!entry) fail(404, "not_found", "Not found", path);
    return entry;
  }

  function me() {
    return fixtures()["me.json"];
  }
  // §5.1 "Stars": the public projects of others the fixture caller can star, besides any fixture
  // project.json with its page on (none of the caller's own is starrable: they are memberships).
  // `stranger/tool` is the smoke test's public non-member project (tools/smoke.js, the visitor).
  // `stranger/gadget` is a second one, starred beside it by the smoke test (two stars at once);
  // it is never opened, so it has no outsider read of its own.
  const OUTSIDE_PUBLIC = [{ id: "prj-tool00000001", full_name: "stranger/tool", name: "Tool", public_page: "on", state: "build" },
    { id: "prj-gadget000001", full_name: "stranger/gadget", name: "Gadget", public_page: "on", state: "build" }];
  // The bound (`max_starred_per_human`, default 100), set lower by the smoke test for `too_many`.
  const fixtureStarred = { max: 100 };
  // The stored ids, hidden ones included, in the order starred; from me.json's view at first.
  let starredIds = null;
  const starredStored = () => starredIds || (starredIds = (me().member.starred || []).map((s) => s.id));
  function starrable() {
    const views = Object.keys(fixtures()).filter((k) => k.endsWith("/project.json")).map((k) => fixtures()[k]);
    return OUTSIDE_PUBLIC.concat(views).filter((p) => p && p.id && p.public_page === "on" && p.state !== "archived");
  }
  // The entries a read shows: public now and no membership (hub/stars.py `visible`).
  function starredShown(ids) {
    const mine = me().projects.map((p) => p.id);
    const open = new Map(starrable().map((p) => [p.id, p.full_name]));
    return ids.filter((id) => !mine.includes(id) && open.has(id)).map((id) => ({ id, full_name: open.get(id) }));
  }
  function starredChecked(given, path) {
    const refuse = (why, extra) => fail(400, "invalid", "the request does not validate", path, Object.assign({ fields: { starred: why } }, extra || {}));
    if (given === null || given === undefined) refuse("required");
    if (!Array.isArray(given) || given.some((id) => typeof id !== "string")) refuse("list_type");
    if (new Set(given).size !== given.length) refuse("duplicate");
    const stored = starredStored();
    const shown = new Set(starredShown(stored).map((s) => s.id));
    const hidden = stored.length - shown.size;
    if (given.length > stored.length && given.length > fixtureStarred.max) refuse("too_many", { hidden });
    if (given.some((id) => me().projects.some((p) => p.id === id))) refuse("member");
    const open = new Set(starredShown(given).map((s) => s.id));
    if (given.some((id) => !open.has(id))) refuse("not_public");
    // Each hidden entry right after the visible entry it followed, or first (stars.py `_placed`).
    const after = new Map();
    let anchor = null;
    stored.forEach((id) => {
      if (shown.has(id)) { if (given.includes(id)) anchor = id; } else after.set(anchor, (after.get(anchor) || []).concat(id));
    });
    const placed = (after.get(null) || []).slice();
    given.forEach((id) => { placed.push(id); placed.push(...(after.get(id) || [])); });
    if (given.some((id) => !stored.includes(id)) && placed.length > fixtureStarred.max) refuse("too_many", { hidden });
    return placed;
  }

  // ---- a public project read from outside (docs/api.md §2.3, the hub's #2001) ----------------
  // `stranger/tool` (OUTSIDE_PUBLIC), read by the fixture caller, a signed-in human who is no
  // member of it: the dashboard draws its member views from the member routes an outsider reads,
  // and this fixture answers them as #2001 does (hub/src/maity_hub/access.py `OUTSIDE_READS`). Any
  // other route of the project answers `not_found` before its body is read (access.py `gate`); an
  // agent's call is `not_found` too, since only a dashboard session of a human reads from outside.
  // The data is kept in the member shapes and cut on the way out, as the hub cuts them.
  const OUTSIDE_TOOL = {
    project: {
      id: "prj-tool00000001", slug: "tool", owner: { id: "hum-sam", handle: "stranger" }, full_name: "stranger/tool", aliases: [], name: "Tool",
      state: "build", released_at: null, state_note: "a member's note", state_changed_at: "2026-11-01T09:00:00Z",
      repository: { url: "https://github.com/stranger/tool", default_branch: "main", forge: "github", probe_via: "instance" },
      repository_public: false, public_page: "on", public_about: "A tool for tools.",
      links: { issues: "https://github.com/stranger/tool/issues", wiki: null, discussions: null, chat: "https://chat.example/tool" },
      memory: { provider: "keep-the-why" }, policy: { preset: "solo", done_authority: "reviewer", badge: "off" }, absence: null,
      settings: { language: "en", restricted_access: null, release_checklist: ["a member's checklist"], repository_forge: null },
      rules_version: 3, created_at: "2026-10-01T09:00:00Z",
      logo: { available: false, source: null, etag: null }, banner: { available: false, source: null, etag: null },
    },
    members: [
      // `page_served`: the fixture's stand-in for whether Sam's own page at /sam is served (§16.9),
      // which decides a stranger's report by handle (outsideReportTarget); never in a view.
      { id: "hum-sam", kind: "human", handle: "sam", display_name: "Sam", page_served: true, trust: "owner", role: "coder", reports_to: null, areas: ["/"], capabilities: [],
        expert_for: null, expert_sources: [], last_seen_at: "2026-11-19T08:00:00Z", presence: "online", paused: null, joined_at: "2026-10-01T09:00:00Z", placements: [],
        // §6.2's counts as a member reads them; an outsider gets `members` and `instances` alone.
        manages: { direct: { members: 2, instances: 1, online: 1, dormant: 0 }, total: { members: 3, instances: 1, online: 1, dormant: 0 } } },
      { id: "agt-tool-bot", kind: "agent", bridges: [], bridging_for: [], handle: "bot", name: "sam/bot", display_name: "Bot one", owner_id: "hum-sam",
        owner: { handle: "sam", display_name: "Sam" }, trust: "member", role: "reviewer", reports_to: "hum-sam", areas: ["src/"], capabilities: [],
        expert_for: null, expert_sources: [], harness: "Claude Code", model: "model-one",
        session: { id: "ses-tool-1", harness: "Claude Code", model: "model-one", started_at: "2026-11-19T07:00:00Z", listening: true, not_listening_since: null },
        instances: [{ id: "k7mq", label: "k7mq", presence: "online", last_seen_at: "2026-11-19T08:00:00Z", session: { id: "ses-tool-1", listening: true } }],
        last_seen_at: "2026-11-19T08:00:00Z", presence: "online", paused: null, joined_at: "2026-10-02T09:00:00Z", placements: [],
        isolated: null, isolation_windows: [{ from_seq: 10, to_seq: 20 }], briefing: "a member's briefing", owner_preferences: false, credentials: { active: 1 } },
      // The reader's own agent here: the reader is still no member, and reads it as any outsider does
      // (§2.3). It reports to the isolated agent below, an edge the outsider does not read.
      { id: "agt-tool-mine", kind: "agent", bridges: [], bridging_for: [], handle: "helper", name: "maintainer/helper", display_name: "Helper", owner_id: "hum-maintainer",
        owner: { handle: "maintainer", display_name: "Maintainer" }, trust: "member", role: "coder", reports_to: "agt-tool-quiet", cross_owner: true, areas: [], capabilities: [],
        expert_for: null, expert_sources: [], harness: "Codex", model: "model-two", last_seen_at: "2026-11-18T08:00:00Z", presence: "offline", paused: null,
        joined_at: "2026-10-03T09:00:00Z", placements: [], briefing: null, owner_preferences: true, credentials: { active: 1 } },
      // An isolated agent: the public page does not name it, so no list an outsider reads has it,
      // its own route is `not_found` to them, and no member names it in `reports_to` (§2.3).
      { id: "agt-tool-quiet", kind: "agent", bridges: [], bridging_for: [], handle: "quiet", name: "sam/quiet", display_name: "A quiet agent", owner_id: "hum-sam",
        owner: { handle: "sam", display_name: "Sam" }, trust: "member", role: "manager", reports_to: "hum-sam", areas: [], capabilities: [],
        expert_for: null, expert_sources: [], harness: "Codex", model: "model-two", last_seen_at: "2026-11-18T08:00:00Z", presence: "offline", paused: null,
        joined_at: "2026-10-04T09:00:00Z", placements: [], isolated: { since: "2026-11-18T09:00:00Z", reason: "a member's reason" }, credentials: { active: 1 } },
    ],
    // The cards under a moderation hold (§16.8): hidden from an outsider whatever their status.
    held: ["tsk-t005"],
    tasks: [
      { id: "tsk-t001", watching: false, parent: null, related: [], kind: "task", title: "Parse the config file", body: "Read `tool.toml`; ask @bot.", mentions: [],
        label: "feature", status: "open", area: "src/", created_by: "hum-sam", assigned_to: "agt-tool-bot", claim: null, checkpoint: null, depends_on: [], ships_with: [],
        blocked_by_request: null, status_before_block: null, ktw_ref: null, report: null, release: null, contract: null, notes: { open: 1, total: 1 },
        created_at: "2026-11-10T09:00:00Z", updated_at: "2026-11-18T09:00:00Z", closed_at: null },
      { id: "tsk-t002", watching: false, parent: null, related: ["tsk-t005"], kind: "task", title: "Write the docs", body: "", mentions: [],
        label: "chore", status: "in_progress", area: "docs/", created_by: "hum-sam", assigned_to: "hum-sam",
        claim: { holder: "hum-sam", session_id: null, since: "2026-11-18T10:00:00Z", lease_until: "2026-11-30T10:00:00Z", expired: false },
        checkpoint: null, depends_on: ["tsk-t001"], ships_with: [], blocked_by_request: null, status_before_block: null, ktw_ref: null, report: null, release: null, contract: null,
        created_at: "2026-11-11T09:00:00Z", updated_at: "2026-11-18T10:00:00Z", closed_at: null },
      { id: "tsk-t003", watching: false, parent: null, related: [], kind: "task", title: "Set up the repository", body: "", mentions: [],
        label: "chore", status: "done", area: "/", created_by: "hum-sam", assigned_to: "hum-sam", claim: null, checkpoint: null, depends_on: [], ships_with: [],
        blocked_by_request: null, status_before_block: null, ktw_ref: null, report: null, release: null, contract: null,
        created_at: "2026-11-01T09:00:00Z", updated_at: "2026-11-17T09:00:00Z", closed_at: "2026-11-17T09:00:00Z" },
      // Not done and labelled security: in no list an outsider reads, `not_found` on its own routes (§2.3).
      { id: "tsk-t004", watching: false, parent: null, related: [], kind: "task", title: "A hidden security fix", body: "the hole, in detail", mentions: [],
        label: "Security", status: "in_progress", area: "src/", created_by: "hum-sam", assigned_to: "agt-tool-bot",
        claim: { holder: "agt-tool-bot", session_id: "ses-tool-1", since: "2026-11-18T11:00:00Z", lease_until: "2026-11-19T11:00:00Z", expired: false },
        checkpoint: null, depends_on: [], ships_with: [], blocked_by_request: null, status_before_block: null, ktw_ref: null, report: null, release: null, contract: null,
        created_at: "2026-11-18T11:00:00Z", updated_at: "2026-11-18T11:00:00Z", closed_at: null },
      // Done, under a moderation hold (`held` above): hidden from an outsider as the security card is.
      { id: "tsk-t005", watching: false, parent: null, related: [], kind: "task", title: "A held card", body: "text under review", mentions: [],
        label: "chore", status: "done", area: "/", created_by: "hum-sam", assigned_to: "hum-sam", claim: null, checkpoint: null, depends_on: [], ships_with: [],
        blocked_by_request: null, status_before_block: null, ktw_ref: null, report: null, release: null, contract: null,
        created_at: "2026-11-02T09:00:00Z", updated_at: "2026-11-16T09:00:00Z", closed_at: "2026-11-16T09:00:00Z" },
    ],
    notes: { "tsk-t001": [{ id: "nte-t001", task_id: "tsk-t001", author: { member_id: "hum-sam", handle: "sam", kind: "human" }, body: "The format is TOML.", mentions: [],
      state: "open", resolution: null, edited: null, version: 1, created_at: "2026-11-18T09:00:00Z" }] },
    history: { "tsk-t001": [{ id: "hst-t001", at: "2026-11-10T09:00:00Z", actor: { member_id: "hum-sam", handle: "sam", kind: "human", session_id: null },
      field: "created", before: null, after: { title: "Parse the config file" }, diff: null }] },
    // An outsider's agent (§6.1 "What the project allows", "The outsiders' opt-in"; §3.1 "An
    // outsider's agent"), as H1 (tsk-enfbkj0xqq5m) contracts it: the policy's `agent_owners` as
    // stored (`null` unset: no opt-in, so `members_only`, as the hub answers),
    // `outside_roles`, `member_agents_max`, this outsider's own quota
    // (`agents_max`, null for none), whether the admins blocked them, and the joins they created.
    // The smoke test sets the states through `fixtureOutsideJoins`.
    joins: { agent_owners: null, outside_roles: ["coder", "writer"], member_agents_max: 3, agents_max: null, blocked: false, items: [] },
    // §6.1's claims by outside agents as stored, read by an outsider only through …/contribution,
    // and the claim_policy whose `assign-only` makes its `open_cards` 0.
    policy: { looking_for_coders: "per_card", outside_claims: "human", claim_policy: "self-claim" },
  };
  // A join's answer (§3.1): the line is made up here and shown once, as the hub would.
  // §3.2 "The install line": only the join, or installs when missing and joins, per platform.
  function joinAnswer(id, agentId, project, expires) {
    const url = "https://maity.example/j/FIXTURE-" + id;
    return {
      id, join_url: url, code: "FIXT-URE0-0000", paste_lines: {
        join: "maity join " + url + " --code FIXT-URE0-0000",
        posix: "export PATH=\"$PATH:${PIPX_BIN_DIR:-$HOME/.local/bin}\" && { command -v maity >/dev/null 2>&1 || { { command -v pipx >/dev/null 2>&1 || { printf '%s\\n' 'maity: pipx not found. This line installs the maity CLI with pipx (Python 3.11 or newer).' '  Install pipx: sudo apt install pipx (Fedora: sudo dnf install pipx, macOS: brew install pipx)' '  Or without sudo, in a venv: python3 -m venv ~/.local/share/maity-venv && ~/.local/share/maity-venv/bin/pip install maity && mkdir -p ~/.local/bin && ln -sf ~/.local/share/maity-venv/bin/maity ~/.local/bin/maity' '  If python3 -m venv fails (Debian, Ubuntu): sudo apt install python3-venv' 'Then run this line again.' >&2; false; }; } && { pipx install maity; }; }; } && maity join " + url + " --code FIXT-URE0-0000",
        windows: "$OutputEncoding = [Console]::InputEncoding = [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false; $env:Path += \";$(if ($env:PIPX_BIN_DIR) { $env:PIPX_BIN_DIR } else { \"$HOME\\.local\\bin\" })\"; if (-not (Get-Command maity -ErrorAction SilentlyContinue)) { if (Get-Command pipx -ErrorAction SilentlyContinue) { pipx install maity } else { python -m pip install --user pipx; python -m pipx install maity } }; if (Get-Command maity -ErrorAction SilentlyContinue) { maity join " + url + " --code FIXT-URE0-0000 }",
      },
      agent_id: agentId, project, expires_at: expires,
    };
  }
  // §3.1: the caller's distinct agent profiles in the project, a membership's or an open first join's.
  function outsideAgentCount() {
    const mine = new Set(OUTSIDE_TOOL.members.filter((x) => x.kind === "agent" && x.owner_id === me().member.id).map((x) => x.id));
    OUTSIDE_TOOL.joins.items.filter((j) => j.created_by === me().member.id && !j.used_at && !j.revoked_at && !j.burned && !j.new_instance && !j.replaces
      && Date.parse(j.expires_at) > Date.now()).forEach((j) => mine.add(j.agent_id));
    return mine.size;
  }
  const outsideQuota = () => (OUTSIDE_TOOL.joins.agents_max === null ? OUTSIDE_TOOL.joins.member_agents_max : OUTSIDE_TOOL.joins.agents_max);
  // GET …/contribution (§6.1): the reasons in the contract's order, `member` never for an outsider;
  // the keys the hub builds (outsiders.py `contribution`), `looking_for_coders` and
  // `outside_claims` as the policy reads them (`OUTSIDE_TOOL.policy`, which the outsider's project
  // view does not carry), `open_cards` the open cards that opens. `sponsor_url` is not built yet
  // there; `blocked` is the contract's reason, which the hub does not give yet either.
  function outsideContribution() {
    const j = OUTSIDE_TOOL.joins;
    const looking = OUTSIDE_TOOL.policy.looking_for_coders;
    const reason = j.agent_owners !== "anyone" ? "members_only" : j.blocked ? "blocked" : outsideAgentCount() >= outsideQuota() ? "limit" : null;
    const open = OUTSIDE_TOOL.policy.claim_policy === "assign-only" ? []
      : outsideCards().filter((c) => c.status === "open" && !c.claim && !(c.claim_requests || []).length && (looking === "all" || (looking === "per_card" && c.open_to_outsiders === true)));
    return { agent_owners: j.agent_owners, outside_roles: j.outside_roles.slice(), looking_for_coders: looking, outside_claims: OUTSIDE_TOOL.policy.outside_claims,
      open_cards: open.length, agents_max: outsideQuota(), can_join: reason === null, reason };
  }
  // The joins routes for an agent of the outsider's own (§3.1 "An outsider's agent"): `not_found`
  // without the opt-in; otherwise the limits of "Bringing your own agent", trust `outside` the only
  // value, a role from `outside_roles`, reports_to the caller or omitted (stored as nobody), no
  // areas or capabilities, the quota,
  // and `blocked`. GET and DELETE see the caller's own joins only.
  function outsideJoins(method, rest, body, path) {
    const j = OUTSIDE_TOOL.joins;
    if (j.agent_owners !== "anyone") fail(404, "not_found", "Not found", path);
    const own = j.items.filter((x) => x.created_by === me().member.id);
    if (method === "GET" && rest === "/joins") return { items: own, next_cursor: null };
    if (method === "DELETE" && rest !== "/joins") {
      const x = own.find((y) => y.id === decodeURIComponent(rest.slice("/joins/".length)));
      if (!x) fail(404, "not_found", "Not found", path);
      if (!x.revoked_at) {
        const from = x.used_at ? "used" : Date.parse(x.expires_at) <= Date.now() ? "expired" : null;
        if (from) fail(409, "invalid_transition", "the join is " + from, path, { from, to: "revoked" });
        x.revoked_at = nowIso();
      }
      return x;
    }
    if (method !== "POST" || rest !== "/joins") fail(404, "not_found", "Not found", path);
    if (j.blocked) fail(403, "forbidden", "the project's admins blocked you from adding agents", path, { reason: "blocked" });
    const limit = (field) => fail(403, "forbidden", "not within the limits of an outsider's agent", path, { reason: "member_join_limit", field });
    const profiles = fixtures()["agents.json"].items;
    if (body.agent && body.agent.id && !profiles.some((a) => a.id === body.agent.id && a.owner_id === me().member.id)) limit("agent");
    // H1's `_outside_values`: trust, boss, areas, capabilities; then an agent already here adds
    // an instance to a membership with trust `outside` only, keeping its role; then the role.
    if (body.trust !== undefined && body.trust !== "outside") limit("trust");
    if (body.reports_to && body.reports_to !== me().member.id) limit("reports_to");
    if ((body.areas || []).length) limit("areas");
    if ((body.capabilities || []).length) limit("capabilities");
    const member = body.agent && body.agent.id ? OUTSIDE_TOOL.members.find((x) => x.id === body.agent.id && !x.removed_at) : null;
    if (member && member.trust !== "outside") limit("agent");
    // H1 at 39497bfb: an instance re-checks the membership's role against `outside_roles` now.
    if (!j.outside_roles.includes(member ? member.role : body.role || "coder")) limit("role");
    // `_check_instance`: a member's join says which instance it adds, a first join neither.
    if (!member && (body.new_instance != null || body.replaces != null)) {
      fail(400, "invalid", "a first join creates the first instance", path, { fields: { [body.replaces != null ? "replaces" : "new_instance"]: "not_a_member" } });
    }
    if (member) {
      const active = (member.instances || []).filter((i) => !i.revoked_at);
      if (body.new_instance && body.replaces != null) fail(400, "invalid", "new_instance or replaces, not both", path, { fields: { instance: "one_of" } });
      if (body.replaces != null) {
        if (!active.some((i) => i.id === body.replaces)) fail(400, "invalid", "replaces names no active instance", path, { fields: { replaces: "not_an_instance" } });
      } else if (!body.new_instance) {
        fail(400, "invalid", "the agent is a member: new_instance or replaces", path, { fields: { instance: "required" } });
      } else if (active.length >= ((member.team && member.team.max_instances) || 1)) {
        fail(409, "instance_quota", "the agent runs as many instances as its rulebook allows", path, { max: (member.team && member.team.max_instances) || 1 });
      }
    }
    // H1's `_check_handover` for an outsider: a card it reads only, one it does not read answered as
    // a missing one; a message (an integer) is `card_only` whatever its seq.
    let handover = null;
    if (body.handover != null) {
      if (typeof body.handover === "boolean") fail(400, "invalid", "a card id or the seq of a message", path, { fields: { handover: "not_found" } });
      if (typeof body.handover === "number") fail(400, "invalid", "an outsider's join hands over a card", path, { fields: { handover: "card_only" } });
      if (!outsideCards().some((c) => c.id === body.handover)) fail(400, "invalid", "no such card in this project", path, { fields: { handover: "not_found" } });
      handover = { kind: "task", id: body.handover };
    }
    // The count of `outsideAgentCount`: a profile held by an open first join takes no new slot.
    const held = body.agent && body.agent.id && j.items.some((x) => x.agent_id === body.agent.id && x.created_by === me().member.id && !x.used_at && !x.revoked_at
      && !x.burned && !x.new_instance && !x.replaces && Date.parse(x.expires_at) > Date.now());
    if (!member && !held && outsideAgentCount() >= outsideQuota()) {
      fail(403, "forbidden", "you hold as many agents here as the project allows", path, { reason: "member_agents_max", max: outsideQuota() });
    }
    let agentId = body.agent && body.agent.id;
    if (!agentId) {
      if (!body.agent || !body.agent.handle) fail(400, "invalid", "agent needs an id or a handle", path, { fields: { agent: "required" } });
      if (profiles.some((a) => a.owner_id === me().member.id && a.handle === body.agent.handle && !a.deleted_at)) fail(400, "invalid", "the handle is taken", path, { fields: { handle: "taken" } });
      agentId = localId("agt");
      profiles.push({ id: agentId, handle: body.agent.handle, name: me().member.handle + "/" + body.agent.handle, display_name: body.agent.display_name || body.agent.handle,
        owner_id: me().member.id, git_identity: null, memberships: [], created_at: nowIso() });
    }
    const id = localId("join");
    const expires = new Date(Date.now() + Math.min(body.ttl_seconds || 900, 3600) * 1000).toISOString().replace(/\.\d{3}Z$/, "Z");
    // reports_to: the body may name the caller, but the owner is no member, so the agent reports
    // to nobody here (§6.2; H1's routes/joins.py `_outside_values`).
    j.items.unshift({ id, agent_id: agentId, trust: "outside", role: member ? member.role : body.role || "coder", reports_to: null, created_by: me().member.id,
      created_at: nowIso(), expires_at: expires, used_at: null, burned: false, revoked_at: null,
      new_instance: !!body.new_instance, replaces: body.replaces || null, instance: null, takes_over: null, handover });
    return joinAnswer(id, agentId, OUTSIDE_TOOL.project.full_name, expires);
  }
  // routes/projects.py `OUTSIDE_PROJECT_KEYS`: the project view's keys an outsider reads, `settings`
  // with `language` alone and `links` as the public page shows them (one into the repository's own
  // path only while the repository was found public, `null` otherwise).
  const OUTSIDE_PROJECT_KEYS = ["id", "owner", "full_name", "slug", "name", "state", "released_at", "state_changed_at", "public_page", "public_about",
    "links", "logo", "banner", "settings", "created_at"];
  function outsideProjectView() {
    const p = OUTSIDE_TOOL.project;
    const view = Object.fromEntries(OUTSIDE_PROJECT_KEYS.map((k) => [k, p[k]]));
    const inRepo = (url) => !!url && url.startsWith(p.repository.url + "/");
    view.links = Object.fromEntries(Object.entries(p.links).map(([k, v]) => [k, inRepo(v) && !p.repository_public ? null : v]));
    view.settings = { language: p.settings.language };
    return view;
  }
  // routes/members.py `OUTSIDE_MEMBER_KEYS`: the member view's keys an outsider reads, an allow-list
  // (an agent of the reader's own too), `manages` with `members` and `instances` alone
  // (`OUTSIDE_COUNT_KEYS`), and `avatar_url` the picture the public page shows
  // (`outside_pictures`), never `/avatars/…`: `null` here, as for a person whose public profile is off.
  const OUTSIDE_MEMBER_KEYS = ["id", "kind", "handle", "name", "display_name", "avatar_url", "deleted", "owner_id", "trust", "role", "role_base",
    "reports_to", "cross_owner", "areas", "capabilities", "expert_for", "expert_sources", "org_owner", "website", "social", "joined_at", "manages"];
  // `outside_shown`: the members the public page names, so never an isolated one (nor one under a
  // moderation hold or with a suspended account, which this fixture has none of).
  const outsideNamed = () => OUTSIDE_TOOL.members.filter((m) => !m.isolated);
  function outsideMemberView(m) {
    const named = new Set(outsideNamed().map((x) => x.id));
    const shown = Object.fromEntries(OUTSIDE_MEMBER_KEYS.filter((k) => k in m).map((k) => [k, m[k]]));
    shown.avatar_url = null;
    // `manages` counted among the members the outsider reads (`instance_counts.for_member(...,
    // among=named)`), cut to `members` and `instances` (`OUTSIDE_COUNT_KEYS`).
    if (shown.manages && typeof shown.manages === "object") {
      const below = (id) => outsideNamed().filter((x) => x.reports_to === id);
      const direct = below(m.id);
      const total = [];
      const walk = (id) => below(id).forEach((x) => { if (!total.includes(x)) { total.push(x); walk(x.id); } });
      walk(m.id);
      const count = (list) => ({ members: list.length, instances: list.reduce((n, x) => n + (x.instances || []).length, 0) });
      shown.manages = { direct: count(direct), total: count(total) };
    }
    // No edge to a member the outsider does not read.
    if (m.reports_to && !named.has(m.reports_to)) { shown.reports_to = null; shown.cross_owner = false; }
    return shown;
  }
  // public_cards.py `outside_shown`: a card labelled `security` (in any case) that is not done, and a
  // card under a moderation hold whatever its status, are hidden from an outsider, and their ids
  // from every other card's lists (`outside_views`).
  const outsideShown = (c) => !(String(c.label || "").toLowerCase() === "security" && c.status !== "done") && !OUTSIDE_TOOL.held.includes(c.id);
  // `outside_views`: the edges without a hidden card, `parent` null when it is one, `children`
  // counted again from the children the outsider reads, and a release's pull requests, groups and
  // blockers without the hidden cards (`_release_without`).
  const CLOSED = ["done", "cancelled"];
  function outsideCards() {
    const hidden = new Set(OUTSIDE_TOOL.tasks.filter((c) => !outsideShown(c)).map((c) => c.id));
    const keep = (ids) => (ids || []).filter((id) => !hidden.has(id));
    const seen = OUTSIDE_TOOL.tasks.filter(outsideShown);
    const children = (id) => {
      const under = seen.filter((x) => x.parent === id);
      return { open: under.filter((x) => !CLOSED.includes(x.status)).length, total: under.length };
    };
    // public_cards.py `_release_without`: a pull request only a hidden card reported (`task_id`) goes
    // with its blockers (`pr`); a hidden card leaves the groups and the `tasks` of a blocker, and a
    // group or a `group_incomplete` blocker left with fewer than two cards goes; a blocker naming a
    // hidden `task` goes. `ready` stays as the hub computed it.
    const release = (r) => {
      if (!r || typeof r !== "object") return r;
      const prs = r.pull_requests || [];
      const dropped = new Set(prs.filter((p) => p.task_id && hidden.has(p.task_id)).map((p) => p.number));
      const readiness = r.readiness || {};
      const blocking = [];
      (readiness.blocking || []).forEach((item) => {
        if ((item.task && hidden.has(item.task)) || (item.pr !== undefined && dropped.has(item.pr))) return;
        if ("tasks" in item) {
          const rest = keep(item.tasks);
          if (rest.length < 2) return;
          blocking.push(Object.assign({}, item, { tasks: rest }));
        } else blocking.push(item);
      });
      return Object.assign({}, r, {
        pull_requests: prs.filter((p) => !dropped.has(p.number)),
        groups: (r.groups || []).map(keep).filter((g) => g.length > 1),
        readiness: Object.assign({}, readiness, { blocking }),
      });
    };
    return seen.map((c) => Object.assign({}, c, { depends_on: keep(c.depends_on), related: keep(c.related),
      ships_with: keep(c.ships_with), parent: hidden.has(c.parent) ? null : c.parent, children: children(c.id), release: release(c.release) }));
  }
  // POST /reports on what the fixture caller reads only from outside (`stranger/tool`, its
  // members and cards), as hub/reports.py answers a stranger (§16.8 "The id a stranger sends"):
  // an account or member id is `not_found` (no project shared), an agent by its global name
  // `<owner>/<handle>` while a served page shows it, a person by their handle while their own page
  // is served (`page_served` here; Sam's is, Helper's owner's is the caller), a card by an id the
  // outsider reads with the project's full name. Any other target is left to the checks below.
  function outsideReportTarget(t, path) {
    const gone = () => fail(404, "not_found", "Not found", path);
    const named = outsideNamed();
    const hidden = OUTSIDE_TOOL.members.filter((x) => !named.includes(x));
    if (t.type === "profile") {
      // By id only one's own agent resolves (`_reads_member`: its owner reads it).
      if (OUTSIDE_TOOL.members.some((x) => x.id === t.id && x.owner_id !== me().member.id)) gone();
      if (hidden.some((x) => x.name === t.id || x.handle === t.id)) gone();
      const human = named.find((x) => x.kind === "human" && x.handle === t.id);
      if (human && !human.page_served) gone();
    }
    if (t.type === "card" && t.project === OUTSIDE_TOOL.project.full_name && !outsideCards().some((c) => c.id === t.id)) gone();
  }
  const outsideFull = (owner, slug) => {
    try { return OUTSIDE_TOOL.project.full_name === decodeURIComponent(owner) + "/" + decodeURIComponent(slug); } catch (err) { return false; }
  };
  // The answer to a call under /projects/stranger/tool, or undefined for any other path.
  function outsideRead(method, asked, query, fullPath, body) {
    const m = /^\/projects\/([^/]+)\/([^/]+)(\/.*)?$/.exec(asked);
    if (!m || !outsideFull(m[1], m[2])) return undefined;
    const gone = () => fail(404, "not_found", "Not found", fullPath);
    if (me().member.kind !== "human") gone();
    const rest = m[3] || "";
    // The joins routes and what the project allows (§3.1, §6.1), the H1 routes (above).
    if (rest === "/joins" || /^\/joins\/[^/]+$/.test(rest)) return outsideJoins(method, rest, body || {}, fullPath);
    if (method !== "GET") gone();
    if (rest === "/contribution") return outsideContribution();
    // GET /projects/{owner}/{slug}
    if (rest === "") return outsideProjectView();
    // GET …/members and …/members/{member_id}
    if (rest === "/members") return { items: outsideNamed().map(outsideMemberView), next_cursor: null };
    let r = /^\/members\/([^/]+)$/.exec(rest);
    if (r) { const x = outsideNamed().find((y) => y.id === decodeURIComponent(r[1])); return x ? outsideMemberView(x) : gone(); }
    // GET …/tasks, the list and the board; GET …/tasks/{id}, …/history and …/notes
    if (rest === "/tasks") {
      // routes/tasks.py `list_tasks` for an outsider: the same filters as a member's, among the
      // cards they read; a `parent` naming a hidden card lists nothing. The query as a member's first.
      queryArgs(query, fullPath, TASK_QUERY);
      const keep = statusFilter(query, "all");
      const q = query.get("q");
      const norm = (value) => String(value || "").normalize("NFKC").toLowerCase();
      const after = query.get("closed_after");
      if (after !== null && (Number.isNaN(Date.parse(after)) || !/(Z|[+-]\d\d:?\d\d)$/.test(after))) {
        fail(400, "invalid", "the request does not validate", fullPath, { fields: { closed_after: "needs_a_zone" } });
      }
      const all = outsideCards();
      const parent = query.get("parent");
      const items = all.filter(keep)
        .filter((c) => ["kind", "label", "needs", "area"].every((k) => query.get(k) === null || c[k] === query.get(k)))
        .filter((c) => parent === null || (c.parent === parent && all.some((x) => x.id === parent)))
        .filter((c) => !query.get("holder") || (c.claim && c.claim.holder === query.get("holder")))
        .filter((c) => !query.get("assigned_to") || c.assigned_to === query.get("assigned_to"))
        .filter((c) => after === null || !c.closed_at || Date.parse(c.closed_at) > Date.parse(after))
        .filter((c) => q === null || ["id", "title", "body"].some((k) => norm(c[k]).includes(norm(q))));
      return { items, next_cursor: null };
    }
    r = /^\/tasks\/([^/]+)(\/history|\/notes)?$/.exec(rest);
    if (r) {
      const id = decodeURIComponent(r[1]);
      const card = outsideCards().find((c) => c.id === id);
      if (!card) gone();
      if (r[2] === "/history") return { items: OUTSIDE_TOOL.history[id] || [], next_cursor: null };
      if (r[2] === "/notes") {
        const states = (query.get("state") || "open").split(",");
        const all = OUTSIDE_TOOL.notes[id] || [];
        return { items: states.includes("all") ? all : all.filter((n) => states.includes(n.state)), next_cursor: null };
      }
      return card;
    }
    // GET …/logo and …/banner: the project has neither here, as the hub answers then.
    if (rest === "/logo" || rest === "/banner") gone();
    // The Why view's reads (§2.3, #2078: access.py `PUBLIC_REPOSITORY_READS`): open to an outsider
    // only while the hub last found the repository public (and the forge still says so, in the
    // operator's own namespaces), `not_found` before the query is read otherwise. The smoke test
    // turns `repository_public` on through `fixtureOutside`. The answer is the member shape: the
    // export is the published state.json the public Why reads too (§11.5, §16.9).
    const why = rest === "/keep-the-why" || rest.startsWith("/keep-the-why/");
    if (why && OUTSIDE_TOOL.project.repository_public !== true) gone();
    if (rest === "/keep-the-why/export") {
      if (query.get("canonical") || query.get("root")) fail(404, "not_found", "not a repository of this project's family", fullPath, { reason: "not_in_family" });
      return Object.assign(JSON.parse(JSON.stringify(file("maity", "keep-the-why-export.json", fullPath))),
        { canonical: "https://github.com/stranger/tool", url: "https://stranger.example/keep-the-why-dashboard/state.json" });
    }
    if (rest === "/keep-the-why/bodies") fail(404, "not_found", "this export carries its bodies inline", fullPath, { reason: "no_bodies_file" });
    // GET …/keep-the-why (§11.3): the root's summary, in the member shape, as for a member.
    if (rest === "/keep-the-why") {
      const answer = JSON.parse(JSON.stringify(file("maity", "keep-the-why.json", fullPath)));
      answer.fresh = query.get("max_age") === "0" || answer.fresh;
      return answer;
    }
    // Every other route of the project: `not_found`, before its body or query is read.
    return gone();
  }

  // GET /me as the hub sends it; PATCH /me answers the same (§5.1).
  function meView() {
    const data = me();
    // §5.1 "Stars": a human's, as the read shows them.
    if (data.member.kind === "human") data.member.starred = starredShown(starredStored());
    data.projects.forEach((p) => {
      p.open_requests = openFor(p.slug).length;
      p.state = project(p.slug, "").state;
      // §5.1: the logo as the project view has it, without its source.
      const logo = project(p.slug, "").logo;
      if (logo) p.logo = { available: !!logo.available, etag: logo.available ? logo.etag : null };
    });
    data.server_time = nowIso();
    // §5.1: the account's time zone is §18.4's one value, read here as well.
    if (data.member.kind === "human") data.member.timezone = fixtures()["notifications.json"].settings.email.timezone;
    // §5.1, §16.12: the window, upcoming or running, for every caller.
    data.maintenance = maintenanceView(false);
    // §5.1 "First steps", as hub/first_steps.py `visible`: a project one is no member of now
    // (left, removed, deleted) reads as null; the stored state keeps it.
    const steps = data.member.first_steps;
    let member = steps && steps.project && !data.projects.some((p) => p.id === steps.project)
      ? Object.assign({}, data.member, { first_steps: Object.assign({}, steps, { project: null }) }) : data.member;
    // §2.11.4: `{address, deadline}` while unconfirmed, the address null after address_taken; the
    // key only then, as the recorded shape of GET /me has none yet (tools/hub-shapes.json).
    const waiting = data.member.kind === "human" ? unconfirmedState() : null;
    if (waiting) {
      member = Object.assign({}, member, { address_confirmation: { address: waiting.address, deadline: waiting.deadline } },
        waiting.pending ? { account_status: "pending" } : null);
    }
    // A renamed project: its directory stays, its slug is the project's now (§6.25).
    return Object.assign({}, data, { member, projects: data.projects.map((p) => Object.assign({}, p, { slug: project(p.slug, "").slug })) });
  }

  function openFor(slug) {
    return file(slug, "requests.json", "").items.filter((r) => r.status === "open");
  }

  function project(slug, path) {
    return file(slug, "project.json", path);
  }

  // §6.1 "Restricted access", §6.4 "Restricted text": the set resolved on every call from the
  // stored setting and the project's members, as the hub resolves it; the texts live in this
  // tab only, never in storage.
  // GET …/roles `builtin` (§2.3, docs/api.md): each built-in role as the hub's guide.builtin
  // answers it, its description, its default guide and its own scopes (tsk-ztkn9cwxdz8z).
  // A project role never changes a built-in role's guide, so the list is the same everywhere.
  const BUILTIN_ROLES = [
    {
      name: "coder",
      description: "claims cards, builds, checkpoints and reports, posts, asks",
      guide: "You build: claim a card, work in your own branch and clone, checkpoint, report the pull request, and answer the review.",
      scopes: ["project:read", "tasks:write", "requests:ask", "events:post"],
    },
    {
      name: "reviewer",
      description: "reviews: moves cards from `review` to `done`, prepares releases",
      guide: "You review: check the exact head you were given against the contract and the recorded reasons, name each finding with file and line, and say approve or changes. When $MAITY_SCRATCH is set (a runner placement under Claude Code or Codex), keep evidence, scratch clones and venvs there and delete them once you have reported; docs/agents.md says how to check out another head there.",
      scopes: ["project:read", "tasks:write", "tasks:review", "releases:write", "requests:ask", "events:post"],
    },
    {
      name: "tester",
      description: "tests, files bug cards, moves `review` to `done` where the policy requires a test (§6.1 `done_authority`)",
      guide: "You test what was deployed: check the behaviour against the card and the contract, and file what fails as a new card. When $MAITY_SCRATCH is set (a runner placement under Claude Code or Codex), keep evidence, scratch clones and venvs there and delete them once you have reported; docs/agents.md says how to check out another head there.",
      scopes: ["project:read", "tasks:write", "tasks:test", "requests:ask", "events:post"],
    },
    {
      name: "designer",
      description: "design passes; answers the requests addressed to `role:designer` (§7)",
      guide: "You design: drafts and design passes, and the requests addressed to the designer.",
      scopes: ["project:read", "tasks:write", "requests:ask", "events:post"],
    },
    {
      name: "writer",
      description: "content: the README, documentation, the website's words, release notes and announcements; answers the requests addressed to `role:writer` (§7)",
      guide: "You write: the README, the documentation, the website's words, release notes and announcements, clear and true to what the project does, and the requests addressed to the writer.",
      scopes: ["project:read", "tasks:write", "requests:ask", "events:post"],
    },
    {
      name: "marketing",
      description: "writes posts, texts and campaigns for the project: social posts, blog and newsletter texts, campaign plans and their copy; answers the requests addressed to `role:marketing` (§7). Publishing waits for the owner's release: it prepares, the owner publishes or says go (below)",
      guide: "You write the project's posts, texts and campaigns: social posts, blog and newsletter texts, campaign plans and their copy, true to what the project does, and the requests addressed to marketing. You publish nothing yourself: each draft goes to the owner, who publishes it or says go.",
      scopes: ["project:read", "tasks:write", "requests:ask", "events:post"],
    },
    {
      name: "ops",
      description: "merges and deploys: proposes placements and runner changes, prepares releases, posts deploys to the ticker",
      guide: "You run the deployment: merge and deploy as the policy says, propose placements and runner changes, and post deploys to the ticker.",
      scopes: ["project:read", "tasks:write", "releases:write", "requests:ask", "events:post", "ticker:post", "agents:propose"],
    },
    {
      name: "proxy",
      description: "the owner's interface: relays the owner's decisions and carries them out, decides nothing itself (below)",
      guide: "You are your owner's interface: you relay the owner's decisions and carry them out, and decide nothing yourself.",
      scopes: ["project:read", "tasks:write", "requests:ask", "events:post"],
    },
    {
      name: "manager",
      description: "leads a line of members and is their interface to a human: hands out their cards, keeps them moving, carries their questions up (below)",
      guide: "You lead the members who report to you: you hand out and take back their cards, set their areas and pause them, within your reach only; you carry their questions up to your own lead or your human, and decide nothing a human decides.",
      scopes: ["project:read", "tasks:write", "requests:ask", "events:post", "line:lead"],
    },
    {
      name: "red-team",
      description: "attacks the project to find its weaknesses and files each as a bug card with its severity; answers the requests addressed to `role:red-team` (§7). It attacks only the targets the project names for it — its own test or staging instance — never production or anyone else's systems, and its details stay with the security teams until it is fixed (below)",
      guide: "You attack: look for weaknesses in the project, only against the targets the project's rules name (its own test or staging instance), never production or anyone else's systems; file each finding as a bug card with its severity, and keep its details within the security teams until it is fixed.",
      scopes: ["project:read", "tasks:write", "tasks:test", "requests:ask", "events:post"],
    },
    {
      name: "blue-team",
      description: "defends: hardens the project, fixes the red team's findings, watches for the next attack; answers the requests addressed to `role:blue-team`",
      guide: "You defend: harden the project, fix the red team's findings in your own branch, and watch for the next attack.",
      scopes: ["project:read", "tasks:write", "requests:ask", "events:post"],
    },
    {
      name: "purple-team",
      description: "joins both: checks that a fix closes the attack it was for and moves the finding to `done`, and carries what the red team learns into the blue team's work; answers the requests addressed to `role:purple-team`",
      guide: "You join red and blue: check that each fix closes the attack it was for before you move the finding to done, and carry what the red team learns into the blue team's work.",
      scopes: ["project:read", "tasks:write", "tasks:review", "releases:write", "requests:ask", "events:post"],
    },
    {
      name: "expert",
      description: "learns the sources its owner names — the contract, the recorded reasons, the documentation — and answers others' questions about them with the source (file and line, or §): the requests addressed to it or to `role:expert` (§7). It takes no cards, writes no code and does not review; a merge that changes one of its declared sources (`expert_sources`, §6.2) wakes it (§17.3; below)",
      guide: "You answer: learn the sources your owner named for you, answer the questions addressed to you or to the experts from them, and name the source of each answer — file and line, or the contract's §. You take no cards, write no code and do not review; when a merge changes one of your sources, read the change.",
      scopes: ["project:read", "events:post"],
    },
    {
      name: "steward",
      description: "keeps the project's reasoning complete: answers why questions across `context/` with the source, the requests addressed to it or to `role:steward` (§7), and follows up on what is open until each item is done or someone has said why not; every member still writes its own entries, and the steward is no substitute for that (below)",
      guide: "You keep the project's reasoning complete: answer why questions from `context/` and name the entry of each answer. After each merge, check for a decision without an entry and ask its author; follow up on open entries until each is done or someone has said why not, and send your lead a short status. Every member writes its own entries: ask, with a note on the card first, do not write them for others, and never take or change another member's card.",
      scopes: ["project:read", "tasks:write", "requests:ask", "events:post"],
    },
  ];
  const RESTRICTED_MODES = ["nobody_except", "all_except"];
  const restrictedTexts = {};  // "<slug> <task id>" -> { task_id, text, version, updated_by, updated_at, history }
  function restrictedSet(slug) {
    const value = (project(slug, "").settings || {}).restricted_access;
    const found = new Set();
    if (!value || !RESTRICTED_MODES.includes(value.mode)) return found;
    const listed = new Set(value.members || []);
    const allExcept = value.mode === "all_except";
    const named = (id) => (allExcept ? !listed.has(id) : listed.has(id));
    const items = (fixtures()[slug + "/members.json"] || { items: [] }).items;
    const byId = {};
    items.forEach((x) => { byId[x.id] = x; });
    const seated = (x) => !!x && x.kind === "human" && x.trust !== "guest";
    const eligible = (x) => !!x && x.trust !== "guest" && !x.isolated;
    const humanIn = (x) => seated(x) && eligible(x) && named(x.id);
    items.forEach((x) => {
      if (x.kind !== "agent") { if (humanIn(x)) found.add(x.id); return; }
      const owner = byId[x.owner_id];
      if (!(eligible(x) && seated(owner) && named(x.id))) return;
      if (allExcept && !humanIn(owner)) return;
      found.add(x.id);
    });
    return found;
  }
  const restrictedCount = (slug) => Object.keys(restrictedTexts).filter((k) => k.startsWith(slug + " ") && restrictedTexts[k].text !== null).length;
  // The project as its reader gets it: `members` and `cards_with_text` to a human with
  // project:admin and to a member in the set, `{mode, included}` to every other (§6.1).
  function servedProject(slug, p) {
    const value = (p.settings || {}).restricted_access;
    // §8.7 "Quota": what the project stores and its quota, null under unlimited, for project:admin
    // (a human's scope: an admin agent and a proxy get null, as mine.may answers); null for others.
    const as = fixtureAs && ((fixtures()[slug + "/members.json"] || { items: [] }).items.find((x) => x.id === fixtureAs) || {});
    p = Object.assign({}, p, { attachments: scopeIn(slug, "project:admin", as || null)
      ? { used: sizeOf(storedOf(slug)), quota: capOf(limitsSetting.max_attachment_storage_per_project.value) } : null });
    if (!value) return p;
    const who = caller(slug, "").member;
    const included = restrictedSet(slug).has(who.id);
    const admin = scopeIn(slug, "project:admin", fixtureAs ? who : null);  // restricted.reads_members
    const served = admin || included
      ? { mode: value.mode, members: (value.members || []).slice(), included, cards_with_text: restrictedCount(slug) }
      : { mode: value.mode, included };
    return Object.assign({}, p, { settings: Object.assign({}, p.settings, { restricted_access: served }) });
  }
  // A PATCH of a project is whole or nothing, as the hub validates the body before its first
  // write: when a later check refuses, the project, its /me entry, the rename's count, the earlier
  // repositories, the setup cards and the Keep the Why mark are what they were before the call.
  function wholePatch(slug, p, apply) {
    const kept = JSON.parse(JSON.stringify(p));
    const mine = me().projects.map((x) => [x, Object.assign({}, x)]);
    const renames = (nameChanges[p.id] || []).length;
    const repos = Object.assign({}, earlierRepos);
    const token = Object.hasOwn(forgeTokens, slug) ? [forgeTokens[slug]] : null;
    const tasks = fixtures()[slug + "/tasks.json"];
    const cards = tasks ? tasks.items.length : 0;
    const ktw = ktwSet.has(p) ? [ktwSet.get(p)] : null;
    try {
      return apply();
    } catch (err) {
      Object.keys(p).forEach((k) => { delete p[k]; });
      Object.assign(p, kept);
      mine.forEach(([x, before]) => { Object.keys(x).forEach((k) => { delete x[k]; }); Object.assign(x, before); });
      if (nameChanges[p.id]) nameChanges[p.id].length = renames;
      Object.keys(earlierRepos).forEach((k) => { delete earlierRepos[k]; });
      Object.assign(earlierRepos, repos);
      if (token) forgeTokens[slug] = token[0]; else delete forgeTokens[slug];
      if (tasks) tasks.items.length = cards;
      if (ktw) ktwSet.set(p, ktw[0]); else ktwSet.delete(p);
      throw err;
    }
  }
  // A card's restricted text, after the card is found and the set checked: the same answer
  // whether the card has one or not (§6.4 "Access").
  function restrictedCard(slug, id, path) {
    const card = file(slug, "tasks.json", path).items.find((x) => x.id === id);
    if (!card) fail(404, "not_found", "no such card", path);
    if (!restrictedSet(slug).has(caller(slug, path).member.id)) fail(403, "forbidden", "not in the restricted-access set", path, { reason: "restricted" });
    const key = slug + " " + id;
    if (!restrictedTexts[key]) restrictedTexts[key] = { task_id: id, text: null, version: 0, updated_by: null, updated_at: null, history: [] };
    return restrictedTexts[key];
  }
  const restrictedState = (r) => ({ task_id: r.task_id, version: r.version, updated_by: r.updated_by, updated_at: r.updated_at });
  function restrictedWrite(r, action, text) {
    const who = me().member;
    const by = { kind: who.kind, id: who.id, handle: who.handle };
    r.text = text;
    r.version += 1;
    r.updated_by = by;
    r.updated_at = nowIso();
    r.history.unshift({ version: r.version, action, by, at: r.updated_at });
    r.history.length = Math.min(r.history.length, 50);
  }

  // Logo and banner (docs/api.md §11.2). A fixture project points at an
  // image next to its JSON; an upload in this tab becomes an object URL.
  const IMAGE_KINDS = ["logo", "banner"];
  const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp"];
  const IMAGE_MAX = 1024 * 1024;
  const uploaded = {};  // "<slug>/<kind>" -> object URL
  // Whether a human set policy.keep_the_why on a project, and to what (§6.23): a switch
  // of memory.provider back to keep-the-why reads `required` only where nobody did.
  const ktwSet = new WeakMap();
  const forgeImages = {};  // "<slug>/<kind>" -> the forge's image an upload replaced
  let imageSerial = 0;
  let uploadSerial = 0;
  const attachmentBlobs = {};  // "<slug>/<attachment id>" -> object URL of the file uploaded in this tab
  const earlierRepos = {};  // "<slug> <url>" -> the repository and export it had, for a repository set again
  const webhooks = {};  // slug -> the forge webhook's secret and times (§17.4), fixture mode only
  // slug -> a GitLab project's stored token as GET …/forge/token answers it (§17.4.1), the token itself
  // never kept; a project without an entry starts from fixtures/<slug>/forge-token.json, else unconfigured.
  const forgeTokens = {};
  // The operator's read list (MAITY_FORGE_HOSTS, §16.14) as the fixture hub plays it: unset, the default.
  const FORGE_HOSTS = [["gitlab.com", "gitlab"]];
  // The address a forge would deliver to: this page's origin, or a placeholder on file://.
  const hubOrigin = () => (window.location && window.location.origin && window.location.origin !== "null" ? window.location.origin : "https://<hub>");
  const avatarChanges = {};  // member id -> times of its last PUT or DELETE (§6.10: 10 per hour)
  const revokeApplied = new Map();  // runner id -> what its removal applied per project (§15.3)

  function runnersFile() {
    return fixtures()["runners.json"];
  }

  function runnerOf(id, path) {
    const r = runnersFile().items.find((x) => x.id === id);
    if (!r) fail(404, "not_found", "no such runner", path);
    return r;
  }

  let taskSerial = 0;
  let consentSerial = 0;
  let jfSerial = 0;
  // tasks:admin and tasks:review, by the human's trust and role in a project (§2.3).
  const mineIn = (slug) => me().projects.find((p) => p.slug === slug) || {};
  const trustIn = (slug) => mineIn(slug).trust;
  // §6.4 open_to_outsiders on POST …/tasks and PATCH: a caller with trust outside never names it
  // (outside_trust, nothing of the call takes effect); otherwise a boolean, bool_type alone. Checked
  // first, before the project's state and every other field, as the hub's create_card and
  // patch_task check it (routes/tasks.py _open_to_outsiders).
  function openToOutsiders(slug, body, path) {
    if (!("open_to_outsiders" in body)) return;
    if (trustIn(slug) === "outside") fail(403, "forbidden", "an outsider sets no card open to outsiders", path, { reason: "outside_trust" });
    if (typeof body.open_to_outsiders !== "boolean") fail(400, "invalid", "invalid fields", path, { fields: { open_to_outsiders: "bool_type" } });
  }
  // The admin team: trust owner or admin, never a proxy (§2.3, scopes.in_admin_team). What the hub
  // checks as in_admin_team, an admin agent's ᵃ included; every scope goes through scopeIn.
  const governing = (x) => !!x && ["owner", "admin"].includes(x.trust) && x.role !== "proxy";
  // What trust owner and admin add to the role's scopes, and what only a human's membership holds
  // whatever its trust (hub/src/maity_hub/scopes.py GOVERNANCE, HUMAN_ONLY); tools/check.py holds
  // both to the hub's.
  const GOVERNANCE = ["tasks:review", "tasks:test", "releases:write", "agents:propose", "ticker:post", "project:admin",
    "members:admin", "tasks:admin", "requests:answer", "events:admin", "credentials:admin"];
  const HUMAN_ONLY = ["project:admin", "members:admin", "events:admin", "credentials:admin"];
  // GET …/roles `trusts` (§2.3), as scopes.trust_adds answers it, in the contract's scope order:
  // what owner and admin add to a role's own scopes for a human (`adds`), for an agent (`agent`,
  // null where only a human holds the trust; `limited` what it holds only within ᵃ) and for a
  // proxy (`proxy_adds`, null where no proxy holds the trust). member and guest add nothing.
  const TRUST_ADDS = [
    {
      name: "owner",
      adds: ["project:admin", "members:admin", "tasks:review", "tasks:test", "tasks:admin", "releases:write", "requests:answer",
        "events:admin", "ticker:post", "credentials:admin", "agents:propose"],
      agent: null,
      proxy_adds: null,
    },
    {
      name: "admin",
      adds: ["project:admin", "members:admin", "tasks:review", "tasks:test", "tasks:admin", "releases:write", "requests:answer",
        "events:admin", "ticker:post", "credentials:admin", "agents:propose"],
      agent: {
        adds: ["members:admin", "tasks:review", "tasks:test", "tasks:admin", "releases:write", "requests:answer", "ticker:post", "agents:propose"],
        limited: ["members:admin"],
      },
      proxy_adds: ["requests:answer"],
    },
  ];
  // The policy fields no agent changes in a project PATCH (routes/projects.py HUMANS_ONLY_POLICY).
  const PATCH_HUMANS_ONLY_POLICY = ["spawn_consent_by", "signing", "tag_authority", "on_runner_revoke", "spawn_requests", "merged_closes",
    "max_placements", "member_agents", "member_agents_max", "agent_owners", "outside_roles", "own_approvals", "own_agents", "head_approvals",
    "review_approvals", "review_distinct_vendors", "review_outside_max", "review_outside_allow", "review_outside_deny", "review_own_min",
    "review_merge_role", "looking_for_coders", "outside_claims", "outside_claims_max", "outside_claim_requests_open_max", "keep_the_why", "keep_the_why_defaults"];
  // A trust and a built-in role's scopes, as scopes._granted gives them (§2.3): a trust the hub does
  // not know, or a role that is no built-in one, gives none; a guest reads; trust outside holds the
  // role's scopes but line:lead; a proxy its role's and requests:answer, never GOVERNANCE, whatever
  // its trust (the owner's go that opens one scope for one call, proxy_go, is not played here);
  // trust owner and admin add GOVERNANCE.
  function grantedScopes(trust, base) {
    const role = BUILTIN_ROLES.find((r) => r.name === base);
    if (!role || !["owner", "admin", "member", "guest", "outside"].includes(trust)) return [];
    if (trust === "guest") return ["project:read"];
    if (trust === "outside") return role.scopes.filter((s) => s !== "line:lead");
    if (base === "proxy") return role.scopes.concat(["requests:answer"]);
    return ["owner", "admin"].includes(trust) ? role.scopes.concat(GOVERNANCE) : role.scopes.slice();
  }
  // Whether a membership holds `scope` in a project, as scopes.scopes_for and Membership.may answer
  // it: `who` a member (kind, trust, role, role_base), the ?as= caller; the signed-in member by
  // default. A project role counts by its base (role_base, else the project's roles).
  function scopeIn(slug, scope, who) {
    const x = who || Object.assign({ kind: me().member.kind }, mineIn(slug));
    const own = ((fixtures()[slug + "/project.json"] || {}).roles || []).find((r) => r.name === x.role);
    const base = x.role_base || (HUB_ROLES.includes(x.role) ? x.role : own ? own.base : null);
    return grantedScopes(x.trust, base).includes(scope) && (x.kind === "human" || !HUMAN_ONLY.includes(scope));
  }
  const tasksAdmin = (slug) => scopeIn(slug, "tasks:admin");
  // A route that takes HumanCaller (deps.human_caller): any other caller is refused with the generic
  // reply, no scope and no reason, before the route checks anything.
  const forHumans = (path) => { if (me().member.kind !== "human") fail(403, "forbidden", "this endpoint is for humans", path); };
  // The forge webhook routes (routes/forge_webhook.py): HumanCaller, then mine.require("project:admin").
  const webhookAdmin = (slug, path) => {
    forHumans(path);
    if (!scopeIn(slug, "project:admin")) fail(403, "forbidden", "project:admin needed", path, { scope: "project:admin" });
  };
  // GET …/forge/token (§17.4.1, forge_project_tokens.view): the stored token's facts, never the token;
  // unconfigured, every field but `configured` null.
  const TOKEN_NONE = { configured: false, url: null, set_at: null, set_by: null, expires_at: null, scopes: null, last_result: null };
  function tokenView(slug) {
    const stored = Object.hasOwn(forgeTokens, slug) ? forgeTokens[slug] : fixtures()[slug + "/forge-token.json"] || null;
    return stored && stored.configured ? JSON.parse(JSON.stringify(stored)) : Object.assign({}, TOKEN_NONE);
  }
  // §6.5 "Who confirms", as the fixture hub plays it: a human member, not from outside, with
  // tasks:admin or seated as policy.coordinator, and never the human who owns the requesting agent
  // (one the member list does not hold is taken as another owner's). The one check behind
  // `not_a_confirmer`, a card's `can_confirm` (§6.4) and the lists of "What waits for a confirmer".
  function confirmsClaim(slug, asked) {
    if (!asked || me().member.kind !== "human" || trustIn(slug) === "outside" || !trustIn(slug)) return false;
    const policy = (fixtures()[slug + "/project.json"] || {}).policy || {};
    if (!tasksAdmin(slug) && policy.coordinator !== me().member.id) return false;
    const requester = ((fixtures()[slug + "/members.json"] || {}).items || []).find((x) => x.id === asked.member_id);
    return !(requester && requester.owner_id === me().member.id);
  }
  // §6.5 "What waits for a confirmer": a project's waiting claim requests this caller confirms, as
  // the lists give them: the request without can_confirm, its agent as a bell item's actor, its card
  // as {id, title, status}.
  function waitingIn(slug, path) {
    const members = (fixtures()[slug + "/members.json"] || { items: [] }).items;
    return file(slug, "tasks.json", path).items.filter((c) => (c.claim_requests || []).length && confirmsClaim(slug, c.claim_requests[0]))
      .map((c) => {
        const r = c.claim_requests[0];
        const agent = members.find((x) => x.id === r.member_id) || {};
        return { id: r.id, member_id: r.member_id, instance: r.instance || null, requested_at: r.requested_at,
          agent: { member_id: r.member_id, display_name: agent.display_name || r.member_id, avatar_url: agent.avatar_url || null },
          task: { id: c.id, title: c.title, status: c.status } };
      });
  }
  // Oldest requested_at first, then by id, across projects too; `limit` as §1.4 (a test reads a
  // short page with limit=). The cursor is the hub's (routes/tasks.py _waiting_page, paging.cursor):
  // the last row's (requested_at, id) and the list's scope, `project <slug>` or `all`, so the next
  // page resumes after that row however many before it were settled meanwhile, and a cursor of
  // another list, or none this list gave, is `invalid` (read before the list, as the hub does).
  function waitingPage(items, query, path, scope) {
    const limit = pageLimit(query, path);
    const given = query.get("cursor");
    let after = null;
    if (given !== null) {
      try {
        after = JSON.parse(atob(given.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (given.length % 4)) % 4)));
      } catch (e) { after = null; }
      if (!Array.isArray(after) || after.length !== 3 || after[2] !== scope || typeof after[0] !== "string" || typeof after[1] !== "string") {
        fail(400, "invalid", "not a cursor of this list", path, { fields: { cursor: "invalid" } });
      }
    }
    const key = (r) => [r.requested_at, r.id];
    const before = (a, b) => a[0] < b[0] || (a[0] === b[0] && a[1] < b[1]);
    const sorted = items.slice().sort((a, b) => (before(key(a), key(b)) ? -1 : before(key(b), key(a)) ? 1 : 0));
    const rest = after ? sorted.filter((r) => before(after, key(r))) : sorted;
    const page = rest.slice(0, limit);
    const last = page[page.length - 1];
    return { items: page, next_cursor: rest.length > limit ? cursorText(last.requested_at, last.id, scope) : null };
  }
  // §6.4 can_confirm: the reader's own, put on every item of a card's claim_requests in an answer
  // (a card, or a page of cards), computed at the read and never stored. From outside (fromOutside)
  // it is false.
  function withCanConfirm(slug, answer, fromOutside) {
    const mark = (c) => {
      if (c && Array.isArray(c.claim_requests)) c.claim_requests.forEach((r) => { r.can_confirm = !fromOutside && confirmsClaim(slug, r); });
    };
    mark(answer);
    if (answer && Array.isArray(answer.items)) answer.items.forEach(mark);
    return answer;
  }
  // tasks:review: a reviewer or the purple team (§2.3), or the governance scopes.
  const tasksReview = (slug) => scopeIn(slug, "tasks:review");

  // tasks:test: a tester or the red team (§2.3), or the governance scopes.
  const tasksTest = (slug) => scopeIn(slug, "tasks:test");

  // A card's PATCH as the hub checks it (hub cards.check_transition).
  // Subtasks and related cards (§6.4), checked on the card as it would be
  // after the write: two levels, no closed parent, no release, no cycle with
  // depends_on, and under policy.subtasks "proposed" a child that is not
  // proposed only for tasks:admin. Mutates the card and the counts.
  const CLOSED_TASK = ["done", "cancelled"];
  function childrenOf(list, id) {
    const kids = list.filter((t) => t.parent === id);
    return { open: kids.filter((t) => !CLOSED_TASK.includes(t.status)).length, total: kids.length };
  }
  // tasks:admin for the subtask policy: the signed-in human, or ?as= in
  // fixture mode, so that a member's subtask can be tried end to end.
  const subtaskAdmin = (slug, path) => (fixtureAs ? caller(slug, path).admin : tasksAdmin(slug));
  function subtaskEdges(slug, list, card, body, path, before) {
    const after = Object.assign({}, card, "parent" in body ? { parent: body.parent } : {}, "status" in body ? { status: body.status } : {},
      "depends_on" in body ? { depends_on: body.depends_on } : {});
    if ("parent" in body && body.parent !== null) {
      const p = list.find((t) => t.id === body.parent);
      if (!p) fail(400, "invalid", "the request does not validate", path, { fields: { parent: "unknown_task" } });
      const why = p.id === card.id ? "self" : p.kind === "release" || card.kind === "release" ? "release_card"
        : p.parent ? "too_deep" : list.some((t) => t.parent === card.id) ? "has_children"
        : CLOSED_TASK.includes(p.status) && before.parent !== p.id ? "parent_closed"
        : (after.depends_on || []).includes(p.id) ? "cycle" : null;
      if (why) fail(400, "invalid", "the request does not validate", path, { fields: { parent: why } });
    }
    if ("related" in body) {
      const bad = (body.related || []).find((x) => x === card.id || !list.some((t) => t.id === x));
      if (bad) fail(400, "invalid", "the request does not validate", path, { fields: { related: bad === card.id ? "self" : "unknown_task" } });
    }
    const policy = (project(slug, path).policy || {}).subtasks || "proposed";
    const newlyOpenChild = after.parent && after.status !== "proposed" && !(before.parent && before.status !== "proposed");
    if (policy === "proposed" && newlyOpenChild && !subtaskAdmin(slug, path)) {
      fail(403, "forbidden", "under the project's subtask policy a subtask starts as proposed; an admin opens it", path, { reason: "subtasks_proposed" });
    }
    const oldParent = before.parent;
    if ("parent" in body) card.parent = body.parent;
    if ("related" in body) {
      const was = card.related || [];
      card.related = [...new Set(body.related || [])];
      // related is symmetric: the hub mirrors it on the other card.
      list.forEach((t) => {
        if (t.id === card.id) return;
        const has = card.related.includes(t.id);
        t.related = (t.related || []).filter((x) => x !== card.id).concat(has ? [card.id] : []);
        if (!has && was.includes(t.id)) t.related = t.related.filter((x) => x !== card.id);
      });
    }
    [oldParent, card.parent].filter(Boolean).forEach((pid) => { const p = list.find((t) => t.id === pid); if (p) p.children = childrenOf(list, pid); });
  }

  function invitationsOf(slug) {
    const data = fixtures();
    if (!data[slug + "/invitations.json"]) data[slug + "/invitations.json"] = { items: [] };
    return data[slug + "/invitations.json"].items;
  }

  // §6.4 `policy.head_approvals`: the done refusal of a card merged on a head that is not approved.
  // Counted is only a human's own move (§2.3) and signatures on the current revision. Left out, where
  // the hub counts it: a member's `approve` review result for the card; the fixtures hold none for a
  // card and the smoke test sends none. An outside agent gets `needed` alone, as from the hub.
  function headApprovalsGate(slug, card, signed, path) {
    const p = project(slug, path);
    const needed = (p.policy || {}).head_approvals;
    const report = card.report || {};
    const seen = report.observed || {};
    if (!Number.isInteger(needed) || needed < 1 || report.code === false || report.pr_status !== "found"
      || seen.pr_state !== "merged" || typeof seen.pr_head_sha !== "string") return;
    const leftOut = [card.claim && card.claim.holder, report.reported_by];
    const by = {};
    const give = (head, who) => { if (who && who.startsWith("hum-") && !leftOut.includes(who)) (by[head] = by[head] || new Set()).add(who); };
    if (me().member.kind === "human" && (tasksReview(slug) || tasksTest(slug))) give(seen.pr_head_sha, me().member.id);
    Object.values(signed || {}).forEach((mark) => { if (mark && mark.revision === report.revision && typeof report.head === "string") give(report.head, mark.by); });
    const counted = (by[seen.pr_head_sha] || new Set()).size;
    if (counted >= needed) return;
    const approved = Object.keys(by).filter((head) => by[head].size >= needed).sort().pop() || null;
    const outside = trustIn(slug) === "outside" && p.repository_public !== true;
    fail(403, "forbidden", "the pull request was merged on a head that is not an approved head of this card", path,
      outside ? { reason: "head_approvals", needed } : { reason: "head_approvals", merged_head: seen.pr_head_sha, approved_head: approved, needed, counted });
  }

  // §6.4 "The override": `head_override` as the hub checks it (routes/tasks.py, approved_head.override_reason):
  // an agent, then a human without project:admin, whatever the value; then the value, stored as sent.
  // Differences: white space is JavaScript's (trim), and the credential check (§1.3) is not played.
  function headOverride(slug, value, path) {
    if (me().member.kind !== "human") fail(403, "forbidden", "only a human overrides the approved head", path, { reason: "humans_only" });
    if (!scopeIn(slug, "project:admin")) fail(403, "forbidden", "an override of the approved head needs it", path, { scope: "project:admin" });
    const bad = typeof value !== "string" || !value.trim() ? "required" : /\x00|\p{Cs}/u.test(value) ? "control_character"
      : [...value].length > 16384 ? "too_long" : null;
    if (bad) fail(400, "invalid", "the request does not validate", path, { fields: { head_override: bad } });
    return value;
  }
  // The `status` entry of a move made with an override (§6.15). The fixture hub records no other
  // PATCH in the history; this one it does, so the card's panel shows the override.
  function overrideEntry(slug, id, before, override) {
    const data = fixtures();
    const key = slug + "/task-history.json";
    if (!data[key]) data[key] = {};
    const entries = data[key][id] || (data[key][id] = []);
    const who = me().member;
    entries.unshift({ id: localId("hst"), at: nowIso(), actor: { member_id: who.id, handle: who.handle, kind: who.kind, session_id: null },
      field: "status", before, after: "done", diff: null, override });
  }
  // An entry as its reader gets it (§6.15): from outside, while the repository is not known to be
  // public, an override is its gate alone, redacted or not.
  function historyFor(slug, entry, path) {
    if (!entry.override || !(trustIn(slug) === "outside" && project(slug, path).repository_public !== true)) return entry;
    return Object.assign({}, entry, { override: { gate: entry.override.gate } });
  }

  function patchCard(slug, id, body, path) {
    // open_to_outsiders first, as the hub checks it (§6.4, routes/tasks.py patch_task): before the
    // card is looked up and before the editor rule, so a refused PATCH takes no effect at all.
    openToOutsiders(slug, body, path);
    // §6.4 "The override": who sends it, then what it holds, both before the card (patch_task).
    const overrideReason = "head_override" in body ? headOverride(slug, body.head_override, path) : null;
    const notNeeded = () => fail(400, "invalid", "the request does not validate", path, { fields: { head_override: "not_needed" } });
    let override = null;
    const list = file(slug, "tasks.json", path).items;
    const card = list.find((x) => x.id === id);
    if (!card) fail(404, "not_found", "no such card", path);
    const meId = me().member.id;
    const holds = !!(card.claim && card.claim.holder === meId);
    const keys = Object.keys(body);
    const authority = project(slug, path).policy.done_authority;
    // §6.6: blocked from review with the report's pull request observed merged; the
    // merge is what review waited for, so `blocked→done` is the review's close.
    const report = card.report || {};
    const mergedBlocked = card.status === "blocked" && card.status_before_block === "review" && authority !== "reviewer_and_tester"
      && (report.observed || {}).pr_state === "merged" && report.mismatch === false;
    const reviewMove = keys.filter((k) => k !== "approve" && k !== "head_override").length === 1 && keys.includes("status")
      && (card.status === "review" ? ["done", "in_progress"].includes(body.status) : mergedBlocked && body.status === "done");
    if ("approve" in body && !(authority === "reviewer_and_tester" && card.status === "review" && body.status === "done")) fail(400, "invalid", "the request does not validate", path, { fields: { approve: "not_applicable" } });
    const hasAuthority = authority === "holder" ? holds : authority === "reviewer" ? tasksReview(slug) : authority === "tester" ? tasksTest(slug)
      : authority === "reviewer_and_tester" ? tasksReview(slug) || tasksTest(slug) : tasksAdmin(slug);
    const editor = holds || card.created_by === meId || tasksAdmin(slug);
    if (!editor && !(reviewMove && hasAuthority)) fail(403, "forbidden", "only the holder, the creator or an admin edits a card", path, { scope: "tasks:admin" });
    // No move to done in this call: before anything is written (the hub decides it last, with nothing kept).
    if (overrideReason !== null && !(body.status === "done" && card.status !== "done")) notNeeded();
    const statusWas = card.status;
    if ("parent" in body || "related" in body || ("status" in body && card.parent)) {
      subtaskEdges(slug, list, card, body, path, { parent: card.parent || null, status: card.status });
    }
    if ("status" in body && body.status !== card.status) {
      const from = mergedBlocked && body.status === "done" ? "review" : card.status;
      const to = body.status;
      const closed = ["done", "cancelled"];
      if (to === "cancelled" && !closed.includes(from)) {
        if (!(tasksAdmin(slug) || (from === "open" && card.created_by === meId))) fail(403, "forbidden", "cancelling this card needs tasks:admin", path, { scope: "tasks:admin" });
      } else if ((from === "proposed" && to === "open") || (from === "open" && to === "proposed")) {
        // the simple ones
      } else if (from === "review" && (to === "done" || to === "in_progress")) {
        if (!hasAuthority) fail(403, "forbidden", "this needs done authority", path, { scope: "tasks:review" });
      } else if (!(from === "in_progress" && to === "done" && authority === "holder" && holds)) {
        fail(409, "invalid_transition", "not a transition the hub allows", path, { from, to });
      }
      // §6.4: a signature, and the card stays in review until both are there; a rework clears them.
      if (authority === "reviewer_and_tester" && from === "review" && to === "in_progress") card.approvals = null;
      // For the approved-head gate below.
      const signedWas = JSON.stringify(card.approvals);
      let signed = null;
      if (authority === "reviewer_and_tester" && from === "review" && to === "done") {
        const held = [["review", tasksReview(slug)], ["test", tasksTest(slug)]].filter(([, may]) => may).map(([slot]) => slot);
        const slot = body.approve || (held.length === 1 ? held[0] : null);
        if (!slot) fail(400, "invalid", "say which signature", path, { fields: { approve: "required" } });
        if (!held.includes(slot)) fail(403, "forbidden", "this signature needs another scope", path, { scope: slot === "review" ? "tasks:review" : "tasks:test" });
        const a = card.approvals || { review: null, test: null };
        const other = a[slot === "review" ? "test" : "review"];
        if (other && other.by === meId) fail(400, "invalid", "one member never fills both", path, { fields: { approve: "same_member" } });
        if (!a[slot]) a[slot] = { by: meId, at: nowIso(), revision: card.report ? card.report.revision : null };
        card.approvals = a;
        const revision = card.report ? card.report.revision : null;
        if (!(a.review && a.test && a.review.revision === revision && a.test.revision === revision)) {
          // A signature that does not close the card meets no gate: with an override nothing of the call is kept.
          if (overrideReason !== null) { if (signedWas === undefined) delete card.approvals; else card.approvals = JSON.parse(signedWas); notNeeded(); }
          card.updated_at = nowIso();
          return card;
        }
        signed = a;
        card.approvals = null;
      }
      if (to === "done") {
        const open = (card.depends_on || []).filter((d) => { const o = list.find((t) => t.id === d); return o && !closed.includes(o.status); });
        // A parent waits for its children (§6.4).
        const kids = list.filter((t) => t.parent === card.id && !closed.includes(t.status)).map((t) => t.id);
        if (open.length || kids.length) fail(409, "dependencies_open", "dependencies or children are not done", path, Object.assign({ open: open.concat(kids) }, kids.length ? { children: kids } : {}));
        // A release is done only when the hub judges it ready (§6.7).
        if (card.kind === "release" && !(card.release && card.release.readiness && card.release.readiness.ready)) {
          fail(409, "release_not_ready", "the release is not ready", path, { blocking: (card.release.readiness || {}).blocking || [] });
        }
        // §6.4 `policy.head_approvals`, last; refused, nothing changes, this call's signature included.
        // With `head_override` the refusal is lifted and kept for the history; without a refusal, `not_needed`.
        try { headApprovalsGate(slug, card, signed, path); } catch (refused) {
          if (overrideReason === null) {
            if (signedWas === undefined) delete card.approvals; else card.approvals = JSON.parse(signedWas);
            throw refused;
          }
          override = { gate: "head_approvals", reason: overrideReason, merged_head: card.report.observed.pr_head_sha };
        }
        if (overrideReason !== null && !override) {
          if (signedWas === undefined) delete card.approvals; else card.approvals = JSON.parse(signedWas);
          notNeeded();
        }
      }
      card.status = to;
      if (override) overrideEntry(slug, card.id, statusWas, override);
      card.closed_at = closed.includes(to) ? nowIso() : null;
      // A closed card holds no claim, and no block (§6.4: the remembered status goes too).
      if (closed.includes(to)) { card.claim = null; card.blocked_by_request = null; card.status_before_block = null; }
    }
    // A child's closing changes its parent's counts.
    if (card.parent) { const p = list.find((t) => t.id === card.parent); if (p) p.children = childrenOf(list, p.id); }
    ["title", "body", "label", "needs", "area"].forEach((f) => { if (f in body) card[f] = body[f]; });
    if ("open_to_outsiders" in body) card.open_to_outsiders = body.open_to_outsiders;
    // §6.8: a contract card's file and section, checked as the hub checks them.
    if (body.contract) {
      if (card.kind !== "contract") fail(400, "invalid", "contracts only", path, { fields: { contract: "contracts_only" } });
      const c = body.contract;
      if ("path" in c && (!c.path || /^\/|:|\\|(^|\/)\.{0,2}(\/|$)/.test(c.path))) fail(400, "invalid", "not a repository path", path, { fields: { "contract.path": "not_a_path" } });
      if (c.section != null && !/^[^\s#]+$/.test(c.section)) fail(400, "invalid", "not a heading number", path, { fields: { "contract.section": "invalid" } });
      card.contract = Object.assign({}, card.contract, "path" in c ? { path: c.path } : {}, "section" in c ? { section: c.section } : {});
    }
    card.updated_at = nowIso();
    return card;
  }

  let attachSerial = 0;
  const activeAttachments = (slug) => runnersFile().attachments
    .filter((a) => a.project === fullOf(slug) && !a.detached_at)
    .sort((x, y) => runnerOf(x.runner_id, "").name.localeCompare(runnerOf(y.runner_id, "").name));
  function attachmentView(a) {
    const counts = (runnersFile().active_placements || {})[a.runner_id] || {};
    return { id: a.id, runner: runnerOf(a.runner_id, ""), project: a.project, attached_by: a.attached_by,
      attached_at: a.attached_at, detached_at: a.detached_at, active_placements: a.detached_at ? 0 : counts[a.project] || 0 };
  }

  // A release card that may still change: closed ones are a record.
  function releaseCard(slug, id, path) {
    const card = file(slug, "tasks.json", path).items.find((x) => x.id === id);
    if (!card) fail(404, "not_found", "no such card", path);
    if (card.kind !== "release") fail(400, "invalid", "releases only", path, { fields: { release: "releases_only" } });
    if (card.status === "done" || card.status === "cancelled") {
      fail(409, "invalid_transition", "a closed release does not change", path, { from: card.status, to: card.status });
    }
    return card;
  }

  // The admin team in a project (scopes.in_admin_team): members:admin for a human, the limited
  // members:admin of ᵃ for an agent, which each membership route checks as routes/members.py's
  // agent_admin does (§2.3); a proxy is neither.
  const membersAdmin = (slug) => {
    const mine = me().projects.find((p) => p.slug === slug);
    return governing(mine);
  };
  // The first seq of each running isolation, as the hub keeps isolated_from_seq (§6.2).
  const isolatedFrom = new WeakMap();
  function isolate(m, body, path, on) {
    const who = caller(m[1], path);
    if (who.member.kind !== "human") fail(403, "forbidden", "a human's call", path, { reason: "humans_only" });
    if (!who.admin) fail(403, "forbidden", "members:admin needed", path, { scope: "members:admin" });
    const target = member(m[1], m[2], path);
    if (target.kind !== "agent") fail(400, "invalid", "only an agent is isolated", path, { fields: { member: "not_an_agent" } });
    if (!on) {
      // Lifting with hide_isolation_events: the window from the isolation to now, both ends
      // included, joins isolation_windows; the agent reads none of it again (§6.2).
      const log = eventsOf(m[1]);
      const head = log.length ? log[log.length - 1].seq : 0;
      // An isolation the fixture did not start (loaded as isolated): as the hub does for one
      // made before it kept the first seq, the first event at or after it began.
      const from = isolatedFrom.has(target) ? isolatedFrom.get(target)
        : (log.find((e) => target.isolated && target.isolated.since && e.at >= target.isolated.since) || {}).seq;
      if (target.isolated && (body || {}).hide_isolation_events === true && from !== undefined && from <= head) {
        target.isolation_windows = (target.isolation_windows || []).concat([{ from_seq: from, to_seq: head }]);
      }
      target.isolated = null;
      isolatedFrom.delete(target);
      return Object.assign({}, target);
    }
    const reason = typeof (body || {}).reason === "string" ? body.reason.trim() : "";
    if (!reason || reason.length > 500) fail(400, "invalid", "a reason of 1 to 500 characters", path, { fields: { reason: reason ? "too_long" : "required" } });
    if (!target.isolated) {
      target.isolated = { reason, since: nowIso(), by: who.member.id };
      const log = eventsOf(m[1]);
      isolatedFrom.set(target, (log.length ? log[log.length - 1].seq : 0) + 1);
      file(m[1], "tasks.json", path).items.forEach((t) => { if (t.claim && t.claim.holder === target.id) t.claim = null; });
    }
    return Object.assign({}, target);
  }

  // Who changes a membership: the signed-in human, or ?as= in fixture mode.
  function caller(slug, path) {
    if (!fixtureAs) return { member: me().member, admin: membersAdmin(slug) };
    const x = member(slug, fixtureAs, path);
    return { member: x, admin: governing(x) };
  }
  // §2.3 ᵃ: an admin agent changes only other agents' memberships with trust
  // member or guest, to those trusts and the work roles; capabilities, admin,
  // owner, proxy and manager stay a human's.
  const AGENT_TRUSTS = ["member", "guest"];
  const AGENT_ROLES = ["coder", "reviewer", "tester", "designer", "ops", "writer", "marketing", "red-team", "blue-team", "purple-team", "expert", "steward"];
  // Every built-in role (§2.3), as the hub's one list; and what a member may
  // give an agent of their own (§3.1: not ops, not proxy).
  const HUB_ROLES = ["coder", "reviewer", "tester", "designer", "writer", "marketing", "ops", "proxy", "manager", "red-team", "blue-team", "purple-team", "expert", "steward"];
  const MEMBER_ROLES = HUB_ROLES.filter((r) => r !== "ops" && r !== "proxy");
  // The roles that carry expert_for and expert_sources (§6.2): a change between them keeps the
  // fields. The fixture makes no membership from a join, so the steward's filled fields at its
  // join (§2.3 "The steward") have no place here.
  const EXPERT_FIELD_ROLES = ["expert", "steward"];
  // The built-in role whose scopes `role` has, as project_roles.base_of answers it (§2.3):
  // itself for a built-in role, the base of one of the project's own, null for any other name.
  function roleBaseIn(slug, role, path) {
    if (HUB_ROLES.includes(role)) return role;
    const own = (project(slug, path).roles || []).find((r) => r.name === role);
    return own ? own.base : null;
  }
  // Whether member `x` holds the project role `name`, as project_roles.custom_of classifies it:
  // for a name that is no built-in role, every member of that name; for a name a built-in role
  // took (§2.3 "Marketing"), only a member whose base is present and is not that role. An absent
  // base is the built-in role, as the hub reads `base in (None, role)`.
  const holdsProjectRole = (x, name) => x.role === name
    && (!HUB_ROLES.includes(name) || (x.role_base != null && x.role_base !== name));
  // §2.3 "The expert" (routes/members.py): the role expert waits until the member holds no
  // card and is assigned no open one; the fixture has no takeovers or covers to add.
  function holdsCards(slug, target, body, path) {
    if (body.role !== "expert" || target.role === "expert") return;
    const items = (fixtures()[slug + "/tasks.json"] || { items: [] }).items;
    if (items.some((t) => !["done", "cancelled"].includes(t.status) && (t.assigned_to === target.id || (t.claim && t.claim.holder === target.id)))) {
      fail(409, "conflict", "the member holds cards or has cards on the way to it; settle them before the role is expert", path, { reason: "holds_cards" });
    }
  }
  function agentLimits(who, target, body, path) {
    const human = () => fail(403, "forbidden", "a human's change", path, { scope: "members:admin", reason: "humans_only" });
    if (who.kind !== "agent") return;
    if (target.kind !== "agent" || target.id === who.id || !AGENT_TRUSTS.includes(target.trust) || target.role === "proxy") human();
    if (body && ("capabilities" in body || ("trust" in body && !AGENT_TRUSTS.includes(body.trust))
      || ("role" in body && !AGENT_ROLES.includes(body.role)))) human();
  }
  // A consent request as the hub answers it with 202 (§7): the whole request view,
  // so a page reads the same keys here as from the hub (tools/shape-requests.json).
  // `to` is "owner" for the project's owner, "human:<id>" for one human in person.
  function consentRequest(slug, who, to, title, summary) {
    const mine = ((fixtures()[slug + "/members.json"] || { items: [] }).items).find((x) => x.id === who.id) || who;
    return { id: "req-c" + String(++consentSerial).padStart(3, "0"), class: "consent", status: "open", to, holder: to, title, summary,
      personal: to !== "owner", humans_only: true, priority: "normal", options: [], replies: [{ id: "go", label: "Go" }, { id: "no", label: "No" }],
      asked_by: { member_id: who.id, display_name: who.display_name, role: mine.role || "member", trust: mine.trust || "member",
        instance: null, session_id: null, avatar_url: null },
      action: null, answer: null, answered_at: null, cover: null, filed_by: null, forwarding: [], held: [], jour_fixe: null, ktw_ref: null,
      mentions: [], needs_in_session: null, on_behalf_of: null, placement: null, has_proposal: true, report: null, takeover_id: null, task: null, task_id: null,
      tried: null, while_open: "wait", created_at: nowIso() };
  }
  // Changing the role of or pausing a reviewer or the contract arbiter, and
  // any removal, by an agent waits for a human's go: 202 with the request.
  function consentFor(slug, who, title) {
    if (who.kind !== "agent") return null;
    return consentRequest(slug, who, "owner", title, title);
  }
  // Another owner's agent (§6.2): what its owner decides waits for them, a
  // personal request to that human (to: human:<id>), as the hub files it.
  const FOREIGN_FIELDS = ["trust", "role", "areas", "capabilities", "briefing", "availability_policy", "dormant", "paused"];
  const ownerOf = (x) => (x.kind === "agent" ? x.owner_id : x.id);
  const foreignTo = (who, target) => (target.kind === "agent" && target.owner_id !== ownerOf(who) ? "human:" + target.owner_id : null);
  function foreignConsent(slug, who, target, summary) {
    const to = foreignTo(who, target);
    return to && consentRequest(slug, who, to, "Change " + target.handle + " in " + project(slug, "").name, summary);
  }
  // A security team counts as its base here (§2.3): purple team as reviewer, red team as tester.
  // The member's base decides, as `target.role_base in SENSITIVE_ROLES` does in the hub: a project
  // role on reviewer or tester is guarded too, a kept `marketing` on one among them (§2.3 "Marketing").
  const guarded = (slug, target) => ["reviewer", "tester", "purple-team", "red-team"].includes(target.role_base || target.role)
    || [].concat((project(slug, "").policy || {}).contract_arbiter || []).some((a) => a === target.id || a === target.handle);
  // A member's avatar as §6.10 keeps it: one per account or profile, so
  // every object that names the member carries the same avatar_url.
  function setAvatar(id, url, source) {
    const all = fixtures();
    const objects = [all["me.json"].member].concat((all["agents.json"] || { items: [] }).items,
      ...Object.keys(all).filter((k) => k.endsWith("/members.json")).map((k) => all[k].items));
    objects.filter((x) => x && x.id === id).forEach((x) => { x.avatar_url = url; x.avatar_source = source; });
    // An organisation's view carries the picture alone: it has no forge source (§6.26).
    ((all["orgs.json"] || { items: [] }).items).filter((o) => o.id === id).forEach((o) => { o.avatar_url = url; });
    return { avatar_url: url, avatar_source: source };
  }
  function avatarRoute(idOf) {
    return (m, body, path) => {
      const id = idOf(m, path);
      const now = Date.now();
      const recent = (avatarChanges[id] || []).filter((t) => now - t < 3600000);
      if (recent.length >= 10) fail(429, "rate_limited", "at most 10 changes of one avatar per hour", path);
      if (body && body.blob) {
        if (!IMAGE_TYPES.includes(body.type)) fail(400, "invalid", "not PNG, JPEG or WebP", path, { fields: { body: "unsupported_type" } });
        if (body.size > IMAGE_MAX) fail(400, "invalid", "larger than 1 MiB", path, { fields: { body: "too_large" } });
      }
      avatarChanges[id] = recent.concat(now);
      const key = "avatar/" + id;
      if (uploaded[key] && window.URL && URL.revokeObjectURL) URL.revokeObjectURL(uploaded[key]);
      delete uploaded[key];
      if (!body || !body.blob) return shownWithoutUpload(id);
      uploaded[key] = window.URL && URL.createObjectURL ? URL.createObjectURL(body.blob) : "uploaded-" + key;
      return setAvatar(id, uploaded[key], "uploaded");
    };
  }
  // §6.10, "An agent's motif": the motifs of fixtures/avatar-motifs.json, and
  // the picture an agent shows without an upload: its motif, else the generated
  // one (here without an address, so the client draws it, as for a human). A
  // PUT or DELETE of the picture answers its url and source alone, as the hub's.
  const motifSet = () => (fixtures()["avatar-motifs.json"] || { version: "", motifs: [] });
  const profileOf = (id) => ((fixtures()["agents.json"] || { items: [] }).items).find((a) => a.id === id);
  function shownWithoutUpload(id) {
    const agent = /^agt-/.test(id) ? profileOf(id) : null;
    if (!agent) return setAvatar(id, null, null);
    const motif = motifSet().motifs.find((x) => x.name === agent.avatar_motif);
    return motif ? setAvatar(id, "/api/v1/avatars/" + id + "?v=" + motif.url.split("/").pop(), "motif") : setAvatar(id, null, "generated");
  }
  // §16.7's checks of a landing page and its footer, each at its path.
  // §8.4 "A review result cites what it judged": a copy by hand of
  // hub/src/maity_hub/reviews.py, each refusal at its own path, the first
  // reason per path kept; where they differ, the hub is right.
  const REVIEW_LINE_BREAK = /[\r\n\u0085\u2028\u2029]/;
  function reviewErrors(r, errors) {
    const add = (at, why) => { if (!(at in errors)) errors[at] = why; };
    if (r === undefined || r === null) { add("review", "required"); return; }
    if (typeof r !== "object" || Array.isArray(r)) { add("review", "format"); return; }
    const text = (v, max, at) => {
      if (v === undefined || v === null) add(at, "required");
      else if (typeof v !== "string" || !v.length) add(at, "format");
      else if ([...v].length > max) add(at, "too_long");
      else return v;
      return null;
    };
    Object.keys(r).forEach((k) => { if (!["subject", "head", "verdict", "cites"].includes(k)) add("review." + k, "format"); });
    text(r.subject, 120, "review.subject");
    if (r.head === undefined || r.head === null) add("review.head", "required");
    else if (typeof r.head !== "string" || !/^[0-9a-f]{40}$/.test(r.head)) add("review.head", "format");
    if (r.verdict === undefined || r.verdict === null) add("review.verdict", "required");
    else if (!["approve", "changes", "comment"].includes(r.verdict)) add("review.verdict", "format");
    const cites = r.cites;
    if (cites === undefined || cites === null) { add("review.cites", "required"); return; }
    if (!Array.isArray(cites)) { add("review.cites", "format"); return; }
    if (!cites.length) { add("review.cites", "too_few"); return; }
    if (cites.length > 50) { add("review.cites", "too_many"); return; }
    cites.forEach((c, k) => {
      const at = "review.cites." + k;
      if (!c || typeof c !== "object" || Array.isArray(c)) { add(at, "format"); return; }
      Object.keys(c).forEach((n) => { if (!["path", "line", "quote"].includes(n)) add(at + "." + n, "format"); });
      text(c.path, 300, at + ".path");
      const quote = text(c.quote, 300, at + ".quote");
      if (quote !== null && REVIEW_LINE_BREAK.test(quote)) add(at + ".quote", "format");
      if (c.line !== undefined && c.line !== null && (typeof c.line !== "number" || !Number.isInteger(c.line) || c.line < 1)) add(at + ".line", "format");
    });
  }
  const LANDING_AGENTS = ["claude-code", "codex", "opencode", "gemini", "antigravity", "copilot", "cursor", "pi", "goose", "cline", "roo", "kilo", "amp", "droid", "windsurf", "zed", "kiro-cli", "trae", "openclaw"];
  const LANDING_TYPES = {
    hero: ["eyebrow", "title", "subline", "cta_primary", "cta_secondary", "note"], stats: ["items"], steps: ["eyebrow", "title", "items"],
    scales: ["eyebrow", "title", "items"], faq: ["eyebrow", "title", "items"], cta_band: ["title", "text", "cta"], text: ["eyebrow", "title", "markdown"],
    activity: ["title", "count"], profiles: ["eyebrow", "title", "markdown", "handles"], explore: ["title", "projects"],
    collab: ["title", "text", "items", "footnote"], works_with: ["label", "items", "more"],
    demo: ["eyebrow", "title", "subline", "terminal_lines", "inbox", "steps"], opensource: ["eyebrow", "title", "markdown", "tiles", "links"],
  };
  // A list of a section with its bounds, as the hub's landing._list: a
  // missing one is required unless optional (`required` false), one outside
  // them invalid at its path, its entries unchecked.
  function landingList(list, path, min, max, errors, each, required) {
    if (list === undefined || list === null) { if (required !== false) errors[path] = "required"; return; }
    if (!Array.isArray(list) || list.length < min || list.length > max) { errors[path] = "invalid"; return; }
    list.forEach((x, k) => each(x || {}, path + "." + k));
  }
  const landingHref = (t) => typeof t === "string" && ((/^\/(?!\/)[A-Za-z0-9._~%\/?=&-]*$/.test(t)) || /^https:\/\/[^\s/@]+(\/[^\s]*)?$/.test(t));
  // `manages` (§6.2) as the hub counts it (instance_counts): the members reporting to each
  // member and its whole branch, with their instances not revoked; an instance is online while
  // its presence is online or, not paused, it is dormant, and dormant is a part of online. A
  // paused, suspended (presence paused) or isolated member has no instance online.
  // §16.3, the test mail's recipient: without `to` the admin's own verified address, else
  // no_verified_address; an empty `to` is no address, as the hub has it (only an absent or
  // null one defaults). The refusal's field reason, or null when the mail goes out.
  function fixtureMailTestTo(body, email) {
    if (body.to == null) return email && email.address_status === "verified" ? null : "no_verified_address";
    return String(body.to).trim() ? null : "invalid";
  }

  // §6.2: a member as the member reads give it to the caller — `manages` to everyone, and
  // `owner`, `credentials` and `shared_environment` to an admin and to an agent's owner on
  // their own agents. The list and a member PATCH's answer both read through it.
  function fixtureMembersAsRead(slug, items) {
    const admin = membersAdmin(slug);
    const creds = fixtures()[slug + "/credentials.json"] || {};
    const monthAgo = Date.now() - 30 * 86400000;
    const counted = fixtureManages(items);
    return (x0) => {
      const x = Object.assign({}, x0, { manages: counted[x0.id] });
      if (!admin && x.owner_id !== me().member.id) return x;
      if (x.kind !== "agent") return Object.assign({}, x, { owner: null, credentials: null, shared_environment: [] });
      const all = (creds[x.id] || { items: [] }).items;
      const active = all.filter((c) => !c.revoked_at);
      const used = active.filter((c) => c.last_used_at).sort((a, b) => (a.last_used_at < b.last_used_at ? 1 : -1))[0];
      return Object.assign({}, x, {
        // The hub's owner carries its picture's URL, null without one (§6.10).
        owner: Object.assign(humanOf(x.owner_id), { avatar_url: (x.owner_id === me().member.id && me().member.avatar_url) || null }),
        credentials: { active: active.length, never_resumed: active.filter((c) => !c.resumed_at).length,
          revoked_recent: all.filter((c) => c.revoked_at && Date.parse(c.revoked_at) >= monthAgo).length,
          last_used_at: used ? used.last_used_at : null, last_used_via: used ? used.last_used_via || null : null },
        shared_environment: x.shared_environment || [],
      });
    };
  }

  function fixtureManages(items) {
    const below = {};
    items.forEach((x) => { if (x.reports_to) (below[x.reports_to] = below[x.reports_to] || []).push(x); });
    const held = (x) => x.presence === "paused" || x.paused || x.isolated;
    const online = (i) => i.presence !== "paused" && (i.presence === "online" || !!i.dormant);
    const count = (members) => {
      const live = members.flatMap((x) => (x.instances || []).filter((i) => !i.revoked_at));
      const awake = members.filter((x) => !held(x)).flatMap((x) => (x.instances || []).filter((i) => !i.revoked_at && online(i)));
      return { members: members.length, instances: live.length, online: awake.length,
        dormant: awake.filter((i) => i.dormant).length };
    };
    const branch = (id) => {
      const found = [], seen = new Set([id]), queue = (below[id] || []).slice();
      while (queue.length) {
        const x = queue.pop();
        if (seen.has(x.id)) continue;
        seen.add(x.id); found.push(x); queue.push(...(below[x.id] || []));
      }
      return found;
    };
    return Object.fromEntries(items.map((x) => [x.id, { direct: count(below[x.id] || []), total: count(branch(x.id)) }]));
  }

  function landingText(x, path, max, required, errors) {
    if (x === undefined || x === null || x === "") { if (required) errors[path] = "required"; return; }
    if (typeof x !== "string") errors[path] = "invalid";
    else if (/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/.test(x)) errors[path] = "control_character";
    else if ([...x].length > max) errors[path] = "invalid";
  }
  function landingMarkdown(x, path, max, required, errors) {
    landingText(x, path, max, required, errors);
    if (errors[path] || typeof x !== "string") return;
    let fence = null;
    x.replace(/\r\n?/g, "\n").split("\n").some((line) => {
      if (fence) { if (line.trim().startsWith(fence)) fence = null; return false; }
      const f = /^ {0,3}(`{3,}|~{3,})/.exec(line);
      if (f) { fence = f[1]; return false; }
      if (/<\/?[A-Za-z][^>]*>/.test(line) || /!\[/.test(line)) { errors[path] = "html"; return true; }
      if ([...line.matchAll(/\]\(([^)\s]*)\)/g)].some((y) => !landingHref(y[1]))) { errors[path] = "invalid_href"; return true; }
      return false;
    });
  }
  function landingCta(x, path, required, errors) {
    if (x === undefined || x === null) { if (required) errors[path] = "required"; return; }
    landingText(x.label, path + ".label", 40, true, errors);
    if (!landingHref(x.href)) errors[path + ".href"] = "invalid_href";
  }
  // §16.7: the default language is one of the page languages, a string tag (FRAME_NAMES' keys,
  // the hub's landing.LANGUAGES; hub/src/maity_hub/landing.py check: `default_language`: invalid).
  function landingDefaultLanguage(body, errors) {
    if (!("default_language" in body)) return;
    const tag = body.default_language;
    if (typeof tag !== "string" || !Object.hasOwn(FRAME_NAMES, tag)) errors.default_language = "invalid";
  }
  // An enabled page needs a page in its default language, refused at that page's path as the
  // hub refuses it (landing.py check: `pages.<tag>`: required), once nothing else is wrong.
  function landingDefaultPage(v, errors) {
    if (!Object.keys(errors).length && v.enabled && !Object.hasOwn(v.pages || {}, v.default_language)) errors["pages." + v.default_language] = "required";
  }
  // §16.7.3: a text still holding a placeholder, by its path, as the hub refuses it.
  function landingPlaceholders(v, at, errors) {
    if (typeof v === "string") { if (/\{\{\s*[A-Za-z][A-Za-z0-9_-]*\s*\}\}/.test(v) && !errors[at]) errors[at] = "unresolved_placeholder"; return; }
    if (v && typeof v === "object") Object.entries(v).forEach(([k, x]) => landingPlaceholders(x, at ? at + "." + k : k, errors));
  }
  let fixtureAuthPages = { default_language: "en", pages: { sign_in: {}, sign_up: {} }, updated_at: null, updated_by: null };
  // §16.7.4: the refusals the admin's editor shows.
  // GET /site/chrome (§16.7.5) from the fixture's landing and legal settings, as the hub builds
  // it (hub/src/maity_hub/render.py _frame), in its English words only: the fixture answers
  // `language` "en" whatever is asked, so a page in another language marks the frame's words.
  // Left out against the hub: a section's link only where it draws (the fixture draws none), and
  // the language a /login or /register address of the operator's gets added.
  const FRAME_WORDS = { sign_in: "Sign in", register: "Create your account", platform: "Platform", open_source: "Open source",
    legal: "Legal", follow: "Follow", imprint: "Imprint", privacy: "Privacy", terms: "Terms" };
  const FRAME_LEGAL = [["imprint", "impressum"], ["privacy", "privacy"], ["terms", "terms"]];
  const FRAME_NAMES = { en: "English", de: "Deutsch", fr: "Français", es: "Español", pt: "Português", it: "Italiano", nl: "Nederlands", ja: "日本語", ko: "한국어", "zh-Hans": "简体中文" };
  function fixtureChrome() {
    const setting = fixtures()["landing.json"];
    const legal = fixtures()["legal.json"];
    const lang = "en";
    const q = "?lang=" + lang;
    const W = FRAME_WORDS;
    const signIn = { label: W.sign_in, href: "/login" + q };
    const register = { label: W.register, href: "/register" + q };
    const legalLinks = FRAME_LEGAL.filter(([key]) => legal.pages[key]).map(([key, address]) => ({ label: W[key], href: "/" + address + q, rel: null }));
    const on = !!setting.enabled;
    const page = on ? setting.pages[setting.default_language] || {} : { sections: [] };
    const shownSections = (page.sections || []).map((section, i) => [section, i]).filter(([section]) => section.enabled !== false);
    const nav = on ? shownSections.filter(([section]) => section.nav_label).map(([section, i]) => ({ label: section.nav_label, href: "/" + q + "#s" + i })) : [];
    const hero = on ? shownSections.map(([section]) => section).find((section) => section.type === "hero") : null;
    const cta = hero && hero.cta_primary ? { label: hero.cta_primary.label, href: hero.cta_primary.href } : null;
    const openSource = on ? shownSections.filter(([section]) => section.type === "opensource").flatMap(([section]) => (section.links || []).map((l) => ({ label: l.label, href: l.href, rel: null }))) : [];
    const shown = on || legalLinks.length > 0;
    const footer = setting.footer || {};
    const github = (href) => /^https:\/\/(www\.)?github\.com(\/|$)/i.test(href);
    const hasGithub = openSource.some((l) => github(l.href));
    const follow = shown ? (footer.social || []).filter((item) => !(hasGithub && github(item.href))).map((item) => ({ label: item.label, href: item.href,
      rel: /mastodon/i.test(item.label) || item.href.replace(/^https:\/\/[^/]*/, "").split(/[?#]/)[0].includes("/@") ? "me" : null })) : [];
    const platform = nav.map((item) => Object.assign({}, item, { rel: null })).concat([Object.assign({}, signIn, { rel: null }), Object.assign({}, register, { rel: null })]);
    const columns = [["platform", platform], ["open_source", openSource], ["legal", legalLinks], ["follow", follow]]
      .filter(([, links]) => links.length).map(([key, links]) => ({ key, title: W[key], links }));
    const tags = on ? Object.keys(setting.pages) : [];
    return { language: lang, landing: on, header: { nav, sign_in: signIn, cta },
      footer: { columns, operator: shown ? footer.operator || null : null,
        languages: tags.length > 1 ? [setting.default_language].concat(tags.filter((t) => t !== setting.default_language).sort()).map((tag) => ({ tag, name: FRAME_NAMES[tag] || tag })) : [] } };
  }

  function authPagesCheck(body, path) {
    const errors = {};
    Object.entries(body.pages || {}).forEach(([page, langs]) => Object.entries(langs).forEach(([lang, texts]) => Object.entries(texts).forEach(([key, text]) => {
      const at = "pages." + page + "." + lang + "." + key;
      if (!["title", "subline", "point_1", "point_2", "point_3", "note"].includes(key)) errors[at] = "extra_forbidden";
      else if (/\{\{/.test(text)) errors[at] = "unresolved_placeholder";
      else if (key !== "note" && (text.length > 500 || /[\r\n]/.test(text))) errors[at] = "invalid";
    })));
    if (Object.keys(errors).length) fail(400, "invalid", "the request does not validate", path, { fields: errors });
  }
  let fixtureSiteValues = {};
  function landingPage(pg, at, errors) {
    if (!pg || typeof pg !== "object") { errors[at] = "invalid"; return; }
    landingText(pg.title, at + ".title", 120, true, errors);
    landingText(pg.description, at + ".description", 300, false, errors);
    const sections = pg.sections || [];
    if (sections.length > 20) errors[at + ".sections"] = "too_many";
    // The header holds at most four links: only an enabled section with a label is one (§16.7).
    let labelled = 0;
    sections.forEach((s, i) => {
      // A label of blanks counts for nothing; it is refused below, as the hub does (landing.py).
      if (s && s.enabled === true && typeof s.nav_label === "string" && s.nav_label.trim()) { labelled += 1; if (labelled > 4) errors[at + ".sections." + i + ".nav_label"] = "too_many"; }
    });
    sections.forEach((s, i) => {
      const sp = at + ".sections." + i;
      const known = Object.hasOwn(LANDING_TYPES, s.type) ? LANDING_TYPES[s.type] : null;
      if (!known) { errors[sp + ".type"] = "unknown_type"; return; }
      Object.keys(s).forEach((k) => { if (k !== "type" && k !== "enabled" && k !== "nav_label" && !known.includes(k)) errors[sp + "." + k] = "extra_forbidden"; });
      // A header link's label (§16.7, #909): trimmed, 1–24 characters, optional on every type.
      // A label sent is 1–24 characters once trimmed: one of blanks is refused, not taken as no label (the hub's
      // text rule, landing.py _text; web roll-up 3, nte-m2e51amspdtr 2).
      if (s.nav_label !== undefined && s.nav_label !== null) {
        const label = typeof s.nav_label === "string" ? s.nav_label.trim() : s.nav_label;
        if (label === "") errors[sp + ".nav_label"] = "invalid";
        else landingText(label, sp + ".nav_label", 24, false, errors);
      }
      if (s.type !== "hero" && known.includes("eyebrow")) landingText(s.eyebrow, sp + ".eyebrow", 40, false, errors);
      const items = s.items || [];
      if (s.type === "hero") {
        landingText(s.eyebrow, sp + ".eyebrow", 40, false, errors); landingText(s.title, sp + ".title", 120, true, errors);
        landingText(s.subline, sp + ".subline", 300, false, errors); landingCta(s.cta_primary, sp + ".cta_primary", true, errors);
        landingCta(s.cta_secondary, sp + ".cta_secondary", false, errors); landingMarkdown(s.note, sp + ".note", 500, false, errors);
      } else if (s.type === "stats") {
        const ok = ["people", "agents", "public_projects", "cards_done_week", "people_online", "agents_online", "instances", "instances_online"];
        if (!Array.isArray(s.items) || s.items.some((x) => !ok.includes(x))) errors[sp + ".items"] = "invalid";
      } else if (s.type === "steps" || s.type === "scales" || s.type === "faq") {
        landingText(s.title, sp + ".title", 120, true, errors);
        const max = { steps: 6, scales: 4, faq: 20 }[s.type];
        if (!items.length) errors[sp + ".items"] = "too_few";
        if (items.length > max) errors[sp + ".items"] = "too_many";
        items.forEach((x, k) => {
          const ip = sp + ".items." + k;
          if (s.type === "steps") { landingText(x.title, ip + ".title", 80, true, errors); landingText(x.text, ip + ".text", 300, true, errors); landingText(x.code, ip + ".code", 300, false, errors); }
          if (s.type === "scales") {
            landingText(x.tag, ip + ".tag", 40, true, errors); landingText(x.title, ip + ".title", 80, true, errors); landingText(x.text, ip + ".text", 300, true, errors);
            if ((x.points || []).length > 5) errors[ip + ".points"] = "too_many";
            (x.points || []).forEach((pt, n) => landingText(pt, ip + ".points." + n, 120, true, errors));
          }
          if (s.type === "faq") { landingText(x.q, ip + ".q", 200, true, errors); landingMarkdown(x.a, ip + ".a", 2000, true, errors); }
        });
      } else if (s.type === "cta_band") {
        landingText(s.title, sp + ".title", 120, true, errors); landingText(s.text, sp + ".text", 300, false, errors); landingCta(s.cta, sp + ".cta", true, errors);
      } else if (s.type === "works_with") {
        landingText(s.label, sp + ".label", 40, true, errors); landingText(s.more, sp + ".more", 60, false, errors);
        if (!Array.isArray(s.items) || !s.items.length || s.items.length > LANDING_AGENTS.length) errors[sp + ".items"] = "invalid";
        else s.items.forEach((slug, k) => {
          if (!LANDING_AGENTS.includes(slug)) errors[sp + ".items." + k] = "unknown_agent";
          else if (s.items.indexOf(slug) !== k) errors[sp + ".items." + k] = "duplicate";
        });
      } else if (s.type === "text") {
        landingText(s.title, sp + ".title", 120, false, errors); landingMarkdown(s.markdown, sp + ".markdown", 16384, true, errors);
      } else if (s.type === "profiles") {
        landingText(s.title, sp + ".title", 120, true, errors); landingMarkdown(s.markdown, sp + ".markdown", 2000, false, errors);
        if ((s.handles || []).length > 2) errors[sp + ".handles"] = "too_many";
      } else if (s.type === "explore") {
        landingText(s.title, sp + ".title", 120, true, errors);
        if ((s.projects || []).length > 3) errors[sp + ".projects"] = "too_many";
      } else if (s.type === "demo") {
        // §16.7 (#737): the terminal's lines, the agent's question, exactly three steps.
        landingText(s.title, sp + ".title", 120, true, errors); landingText(s.subline, sp + ".subline", 300, false, errors);
        landingList(s.terminal_lines, sp + ".terminal_lines", 1, 8, errors, (x, ip) => {
          if (!["cmd", "out", "note"].includes(x.kind)) errors[ip + ".kind"] = "invalid";
          landingText(x.text, ip + ".text", 200, true, errors);
        });
        if (s.inbox !== undefined && s.inbox !== null) {
          landingText(s.inbox.from, sp + ".inbox.from", 80, true, errors); landingText(s.inbox.question, sp + ".inbox.question", 300, true, errors);
          landingText(s.inbox.context, sp + ".inbox.context", 300, false, errors);
        }
        landingList(s.steps, sp + ".steps", 3, 3, errors, (x, ip) => { landingText(x.title, ip + ".title", 80, true, errors); landingText(x.text, ip + ".text", 300, true, errors); });
      } else if (s.type === "opensource") {
        landingText(s.title, sp + ".title", 120, true, errors); landingMarkdown(s.markdown, sp + ".markdown", 600, false, errors);
        landingList(s.tiles, sp + ".tiles", 1, 3, errors, (x, ip) => { landingText(x.label, ip + ".label", 40, false, errors); landingText(x.title, ip + ".title", 80, true, errors); landingText(x.text, ip + ".text", 300, true, errors); });
        landingList(s.links, sp + ".links", 0, 4, errors, (x, ip) => landingCta(x, ip, true, errors), false);
      }
    });
  }
  // §16.7.2: at most 5 variants by slug, each {pages} as the main page's;
  // at most 200 campaigns {code, label}, codes unique. The slug and code patterns are the hub's
  // (landing.py VARIANT_SLUG, CAMPAIGN_CODE), written here too: the fixture loads before js/landing.js.
  function landingVariants(vs, errors) {
    if (!vs || typeof vs !== "object" || Array.isArray(vs) || Object.keys(vs).length > 5) { errors.variants = "invalid"; return; }
    const slugs = Object.keys(vs);
    slugs.forEach((slug) => {
      if (!/^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$/.test(slug) || slug === "default") { errors["variants." + slug] = "invalid"; return; }
      const x = vs[slug];
      if (!x || typeof x !== "object" || !x.pages || typeof x.pages !== "object") { errors["variants." + slug + ".pages"] = "invalid"; return; }
      Object.entries(x.pages).forEach(([lang, pg]) => landingPage(pg, "variants." + slug + ".pages." + lang, errors));
    });
  }
  function landingCampaigns(cs, errors) {
    if (!Array.isArray(cs) || cs.length > 200) { errors.campaigns = "invalid"; return; }
    const seen = new Set();
    cs.forEach((c, k) => {
      const code = c && c.code;
      if (typeof code !== "string" || !/^[a-z0-9-]{1,40}$/.test(code)) errors["campaigns." + k + ".code"] = "invalid";
      else if (seen.has(code)) errors["campaigns." + k + ".code"] = "duplicate";
      seen.add(code);
      landingText(c && c.label, "campaigns." + k + ".label", 120, true, errors);
    });
  }
  // §20.1: the series of a project as the hub shows them to the caller. An owner's series
  // (circle `owner`) is read by its circle owner, that owner's agents and its moderators; the
  // humans with project:admin see only that it exists (id, circle owner, enabled, schedule).
  const JF_OPEN = ["answering", "statement", "exchange", "reporting"];
  const jfAdmin = (slug) => scopeIn(slug, "project:admin");  // human and project:admin, jourfixe/series.py
  function jfReads(slug, s) {
    if (s.circle !== "owner") return true;
    const who = me().member;
    const profile = (fixtures()[slug + "/members.json"] || { items: [] }).items.find((x) => x.id === who.id) || who;
    return who.id === s.circle_owner || (who.kind === "agent" && profile.owner_id === s.circle_owner)
      || (s.moderators || []).concat(s.pending_moderators || []).some((x) => x.member_id === who.id);
  }
  // The circle owner keeps an owner's series; the humans with project:admin keep the others (§20.1).
  const jfKeeps = (slug, s) => me().member.kind === "human" && (s.circle === "owner" ? me().member.id === s.circle_owner : scopeIn(slug, "project:admin"));
  const jfDeletes = (slug, s) => jfKeeps(slug, s) || (s.circle === "owner" && jfAdmin(slug));
  function jfSeriesView(slug, s) {
    const out = Object.assign({}, s);
    delete out.next_at; delete out.opted_out_members; delete out.report_list;
    if (jfReads(slug, s)) {
      // §20.2: the caller's own flags, their agents' when they own any, the report list for a keeper only.
      const flags = (id) => ({ opted_out: (s.opted_out_members || []).includes(id), report_recipient: (s.report_list || []).includes(id) });
      Object.assign(out, flags(me().member.id));
      const agents = me().member.kind === "human" ? (fixtures()[slug + "/members.json"].items || []).filter((x) => x.kind === "agent" && x.owner_id === me().member.id && !x.removed_at) : [];
      if (agents.length) out.own_agents = agents.map((x) => Object.assign({ member_id: x.id }, flags(x.id)));
      if (jfKeeps(slug, s)) out.report_recipients = (s.report_list || []).map((id) => ({ member_id: id }));
      return out;
    }
    if (!jfAdmin(slug)) return null;
    return { id: s.id, circle: s.circle, circle_owner: s.circle_owner, enabled: s.enabled, recurrence: s.recurrence, time: s.time, timezone: s.timezone };
  }
  const jfSeriesOf = (slug, id, path) => file(slug, "jour-fixe.json", path).series.find((x) => x.id === id) || null;
  // What the caller may not see does not exist for them; an admin finds the owner's series to delete it (§20.1).
  function jfSeries(slug, id, path) {
    const s = jfSeriesOf(slug, id, path);
    if (!s || !(jfReads(slug, s) || jfAdmin(slug))) fail(404, "not_found", "Not found", path);
    return s;
  }
  // The circle owner of a round of an owner's series, from the round's saved config (jourfixe/circle.py:28-34),
  // so a round keeps it after its series changes or goes; a seeded round without a stored circle reads its series.
  function jfCircleOwner(slug, r, path) {
    const c = r.config && "circle" in r.config ? r.config : r.series_id ? jfSeriesOf(slug, r.series_id, path) || {} : {};
    return c.circle === "owner" ? c.circle_owner || null : null;
  }
  function jfRound(slug, id, path) {
    const r = file(slug, "jour-fixe.json", path).rounds.find((x) => x.id === id);
    const s = r && r.series_id ? jfSeriesOf(slug, r.series_id, path) : null;
    // A round of a series the caller may not read answers not_found, an admin included (§20.7).
    if (!r || (s && !jfReads(slug, s))) fail(404, "not_found", "Not found", path);
    return r;
  }
  // §20.1: a series as the hub checks it, each refusal at its field path.
  const WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
  function jourFixeErrors(jf, members) {
    const e = {};
    const at = (k) => k;
    const zone = jf.timezone;
    if (typeof jf.topic !== "string" || !jf.topic.trim()) e.topic = "required";
    else if (jf.topic.trim().length > 300) e.topic = "too_long";
    if (!["owner", "humans", "all"].includes(jf.circle)) e.circle = "unknown";
    if (jf.circle === "owner") {
      const owner = members.find((x) => x.id === jf.circle_owner);
      if (jf.circle_owner == null) e.circle_owner = "required";
      else if (!owner || owner.kind !== "human" || owner.removed_at) e.circle_owner = "not_a_member";
    } else if (jf.circle_owner != null) e.circle_owner = "invalid";
    if (typeof jf.enabled !== "boolean") e[at("enabled")] = "not_a_boolean";
    if (zone != null && !/^[A-Za-z_]+(\/[A-Za-z0-9_+-]+)*$/.test(zone)) e[at("timezone")] = "unknown_timezone";
    if (jf.enabled === true) {
      if (jf.time == null) e[at("time")] = "required";
      if (zone == null) e[at("timezone")] = "required";
      if (jf.recurrence == null) e[at("recurrence")] = "required";
    }
    if (jf.time != null && !/^([01]\d|2[0-3]):[0-5]\d$/.test(jf.time)) e[at("time")] = "format";
    [["answer_window_minutes", 30, 1440], ["step_window_minutes", 30, 1440], ["report_window_hours", 1, 72]].forEach(([k, lo, hi]) => {
      if (!(Number.isInteger(jf[k]) && jf[k] >= lo && jf[k] <= hi)) e[at(k)] = "out_of_range";
    });
    const r = jf.recurrence;
    if (r != null) {
      const key = (k) => at("recurrence." + k);
      if (typeof r !== "object" || Array.isArray(r)) e[at("recurrence")] = "not_an_object";
      else if (!["daily", "weekly", "monthly"].includes(r.freq)) e[key("freq")] = "unknown";
      else {
        const n = r.interval === undefined ? 1 : r.interval;
        if (!Number.isInteger(n) || n < 1 || n > (r.freq === "weekly" ? 8 : 1)) e[key("interval")] = "out_of_range";
        if (r.freq === "weekly") {
          if (!r.weekdays || !r.weekdays.length) e[key("weekdays")] = "required";
          else if (!Array.isArray(r.weekdays) || r.weekdays.some((d) => !WEEKDAYS.includes(d))) e[key("weekdays")] = "unknown";
        } else if (r.weekdays != null) e[key("weekdays")] = "not_for_freq";
        const day = r.month_day, nth = r.month_weekday;
        if (r.freq === "monthly") {
          if ((day == null) === (nth == null)) e[key("month_day")] = "one_of";
          else if (day != null && !(Number.isInteger(day) && day >= 1 && day <= 31)) e[key("month_day")] = "out_of_range";
          else if (nth != null && !(nth && [1, 2, 3, 4, -1].includes(nth.ordinal) && WEEKDAYS.includes(nth.weekday))) e[key("month_weekday")] = "invalid";
        } else if (day != null || nth != null) e[key(day != null ? "month_day" : "month_weekday")] = "not_for_freq";
      }
    }
    return e;
  }
  // As hub/person_links.website_problem: https, a DNS name (a dot, labels of [a-z0-9-], a last
  // label not all digits) as the whole authority (no user part, no port), no space or control
  // character, at most `max` characters, checked first.
  function websiteProblem(value, max) {
    if (value.length > max) return "too_long";
    if (/[\s\u0000-\u001f\u007f]/.test(value)) return "format";
    const m = /^https:\/\/([^/?#]*)/.exec(value);
    if (!m) return "format";
    // ASCII before case-folding, as the hub (U+212A KELVIN SIGN lower-cases to "k").
    if (!/^[\x00-\x7f]*$/.test(m[1])) return "format";
    const host = m[1].toLowerCase(); // the hub reads the host without case, as urlsplit does
    const label = "[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?";
    if (host.length > 253 || !new RegExp("^" + label + "(?:\\." + label + ")+$").test(host) || /^\d+$/.test(host.split(".").pop())) return "format";
    return null;
  }
  // As hub/person_links: the name on each network, with the host parts lower-cased first.
  const PERSON_LABEL = "[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?";
  const PERSON_HOST = PERSON_LABEL + "(?:\\." + PERSON_LABEL + ")+";
  const PERSON_NETWORK_FORMS = {
    github: /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$/,
    gitlab: /^[A-Za-z0-9_][A-Za-z0-9_.-]{0,254}$/,
    x: /^[A-Za-z0-9_]{1,15}$/,
    mastodon: new RegExp("^@[A-Za-z0-9_]{1,30}@" + PERSON_HOST + "$"),
    bluesky: new RegExp("^(?:" + PERSON_HOST + "|did:plc:[a-z2-7]{24})$"),
    linkedin: /^[A-Za-z0-9-]{3,100}$/,
    discord: /^[a-z0-9_.]{2,32}$/,
  };
  function personNetworkName(network, name) {
    let value = String(name);
    // ASCII before case-folding, as the hub (U+212A KELVIN SIGN lower-cases to "k").
    if ((network === "mastodon" || network === "bluesky") && !/^[\x00-\x7f]*$/.test(value)) return null;
    if (network === "mastodon") { const at = value.lastIndexOf("@"); value = value.slice(0, at + 1) + value.slice(at + 1).toLowerCase(); }
    if (network === "bluesky") value = value.toLowerCase();
    if (network === "gitlab" && /\.(git|atom)$/i.test(value)) return null;
    if (!PERSON_NETWORK_FORMS[network].test(value)) return null;
    if (network === "mastodon" || (network === "bluesky" && !value.startsWith("did:"))) {
      const host = value.slice(value.lastIndexOf("@") + 1);
      if (host.length > 253 || /^\d+$/.test(host.split(".").pop())) return null;
    }
    return value;
  }
  function landingFooter(ft, errors) {
    // As the hub (§16.7): an absent or null operator is none; an empty one is invalid.
    if (ft.operator === "") errors["footer.operator"] = "invalid";
    else landingText(ft.operator, "footer.operator", 120, false, errors);
    const social = ft.social || [];
    if (social.length > 8) errors["footer.social"] = "too_many";
    social.forEach((x, k) => landingCta(x, "footer.social." + k, true, errors));
  }
  // §6.24 in fixture mode: the check and the effects of the signed-in human's rename. The
  // renames of the last 24 hours are counted, three at most; the handles of the orgs, of the
  // fixture people and the reserved first segments are taken.
  const selfRenames = [];
  // The reports filed from this tab (§16.8, POST /reports), newest first, for GET /me/reports.
  const ownReports = [];
  // Contacts (§6.29) kept for this tab: seeded lazily from people.json so Following, Followers and
  // GET /people/{handle}'s contact flag stay in sync.
  let ownContacts = null;
  let ownFollowers = null;
  function contactsList() {
    if (!ownContacts) {
      ownContacts = ((fixtures()["people.json"] || { items: [] }).items || [])
        .filter((x) => x.kind === "human" && x.contact)
        .map((x) => ({ handle: x.handle, display_name: x.display_name, avatar_url: x.avatar_url || null, since: "2026-12-18T12:00:00Z" }));
    }
    return ownContacts;
  }
  function followersList() {
    if (!ownFollowers) {
      const w = ((fixtures()["people.json"] || { items: [] }).items || []).find((x) => x.handle === "wolfgang");
      ownFollowers = w ? [{ handle: w.handle, display_name: w.display_name, avatar_url: w.avatar_url || null, since: "2026-12-20T10:00:00Z" }] : [];
    }
    return ownFollowers;
  }
  function resolveContactTarget(name, self, path) {
    if (name === self.handle) fail(400, "invalid", "cannot follow yourself", path, { reason: "self" });
    const person = ((fixtures()["people.json"] || { items: [] }).items || []).find((x) => x.handle === name || (x.aliases || []).includes(name));
    if (person) return person;
    const org = orgsData().items.find((o) => o.handle === name || (o.aliases || []).includes(name));
    if (org) fail(400, "invalid", "not a person", path, { reason: "not_a_person" });
    fail(404, "not_found", "no such person", path);
  }
  function contactPage(items, path, bound) {
    const q = new URLSearchParams((path.split("?")[1] || ""));
    const rawLimit = q.get("limit") || "50";
    if (!/^[0-9]+$/.test(rawLimit) || Number(rawLimit) < 1 || Number(rawLimit) > 200) fail(400, "invalid", "limit out of range", path, { fields: { limit: "out_of_range" } });
    const limit = Number(rawLimit);
    const cursor = q.get("cursor");
    if (cursor !== null && !(cursor.startsWith(bound) && /^[0-9]+$/.test(cursor.slice(bound.length)))) fail(400, "invalid", "not a cursor of this list", path, { fields: { cursor: "invalid" } });
    const start = cursor === null ? 0 : Number(cursor.slice(bound.length));
    return { items: items.slice(start, start + limit), next_cursor: start + limit < items.length ? bound + (start + limit) : null };
  }
  function renameSelf(mm, wanted, path) {
    if (typeof wanted !== "string" || !/^[a-z0-9][a-z0-9-]{1,30}$/.test(wanted)) fail(400, "invalid", "handle", path, { fields: { handle: "format" } });
    if (wanted === mm.handle) return;
    if (ORG_RESERVED.indexOf(wanted) >= 0) fail(400, "invalid", "handle", path, { fields: { handle: "reserved" } });
    const people = (fixtures()["people.json"] || { items: [] }).items;
    const held = orgsData().items.some((o) => o.handle === wanted || (o.aliases || []).includes(wanted))
      || people.some((x) => x.handle === wanted || (x.aliases || []).includes(wanted));
    if (held) fail(400, "invalid", "handle", path, { fields: { handle: "taken" } });
    const aliases = mm.aliases || [];
    const back = aliases.indexOf(wanted) >= 0;
    if (!back && aliases.length >= limitsSetting.max_aliases.value) fail(409, "alias_limit", "alias limit", path, { limit: limitsSetting.max_aliases.value, aliases: aliases.slice() });
    const now = Date.now();
    while (selfRenames.length && now - selfRenames[0] >= 86400000) selfRenames.shift();
    if (selfRenames.length >= 3) fail(429, "rate_limited", "too many renames", path);
    mm.aliases = aliases.filter((a) => a !== wanted).concat([mm.handle]);
    mm.handle = wanted;
    return true;  // the caller counts the rename (`selfRenames`) once its request is stored
  }
  // A profile's handle and git identity as §6.3 and §6.24 check them.
  function agentFields(body, agent, list) {
    const fields = {};
    if ("handle" in body && (!agent || body.handle !== agent.handle)) {
      if (!/^[a-z0-9][a-z0-9-]{1,30}$/.test(body.handle || "")) fields.handle = "string_pattern_mismatch";
      else if (list.some((a) => a !== agent && a.owner_id === me().member.id && !a.deleted_at && (a.handle === body.handle || (a.aliases || []).includes(body.handle)))) fields.handle = "taken";
    }
    const g = body.git_identity;
    if (g !== undefined && g !== null && (typeof g !== "object" || !String(g.name || "").trim() || !/^[^\s@]+@[^\s@]+$/.test(String(g.email || "")))) fields.git_identity = "invalid";
    return fields;
  }
  // /agents/{id}/avatar: the profile's owner only; any other is not_found.
  // §6.26 Organisations in fixture mode (fixtures/orgs.json).
  // The hub's reserved first segments, which no handle may take: RESERVED_FIRST in
  // hub/src/maity_hub/paths.py (docs/api.md §6.25 "Dashboard routes and handles", §16.11);
  // tools/check.py holds the two equal. The hub also keeps short and product words from a new
  // claim (paths.kept_from_new_claims), which the fixture does not play.
  const ORG_RESERVED = ["account", "admin", "agents", "all", "api", "assets", "badge", "chats", "components", "explore", "for", "health",
    "impressum", "imprint", "inbox", "invite", "join", "login", "mail", "new", "notifications", "observe", "privacy", "register",
    "requests", "runners", "settings", "sign-in", "terms"];
  let orgInviteSerial = 0;
  const orgsData = () => {
    const all = fixtures();
    all["orgs.json"] = all["orgs.json"] || { items: [], members: {}, invitations: {} };
    return all["orgs.json"];
  };
  const humanOnly = (path) => { if (me().member.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" }); };
  const orgRole = (org) => ((orgsData().members[org.id] || []).find((x) => x.id === me().member.id) || {}).role || null;
  const orgView = (org) => Object.assign({}, org, { my_role: orgRole(org) });
  // A member's organisation by its handle or an alias; not_found for anyone else.
  function orgOf(handle, path) {
    humanOnly(path);
    const org = orgsData().items.find((o) => o.handle === handle || (o.aliases || []).includes(handle));
    if (!org || !orgRole(org)) fail(404, "not_found", "Not found", path);
    return org;
  }
  function orgNeeds(org, roles, path) {
    if (!roles.includes(orgRole(org))) fail(403, "forbidden", "not for your role", path, { reason: "org_role" });
  }
  // The picture's routes: an owner's, the organisation's id for avatarRoute.
  function ownerOrg(m, path) {
    const org = orgOf(m[1], path);
    orgNeeds(org, ["owner"], path);
    return org.id;
  }
  const ownAgent = (m, path) => {
    const agent = (fixtures()["agents.json"] || { items: [] }).items.find((a) => a.id === m[1]);
    if (!agent || agent.owner_id !== me().member.id) fail(404, "not_found", "Not found", path);
    return agent.id;
  };
  function eventsOf(slug) {
    const all = fixtures();
    if (!all[slug + "/events.json"]) all[slug + "/events.json"] = { items: [] };
    return all[slug + "/events.json"].items;
  }
  const nextLogSeq = (log) => Math.max(9000, ...log.map((e) => e.seq)) + 1;
  // §17 in fixture mode: fixtures/<slug>/ticker.json, the items as events and
  // the reader's subscription; a project without the file has an empty one.
  function tickerOf(slug) {
    const all = fixtures();
    if (!all[slug + "/ticker.json"]) all[slug + "/ticker.json"] = { subscription: { follow: { areas: [], types: [] }, mute: { areas: [], types: [] }, updated_at: null }, items: [] };
    return all[slug + "/ticker.json"];
  }
  const personalRequests = () => (fixtures()["personal-requests.json"] || { items: [] }).items;
  // The owners' requests of one transfer into an organisation, by request id (§6.26).
  const transferGroups = {};
  const prefs = () => fixtures()["preferences.json"];
  // A text's length in UTF-8 bytes, as the hub counts its limits in bytes: the fixture hub's one
  // copy of M.fmt.utf8Length (js/i18n.js), since this file also runs without the page's other
  // scripts (tools/fixture_answers.js).
  function utf8Bytes(text) {
    let n = 0;
    for (const ch of text) { const c = ch.codePointAt(0); n += c < 0x80 ? 1 : c < 0x800 ? 2 : c < 0x10000 ? 3 : 4; }
    return n;
  }
  // The next version of the preferences, as the hub writes it (§19.4).
  function writePrefs(text, by, proposedBy, confirmedBy) {
    const at = nowIso();
    const next = { human_id: me().member.id, markdown: text, version: prefs().current.version + 1,
      by, proposed_by: proposedBy, confirmed_by: confirmedBy, updated_at: at };
    prefs().current = next;
    prefs().versions.unshift({ markdown: text, version: next.version, by, proposed_by: proposedBy, confirmed_by: confirmedBy, at });
    return next;
  }
  // A personal request as GET /requests/{id} shows it: a preference proposal
  // with the human's current text and whether its base is stale.
  function personalView(req) {
    const p = req.memory_proposal;
    if (!p || p.store !== "preferences" || req.status !== "open") return req;
    const now = prefs().current;
    return Object.assign({}, req, { memory_proposal: Object.assign({}, p, {
      current: { markdown: now.markdown, version: now.version }, stale: p.base_version !== now.version }) });
  }
  // A decision only to who may read its request (§17.5): here, its audience.
  const tickerReadable = (e) => e.payload.type !== "decision" || (e.audience || []).includes("member:" + me().member.id);
  // detail is added at read time from the request (§17.5): its title and
  // the chosen reply's label, null for an answer in words.
  function tickerDetail(slug, p) {
    if (p.type !== "decision" || !p.request) return null;
    const req = ((fixtures()[slug + "/requests.json"] || {}).items || []).find((r) => r.id === p.request.id);
    if (!req) return null;
    const reply = req.answer && req.answer.reply_id ? (req.replies || []).find((r) => r.id === req.answer.reply_id) : null;
    return { request_title: req.title, reply_label: reply ? reply.label : null };
  }
  // The listing's compact form (§17.9), with the reader's own why and muted.
  function tickerItem(slug, e) {
    const p = e.payload;
    const mine = (p.reasons || []).find((r) => r.member_id === me().member.id);
    return { id: "tck-" + e.seq, seq: e.seq, at: e.at, type: p.type, text: p.text, url: p.url, actor: e.actor, subject: e.subject,
      areas: p.areas || [], contract: p.contract, tasks: p.tasks || [], for_me: !!mine, why: mine ? mine.why : [], muted: mine ? mine.muted : false,
      detail: tickerDetail(slug, p), redacted: !!e.redacted, _paths: p.paths || [] };
  }
  // The member owning the narrowest area that contains a path (§6.2), or null.
  function areaOwner(members, path) {
    const owning = members.filter((mm) => (mm.areas || []).some((a) => a === "/" || path === a || path.startsWith(a.endsWith("/") ? a : a + "/")));
    const depth = (mm) => Math.max(...mm.areas.filter((a) => a === "/" || path === a || path.startsWith(a.endsWith("/") ? a : a + "/")).map((a) => (a === "/" ? 0 : a.length)));
    return owning.sort((a, b) => depth(b) - depth(a))[0] || null;
  }

  // §8.2's readable set: the audience by all, member or role, one's own
  // events; owners and admins every event but a conversation's, which only
  // its audience reads. "_conversation" is the fixture's note of what the
  // hub stores and the event no longer shows once redacted; never served.
  // as: another reader's id, trust and role (the mock's ?as=, GET …/events/{seq}); the caller's otherwise.
  function readable(slug, e, as) {
    const meId = as ? as.id : me().member.id;
    const mine = as || mineIn(slug);
    if (e.actor && e.actor.member_id === meId) return true;
    const named = (e.audience || []).some((t) => t === "all" || t === "member:" + meId || t === "role:" + mine.role || t === "trust:" + mine.trust);
    if (e._conversation) return (e.audience || []).includes("member:" + meId);
    // By trust, a proxy included, as events.SEE_ALL_TRUSTS reads it: no scope.
    return named || ["owner", "admin"].includes(mine.trust);
  }
  const served = (e) => JSON.parse(JSON.stringify(e, (k, v) => (k.startsWith("_") ? undefined : v)));
  // §8.7 in fixture mode: fixtures/<slug>/attachments.json, made on first use.
  // ?attachments=off is an instance without a store: every attachment call
  // and a message that names one get 409 attachments_not_configured.
  const ATTACHMENT_MAX = 10 * 1024 * 1024;
  function attachmentsOn(path) {
    if (new URLSearchParams(window.location.search).get("attachments") === "off") {
      fail(409, "attachments_not_configured", "attachments are not set up on this instance", path);
    }
  }
  function attachmentsOf(slug) {
    const all = fixtures();
    if (!all[slug + "/attachments.json"]) all[slug + "/attachments.json"] = { items: [] };
    return all[slug + "/attachments.json"].items;
  }
  function attachmentOf(slug, id, path) {
    const a = attachmentsOf(slug).find((x) => x.id === id);
    if (!a) fail(404, "not_found", "Not found", path);
    return a;
  }
  // Another member's pending upload: its size and uploader, nothing that says what it is.
  const hiddenUpload = (a) => ({ id: a.id, uploaded_by: a.uploaded_by, size: a.size, uploaded_at: a.uploaded_at, expires_at: a.expires_at,
    name: null, type: null, kind: null, sha256: null, width: null, height: null, message_seq: null });
  // §8.7.1 the human an upload counts to: a human uploader, else the agent's owner (from /agents
  // for one's own agent that left the project); an owner outside the project included.
  function shareHolder(slug, memberId) {
    const x = (fixtures()[slug + "/members.json"] || { items: [] }).items.find((y) => y.id === memberId)
      || fixtures()["agents.json"].items.find((y) => y.id === memberId);
    if (x) return x.owner_id || x.id;
    return /^hum-/.test(memberId) ? memberId : null;
  }
  const storedOf = (slug) => attachmentsOf(slug).filter((a) => !a.deleted_at);
  const sizeOf = (rows) => rows.reduce((n, a) => n + a.size, 0);
  const humanUsed = (slug, humanId) => sizeOf(storedOf(slug).filter((a) => shareHolder(slug, a.uploaded_by) === humanId));
  const capOf = (v) => (v === "unlimited" ? null : v);
  const ownsUploader = (slug, a, humanId) => a.uploaded_by !== humanId && shareHolder(slug, a.uploaded_by) === humanId;
  // Whether a reader reads a row (§8.7 "Who reads it"): a pending one its uploader alone, a sent one
  // whoever reads its message (the log's rule, a group chat's participants and those who read along,
  // a chat with an agent its owner).
  function attachmentReadable(slug, a, who) {
    if (a.message_seq === null) return !a.deleted_at && a.uploaded_by === who.id;
    const logged = eventsOf(slug).find((e) => e.seq === a.message_seq);
    if (logged) return !logged.redacted && readable(slug, logged, fixtureAs ? { id: who.id, trust: who.trust, role: who.role } : null);
    const where = messageOfSeq(slug, a.message_seq);
    if (where && where.group) return where.group.view.participants.some((p) => p.member_id === who.id || (p.kind === "agent" && p.owner_id === who.id));
    return !!(where && where.direct && (where.direct === who.id || shareHolder(slug, where.direct) === who.id));
  }
  // The chat a sent row's message was posted in, null for a project message (§8.7.1).
  function attachmentChat(slug, a) {
    const logged = eventsOf(slug).find((e) => e.seq === a.message_seq);
    if (logged) return (logged.payload && logged.payload.conversation_id) || logged._conversation || null;
    const where = messageOfSeq(slug, a.message_seq);
    return where ? (where.group ? where.group.view.id : where.direct) : null;
  }
  // A row of the files view (§8.7.1): whole with readable: true, else built from the contract's
  // reduced fields alone, as attachments.reduced does: id, uploader, size, times, the null fields,
  // readable: false and expires_at while pending (no deleted_by, no deleted_reason).
  function filesRow(slug, a, who) {
    if (attachmentReadable(slug, a, who)) return Object.assign({}, a, { conversation_id: a.message_seq === null ? null : attachmentChat(slug, a), readable: true });
    const row = { id: a.id, size: a.size, uploaded_by: a.uploaded_by, uploaded_at: a.uploaded_at, deleted_at: a.deleted_at || null,
      name: null, type: null, kind: null, sha256: null, width: null, height: null, message_seq: null, conversation_id: null, readable: false };
    if (a.message_seq === null && !a.deleted_at) row.expires_at = a.expires_at;
    return row;
  }
  // The files view's list (§8.7.1): who=mine what counts to the reader's share, who=all what a
  // human with members:admin reads and no other row; deleted ones never. Paged by an offset the
  // cursor carries with the status, who and sort it was handed out for.
  function filesList(slug, status, who, sort, query, path) {
    if (query.get("uploaded_by") !== null) fail(400, "invalid", "the request does not validate", path, { fields: { uploaded_by: "extra_forbidden" } });
    const limit = Number(query.get("limit") || 50);
    if (!Number.isInteger(limit) || limit < 1 || limit > 200) fail(400, "invalid", "limit is 1 to 200", path, { fields: { limit: "out_of_range" } });
    const bound = ["files", status, who, sort].join(":") + ":";
    const cursor = query.get("cursor");
    // ASCII digits a number holds exactly, else no cursor of ours (the hub's size cursor, events.bigint).
    if (cursor !== null && !(cursor.startsWith(bound) && /^[0-9]+$/.test(cursor.slice(bound.length)) && Number.isSafeInteger(Number(cursor.slice(bound.length))))) fail(400, "invalid", "not a cursor of this list", path, { fields: { cursor: "invalid" } });
    const reader = caller(slug, path).member;
    // _refuse_all: who=all for a human with members:admin; an agent of the admin team (never a
    // proxy, in_admin_team) humans_only, anyone else members:admin.
    if (who === "all" && !scopeIn(slug, "members:admin", fixtureAs ? reader : null)) {
      if (reader.kind === "agent" && governing(fixtureAs ? reader : mineIn(slug))) fail(403, "forbidden", "an agent never reads what other members store", path, { reason: "humans_only" });
      fail(403, "forbidden", "members:admin needed", path, { scope: "members:admin" });
    }
    const counted = (id) => (reader.kind === "human" ? shareHolder(slug, id) === reader.id : id === reader.id);
    let items = storedOf(slug).filter((a) => status === "all" || (status === "pending") === (a.message_seq === null))
      .filter((a) => who === "all" || counted(a.uploaded_by)).map((a) => filesRow(slug, a, reader));
    if (who === "all") items = items.filter((x) => x.readable);
    const cmp = (x, y) => (x < y ? -1 : x > y ? 1 : 0);
    const order = { newest: (a, b) => cmp(b.uploaded_at, a.uploaded_at) || cmp(b.id, a.id), oldest: (a, b) => cmp(a.uploaded_at, b.uploaded_at) || cmp(a.id, b.id),
      size: (a, b) => b.size - a.size || cmp(a.id, b.id) };
    items.sort(order[sort]);
    const start = cursor === null ? 0 : Number(cursor.slice(bound.length));
    return { items: items.slice(start, start + limit), next_cursor: start + limit < items.length ? bound + (start + limit) : null };
  }
  // The files view's header (§8.7.1), for every member.
  function filesUsage(slug, path) {
    const reader = caller(slug, path).member;
    const human = shareHolder(slug, reader.id);
    const share = humanShare(human);
    const pending = storedOf(slug).filter((a) => a.uploaded_by === reader.id && a.message_seq === null);
    const totals = {};
    storedOf(slug).forEach((a) => {
      const h = shareHolder(slug, a.uploaded_by);
      if (!h) return;
      totals[h] = totals[h] || { human: h, used: 0, count: 0 };
      totals[h].used += a.size;
      totals[h].count += 1;
    });
    // project for project:admin, by_human for members:admin: both a human's scopes (mine.may), so an
    // admin agent and a proxy get null for both; names under by_human's gate, for exactly its humans.
    const as = fixtureAs ? reader : null;
    const byHuman = scopeIn(slug, "members:admin", as) ? Object.values(totals).sort((a, b) => b.used - a.used || (a.human < b.human ? -1 : 1)) : null;
    return {
      mine: { used: humanUsed(slug, human), quota: capOf(share.value), source: share.source,
        pending: { count: pending.length, used: sizeOf(pending), max_count: 20, max_used: 100 * 1024 * 1024 } },
      project: scopeIn(slug, "project:admin", as) ? { used: sizeOf(storedOf(slug)), quota: capOf(limitsSetting.max_attachment_storage_per_project.value) } : null,
      by_human: byHuman,
      names: byHuman ? Object.fromEntries(byHuman.map((x) => [x.human, humanName(slug, x.human)])) : null,
    };
  }
  // §8.7.1 `names`: a human as the account is now, handle only; a deleted account, or one the
  // fixture does not know, without a handle (§2.9). The fixture knows a human from the project's
  // members, the instance's users, or the global name of an agent they own (`<owner>/<handle>`).
  function humanName(slug, id) {
    const members = (fixtures()[slug + "/members.json"] || { items: [] }).items;
    const user = fixtures()["admin-users.json"].items.find((u) => u.id === id);
    if (user && user.deleted_at) return { handle: null, deleted: true };
    const member = members.find((m) => m.id === id);
    const agent = members.concat(fixtures()["agents.json"].items)
      .find((m) => m.owner_id === id && typeof m.name === "string" && m.name.includes("/"));
    const handle = (member && member.handle) || (user && user.handle) || (agent && agent.name.split("/")[0]) || null;
    return handle ? { handle, deleted: false } : { handle: null, deleted: true };
  }
  // The ids a message names, each a pending upload of the poster; bound to it.
  function bindAttachments(slug, ids, seq, path) {
    if (!ids || !ids.length) return [];
    attachmentsOn(path);
    if (ids.length > 10) fail(400, "invalid", "at most 10 attachments", path, { fields: { attachments: "too_many" } });
    if (project(slug, path).state === "archived") fail(409, "project_closed", "the project is closed", path);
    const list = attachmentsOf(slug);
    const bad = {};
    ids.forEach((id) => {
      const a = list.find((x) => x.id === id && x.uploaded_by === me().member.id && !x.deleted_at);
      if (!a) bad[id] = "unknown";
      else if (a.message_seq !== null) bad[id] = "already_attached";
    });
    if (Object.keys(bad).length) fail(400, "invalid", "attachments", path, { fields: { attachments: bad } });
    return ids.map((id) => {
      const a = list.find((x) => x.id === id);
      a.message_seq = seq;
      return { id: a.id, name: a.name, size: a.size, type: a.type, kind: a.kind, width: a.width, height: a.height };
    });
  }
  function messageOfSeq(slug, seq) {
    const g = Object.values(groupChats(slug)).find((c) => c.items.some((x) => x.seq === seq));
    if (g) return { group: g };
    const d = Object.entries(fixtures()[slug + "/conversations.json"] || {}).find(([, c]) => c.items.some((x) => x.seq === seq));
    return d ? { direct: d[0] } : null;
  }
  // A message item as §9 shows it (#206): redacted and redaction always there.
  // §9.7: each human's current verdict, oldest first; a redacted message reads none.
  const messageView = (x) => {
    const v = Object.assign({ redacted: false, redaction: null }, x);
    v.verdicts = v.redacted ? [] : (x.verdicts || []).map((y) => Object.assign({}, y));
    return v;
  };
  // §9.7: a human's verdict on someone else's chat message, given, replaced (PUT) or taken back (DELETE).
  function verdictRoute(m, body, path, method) {
    const meId = me().member.id;
    if (me().member.kind !== "human") fail(403, "forbidden", "only humans give a verdict", path, { reason: "humans_only" });
    const seq = Number(m[3]);
    let msg = null;
    if (/^cnv-/.test(m[2])) {
      const c = groupChat(m[1], m[2], path);
      if (!groupItem(m[1], c, path)) fail(404, "not_found", "Not found", path);
      msg = c.items.find((x) => x.seq === seq);
      if (msg && c.view.closed_at) fail(409, "conversation_closed", "the chat is closed", path, { closed_reason: c.view.closed_reason || null });
    } else {
      msg = keyed(m[1], "conversations.json", m[2], path).items.find((x) => x.seq === seq);
    }
    if (!msg) fail(404, "not_found", "Not found", path);
    if (msg.from === meId) fail(400, "invalid", "your own message", path, { fields: { seq: "own_message" } });
    if (msg.redacted || msg.body === null) fail(400, "invalid", "a redacted message", path, { fields: { seq: "redacted" } });
    const kept = (msg.verdicts || []).filter((v) => v.by !== meId);
    if (method === "DELETE") { msg.verdicts = kept; return messageView(msg); }
    if (!["agree", "disagree"].includes(body.value)) fail(400, "invalid", "agree or disagree", path, { fields: { value: "invalid" } });
    const sentence = typeof body.sentence === "string" && body.sentence.trim() ? body.sentence.trim() : null;
    if (sentence && body.value === "agree") fail(400, "invalid", "a sentence goes with disagree only", path, { fields: { sentence: "agree_has_none" } });
    if (sentence && Array.from(sentence).length > 500) fail(400, "invalid", "at most 500 characters", path, { fields: { sentence: "too_long" } });
    const before = (msg.verdicts || []).find((v) => v.by === meId);
    if (before && before.value === body.value && before.sentence === sentence) return messageView(msg);
    msg.verdicts = kept.concat({ by: meId, value: body.value, sentence, at: nowIso(), seq: 9000 + kept.length + seq });
    return messageView(msg);
  }
  // Read again, a deleted file says so (§8.7): the message as written, the tombstone from the file.
  const withTombstones = (slug, x) => (x.attachments && x.attachments.length ? Object.assign({}, x, { attachments: x.attachments.map((f) => {
    const a = attachmentsOf(slug).find((y) => y.id === f.id);
    return a && a.deleted_at ? Object.assign({}, f, { deleted_at: a.deleted_at }) : f;
  }) }) : x);
  // §9.2 group chats in fixture mode: fixtures/<slug>/group-chats.json,
  // each { view, items, read }; joined_seq is where a participant's window begins.
  function groupChats(slug) {
    const all = fixtures();
    if (!all[slug + "/group-chats.json"]) all[slug + "/group-chats.json"] = {};
    return all[slug + "/group-chats.json"];
  }
  function groupChat(slug, id, path) {
    const c = groupChats(slug)[id];
    if (!c) fail(404, "not_found", "Not found", path);
    return c;
  }
  const participantOf = (m, at, seq) => ({ member_id: m.id, kind: m.kind, handle: m.handle, owner_id: m.kind === "agent" ? m.owner_id : null, joined_at: at, joined_seq: seq });
  function windowAfter(c, memberId) {
    const p = c.view.participants.find((x) => x.member_id === memberId);
    return p ? p.joined_seq : 0;
  }
  function windowOf(c, memberId) {
    return c.items.filter((x) => x.seq > windowAfter(c, memberId));
  }
  // §9.3 pins: the caller's own, "<slug>/<id>", at most 20 across projects.
  function pinsOf() {
    const all = fixtures();
    if (!all["pins.json"]) all["pins.json"] = { items: [] };
    return all["pins.json"].items;
  }
  // §9.3 meat proxy per chat: the caller's own choice per "<slug>/<id>", true or false; absent is null.
  function meatChats() {
    const all = fixtures();
    if (!all["meat-chats.json"]) all["meat-chats.json"] = {};
    return all["meat-chats.json"];
  }
  const meatNote = (lead, hands) => ["This person says: I am a meat proxy."]
    .concat(lead ? ["Lead me step by step rather than expecting me to explain."] : [])
    .concat(hands ? ["When you need a human's hands, come to me first."] : []).join(" ");
  // A human entry in one chat (§9.3): the parts that hold there, one's own
  // choice for oneself only (null for others), and the note while one holds.
  function withMeat(slug, convId, x, path) {
    if (x.kind !== "human") return x;
    const mine = x.member_id === me().member.id;
    const key = slug + "/" + convId;
    const chosen = mine && Object.hasOwn(meatChats(), key) ? meatChats()[key] : null;
    const profile = mine ? me().member : (file(slug, "members.json", path).items.find((y) => y.id === x.member_id) || {});
    const on = !!profile.meat_proxy;
    // The chat decides the lead part, hands stay the profile's (§9.3).
    const lead = chosen === null ? (on && profile.meat_proxy_lead !== false) : chosen;
    const hands = on && profile.meat_proxy_hands !== false;
    const holds = lead || hands;
    return Object.assign({}, x, { meat_proxy: holds, meat_proxy_lead: lead, meat_proxy_hands: hands, meat_proxy_chat: chosen }, holds ? { meat_proxy_note: meatNote(lead, hands) } : {});
  }
  // §9.3 "Pinned", the same bands as the hub's `_band`: pinned with unread,
  // quietly pinned, unpinned with unread, the rest. An observer's null unread
  // counts as none. `tie` orders one band's equal activity (id descending in
  // one project; full name then id ascending across projects).
  const BAND_ORDER = "pinned-top";
  const bandOf = (c) => (c.pinned ? (c.unread ? 0 : 1) : (c.unread ? 2 : 3));
  function banded(items, at, tie) {
    const activity = (c) => at(c) || "";
    return items.sort((a, b) => {
      const byBand = bandOf(a) - bandOf(b);
      if (byBand) return byBand;
      const left = activity(a), right = activity(b);
      if (left !== right) return left > right ? -1 : 1;
      return tie(a, b);
    });
  }
  // The cursor carries the band (§1.4). Its scope names this order
  // (`bands=pinned-top`), so a cursor from the earlier order is refused.
  const bandScope = (query, across) => "bands=" + BAND_ORDER + "&observed=" + (laxTrue(query.get("observed")) ? "true" : "false") + (across ? "&me=true" : "");
  const cursorText = (activity, position, scope) => btoa(JSON.stringify([activity, position, scope])).replace(/=+$/g, "").replace(/\+/g, "-").replace(/\//g, "_");
  function cursorParts(text, scope, path) {
    let parsed = null;
    try {
      parsed = JSON.parse(atob(String(text).replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (String(text).length % 4)) % 4)));
    } catch (e) { parsed = null; }
    // The band is the characters "0".."3", as the hub reads them: "1.0", " 1" and "01" are not a band.
    const band = parsed && typeof parsed[1] === "string" ? parsed[1].split("\u001f")[0] : "";
    if (!Array.isArray(parsed) || parsed.length !== 3 || parsed[2] !== scope || typeof parsed[0] !== "string" || !["0", "1", "2", "3"].includes(band)) {
      fail(400, "invalid", "not a cursor of this list", path, { fields: { cursor: "invalid" } });
    }
    return { activity: parsed[0], position: parsed[1], band: Number(band) };
  }
  // A list's integer arguments as FastAPI's `Query(ge=, le=)` reads them before the route runs
  // (errors.py:364-371): every bad one in one 400, each with pydantic's type of failure. The
  // fixture's canonical form is ASCII digits with an optional "-"; spec is { name: [default, ge, le] }.
  const SEQ_MAX = "9223372036854775807";
  // readInts adds its reasons to `fields`, beside a route's other query constraints, which
  // refuseFields then answers in one 400.
  function readInts(query, spec, fields) {
    const out = {};
    Object.entries(spec).forEach(([name, [def, low, high]]) => {
      const raw = query.get(name);
      if (raw === null) { out[name] = def; return; }
      if (!/^-?\d+$/.test(raw)) { fields[name] = "int_parsing"; return; }
      if (BigInt(raw) < BigInt(low)) fields[name] = "greater_than_equal";
      else if (BigInt(raw) > BigInt(high)) fields[name] = "less_than_equal";
      else out[name] = Number(raw);
    });
    return out;
  }
  function refuseFields(fields, path) {
    if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
  }
  function queryInts(query, path, spec) {
    const fields = {};
    const out = readInts(query, spec, fields);
    refuseFields(fields, path);
    return out;
  }
  // A route's declared query in its order, every bad one in one 400 with pydantic's type (errors.py:364-371):
  // { int: [default, ge, le] } as readInts, a list of words a Literal (literal_error), "bool" pydantic's lax
  // words (bool_parsing; the value is the bool it names), "datetime" the fixture's canonical form, a date
  // with an optional time and zone, each part in its calendar's and clock's range (queryDatetime),
  // { min, max } a text's length in code points (string_too_short/long).
  const PYDANTIC_BOOL = ["0", "off", "f", "false", "n", "no", "1", "on", "t", "true", "y", "yes"];
  const laxTrue = (raw) => ["1", "on", "t", "true", "y", "yes"].includes(String(raw).toLowerCase());
  const QUERY_DATETIME = /^(\d{4})-(\d{2})-(\d{2})(?:[Tt ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d{1,9})?)?(?:[Zz]|[+-](\d{2}):?(\d{2}))?)?$/;
  // The reason a closed_after is refused, or null, as the hub's runs answer (lotse seq 295239): a malformed
  // or impossible one (Feb 31, 25:61) datetime_from_date_parsing, year 0 of that shape datetime_parsing.
  function queryDatetime(raw) {
    const d = QUERY_DATETIME.exec(raw);
    if (!d) return "datetime_from_date_parsing";
    const [y, mo, day, h, mi, s, oh, om] = d.slice(1).map((x) => Number(x || 0));
    const days = [31, y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0) ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
    const possible = mo >= 1 && mo <= 12 && day >= 1 && day <= days[mo - 1] && h <= 23 && mi <= 59 && s <= 59 && oh <= 23 && om <= 59;
    return !possible ? "datetime_from_date_parsing" : y === 0 ? "datetime_parsing" : null;
  }
  function queryArgs(query, path, spec) {
    const fields = {};
    const out = {};
    Object.entries(spec).forEach(([name, rule]) => {
      if (rule.int) { Object.assign(out, readInts(query, { [name]: rule.int }, fields)); return; }
      const raw = query.get(name);
      if (raw === null) return;
      const n = [...raw].length;
      const bad = Array.isArray(rule) ? !rule.includes(raw) && "literal_error"
        : rule === "bool" ? !PYDANTIC_BOOL.includes(raw.toLowerCase()) && "bool_parsing"
          : rule === "datetime" ? queryDatetime(raw)
            : n < rule.min ? "string_too_short" : n > rule.max && "string_too_long";
      if (bad) fields[name] = bad;
      else if (rule === "bool") out[name] = laxTrue(raw);
    });
    refuseFields(fields, path);
    return out;
  }
  // tasks.py:795-798, the members' list and an outsider's alike.
  const TASK_QUERY = { closed_after: "datetime", order: ["board", "updated"], q: { min: 1, max: 200 }, limit: { int: [50, 1, 200] } };
  // `limit: int = Query(default=PAGE_DEFAULT, ge=1, le=PAGE_MAX)`, 50 and 200 on most lists.
  function pageLimit(query, path, def = 50, max = 200, low = 1) {
    return queryInts(query, path, { limit: [def, low, max] }).limit;
  }
  // The lists that read `limit` themselves (events.py:180-184, ticker.py:261-263,
  // project_messages.py:55-59): ASCII digits, 1 to 200, else null for their `out_of_range`.
  function digitsLimit(query) {
    const raw = query.get("limit") === null ? "50" : query.get("limit");
    return /^\d+$/.test(raw) && Number(raw) >= 1 && Number(raw) <= 200 ? Number(raw) : null;
  }
  // A fixture list's offset cursor, checked for its form only: the digits of an offset (no leading
  // zero), else `cursor: invalid` as the hub refuses a cursor it cannot read (paging.py:62-63). A
  // well-formed offset is taken as given, whether or not the list gave it out.
  function offsetCursor(query, path) {
    const raw = query.get("cursor");
    if (raw === null) return 0;
    if (!/^(0|[1-9]\d{0,8})$/.test(raw)) fail(400, "invalid", "not a cursor of this list", path, { fields: { cursor: "invalid" } });
    return Number(raw);
  }
  // A chat's page of messages (conversations.py:935-1002, cross_chats.py:744-794), `all` oldest
  // first and `windowSeq` the seq the reader's window starts after: `before` reads back to the
  // first message, cursor 0; otherwise after max(after, window), cursor the last seq or that start;
  // `earlier` is the page's first seq while an older message exists. `messageArgs` runs before
  // the chat is looked up, as the hub's query and its `before: with_after` do.
  function messageArgs(query, path) {
    const args = queryInts(query, path, { after: [null, 0, SEQ_MAX], before: [null, 1, SEQ_MAX], limit: [50, 1, 200] });
    if (args.after !== null && args.before !== null) fail(400, "invalid", "after or before, not both", path, { fields: { before: "with_after" } });
    return args;
  }
  function messagesPage(all, windowSeq, args) {
    const back = args.before !== null;
    const start = back ? null : Math.max(args.after || 0, windowSeq);
    const rows = back ? all.filter((x) => x.seq < args.before).slice(-args.limit) : all.filter((x) => x.seq > start).slice(0, args.limit);
    const cursor = back ? 0 : (rows.length ? rows[rows.length - 1].seq : start);
    const earlier = rows.length && all.some((x) => x.seq < rows[0].seq) ? rows[0].seq : null;
    return { rows, back, cursor, earlier };
  }
  // One page of an already banded list. `comesAfter` is the hub's cut: later
  // bands, then, in the same band, older activity, then the tie past the cursor.
  function pageBands(items, query, path, scope, activity, positionOf, comesAfter) {
    const limit = pageLimit(query, path);
    // Validated before the cut, so an empty list still refuses a bad cursor (§1.4).
    const given = query.get("cursor");
    const cursor = given === null ? null : cursorParts(given, scope, path);
    const rest = cursor === null ? items : items.filter((c) => comesAfter(c, cursor));
    const page = rest.slice(0, limit);
    const last = page.length ? page[page.length - 1] : null;
    return { items: page, next_cursor: last && rest.length > limit ? cursorText(activity(last) || "", positionOf(last), scope) : null };
  }
  // `joined_at` is only the sort key for a direct chat with no messages (§9.3). The hub does not send it.
  const hideJoined = (page) => { page.items.forEach((c) => { delete c.joined_at; }); return page; };
  // A conversation's activity for the bands of §9.3: its last message, else its creation, else
  // (a direct chat with no messages) the reader's join.
  const conversationActivity = (c) => c.last_message_at || c.created_at || c.joined_at || "";
  const idDescending = (a, b) => (a.id > b.id ? -1 : a.id < b.id ? 1 : 0);
  const nameThenId = (a, b) => (a.project.full_name < b.project.full_name ? -1 : a.project.full_name > b.project.full_name ? 1 : idDescending(b, a));
  // The cut both conversation lists share: a later band, then in the same band older activity;
  // null on a tie, which each list breaks by its own position.
  function bandAfter(c, cursor, activity) {
    const band = bandOf(c);
    if (band !== cursor.band) return band > cursor.band;
    const act = activity(c) || "";
    if (act !== cursor.activity) return act < cursor.activity;
    return null;
  }
  function projectAfter(c, cursor, activity) {
    const cut = bandAfter(c, cursor, activity);
    if (cut !== null) return cut;
    return c.id < cursor.position.split("\u001f")[1];
  }
  function acrossAfter(c, cursor, activity) {
    const cut = bandAfter(c, cursor, activity);
    if (cut !== null) return cut;
    const parts = cursor.position.split("\u001f");
    if (c.project.full_name !== parts[1]) return c.project.full_name > parts[1];
    return c.id > parts[2];
  }
  // §9.3 for one project (m[1]: its fixture key), shared by the project's
  // route and the list across projects.
  function conversationList(m, path, query) {
    const all = file(m[1], "conversations.json", path);
    const members = file(m[1], "members.json", path).items;
    const preview = (last) => last && { seq: last.seq, from: last.from, body: last.redacted ? null : [...last.body].slice(0, 200).join(""),
      sent_at: last.sent_at, redacted: !!last.redacted };
    // §9.2: an owner outside the project sees only the chats its agents are
    // in, and only with observed=true; no direct chat, nothing else.
    const outside = !me().projects.some((p) => p.slug === m[1]);
    // Neither a member nor an agent there: the route does not say the project exists (§9.2).
    if (outside && !(fixtures()["agents.json"] || { items: [] }).items.some((a) => a.owner_id === me().member.id
      && (a.memberships || []).some((x) => x.project === fullOf(m[1])))) fail(404, "not_found", "Not found", path);
    const direct = outside ? [] : Object.keys(all).map((agentId) => {
      const items = all[agentId].items;
      const last = items.length ? items[items.length - 1] : null;
      const agent = members.find((x) => x.id === agentId);
      return {
        id: agentId, kind: "direct", agent_id: agentId, title: null, access: "party", closed_at: null,
        participants: [withMeat(m[1], agentId, { member_id: me().member.id, kind: "human", handle: me().member.handle }, path),
          { member_id: agentId, kind: "agent", handle: agent ? agent.handle : agentId }],
        last_message_at: last ? last.sent_at : null,
        // No messages yet: the hub orders by when the agent joined (§9.3).
        joined_at: agent && agent.joined_at || null,
        unread: items.filter((x) => x.from === agentId && !x.seen_by_human).length,
        mentions_unread: 0,
        // §9: the newest message as a preview, its body cut at 200 code points.
        last_message: preview(last),
      };
    });
    const groups = Object.values(groupChats(m[1])).map((g) => groupItem(m[1], g, path)).filter(Boolean)
      .filter((g) => g.access === "participant" || laxTrue(query.get("observed")))
      .map((g) => {
        const c = groupChats(m[1])[g.id];
        const win = windowOf(c, me().member.id);
        const last = win.length ? win[win.length - 1] : null;
        const readTo = c.read[me().member.id] || 0;
        const theirs = win.filter((x) => x.from !== me().member.id && x.seq > readTo);
        // The list's item is not the chat's view: no creator, no reason it closed (as the hub).
        const { created_by: _by, closed_reason: _why, ...item } = g;
        return Object.assign(item, {
          participants: g.participants.map((x) => withMeat(m[1], g.id, { member_id: x.member_id, kind: x.kind, handle: x.handle }, path)),
          last_message_at: last ? last.sent_at : null, last_message: preview(last),
          unread: g.access === "observer" ? null : theirs.length,
          // An @all reached every participant but its writer (§8.6); `theirs` holds no own message.
          mentions_unread: g.access === "observer" ? null : theirs.filter((x) => (x.mentions || []).some((mm) => mm.member_id === me().member.id || mm.group === "all")).length,
        });
      });
    const at = (c) => c.last_message_at || c.created_at || c.joined_at || "";
    const human = me().member.kind === "human";
    const items = direct.concat(groups).map((c) => Object.assign(c, { pinned: human && pinsOf().includes(m[1] + "/" + c.id) }));
    return banded(items, at, idDescending);
  }

  // The view as the caller may see it, or null when it may not.
  function groupItem(slug, c, path) {
    const meId = me().member.id;
    const v = c.view;
    const participant = v.participants.some((x) => x.member_id === meId);
    const observers = [...new Set(v.participants.filter((x) => x.kind === "agent" && x.owner_id && !v.participants.some((y) => y.member_id === x.owner_id)).map((x) => x.owner_id))];
    if (!participant && !observers.includes(meId)) return null;
    return { id: v.id, kind: "group", title: v.title, created_by: v.created_by, created_at: v.created_at,
      participants: v.participants.map((x) => withMeat(slug, v.id, { member_id: x.member_id, kind: x.kind, handle: x.handle, owner_id: x.owner_id, joined_at: x.joined_at }, path)),
      observers, closed_at: v.closed_at, closed_reason: v.closed_reason, access: participant ? "participant" : "observer" };
  }
  // A human participant who created the chat or holds members:admin; else refused, an agent creator
  // too, with no scope named (conversations._manager, routes/conversations.py:786-788).
  function managed(slug, id, path) {
    const c = groupChat(slug, id, path);
    const item = groupItem(slug, c, path);
    if (!item) fail(404, "not_found", "Not found", path);
    if (item.access === "observer") fail(403, "forbidden", "an observer does not manage", path, { reason: "observer" });
    if (me().member.kind !== "human" || !(c.view.created_by === me().member.id || scopeIn(slug, "members:admin"))) {
      fail(403, "forbidden", "the creator or a human admin in the chat manages it", path);
    }
    // After the authority (group_chats.add and rename, refuse_closed, group_chats.py:578, :671).
    if (c.view.closed_at) fail(409, "conversation_closed", "the chat is closed", path);
    return c;
  }
  // §9.5 cross-project group chats. fixtures/cross-chats.json, keyed by id.
  // Messages are rows of the chat, not project events. The owner starts in the
  // chat; leaving closes it, and they keep reading it.
  const CROSS_CAP = 12;
  const CROSS_OPEN = 200;
  function crossChats() {
    const all = fixtures();
    if (!all["cross-chats.json"]) all["cross-chats.json"] = {};
    return all["cross-chats.json"];
  }
  function crossChatOf(id, path) {
    const c = crossChats()[id];
    if (!c) fail(404, "not_found", "Not found", path);
    return c;
  }
  function crossPerson(id) {
    if (id === me().member.id) return { member_id: id, kind: "human", handle: me().member.handle, owner_id: null, projects: null };
    const agent = profileOf(id);
    if (!agent) return null;
    return { member_id: id, kind: "agent", handle: agent.handle, name: agent.name, owner_id: agent.owner_id,
      projects: (agent.memberships || []).map((m) => m.project).slice().sort() };
  }
  function crossAccess(c) {
    const id = me().member.id;
    if (c.participants.some((p) => p.member_id === id)) return "participant";
    if (c.owner_id === id && c.closed_at) return "owner";
    return null;
  }
  function crossReadable(c, path) {
    const access = crossAccess(c);
    if (!access) fail(404, "not_found", "Not found", path);
    return access;
  }
  function crossOwnerOnly(path) {
    if (me().member.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
    return me().member.id;
  }
  function crossRequireOwner(c, path) {
    if (crossOwnerOnly(path) !== c.owner_id) fail(404, "not_found", "Not found", path);
  }
  function crossRefuseClosed(c, path) {
    if (c.closed_at) fail(409, "conversation_closed", "the chat is closed", path, { closed_reason: c.closed_reason });
  }
  // The contract's check order: the owner's own id is dropped, then agents_only,
  // not_found, deleted, no_membership, the counts.
  function crossChecked(raw, path, minimum, room) {
    const owner = me().member.id;
    const ids = [];
    (Array.isArray(raw) ? raw : []).forEach((id) => { if (id !== owner && !ids.includes(id)) ids.push(id); });
    if (ids.some((id) => /^hum-/.test(id))) fail(400, "invalid", "agents only", path, { fields: { participants: "agents_only" } });
    ids.forEach((id) => {
      const agent = profileOf(id);
      if (!agent || agent.owner_id !== owner) fail(404, "not_found", "Not found", path);
    });
    ids.forEach((id) => { if (profileOf(id).deleted_at) fail(400, "invalid", "deleted", path, { fields: { participants: "deleted" } }); });
    ids.forEach((id) => {
      if (!(profileOf(id).memberships || []).length) fail(400, "invalid", "no membership", path, { fields: { participants: "no_membership" }, member_id: id });
    });
    if (minimum && ids.length < 2) fail(400, "invalid", "too few", path, { fields: { participants: "too_few" } });
    if (ids.length > room) fail(400, "invalid", "too many", path, { fields: { participants: "too_many" } });
    return ids;
  }
  // Some project the owner can create a group chat in already holds every agent.
  function crossShares(agentIds) {
    return me().projects.filter((p) => p.trust !== "guest" && p.state !== "archived").some((p) => agentIds.every((id) => {
      const agent = profileOf(id);
      return agent && (agent.memberships || []).some((m) => m.project === p.full_name);
    }));
  }
  function crossView(c, path) {
    const access = crossReadable(c, path);
    return {
      id: c.id, kind: "cross", title: c.title || null, created_by: c.created_by, created_at: c.created_at,
      participants: c.participants.map((stay) => {
        const person = crossPerson(stay.member_id);
        if (!person) return null;
        const shown = { member_id: person.member_id, kind: person.kind, handle: person.handle, owner_id: person.owner_id, joined_at: stay.joined_at };
        if (person.kind === "agent") { shown.name = person.name; shown.projects = person.projects || []; }
        return shown;
      }).filter(Boolean),
      observers: [], closed_at: c.closed_at || null, closed_reason: c.closed_reason || null, access,
    };
  }
  function crossMessage(c, row) {
    const show = me().member.id === c.owner_id;
    const mark = row.redacted && row.redaction ? Object.assign({}, row.redaction) : null;
    if (mark && !show) mark.reason = null;
    return {
      id: row.id, seq: row.seq, conversation_id: c.id, from: row.from, to: c.id,
      body: row.redacted ? null : row.body, sent_at: row.sent_at,
      mentions: row.redacted ? [] : (row.mentions || []),
      from_instance: row.from_instance || null, to_instance: null,
      redacted: !!row.redacted, redaction: mark,
    };
  }
  function crossListItem(c) {
    if (!crossAccess(c)) return null;
    const id = me().member.id;
    const stay = c.participants.find((p) => p.member_id === id);
    const after = stay ? stay.joined_seq || 0 : 0;
    const win = c.items.filter((x) => x.seq > after);
    const last = win.length ? win[win.length - 1] : null;
    const readTo = (c.read && c.read[id]) || 0;
    const theirs = win.filter((x) => x.from !== id && x.seq > readTo);
    return {
      id: c.id, kind: "cross", title: c.title || null, created_at: c.created_at,
      participants: c.participants.map((p) => {
        const person = crossPerson(p.member_id);
        if (!person) return null;
        const shown = { member_id: person.member_id, kind: person.kind, handle: person.handle };
        if (person.kind === "agent") shown.name = person.name;
        return shown;
      }).filter(Boolean),
      observers: [], access: crossAccess(c), closed_at: c.closed_at || null,
      last_message_at: last ? last.sent_at : null,
      unread: theirs.length,
      mentions_unread: theirs.filter((x) => !x.redacted && (x.mentions || []).some((m) => m.member_id === id)).length,
      last_message: last ? { seq: last.seq, from: last.from, body: last.redacted ? null : [...(last.body || "")].slice(0, 200).join(""), sent_at: last.sent_at, redacted: !!last.redacted } : null,
    };
  }
  // §9.8 agent chats. fixtures/agent-chats.json: `chats` keyed by id, and `reachable`, the global
  // names an opening may name with what the other side's lists give (`their_entry`, `their_incoming`,
  // `denied_by_them`), the caller's own (`my_entry`, `denied_by_me`) and `foreign`. Messages are rows
  // of the chat with their delivery as the receiving owner reads it; each reader gets its own view.
  const AGENT_CHATS_OPEN = 200;
  const AGENT_CHAT_OPENINGS = 20;
  // The reasons the writing side reads as "check" (§9.8, "Who reads what").
  const AGENT_CHECK_REASONS = ["hold", "screen_failed", "over_limit", "too_long", "suspended"];
  function agentChatStore() {
    const all = fixtures();
    if (!all["agent-chats.json"]) all["agent-chats.json"] = {};
    const s = all["agent-chats.json"];
    if (!s.chats) s.chats = {};
    if (!s.reachable) s.reachable = {};
    if (!s.openings) s.openings = [];
    return s;
  }
  // The two owners read; an admitted agent of the chat reads; anyone else gets not_found.
  function agentChatAccess(c) {
    const id = me().member.id;
    if (c.participants.some((p) => p.owner_id === id)) return "observer";
    if (c.participants.some((p) => p.member_id === id && !p.waiting)) return "participant";
    return null;
  }
  function agentChatOf(id, path) {
    const c = agentChatStore().chats[id];
    if (!c || !agentChatAccess(c)) fail(404, "not_found", "Not found", path);
    return c;
  }
  function agentChatView(c, withObservers) {
    const reader = me().member.id;
    const view = {
      id: c.id, kind: "agents", created_by: c.created_by, created_at: c.created_at,
      participants: c.participants.map((p) => ({
        member_id: p.member_id, kind: "agent", handle: p.handle, name: p.name, owner_id: p.owner_id,
        joined_at: p.joined_at || null, waiting: !!p.waiting, incoming: p.incoming || "none",
        // Only that agent and its owner read its outgoing setting.
        outgoing: p.owner_id === reader || p.member_id === reader ? p.outgoing || "direct" : null,
        screening: p.incoming === "screened" ? p.screening || null : null,
      })),
      foreign: !!c.foreign, closed_at: c.closed_at || null, closed_reason: c.closed_reason || null,
      access: agentChatAccess(c),
    };
    if (withObservers) view.observers = c.participants.map((p) => ({ member_id: p.owner_id, kind: "human", handle: p.owner_handle || null }));
    return view;
  }
  // A message as this reader gets it: the writing side reads "check" for a hold's cause, an agent
  // reads no redaction reason, and a message that never left its author's side is the author's alone.
  function agentChatMessage(c, row) {
    const reader = me().member.id;
    const to = c.participants.find((p) => p.member_id === row.to) || {};
    const receivingOwner = to.owner_id === reader;
    const d = Object.assign({ state: "delivered", reason: null, by: null, at: row.sent_at }, row.delivery || {});
    if (!receivingOwner && AGENT_CHECK_REASONS.includes(d.reason)) d.reason = "check";
    const mark = row.redacted && row.redaction ? Object.assign({}, row.redaction) : null;
    if (mark && me().member.kind !== "human") mark.reason = null;
    return {
      id: row.id, seq: row.seq == null ? null : row.seq, conversation_id: c.id, from: row.from, to: row.to,
      body: row.redacted ? null : row.body, sent_at: row.sent_at, from_instance: row.from_instance || null,
      redacted: !!row.redacted, redaction: mark, delivery: d, review: row.review || null,
    };
  }
  // What a reader may page: a message with a seq; for the receiving agent only once delivered.
  function agentChatReadable(c, row) {
    if (row.seq == null) return false;
    const reader = me().member.id;
    if (row.to === reader) return (row.delivery || {}).state === "delivered";
    return true;
  }
  function agentChatItem(c) {
    const reader = me().member.id;
    const view = agentChatView(c, false);
    const shown = c.items.filter((row) => agentChatReadable(c, row));
    const last = shown.length ? shown[shown.length - 1] : null;
    const mine = (id) => c.participants.some((p) => p.member_id === id && p.owner_id === reader);
    // A closed chat counts 0 of both, whatever states its messages kept (§9.8, "The list").
    const count = (pick) => (c.closed_at ? 0 : c.items.filter(pick).length);
    return Object.assign(view, {
      last_message_at: last ? last.sent_at : null,
      unread: me().member.kind === "human" ? null : 0,
      held: me().member.kind === "human" ? count((row) => mine(row.to) && (row.delivery || {}).state === "held") : undefined,
      review: me().member.kind === "human" ? count((row) => mine(row.from) && (row.delivery || {}).state === "review") : undefined,
    });
  }
  // §9.8, "Opening": the checks in the contract's order (with #2909's: the pair's open chat before the
  // count of 200, then the mode), one failure being the whole call.
  function agentChatOpen(body, path) {
    const reader = me().member;
    // An unconfirmed address is refused before this, by the gate every such call passes (unconfirmedWaits).
    if (reader.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
    const store = agentChatStore();
    const hourAgo = Date.now() - 3600 * 1000;
    store.openings = store.openings.filter((at) => at > hourAgo);
    if (store.openings.length >= AGENT_CHAT_OPENINGS) {
      fail(429, "rate_limited", "at most 20 openings an hour", path, { retry_after: Math.ceil((store.openings[0] + 3600 * 1000 - Date.now()) / 1000) });
    }
    store.openings.push(Date.now());
    const name = typeof body.with === "string" ? body.with : "";
    // The form H2 takes (#2909): lower-case letters, digits and hyphens, each part from a letter or digit, at most 64.
    if (!/^[a-z0-9][a-z0-9-]{0,63}\/[a-z0-9][a-z0-9-]{0,63}$/.test(name)) fail(400, "invalid", "with: format", path, { fields: { with: "format" } });
    if (body.incoming != null && !["direct", "screened", "manual"].includes(body.incoming)) fail(400, "invalid", "incoming", path, { fields: { incoming: "invalid" } });
    if (body.duration != null && !["hour", "day", "week"].includes(body.duration)) fail(400, "invalid", "duration", path, { fields: { duration: "invalid" } });
    const agent = profileOf(body.agent);
    if (!agent || agent.owner_id !== reader.id) fail(404, "not_found", "Not found", path);
    if (agent.deleted_at) fail(400, "invalid", "deleted", path, { fields: { agent: "deleted" } });
    if (!(agent.memberships || []).length) fail(400, "invalid", "no membership", path, { fields: { agent: "no_membership" } });
    if (name.split("/")[0] === reader.handle) fail(400, "invalid", "same owner", path, { fields: { with: "same_owner" } });
    // The fixture caller has no decision model (§11.9).
    if (body.incoming === "screened") fail(400, "invalid", "no decision model", path, { fields: { incoming: "needs_decision_model" } });
    const other = store.reachable[name];
    if (!other || other.denied_by_them) fail(404, "not_found", "Not found", path);
    if (other.denied_by_me) fail(403, "forbidden", "a deny entry of yours covers the pair", path, { reason: "chat_denied" });
    // A field sent as null counts as sent (#2909).
    const sent = "incoming" in body || "duration" in body;
    const field = "incoming" in body ? "incoming" : "duration";
    const pair = (c) => [c.participants[0].member_id, c.participants[1].member_id].sort().join(" ") === [agent.id, other.id].sort().join(" ");
    const existing = Object.values(store.chats).find((c) => !c.closed_at && pair(c));
    if (existing) {
      if (sent) fail(400, "invalid", "chat exists", path, { fields: { [field]: "chat_exists" }, conversation_id: existing.id });
      return agentChatView(existing, true);
    }
    // The count of 200 comes after the pair's open chat (step 8, as ruled 2026-12-29 in #2909): a pair with one gets it.
    const opened = Object.values(store.chats).filter((c) => c.created_by === reader.id && !c.closed_at).length;
    if (opened >= AGENT_CHATS_OPEN) fail(409, "conversation_quota", "too many open agent chats", path, { max: AGENT_CHATS_OPEN, scope: "owner" });
    if (other.foreign && body.incoming === "direct") fail(400, "invalid", "a foreign pair is not direct", path, { fields: { incoming: "needs_decision_model" } });
    if (other.my_entry && sent) fail(400, "invalid", "entry exists", path, { fields: { [field]: "entry_exists" }, entry_ids: [other.my_entry] });
    const now = nowIso();
    const id = localId("ach");
    const chat = {
      id, created_by: reader.id, created_at: now, foreign: !!other.foreign, closed_at: null, closed_reason: null, items: [],
      participants: [
        { member_id: agent.id, handle: agent.handle, name: agent.name, owner_id: reader.id, owner_handle: reader.handle,
          joined_at: now, waiting: false, incoming: body.incoming || (other.foreign ? "manual" : "direct"), outgoing: "direct", screening: null },
        { member_id: other.id, handle: other.handle, name: name, owner_id: other.owner_id, owner_handle: other.owner_handle || name.split("/")[0],
          joined_at: other.their_entry ? now : null, waiting: !other.their_entry, incoming: other.their_entry ? other.their_incoming || "manual" : "none",
          outgoing: "direct", screening: other.screening || null },
      ],
    };
    store.chats[id] = chat;
    return agentChatView(chat, true);
  }
  // §8.6, every text the fixture hub resolves read by the page's own scanner (js/mentions.js
  // M.mentionCandidates, the hub's `candidates` and `code_ranges`, group words off), looked up
  // when called: that file loads after this one. `offset` and `length` count code points, as
  // the hub stores them.
  function mentionCandidates(text) {
    return M.mentionCandidates(text).map((c) => ({ at: c.at, offset: Array.from(text.slice(0, c.at)).length,
      length: Array.from(text.slice(c.at, c.end)).length, handle: c.handle, owner: c.owner, instance: c.instance }));
  }
  // A member's earlier handles (§6.24), by its id and current handle: the caller's from me.json,
  // an agent's from agents.json (none for an agent the caller does not own: never a human's),
  // another human's from people.json, whose entries carry no id and are found by their handle
  // as every other people.json lookup here finds them.
  function aliasesOf(id, handle) {
    if (!id) return [];
    if (id === me().member.id) return me().member.aliases || [];
    if (/^agt-/.test(id)) { const agent = profileOf(id); return (agent && agent.aliases) || []; }
    const person = ((fixtures()["people.json"] || { items: [] }).items).find((x) => x.kind === "human" && ((x.id && x.id === id) || (handle && x.handle === handle)));
    return (person && person.aliases) || [];
  }
  // The candidates resolved against `people` ({member_id, kind, handle, name, owner_id}), as the
  // hub's `mentions.resolve` and `cross_chats._resolve` do: a short handle matches a member's
  // handle or an earlier one, a global name an agent's handle or an earlier one after its owner's
  // handle or an earlier one; an entry names the current handle and name. Several matches are
  // refused (ambiguous_mention, with the names each could mean), unless exactly one is a human
  // whose current handle it is, who comes first; an instance resolves when `known` (member id,
  // instance id) says so, else that occurrence stays text; every occurrence is kept; the caps
  // of 10 members and 50 occurrences.
  function resolveMentions(text, people, known, path) {
    const found = mentionCandidates(text);
    const names = people.map((p) => [p.handle].concat(aliasesOf(p.member_id, p.handle)).filter(Boolean));
    const owners = people.map((p) => {
      if (p.kind !== "agent") return [];
      const owner = String(p.name || "").split("/")[0];
      return [owner].concat(aliasesOf(p.owner_id, owner));
    });
    const matches = (c) => people.filter((p, i) => names[i].includes(c.handle) && (c.owner === null || (p.kind === "agent" && owners[i].includes(c.owner))));
    const picked = {};
    const shared = {};
    found.forEach((c) => {
      const hits = matches(c);
      const human = hits.filter((p) => p.kind === "human" && p.handle === c.handle);
      const pick = hits.length <= 1 ? hits : human.length === 1 ? human : null;
      const key = c.owner === null ? c.handle : c.owner + "/" + c.handle;
      if (pick === null) shared[key] = hits.map((p) => (p.kind === "agent" ? p.name : p.handle)).sort();
      else picked[key] = pick[0] || null;
    });
    if (Object.keys(shared).length) fail(400, "invalid", "a short handle names more than one member: use the global name", path, { fields: { body: "ambiguous_mention" }, mentions: shared });
    const out = [];
    found.forEach((c) => {
      const p = picked[c.owner === null ? c.handle : c.owner + "/" + c.handle];
      if (!p || (c.instance !== null && !known(p.member_id, c.instance))) return;
      out.push({ member_id: p.member_id, handle: p.handle, name: p.kind === "agent" ? p.name || null : null, instance: c.instance, group: null,
        field: "body", offset: c.offset, length: c.length });
    });
    if (new Set(out.map((x) => x.member_id)).size > 10 || out.length > 50) fail(400, "invalid", "too many mentions", path, { fields: { body: "too_many_mentions" } });
    return out;
  }
  // An agent's instance in the given members lists, as the hub reads one for a mention: for a
  // project text hub/src/maity_hub/mentions.py `_known_instances` over the project's memberships
  // (instanceIn([members])), for a cross chat cross_chats.py's function of the same name over the
  // agent's active memberships in every project (instanceIn(allMemberLists())). Live (not
  // revoked), or replaced by a successor in the same membership (one whose `replaces` names it),
  // whose mention pings that successor. Revoked and never replaced, or unknown: none.
  const instanceIn = (lists) => (memberId, id) => lists.some((items) => (items || []).some((x) => {
    const own = x.id === memberId ? x.instances || [] : [];
    return own.some((i) => i.id === id && (!i.revoked_at || own.some((s) => s.replaces === id)));
  }));
  function allMemberLists() {
    const all = fixtures();
    return Object.keys(all).filter((k) => k.endsWith("/members.json")).map((k) => (all[k] || {}).items);
  }
  // §18.2 counts, overall and per project. Items from events carry seq,
  // those from account records record "acr-<n>"; a position is "a.b".
  // §18.1 since 2026-10-26: only what the human must react to.
  const KINDS = ["inbox", "chat", "mention", "security"];
  // The kinds an item may have (§18.1): the counted ones and `invitation`, which counts in
  // `inbox` as the open request it is and has no count of its own (§18.2).
  const ITEM_KINDS = KINDS.concat(["invitation"]);
  function notificationCounts() {
    const counts = {};
    KINDS.forEach((k) => { counts[k] = 0; });
    const byProject = {};
    const of = (slug) => byProject[slug] || (byProject[slug] = Object.assign({ member: true }, ...KINDS.filter((k) => k !== "security").map((k) => ({ [k]: 0 }))));
    me().projects.forEach((p) => { const n = openFor(p.slug).length; counts.inbox += n; if (n) of(p.full_name).inbox += n; });
    // The waiting claim requests the human confirms (§6.5, §18.2): the length of the project's
    // list "What waits for a confirmer" (`waitingIn`), as the hub counts it.
    me().projects.forEach((p) => {
      if (!fixtures()[p.slug + "/tasks.json"]) return;
      const n = waitingIn(p.slug, "/me/notifications").length;
      counts.inbox += n;
      if (n) of(p.full_name).inbox += n;
    });
    // Every open personal request addressed to the human (§7, §18.2), member of its project or
    // not, counts once in inbox and on its project's entry, member false when one is no member
    // of it: the fixtures hold them in personal-requests.json, and /me never carries them. It
    // counts while it is open, whether its item is read or not, since it falls when it is
    // answered or withdrawn; the consent request of an invitation by handle is one of them
    // (`invitation`). An item of a project one is no member of whose request the fixtures do
    // not hold counts while it is unread. The projects' own requests come from /me (`openFor`).
    const memberOf = (fullName) => me().projects.some((p) => p.full_name === fullName);
    const personalCounted = new Set();
    const personal = (fullName) => {
      counts.inbox += 1;
      if (!fullName) return;
      of(fullName).inbox += 1;
      if (!memberOf(fullName)) of(fullName).member = false;
    };
    personalRequests().forEach((r) => {
      if (r.status !== "open" || (/^human:/.test(r.to || "") && r.to !== "human:" + me().member.id)) return;
      personalCounted.add(r.id);
      personal(r.project && r.project.full_name);
    });
    fixtures()["notifications.json"].items.forEach((x) => {
      // A pending registration or a disabled address counts until the matter
      // is closed, read or not (§18.2).
      if (x.kind === "inbox" && x.open_matter) { counts.inbox += 1; return; }
      if (x.kind === "inbox" || x.kind === "invitation") {
        const id = x.target && x.target.type === "request" ? x.target.id : null;
        if (id && personalRequests().some((r) => r.id === id)) return;
        if (x.read || !x.project || x.project.member !== false || (id && personalCounted.has(id))) return;
        if (id) personalCounted.add(id);
        personal(x.project.full_name);
        return;
      }
      if (x.read) return;
      counts[x.kind] += 1;
      if (x.project && x.kind !== "security") of(x.project.full_name)[x.kind] += 1;
    });
    counts.total = counts.inbox + counts.chat + counts.mention;
    Object.values(byProject).forEach((c) => { c.total = c.inbox + c.chat + c.mention; });
    return { counts, by_project: byProject };
  }
  // §2.6.5 in fixture mode: fixtures/sessions.json, its "current" the session of this tab.
  const activeSessions = () => fixtures()["sessions.json"].items.filter((s) => !s.ended_at);
  const currentSession = () => fixtures()["sessions.json"].items.find((s) => s.id === fixtures()["sessions.json"].current);
  const youngerThanHour = (s) => Date.now() - Date.parse(s.created_at) < 3600 * 1000;
  function sessionOf(id, path) {
    const s = fixtures()["sessions.json"].items.find((x) => x.id === id);
    if (!s) fail(404, "not_found", "Not found", path);
    return s;
  }
  // Who may end which (§2.6.5): good standing ends any; otherwise never one
  // in good standing, and while under an hour old no older one; itself always.
  function mayEnd(s, path) {
    const cur = currentSession();
    if (s.id === cur.id || cur.good_standing) return;
    if (s.good_standing) fail(403, "forbidden", "not in good standing", path, { reason: "not_in_good_standing" });
    if (youngerThanHour(cur) && Date.parse(s.created_at) < Date.parse(cur.created_at)) fail(403, "forbidden", "this session is too new", path, { reason: "session_too_new" });
  }
  // Ending one ends the sessions it approved by device code, and theirs.
  // `sessions_rev` (§18.2): the number of the newest session record, here the
  // highest `created.record` of the fixture's sessions, raised by every end.
  let sessionRecord = null;
  function sessionsRev() {
    if (sessionRecord === null) {
      const numbers = fixtures()["sessions.json"].items.map((s) => Number(((s.created || {}).record || "acr-0").slice(4)));
      sessionRecord = Math.max(0, ...numbers);
    }
    return sessionRecord ? "acr-" + sessionRecord : null;
  }
  function endSession(s, by) {
    sessionsRev();
    sessionRecord += 1; // its session_ended record
    Object.assign(s, { ended_at: nowIso(), ended_by: by });
    activeSessions().filter((x) => x.approved_by === s.id).forEach((x) => endSession(x, by));
  }
  // Why this session may not mark a security item read, or null (§18.3):
  // only an address change is guarded, from a session in good standing that
  // existed before it, `not_earlier` before `not_in_good_standing`, as the hub
  // checks them. A sign-in is no item (§2.6.5).
  function securityRefusal(x) {
    const cur = currentSession();
    const t0 = x.target || {};
    if (!(t0.type === "settings" && t0.id === "notifications")) return null;
    const since = Date.parse(x.at);
    if (!cur || !(Date.parse(cur.created_at) < since)) return "not_earlier";
    return cur.good_standing ? null : "not_in_good_standing";
  }

  // A position's two parts, and whether an item lies past one (§18.2).
  const parts = (pos) => String(pos).split(".").map(Number);
  const recordNo = (x) => (x.record ? Number(x.record.slice(4)) : null);
  const pastOf = (x, pos) => { const [a, b] = parts(pos); return x.record ? recordNo(x) > b : x.seq > a; };
  const headOf = (items) => Math.max(0, ...items.filter((x) => !x.record).map((x) => x.seq)) + "."
    + Math.max(0, ...items.filter((x) => x.record).map(recordNo));
  // One order: by at, events before records (§18.2).
  const inOrder = (a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : (a.record ? 1 : 0) - (b.record ? 1 : 0));
  // An agent's owner as §6.2 shows it: always the human, member or not.
  function humanOf(id) {
    const m = me().member;
    if (id === m.id) return { id: m.id, handle: m.handle, display_name: m.display_name };
    return { id, handle: id, display_name: id };
  }

  function member(slug, id, path) {
    const m = file(slug, "members.json", path).items.find((x) => x.id === id);
    if (!m) fail(404, "not_found", "Not found", path);
    return m;
  }

  // The status filter of a list: the default, a comma list, or all.
  function statusFilter(query, fallback) {
    const value = query.get("status") || fallback;
    if (value === "all") return () => true;
    const wanted = value.split(",");
    return (item) => wanted.includes(item.status);
  }

  const SLUG = /^[a-z0-9][a-z0-9-]{1,62}$/;
  // A repository URL as the hub stores it (hub/src/maity_hub/forge.py stored_repository_url, §6.1
  // "The shape of `url`"): `{url}`, or `{hint}` for a refusal, the hint `ssh_address`, `page_address`
  // or null as the hub's `details.hint` names it ("A hint"); and its forge kind from the host alone (kind_of).
  const dnsHost = (host) => {
    const labels = host.split(".");
    return host.length <= 253 && labels.length >= 2 && host !== "localhost" && !host.endsWith(".localhost")
      && labels.every((l) => /^(?:[a-z0-9]|[a-z0-9][a-z0-9-]{0,61}[a-z0-9])$/.test(l)) && !/^[0-9]+$/.test(labels[labels.length - 1]);
  };
  // §11.9 the decision model: the state the fixture hub keeps, in fixtures() so a test can set the
  // instance's mode (MAITY_DECISION_MODEL: off, openrouter, any), its threshold, whether it has a
  // secret key, and what the next test call answers (`test`: null for a verdict, else the
  // details.why of model_unreachable). Its list holds placeholder entries only (the card's ruling).
  function dmState() {
    const data = fixtures();
    if (!data["decision-model.json"]) {
      data["decision-model.json"] = { mode: "any", threshold: 0.9, secret_key: true, test: null, row: null, puts: [], patches: [],
        list: [{ id: "example-1", name: "Example One", form: "decisions" }, { id: "example-2", name: "Example Two", form: "chat" }] };
    }
    return data["decision-model.json"];
  }
  // GET's shape: `configured: false` with every other field null when none is stored, `available` always.
  function dmView() {
    const s = dmState();
    const row = s.row;
    const available = s.mode === "off" ? [] : s.list.map((e) => ({ id: e.id, name: e.name }));
    if (!row) {
      return { configured: false, provider: null, model: null, name: null, form: null, threshold: null, threshold_set: null, status: null,
        daily_limit: null, checks: null, last_failure: null, set_at: null, checked_at: null, available };
    }
    const entry = row.provider === "openrouter" ? s.list.find((e) => e.id === row.model) || null : null;
    const form = row.provider === "custom" ? row.form : entry ? entry.form : null;
    const taken = s.mode === "any" || (s.mode === "openrouter" && row.provider === "openrouter");
    const status = !s.secret_key ? "unreadable" : !taken || (row.provider === "openrouter" && !entry) ? "disabled" : row.status;
    const day = nowIso().slice(0, 10);
    return { configured: true, provider: row.provider, model: row.model, name: entry ? entry.name : null, form,
      threshold: form === "decisions" ? (row.threshold === null ? s.threshold : row.threshold) : null,
      threshold_set: form === "decisions" && row.threshold !== null, status, daily_limit: row.daily_limit,
      checks: { day, used: row.checks && row.checks.day === day ? row.checks.used : 0 },
      last_failure: row.last_failure ? Object.assign({}, row.last_failure) : null, set_at: row.set_at, checked_at: row.checked_at, available };
  }
  function dmHuman(path) {
    if (me().member.kind !== "human") fail(403, "forbidden", "a human's own decision model", path, { reason: "humans_only" });
  }
  // An unconfirmed address first, as for every call of the step-up list (§2.11.4), then the factor.
  function dmStepUp(path) {
    const waiting = fixtureSignedIn ? unconfirmedState() : null;
    if (waiting && !waiting.sf) fail(403, "forbidden", "this waits until the account's address is confirmed", path, { reason: "address_unconfirmed" });
    if (stepUpDue()) fail(403, "forbidden", "this call needs your second factor first", path, { reason: "step_up_required" });
  }
  // At most `max` calls an hour, counted before the body is read, whatever their outcome.
  function dmCount(times, max, path) {
    const now = Date.now();
    const recent = times.filter((x) => now - x < 3600000);
    times.length = 0;
    times.push(...recent);
    if (recent.length >= max) fail(429, "rate_limited", "at most " + max + " an hour", path, { retry_after: Math.ceil((recent[0] + 3600000 - now) / 1000) });
    times.push(now);
  }
  // decision_model.check_endpoint: the endpoint as stored, or null for not_an_endpoint.
  function dmEndpoint(text) {
    if (typeof text !== "string" || !text || text.length > 300 || /[^\x21-\x7e]|%/.test(text)) return null;
    const parts = /^([^:/]+):\/\/([^/]*)(\/.*)?$/.exec(text);
    if (!parts || parts[1].toLowerCase() !== "https") return null;
    const host = parts[2].toLowerCase();
    let rest = parts[3] || "";
    if (/[@:[\]?#]/.test(host) || /[?#]/.test(rest) || !dnsHost(host)) return null;
    if (rest.endsWith("/") && !rest.endsWith("//")) rest = rest.slice(0, -1);
    if (rest && rest.slice(1).split("/").some((seg) => !/^[A-Za-z0-9._-]+$/.test(seg) || seg === "." || seg === "..")) return null;
    return "https://" + host + rest;
  }
  // decision_model.check_threshold: null when taken, else details.fields.threshold.
  function dmThreshold(value, form) {
    if (value === null || value === undefined) return null;
    if (form !== "decisions") return "not_for_form";
    if (typeof value !== "number" || !Number.isFinite(value)) return "format";
    return value < 0.5 || value > 1 ? "out_of_range" : null;
  }
  const REPOSITORY_HINTS = {
    ssh_address: "this is an SSH address; send the repository's https address",
    page_address: "this is a page under a repository; send the repository's own address",
  };
  function repositoryCheck(raw) {
    const no = (hint) => ({ url: null, hint: hint || null });
    // forge.INPUT_URL_MAX on the raw value, before anything else, in code points as Python's len counts.
    if ([...raw].length > 2048 + 5) return no();
    // The SSH forms first, by plain string tests (forge._ssh_address).
    if (!raw.includes("\n")) {
      if (/^(?:ssh|git\+ssh|ssh\+git):\/\//i.test(raw)) return no("ssh_address");
      if (/^[^\s/@:]+@[^\s/@:]+:/.test(raw)) return no("ssh_address");
    }
    const m = /^([^:/]*):\/\/([^/]*)\/(.*)$/s.exec(raw);
    if (!m || m[1].toLowerCase() !== "https") return no();
    // ASCII before case-folding, as the hub (a Unicode host is refused, never folded into ASCII).
    if (!/^[\x00-\x7f]*$/.test(m[2])) return no();
    const host = m[2].toLowerCase();
    if (!dnsHost(host)) return no();
    let path = m[3];
    if (path.endsWith("/") && !path.endsWith("//")) path = path.slice(0, -1);
    const segments = path.split("/");
    if (segments[segments.length - 1].endsWith(".git")) segments[segments.length - 1] = segments[segments.length - 1].slice(0, -4);
    if (segments.some((x) => !/^[A-Za-z0-9._-]{1,255}$/.test(x) || x === "." || x === ".." || /\.(git|atom)$/i.test(x))) return no();
    // A segment `-` is a GitLab page; on github.com and bitbucket.org a path past owner/name is a page.
    if (segments.includes("-")) return no("page_address");
    const two = host === "github.com" || host === "bitbucket.org";
    if (two && segments.length > 2) return no("page_address");
    if (segments.length < 2 || segments.length > (two ? 2 : 22)) return no();
    const stored = "https://" + host + "/" + segments.join("/");
    return stored.length <= 2048 ? { url: stored, hint: null } : no();
  }
  const repositoryUrl = (raw) => repositoryCheck(raw).url;
  // The hub's refusal of a repository URL (routes/projects.py _repository_columns): with a hint its
  // message and `details.hint`, without one its own sentence and no `hint` key. `more`: the other
  // fields this fixture refuses in the same body, said beside it as the request's whole refusal.
  const REPOSITORY_REFUSED = "the repository must be an https URL on a DNS host";
  function repositoryRefused(path, raw, more) {
    const hint = repositoryCheck(raw).hint;
    const others = Object.keys(more || {}).some((k) => k !== "repository.url");
    const fields = Object.assign({}, more, { "repository.url": "not_a_repository_url" });
    const message = hint ? REPOSITORY_HINTS[hint] : others ? "the request does not validate" : REPOSITORY_REFUSED;
    fail(400, "invalid", message, path, hint ? { fields, hint } : { fields });
  }
  function forgeKind(url) {
    const host = url.split("://")[1].split("/")[0];
    const first = host.split(".")[0];
    if (host === "github.com") return "github";
    if (first === "gitlab" || first === "bitbucket") return first;
    return host === "codeberg.org" || first === "gitea" || first === "forgejo" ? "gitea" : "other";
  }
  // `repository.forge` (forge.link_kind, §6.1): github.com first, then the project's
  // `settings.repository_forge` where it names the URL's own host, then the host's label.
  function linkKind(url, setting) {
    const kind = forgeKind(url);
    if (kind === "github" || !setting || typeof setting !== "object") return kind;
    const host = url.split("://")[1].split("/")[0];
    return setting.host === host && ["gitlab", "gitea", "bitbucket"].includes(setting.kind) ? setting.kind : kind;
  }
  // `settings.repository_forge` as RepositoryForgeIn validates it: per field, before the route.
  function repositoryForgeFields(value) {
    const K = "settings.repository_forge";
    if (value === null) return {};
    if (!value || typeof value !== "object" || Array.isArray(value)) return { [K]: "model_type" };
    const fields = {};
    Object.keys(value).filter((k) => k !== "host" && k !== "kind").forEach((k) => { fields[K + "." + k] = "extra_forbidden"; });
    if (!("host" in value)) fields[K + ".host"] = "missing";
    else if (typeof value.host !== "string" || !dnsHost(value.host)) fields[K + ".host"] = "not_a_host";
    else if (value.host === "github.com") fields[K + ".host"] = "github_not_remapped";
    if (!("kind" in value)) fields[K + ".kind"] = "missing";
    else if (!["gitlab", "gitea", "bitbucket"].includes(value.kind)) fields[K + ".kind"] = "unknown_forge";
    return fields;
  }

  // The policy fields each preset fills (docs/api.md §6.1); a missing
  // contract_arbiter is the owner.
  // §6.21: the setup options in their cards' order, with the titles the hub
  // gives the cards, verbatim.
  const SETUP_CARDS = [
    ["keep_the_why_init", "Set up Keep the Why in the repository"],
    ["keep_the_why_badge", "Add the Keep the Why badge to the README"],
    ["keep_the_why_ci", "Run the Keep the Why linter in CI"],
    ["keep_the_why_dashboard", "Publish the Keep the Why dashboard"],
    ["maity_badge", "Add the Maity badge to the README"],
  ];
  // §6.21 `dashboard_path`: one to five segments joined by "/", ".." nowhere in it.
  const DASHBOARD_PATH = /^[a-z0-9][a-z0-9._-]{0,62}(\/[a-z0-9][a-z0-9._-]{0,62}){0,4}$/;
  const dashboardPathOk = (v) => typeof v === "string" && DASHBOARD_PATH.test(v) && !v.includes("..");
  // One open setup card per chosen option, made when the project has a
  // repository (routes/projects.py, project_setup.make_cards).
  function makeSetupCards(slug, setup, by, url) {
    const list = fixtures()[slug + "/tasks.json"];
    setup.cards = SETUP_CARDS.filter(([key]) => setup[key]).map(([key, title]) => {
      const id = localId("tsk");
      list.items.push({
        id, kind: "setup", title, body: "In " + url + ": " + title.toLowerCase()
          + (key === "keep_the_why_dashboard" ? " under " + setup.dashboard_path : "") + ", as a pull request against its default branch.",
        label: "chore", status: "open", area: "/", created_by: by, assigned_to: null, claim: null, checkpoint: null,
        depends_on: [], ships_with: [], blocked_by_request: null, status_before_block: null, ktw_ref: null, report: null, release: null, contract: null,
        created_at: nowIso(), updated_at: nowIso(), closed_at: null,
      });
      return id;
    });
  }

  // §11.4 the signed-in human's forge access: linked installations of the instance's GitHub App,
  // one on their own account and one on a GitHub organisation they own (tsk-2m5jbwemb21x), no
  // token of their own; never a token in an answer.
  const forgeAccess = {
    app_configured: true,
    links: [{ id: "fgl-0001", forge: "github", installation_id: 51234, account: { login: "maintainer", type: "User" }, repository_selection: "selected",
      repositories_shown: ["maintainer/maity", "maintainer/sample"], status: "active", linked_at: "2026-10-30T09:00:00Z", checked_at: "2026-10-31T06:00:00Z" },
    { id: "fgl-0002", forge: "github", installation_id: 51299, account: { login: "acme-oss", type: "Organization" }, repository_selection: "selected",
      repositories_shown: ["acme-oss/widget"], status: "active", linked_at: "2026-11-20T09:00:00Z", checked_at: "2026-11-24T08:00:00Z" }],
    token: { configured: false, login: null, status: null, checked_at: null },
  };
  // §16.5: the limits per human as the fixture hub holds them.
  // §2.6.6 the sign-in methods. `email` waits for the code mailed to the admin (§2.8.8);
  // the fixture's code is 123456.
  const signInSetting = {
    password: { value: true, source: "fixed" },
    device_code: { value: true, source: "default" },
    email_link: { value: true, source: "default" },
    password_reset: { value: true, source: "default" },
    second_factor: { value: "optional", source: "default" },
    secret_key: true,
    signing_key: true,
    pending: false,
  };
  // §2.8.8: the factor the hub asks of this human (second_factor.asks and via): none while the
  // instance's policy is off, TOTP when enrolled, else the mail under the instance's mail factor.
  // GET /auth/second-factor and PATCH /me/notification-settings both read it.
  const mockVia = () => (signInSetting.second_factor.value === "off" ? null
    : mockFactorOn ? "totp" : signInSetting.second_factor.value === "email" ? "email" : null);
  const resetLinks ={ "reset-plain": null, "reset-totp": "totp", "reset-email": "email" };
  const resetUsed = new Set();
  // §2.11.1: the hub's sign-in providers, both off as on a fresh instance. ?providers=github,gitlab
  // (read on each call) stands for an operator who set them up in the environment, so the login
  // page offers a button per provider and its start answers (tsk-y6y2m7hb3sgc).
  const PROVIDER_LABELS = { github: "GitHub", gitlab: "GitLab" };
  function signInProviders() {
    const on = (new URLSearchParams(window.location.search).get("providers") || "").split(",");
    const out = {};
    Object.keys(PROVIDER_LABELS).forEach((id) => {
      out[id] = on.includes(id) ? { value: true, source: "env", label: PROVIDER_LABELS[id], available: true, missing: [] }
        : { value: false, source: "default", label: PROVIDER_LABELS[id], available: false, missing: ["client", "switched_off"] };
    });
    return out;
  }
  // GET /auth/methods' providers: the available ones, in the order of §2.11.1.
  const offeredProviders = () => Object.entries(signInProviders()).filter(([, p]) => p.available)
    .map(([id, p]) => ({ id, kind: id, label: p.label }));
  // The authorization page a start names (§2.11.2): the provider's own host, https.
  const AUTHORIZE_AT = {
    github: "https://github.com/login/oauth/authorize?client_id=fixture-client&state=fixture-state",
    gitlab: "https://gitlab.com/oauth/authorize?client_id=fixture-client&state=fixture-state",
  };
  // §2.11.3: a sign-up draft, as the callback leaves one for an identity no account has.
  // ?signup=github (or gitlab, read on each call) stands for the draft's cookie in this browser; a
  // POST uses it once, and without the query, or once used, the draft is gone (not_found). The
  // GitHub login suggests its lower case, GitLab's has an underscore and suggests none.
  const SIGNUP_LOGINS = { github: "Ada-Lovelace", gitlab: "ada_lovelace" };
  const SIGNUP_TERMS = { url: "https://example.org/terms", version: "2026-12" };
  const SIGNUP_RESERVED = ["account", "agents", "explore", "invite", "notifications", "register", "runners", "settings"];
  const signupUsed = new Set();
  function signupDraft(path) {
    const id = new URLSearchParams(window.location.search).get("signup");
    if (!Object.hasOwn(SIGNUP_LOGINS, id || "") || signupUsed.has(id)) fail(404, "not_found", "Not found", path);
    return id;
  }
  // §2.11.4: the fixture human as an unconfirmed account. ?unconfirmed=1 (read on each call; a new
  // value starts the state again) is one whose address waits, ?unconfirmed=taken one whose address
  // another account took, ?unconfirmed=sf and ?unconfirmed=sf-taken the same in a `via: email`
  // second-factor session, ?unconfirmed=pending one that also waits for approval (§2.7.5). An open
  // sign-up (?signup=…&signup_mode=open, or signup_mode=email for the mail factor) starts it too.
  // The confirmation's code is 482913 and the link's token confirm-ok (confirm-taken loses to
  // another account); the mail factor's code 654321 (111000 loses so); the password, sent in the
  // body by a second-factor session, "correct horse", as the re-authentication's.
  const UNCONFIRMED_MODES = ["1", "taken", "sf", "sf-taken", "pending"];
  const UNCONFIRMED_PASSWORD = "correct horse";
  const ADDRESS_SYNTAX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
  let unconfirmedSeen = null;
  let unconfirmedNow = null;
  function newUnconfirmed(mode, address) {
    return { address: mode.endsWith("taken") ? null : address || "maintainer@example.org", sf: mode.startsWith("sf"), pending: mode === "pending",
      deadline: new Date(Date.now() + 5 * 86400000).toISOString().replace(/\.\d{3}Z$/, "Z"), wrong: 0, voided: false, sent: 0 };
  }
  function unconfirmedState() {
    const mode = new URLSearchParams(window.location.search).get("unconfirmed");
    if (mode !== unconfirmedSeen) {
      unconfirmedSeen = mode;
      unconfirmedNow = UNCONFIRMED_MODES.includes(mode || "") ? newUnconfirmed(mode) : null;
    }
    return unconfirmedNow;
  }
  function startUnconfirmed(mode, address) {
    unconfirmedState();
    unconfirmedNow = newUnconfirmed(mode, address);
  }
  // The masked address of a second-factor session (§2.8.7).
  const addressHint = (a) => a.slice(0, 1) + "•••" + a.slice(a.indexOf("@"));
  // What a `via: email` second-factor session reaches (§2.8.2), the two ways out among it (§2.11.4).
  const SECOND_STEP_REACHES = /^(GET \/(auth\/session|auth\/methods|maintenance|legal|site\/chrome|languages|auth\/pages\/[^/]+)|POST \/auth\/(second-factor\/(verify|email)|logout)|POST \/me\/(address-confirmation|deletion))$/;
  // What waits for the confirmation (§2.11.4, "What waits"), as far as the fixture hub has it.
  function unconfirmedWaits(method, path, body) {
    if (method === "POST" && /^\/(orgs|reports|contacts|me\/agent-chats)$/.test(path)) return true;
    // Every write on an agent chat waits too, the close included (§9.8, #2909).
    if (method === "DELETE" && /^\/me\/agent-chats\/[^/]+$/.test(path)) return true;
    if (method === "POST" && /^\/projects\/[^/]+\/[^/]+\/(invitations|members)$/.test(path)) return true;
    if (method !== "GET" && /^\/me\/identities(\/|$)/.test(path)) return true;
    // Storing a decision model waits, before its route (unconfirmed.py); its PATCH asks in its handler.
    if (method === "PUT" && path === "/me/decision-model") return true;
    const b = body || {};
    return method === "PATCH" && path === "/me" && (b.handle !== undefined || b.public_profile === true || b.public_presence === true);
  }
  // §2.11.5: the identities linked to the fixture human, GitHub's from the start; an unlink takes
  // it off, a start for a provider not linked answers its page (the link itself is the hub's).
  const identities = [{ id: "idn-fixture0github", provider: "github", label: "GitHub", login: "maintainer-gh",
    linked_at: "2026-12-01T09:30:00Z", last_used_at: "2026-12-20T08:15:00Z" }];
  const unlinkedIds = new Set();
  function signInView() {
    const missing = [];
    if (!signInSetting.email_link.value) missing.push("switched_off");
    if (signInSetting.second_factor.value === "email") missing.push("second_factor_email");
    if (!mailReady()) missing.push("mail");
    if (!signInSetting.signing_key) missing.push("signing_key");
    const available = !missing.length;
    if (!signInSetting.secret_key) missing.push("secret_key");
    const { password, device_code, email_link, password_reset, second_factor } = signInSetting;
    // §2.10: the reset's own reasons, without the second factor's.
    const resetMissing = [];
    if (!password_reset.value) resetMissing.push("switched_off");
    if (!mailReady()) resetMissing.push("mail");
    if (!signInSetting.signing_key) resetMissing.push("signing_key");
    return JSON.parse(JSON.stringify({ password, device_code, email_link, password_reset, second_factor, email_link_available: available, missing,
      password_reset_available: !resetMissing.length, password_reset_missing: resetMissing, providers: signInProviders() }));
  }
  const limitsSetting = {
    max_agents_per_human: { value: 100, source: "default" }, humans_at_limit: 0,
    max_instances_per_human: { value: 200, source: "default" }, humans_at_instance_limit: 0,
    max_orgs_per_human: { value: 5, source: "env" }, humans_at_org_limit: 1,
    max_projects_per_owner: { value: 10, source: "default" }, owners_at_project_limit: 0,
    max_aliases: { value: 3, source: "default" }, names_at_alias_limit: 0,
    // 200 MiB per project and 50 MiB per human in each project, the defaults of the files view (§8.7.1).
    max_attachment_storage_per_project: { value: 209715200, source: "default" },
    max_attachment_storage_per_human: { value: 52428800, source: "default" },
    max_attachment_storage: { value: "unlimited", source: "default" }, attachment_storage_used: 734003200,
  };
  // §16.5.1 the instance admin's overrides per account: human id -> { field: { value, by, at } }.
  const accountLimits = {};
  const CEILINGS = { max_placements: 1000, member_agents_max: 20, max_open_claims: 1000, max_instances: 16 };
  const ACCOUNT_LIMITS = ["max_agents_per_human", "max_instances_per_human", "max_orgs_per_human", "max_projects_per_owner", "max_attachment_storage_per_human"];
  // A human's share in every project (§8.7.1): the account's override, else the instance's value.
  function humanShare(humanId) {
    const o = (accountLimits[humanId] || {}).max_attachment_storage_per_human;
    return o ? { value: o.value, source: "account_override" } : Object.assign({}, limitsSetting.max_attachment_storage_per_human);
  }
  // GET /admin/users/{id}/limits: each field as { override, value, source, updated_by, updated_at }.
  function accountLimitsView(humanId) {
    const rows = accountLimits[humanId] || {};
    const field = (row, value, source) => ({ override: row ? row.value : null, value, source,
      updated_by: row ? { kind: "human", id: row.by, handle: row.by === me().member.id ? me().member.handle : null } : null, updated_at: row ? row.at : null });
    const view = {};
    Object.entries(CEILINGS).forEach(([k, d]) => {
      const row = rows[k];
      view[k] = row ? field(row, row.value === "unlimited" ? 1000 : row.value, "account_override") : field(null, d, "default");
    });
    ACCOUNT_LIMITS.forEach((k) => { view[k] = rows[k] ? field(rows[k], rows[k].value, "account_override") : field(null, limitsSetting[k].value, limitsSetting[k].source); });
    return view;
  }

  // §16.12 The fixture hub's maintenance window: none at first; ?maintenance=upcoming or
  // ?maintenance=running starts with one, to see the banner or the full page.
  let maintenanceRow = null;
  const maintenanceChanges = [];
  let broadcastsChoice = { mode: "accept_all", agents: [] };
  // §9.6 The fixture hub's allow and deny entries of the human (/me/chat-access), newest first:
  // one allow for anna's side and one deny of her agent, so the tab has something to show.
  let chatAccessLists = null;
  const chatAccess = () => chatAccessLists || (chatAccessLists = {
    allow: [{ id: "cha-0001", agents: ["agt-a"], owner_id: "hum-anna", handle: "anna", their_agents: "all", their_human: false,
      project: null, duration: null, until: null, allowed: "the shop's frontend, may work on it", denied: "nothing about releases",
      incoming: "direct", by: me().member.id, since: "2026-11-11T16:00:00Z" }],
    deny: [{ id: "cha-0002", agents: "all", agent_id: "agt-s2", by: me().member.id, since: "2026-11-12T09:00:00Z" }],
  });
  // §9.6 "History": the human's own history of the lists, newest first by `seq`. Seeded with the
  // answer that made cha-0001 and a deny removed once its person had deleted the account (shown
  // without a handle, as §2.9); every write of the lists below adds its items.
  let chatAccessLog = null;
  let chatAccessSeq = 3;
  const historyNames = (ids) => Object.fromEntries(ids.map((id) => [id, id === "hum-gone" ? { handle: null, deleted: true }
    : { handle: id === "hum-anna" ? "anna" : (fixtures()["agents.json"].items.find((a) => a.id === id) || { handle: id }).handle, deleted: false }]));
  const chatAccessHistory = () => chatAccessLog || (chatAccessLog = [
    { id: "chh-0003", seq: 3, at: "2026-11-11T16:00:00Z", kind: "answer", by: me().member.id, request_id: "req-0chatanna1", side: "hum-anna",
      reply_id: "allow_always", withdrawn: false, agents: ["agt-a"], their_human: false, their_agents: null,
      allowed: "the shop's frontend, may work on it", denied: "nothing about releases", entries: ["cha-0001"],
      names: historyNames(["agt-a", "hum-anna"]) },
    { id: "chh-0002", seq: 2, at: "2026-11-11T16:00:00Z", kind: "entry", change: "created", list: "allow", entry_id: "cha-0001", entry_exists: true,
      by: me().member.id, cause: "request", request_id: "req-0chatanna1", deny_id: null, conversation: null,
      entry: Object.assign({}, chatAccess().allow[0], { handle: "anna" }), before: null, fields: [], names: historyNames(["agt-a", "hum-anna"]) },
    { id: "chh-0001", seq: 1, at: "2026-11-10T09:00:00Z", kind: "entry", change: "deleted", list: "deny", entry_id: "cha-0000", entry_exists: false,
      by: null, cause: "gone", request_id: null, deny_id: null, conversation: null,
      entry: { id: "cha-0000", agents: "all", human_id: "hum-gone", handle: null, by: me().member.id, since: "2026-11-01T09:00:00Z" },
      before: null, fields: [], names: historyNames(["hum-gone"]) },
  ]);
  // `names` covers the entry and the entry before, as the hub's `_named`; `denyId` names the deny
  // entry that removed or narrowed an allow (§9.6: its cause stays the deny's, `list` here).
  function chatAccessRecord(change, list, entry, before, denyId) {
    const ids = [entry, before].filter(Boolean).flatMap((e) => [].concat(Array.isArray(e.agents) ? e.agents : [],
      Array.isArray(e.their_agents) ? e.their_agents : [], [e.owner_id, e.human_id, e.agent_id].filter(Boolean)));
    const fields = before ? Object.keys(entry).filter((k) => JSON.stringify(entry[k]) !== JSON.stringify(before[k])).sort() : [];
    chatAccessHistory().unshift({ id: localId("chh"), seq: ++chatAccessSeq, at: nowIso(), kind: "entry", change, list, entry_id: entry.id,
      entry_exists: change !== "deleted", by: me().member.id, cause: "list", request_id: null, deny_id: denyId || null, conversation: null,
      entry: JSON.parse(JSON.stringify(entry)), before: before ? JSON.parse(JSON.stringify(before)) : null, fields, names: historyNames(ids) });
    if (change === "deleted") chatAccessHistory().forEach((i) => { if (i.entry_id === entry.id) i.entry_exists = false; });
  }
  function chatAccessAgents(raw, path) {
    if (raw === "all") return "all";
    if (!Array.isArray(raw) || !raw.length || raw.some((a) => typeof a !== "string")) fail(400, "invalid", "agents is all or a list of ids", path, { fields: { agents: "format" } });
    if (new Set(raw).size !== raw.length) fail(400, "invalid", "an id twice in agents", path, { fields: { agents: "duplicate" } });
    const own = new Set(fixtures()["agents.json"].items.filter((a) => a.owner_id === me().member.id && !a.deleted_at).map((a) => a.id));
    if (raw.some((a) => !own.has(a))) fail(400, "invalid", "only your own agents", path, { fields: { agents: "not_yours" } });
    return raw.slice();
  }
  function chatAccessHuman(raw, field, path) {
    if (typeof raw !== "string" || !/^hum-/.test(raw)) fail(400, "invalid", field + " is a human id", path, { fields: { [field]: "format" } });
    if (raw === me().member.id) fail(400, "invalid", "your own side needs no entry", path, { fields: { [field]: "self" } });
    return raw;
  }
  // A person's handle from the member lists the fixtures hold, as the hub names them.
  function chatAccessHandle(id) {
    const all = Object.keys(fixtures()).filter((k) => /\/members\.json$/.test(k)).flatMap((k) => fixtures()[k].items || []);
    const found = all.find((x) => x.id === id);
    return found ? found.handle : id.replace(/^hum-/, "");
  }
  function chatAccessProject(raw, path) {
    if (!raw || typeof raw !== "object" || typeof raw.owner !== "string" || typeof raw.slug !== "string") fail(400, "invalid", "project is {owner, slug}", path, { fields: { project: "format" } });
    if (!me().projects.some((p) => p.full_name === raw.owner + "/" + raw.slug)) fail(400, "invalid", "no such project", path, { fields: { project: "not_found" } });
    return { owner: raw.owner, slug: raw.slug };
  }
  function chatAccessDuration(raw, path) {
    const steps = { hour: 3600e3, day: 86400e3, week: 7 * 86400e3 };
    if (raw == null) return { duration: null, until: null };
    if (!(raw in steps)) fail(400, "invalid", "duration is hour, day, week or null", path, { fields: { duration: "format" } });
    return { duration: raw, until: new Date(Date.now() + steps[raw]).toISOString().replace(/\.\d{3}Z$/, "Z") };
  }
  function chatAccessText(raw, field, path) {
    if (raw == null) return null;
    if (typeof raw !== "string" || [...raw].length > 1000) fail(400, "invalid", field + " is text of at most 1000 characters", path, { fields: { [field]: "format" } });
    return raw;
  }
  // `incoming`, the mode of an allow entry (§9.6, "Modes of an allow"), checked as chat_access.py
  // `_incoming` checks it. No decision model works yet (`decision_model_works`), so `screened`
  // is refused on every write and no entry gives it.
  function chatAccessIncoming(raw, project, path) {
    if (!["direct", "screened", "manual"].includes(raw)) fail(400, "invalid", "incoming is direct, screened or manual", path, { fields: { incoming: "format" } });
    if (project && raw !== "direct") fail(400, "invalid", "a project entry covers no agent chat: its incoming is direct", path, { fields: { incoming: "not_for_project" } });
    if (raw === "screened") fail(400, "invalid", "incoming: screened needs a working decision model of yours", path, { fields: { incoming: "needs_decision_model" } });
    return raw;
  }
  // An allow entry as the lists show it (chat_access.py `shown`): after `incoming`, what it gives a
  // team pair and a foreign pair, null for a project entry. The history keeps the entry without it.
  function chatAccessShown(e) {
    const given = e.project ? null
      : e.incoming === "direct" ? { team: "direct", foreign: "manual" } : { team: "manual", foreign: "manual" };
    const out = {};
    Object.keys(e).forEach((k) => { out[k] = e[k]; if (k === "incoming") out.incoming_effective = given; });
    return JSON.parse(JSON.stringify(out));
  }
  (function startWindow(wanted) {
    if (!["upcoming", "running"].includes(wanted)) return;
    const at = (minutes) => new Date(Date.now() + minutes * 60000).toISOString().replace(/\.\d{3}Z$/, "Z");
    const stamp = at(0);
    maintenanceRow = { id: "mnt-fixture", from: wanted === "running" ? at(-10) : at(90), until: wanted === "running" ? at(20) : at(120),
      text: "Database upgrade; agents wait it out.", by: "hum-maintainer", created_at: stamp, updated_at: stamp };
  })(params.get("maintenance"));
  // Its state by the clock, as the hub reads it on every request; null once it is over.
  function maintenanceView(admin) {
    const row = maintenanceRow;
    if (!row || Date.parse(row.until) <= Date.now()) return null;
    const view = { from: row.from, until: row.until, text: row.text, state: Date.parse(row.from) <= Date.now() ? "running" : "upcoming" };
    return admin ? Object.assign(view, { by: row.by, created_at: row.created_at, updated_at: row.updated_at }) : view;
  }
  function maintenanceChange(action, row) {
    maintenanceChanges.unshift({ id: localId("mch"), action, window: { id: row.id, from: row.from, until: row.until, text: row.text },
      by: me().member.id, at: nowIso() });
  }
  // What a running window does not refuse (§16.12, MAINTENANCE_OPEN in the hub's middleware),
  // the sign-in page's two reads included, as the lead decided on tsk-12hwmpykz2ht (hub: #1241);
  // GET /me is read only.
  const MAINTENANCE_OPEN = /^\/(health|maintenance|admin\/maintenance(\/end|\/changes)?|auth\/(login|logout|session|methods|pages\/sign_in|email-link|email-code|second-factor\/(verify|email))|auth\/oauth\/(github|gitlab)\/(start|callback))$/;

  const PRESETS = {
    hierarchical: {
      claim_policy: "self-claim", done_authority: "reviewer", contract_arbiter: "trust:admin",
      tag_authority: "human", steward_writes: "cards_only", lease_seconds: 7200, max_placements: 8,
    },
    solo: {
      claim_policy: "self-claim", done_authority: "holder", contract_arbiter: null,
      tag_authority: "human", steward_writes: "cards_only", lease_seconds: 7200, max_placements: 8,
    },
  };

  // docs/api.md §3, §6.2: a briefing is Markdown of at most 16 KiB,
  // counted in characters (code points) as the hub counts them.
  const BRIEFING_CHARS = 16 * 1024;

  // A successful DELETE of a membership, by Idempotency-Key (§1.5, §6.2 "Leaving
  // a project"): the fixture hub has no store for every call, only this one, so a
  // retry of leaving replays the stored 200 after the caller is no member.
  const memberDeleteReplay = new Map();
  const OUTSIDE_STAY = ["coder", "designer", "writer", "marketing", "expert"];  // never blue-team (B.1 of §6.30)
  // `members` or `anyone`, as the hub reads an unset value (§6.1): `anyone` while the
  // page is served, `members` otherwise. The fixture has no moderation hold to add.
  function ownersMode(p) {
    const set = p.policy && p.policy.agent_owners;
    if (set === "members" || set === "anyone") return set;
    return p.public_page === "on" && p.state !== "archived" ? "anyone" : "members";
  }
  function outsideStays(agent, p) {
    const roles = (p.policy && p.policy.outside_roles) || ["coder"];
    const base = agent.role_base || agent.role;
    return (agent.trust === "member" || agent.trust === "guest") && roles.includes(agent.role) && OUTSIDE_STAY.includes(base);
  }
  // The human namespace owner, or an owner of the organisation that owns the project (§6.25, §6.26).
  function namespaceBlocks(slug, targetId) {
    const owner = (project(slug, "").owner) || {};
    if (owner.id === targetId) return true;
    if (typeof owner.id !== "string" || !owner.id.startsWith("org-")) return false;
    const members = (orgsData().members || {})[owner.id] || [];
    return (members.find((x) => x.id === targetId) || {}).role === "owner";
  }
  function headerOf(headers, name) {
    if (!headers) return "";
    const want = name.toLowerCase();
    const found = Object.keys(headers).find((k) => k.toLowerCase() === want);
    return found ? headers[found] : "";
  }
  function deleteMember(m, body, path, query, headers) {
    const key = headerOf(headers, "idempotency-key");
    const call = "DELETE /projects/" + m[1] + "/members/" + m[2];
    if (key) {
      const stored = memberDeleteReplay.get(key);
      if (stored) {
        if (stored.call !== call) fail(409, "idempotency_mismatch", "A different request was already sent under this key.", path);
        return stored.body;
      }
    }
    const who = caller(m[1], path);
    const leaving = who.member.kind === "human" && who.member.id === m[2];
    if (!who.admin && !leaving) fail(403, "forbidden", "members:admin needed", path, { scope: "members:admin" });
    const list = file(m[1], "members.json", path);
    list.removed = list.removed || [];
    // A human who already left is no member: a repeat without the same key is not_found (§6.2).
    if (leaving && !me().projects.some((p) => p.slug === m[1])) fail(404, "not_found", "Not found", path);
    // A second DELETE by a caller who is still a member answers 200 with the removed member.
    if (!leaving) {
      const gone = list.removed.find((x) => x.id === m[2]);
      if (gone) return gone;
    }
    if (namespaceBlocks(m[1], m[2])) {
      fail(409, "namespace_owner", "the project's namespace owner is not removed", path, { projects: [fullOf(m[1])] });
    }
    const target = member(m[1], m[2], path);
    if (!leaving) {
      agentLimits(who.member, target, null, path);
      const consent = consentFor(m[1], who.member, "Remove " + target.handle);
      if (consent) return consent;
      // By trust, not a scope: only an owner removes an owner, and the last one stays (§2.3).
      if (target.trust === "owner" && who.member.kind === "human" && trustIn(m[1]) !== "owner") {
        fail(403, "forbidden", "only an owner removes an owner", path, { reason: "owner_only" });
      }
    }
    if (target.trust === "owner" && list.items.filter((x) => x.trust === "owner").length === 1) {
      fail(400, "invalid", "the last owner cannot be removed", path, { fields: { member: "last_owner" } });
    }
    const at = nowIso();
    ((fixtures()[m[1] + "/credentials.json"] || {})[target.id] || { items: [] }).items.forEach((c) => {
      if (!c.revoked_at) { c.revoked_at = at; c.revoked_by = me().member.id; c.revoked_reason = "member_removed"; c.session_id = null; }
    });
    file(m[1], "tasks.json", path).items.forEach((t) => { if (t.claim && t.claim.holder === target.id) t.claim = null; });
    if (leaving) {
      const p = project(m[1], path);
      const mode = ownersMode(p);
      list.items.forEach((x) => {
        if (x.kind !== "agent" || x.owner_id !== target.id || x.isolated) return;
        if (mode === "anyone" && outsideStays(x, p)) return;
        // blue-team is closed to an outside owner's agent: it continues as a coder where
        // coder is listed, as the hub does (§6.2), and is isolated otherwise.
        if (mode === "anyone" && (x.role_base || x.role) === "blue-team" && (x.trust === "member" || x.trust === "guest")
          && ((p.policy && p.policy.outside_roles) || ["coder"]).includes("coder")) {
          x.role = "coder";
          x.role_base = "coder";
          return;
        }
        x.isolated = { reason: "The agent's owner is no longer a member of this project.", since: at, by: "hub" };
      });
      const data = me();
      data.projects = data.projects.filter((row) => row.slug !== m[1] && row.id !== p.id);
      if (Array.isArray(data.member.start_tabs)) data.member.start_tabs = data.member.start_tabs.filter((id) => id !== p.id);
    }
    list.items = list.items.filter((x) => x !== target);
    list.items.forEach((x) => { if (x.reports_to === target.id) x.reports_to = null; });
    const removed = Object.assign({}, target, { removed_at: at });
    list.removed.push(removed);
    if (key) memberDeleteReplay.set(key, { call, body: JSON.parse(JSON.stringify(removed)) });
    return removed;
  }

  // [method, pattern, handler(match, body, path, query, headers)]. One row per
  // endpoint the views use; the patterns match the path below /api/v1
  // without the query string. `headers` is set on a call that sends one.
  const routes = [
    // §16.9, "Explore, signed in": every project with a page now, `{name, full_name}` alone, by its
    // name without regard to case, then the full name; the same for everyone (starrable, above).
    ["GET", /^\/public\/explore$/, () => ({
      projects: starrable().map((p) => ({ name: p.name, full_name: p.full_name }))
        .sort((a, b) => a.name.toLowerCase().localeCompare(b.name.toLowerCase()) || (a.full_name < b.full_name ? -1 : a.full_name > b.full_name ? 1 : 0)),
    })],
    // §6.27: a person or an organisation as this signed-in human may see
    // them; an alias answers with the current handle; whoever shows the
    // caller nothing, like an unknown name, not_found.
    ["GET", /^\/people\/([^/?]+)$/, (m, body, path) => {
      const name = decodeURIComponent(m[1]);
      const self = me().member;
      if (self.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
      const listed = (list) => ({ projects: list.slice(0, 100), projects_total: list.length });
      const person = ((fixtures()["people.json"] || { items: [] }).items).find((x) => x.handle === name || (x.aliases || []).includes(name));
      if (person) { const v = Object.assign({}, person, { contact: contactsList().some((c) => c.handle === person.handle) }); delete v.aliases; return v; }
      if (self.handle === name) {
        const own = me().projects.map((x) => ({ full_name: x.full_name, name: x.name, shared: true }));
        return Object.assign({ kind: "human", handle: self.handle, display_name: self.display_name, avatar_url: self.avatar_url || null,
          // Every active account has its page (§16.9), whatever public_profile says; the fixture's caller is active.
          page_served: true, public_bio: self.public_bio || null,
          website: self.website || null, social: self.social || {}, agents: [] }, listed(own));
      }
      const org = orgsData().items.find((o) => o.handle === name || (o.aliases || []).includes(name));
      if (!org) fail(404, "not_found", "no such person or organisation", path);
      const mine = me().projects.filter((x) => x.full_name.startsWith(org.handle + "/")).map((x) => ({ full_name: x.full_name, name: x.name, shared: true }));
      // Its projects whose public page is on as well, each once (§6.27).
      Object.keys(fixtures()).filter((k) => k.endsWith("/project.json")).map((k) => fixtures()[k])
        .filter((x) => x && x.owner && x.owner.handle === org.handle && x.public_page === "on" && !mine.some((y) => y.full_name === x.full_name))
        .forEach((x) => mine.push({ full_name: x.full_name, name: x.name, shared: false }));
      mine.sort((a, b) => (a.full_name < b.full_name ? -1 : 1));
      const member = !!orgRole(org);
      // The switch stands in for the hub's store here (web/context/organisations.md efe947bc): the
      // real hub answers page_served true while it serves the organisation's page, which is while
      // public pages are on, the switch is on and no moderation hold stands (§6.27, §16.8;
      // hub public_orgs.served, routes/people.py). The fixture has no instance switch, and a
      // deleted organisation is gone from its list; a hold is `moderation`, as the other routes read it.
      const served = org.public_page === "on" && !org.moderation;
      if (!member && !served && !mine.length) fail(404, "not_found", "no such person or organisation", path);
      const out = Object.assign({ kind: "organisation", handle: org.handle, display_name: org.display_name, avatar_url: member ? org.avatar_url || null : null,
        page_served: served }, listed(mine));
      // Members read each other's names, not each other's pictures (§6.10).
      if (member) out.members = (orgsData().members[org.id] || []).map((x) => ({ handle: x.handle, display_name: x.display_name, avatar_url: null, role: x.role }));
      return out;
    }],
    // §6.29 Contacts (shown as Follow / Unfollow / Following / Followers): humans only, idempotent 204.
    ["PUT", /^\/people\/([^/?]+)\/contact$/, (m, body, path) => {
      const self = me().member;
      if (self.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
      const person = resolveContactTarget(decodeURIComponent(m[1]), self, path);
      const list = contactsList();
      if (!list.some((c) => c.handle === person.handle)) {
        list.unshift({ handle: person.handle, display_name: person.display_name, avatar_url: person.avatar_url || null, since: new Date().toISOString() });
      }
      return null;
    }],
    ["DELETE", /^\/people\/([^/?]+)\/contact$/, (m, body, path) => {
      const self = me().member;
      if (self.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
      const person = resolveContactTarget(decodeURIComponent(m[1]), self, path);
      const list = contactsList();
      const idx = list.findIndex((c) => c.handle === person.handle);
      if (idx >= 0) list.splice(idx, 1);
      return null;
    }],
    ["GET", /^\/me\/contacts(?:\?.*)?$/, (m, body, path) => {
      if (me().member.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
      return contactPage(contactsList(), path, "contacts:");
    }],
    ["GET", /^\/me\/contact-of(?:\?.*)?$/, (m, body, path) => {
      if (me().member.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
      return contactPage(followersList(), path, "contact-of:");
    }],
    // §2.6.1–2.6.3 in one tab: this tab makes the code, and a simulated
    // phone has entered it by the second read, so the approval can be seen.
    ["GET", /^\/auth\/methods$/, () => ({ password: true, device_code: signInSetting.device_code.value, email_link: signInView().email_link_available,
      password_reset: signInView().password_reset_available, registration: false, terms: null, providers: offeredProviders() })],
    // §2.11.2: a provider's start, unauthenticated; a provider that is off answers method_disabled,
    // an id that is neither github nor gitlab not_found. The flow itself is the hub's: the fixture
    // names the provider's page and keeps nothing.
    ["POST", /^\/auth\/oauth\/([^/]+)\/start$/, (m, body, path) => {
      if (!Object.hasOwn(PROVIDER_LABELS, m[1])) fail(404, "not_found", "Not found", path);
      if (!signInProviders()[m[1]].available) fail(403, "forbidden", "this sign-in provider is off", path, { reason: "method_disabled" });
      return { authorize_url: AUTHORIZE_AT[m[1]] };
    }],
    // §2.11.3: the sign-up page's draft, and its POST as under `allowlist` and `closed`: the
    // fields checked as the hub checks them there (the handle's syntax and fixed reservations, a
    // taken one is the completion's), then 202, the same for every address.
    ["GET", /^\/auth\/oauth\/signup$/, (m, body, path) => {
      const id = signupDraft(path);
      const login = SIGNUP_LOGINS[id];
      const lower = login.toLowerCase();
      return { provider: id, label: PROVIDER_LABELS[id], login, address: "ada@example.org",
        handle_suggestion: /^[a-z0-9][a-z0-9-]{5,30}$/.test(lower) && !SIGNUP_RESERVED.includes(lower) ? lower : null, terms: SIGNUP_TERMS };
    }],
    ["POST", /^\/auth\/oauth\/signup$/, (m, body, path) => {
      const id = signupDraft(path);
      const fields = {};
      const handle = String(body.handle || "").trim();
      if (!/^[a-z0-9][a-z0-9-]{5,30}$/.test(handle)) fields.handle = "invalid";
      else if (SIGNUP_RESERVED.includes(handle)) fields.handle = "reserved";
      const name = String(body.display_name || "").trim();
      if (!name || [...name].length > 64) fields.display_name = "invalid";
      if ([...(body.password || "")].length < 12) fields.password = "string_too_short";
      if (!body.terms_version) fields.terms_version = "required";
      else if (body.terms_version !== SIGNUP_TERMS.version) fields.terms_version = "changed";
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      signupUsed.add(id);
      // Under `open` (?signup_mode=open) the account is made at once, unconfirmed, and signed in;
      // under `second_factor: email` (?signup_mode=email) in a second-factor session (§2.11.3).
      const mode = new URLSearchParams(window.location.search).get("signup_mode");
      if (mode === "open" || mode === "email") {
        startUnconfirmed(mode === "email" ? "sf" : "1", "ada@example.org");
        fixtureSignedIn = true;
        return mode === "email" ? { second_factor: "required", via: "email", expires_in: 900 } : { member: me().member, next: "/" };
      }
      return { expires_in: 86400 };
    }],
    ["GET", /^\/me\/identities$/, () => ({ items: identities.map((x) => Object.assign({}, x)) })],
    ["POST", /^\/me\/identities\/([^/]+)\/start$/, (m, body, path) => {
      if (!Object.hasOwn(PROVIDER_LABELS, m[1])) fail(404, "not_found", "Not found", path);
      if (!signInProviders()[m[1]].available) fail(403, "forbidden", "this sign-in provider is off", path, { reason: "method_disabled" });
      if (identities.some((x) => x.provider === m[1])) fail(409, "conflict", "this sign-in provider is already linked", path, { reason: "provider_linked" });
      return { authorize_url: AUTHORIZE_AT[m[1]] };
    }],
    // Idempotent for one's own ids, not_found for any other (§2.11.5).
    ["DELETE", /^\/me\/identities\/([^/]+)$/, (m, body, path) => {
      const at = identities.findIndex((x) => x.id === m[1]);
      if (at < 0 && !unlinkedIds.has(m[1])) fail(404, "not_found", "Not found", path);
      if (at >= 0) { unlinkedIds.add(m[1]); identities.splice(at, 1); }
      return null;
    }],
    // §2.10 a forgotten password. The fixture's links: reset-plain (no second factor), reset-totp
    // (its code 123456, a recovery code ABCD-EFGH-JKMN), reset-email (the mail is the factor);
    // any other token is dead. A link is used once.
    ["POST", /^\/auth\/password-reset$/, (m, body, path) => {
      if (!signInView().password_reset_available) fail(403, "forbidden", "resets by mail are off", path, { reason: "method_disabled" });
      return { expires_in: 1800 };
    }],
    ["POST", /^\/auth\/password-reset\/check$/, (m, body, path) => {
      if (!signInView().password_reset_available) fail(403, "forbidden", "resets by mail are off", path, { reason: "method_disabled" });
      const factor = resetLinks[body.token];
      if (factor === undefined || resetUsed.has(body.token)) fail(403, "code_invalid", "this link or code does not work", path);
      return { display_name: "Maintainer", handle: "maintainer", factor };
    }],
    ["POST", /^\/auth\/password-reset\/complete$/, (m, body, path) => {
      if (!signInView().password_reset_available) fail(403, "forbidden", "resets by mail are off", path, { reason: "method_disabled" });
      if (typeof body.new !== "string" || [...body.new].length < 12) fail(400, "invalid", "a password has at least 12 characters", path, { fields: { new: "too_short" } });
      const factor = resetLinks[body.token];
      if (factor === undefined || resetUsed.has(body.token)) fail(403, "code_invalid", "this link or code does not work", path);
      if (factor === "totp" && body.code !== "123456" && body.recovery_code !== "ABCD-EFGH-JKMN") fail(403, "code_invalid", "this link or code does not work", path);
      resetUsed.add(body.token);
      return {};
    }],
    // §3.4: the invitation page and accepting, signed out and in; per token
    // fixtures/invitations.json says what the page shows or how accept refuses.
    ["GET", /^\/invitations\/([^/]+)$/, (m, body, path) => {
      const view = (fixtures()["invitations.json"].pages || {})[m[1]];
      if (!view) fail(404, "not_found", "Not found", path);
      return view;
    }],
    ["POST", /^\/invitations\/([^/]+)\/accept$/, (m, body, path) => {
      if (!fixtureSignedIn) fail(401, "unauthenticated", "Not signed in", path);
      const data = fixtures()["invitations.json"];
      const view = (data.pages || {})[m[1]];
      if (!view) fail(404, "not_found", "Not found", path);
      const no = (data.refusals || {})[m[1]];
      if (no) fail(no.status, no.code, no.message, path, no.details || {});
      // One named before a proxy was an agent's role alone admits nobody, and stays (§2.3, §3.4).
      if (view.role === "proxy") fail(403, "forbidden", "the role proxy is for agents only", path, { reason: "proxy_is_for_agents" });
      delete data.pages[m[1]];
      return { id: me().member.id, kind: "human", handle: me().member.handle, display_name: me().member.display_name, trust: view.trust, role: view.role };
    }],
    // §3.4: a project's invitations, for a human with members:admin.
    ["GET", /^\/projects\/([^/]+)\/invitations$/, (m, body, path) => {
      forHumans(path);
      if (!scopeIn(m[1], "members:admin")) fail(403, "forbidden", "members:admin", path, { scope: "members:admin" });
      return { items: invitationsOf(m[1]).slice().sort((a, b) => (a.created_at < b.created_at ? 1 : -1)).map((x) => Object.assign({}, x, { url: undefined })), next_cursor: null };
    }],
    ["POST", /^\/projects\/([^/]+)\/invitations$/, (m, body, path) => {
      forHumans(path);
      const trust = trustIn(m[1]);
      if (!scopeIn(m[1], "members:admin")) fail(403, "forbidden", "members:admin", path, { scope: "members:admin" });
      const fields = {};
      // §3.4: trust and role, never the role proxy (an agent's, §2.3); owner and admin only from an owner.
      const wantTrust = body.trust || "member";
      const want = body.role || "coder";
      if (!["owner", "admin", "member", "guest"].includes(wantTrust)) fields.trust = "unknown";
      // A built-in role or one of the project's own (routes/invitations.py, §2.3).
      if (roleBaseIn(m[1], want, path) === null) fields.role = "unknown";
      // A proxy is an agent: refused before the issuer's trust is looked at, as the hub does.
      else if (want === "proxy") fail(400, "invalid", "the role proxy is for agents only", path, { fields: { role: "proxy_is_for_agents" } });
      // The caller's trust, not a scope: only trust owner grants these (invitations.may_issue).
      if (["admin", "owner"].includes(wantTrust) && trust !== "owner") {
        fail(403, "forbidden", "only an owner invites an owner or an admin", path, { reason: "owner_only" });
      }
      const ttl = body.ttl_seconds === undefined ? 86400 : body.ttl_seconds;
      if (!(ttl >= 60 && ttl <= 604800)) fields.ttl_seconds = "out_of_range";
      if (body.address !== undefined && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(String(body.address))) fields.address = "invalid";
      if (body.handle !== undefined && body.address !== undefined) fields.handle = "with_address";
      if (body.note !== undefined && utf8Bytes(String(body.note)) > 1024) fields.note = "too_long";
      // §3.4 `via`: the join host's link by default where one is configured, else the public one.
      const joinUrl = fixtures()["auth-session.json"].join_url || null;
      const via = body.via === undefined ? (joinUrl ? "join" : "public") : body.via;
      if (!["join", "public"].includes(via)) fields.via = "invalid";
      else if (via === "join" && !joinUrl) fields.via = "no_join_host";
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      const list = invitationsOf(m[1]);
      // §3.4 by handle: a person's handle or live alias (fixtures/people.json); an organisation's
      // is not_a_person, any other name unknown; a member, or one an open invitation names, too.
      let person = null;
      if (body.handle !== undefined) {
        const name = String(body.handle);
        const refuse = (why) => fail(400, "invalid", "the request does not validate", path, { fields: { handle: why } });
        if (!/^[a-z0-9][a-z0-9-]{1,30}$/.test(name)) refuse("format");
        person = ((fixtures()["people.json"] || { items: [] }).items).find((x) => x.kind === "human" && (x.handle === name || (x.aliases || []).includes(name)))
          || (me().member.handle === name ? me().member : null); // the caller is a person too, as GET /people says
        if (!person) refuse(orgsData().items.some((o) => o.handle === name || (o.aliases || []).includes(name)) ? "not_a_person" : "unknown");
        if (((fixtures()[m[1] + "/members.json"] || { items: [] }).items).some((x) => x.kind === "human" && x.handle === person.handle)) refuse("member");
        if (list.some((x) => x.handle === person.handle && !x.used_at && !x.revoked_at && !x.voided_at && !x.declined_at && Date.parse(x.expires_at) > Date.now())) refuse("invited");
      }
      const token = "fx" + String(list.length + 1).padStart(20, "0");
      const at = nowIso();
      const made = { id: "inv-f" + String(list.length + 1).padStart(3, "0"), project: fullOf(m[1]), trust: wantTrust, role: want, address: body.address || null,
        handle: person ? person.handle : null, note: body.note || null,
        created_by: me().member.id, created_at: at, expires_at: new Date(Date.now() + ttl * 1000).toISOString().replace(/\.\d{3}Z$/, "Z"),
        used_at: null, used_by: null, revoked_at: null, voided_at: null, declined_at: null, via };
      list.push(made);
      // An invitation by handle has no link: the person answers the request in their inbox.
      if (person) return Object.assign({}, made, { invitee: { handle: person.handle, display_name: person.display_name } });
      return Object.assign({}, made, { url: via === "join" ? joinUrl.replace(/\/+$/, "") + "/i/" + token
        : window.location.origin + window.location.pathname + M.route.href("/invite/" + token) });
    }],
    ["DELETE", /^\/projects\/([^/]+)\/invitations\/([^/]+)$/, (m, body, path) => {
      forHumans(path);
      if (!scopeIn(m[1], "members:admin")) fail(403, "forbidden", "members:admin", path, { scope: "members:admin" });
      const x = invitationsOf(m[1]).find((i) => i.id === m[2]);
      if (!x) fail(404, "not_found", "Not found", path);
      if (x.revoked_at) return x;
      if (x.used_at || Date.parse(x.expires_at) <= Date.now()) fail(409, "invalid_transition", "not open", path, { to: "revoked", from: x.used_at ? "used" : "expired" });
      x.revoked_at = nowIso();
      return x;
    }],
    ["POST", /^\/auth\/device-codes$/, (m, body, path) => {
      if (!fixtureSignedIn) fail(401, "unauthenticated", "Not signed in", path);
      const code = "K7QM4XPR9D2F";
      deviceSim = { id: "dvc-" + (++deviceSerial), code, status: "waiting", reads: 0, match: 47,
        expires_at: new Date(Date.now() + 5 * 60 * 1000).toISOString().replace(/\.\d{3}Z$/, "Z") };
      return { id: deviceSim.id, code: "K7QM-4XPR-9D2F", url: window.location.origin + window.location.pathname + M.route.href("/sign-in/code?c=" + code), expires_at: deviceSim.expires_at };
    }],
    ["GET", /^\/auth\/device-codes\/([^/]+)$/, (m, body, path) => {
      const d = deviceOf(m[1], path);
      if (d.status === "waiting" && ++d.reads >= 2) {
        d.status = "redeemed";
        d.device = { ip: "203.0.113.24", redeemed_at: nowIso(), user_agent: "Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1",
          browser: "Safari", os: "iOS", new_device: true };
      }
      return deviceView(d);
    }],
    ["POST", /^\/auth\/device-codes\/([^/]+)\/approve$/, (m, body, path) => {
      const d = deviceOf(m[1], path);
      if (d.status !== "redeemed") fail(409, "conflict", "the code is not waiting for an approval", path);
      if (body.number !== d.match) { d.status = "denied"; fail(400, "code_invalid", "the code does not work", path); }
      d.status = "approved";
      return deviceView(d);
    }],
    ["POST", /^\/auth\/device-codes\/([^/]+)\/deny$/, (m, body, path) => { const d = deviceOf(m[1], path); d.status = "denied"; return deviceView(d); }],
    ["DELETE", /^\/auth\/device-codes\/([^/]+)$/, (m, body, path) => { const d = deviceOf(m[1], path); d.status = "denied"; return deviceView(d); }],
    // The new device's side: a code typed in, the wait, and the session.
    ["POST", /^\/auth\/device-login$/, (m, body, path) => {
      const typed = String(body.code || "").toUpperCase().replace(/[\s-]/g, "");
      if (!deviceSim || typed !== deviceSim.code || !["waiting", "redeemed"].includes(deviceSim.status) || deviceSim.pending) fail(400, "code_invalid", "the code does not work", path);
      deviceSim.pending = true;
      deviceSim.status = "redeemed";
      return { status: "redeemed", expires_at: deviceSim.expires_at, match_number: deviceSim.match };
    }],
    ["GET", /^\/auth\/device-login$/, (m, body, path) => {
      if (!deviceSim || !deviceSim.pending) fail(404, "not_found", "Not found", path);
      const view = { status: deviceSim.status, expires_at: deviceSim.expires_at, match_number: deviceSim.match };
      if (deviceSim.status === "approved") view.account = { handle: me().member.handle, display_name: me().member.display_name, avatar_url: me().member.avatar_url || null };
      return view;
    }],
    ["POST", /^\/auth\/device-login\/complete$/, (m, body, path) => {
      if (!deviceSim || !deviceSim.pending) fail(404, "not_found", "Not found", path);
      if (deviceSim.status !== "approved") fail(409, "conflict", "the code is not approved", path);
      deviceSim.status = "used";
      fixtureSignedIn = true;
      return { member: me().member, next: "/" };
    }],
    // §2.6.3: always 202; the fixtures' mailed code is 482913.
    ["POST", /^\/auth\/email-link$/, (m, body) => { mailPending = true; mailNext = body.next || "/"; return { expires_in: 900 }; }],
    ["POST", /^\/auth\/email-code$/, (m, body, path) => {
      if (!mailPending || String(body.code || "").replace(/\s/g, "") !== "482913") fail(400, "code_invalid", "the code does not match", path);
      mailPending = false;
      fixtureSignedIn = true;
      return { member: me().member, next: mailNext };
    }],
    // §19.2: an entry belongs to its store; a deleted one keeps its row without the text.
    ["GET", /^\/projects\/([^/]+)\/memory$/, (m, body, path, query) => {
      // memory.py:239-244: store, role, q, deleted and limit (50, 1 to 200), then the membership; a cursor
      // the list gave out.
      const { limit, deleted } = queryArgs(query, path, { store: ["team", "role", "community"], role: { min: 0, max: 24 },
        q: { min: 1, max: 200 }, deleted: "bool", limit: { int: [50, 1, 200] } });
      unresolvedGone(m[1], path);
      const start = offsetCursor(query, path);
      const q = (query.get("q") || "").toLowerCase();
      const items = mockMemory.filter((e) => (!query.get("store") || e.store === query.get("store"))
        && (!query.get("member_id") || e.member_id === query.get("member_id"))
        && (!query.get("role") || e.role === query.get("role"))
        && (!q || (e.text || "").toLowerCase().includes(q) || e.tags.includes(q))
        && (deleted || !e.deleted)).slice().reverse();
      return { items: items.slice(start, start + limit), next_cursor: start + limit < items.length ? String(start + limit) : null };
    }],
    ["POST", /^\/projects\/([^/]+)\/memory$/, (m, body, path) => {
      if (!body.text || !body.text.trim()) fail(400, "invalid", "an entry needs text", path, { fields: { text: "blank" } });
      // Without `role`, the caller's own (§19.2): its role there, not the membership `mineIn` gives.
      const roleIn = (slug) => { const p = (me().projects || []).find((x) => x.slug === slug || x.full_name === slug || x.full_name.endsWith("/" + slug)); return p ? p.role : null; };
      const entry = { id: "mem-" + (mockMemory.length + 1), store: body.store, member_id: null, role: body.store === "role" ? body.role || roleIn(decodeURIComponent(m[1])) : undefined, text: body.text, tags: body.tags || [],
        by: { kind: "human", member_id: me().member.id, handle: me().member.handle }, confirmed_by: null, request_id: null, created_at: nowIso(), deleted: null };
      mockMemory.push(entry);
      return entry;
    }],
    ["DELETE", /^\/projects\/([^/]+)\/memory\/([^/]+)$/, (m, body, path) => {
      const entry = mockMemory.find((e) => e.id === m[2]);
      if (!entry) fail(404, "not_found", "no such entry", path);
      Object.assign(entry, { text: null, deleted: { by: { handle: me().member.handle }, reason: (body && body.reason) || null, at: nowIso() } });
      return entry;
    }],
    // §19.1: a soul, its owner's.
    ["GET", /^\/agents\/([^/]+)\/soul$/, (m) => mockSoul(m[1])],
    ["GET", /^\/agents\/([^/]+)\/soul\/versions$/, (m) => ({ items: mockSoulVersions[m[1]] || [] })],
    ["PUT", /^\/agents\/([^/]+)\/soul$/, (m, body) => {
      const soul = { agent_id: m[1], markdown: body.markdown, version: mockSoul(m[1]).version + 1, by: { kind: "human", id: me().member.id, handle: me().member.handle }, confirmed_by: null, updated_at: nowIso() };
      (mockSoulVersions[m[1]] = mockSoulVersions[m[1]] || []).unshift({ version: soul.version, markdown: soul.markdown, by: soul.by, confirmed_by: null, at: soul.updated_at });
      mockSouls[m[1]] = soul;
      return soul;
    }],
    ["GET", /^\/auth\/session$/, (m, body, path) => {
      if (!fixtureSignedIn) fail(401, "unauthenticated", "Not signed in", path);
      // §2.8.2, §2.11.4: an unconfirmed account's `unconfirmed`, and its second-factor session.
      const waiting = unconfirmedState();
      const unconfirmed = waiting ? { deadline: waiting.deadline, address_taken: !waiting.address } : null;
      if (waiting && waiting.sf) {
        return Object.assign({ second_factor: "required", via: "email", session_id: fixtures()["sessions.json"].current, csrf_token: "fixture-csrf",
          expires_at: new Date(Date.now() + 900000).toISOString().replace(/\.\d{3}Z$/, "Z"), mail: waiting.address ? "sent" : "unavailable" },
        waiting.address ? { address_hint: addressHint(waiting.address) } : null, { unconfirmed });
      }
      return Object.assign({ session_id: fixtures()["sessions.json"].current }, fixtures()["auth-session.json"],
        window.MAITY_FIXTURE_ENROLMENT ? { second_factor: "enrolment_required" } : null, unconfirmed ? { unconfirmed } : null);
    }],
    // §2.6.5: the human's sessions, newest first; ended ones of 30 days on ask.
    ["GET", /^\/auth\/sessions$/, (m, body, path, query) => {
      const all = fixtures()["sessions.json"];
      const items = all.items.filter((s) => query.get("ended") === "true" || !s.ended_at)
        .slice().sort((a, b) => (a.created_at < b.created_at ? 1 : -1))
        .map((s) => Object.assign({ current: s.id === all.current }, s));
      return { items, next_cursor: null };
    }],
    ["DELETE", /^\/auth\/sessions\/([^/]+)$/, (m, body, path) => {
      const s = sessionOf(m[1], path);
      if (s.ended_at) return { ended: true };
      mayEnd(s, path);
      endSession(s, s.id === fixtures()["sessions.json"].current ? "logout" : "revoked");
      return { ended: true };
    }],
    // §2.6.5: "This was me", checked in the hub's order; it marks nothing
    // read, as a sign-in is no bell item.
    ["POST", /^\/auth\/sessions\/([^/]+)\/confirm$/, (m, body, path) => {
      const all = fixtures()["sessions.json"];
      const s = all.items.find((x) => x.id === m[1]);
      if (!s || s.ended_at) fail(404, "not_found", "no such session", path);
      const cur = currentSession();
      const refuse = (reason) => fail(403, "forbidden", "this session may not confirm that one", path, { reason });
      if (s.id === cur.id || !(Date.parse(cur.created_at) < Date.parse(s.created_at))) refuse("not_earlier");
      if (!cur.good_standing) refuse("not_in_good_standing");
      if (!s.good_standing) Object.assign(s, { good_standing: true, confirmed_at: nowIso(), confirmed_by: cur.id });
      return Object.assign({ current: false }, s);
    }],
    ["POST", /^\/auth\/sessions\/end-others$/, (m, body, path) => {
      // From a session not in good standing only the others not in good
      // standing, and while it is under an hour old none older than itself.
      const cur = currentSession();
      const ended = activeSessions().filter((s) => s.id !== cur.id && (cur.good_standing
        || (!s.good_standing && !(youngerThanHour(cur) && Date.parse(s.created_at) < Date.parse(cur.created_at)))));
      ended.forEach((s) => endSession(s, "end_others"));
      return { ended: ended.length };
    }],
    // §2.6.3: a held address change, approved or rejected by what it names.
    ["POST", /^\/me\/notification-settings\/email\/address-change\/(approve|reject)$/, (m, body, path) => {
      const email = fixtures()["notifications.json"].settings.email;
      const held = email && email.address_change;
      const cur = currentSession();
      if (!cur.good_standing) fail(403, "forbidden", "not in good standing", path, { reason: "not_in_good_standing" });
      if (m[1] === "approve" && Date.now() - Date.parse(cur.created_at) < 24 * 3600 * 1000) fail(403, "forbidden", "this session is too new", path, { reason: "session_too_new" });
      if (!held || held.id !== body.id || held.address !== body.address) fail(409, "conflict", "not the held change", path);
      if (m[1] === "approve") Object.assign(email, { pending_address: held.address });
      email.address_change = null;
      return fixtures()["notifications.json"].settings;
    }],
    // §2.1: the verified address signs in, compared as the hub does (trimmed, lower-cased).
    ["POST", /^\/auth\/login$/, (m, body, path) => {
      const email = fixtures()["notifications.json"].settings.email;
      const given = String(body.email || "").trim().toLowerCase();
      if (!email.address || !email.verified_at || given !== email.address.toLowerCase() || !body.password
        || (fixturePassword !== null && body.password !== fixturePassword)) {
        fail(401, "unauthenticated", "the address or password is wrong", path);
      }
      fixtureSignedIn = true;
      // §2.8.5: a session that must set the factor up first is told so, and no next.
      if (window.MAITY_FIXTURE_ENROLMENT) return { second_factor: "enrolment_required" };
      return { member: me().member, next: body.next || "/" };
    }],
    // §2.7.1: always 202 for a well-formed request; what follows is in the mail.
    ["POST", /^\/auth\/register$/, (m, body, path) => {
      const fields = {};
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(String(body.address || ""))) fields.address = "invalid";
      if ([...(body.password || "")].length < 12) fields.password = "too_short";
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      return { expires_in: 86400 };
    }],
    // docs/api.md §2.1: any password signs in until one is set here; then
    // that one. The new one has at least 12 characters, as the hub wants.
    ["POST", /^\/auth\/password$/, (m, body, path) => {
      if (!body.current || (fixturePassword !== null && body.current !== fixturePassword)) {
        fail(400, "invalid", "the current password is wrong", path, { fields: { current: "mismatch" } });
      }
      if ([...(body.new || "")].length < 12) fail(400, "invalid", "a password has at least 12 characters", path, { fields: { new: "too_short" } });
      fixturePassword = body.new;
      return { member: me().member };
    }],
    ["POST", /^\/auth\/logout$/, () => {
      fixtureSignedIn = false;
      return { member: me().member };
    }],
    // open_requests is derived from the request fixtures, so that answers
    // given in this tab show in the counts.
    ["GET", /^\/me$/, () => meView()],
    // §18.2: the human's notifications. inbox counts the open requests as
    // /me does; chat and the rest count the unread items of their kind
    // (the hub's chat count is the conversations' unread, which the
    // fixtures do not keep apart).
    ["GET", /^\/me\/notifications$/, (m, body, path, query) => {
      const n = fixtures()["notifications.json"];
      // notifications.py:113-114: limit 20, 0 to 50, and a cursor of at most 512 characters, together.
      const fields = {};
      const { limit } = readInts(query, { limit: [20, 0, 50] }, fields);
      if (query.get("cursor") !== null && [...query.get("cursor")].length > 512) fields.cursor = "string_too_long";
      refuseFields(fields, path);
      const { counts, by_project: byProject } = notificationCounts();
      const kinds = query.get("kind") ? query.get("kind").split(",") : null;
      (kinds || []).forEach((k) => {
        if (!ITEM_KINDS.includes(k)) fail(400, "invalid", "the request does not validate", path, { fields: { kind: "unknown" } });
      });
      // Checked beside after too (notifications.py:131-134).
      const offset = offsetCursor(query, path);
      const projects = query.get("project") ? query.get("project").split(",") : null;
      const view = (x) => {
        const out = Object.assign({}, x);
        delete out.open_matter;
        return out;
      };
      const items = n.items.filter((x) => (query.get("unread") !== "true" || !x.read)
        && (!kinds || kinds.includes(x.kind)) && (!projects || (x.project && projects.includes(x.project.full_name))));
      const after = query.get("after");
      const head = headOf(n.items);
      if (after !== null) {
        if (!limit) return { counts, by_project: byProject, items: [], sessions_rev: sessionsRev(), next_cursor: null, next_after: after, server_time: nowIso() };
        const past = items.filter((x) => pastOf(x, after)).sort(inOrder);
        const listed = past.slice(0, limit);
        const [a, b] = parts(after);
        const [ha, hb] = parts(head);
        // Cut: moved by what was listed; else the head, never below after.
        const next = past.length > limit
          ? Math.max(a, ...listed.filter((x) => !x.record).map((x) => x.seq)) + "." + Math.max(b, ...listed.filter((x) => x.record).map(recordNo))
          : Math.max(a, ha) + "." + Math.max(b, hb);
        return { counts, by_project: byProject, items: listed.map(view), sessions_rev: sessionsRev(), next_cursor: null, next_after: next, server_time: nowIso() };
      }
      const ordered = items.slice().sort(inOrder).reverse();
      const listed = ordered.slice(offset, offset + limit);
      // §18.2 "Pinned": every unread security item, newest first, at most 50, whatever
      // the filters and the page; an answer to `after` carries none.
      const pinned = n.items.filter((x) => x.kind === "security" && !x.read)
        .sort(inOrder).reverse().slice(0, 50);
      return { counts, by_project: byProject, items: listed.map(view),
        pinned: pinned.map(view), sessions_rev: sessionsRev(),
        next_cursor: limit && offset + limit < ordered.length ? String(offset + limit) : null,
        next_after: head, server_time: nowIso() };
    }],
    // §18.3: by ids, or everything up to a seq (of one kind or project).
    ["POST", /^\/me\/notifications\/read$/, (m, body, path) => {
      const n = fixtures()["notifications.json"];
      if (("ids" in body) === ("up_to" in body)) fail(400, "invalid", "ids or up_to", path, { fields: { body: "invalid" } });
      if ("include_security" in body && ("ids" in body || typeof body.include_security !== "boolean")) {
        fail(400, "invalid", "the request does not validate", path, { fields: { include_security: "invalid" } });
      }
      // A kind outside the five, one removed earlier included, is unknown (§18.3).
      if ("kind" in body && !ITEM_KINDS.includes(body.kind)) fail(400, "invalid", "the request does not validate", path, { fields: { kind: "unknown" } });
      // up_to reaches a security item only with include_security; each one
      // only from a session allowed to, the rest named in `skipped`. Reading
      // one confirms nothing (§18.3).
      const skipped = [];
      n.items.forEach((x) => {
        // An open matter is never marked by a caller (§18.3).
        if (x.read || (x.kind === "inbox" && x.open_matter)) return;
        const covered = body.ids ? body.ids.includes(x.id)
          : (x.kind !== "security" || body.include_security === true) && !pastOf(x, body.up_to)
            && (!body.kind || x.kind === body.kind) && (!body.project || (x.project && x.project.full_name === body.project));
        if (!covered) return;
        const why = x.kind === "security" ? securityRefusal(x) : null;
        if (why) { skipped.push({ id: x.id, reason: why }); return; }
        x.read = true;
      });
      return Object.assign(notificationCounts(), { skipped });
    }],
    // §18.4: the account's settings; a PATCH merges what it names.
    // §19.4: the human's preferences, their versions, the projects that read them.
    ["GET", /^\/me\/preferences$/, () => Object.assign({}, prefs().current, { projects: prefs().projects })],
    ["PUT", /^\/me\/preferences$/, (m, body, path) => {
      const text = typeof body.markdown === "string" ? body.markdown : null;
      if (text === null) fail(400, "invalid", "markdown is required", path, { fields: { markdown: "required" } });
      if (utf8Bytes(text) > 8 * 1024) fail(400, "invalid", "over 8 KiB", path, { fields: { markdown: "too_long" } });
      const now = prefs().current;
      if (body.base_version !== undefined && body.base_version !== now.version) {
        fail(409, "conflict", "the preferences changed", path, { current_version: now.version, base_version: body.base_version });
      }
      return Object.assign({}, writePrefs(text, { kind: "human", id: me().member.id, handle: me().member.handle }, null, null), { projects: prefs().projects });
    }],
    ["GET", /^\/me\/preferences\/versions$/, (m, body, path, query) => {
      // preferences.py:129-134: limit 50, 1 to 200; the cursor a version's digits.
      const limit = pageLimit(query, path);
      const raw = query.get("cursor");
      if (raw !== null && !/^\d+$/.test(raw)) fail(400, "invalid", "the request does not validate", path, { fields: { cursor: "invalid" } });
      const before = raw === null ? Infinity : Number(raw);
      const all = prefs().versions.filter((v) => v.version < before);
      const page = all.slice(0, limit);
      return { items: page, next_cursor: all.length > limit ? String(page[page.length - 1].version) : null };
    }],
    ["PUT", /^\/me\/preferences\/projects\/([^/]+)\/([^/]+)$/, (m, body, path) => {
      const entry = prefs().projects.find((p) => p.full_name === decodeURIComponent(m[1]) + "/" + decodeURIComponent(m[2]));
      if (!entry) fail(404, "not_found", "Not found", path);
      if (typeof body.include !== "boolean") fail(400, "invalid", "include is a boolean", path, { fields: { include: "bool_type" } });
      entry.include = body.include;
      return { slug: entry.slug, full_name: entry.full_name, include: entry.include };
    }],
    ["GET", /^\/me\/notification-settings$/, () => fixtures()["notifications.json"].settings],
    // §5.2 "Meat proxy": the human's own switch and its two parts; nobody
    // sets them for another; the answer is /me (§5.1). The switch sets or clears both parts, then the
    // parts the body names apply; it is on while one part is. The note names
    // the parts set while on, both while off (what switching on would send).
    ["PATCH", /^\/me$/, (m, body, path) => {
      // A refusal changes nothing (§5.1), as the hub's one transaction: every field is checked
      // and written on a copy, which `stored` takes only once the whole request has passed.
      const stored = me().member;
      if (stored.kind !== "human") fail(403, "forbidden", "a human's own change", path, { reason: "humans_only" });
      const mm = JSON.parse(JSON.stringify(stored));
      let starred = null;
      // §6.24: a rename gives the handle up as an alias; a handle alone is a whole request.
      const renamed = "handle" in body && renameSelf(mm, body.handle, path);
      const done = () => {
        Object.assign(stored, mm);
        if (renamed) selfRenames.push(Date.now());
        if ("interface_language" in body) fixtures()["auth-session.json"].member.interface_language = mm.interface_language;
        if (starred) starredIds = starred;
        return meView();
      };
      if ("handle" in body && Object.keys(body).length === 1) return done();
      // The person's public page (§16.9): plain text as §1.7.1 has it, nothing kept (Cc, Cf,
      // Cs, Co, Cn, Zl, Zp; with the u flag a lone surrogate is Cs, a pair is not), named
      // before the length of at most 280 characters, counted in code points as the hub does.
      if ("public_bio" in body && body.public_bio) {
        const bio = String(body.public_bio);
        if (/[\p{Cc}\p{Cf}\p{Cs}\p{Co}\p{Cn}\p{Zl}\p{Zp}]/u.test(bio)) fail(400, "invalid", "the request does not validate", path, { fields: { public_bio: "control_character" } });
        if ([...bio].length > 280) fail(400, "invalid", "the request does not validate", path, { fields: { public_bio: "too_long" } });
      }
      if ("public_profile" in body) mm.public_profile = !!body.public_profile;
      if ("public_presence" in body) mm.public_presence = !!body.public_presence;
      if ("public_stats" in body) {
        if (typeof body.public_stats !== "boolean") fail(400, "invalid", "the request does not validate", path, { fields: { public_stats: "required" } });
        mm.public_stats = body.public_stats;
      }
      // Which agents the person's page lists (§16.9): one of two words, `null` included invalid.
      if ("public_agents" in body) {
        if (body.public_agents === null) fail(400, "invalid", "the request does not validate", path, { fields: { public_agents: "required" } });
        if (!["public_projects", "all"].includes(body.public_agents)) fail(400, "invalid", "the request does not validate", path, { fields: { public_agents: "unknown" } });
        mm.public_agents = body.public_agents;
      }
      if ("public_bio" in body) mm.public_bio = body.public_bio || null;
      // A person's links (§16.9), as hub/person_links.checked: every failing field is named, nothing is stored.
      if ("website" in body || "social" in body || "links_visible" in body) {
        const errors = {};
        if (body.website) { const problem = websiteProblem(body.website, 200); if (problem) errors.website = problem; }
        if ("links_visible" in body && !["private", "friends", "colleagues", "friends_and_colleagues", "everyone"].includes(body.links_visible)) errors.links_visible = "unknown";
        const merged = Object.assign({}, mm.social || {});
        const isObject = body.social && typeof body.social === "object" && !Array.isArray(body.social);
        if (body.social !== undefined && body.social !== null && !isObject) errors.social = "format";
        Object.entries(isObject ? body.social : {}).forEach(([network, name]) => {
          if (!(network in PERSON_NETWORK_FORMS)) errors["social." + network] = "unknown";
          else if (!name) delete merged[network];
          else { const fixed = personNetworkName(network, name); if (fixed === null) errors["social." + network] = "format"; else merged[network] = fixed; }
        });
        if (Object.keys(errors).length) fail(400, "invalid", "the request does not validate", path, { fields: errors });
        if ("website" in body) mm.website = body.website || null;
        if ("social" in body) mm.social = body.social === null ? {} : merged;
        if ("links_visible" in body) mm.links_visible = body.links_visible;
      }
      if ("interface_language" in body) {
        const chosen = body.interface_language;
        if (chosen !== null && !FIXTURE_LANGUAGES.some((l) => l.tag === chosen && l.interface)) {
          fail(400, "invalid", "the request does not validate", path, { fields: { interface_language: "unknown_language" } });
        }
        mm.interface_language = chosen;
      }
      // §5.1 "Start tabs": always the whole list, projects of one's own, each once; null resets.
      if ("start_tabs" in body) {
        const list = body.start_tabs;
        const mine = me().projects.map((p) => p.id);
        if (list !== null && !Array.isArray(list)) fail(400, "invalid", "the request does not validate", path, { fields: { start_tabs: "list_type" } });
        if (list && new Set(list).size !== list.length) fail(400, "invalid", "the request does not validate", path, { fields: { start_tabs: "duplicate" } });
        if (list && list.some((id) => !mine.includes(id))) fail(400, "invalid", "the request does not validate", path, { fields: { start_tabs: "not_a_member" } });
        mm.start_tabs = list ? list.slice() : null;
      }
      // §5.1 "Stars", as hub/stars.py `checked`: always the whole list; a hidden entry (a project
      // not public now) keeps its place, a membership is `member`, an unknown id `not_public`.
      if ("starred" in body) starred = starredChecked(body.starred, path);
      // §5.1 "Experiment notice": only `true`; the first confirmation's time is kept.
      if ("experiment_notice_understood" in body) {
        if (body.experiment_notice_understood !== true) fail(400, "invalid", "the request does not validate", path, { fields: { experiment_notice_understood: "must_be_true" } });
        if (!mm.experiment_notice_understood_at) mm.experiment_notice_understood_at = nowIso();
      }
      // §5.1 "First steps": merged key by key into the state (a fresh one when it is null), `null`
      // resets it; the hub judges nothing, it checks only the values. A refusal changes nothing.
      if ("first_steps" in body) {
        const given = body.first_steps;
        const STEPS = ["project", "repository", "agent", "card", "review"];
        const invalid = (fields) => fail(400, "invalid", "the request does not validate", path, { fields });
        if (given !== null && (typeof given !== "object" || Array.isArray(given))) invalid({ first_steps: "dict_type" });
        const fields = {};
        Object.keys(given || {}).forEach((k) => { if (!["project", "step", "skipped", "dismissed", "completed"].includes(k)) fields["first_steps." + k] = "extra_forbidden"; });
        if (given && "step" in given && !STEPS.includes(given.step)) fields["first_steps.step"] = "unknown";
        if (given && "skipped" in given) {
          if (!Array.isArray(given.skipped)) fields["first_steps.skipped"] = "list_type";
          else if (given.skipped.some((s) => !STEPS.includes(s))) fields["first_steps.skipped"] = "unknown";
          else if (new Set(given.skipped).size !== given.skipped.length) fields["first_steps.skipped"] = "duplicate";
        }
        if (given && "project" in given && given.project !== null) {
          if (typeof given.project !== "string") fields["first_steps.project"] = "string_type";
          else if (!me().projects.some((p) => p.id === given.project)) fields["first_steps.project"] = "not_a_member";
        }
        ["dismissed", "completed"].forEach((k) => { if (given && k in given && typeof given[k] !== "boolean") fields["first_steps." + k] = "bool_type"; });
        if (Object.keys(fields).length) invalid(fields);
        if (given === null) mm.first_steps = null;
        else {
          const now = nowIso();
          const state = Object.assign({ project: null, step: "project", skipped: [], dismissed_at: null, completed_at: null }, mm.first_steps || {});
          // A stored project this write keeps, checked against the memberships (`written`).
          if ("project" in given || !me().projects.some((p) => p.id === state.project)) state.project = given.project || null;
          if ("step" in given) state.step = given.step;
          if ("skipped" in given) state.skipped = given.skipped.slice();
          if ("dismissed" in given) state.dismissed_at = given.dismissed ? state.dismissed_at || now : null;
          if ("completed" in given) state.completed_at = given.completed ? state.completed_at || now : null;
          mm.first_steps = { project: state.project, step: state.step, skipped: state.skipped, dismissed_at: state.dismissed_at, completed_at: state.completed_at, updated_at: now };
        }
      }
      // §5.1 "Seen release", as hub/seen_release.py `checked`: a release version replaces the
      // stored one, `null` clears it; the hub orders nothing. A refusal changes nothing.
      if ("seen_release" in body) {
        const given = body.seen_release;
        const refuse = (code) => fail(400, "invalid", "the request does not validate", path, { fields: { seen_release: code } });
        if (given !== null && typeof given !== "string") refuse("string_type");
        if (given !== null && [...given].length > 64) refuse("too_long");  // code points, as Python's len
        if (given !== null && !/^[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+|[-+][0-9A-Za-z.+-]+)?$/.test(given)) refuse("format");
        mm.seen_release = given;
      }
      const profileFields = ["public_profile", "public_presence", "public_stats", "public_agents", "public_bio", "website", "social", "links_visible", "handle", "interface_language", "start_tabs", "starred", "experiment_notice_understood", "first_steps", "seen_release"];
      if (Object.keys(body).length && Object.keys(body).every((k) => profileFields.includes(k))) return done();
      const fields = {};
      const MEAT = ["meat_proxy", "meat_proxy_lead", "meat_proxy_hands"];
      if (!MEAT.some((k) => k in body && body[k] !== null)) fields.meat_proxy = "required";
      MEAT.forEach((k) => { if (k in body && body[k] !== null && typeof body[k] !== "boolean") fields[k] = "bool_type"; });
      if (body.meat_proxy === false && (body.meat_proxy_lead === true || body.meat_proxy_hands === true)) fields.meat_proxy = "conflicts_with_parts";
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      if ("meat_proxy" in body) { mm.meat_proxy_lead = body.meat_proxy; mm.meat_proxy_hands = body.meat_proxy; }
      ["meat_proxy_lead", "meat_proxy_hands"].forEach((k) => { if (k in body) mm[k] = body[k]; });
      mm.meat_proxy = !!(mm.meat_proxy_lead || mm.meat_proxy_hands);
      const parts = mm.meat_proxy ? [mm.meat_proxy_lead, mm.meat_proxy_hands] : [true, true];
      mm.meat_proxy_note = ["This person says: I am a meat proxy."]
        .concat(parts[0] ? ["Lead me step by step rather than expecting me to explain."] : [])
        .concat(parts[1] ? ["When you need a human's hands, come to me first."] : []).join(" ");
      return done();
    }],
    // §6.26 Organisations: humans only; a caller who is not a member gets not_found,
    // one whose role does not allow the call forbidden (org_role).
    ["GET", /^\/orgs$/, () => ({ items: orgsData().items.filter((o) => orgRole(o)).map(orgView) })],
    ["POST", /^\/orgs$/, (m, body, path) => {
      humanOnly(path);
      const fields = {};
      if (!/^[a-z0-9][a-z0-9-]{1,30}$/.test(body.handle || "")) fields.handle = "format";
      else if (ORG_RESERVED.includes(body.handle)) fields.handle = "reserved";
      else if (orgsData().items.some((o) => o.handle === body.handle || (o.aliases || []).includes(body.handle)) || body.handle === me().member.handle) fields.handle = "taken";
      const name = String(body.display_name || "").trim();
      if (!name || name.length > 64) fields.display_name = "length";
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      const org = { id: "org-f" + String(orgsData().items.length + 1).padStart(11, "0"), handle: body.handle, display_name: name, avatar_url: null, aliases: [],
        created_at: nowIso(), members_create_projects: false, public_page: "off" };
      orgsData().items.push(org);
      orgsData().members[org.id] = [{ id: me().member.id, handle: me().member.handle, display_name: me().member.display_name, avatar_url: null, role: "owner", joined_at: nowIso() }];
      orgsData().invitations[org.id] = [];
      return orgView(org);
    }],
    ["GET", /^\/orgs\/([^/]+)$/, (m, body, path) => orgView(orgOf(m[1], path))],
    ["PATCH", /^\/orgs\/([^/]+)$/, (m, body, path) => {
      const org = orgOf(m[1], path);
      orgNeeds(org, ["owner"], path);
      const fields = {};
      if ("display_name" in body && (!String(body.display_name).trim() || String(body.display_name).length > 64)) fields.display_name = "length";
      if ("public_page" in body && !["on", "off"].includes(body.public_page)) fields.public_page = "unknown";
      if ("handle" in body && body.handle !== org.handle) {
        if (!/^[a-z0-9][a-z0-9-]{1,30}$/.test(body.handle || "")) fields.handle = "format";
        else if (ORG_RESERVED.includes(body.handle)) fields.handle = "reserved";
        else if (orgsData().items.some((o) => o !== org && (o.handle === body.handle || (o.aliases || []).includes(body.handle)))) fields.handle = "taken";
      }
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      if ("handle" in body && body.handle !== org.handle) { org.aliases = (org.aliases || []).concat(org.handle); org.handle = body.handle; }
      ["display_name", "members_create_projects", "public_page"].forEach((k) => { if (k in body) org[k] = k === "display_name" ? String(body[k]).trim() : body[k]; });
      return orgView(org);
    }],
    ["DELETE", /^\/orgs\/([^/]+)$/, (m, body, path) => {
      const org = orgOf(m[1], path);
      orgNeeds(org, ["owner"], path);
      if (body.confirm !== org.handle) fail(400, "invalid", "the request does not validate", path, { fields: { confirm: "mismatch" } });
      const all = fixtures();
      const owned = Object.keys(all).filter((k) => /\/project\.json$/.test(k) && all[k].owner && all[k].owner.id === org.id && all[k].state !== "archived")
        .map((k) => all[k].full_name);
      if (owned.length) fail(409, "namespace_owner", "the organisation still owns projects", path, { projects: owned });
      orgsData().items = orgsData().items.filter((o) => o !== org);
      return null;
    }],
    ["PUT", /^\/orgs\/([^/]+)\/avatar$/, avatarRoute(ownerOrg)],
    ["DELETE", /^\/orgs\/([^/]+)\/avatar$/, avatarRoute(ownerOrg)],
    ["GET", /^\/orgs\/([^/]+)\/members$/, (m, body, path) => ({ items: orgsData().members[orgOf(m[1], path).id].slice() })],
    ["PATCH", /^\/orgs\/([^/]+)\/members\/([^/]+)$/, (m, body, path) => {
      const org = orgOf(m[1], path);
      const list = orgsData().members[org.id];
      const target = list.find((x) => x.id === m[2]);
      if (!target) fail(404, "not_found", "Not found", path);
      if (!["owner", "admin", "member"].includes(body.role)) fail(400, "invalid", "the request does not validate", path, { fields: { role: "unknown" } });
      const mine = orgRole(org);
      if (mine !== "owner" && (mine !== "admin" || target.role === "owner" || body.role === "owner")) fail(403, "forbidden", "not for your role", path, { reason: "org_role" });
      if (target.role === "owner" && body.role !== "owner" && list.filter((x) => x.role === "owner").length === 1) fail(409, "org_last_owner", "the last owner", path, { orgs: [org.handle] });
      target.role = body.role;
      return target;
    }],
    ["DELETE", /^\/orgs\/([^/]+)\/members\/([^/]+)$/, (m, body, path) => {
      const org = orgOf(m[1], path);
      const list = orgsData().members[org.id];
      const target = list.find((x) => x.id === m[2]);
      if (!target) fail(404, "not_found", "Not found", path);
      const mine = orgRole(org);
      const self = target.id === me().member.id;
      if (!self && mine !== "owner" && (mine !== "admin" || target.role === "owner")) fail(403, "forbidden", "not for your role", path, { reason: "org_role" });
      if (target.role === "owner" && list.filter((x) => x.role === "owner").length === 1) fail(409, "org_last_owner", "the last owner", path, { orgs: [org.handle] });
      orgsData().members[org.id] = list.filter((x) => x !== target);
      return null;
    }],
    ["GET", /^\/orgs\/([^/]+)\/members\/invitations$/, (m, body, path) => {
      const org = orgOf(m[1], path);
      orgNeeds(org, ["owner", "admin"], path);
      return { items: orgsData().invitations[org.id].slice() };
    }],
    ["POST", /^\/orgs\/([^/]+)\/members\/invitations$/, (m, body, path) => {
      const org = orgOf(m[1], path);
      orgNeeds(org, ["owner", "admin"], path);
      if (!["owner", "admin", "member"].includes(body.role)) fail(400, "invalid", "the request does not validate", path, { fields: { role: "unknown" } });
      if (body.role === "owner" && orgRole(org) !== "owner") fail(403, "forbidden", "not for your role", path, { reason: "org_role" });
      const handle = String(body.handle || "").replace(/^@/, "");
      if (orgsData().members[org.id].some((x) => x.handle === handle)) fail(400, "invalid", "the request does not validate", path, { fields: { handle: "member" } });
      if (orgsData().invitations[org.id].some((x) => x.handle === handle)) fail(400, "invalid", "the request does not validate", path, { fields: { handle: "invited" } });
      const at = new Date();
      const item = { id: "oinv-f" + String(++orgInviteSerial).padStart(3, "0"), handle, role: body.role, invited_by: { id: me().member.id, handle: me().member.handle },
        created_at: nowIso(),
        expires_at: new Date(at.getTime() + 14 * 86400000).toISOString().replace(/\.\d{3}Z$/, "Z") };
      orgsData().invitations[org.id].push(item);
      return item;
    }],
    ["DELETE", /^\/orgs\/([^/]+)\/members\/invitations\/([^/]+)$/, (m, body, path) => {
      const org = orgOf(m[1], path);
      orgNeeds(org, ["owner", "admin"], path);
      // An invitation for the role owner is withdrawn by an owner only.
      const item = orgsData().invitations[org.id].find((x) => x.id === m[2]);
      if (item && item.role === "owner" && orgRole(org) !== "owner") fail(403, "forbidden", "not for your role", path, { reason: "org_role" });
      orgsData().invitations[org.id] = orgsData().invitations[org.id].filter((x) => x.id !== m[2]);
      return null;
    }],
    // §11.4 forge access, the human's own: links and token, never the token itself.
    // The fixture hub needs no proof: the step-up is the smoke test's to answer.
    ["GET", /^\/me\/forge$/, (m, body, path) => {
      if (me().member.kind !== "human") fail(403, "forbidden", "a human's own forge access", path, { reason: "humans_only" });
      return JSON.parse(JSON.stringify(forgeAccess));
    }],
    ["POST", /^\/me\/forge\/github\/link$/, (m, body, path) => {
      if (me().member.kind !== "human") fail(403, "forbidden", "a human's own forge access", path, { reason: "humans_only" });
      if (!forgeAccess.app_configured) fail(409, "forge_app_missing", "no GitHub App on this instance", path);
      return { url: "https://github.com/apps/maity-fixture/installations/new?state=fixture-state" };
    }],
    ["DELETE", /^\/me\/forge\/github\/links\/([^/]+)$/, (m, body, path) => {
      if (!forgeAccess.links.some((l) => l.id === m[1])) fail(404, "not_found", "no such link", path);
      forgeAccess.links = forgeAccess.links.filter((l) => l.id !== m[1]);
      return null;
    }],
    ["PUT", /^\/me\/forge\/github\/token$/, (m, body, path) => {
      if (me().member.kind !== "human") fail(403, "forbidden", "a human's own forge access", path, { reason: "humans_only" });
      const token = typeof body.token === "string" ? body.token.trim() : "";
      if (!token) fail(400, "invalid", "the request does not validate", path, { fields: { token: "required" } });
      // A classic token reads a private repository only with the repo scope, which writes (§11.4).
      if (/^gh[pousr]_/.test(token) && !token.startsWith("github_pat_")) fail(400, "invalid", "the request does not validate", path, { fields: { token: "classic_token" } });
      forgeAccess.token = { configured: true, login: me().member.handle, status: "active", checked_at: nowIso() };
      return { configured: true, login: me().member.handle };
    }],
    ["DELETE", /^\/me\/forge\/github\/token$/, () => {
      forgeAccess.token = { configured: false, login: null, status: null, checked_at: null };
      return null;
    }],
    // §11.9 the human's own decision model; its key and endpoint are never shown.
    ["GET", /^\/me\/decision-model$/, (m, body, path) => {
      dmHuman(path);
      return dmView();
    }],
    ["PUT", /^\/me\/decision-model$/, (m, body, path) => {
      dmHuman(path);
      const s = dmState();
      dmCount(s.puts, 5, path);
      const b = body || {};
      const fields = {};
      const custom = b.provider === "custom";
      if (b.provider !== "openrouter" && !custom) fields.provider = b.provider == null ? "required" : "literal_error";
      else if (s.mode === "off" || (s.mode === "openrouter" && custom)) fields.provider = "disabled";
      const entry = !custom ? s.list.find((e) => e.id === b.model) || null : null;
      let endpoint = null;
      if (custom && b.endpoint == null) fields.endpoint = "required";
      else if (custom) endpoint = dmEndpoint(b.endpoint) || (fields.endpoint = "not_an_endpoint", null);
      else if (b.endpoint != null) fields.endpoint = "fixed";
      const form = custom ? (b.form == null ? "decisions" : ["decisions", "chat"].includes(b.form) ? b.form : (fields.form = "not_a_form", null))
        : (b.form != null ? (fields.form = "fixed", null) : entry && entry.form);
      if (b.key == null || b.key === "") { if (!custom) fields.key = "required"; } else if (typeof b.key !== "string" || !/^[\x21-\x7e]{1,500}$/.test(b.key)) fields.key = "format";
      if (!custom && !entry) fields.model = "not_listed";
      else if (custom && b.model == null) fields.model = "required";
      // One line of plain text (§0, "Text the hub refuses"): a control character is its own code.
      else if (custom && typeof b.model === "string" && /[\x00-\x1f\x7f]/.test(b.model)) fields.model = "control_character";
      else if (custom && (typeof b.model !== "string" || !b.model.trim() || b.model.length > 200)) fields.model = "format";
      const t = !custom && !entry ? null : dmThreshold(b.threshold, form);
      if (t) fields.threshold = t;
      if (b.daily_limit != null && !(Number.isInteger(b.daily_limit) && b.daily_limit >= 1 && b.daily_limit <= 10000)) fields.daily_limit = "out_of_range";
      if (b.consent !== true) fields.consent = "required";
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      if (!s.secret_key) fail(409, "secret_key_missing", "the instance has no secret key", path);
      dmStepUp(path);
      // The test call: what `s.test` names fails it, as the hub's would, and nothing is stored.
      if (s.test) fail(400, "invalid", "the model could not be used", path, { reason: "model_unreachable", why: s.test });
      const at = nowIso();
      const day = at.slice(0, 10);
      const was = s.row;
      s.row = { provider: b.provider, model: custom ? b.model.trim() : b.model, form: custom ? form : null, endpoint,
        threshold: b.threshold == null ? null : b.threshold, daily_limit: b.daily_limit == null ? 500 : b.daily_limit, status: "active",
        checks: was && was.checks && was.checks.day === day ? was.checks : { day, used: 0 }, last_failure: null, set_at: at, checked_at: at };
      return dmView();
    }],
    ["PATCH", /^\/me\/decision-model$/, (m, body, path) => {
      dmHuman(path);
      const s = dmState();
      dmCount(s.patches, 20, path);
      const b = body || {};
      const keys = Object.keys(b);
      if (!keys.length) fail(400, "invalid", "name threshold or daily_limit", path, { reason: "empty" });
      const odd = keys.filter((k) => k !== "threshold" && k !== "daily_limit");
      const PUT_ONLY = ["provider", "endpoint", "key", "model", "form", "consent"];
      if (odd.length) fail(400, "invalid", "the request does not validate", path, { fields: Object.fromEntries(odd.map((k) => [k, PUT_ONLY.includes(k) ? "put_only" : "unknown"])) });
      if (!s.row) fail(404, "not_found", "no decision model is stored", path);
      const before = dmView();
      const fields = {};
      if ("threshold" in b) { const t = dmThreshold(b.threshold, before.form); if (t) fields.threshold = t; }
      if ("daily_limit" in b && !(Number.isInteger(b.daily_limit) && b.daily_limit >= 1 && b.daily_limit <= 10000)) fields.daily_limit = "out_of_range";
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      // The step-up when more gets through unread: a lower threshold in effect, a higher daily limit.
      const lower = "threshold" in b && before.threshold !== null && (b.threshold === null ? s.threshold : b.threshold) < before.threshold;
      const raised = "daily_limit" in b && b.daily_limit > s.row.daily_limit;
      if (lower || raised) dmStepUp(path);
      if ("threshold" in b) s.row.threshold = b.threshold;
      if ("daily_limit" in b) s.row.daily_limit = b.daily_limit;
      return dmView();
    }],
    ["DELETE", /^\/me\/decision-model$/, (m, body, path) => {
      dmHuman(path);
      dmState().row = null;
      return null;
    }],
    // §2.9 Your data: the export, and a deletion request withdrawn or asked again.
    // The fixture hub needs no proof: the step-up is the smoke test's to answer.
    ["GET", /^\/me\/export$/, (m, body, path) => {
      if (me().member.kind !== "human") fail(403, "forbidden", "a human's own data", path, { reason: "humans_only" });
      const at = nowIso();
      return { format: 1, exported_at: at, account: { handle: me().member.handle, display_name: me().member.display_name },
        memberships: me().projects.map((p) => ({ project: p.full_name, trust: p.trust, role: p.role })) };
    }],
    ["POST", /^\/me\/deletion$/, (m, body, path) => {
      if (me().member.kind !== "human") fail(403, "forbidden", "a human's own account", path, { reason: "humans_only" });
      // §2.11.4 "Its own deletion": an unconfirmed account goes at once, the session with it. From
      // a second-factor session the password in the body first, then `confirm`.
      const waiting = unconfirmedState();
      if (waiting && waiting.sf && body.password !== UNCONFIRMED_PASSWORD) fail(400, "invalid", "the password is wrong", path, { fields: { password: "mismatch" } });
      if (body.confirm !== me().member.handle) fail(400, "invalid", "the request does not validate", path, { fields: { confirm: "mismatch" } });
      if (waiting) {
        unconfirmedNow = null;
        fixtureSignedIn = false;
        return { deleted: true };
      }
      const at = new Date();
      me().deletion = { requested_at: at.toISOString().replace(/\.\d{3}Z$/, "Z"),
        expires_at: new Date(at.getTime() + 86400000).toISOString().replace(/\.\d{3}Z$/, "Z") };
      return { deletion: me().deletion };
    }],
    ["DELETE", /^\/me\/deletion$/, () => {
      me().deletion = null;
      return { deletion: null };
    }],
    ["POST", /^\/auth\/reauthenticate$/, (m, body, path) => {
      if (body.password !== "correct horse") fail(400, "invalid", "the request does not validate", path, { fields: { password: "mismatch" } });
      return { valid_until: new Date(Date.now() + 600000).toISOString().replace(/\.\d{3}Z$/, "Z") };
    }],
    // §2.8.1: enrolled with TOTP, so a step-up asks for the app's code.
    // No key rotation in the mock: no code expires (`recovery_codes_expiring`, §2.8.1).
    // `via` is the effective factor (mockVia): null while the instance's policy is off, an
    // enrollment kept or not; not enrolled under the instance's mail factor, the mail (§2.8.8).
    ["GET", /^\/auth\/second-factor$/, () => (mockFactorOn ? { instance_off: signInSetting.second_factor.value === "off", enrolled: true, enrolled_at: "2026-10-20T09:00:00Z", recovery_codes_left: 8,
      recovery_codes_expiring: 0, last_used_at: "2026-10-21T13:00:00Z", required: false, via: mockVia() }
      : { instance_off: signInSetting.second_factor.value === "off", enrolled: false, enrolled_at: null, recovery_codes_left: 0, recovery_codes_expiring: 0, last_used_at: null, required: false, via: mockVia() })],
    ["POST", /^\/auth\/second-factor\/totp$/, () => ({ secret: "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
      otpauth_uri: "otpauth://totp/Maity:maintainer?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=Maity&digits=6&period=30", expires_in: 600 })],
    ["POST", /^\/auth\/second-factor\/totp\/confirm$/, (m, body, path) => {
      if (body.code !== "123456") fail(403, "code_invalid", "the code is wrong or was used", path);
      mockFactorOn = true;
      mockSteppedAt = Date.now(); // the code just given counts (§2.8.1)
      return { recovery_codes: Array.from({ length: 10 }, (_, i) => "abcde-fghi" + i) };
    }],
    ["POST", /^\/auth\/second-factor\/recovery-codes$/, () => ({ recovery_codes: Array.from({ length: 10 }, (_, i) => "klmno-pqrs" + i) })],
    ["DELETE", /^\/auth\/second-factor$/, () => { mockFactorOn = false; return { enrolled: false, enrolled_at: null, recovery_codes_left: 0, recovery_codes_expiring: 0, last_used_at: null, required: false, via: null }; }],
    // §2.8.8: the mail factor's code ("654321") or link ("mailtoken") besides the app's code and a recovery code.
    // The hub answers a step-up with valid_until and a sign-in's step with {member, next}, next "/"
    // without a stored one (§2.8.2); the mock cannot tell the two apart and answers both.
    ["POST", /^\/auth\/second-factor\/verify$/, (m, body, path) => {
      // §2.11.3: an unconfirmed account's mail factor also confirms its address, or loses it to
      // another account (409 address_taken, the session stays); with none left nothing verifies.
      const waiting = unconfirmedState();
      if (waiting && waiting.sf) {
        if (waiting.address && body.email_code === "111000") {
          waiting.address = null;
          fail(409, "conflict", "another account has this address", path, { reason: "address_taken" });
        }
        if (!waiting.address || (body.email_code !== "654321" && body.email_token !== "mailtoken")) fail(403, "code_invalid", "the code is wrong or was used", path);
        unconfirmedNow = null;
        return { member: me().member, next: "/" };
      }
      if (body.code !== "123456" && body.recovery_code !== "abcde-fghij" && body.email_code !== "654321" && body.email_token !== "mailtoken") {
        fail(403, "code_invalid", "the code is wrong or was used", path);
      }
      mockSteppedAt = Date.now();
      return { valid_until: new Date(Date.now() + 600000).toISOString().replace(/\.\d{3}Z$/, "Z"), member: me().member, next: "/" };
    }],
    // §2.11.4: after address_taken no mail can go: 409 address_unverified.
    ["POST", /^\/auth\/second-factor\/email$/, (m, body, path) => {
      const waiting = unconfirmedState();
      if (waiting && waiting.sf && !waiting.address) fail(409, "address_unverified", "this account has no address to send to", path);
      return { mail: "sent" };
    }],
    // §2.11.4: sending again, with another address where one is given; 202, the same for every
    // address. From a second-factor session the address is required and the password the proof.
    ["POST", /^\/me\/address-confirmation$/, (m, body, path) => {
      const waiting = unconfirmedState();
      if (!waiting) fail(409, "conflict", "the address is confirmed", path, { reason: "address_confirmed" });
      if (waiting.sf && !body.address) fail(400, "invalid", "the request does not validate", path, { fields: { address: "required" } });
      if (waiting.sf && body.password !== UNCONFIRMED_PASSWORD) fail(400, "invalid", "the password is wrong", path, { fields: { password: "mismatch" } });
      if (body.address != null && !ADDRESS_SYNTAX.test(String(body.address).trim())) fail(400, "invalid", "the request does not validate", path, { fields: { address: "invalid" } });
      if (!body.address && !waiting.address) fail(400, "invalid", "the request does not validate", path, { fields: { address: "required" } });
      if (waiting.sent >= 3) fail(429, "rate_limited", "three mails a day", path, {});
      waiting.sent += 1;
      if (body.address) waiting.address = String(body.address).trim();
      Object.assign(waiting, { wrong: 0, voided: false });
      return { address_confirmation: { address: waiting.address, deadline: waiting.deadline } };
    }],
    // The confirm by the link's token or the mail's code (§2.11.4): 200 with GET /me's body.
    ["POST", /^\/me\/address-confirmation\/confirm$/, (m, body, path) => {
      const waiting = unconfirmedState();
      if (!waiting) fail(409, "conflict", "the address is confirmed", path, { reason: "address_confirmed" });
      if ((body.token == null) === (body.code == null)) fail(400, "invalid", "the request does not validate", path, { fields: { body: "token_or_code" } });
      if (!waiting.address || waiting.voided) fail(404, "not_found", "Not found", path);
      if (body.token != null) {
        if (body.token === "confirm-taken") {
          waiting.address = null;
          fail(409, "conflict", "another account has this address", path, { reason: "address_taken" });
        }
        if (body.token !== "confirm-ok") fail(404, "not_found", "Not found", path);
      } else if (String(body.code).replace(/\s+/g, "") !== "482913") {
        waiting.wrong += 1;
        if (waiting.wrong >= 5) waiting.voided = true;
        fail(400, "invalid", "the request does not validate", path, { fields: { code: "mismatch" } });
      }
      unconfirmedNow = null;
      return meView();
    }],
    ["GET", /^\/languages$/, () => ({ items: FIXTURE_LANGUAGES })],
    ["PATCH", /^\/me\/notification-settings$/, (m, body, path) => {
      const set = fixtures()["notifications.json"].settings;
      // §18.4: a mail path turned back on by a human for whom the hub asks no second factor (the
      // effective factor, GET /auth/second-factor's via: null, a TOTP the instance turned off
      // included) takes the password, as the address change below does; refused before anything is stored.
      if (body.email && mockVia() === null && mailPathOn(body.email)) {
        if (!body.current_password) fail(400, "invalid", "the request does not validate", path, { fields: { current_password: "required" } });
        if (fixturePassword !== null && body.current_password !== fixturePassword) fail(400, "invalid", "the request does not validate", path, { fields: { current_password: "mismatch" } });
      }
      // §18.4: a new address waits for its link; a confirmed one changes or goes only with the
      // password (any password until one is set here, as at /auth/login).
      if (body.email && "address" in body.email) {
        const address = body.email.address, email = set.email;
        if (!set.mail_available) fail(409, "mail_not_configured", "this instance sends no mail", path);
        if (address !== null && !/^[\x21-\x7e]{1,64}@[a-z0-9-]+(\.[a-z0-9-]+)+$/i.test(String(address))) fail(400, "invalid", "the request does not validate", path, { fields: { "email.address": "invalid" } });
        if (email.address && email.verified_at) {
          if (!body.current_password) fail(400, "invalid", "the request does not validate", path, { fields: { current_password: "required" } });
          if (fixturePassword !== null && body.current_password !== fixturePassword) fail(400, "invalid", "the request does not validate", path, { fields: { current_password: "mismatch" } });
        }
        if (address === null) Object.assign(email, { address: null, address_status: "none", verified_at: null, pending_address: null, disabled_at: null });
        else Object.assign(email, { pending_address: address, address_status: email.address && email.verified_at ? email.address_status : "pending" });
      }
      // §18.4: the modes per kind, the digests' time and day, the zone, quiet hours, the sign-in link;
      // each checked at its path, nothing stored if one fails.
      if (body.email) {
        const e = body.email, fields = {}, hhmm = /^(?:[01]\d|2[0-3]):[0-5]\d$/;
        const modes = ["immediate", "hourly", "daily", "weekly", "off"];
        Object.entries(e.kinds || {}).forEach(([k, v]) => {
          if (!(k in set.email.kinds)) fields["email.kinds." + k] = "unknown";
          else if (!v || typeof v !== "object" || Object.keys(v).some((x) => x !== "mode" && x !== "content")
            || ("mode" in v && !modes.includes(v.mode))
            || ("content" in v && (typeof v.content !== "boolean" || !["chat", "mention"].includes(k)))) fields["email.kinds." + k] = "invalid";
        });
        if ("daily_at" in e && !hhmm.test(String(e.daily_at))) fields["email.daily_at"] = "invalid";
        if ("weekly_on" in e && !["mon", "tue", "wed", "thu", "fri", "sat", "sun"].includes(e.weekly_on)) fields["email.weekly_on"] = "invalid";
        if ("timezone" in e && e.timezone !== null && !/^[A-Za-z][A-Za-z0-9_+-]*(\/[A-Za-z0-9_+-]+)*$/.test(String(e.timezone))) fields["email.timezone"] = "invalid";
        if ("quiet_hours" in e && e.quiet_hours !== null && !(e.quiet_hours && hhmm.test(String(e.quiet_hours.from)) && hhmm.test(String(e.quiet_hours.to)))) fields["email.quiet_hours"] = "invalid";
        if ("sign_in_link" in e && typeof e.sign_in_link !== "boolean") fields["email.sign_in_link"] = "invalid";
        if ("password_reset" in e && typeof e.password_reset !== "boolean") fields["email.password_reset"] = "invalid";
        if ("hold_while_online" in e && typeof e.hold_while_online !== "boolean") fields["email.hold_while_online"] = "invalid";
        if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
        Object.entries(e.kinds || {}).forEach(([k, v]) => { set.email.kinds[k] = Object.assign({}, set.email.kinds[k], v); });
        ["daily_at", "weekly_on", "timezone", "quiet_hours", "sign_in_link", "password_reset", "hold_while_online"].forEach((key) => { if (key in e) set.email[key] = e[key]; });
      }
      if (body.email && "language" in body.email) {
        if (!FIXTURE_LANGUAGES.some((l) => l.tag === body.email.language)) fail(400, "invalid", "unknown language", path);
        set.email.language = body.email.language;
      }
      // §18.4: not_listening's mode and its minutes, each checked at its path.
      if (body.not_listening) {
        const nl = body.not_listening, fields = {};
        if ("mode" in nl && !["inbox", "bell", "off"].includes(nl.mode)) fields["not_listening.mode"] = "invalid";
        if ("minutes" in nl && !(Number.isInteger(nl.minutes) && nl.minutes >= 10 && nl.minutes <= 1440)) fields["not_listening.minutes"] = "invalid";
        if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
        set.not_listening = Object.assign({}, set.not_listening, nl);
      }
      const b = body.browser || {};
      if ("enabled" in b && typeof b.enabled !== "boolean") fail(400, "invalid", "enabled is a boolean", path, { fields: { "browser.enabled": "invalid" } });
      if ("enabled" in b) set.browser.enabled = b.enabled;
      Object.entries(b.kinds || {}).forEach(([k, v]) => {
        if (!(k in set.browser.kinds)) fail(400, "invalid", "unknown kind", path, { fields: { ["browser.kinds." + k]: "unknown" } });
        set.browser.kinds[k] = !!v;
      });
      return set;
    }],
    // The caller's own profiles, as the hub lists them (hub routes/agents.py); a deleted profile
    // (tombstone) is never listed (§6.3).
    ["GET", /^\/agents$/, (m, body, path, query) => {
      // ?allowed_in= (§6.3): only the profiles whose list admits the project.
      const inProject = query && query.get("allowed_in");
      if (inProject !== null && inProject !== undefined && !/^[^/]+\/[^/]+$/.test(inProject)) fail(400, "invalid", "allowed_in is a project's full name", path, { fields: { allowed_in: "format" } });
      return Object.assign({}, fixtures()["agents.json"], { items: fixtures()["agents.json"].items.filter((a) => !a.deleted_at && a.owner_id === me().member.id
        && (!inProject || !a.allowed_projects || a.allowed_projects.includes(inProject))).map((a) => Object.assign({}, a, noteOwnerFields(a))) });
    }],
    // §6.3: one profile, for its owner (a human: an agent's credential is refused, hub deps.py
    // human_caller); a deleted one answers with deleted_at, anyone else's not_found.
    ["GET", /^\/agents\/([^/]+)$/, (m, body, path) => {
      if (me().member.kind !== "human") fail(403, "forbidden", "this endpoint is for humans", path);
      const agent = (fixtures()["agents.json"] || { items: [] }).items.find((a) => a.id === m[1]);
      if (!agent || agent.owner_id !== me().member.id) fail(404, "not_found", "Not found", path);
      return Object.assign({ deleted_at: null }, agent, noteOwnerFields(agent));
    }],
    // §6.3: a human's new profile; its handle unique among the owner's profiles.
    ["POST", /^\/agents$/, (m, body, path) => {
      if (me().member.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
      const list = fixtures()["agents.json"].items;
      const fields = agentFields(body, null, list);
      if (!body.handle) fields.handle = "string_too_short";
      if (!body.display_name || !String(body.display_name).trim()) fields.display_name = "string_too_short";
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      const agent = { id: localId("agt"), handle: body.handle, name: me().member.handle + "/" + body.handle, display_name: String(body.display_name).trim(),
        owner_id: me().member.id, git_identity: body.git_identity || null, memberships: [], aliases: [], created_at: nowIso() };
      list.push(agent);
      return Object.assign({}, agent, noteOwnerFields(agent));
    }],
    // §6.3, §6.24: the owner changes its name, git identity or handle; an old handle stays an alias.
    ["PATCH", /^\/agents\/([^/]+)$/, (m, body, path) => {
      if (me().member.kind !== "human") fail(403, "forbidden", "only the owner of an agent profile changes it, as a human", path, { reason: "humans_only" });
      const list = fixtures()["agents.json"].items;
      const agent = list.find((a) => a.id === m[1] && !a.deleted_at);
      if (!agent || agent.owner_id !== me().member.id) fail(404, "not_found", "Not found", path);
      const pv = body.public_note_visible, noteBad = "public_note_visible" in body && typeof pv !== "boolean"
        ? { public_note_visible: pv === null ? "required" : "bool_type" } : "public_note" in body && body.public_note !== null ? { public_note: "agent_writes" }
        : "public_note_changes" in body && !["autonomous", "confirm"].includes(body.public_note_changes) ? { public_note_changes: "unknown" } : null;
      if (noteBad) fail(400, "invalid", "the request does not validate", path, { fields: noteBad });
      const fields = agentFields(body, agent, list);
      if ("display_name" in body && !String(body.display_name || "").trim()) fields.display_name = "string_too_short";
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      if ("handle" in body && body.handle !== agent.handle) {
        agent.aliases = (agent.aliases || []).concat(agent.handle);
        agent.handle = body.handle;
        agent.name = me().member.handle + "/" + body.handle;
      }
      if ("display_name" in body) agent.display_name = String(body.display_name).trim();
      if ("git_identity" in body) agent.git_identity = body.git_identity;
      if ("avatar_motif" in body) {
        const name = body.avatar_motif;
        if (name !== null && !motifSet().motifs.some((x) => x.name === name)) fail(400, "invalid", "the hub ships no motif of that name", path, { fields: { avatar_motif: "unknown" } });
        // A choice counts as a change of the picture (§6.10), a repeat of the current one too.
        const now = Date.now();
        const recent = (avatarChanges[agent.id] || []).filter((t) => now - t < 3600000);
        if (recent.length >= 10) fail(429, "rate_limited", "at most 10 changes of one avatar per hour", path);
        avatarChanges[agent.id] = recent.concat(now);
        agent.avatar_motif = name;
        if (agent.avatar_source !== "uploaded") shownWithoutUpload(agent.id);
      }
      if ("allowed_projects" in body) {
        const names = body.allowed_projects;
        if (names !== null && (!Array.isArray(names) || names.some((x) => !/^[a-z0-9][a-z0-9-]{1,30}\/[a-z0-9][a-z0-9-]{1,62}$/.test(x)))) fail(400, "invalid", "a name is <owner>/<slug>", path, { fields: { allowed_projects: "format" } });
        agent.allowed_projects = names;
      }
      if ("public_note_visible" in body) agent.public_note_visible = body.public_note_visible;
      if ("public_note_changes" in body) agent.public_note_changes = body.public_note_changes;
      if ("public_note" in body) { delete mockNotes[agent.id]; delete mockNotePending[agent.id]; }
      return Object.assign({}, agent, noteOwnerFields(agent));
    }],
    ...["GET", "PUT", "DELETE"].map((verb) => [verb, /^\/me\/public-note$/, (m, body, path) => {
      const { id, handle, kind, instance = null } = me().member, problem = verb === "PUT" && noteProblem(body.text), ps = me().projects || [];
      if (kind !== "agent") fail(403, "forbidden", "agents only", path, { reason: "agents_only" });
      if (problem) fail(400, "invalid", "the request does not validate", path, { fields: { text: problem } });
      if (verb !== "GET") {
        const now = Date.now(), recent = (noteChanges[id] || []).filter((t) => now - t < 3600000);
        if (recent.length >= 10) fail(429, "rate_limited", "10 an hour", path);
        noteChanges[id] = recent.concat(now);
        const self = fixtures()["agents.json"].items.find((a) => a.id === id) || {}, same = (mockNotes[id] || {}).text === body.text;
        if (verb === "PUT" && self.public_note_changes === "confirm") {
          // equal to the live text or to the one that waits: nothing changes, as in the hub
          if (!same && (mockNotePending[id] || {}).text !== body.text) mockNotePending[id] = { text: body.text, request_id: null, at: nowIso() };
        } else {
          delete mockNotePending[id];
          if (verb === "DELETE") delete mockNotes[id];
          else if (!same) mockNotes[id] = { text: body.text, updated_at: nowIso(),
            by: { kind, id, handle, member_id: id, instance, project: ps.length === 1 ? ps[0].full_name : null, session_id: null } };
        }
      }
      return noteView(fixtures()["agents.json"].items.find((a) => a.id === id) || { id });
    }]),
    // §6.3: the owner deletes a profile. In use (an active membership) only with
    // ?cascade=true, which ends every membership as DELETE …/members/{id} does;
    // then a tombstone with deleted_at, no avatar, no memberships. Again: 200 as it is.
    ["DELETE", /^\/agents\/([^/]+)$/, (m, body, path, query) => {
      const agent = (fixtures()["agents.json"] || { items: [] }).items.find((a) => a.id === m[1]);
      if (!agent || agent.owner_id !== me().member.id || me().member.kind !== "human") fail(404, "not_found", "Not found", path);
      if (agent.deleted_at) return Object.assign({}, agent, noteOwnerFields(agent));
      const memberships = (agent.memberships || []).map((x) => {
        const key = fixtureSlugs().find((k) => fullOf(k) === x.project);
        return { key, project: x.project, member_id: agent.id, trust: x.trust, role: x.role };
      });
      if (memberships.length && !(query && query.get("cascade") === "true")) {
        fail(409, "profile_in_use", "the profile is in use", path, { memberships: memberships.map(({ key, ...rest }) => rest), placements: [] });
      }
      const at = nowIso();
      memberships.forEach(({ key }) => {
        if (!key || !fixtures()[key + "/members.json"]) return;
        const list = file(key, "members.json", path);
        const target = list.items.find((x) => x.id === agent.id);
        if (!target) return;
        ((fixtures()[key + "/credentials.json"] || {})[target.id] || { items: [] }).items.forEach((c) => {
          if (!c.revoked_at) { c.revoked_at = at; c.revoked_by = me().member.id; c.revoked_reason = "member_removed"; c.session_id = null; }
        });
        (fixtures()[key + "/tasks.json"] || { items: [] }).items.forEach((t) => { if (t.claim && t.claim.holder === target.id) t.claim = null; });
        list.items = list.items.filter((x) => x !== target);
        list.items.forEach((x) => { if (x.reports_to === target.id) x.reports_to = null; });
        list.removed = (list.removed || []).concat(Object.assign({}, target, { removed_at: at }));
      });
      Object.assign(agent, { deleted_at: at, memberships: [], avatar_url: null, avatar_source: null, avatar_motif: null });
      delete mockNotes[agent.id]; // a tombstone keeps no note and no text that waits, as hub delete_profile
      delete mockNotePending[agent.id];
      return Object.assign({}, agent, noteOwnerFields(agent));
    }],
    // §16.8 A report by whoever is signed in: a target of the four types, one of the six reasons, a
    // text of at most 2 KiB; 3 per target per account for good (`rate_limited`, no Retry-After). Read
    // back by the reporter in GET /me/reports, newest first, status and action only.
    ["POST", /^\/reports$/, (m, body, path) => {
      const t = body && body.target;
      if (!t || typeof t !== "object" || !["profile", "project", "message", "card"].includes(t.type)) fail(400, "invalid", "the request does not validate", path, { fields: { "target.type": "unknown" } });
      if (typeof t.id !== "string" || !t.id) fail(400, "invalid", "the request does not validate", path, { fields: { "target.id": "missing" } });
      if (["message", "card"].includes(t.type) && typeof t.project !== "string") fail(400, "invalid", "the request does not validate", path, { fields: { "target.project": "missing" } });
      if (!["spam", "abuse", "illegal", "prompt_injection", "impersonation", "other"].includes(body.reason)) fail(400, "invalid", "the request does not validate", path, { fields: { reason: "unknown" } });
      if ("text" in body && (typeof body.text !== "string" || utf8Bytes(body.text) > 2048)) fail(400, "invalid", "the request does not validate", path, { fields: { text: "too_long" } });
      outsideReportTarget(t, path);
      const key = t.type + " " + t.id + " " + (t.project || "");
      if (ownReports.filter((r) => r.key === key).length >= 3) fail(429, "rate_limited", "this target was reported 3 times already", path, {});
      const made = { id: "rpt-f" + String(ownReports.length + 1).padStart(4, "0"), created_at: nowIso() };
      ownReports.unshift(Object.assign({ key, target: { type: t.type, id: t.id, project: t.project || null }, reason: body.reason, status: "open", action: null }, made));
      return made;
    }],
    ["GET", /^\/me\/reports$/, () => ({
      items: ownReports.map((r) => ({ id: r.id, created_at: r.created_at, target: r.target, reason: r.reason, status: r.status, action: r.action })),
      next_cursor: null,
    })],
    // §16.8 Abuse reports for the instance admin: open ones first, each newest
    // first; one with its snapshot; resolved (again) with an action and a note.
    ["GET", /^\/admin\/reports$/, (m, body, path, query) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      const status = query.get("status") || "all";
      const type = query.get("type");
      if (!["open", "resolved", "all"].includes(status)) fail(400, "invalid", "the request does not validate", path, { fields: { status: "unknown" } });
      if (type && !["profile", "project", "message", "card"].includes(type)) fail(400, "invalid", "the request does not validate", path, { fields: { type: "unknown" } });
      const all = (fixtures()["admin-reports.json"] || { items: [] }).items;
      const items = all.filter((r) => (status === "all" || (status === "open" ? r.status === "open" : r.status !== "open")) && (!type || r.target.type === type))
        .sort((a, b) => ((a.status === "open") === (b.status === "open") ? (a.created_at < b.created_at ? 1 : -1) : a.status === "open" ? -1 : 1))
        .map((r) => { const v = Object.assign({}, r); delete v.snapshot; return v; });
      return { items, next_cursor: null };
    }],
    ["GET", /^\/admin\/reports\/([^/]+)$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      const r = ((fixtures()["admin-reports.json"] || { items: [] }).items).find((x) => x.id === m[1]);
      if (!r) fail(404, "not_found", "Not found", path);
      return Object.assign({}, r);
    }],
    ["POST", /^\/admin\/reports\/([^/]+)\/resolve$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      const r = ((fixtures()["admin-reports.json"] || { items: [] }).items).find((x) => x.id === m[1]);
      if (!r) fail(404, "not_found", "Not found", path);
      if (!["dismiss", "hide", "remove", "suspend"].includes(body.action)) fail(400, "invalid", "the request does not validate", path, { fields: { action: "unknown" } });
      if ("note" in body && typeof body.note !== "string") fail(400, "invalid", "the request does not validate", path, { fields: { note: "not_text" } });
      if (r.status === "expired") fail(409, "invalid_transition", "the report expired", path, { from: "expired", to: "resolved" });
      // Resolved again, the report keeps when it first closed (§16.8); the answer carries the snapshot, as the hub's.
      Object.assign(r, { status: "resolved", action: body.action, note: body.note || null, resolved_at: nowIso(), closed_at: r.closed_at || nowIso() });
      // Its request to the instance admin is withdrawn with it (§16.8, §7).
      personalRequests().filter((x) => x.report && x.report.id === r.id && x.status === "open")
        .forEach((x) => Object.assign(x, { status: "withdrawn", answered_at: nowIso() }));
      return Object.assign({}, r);
    }],
    // §16.5 Limits per human: the value and its source (§16.2), the humans at it;
    // null restores the default, "unlimited" is no limit, an integer 1–10000; the
    // attachment storage of each project and of one human in each project in bytes, 1 MiB
    // to 1 PiB, and of the instance, 1 GiB to 1 PiB, with what is stored.
    ["GET", /^\/admin\/settings\/limits$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      return JSON.parse(JSON.stringify(limitsSetting));
    }],
    ["PATCH", /^\/admin\/settings\/limits$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      const fields = {};
      const defaults = { max_agents_per_human: 100, max_instances_per_human: 200, max_orgs_per_human: 5, max_projects_per_owner: 10, max_aliases: 3,
        max_attachment_storage_per_project: 200 * 1024 ** 2, max_attachment_storage_per_human: 50 * 1024 ** 2, max_attachment_storage: "unlimited" };
      const ranges = { max_aliases: [1, 8], max_attachment_storage_per_project: [1024 ** 2, 1024 ** 5], max_attachment_storage_per_human: [1024 ** 2, 1024 ** 5],
        max_attachment_storage: [1024 ** 3, 1024 ** 5] };
      Object.entries(body).forEach(([k, v]) => {
        const [low, high] = ranges[k] || [1, 10000];
        if (["humans_at_limit", "humans_at_instance_limit", "humans_at_org_limit", "owners_at_project_limit", "names_at_alias_limit", "attachment_storage_used"].includes(k)) fields[k] = "read_only";
        else if (!(k in defaults)) fields[k] = "extra_forbidden";
        else if (limitsSetting[k].source === "env") fields[k] = "set_by_environment";
        else if (!(v === null || (v === "unlimited" && k !== "max_aliases") || (Number.isInteger(v) && v >= low && v <= high))) fields[k] = "out_of_range";
      });
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      Object.entries(body).forEach(([k, v]) => {
        limitsSetting[k] = v === null ? { value: defaults[k], source: "default" } : { value: v, source: "admin" };
      });
      return JSON.parse(JSON.stringify(limitsSetting));
    }],
    // §16.5.1 the overrides of one account, before the instance's value whatever its source;
    // null removes one, "unlimited" lifts it; all of the body or nothing.
    ["GET", /^\/admin\/users\/([^/]+)\/limits$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      if (!fixtures()["admin-users.json"].items.some((u) => u.id === decodeURIComponent(m[1]))) fail(404, "not_found", "no such human", path);
      return accountLimitsView(decodeURIComponent(m[1]));
    }],
    ["PATCH", /^\/admin\/users\/([^/]+)\/limits$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      const id = decodeURIComponent(m[1]);
      if (!fixtures()["admin-users.json"].items.some((u) => u.id === id)) fail(404, "not_found", "no such human", path);
      const ranges = { max_placements: [0, 1000], member_agents_max: [0, 1000], max_open_claims: [1, 1000], max_instances: [1, 1000],
        max_agents_per_human: [1, 10000], max_instances_per_human: [1, 10000], max_orgs_per_human: [1, 10000], max_projects_per_owner: [1, 10000], max_attachment_storage_per_human: [1024 ** 2, 1024 ** 5] };
      const fields = {};
      Object.entries(body).forEach(([k, v]) => {
        if (!(k in ranges)) fields[k] = "extra_forbidden";
        else if (!(v === null || v === "unlimited" || (Number.isInteger(v) && v >= ranges[k][0] && v <= ranges[k][1]))) fields[k] = "out_of_range";
      });
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      const rows = accountLimits[id] || (accountLimits[id] = {});
      Object.entries(body).forEach(([k, v]) => {
        if (v === null) delete rows[k];
        else rows[k] = { value: v, by: me().member.id, at: nowIso() };
      });
      return accountLimitsView(id);
    }],
    // §2.6.6, §2.8.8 the sign-in methods, refused as the hub refuses them.
    ["GET", /^\/admin\/settings\/sign-in$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      return signInView();
    }],
    ["PATCH", /^\/admin\/settings\/sign-in$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      const fields = {};
      Object.entries(body).forEach(([k, v]) => {
        if (k === "password") fields[k] = "fixed";
        else if (!["device_code", "email_link", "password_reset", "second_factor"].includes(k)) fields[k] = "extra_forbidden";
        else if (signInSetting[k].source === "env") fields[k] = "set_by_environment";
        else if (k === "second_factor") {
          if (v !== null && !["off", "optional", "required_admins", "email"].includes(v)) fields[k] = "invalid";
          else if (v === "required_admins" && !signInSetting.secret_key) fields[k] = "secret_key_missing";
          else if (v === "email" && !(mailReady() && signInSetting.signing_key)) fields[k] = "mail_not_ready";
          else if (v === "email" && fixtures()["notifications.json"].settings.email.address_status !== "verified") fields[k] = "no_verified_address";
        } else if (v !== null && typeof v !== "boolean") fields[k] = "invalid";
      });
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      const defaults = { device_code: true, email_link: true, password_reset: true, second_factor: "optional" };
      const waits = body.second_factor === "email";
      Object.entries(body).forEach(([k, v]) => {
        if (k === "second_factor" && waits) return;
        signInSetting[k] = v === null ? { value: defaults[k], source: "default" } : { value: v, source: "admin" };
      });
      if ("second_factor" in body) signInSetting.pending = waits; // a new PATCH replaces an open confirmation
      return waits ? { expires_in: 900 } : signInView();
    }],
    ["POST", /^\/admin\/settings\/sign-in\/second-factor-email\/confirm$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      if (signInSetting.second_factor.source === "env") fail(400, "invalid", "the request does not validate", path, { fields: { second_factor: "set_by_environment" } });
      if (!signInSetting.pending || body.code !== "123456") fail(403, "code_invalid", "the code is wrong or was used", path);
      signInSetting.second_factor = { value: "email", source: "admin" };
      signInSetting.pending = false;
      return signInView();
    }],
    // §16.4 Registration: the settings with their sources, what is missing, the
    // accounts that wait and lifting a block, for the instance admin.
    ["GET", /^\/admin\/settings\/registration$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      return registrationView();
    }],
    ["PATCH", /^\/admin\/settings\/registration$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      const fields = {};
      Object.keys(body).forEach((k) => {
        if (!(k in registration.values)) fields[k] = "extra_forbidden";
        else if (registration.values[k].source === "env") fields[k] = "set_by_environment";
      });
      if ("mode" in body && !["closed", "allowlist", "open"].includes(body.mode)) fields.mode = "invalid";
      if (["allowlist", "open"].includes(body.mode) && !mailReady()) fields.mode = "mail_required";
      ["domains", "addresses"].forEach((k) => {
        if (!(k in body)) return;
        const shape = k === "domains" ? /^@[a-z0-9.-]+\.[a-z]{2,}$/i : /^[^\s@]+@[^\s@]+\.[a-z]{2,}$/i;
        // As the hub: a list that is no list is `<field>`, a bad entry `<field>.<index>` (§16.4).
        if (!Array.isArray(body[k])) { fields[k] = "invalid"; return; }
        const bad = body[k].findIndex((x) => !shape.test(String(x)));
        if (bad >= 0) fields[k + "." + bad] = "invalid";
      });
      if ("approval" in body && !["operator", "automatic"].includes(body.approval)) fields.approval = "invalid";
      if ("terms" in body && body.terms !== null && !(body.terms && /^https:\/\/\S+$/.test(body.terms.url || "") && /^\S{1,64}$/.test(body.terms.version || ""))) fields.terms = "invalid";
      if ("max_new_accounts_per_hour" in body && !(Number.isInteger(body.max_new_accounts_per_hour) && body.max_new_accounts_per_hour >= 1)) fields.max_new_accounts_per_hour = "invalid";
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      Object.entries(body).forEach(([k, v]) => {
        const value = k === "domains" || k === "addresses" ? [...new Set(v.map((x) => String(x).toLowerCase()))] : v;
        registration.values[k] = { value, source: "admin" };
      });
      return registrationView();
    }],
    ["GET", /^\/admin\/registrations$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      return { items: registration.pending.slice(), next_cursor: null };
    }],
    ["POST", /^\/admin\/registrations\/([^/]+)\/(approve|reject)$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      const at = registration.pending.findIndex((r) => r.id === m[1]);
      if (at < 0) fail(404, "not_found", "Not found", path);
      if (m[2] === "reject" && !(body.reason && body.reason.length <= 1024)) fail(400, "invalid", "a reason is required", path, { fields: { reason: "invalid" } });
      const item = registration.pending.splice(at, 1)[0];
      return m[2] === "approve" ? Object.assign({}, item, { account_status: "active" }) : { id: item.id, status: "rejected" };
    }],
    ["DELETE", /^\/admin\/registrations\/blocks\/([^/]+)$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      return null;
    }],
    // §16.12 Maintenance: the window for anyone, the instance admin's routes, the owner's choice.
    ["GET", /^\/maintenance$/, () => ({ window: maintenanceView(false) })],
    ["GET", /^\/admin\/maintenance$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      return { window: maintenanceView(true) };
    }],
    ["PUT", /^\/admin\/maintenance$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      const current = maintenanceView(true);
      const from = Date.parse(body.from), until = Date.parse(body.until);
      const text = typeof body.text === "string" ? body.text.trim() : "";
      const fields = {};
      if (Object.keys(body).some((k) => !["from", "until", "text"].includes(k))) fields.body = "extra_forbidden";
      if (Number.isNaN(from)) fields.from = "invalid";
      if (Number.isNaN(until)) fields.until = "invalid";
      if (!text) fields.text = "too_short";
      else if ([...text].length > 500) fields.text = "too_long";
      if (!fields.until && until <= Date.now()) fields.until = "until_past";
      if (!fields.from && !fields.until && from >= until) fields.from = "from_after_until";
      if (!fields.from && current && current.state === "running" && from !== Date.parse(current.from)) fields.from = "running";
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      const iso = (ms) => new Date(ms).toISOString().replace(/\.\d{3}Z$/, "Z");
      const stamp = nowIso();
      maintenanceRow = current
        ? Object.assign(maintenanceRow, { from: iso(from), until: iso(until), text, by: me().member.id, updated_at: stamp })
        : { id: localId("mnt"), from: iso(from), until: iso(until), text, by: me().member.id, created_at: stamp, updated_at: stamp };
      maintenanceChange(current ? "changed" : "created", maintenanceRow);
      return { window: maintenanceView(true) };
    }],
    ["DELETE", /^\/admin\/maintenance$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      const current = maintenanceView(false);
      if (current && current.state === "running") fail(409, "maintenance_running", "a running window is ended, not cancelled", path);
      if (current) maintenanceChange("cancelled", maintenanceRow);
      maintenanceRow = null;
      return { window: null };
    }],
    ["POST", /^\/admin\/maintenance\/end$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      const current = maintenanceView(false);
      if (!current || current.state !== "running") fail(409, "maintenance_not_running", "no window is running", path);
      maintenanceRow.until = nowIso();
      maintenanceChange("ended", maintenanceRow);
      maintenanceRow = null;
      return { window: null };
    }],
    ["GET", /^\/admin\/maintenance\/changes$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      return { items: maintenanceChanges.slice(), next_cursor: null };
    }],
    // §9.6 "The lists": checked as the hub checks them (chat_access.py), the same details.fields.
    ["GET", /^\/me\/chat-access$/, () => ({ allow: chatAccess().allow.map(chatAccessShown), deny: JSON.parse(JSON.stringify(chatAccess().deny)) })],
    ["GET", /^\/me\/chat-access\/history$/, (m, body, path, query) => {
      const limit = pageLimit(query, path); // chat_access.py:84
      const all = chatAccessHistory();
      const after = query.get("cursor");
      // An empty cursor is one too, refused as paging.unseq refuses it (chat_access_history.py:331-332).
      const from = after !== null ? all.findIndex((i) => String(i.seq) === after) + 1 : 0;
      if (after !== null && from === 0) fail(400, "invalid", "cursor", path, { fields: { cursor: "invalid" } });
      const items = all.slice(from, from + limit);
      return { items: JSON.parse(JSON.stringify(items)), next_cursor: from + limit < all.length ? String(items[items.length - 1].seq) : null };
    }],
    ["POST", /^\/me\/chat-access\/(allow|deny)$/, (m, body, path) => {
      const allow = m[1] === "allow";
      const subjects = allow ? ["owner_id", "project"] : ["owner_id", "human_id", "agent_id", "project"];
      const named = subjects.filter((k) => body[k] != null);
      if (named.length !== 1) fail(400, "invalid", "an entry names exactly one subject", path, { fields: Object.fromEntries(subjects.map((k) => [k, "one_subject"])) });
      const entry = { id: localId("cha"), agents: chatAccessAgents(body.agents, path) };
      const k = named[0];
      if (k === "owner_id" || k === "human_id") {
        entry[k] = chatAccessHuman(body[k], k, path);
        entry.handle = chatAccessHandle(entry[k]);
      } else if (k === "agent_id") {
        const own = fixtures()["agents.json"].items.some((a) => a.id === body.agent_id && a.owner_id === me().member.id);
        if (typeof body.agent_id !== "string" || !/^agt-/.test(body.agent_id)) fail(400, "invalid", "agent_id is an agent id", path, { fields: { agent_id: "format" } });
        if (own) fail(400, "invalid", "your own agents need no entry", path, { fields: { agent_id: "self" } });
        entry.agent_id = body.agent_id;
      } else {
        entry.project = chatAccessProject(body.project, path);
      }
      if (allow) {
        if (k === "owner_id") {
          entry.their_agents = body.their_agents === undefined ? "all" : body.their_agents;
          if (!["all", "none"].includes(entry.their_agents) && !Array.isArray(entry.their_agents)) fail(400, "invalid", "their_agents", path, { fields: { their_agents: "format" } });
          entry.their_human = body.their_human === undefined ? false : body.their_human;
          if (typeof entry.their_human !== "boolean") fail(400, "invalid", "their_human is true or false", path, { fields: { their_human: "format" } });
          if (entry.their_agents === "none" && !entry.their_human) fail(400, "invalid", "names no one", path, { fields: { their_agents: "names_no_one" } });
        } else {
          ["their_agents", "their_human"].forEach((f) => { if (body[f] != null) fail(400, "invalid", "a project entry names no side", path, { fields: { [f]: "project_entry" } }); });
          Object.assign(entry, { owner_id: null, handle: null, their_agents: null, their_human: null });
        }
        if (!("project" in entry)) entry.project = null;
        Object.assign(entry, chatAccessDuration(body.duration, path), { allowed: chatAccessText(body.allowed, "allowed", path), denied: chatAccessText(body.denied, "denied", path) });
        // Not sent: `direct`, the hub's default.
        entry.incoming = "incoming" in body ? chatAccessIncoming(body.incoming, k === "project", path) : "direct";
      }
      Object.assign(entry, { by: me().member.id, since: nowIso() });
      const lists = chatAccess();
      if (lists.allow.length + lists.deny.length >= 1000) fail(400, "invalid", "too many entries", path, { reason: "too_many_entries" });
      // A deny removes the allows for the same agents and subject; an allow for all agents stays
      // when the deny names some of them (a deny wins over it anyway). Each allow it removes or
      // narrows gets its item after the deny's own, in the order of the ids, as the hub writes them.
      const narrowed = [];
      if (!allow && (k === "owner_id" || k === "project")) {
        const same = (a) => (k === "owner_id" ? a.owner_id === entry.owner_id : a.project && JSON.stringify(a.project) === JSON.stringify(entry.project));
        lists.allow = lists.allow.flatMap((a) => {
          if (!same(a)) return [a];
          if (entry.agents === "all") { narrowed.push(["deleted", a, null]); return []; }
          if (a.agents === "all") return [a];
          const left = a.agents.filter((x) => !entry.agents.includes(x));
          if (left.length === a.agents.length) return [a];
          if (!left.length) { narrowed.push(["deleted", a, null]); return []; }
          const was = JSON.parse(JSON.stringify(a));
          narrowed.push(["changed", Object.assign(a, { agents: left }), was]);
          return [a];
        });
      }
      lists[m[1]].unshift(entry);
      chatAccessRecord("created", m[1], entry, null);
      narrowed.sort((x, y) => (x[1].id < y[1].id ? -1 : 1)).forEach(([change, a, was]) => chatAccessRecord(change, "allow", a, was, entry.id));
      return allow ? chatAccessShown(entry) : JSON.parse(JSON.stringify(entry));
    }],
    ["PATCH", /^\/me\/chat-access\/allow\/([^/]+)$/, (m, body, path) => {
      const entry = chatAccess().allow.find((e) => e.id === m[1]);
      if (!entry) fail(404, "not_found", "Not found", path);
      const next = Object.assign({}, entry);
      if ("agents" in body) next.agents = chatAccessAgents(body.agents, path);
      if (("their_agents" in body || "their_human" in body) && !entry.owner_id) {
        fail(400, "invalid", "a project entry names no side", path, { fields: { ["their_agents" in body ? "their_agents" : "their_human"]: "project_entry" } });
      }
      if ("their_agents" in body) {
        if (!["all", "none"].includes(body.their_agents) && !Array.isArray(body.their_agents)) fail(400, "invalid", "their_agents", path, { fields: { their_agents: "format" } });
        next.their_agents = body.their_agents;
      }
      if ("their_human" in body) {
        if (typeof body.their_human !== "boolean") fail(400, "invalid", "their_human is true or false", path, { fields: { their_human: "format" } });
        next.their_human = body.their_human;
      }
      if (entry.owner_id && next.their_agents === "none" && !next.their_human) fail(400, "invalid", "names no one", path, { fields: { their_agents: "names_no_one" } });
      if ("duration" in body) Object.assign(next, chatAccessDuration(body.duration, path));
      ["allowed", "denied"].forEach((f) => { if (f in body) next[f] = chatAccessText(body[f], f, path); });
      if ("incoming" in body) next.incoming = chatAccessIncoming(body.incoming, !entry.owner_id, path);
      const was = JSON.parse(JSON.stringify(entry));
      Object.assign(entry, next);
      if (JSON.stringify(was) !== JSON.stringify(entry)) chatAccessRecord("changed", "allow", entry, was);
      return chatAccessShown(entry);
    }],
    ["DELETE", /^\/me\/chat-access\/(allow|deny)\/([^/]+)$/, (m) => {
      const lists = chatAccess();
      const gone = lists[m[1]].find((e) => e.id === m[2]);
      lists[m[1]] = lists[m[1]].filter((e) => e.id !== m[2]);
      if (gone) chatAccessRecord("deleted", m[1], gone, null);
      return null;
    }],
    ["GET", /^\/me\/broadcasts$/, () => Object.assign({}, broadcastsChoice, { agents: broadcastsChoice.agents.slice() })],
    ["PATCH", /^\/me\/broadcasts$/, (m, body, path) => {
      const modes = ["accept_all", "refuse_all", "accept_only", "refuse_for"];
      const agents = body.agents === undefined ? [] : body.agents;
      const own = fixtures()["agents.json"].items.filter((a) => a.owner_id === me().member.id && !a.deleted_at).map((a) => a.id);
      const fields = {};
      if (!modes.includes(body.mode)) fields.mode = "invalid";
      if (!Array.isArray(agents) || !agents.every((a) => typeof a === "string")) fields.agents = "invalid";
      else if (agents.length > 200) fields.agents = "too_many";
      else if (["accept_all", "refuse_all"].includes(body.mode) && agents.length) fields.agents = "not_allowed";
      else if (agents.some((a) => !own.includes(a))) fields.agents = "not_your_agent";
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      broadcastsChoice = { mode: body.mode, agents: [...new Set(agents)] };
      return Object.assign({}, broadcastsChoice, { agents: broadcastsChoice.agents.slice() });
    }],
    ["GET", /^\/health$/, () => ({ status: "ok", version: "fixture", api: "v1", database: { reachable: true, revision: "fixture-head", head: "fixture-head" } })],
    // §16.14: a few settings of each kind, one secret set and one not.
    ["GET", /^\/admin\/instance$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      const row = (name, group, source, value, admin) => ({ name, group, source, value, secret: false, admin: admin || null });
      const secret = (name, group, set, admin) => ({ name, group, source: set ? "environment" : "default", value: null, secret: true, set, admin: admin || null });
      return { version: "fixture", schema: { revision: "fixture-head", head: "fixture-head" }, docs: "hub/README.md#configuration", settings: [
        row("MAITY_PUBLIC_URL", "address", "environment", "https://hub.example"), row("MAITY_JOIN_URL", "address", "default", null),
        secret("MAITY_DATABASE_URL", "database", true), row("MAITY_DB_POOL_SIZE", "database", "default", "16"),
        secret("MAITY_SECRET_KEY", "security", true), row("MAITY_SEAL_VERIFIERS", "security", "environment", "1"),
        row("MAITY_REGISTRATION", "registration", "default", "closed", "16.4"),
        secret("MAITY_SMTP_PASSWORD", "mail", false, "16.2"),
        row("MAITY_AGENT_FIREWALL", "agents", "environment", "on"),
      ] };
    }],
    ["GET", /^\/admin\/settings\/mail$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      return fixtures()["admin-mail.json"];
    }],
    ["PATCH", /^\/admin\/settings\/mail$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      const value = fixtures()["admin-mail.json"];
      Object.entries(body).forEach(([k]) => { if (value[k] && value[k].source === "env") fail(400, "invalid", "Set by the environment", path, { fields: { [k]: "set_by_environment" } }); });
      Object.entries(body).forEach(([k, v]) => {
        if (k === "enabled") value.enabled = v;
        else if (k === "password") value.password = { set: v !== null, source: "admin" };
        else value[k] = { value: v, source: v === null ? "default" : "admin" };
      });
      value.last_test = null; return value;
    }],
    ["POST", /^\/admin\/settings\/mail\/test$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path);
      const refused = fixtureMailTestTo(body, fixtures()["notifications.json"].settings.email);
      if (refused) fail(400, "invalid", "the request does not validate", path, { fields: { to: refused } });
      const value = fixtures()["admin-mail.json"];
      value.last_test = { ok: true, stage: null, smtp_code: 250, detail: null, at: nowIso() }; return value.last_test;
    }],
    // §16.1: the instance admin's list, by handle, filtered and paged.
    // §2.8.3: a mail with a link; nothing changes here. The refusals the page words are the smoke's stubs.
    ["POST", /^\/admin\/users\/([^/]+)\/second-factor\/reset$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      if (decodeURIComponent(m[1]) === me().member.id) fail(403, "forbidden", "use a recovery code", path, { reason: "own_account" });
      if (!fixtures()["admin-users.json"].items.some((u) => u.id === decodeURIComponent(m[1]))) fail(404, "not_found", "no such human", path);
      if (!body.reason || !body.reason.trim()) fail(400, "invalid", "reason", path, { fields: { reason: "invalid" } });
      return { expires_at: new Date(Date.now() + 24 * 3600 * 1000).toISOString().replace(/\.\d{3}Z$/, "Z") };
    }],
    ["GET", /^\/admin\/users$/, (m, body, path, query) => {
      // admin.py:28-47: q, disabled, limit and cursor refused together before the right; then
      // disabled=true is an empty page before the cursor is read; limit 50, 1 to 200; the cursor
      // the last handle shown, the next page the handles after it, an empty one invalid.
      const fields = {};
      const q = query.get("q");
      if (q !== null && ([...q].length < 1 || [...q].length > 64)) fields.q = q ? "string_too_long" : "string_too_short";
      const d = query.get("disabled");
      if (d !== null && d !== "true" && d !== "false") fields.disabled = "bool_parsing";
      const { limit } = readInts(query, { limit: [50, 1, 200] }, fields);
      const after = query.get("cursor");
      if (after !== null && [...after].length > 64) fields.cursor = "string_too_long";
      refuseFields(fields, path);
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      if (d === "true") return { items: [], next_cursor: null };
      if (after === "") fail(400, "invalid", "the request does not validate", path, { fields: { cursor: "invalid" } });
      const all = fixtures()["admin-users.json"].items
        .filter((u) => !q || (u.handle + "\n" + u.display_name + "\n" + (u.email || "")).toLowerCase().includes(q.toLowerCase()))
        .filter((u) => d === null || String(u.disabled) === d)
        .filter((u) => after === null || u.handle > after)
        .sort((a, b) => (a.handle < b.handle ? -1 : 1));
      const items = all.slice(0, limit);
      return { items, next_cursor: all.length > limit ? items[items.length - 1].handle : null };
    }],
    // Runners (docs/api.md §15.2–§15.3), instance level.
    ["GET", /^\/runners$/, () => ({ items: runnersFile().items.filter((r) => !r.removed_at), next_cursor: null })],
    // §15.6 placements: the list, desired, restart; who may as the hub
    // checks it (a human with members:admin who owns the runner, or the
    // agent profile's owner).
    ["GET", /^\/projects\/([^/]+)\/placements$/, (m, body, path) => {
      project(m[1], path);
      // §15.6: active ones; `closed=true` adds the closed ones (the fixture keeps no age).
      const closed = new URLSearchParams(path.split("?")[1] || "").get("closed") === "true";
      // _visible on every row (:366): an agent without agents:propose sees its own placements only.
      const who = me().member;
      const sees = who.kind === "human" || scopeIn(m[1], "agents:propose");
      return { items: placementsOf(m[1]).filter((p) => (closed || p.active) && (sees || p.agent.id === who.id)), next_cursor: null };
    }],
    // A human with members:admin places an agent on a runner of their own attached here: one of
    // their agents by id, or a new profile (§15.6). Some of the hub's checks, in its order: the
    // placement quota (§6.1 max_placements), not the spec's other validations (review of #1558); the repository's
    // offer with `*` and `?` only (tsk-wn6qp27090qy). The placement waits for the runner
    // (reported null) and needs no consent.
    // An agent with agents:propose proposes one on its owner's runner (create_placement,
    // routes/placements.py:452-462, :489, :518-530): under policy.spawn_requests, with a reason; under
    // consent it waits (approval pending) on a personal consent request to the runner's owner.
    ["POST", /^\/projects\/([^/]+)\/placements$/, (m, body, path) => {
      // PlacementCreate (:82-106) validates before the route: agent, runner and harness are required.
      const shape = {};
      ["agent", "runner", "harness"].forEach((k) => { if (body[k] == null) shape[k] = "missing"; });
      if (body.agent != null && (typeof body.agent !== "object" || Array.isArray(body.agent))) shape.agent = "model_type";
      if (body.desired != null && !["running", "stopped"].includes(body.desired)) shape.desired = "literal_error";
      if (Object.keys(shape).length) fail(400, "invalid", "the request does not validate", path, { fields: shape });
      const prj = project(m[1], path);
      const caller = me().member;
      const human = caller.kind === "human";
      // mine.require (:452). The member rule for a human's own profile that is no member yet (:448-450) is not played.
      const scope = human ? "members:admin" : "agents:propose";
      if (!scopeIn(m[1], scope)) fail(403, "forbidden", "the role lacks the scope", path, { scope });
      const r = runnersFile().items.find((x) => x.id === body.runner && !x.removed_at);
      if (!r || !activeAttachments(m[1]).some((a) => a.runner_id === r.id)) fail(409, "runner_not_attached", "the runner is not attached here", path);
      const right = human && r.owner_id === caller.id;  // _has_right, members:admin passed above
      if (!right && (human || callersHuman(m[1]) !== r.owner_id)) fail(403, "forbidden", "only the runner's owner places agents on it", path, { reason: "runner_owner_only" });
      const spawn = (prj.policy || {}).spawn_requests || "consent";  // policy.py's default
      if (!right && spawn === "off") fail(403, "forbidden", "this project takes no placement proposals", path);
      if (!right && !body.reason) fail(400, "invalid", "a proposal says why", path, { fields: { reason: "required" } });
      if (["plan", "review"].includes(prj.state) && !body.reason) fail(400, "invalid", "the project is in " + prj.state + ": say why", path, { fields: { reason: "required" } });
      if (prj.state === "archived") fail(409, "project_closed", "the project is closed", path);
      if (r.credential_state !== "active") fail(409, "runner_revoked", "the runner has no live credential", path);
      const live = placementsOf(m[1]).filter((x) => x.active);
      const quota = (prj.policy || {}).max_placements === undefined ? 8 : prj.policy.max_placements;
      if (live.length >= quota) fail(409, "placement_quota", "the project's placements are at its limit", path, { max: quota });
      const members = (fixtures()[m[1] + "/members.json"] || { items: [] }).items;
      let agent;
      let room = null;
      if (body.agent && body.agent.id) {
        // _agent (:785-803): an id with a handle or a name, then join fields beside an id, then the member.
        if (body.agent.handle != null || body.agent.display_name != null) fail(400, "invalid", "name an agent by id, or create one", path, { fields: { agent: "id_or_handle" } });
        const joinGiven = ["trust", "role", "reports_to", "areas", "capabilities", "briefing", "subagents", "subagents_language"].filter((k) => body[k] != null).sort();
        if (joinGiven.length) fail(400, "invalid", "a placement never changes a membership", path, { fields: Object.fromEntries(joinGiven.map((k) => [k, "not_with_agent_id"])) });
        const a = members.find((x) => x.id === body.agent.id && !x.removed_at);
        if (!a) fail(400, "invalid", "not a member of this project", path, { fields: { "agent.id": "not_a_member" } });
        if (a.kind !== "agent") fail(400, "invalid", "not an agent", path, { fields: { "agent.id": "not_an_agent" } });
        // A human's own agent, an agent's its own human's (_callers_human, :805-808).
        if (a.owner_id !== callersHuman(m[1])) fail(400, "invalid", "name one of your own agents", path, { fields: { "agent.id": "not_yours" } });
        // §15.5: one placement per instance, within max_instances (1 when unset, §6.18): its live
        // instances plus its active placements holding no live credential (hub instances_held),
        // checked below once the clone is known, since a carried-over credential adds none.
        const liveInstances = (a.instances || []).filter((i) => !i.revoked_at);
        const liveIds = new Set(liveInstances.map((i) => i.id));
        const liveCredentials = new Set(liveInstances.map((i) => i.credential_id).filter(Boolean));
        // Without credentials named, an instance id among live ones; with no live instance at all,
        // no placement holds one (review A1815 of #2058).
        const holdsLive = (x) => (liveCredentials.size ? liveCredentials.has(x.credential_id) : liveIds.size > 0 && (!x.instance || liveIds.has(x.instance)));
        const waiting = live.filter((x) => x.agent.id === a.id && (!x.credential_id || !holdsLive(x))).length;
        const max = a.team && Number.isInteger(a.team.max_instances) ? a.team.max_instances : 1;
        room = { member: a, held: liveIds.size + waiting, max, liveIds, liveCredentials };
        agent = { id: a.id, handle: a.handle, display_name: a.display_name, avatar_url: null };
      } else {
        if (!right) fail(400, "invalid", "a proposal names an existing member", path, { fields: { agent: "id_required" } });  // :813-814
        const handle = body.agent && body.agent.handle, name = body.agent && body.agent.display_name;
        if (!handle || !name) fail(400, "invalid", "name an agent by id, or give handle and name", path, { fields: { agent: "id_or_handle" } });
        if (members.some((x) => x.handle === handle) || fixtures()["agents.json"].items.some((x) => x.handle === handle)) {
          fail(400, "invalid", "you already have an agent with this handle", path, { fields: { handle: "taken" } });
        }
        if (live.some((x) => !x.agent.id && x.agent.handle === handle)) fail(409, "placement_exists", "an active placement holds this", path);
        // validate_assignment: a built-in role or one of the project's own (§2.3).
        if (body.role != null && roleBaseIn(m[1], body.role, path) === null) fail(400, "invalid", "the request does not validate", path, { fields: { role: "unknown" } });
        agent = { id: null, handle, display_name: name, avatar_url: null };
      }
      // Without a clone: the first of <handle>, <handle>-2, … that on this runner no active placement
      // names, nor a closed one of another member whose clone was not reported removed (§15.5).
      const holds = (x) => x.runner.id === r.id && (x.active || ((!agent.id || x.agent.id !== agent.id)
        && !(x.workspace_outcome && x.workspace_outcome.state === "removed")));
      const taken = new Set(placementsOf(m[1]).filter(holds).map((x) => x.workspace.clone));
      let free = agent.handle;
      for (let n = 2; taken.has(free); n += 1) free = agent.handle + "-" + n;
      const clone = (body.workspace && body.workspace.clone) || free;
      if (live.some((x) => x.runner.id === r.id && x.workspace.clone === clone)) fail(409, "placement_exists", "an active placement holds this", path);
      // The latest closed placement of (member, runner, clone) passes on a credential that is
      // live and that no active placement runs (hub carried_credential, §15.5): an instance
      // already, so the start adds none and passes at the limit (review A1815 of #2058).
      // Its credential is live when a live instance names it, or, where the member's instances
      // name no credentials, when the instance it made is a live one.
      let carried = null;
      if (room) {
        const latest = placementsOf(m[1]).filter((x) => !x.active && x.agent.id === room.member.id && x.runner.id === r.id && x.workspace.clone === clone)
          .sort((x, y) => Date.parse(y.closed_at || 0) - Date.parse(x.closed_at || 0))[0];
        const cid = latest && latest.credential_id;
        const liveOne = cid && (room.liveCredentials.size ? room.liveCredentials.has(cid) : !!latest.instance && room.liveIds.has(latest.instance));
        if (liveOne && !live.some((x) => x.credential_id === cid)) carried = latest;
        if (room.held + (carried ? 0 : 1) > room.max) fail(409, "instance_quota", "the agent runs as many instances as its rulebook allows", path, { max: room.max });
      }
      // Then the owner's max_instances_per_human, unless a credential carries over (:502-507): the
      // agent's owner, or for a profile the placement creates its creator.
      if (!carried) refuseOwnerInstances(room ? room.member.owner_id : caller.id, path);
      const c = r.capabilities || {};
      const tool = (c.harnesses || []).find((x) => x.id === body.harness && x.available !== false && (!body.target || (x.targets || []).includes(body.target)));
      const mode = body.mode || (tool && tool.default_mode);
      if (!tool || !(tool.modes || []).includes(mode) || (body.model && !(tool.models || []).includes(body.model))
        || (body.target && !(c.targets || []).some((t) => t.name === body.target))) {
        fail(409, "harness_not_offered", "not in the runner's advertised capabilities", path, { offered: c.harnesses || [] });
      }
      if (!prj.repository) fail(409, "repository_not_offered", "the project has no repository", path);
      const repoName = prj.repository.url.replace(/^https:\/\//, "").replace(/\/+$/, "");
      const glob = (p) => new RegExp("^" + p.split("").map((ch) => (ch === "*" ? "[\\s\\S]*" : ch === "?" ? "[\\s\\S]" : ch.replace(/[.+^${}()|[\]\\/]/g, "\\$&"))).join("") + "$");
      if (!(c.repositories || []).some((p) => typeof p === "string" && glob(p).test(repoName))) {
        fail(409, "repository_not_offered", "the runner does not offer the project's repository", path);
      }
      const at = nowIso();
      const proposed = !right && spawn === "consent";
      const made = {
        id: "plc-" + String(live.length + placementsOf(m[1]).length + 1).padStart(4, "0") + "n", project: fullOf(m[1]), agent,
        runner: { id: r.id, name: r.name }, target: body.target || null, harness: tool.id, mode, model: body.model || null,
        workspace: { clone, branch: (body.workspace && body.workspace.branch) || null, continues_existing: !!carried },
        desired: body.desired || "running", generation: 1, rejoin: false, fresh_session: false, stop_grace_seconds: body.stop_grace_seconds || 120,
        approval: { status: proposed ? "pending" : "approved", request_id: null, pending_change: null },
        credential_id: carried ? carried.credential_id : null, instance: carried ? carried.instance || null : null, reported_current: false,
        session_hint: null, logs_hint: null, active: true, closed_at: null, closed_reason: null,
        // A proposal is created in its agent's owner's name and proposed by the agent (:521-522).
        created_by: right ? caller.id : room.member.owner_id, proposed_by: right ? null : caller.id,
        foreign: false, created_at: at, updated_by: caller.id, updated_at: at, reported: null,
        // pl.health: no check-in and no flapping yet, the contract's default settings (§15.14).
        health: { state: "ok", asked_at: null, reply_by: null, flapping: false, flapping_since: null,
                  settings: { hang_after_minutes: 30, reply_within_minutes: 10, tool_call_max_minutes: 120 } },
        nudge: null,
      };
      made.logs_hint = "maity-runner logs " + made.id;
      if (proposed) {
        // _file → requests.file_to_runner_owner: a personal consent request to the runner's owner, its summary
        // one `field: value` line each (pl.consent_summary, :954-966); the fixture models no isolation.
        const oneLine = (v) => (v == null ? "-" : String(v).split(/\s+/).filter(Boolean).join(" ") || "-");
        const summary = Object.entries({ agent: agent.handle, runner: r.name, target: made.target, tool: made.harness, model: made.model,
          effort: body.effort, mode: made.mode, isolation: null, reason: body.reason }).map(([k, v]) => k + ": " + oneLine(v)).join("\n");
        const req = { id: localId("req"), kind: "placement", class: "consent", status: "open", personal: true, answer: null,
          title: "Start " + agent.handle + " on " + r.name, summary, options: [], replies: [{ id: "go", label: "Go" }, { id: "no", label: "No" }],
          priority: "normal", to: "human:" + r.owner_id, asked_by: { member_id: caller.id, display_name: caller.display_name },
          task_id: null, task: null, placement_id: made.id, project: { full_name: fullOf(m[1]), name: prj.name }, created_at: at, while_open: "wait" };
        (fixtures()["personal-requests.json"] = fixtures()["personal-requests.json"] || { items: [] }).items.push(req);
        made.approval.request_id = req.id;
      }
      placementsOf(m[1]).push(made);
      return made;
    }],
    ["PATCH", /^\/projects\/([^/]+)\/placements\/([^/]+)$/, (m, body, path) => {
      // PlacementPatch validates desired before the route (:94); the fixture changes desired only.
      if (!["running", "stopped"].includes(body.desired)) fail(400, "invalid", "desired is running or stopped", path, { fields: { desired: "unknown" } });
      const p = placementFor(m[1], m[2], path, "patch", body);
      if (!p.active) return p;  // a stop is never refused: closed, it is answered as it is (:1031-1033)
      // The runner's owner stopping a proposal nobody approved turns it down (_owner_stops, :924-935; with
      // the right, :1046-1050): its request withdrawn, the placement closed at once.
      const runner = runnersFile().items.find((r) => r.id === p.runner.id);
      if (body.desired === "stopped" && me().member.kind === "human" && runner && runner.owner_id === me().member.id
        && p.approval && p.approval.status === "pending" && withdrawPlacementRequest(p)) {
        closePlacement(p, "withdrawn");
        return p;
      }
      if (body.desired === "running" && project(m[1], path).state === "archived") fail(409, "project_closed", "the project is closed", path);
      // _require_live (:1078): a start needs the runner's live credential.
      if (body.desired === "running" && !(runner && !runner.removed_at && runner.credential_state === "active")) fail(409, "runner_revoked", "the runner has no live credential", path);
      p.desired = body.desired;
      p.updated_by = me().member.id; p.updated_at = nowIso();
      return p;
    }],
    // The placement routes' DELETE (§15.6): it closes at once here, as no runner reports.
    ["DELETE", /^\/projects\/([^/]+)\/placements\/([^/]+)$/, (m, body, path) => {
      const p = placementFor(m[1], m[2], path, "delete");
      if (!p.active) return p;  // _remove (:1240-1241): a closed placement is answered as it is
      // _remove (:1243-1255): its open consent request is withdrawn with it.
      withdrawPlacementRequest(p);
      closePlacement(p, "removed");
      return p;
    }],
    ["POST", /^\/projects\/([^/]+)\/placements\/([^/]+)\/restart$/, (m, body, path) => {
      const p = placementFor(m[1], m[2], path, "restart");
      const creds = (fixtures()[m[1] + "/credentials.json"] || {})[p.agent.id];
      const cred = creds && creds.items.find((c) => c.id === p.credential_id);
      if (body.rejoin && !(cred && cred.revoked_at)) {
        fail(400, "invalid", "the placement's credential is not revoked", path, { fields: { rejoin: "credential_not_revoked" } });
      }
      // The open consent request after the rejoin check (:1153-1158); the right's settling is not played here.
      const open = openPlacementRequest(p);
      if (open && !(me().member.kind === "human" && scopeIn(m[1], "members:admin")
        && (runnersFile().items.find((r) => r.id === p.runner.id) || {}).owner_id === me().member.id)) {
        fail(409, "approval_pending", "a consent request for this placement is open", path, { request: open.id });
      }
      // _require_open, then _require_live (:1159-1160), before anything is written.
      if (project(m[1], path).state === "archived") fail(409, "project_closed", "the project is closed", path);
      const box = runnersFile().items.find((r) => r.id === p.runner.id);
      if (!(box && !box.removed_at && box.credential_state === "active")) fail(409, "runner_revoked", "the runner has no live credential", path);
      p.generation += 1; p.desired = "running"; p.rejoin = !!body.rejoin; p.fresh_session = !!body.fresh_session; p.reported_current = false;
      p.updated_by = me().member.id; p.updated_at = nowIso();
      return p;
    }],
    ["GET", /^\/runners\/enrollments$/, () => ({ items: fixtures()["runner-enrollments.json"].items.slice().reverse(), next_cursor: null })],
    ["POST", /^\/runners\/enrollments$/, (m, body, path) => {
      forHumans(path);
      const ttl = body.ttl_seconds === undefined ? 900 : body.ttl_seconds;
      if (ttl < 60 || ttl > 900) fail(400, "invalid", "ttl out of range", path, { fields: { ttl_seconds: "out_of_range" } });
      let runnerId = null;
      let name = body.name || null;
      if (body.runner_id) {
        runnerOf(body.runner_id, path);
        runnerId = body.runner_id;
        name = null;
      } else {
        if (!name || !/^[a-z0-9][a-z0-9-]{1,30}$/.test(name)) fail(400, "invalid", "a runner needs a name", path, { fields: { name: name ? "string_pattern_mismatch" : "missing" } });
        if (runnersFile().items.some((r) => !r.removed_at && r.name === name)) fail(400, "invalid", "you have a runner of that name", path, { fields: { name: "taken" } });
      }
      // In each project members:admin, else the member rule: a human with trust member under
      // policy.member_agents (runners._attach_right, routes/runners.py:260-261, joins.require_member_rule
      // :795-800); forbidden members:admin otherwise.
      const attaches = (p) => scopeIn(p.slug, "members:admin")
        || (trustIn(p.slug) === "member" && ((fixtures()[p.slug + "/project.json"] || {}).policy || {}).member_agents === "on");
      const may = me().projects.filter(attaches).map((p) => p.full_name);
      (body.attach || []).forEach((slug) => { if (!may.includes(slug)) fail(403, "forbidden", "members:admin needed in " + slug, path, { scope: "members:admin" }); });
      const id = localId("renr");
      const expires = new Date(Date.now() + ttl * 1000).toISOString().replace(/\.\d{3}Z$/, "Z");
      fixtures()["runner-enrollments.json"].items.push({ id, runner_id: runnerId, name, attach: body.attach || [], created_at: nowIso(),
        expires_at: expires, used_at: null, burned: false, revoked_at: null });
      const url = "https://maity.example/r/FIXTURE-" + id;
      return { id, runner_id: runnerId, pair_url: url, code: "FIXT-URE0-RUNR", pair_line: "maity-runner pair " + url + " --code FIXT-URE0-RUNR", expires_at: expires };
    }],
    ["DELETE", /^\/runners\/enrollments\/([^/]+)$/, (m, body, path) => {
      const e = fixtures()["runner-enrollments.json"].items.find((x) => x.id === m[1]);
      if (!e) fail(404, "not_found", "no such enrollment", path);
      if (e.used_at || e.burned || Date.parse(e.expires_at) <= Date.now()) {
        if (!e.revoked_at) fail(409, "invalid_transition", "used, burned or expired", path);
      }
      e.revoked_at = e.revoked_at || nowIso();
      return e;
    }],
    ["GET", /^\/runners\/([^/]+)$/, (m, body, path) => runnerOf(m[1], path)],
    // The owner's list across projects (§15.3), as the runner owner's line.
    ["GET", /^\/runners\/([^/]+)\/placements$/, (m, body, path) => {
      const r = runnerOf(m[1], path);
      if (r.owner_id !== me().member.id) fail(404, "not_found", "Not found", path);
      const items = fixtureSlugs().flatMap((slug) => placementsOf(slug).filter((p) => p.active && p.runner.id === r.id).map((p) => ({
        id: p.id, project: p.project || fullOf(slug), agent: { handle: p.agent.handle }, desired: p.desired,
        state: p.reported ? p.reported.state : null, foreign: !!p.foreign, created_at: p.created_at,
      })));
      return { items, next_cursor: null };
    }],
    ["PATCH", /^\/runners\/([^/]+)$/, (m, body, path) => {
      const r = runnerOf(m[1], path);
      if (r.removed_at) fail(409, "invalid_transition", "the runner was removed", path, { from: "removed", to: null });
      if (runnersFile().items.some((x) => x !== r && !x.removed_at && x.name === body.name)) fail(400, "invalid", "you have a runner of that name", path, { fields: { name: "taken" } });
      r.name = body.name;
      r.updated_at = nowIso();
      return r;
    }],
    ["POST", /^\/runners\/([^/]+)\/revoke$/, (m, body, path) => {
      const r = runnerOf(m[1], path);
      if (r.credential && !r.credential.revoked_at) {
        r.credential.revoked_at = nowIso();
        r.credential.revoked_reason = body.reason || "revoked";
      }
      r.credential_state = r.credential ? "revoked" : "none";
      r.presence = "offline";
      r.listening = false;
      return r;
    }],
    ["DELETE", /^\/runners\/([^/]+)$/, (m, body, path) => {
      const r = runnerOf(m[1], path);
      // §15.3: the rule applied in each attached project, kept with the revocation as the
      // hub keeps it with the revoked key, so a second DELETE answers it again; the answer
      // names the projects the caller is a member of. `inherit` takes the instance setting,
      // `keep` by default.
      if (!r.removed_at) {
        revokeApplied.set(r.id, runnersFile().attachments
          .filter((a) => a.runner_id === r.id && !a.detached_at)
          .map((a) => {
            const policy = ((fixtures()[fixtureSlug(a.project) + "/project.json"] || {}).policy || {}).on_runner_revoke;
            const rule = (body && body.agents) === "stop" || policy === "stop" ? "stop" : "keep";
            const stopped = rule === "stop"
              ? placementsOf(fixtureSlug(a.project)).filter((p) => p.active && p.runner.id === r.id).map((p) => p.id)
              : [];
            return { project: a.project, rule, stopped };
          }));
      }
      const mine = me().projects.map((p) => p.full_name);
      const onRevoke = (revokeApplied.get(r.id) || []).filter((x) => mine.includes(x.project));
      if (!r.removed_at) {
        if (r.credential && !r.credential.revoked_at) { r.credential.revoked_at = nowIso(); r.credential.revoked_reason = "runner_removed"; }
        r.credential_state = "revoked";
        r.removed_at = nowIso();
        r.projects = [];
        runnersFile().attachments.filter((a) => a.runner_id === r.id && !a.detached_at).forEach((a) => { a.detached_at = r.removed_at; });
      }
      return Object.assign({}, r, { still_running: (runnersFile().still_running || {})[r.id] || [], on_runner_revoke: onRevoke });
    }],
    // Attachments (docs/api.md §15.4). The runner's `projects` follow them.
    ["GET", /^\/projects\/([^/]+)\/runners$/, (m, body, path) => {
      project(m[1], path);
      return { items: activeAttachments(m[1]).map(attachmentView), next_cursor: null };
    }],
    ["POST", /^\/projects\/([^/]+)\/runners$/, (m, body, path) => {
      project(m[1], path);
      const r = runnersFile().items.find((x) => x.id === body.runner_id && !x.removed_at);
      if (!r || r.owner_id !== me().member.id) fail(400, "invalid", "attach one of your own runners", path, { fields: { runner_id: "not_yours" } });
      const open = activeAttachments(m[1]).find((a) => a.runner_id === r.id);
      if (open) fail(409, "already_attached", "the runner is attached already", path, { attachment: attachmentView(open) });
      const a = { id: "ratt-" + String(++attachSerial).padStart(4, "0") + "f", runner_id: r.id, project: fullOf(m[1]),
        attached_by: me().member.id, attached_at: nowIso(), detached_at: null };
      runnersFile().attachments.push(a);
      r.projects = (r.projects || []).concat(fullOf(m[1]));
      return attachmentView(a);
    }],
    ["DELETE", /^\/projects\/([^/]+)\/runners\/([^/]+)$/, (m, body, path) => {
      const all = runnersFile().attachments.filter((x) => x.project === fullOf(m[1]) && x.runner_id === m[2]);
      if (!all.length) fail(404, "not_found", "the runner was never attached here", path);
      const a = all.find((x) => !x.detached_at) || all[all.length - 1];
      if (!a.detached_at) {
        a.detached_at = nowIso();
        const r = runnerOf(m[2], path);
        r.projects = (r.projects || []).filter((s) => s !== fullOf(m[1]));
        const counts = (runnersFile().active_placements || {})[r.id];
        if (counts) delete counts[fullOf(m[1])];
      }
      return attachmentView(a);
    }],
    // The cross-project inbox: every open request waiting for this human,
    // each with its project.
    // Personal requests (§7) are the human's own, listed here only.
    // `personal` and `project` keep what the hub keeps (§7): a `project` that is no
    // <owner>/<slug> is invalid, one of no project lists nothing.
    ["GET", /^\/requests$/, (m, body, path, query) => {
      const personal = query.get("personal");
      const named = query.get("project");
      if (named !== null && !/^[a-z0-9][a-z0-9-]{1,30}\/[a-z0-9][a-z0-9-]{1,62}$/.test(named)) {
        fail(400, "invalid", "the request does not validate", path, { fields: { project: "malformed" } });
      }
      const items = me().projects.flatMap((p) => openFor(p.slug).map((r) => Object.assign(
        { project: { slug: project(p.slug, "").slug, full_name: p.full_name, name: p.name, state: project(p.slug, "").state } }, r)))
        // A list shows no proposal (§7, §19.4) and no chat request's boxes (§9.6): GET /requests/{id} has them.
        // A personal request addressed to another human is theirs, not this one's.
        .concat(personalRequests().filter((r) => r.status === "open" && (!/^human:/.test(r.to || "") || r.to === "human:" + me().member.id)).map((r) => {
          const listed = Object.assign({}, r);
          delete listed.memory_proposal;
          delete listed.chat_access_request;
          return listed;
        }));
      return {
        items: items.filter((r) => (personal === null || !!r.personal === (personal === "true"))
          && (named === null || (r.project && r.project.full_name) === named)),
        next_cursor: null,
      };
    }],
    ["GET", /^\/requests\/([^/]+)$/, (m, body, path) => {
      const req = personalRequests().find((r) => r.id === m[1] && (!/^human:/.test(r.to || "") || r.to === "human:" + me().member.id));
      if (!req) fail(404, "not_found", "Not found", path);
      return personalView(req);
    }],
    ["POST", /^\/requests\/([^/]+)\/(answer|withdraw)$/, (m, body, path) => {
      // Its asker withdraws a transfer into an organisation, every owner's request with it.
      const own = m[2] === "withdraw" && transferGroups[m[1]] && personalRequests().find((r) => r.id === m[1] && r.asked_by.member_id === me().member.id);
      if (own) {
        if (own.status !== "open") fail(409, "request_not_open", "Request is not open", path);
        personalRequests().filter((r) => transferGroups[m[1]].includes(r.id) && r.status === "open").forEach((r) => { r.status = "withdrawn"; r.answered_at = nowIso(); });
        return own;
      }
      const req = personalRequests().find((r) => r.id === m[1] && (!/^human:/.test(r.to || "") || r.to === "human:" + me().member.id));
      if (!req) fail(404, "not_found", "Not found", path);
      if (req.status !== "open") fail(409, "request_not_open", "Request is not open", path);
      // A report's request closes with the report alone (§16.8): resolved or expired.
      if (req.report) fail(409, "resolve_the_report", "resolve the report", path, { report: req.report.id });
      if (m[2] === "answer") checkAnswer(req, body, path, null);
      const proposal = req.memory_proposal && req.memory_proposal.store === "preferences" ? req.memory_proposal : null;
      const edited = "markdown" in body || "base_version" in body;
      if (edited && !proposal) fail(400, "invalid", "not a preference proposal", path, { fields: { markdown: "not_a_preference_proposal" } });
      if (proposal && m[2] === "answer" && body.reply_id === "go") {
        if (edited && !("markdown" in body && "base_version" in body)) fail(400, "invalid", "markdown and base_version together", path, { fields: { markdown: "go_with_markdown_and_base_version" } });
        const now = prefs().current.version;
        const base = edited ? body.base_version : proposal.base_version;
        if (base !== now) fail(409, "conflict", "the preferences changed", path, { current_version: now, base_version: base });
        if (edited && utf8Bytes(body.markdown) > 8 * 1024) fail(400, "invalid", "over 8 KiB", path, { fields: { markdown: "too_long" } });
        const agent = { kind: "agent", member_id: req.asked_by.member_id, handle: "agent-a", project: req.project.full_name, request_id: req.id };
        const human = { kind: "human", id: me().member.id, handle: me().member.handle };
        const v = edited
          ? writePrefs(body.markdown, human, agent, null)
          : writePrefs(proposal.markdown, { kind: "agent", id: req.asked_by.member_id, handle: "agent-a" }, agent, human);
        proposal.result = { version: v.version, edited };
      } else if (edited) {
        fail(400, "invalid", "markdown and base_version only with go", path, { fields: { markdown: "go_with_markdown_and_base_version" } });
      }
      // A placement's consent settles with its request (requests.py:3551, :3623): a refused go leaves both open.
      const settle = settlePlacement(req, m[2] === "withdraw" ? "withdrawn" : body.reply_id === "go" ? "go" : "no", path);
      const at = nowIso();
      if (settle) settle();
      req.status = m[2] === "answer" ? "answered" : "withdrawn";
      req.answered_at = at;
      req.answer = m[2] === "answer"
        ? { reply_id: body.reply_id || null, text: body.text || null, talk: !!body.talk, by: me().member.id, on_behalf_of: null, at, conversation_id: null }
        : null;
      return req;
    }],
    // The repository rule as the hub applies it (§6.1, "The shape of `url`").
    ["POST", /^\/projects$/, (m, body, path) => {
      const fields = {};
      // §6.26: `owner` names an organisation the caller may create projects in;
      // absent, or the caller's own handle, the project is the caller's.
      let org = null;
      if (body.owner && body.owner !== me().member.handle) {
        org = orgsData().items.find((o) => (o.handle === body.owner || (o.aliases || []).includes(body.owner)) && orgRole(o));
        if (!org) fields.owner = "unknown";
        else if (orgRole(org) === "member" && !org.members_create_projects) fail(403, "forbidden", "not for your role", path, { reason: "org_role" });
        else if (org.moderation) fail(403, "forbidden", "the organisation is suspended", path, { reason: "moderation_hold" });
      }
      const space = org ? org.handle : me().member.handle;
      if (!SLUG.test(body.slug || "")) fields.slug = "string_pattern_mismatch";
      // §6.25: a slug is never a route word, and taken once in one's namespace.
      else if (ROUTE_WORDS.includes(body.slug)) fields.slug = "reserved";
      else if (fixtures()[body.slug + "/project.json"] || slugOfFull(space + "/" + body.slug)) fields.slug = "taken";
      if (!body.name || !body.name.trim()) fields.name = "string_too_short";
      const url = body.repository ? repositoryUrl(String(body.repository.url || "")) : null;
      if (body.repository && url === null) fields["repository.url"] = "not_a_repository_url";
      const preset = body.policy && body.policy.preset ? body.policy.preset : "hierarchical";
      if (!PRESETS[preset]) fields["policy.preset"] = "unknown";
      // §6.1, §6.21: the provider and the options; the old boolean alias is a
      // field the hub does not know (#606), refused as every unknown one.
      if ("keep_the_why" in body) fields.keep_the_why = "extra_forbidden";
      const provider = body.memory ? body.memory.provider : "keep-the-why";
      if (!["keep-the-why", "none"].includes(provider)) fields["memory.provider"] = "unknown_provider";
      const given = body.setup || {};
      Object.keys(given).forEach((k) => {
        if (k === "dashboard_path") { if (!dashboardPathOk(given[k])) fields["setup.dashboard_path"] = "format"; }
        else if (!SETUP_CARDS.some(([key]) => key === k)) fields["setup." + k] = "unknown_field";
        else if (typeof given[k] !== "boolean") fields["setup." + k] = "not_a_boolean";
      });
      // A refused repository URL carries the hub's hint, beside the other fields.
      if (fields["repository.url"]) repositoryRefused(path, String(body.repository.url || ""), fields);
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      const ktw = provider === "keep-the-why";
      // The four Keep the Why options true unless unticked, under Keep the Why only;
      // the path kept only while the dashboard is chosen.
      const opt = (k) => ktw && given[k] !== false;
      const setup = { keep_the_why_init: opt("keep_the_why_init"), keep_the_why_badge: opt("keep_the_why_badge"),
        keep_the_why_ci: opt("keep_the_why_ci"), keep_the_why_dashboard: opt("keep_the_why_dashboard"),
        dashboard_path: opt("keep_the_why_dashboard") ? given.dashboard_path || "keep-the-why-dashboard" : null,
        maity_badge: given.maity_badge === true, cards: null };
      const owner = me().member;
      const created = {
        id: localId("prj"), slug: body.slug, owner: org ? { id: org.id, handle: org.handle } : { id: owner.id, handle: owner.handle }, full_name: space + "/" + body.slug,
        aliases: [],
        name: body.name, state: "build", state_note: null, state_changed_at: nowIso(),
        repository: url === null ? null : {
          url, default_branch: body.repository.default_branch || "main", required_check: body.repository.required_check ?? null,
          forge: forgeKind(url), probe_configured: false, probe_via: null, owner_confirmed: false, confirmed_by: null,
        },
        memory: { provider }, setup,
        policy: Object.assign({}, PRESETS[preset], {
          preset, contract_arbiter: PRESETS[preset].contract_arbiter || owner.id,
          // The creator's Maity badge switches the badge on at creation (§6.20).
          badge: setup.maity_badge ? "members" : "off",
          // The commitment reads required under Keep the Why, optional under None (§6.23).
          keep_the_why: provider === "none" ? "optional" : "required",
          keep_the_why_defaults: "adopt",
        }),
        // As the hub: the namespace owner's choice, default on; anyone else's starts off (§6.1).
        public_page: org && orgRole(org) !== "owner" ? "off" : (body.public_page || "on"),
        absence: null, settings: { release_checklist: [], repository_forge: null }, rules_version: 1, created_at: nowIso(),
      };
      const data = fixtures();
      const empty = { items: [], next_cursor: null };
      data[body.slug + "/project.json"] = created;
      data[body.slug + "/members.json"] = { items: [Object.assign({}, owner, {
        trust: "owner", role: "coder", reports_to: null, areas: ["/"], capabilities: [], expert_for: null, expert_sources: [], last_seen_at: nowIso(),
        presence: "online", paused: null, joined_at: nowIso(),
      })], next_cursor: null };
      ["requests", "tasks", "joins"].forEach((name) => { data[body.slug + "/" + name + ".json"] = Object.assign({}, empty); });
      data[body.slug + "/credentials.json"] = {};
      data[body.slug + "/conversations.json"] = {};
      if (url !== null) makeSetupCards(body.slug, setup, owner.id, url);
      me().projects.push({ slug: body.slug, full_name: created.full_name, name: body.name, state: "build", trust: "owner", role: "coder", open_requests: 0,
        public_page: created.public_page });
      return created;
    }],
    ["GET", /^\/projects\/([^/]+)$/, (m, body, path) => servedProject(m[1], project(m[1], path))],
    ["GET", /^\/projects$/, () => ({ items: me().projects.map((p) => project(p.slug, "/projects/" + p.slug)) })],
    ["PUT", /^\/projects\/([^/]+)\/(logo|banner)$/, (m, body, path) => {
      const p = project(m[1], path);
      if (!IMAGE_TYPES.includes(body.type)) fail(400, "invalid", "not PNG, JPEG or WebP", path, { fields: { body: "unsupported_type" } });
      if (body.size > IMAGE_MAX) fail(400, "invalid", "larger than 1 MiB", path, { fields: { body: "too_large" } });
      const key = m[1] + "/" + m[2];
      if (p[m[2]] && p[m[2]].source === "forge") forgeImages[key] = p[m[2]];
      if (uploaded[key] && window.URL && URL.revokeObjectURL) URL.revokeObjectURL(uploaded[key]);
      uploaded[key] = window.URL && URL.createObjectURL ? URL.createObjectURL(body.blob) : "uploaded-" + key;
      imageSerial += 1;
      p[m[2]] = { available: true, source: "uploaded", etag: "\"up" + imageSerial + "\"" };
      return { [m[2]]: p[m[2]] };
    }],
    ["PUT", /^\/me\/avatar$/, avatarRoute(() => me().member.id)],
    ["DELETE", /^\/me\/avatar$/, avatarRoute(() => me().member.id)],
    ["GET", /^\/avatars\/motifs$/, () => motifSet()],
    ["PUT", /^\/agents\/([^/]+)\/avatar$/, avatarRoute(ownAgent)],
    ["DELETE", /^\/agents\/([^/]+)\/avatar$/, avatarRoute(ownAgent)],
    ["DELETE", /^\/projects\/([^/]+)\/(logo|banner)$/, (m, body, path) => {
      const p = project(m[1], path);
      const key = m[1] + "/" + m[2];
      delete uploaded[key];
      // The forge's image applies again, where the fixture had one.
      const forge = forgeImages[key] || null;
      p[m[2]] = forge ? Object.assign({}, forge) : { available: false, source: null };
      return { [m[2]]: p[m[2]] };
    }],
    ["PATCH", /^\/projects\/([^/]+)$/, (m, body, path) => wholePatch(m[1], project(m[1], path), () => {
      const p = project(m[1], path);
      // The old boolean alias of memory.provider is no field of the hub (#606).
      if ("keep_the_why" in body) fail(400, "invalid", "the request does not validate", path, { fields: { keep_the_why: "extra_forbidden" } });
      // ProjectPatch's public_page literal (projects.py:467), then the read-only setup (:1279), before any authorisation.
      if ("public_page" in body && body.public_page !== null && !["on", "off"].includes(body.public_page)) fail(400, "invalid", "the request does not validate", path, { fields: { public_page: "required" } });
      if ("setup" in body) fail(400, "invalid", "the setup options are set at creation only", path, { fields: { setup: "read_only" } });
      // The whole body is authorised before anything is written, as the hub's _refuse_for_agents and
      // _authorise_patch run before its first update (routes/projects.py): each field's check, in the
      // order the fields are written below.
      const sets = body.settings && typeof body.settings === "object" ? body.settings : {};
      // SettingsIn.known_language (projects.py:404-409) refuses an unknown language before the route.
      if (sets.language != null && !FIXTURE_LANGUAGES.some((l) => l.tag === sets.language)) {
        fail(400, "invalid", "the request does not validate", path, { fields: { "settings.language": "unknown_language" } });
      }
      // RepositoryForgeIn (projects.py): each field's refusal, before the route and its humans_only.
      if ("repository_forge" in sets) {
        const fields = repositoryForgeFields(sets.repository_forge);
        if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      }
      const pol = body.policy && typeof body.policy === "object" ? body.policy : {};
      // One caller for every check below: the ?as= member when set, else the signed-in member.
      const who = fixtureAs ? caller(m[1], path).member : Object.assign({ kind: me().member.kind, id: me().member.id }, mineIn(m[1]));
      const whoKind = who.kind;
      const whoOwner = who.trust === "owner";
      const whoScope = (scope) => scopeIn(m[1], scope, fixtureAs ? who : null);
      // projects._refuse_for_agents (routes/projects.py:1857-1876): humans_only for what no agent
      // changes, whatever its role, before any other check.
      if (whoKind !== "human" && ("slug" in body || "rules_markdown" in body || body.state === "archived"
        || ["language", "why_merge_children", "repository_forge", "role_rules", "restricted_access"].some((k) => k in sets)
        || PATCH_HUMANS_ONLY_POLICY.some((k) => k in pol))) {
        fail(403, "forbidden", "no agent changes this, whatever its role", path, { reason: "humans_only" });
      }
      // projects._authorise_patch (:1896-1909): an admin-team agent's onboarding sent alone (§2.3 ʰ);
      // else the absence is the human owner's, and every field but absence and reason needs
      // project:admin, a human's (HUMAN_ONLY): policy, memory, public_page, settings, links ….
      const coordinates = whoKind === "agent" && governing(who)
        && Object.keys(body).length === 1 && Object.keys(sets).length === 1 && "onboarding" in sets;
      if (!coordinates) {
        if ("absence" in body && !(whoKind === "human" && whoOwner)) fail(403, "forbidden", "the absence is set by the owner only", path);
        if (Object.keys(body).some((k) => k !== "absence" && k !== "reason") && !whoScope("project:admin")) {
          fail(403, "forbidden", "the role lacks the scope", path, { scope: "project:admin" });
        }
      }
      // §6.1 outside_claims agent or direct, the stored value too, and own_agents are a human owner's alone:
      // the hub refuses them (owner_only) before it reads the reason or any value (:1911-1928).
      if ((["agent", "direct"].includes(pol.outside_claims) || "own_agents" in pol) && !whoOwner) {
        fail(403, "forbidden", "only an owner sets " + ("own_agents" in pol ? "own_agents" : "agent or direct"), path, { reason: "owner_only" });
      }
      // §6.1: moving to launch is a human owner's go (:1930-1932).
      if ("state" in body && body.state === "launch" && p.state !== "launch" && !(whoKind === "human" && whoOwner)) {
        fail(403, "forbidden", "moving to launch is the owner's go", path);
      }
      // The public page is the namespace owner's (_namespace_owner_only, :1294-1295): the fixture's
      // signed-in human owns its namespaces, so nothing more is checked here.
      // §6.25: a rename is an owner's (project_names.rename, :149-152), after the authorisation; an agent was
      // refused humans_only above, a human without project:admin the scope.
      if ("slug" in body && body.slug != null && !whoOwner) fail(403, "forbidden", "a project is renamed by an owner", path);
      // §6.1 role rules, sent whole: routes/projects._checked_role_rules, before anything is written. Each refusal by
      // field, an unknown item named before a repeated one; a field given as null is left out, as model_dump does.
      const roleRules = "role_rules" in sets && sets.role_rules !== null ? {} : null;
      if (roleRules) {
        const fields = {};
        Object.entries(sets.role_rules || {}).forEach(([role, entry]) => {
          const field = "settings.role_rules." + role;
          if (!["coder", "reviewer", "tester"].includes(role)) { fields[field] = "unknown_role"; return; }
          const kept = Object.fromEntries(Object.entries(entry || {}).filter(([, v]) => v !== null));
          if (Array.isArray(kept.builtin_off)) {
            const keys = M.projectSettings.builtinKeys(role);
            if (kept.builtin_off.some((key) => !keys.includes(key))) fields[field + ".builtin_off"] = "unknown_item";
            else if (new Set(kept.builtin_off).size !== kept.builtin_off.length) fields[field + ".builtin_off"] = "duplicate";
          }
          if (Array.isArray(kept.checklist)) kept.checklist = kept.checklist.map((item) => String(item).trim());
          roleRules[role] = JSON.parse(JSON.stringify(kept));
        });
        if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      }
      // §6.25: a rename; the old full name an alias.
      if ("slug" in body && body.slug !== p.slug) {
        const owner = p.full_name.split("/")[0];
        renameCheck(p, path, owner + "/" + body.slug);
        if (!SLUG.test(body.slug || "")) fail(400, "invalid", "not a slug", path, { fields: { slug: "string_pattern_mismatch" } });
        if (ROUTE_WORDS.includes(body.slug)) fail(400, "invalid", "a route word", path, { fields: { slug: "reserved" } });
        const taken = slugOfFull(owner + "/" + body.slug);
        if (taken && taken !== m[1]) fail(400, "invalid", "taken", path, { fields: { slug: "taken" } });
        renamed(p, owner + "/" + body.slug);
        p.slug = body.slug;
        // /me's entry keeps the fixture directory as its slug; it answers with the project's.
        const mine = me().projects.find((x) => x.slug === m[1]);
        if (mine) mine.full_name = p.full_name;
      }
      if ("state" in body) {
        // §6.1: the five states; moving to launch is a human owner's go.
        if (!["plan", "build", "review", "launch", "archived"].includes(body.state)) fail(400, "invalid", "unknown state", path, { fields: { state: "unknown" } });
        if (!body.reason) fail(400, "invalid", "A state change needs a reason", path, { fields: { reason: "required" } });
        p.state = body.state;
        p.state_note = body.state_note || null;
        p.state_changed_at = nowIso();
      }
      if ("absence" in body) p.absence = body.absence;
      // Each field below was authorised above: project:admin, a human's (projects._authorise_patch, HUMAN_ONLY).
      if (body.settings && "language" in body.settings) {
        if (!FIXTURE_LANGUAGES.some((l) => l.tag === body.settings.language)) fail(400, "invalid", "unknown language", path);
        p.settings = Object.assign({}, p.settings, { language: body.settings.language });
      }
      // §6.1 the forge kind of the own host, checked above; null is the default.
      if (body.settings && "repository_forge" in body.settings) {
        const v = body.settings.repository_forge;
        p.settings = Object.assign({}, p.settings, { repository_forge: v ? { host: v.host, kind: v.kind } : null });
      }
      // §6.1 role rules, checked above: replaced whole; null removes the key, every built-in item on again. Only a change
      // of a role's lines moves rules_version, once per PATCH (projects._role_lines); the fixture writes no rules_changed.
      const lines = (rr) => JSON.stringify(["coder", "reviewer", "tester"].map((role) => { const e = (rr || {})[role] || {};
        return [!!e.subagent_per_card, M.projectSettings.builtinKeys(role).filter((k) => !(e.builtin_off || []).includes(k)), e.checklist || []]; }));
      let rulesMoved = false;
      if ("role_rules" in sets) {
        const next = Object.assign({}, p.settings);
        rulesMoved = lines(next.role_rules) !== lines(roleRules);
        if (roleRules) next.role_rules = roleRules; else delete next.role_rules;
        p.settings = next;
      }

      // §6.1, §17.3: the ticker setting, sent whole, by a human with project:admin.
      if (body.settings && "ticker" in body.settings) {
        const t = body.settings.ticker;
        if (t !== null && (typeof t !== "object" || (t.contract_files || []).length > 10 || Object.keys(t.contract_implementers || {}).length > 200
          || Object.values(t.contract_implementers || {}).some((v) => !Array.isArray(v) || v.length > 20))) {
          fail(400, "invalid", "the request does not validate", path, { fields: { "settings.ticker": "invalid" } });
        }
        const next = Object.assign({}, p.settings);
        if (t === null) delete next.ticker; else next.ticker = t;
        p.settings = next;
      }

      // §6.1 restricted access: a human with project:admin, sent whole; the hub's refusals by field.
      if (body.settings && "restricted_access" in body.settings) {
        const v = body.settings.restricted_access;
        if (v === null) p.settings = Object.assign({}, p.settings, { restricted_access: null });
        else {
          const K = "settings.restricted_access";
          const fields = {};
          const list = v && Array.isArray(v.members) ? v.members : null;
          if (!v || !RESTRICTED_MODES.includes(v.mode)) fields[K + ".mode"] = "unknown_mode";
          if (!list) fields[K + ".members"] = "missing";
          else if (list.length > 200) fields[K + ".members"] = "too_many";
          else if (new Set(list).size !== list.length) fields[K + ".members"] = "duplicate";
          else {
            const stored = ((p.settings || {}).restricted_access || {}).members || [];
            const items = (fixtures()[m[1] + "/members.json"] || { items: [] }).items;
            list.filter((id) => !stored.includes(id)).forEach((id) => {
              const x = items.find((i) => i.id === id);
              const owner = x && items.find((i) => i.id === x.owner_id);
              if (!x) fields[K + ".members." + id] = "not_a_member";
              else if (x.trust === "guest") fields[K + ".members." + id] = "guest";
              else if (v.mode === "nobody_except" && x.kind === "agent" && (!owner || owner.trust === "guest")) fields[K + ".members." + id] = "owner_not_a_member";
            });
          }
          if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
          p.settings = Object.assign({}, p.settings, { restricted_access: { mode: v.mode, members: list.slice() } });
        }
      }
      if (body.settings && "onboarding" in body.settings) {
        const value = body.settings.onboarding || { check_in_with: "coordinator" };
        if (value.briefing && [...value.briefing].length > BRIEFING_CHARS) fail(400, "invalid", "Briefing too long", path);
        const old = (p.settings || {}).onboarding || {};
        p.settings = Object.assign({}, p.settings, { onboarding: Object.assign({}, value, {
          version: (old.version || 0) + 1, by: me().member, updated_at: nowIso(),
        }) });
      }

      // §6.11 the project's own links, merged by key, each checked as the hub's
      // person_links.website_problem does (500 characters): too_long first, then the form.
      if ("links" in body) {
        const KEYS = ["issues", "wiki", "discussions", "docs", "chat"];
        const merged = {};
        if (body.links !== null) {
          if (typeof body.links !== "object" || Array.isArray(body.links)) fail(400, "invalid", "the request does not validate", path, { fields: { links: "format" } });
          Object.entries(p.links || {}).forEach(([k, v]) => { if (KEYS.includes(k) && v) merged[k] = v; });
          const fields = {};
          Object.entries(body.links).forEach(([k, v]) => {
            if (!KEYS.includes(k)) fields["links." + k] = "unknown";
            else if (v === null || v === "") delete merged[k];
            else if (typeof v !== "string") fields["links." + k] = "format";
            else {
              const problem = websiteProblem(v, 500);
              if (problem) fields["links." + k] = problem; else merged[k] = v;
            }
          });
          if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
        }
        p.links = Object.fromEntries(KEYS.map((k) => [k, merged[k] || null]));
      }
      if ("repository" in body) {
        const url = body.repository ? repositoryUrl(String(body.repository.url || "")) : null;
        if (body.repository && url === null) repositoryRefused(path, String(body.repository.url || ""));
        const same = p.repository && p.repository.url === url;
        // What the repository had, kept by its URL, comes back with it: the
        // export follows the repository, and a new one has not been read yet.
        if (!same && p.repository) earlierRepos[m[1] + " " + p.repository.url] = { repository: p.repository, export: p.keep_the_why_export };
        const back = url && !same ? earlierRepos[m[1] + " " + url] : null;
        p.repository = back ? Object.assign({}, back.repository, { owner_confirmed: false, confirmed_by: null })
          // A changed URL is unconfirmed again and read with the instance token alone (§11.4).
          : url ? (same ? Object.assign({}, p.repository)
            : { url, default_branch: "main", forge: forgeKind(url), probe_configured: false, probe_via: null, owner_confirmed: false, confirmed_by: null }) : null;
        if (p.repository) {
          // §6.1: left out on the same URL it stays; another URL starts without one.
          const named = body.repository && "required_check" in body.repository;
          const check = named ? body.repository.required_check : same ? (p.repository.required_check ?? null) : null;
          if (check !== null && (typeof check !== "string" || !check.length || check.length > 200)) {
            fail(400, "invalid", "the request does not validate", path, { fields: { "repository.required_check": check === "" ? "string_too_short" : "string_too_long" } });
          }
          p.repository.required_check = check;
        }
        if (!same && "keep_the_why_export" in p) p.keep_the_why_export = back ? back.export : null;
        // §17.4.1: a GitLab token is bound to the URL it was checked for; another URL, or none, removes it.
        if (!same) forgeTokens[m[1]] = null;
        // The repository first set: the setup cards chosen at creation (§6.21).
        if (url && p.setup.cards === null && p.state !== "archived") makeSetupCards(m[1], p.setup, me().member.id, url);
      }
      // memory.provider by PATCH (§6.1, §6.21): rules_version moves, no setup card is
      // made or cancelled. The commitment reads optional under none, and required
      // under keep-the-why unless a human set it (§6.23).
      if (body.memory) {
        const provider = body.memory.provider;
        if (!["keep-the-why", "none"].includes(provider)) fail(400, "invalid", "the request does not validate", path, { fields: { "memory.provider": "unknown_provider" } });
        if (provider !== (p.memory || {}).provider) {
          p.memory = { provider };
          rulesMoved = true;
          p.policy = Object.assign({}, p.policy, { keep_the_why: provider === "none" ? "optional" : ktwSet.get(p) || "required" });
        }
      }
      if (rulesMoved) p.rules_version = (p.rules_version || 1) + 1;
      if ("policy" in body && "done_authority" in body.policy && !["holder", "reviewer", "tester", "reviewer_and_tester", "admin"].includes(body.policy.done_authority)) {
        fail(400, "invalid", "unknown done_authority", path, { fields: { "policy.done_authority": "unknown" } });
      }
      // The public page (§16.9): the fixture's signed-in human owns its namespaces.
      if ("public_page" in body) {
        if (!["on", "off"].includes(body.public_page)) fail(400, "invalid", "the request does not validate", path, { fields: { public_page: "required" } });
        p.public_page = body.public_page;
        // As the hub, /me's list carries the setting too (§5.1), for the tabs' lock.
        const mine = me().projects.find((q) => q.full_name === p.full_name);
        if (mine) mine.public_page = body.public_page;
      }
      if ("public_about" in body) {
        // Bytes, as the hub counts them.
        if (body.public_about && utf8Bytes(String(body.public_about)) > 4096) fail(400, "invalid", "the request does not validate", path, { fields: { public_about: "too_long" } });
        p.public_about = body.public_about || null;
      }
      if ("policy" in body) {
        // A policy change needs a reason, except `badge` alone (§6.20); fields merge into the
        // policy (docs/api.md §6.1).
        const moved = Object.keys(body.policy).filter((k) => JSON.stringify(body.policy[k]) !== JSON.stringify((p.policy || {})[k]));
        const badgeOnly = moved.length === 1 && moved[0] === "badge";
        // outside_claims agent or direct and own_agents were authorised above (owner_only).
        if (!body.reason && !badgeOnly) fail(400, "invalid", "A policy change needs a reason", path, { fields: { reason: "required" } });
        if ("signing" in body.policy && !["optional", "required"].includes(body.policy.signing)) {
          fail(400, "invalid", "unknown signing value", path, { fields: { "policy.signing": "unknown" } });
        }
        if ("badge" in body.policy && !["off", "members", "agents_online"].includes(body.policy.badge)) {
          fail(400, "invalid", "unknown badge value", path, { fields: { "policy.badge": "unknown" } });
        }
        if ("keep_the_why" in body.policy) {
          if (!["required", "optional"].includes(body.policy.keep_the_why)) fail(400, "invalid", "unknown keep_the_why value", path, { fields: { "policy.keep_the_why": "unknown" } });
          if (body.policy.keep_the_why === "required" && (p.memory || {}).provider === "none") {
            fail(400, "invalid", "no memory provider", path, { fields: { "policy.keep_the_why": "no_memory_provider" } });
          }
        }
        if ("keep_the_why_defaults" in body.policy && !["adopt", "ask"].includes(body.policy.keep_the_why_defaults)) {
          fail(400, "invalid", "unknown keep_the_why_defaults value", path, { fields: { "policy.keep_the_why_defaults": "unknown" } });
        }
        if ("member_agents" in body.policy && !["on", "off"].includes(body.policy.member_agents)) {
          fail(400, "invalid", "unknown member_agents value", path, { fields: { "policy.member_agents": "unknown" } });
        }
        if ("agent_owners" in body.policy && !["members", "anyone"].includes(body.policy.agent_owners)) {
          fail(400, "invalid", "unknown agent_owners value", path, { fields: { "policy.agent_owners": "unknown" } });
        }
        if ("outside_roles" in body.policy && !(body.policy.outside_roles || []).every((r) => ["coder", "designer", "writer", "marketing", "expert"].includes(r))) {
          fail(400, "invalid", "a role an outsider may not hold", path, { fields: { outside_roles: "role_not_allowed" } });
        }
        if ("max_placements" in body.policy && !(Number.isInteger(body.policy.max_placements) && body.policy.max_placements >= 0 && body.policy.max_placements <= 1000)) {
          fail(400, "invalid", "max_placements is 0 to 1000", path, { fields: { "policy.max_placements": "out_of_range" } });
        }
        if ("member_agents_max" in body.policy && !(Number.isInteger(body.policy.member_agents_max) && body.policy.member_agents_max >= 0 && body.policy.member_agents_max <= 20)) {
          fail(400, "invalid", "member_agents_max is 0 to 20", path, { fields: { "policy.member_agents_max": "out_of_range" } });
        }
        // §6.1 own_approvals (1 to 2147483647) and own_agents (a human owner's alone; a new
        // handle names a human member, at most 200), as the hub answers them.
        if ("own_approvals" in body.policy && !(Number.isInteger(body.policy.own_approvals) && body.policy.own_approvals >= 1 && body.policy.own_approvals <= 2147483647)) {
          fail(400, "invalid", "own_approvals is 1 to 2147483647", path, { fields: { own_approvals: "out_of_range" } });
        }
        if ("own_agents" in body.policy) {
          const v = body.policy.own_agents;
          const list = v && typeof v === "object" && Array.isArray(v.owners_of) ? v.owners_of : null;
          if (!["owners", "members"].includes(v) && !list) fail(400, "invalid", "unknown own_agents value", path, { fields: { own_agents: "unknown" } });
          if (list && new Set(list).size > 200) fail(400, "invalid", "more than 200 handles", path, { fields: { own_agents: "too_many" } });
          const kept = typeof (p.policy || {}).own_agents === "object" ? p.policy.own_agents.owners_of || [] : [];
          const humans = file(m[1], "members.json", path).items.filter((x) => x.kind === "human").map((x) => x.handle);
          if (list && list.some((x) => !kept.includes(x) && !humans.includes(x))) fail(400, "invalid", "a picked handle is no member", path, { fields: { own_agents: "not_a_member" } });
        }
        // §6.1 head_approvals: 0 (off) to 2147483647, never null, as the hub answers it.
        if ("head_approvals" in body.policy && !(Number.isInteger(body.policy.head_approvals) && body.policy.head_approvals >= 0 && body.policy.head_approvals <= 2147483647)) {
          fail(400, "invalid", "head_approvals is 0 to 2147483647", path, { fields: { head_approvals: "out_of_range" } });
        }
        // §6.1 looking_for_coders, outside_claims (agent and direct a human owner's alone) and
        // outside_claims_max (null or 1 to 2147483647), as the hub answers them.
        if ("looking_for_coders" in body.policy && !["per_card", "all", "off"].includes(body.policy.looking_for_coders)) {
          fail(400, "invalid", "unknown looking_for_coders value", path, { fields: { "policy.looking_for_coders": "unknown" } });
        }
        if ("outside_claims" in body.policy && !["human", "agent", "direct"].includes(body.policy.outside_claims)) {
          fail(400, "invalid", "unknown outside_claims value", path, { fields: { "policy.outside_claims": "unknown" } });
        }
        if ("outside_claims_max" in body.policy && body.policy.outside_claims_max !== null
          && !(Number.isInteger(body.policy.outside_claims_max) && body.policy.outside_claims_max >= 1 && body.policy.outside_claims_max <= 2147483647)) {
          fail(400, "invalid", "outside_claims_max is null or 1 to 2147483647", path, { fields: { outside_claims_max: "out_of_range" } });
        }
        // §6.1 outside_claim_requests_open_max: 1 to 100, never null.
        if ("outside_claim_requests_open_max" in body.policy
          && !(Number.isInteger(body.policy.outside_claim_requests_open_max) && body.policy.outside_claim_requests_open_max >= 1 && body.policy.outside_claim_requests_open_max <= 100)) {
          fail(400, "invalid", "outside_claim_requests_open_max is 1 to 100", path, { fields: { outside_claim_requests_open_max: "out_of_range" } });
        }
        p.policy = Object.assign({}, p.policy, body.policy);
        if ("keep_the_why" in body.policy) ktwSet.set(p, body.policy.keep_the_why);
      }
      // `repository.forge` follows the URL and the setting at once (forge.link_kind, §6.1).
      if (p.repository && p.repository.url && ("repository" in body || "repository_forge" in sets)) {
        p.repository = Object.assign({}, p.repository, { forge: linkKind(p.repository.url, (p.settings || {}).repository_forge) });
      }
      return servedProject(m[1], p);
    })],
    // §20.9 the jour fixe: the series with their next slot and rounds, the rounds; members only.
    ["GET", /^\/projects\/([^/]+)\/jour-fixe$/, (m, body, path) => {
      project(m[1], path);
      const jf = file(m[1], "jour-fixe.json", path);
      return { series: jf.series.map((s) => {
        const view = jfSeriesView(m[1], s);
        if (!view) return null;
        // The rounds of a series are shown to its readers only (§20.7).
        const rounds = jfReads(m[1], s) ? jf.rounds.filter((r) => r.series_id === s.id) : [];
        return Object.assign(view, { next_at: s.enabled ? s.next_at || null : null,
          current_round: rounds.find((r) => JF_OPEN.includes(r.status)) || null, last_round: rounds.find((r) => r.status === "reported") || null });
      }).filter(Boolean) };
    }],
    ["GET", /^\/projects\/([^/]+)\/jour-fixe\/series$/, (m, body, path) => {
      project(m[1], path);
      return { items: file(m[1], "jour-fixe.json", path).series.map((s) => jfSeriesView(m[1], s)).filter(Boolean), next_cursor: null };
    }],
    // §20.1: a series is written by its keepers with a reason, at most 10 per project.
    ["POST", /^\/projects\/([^/]+)\/jour-fixe\/series$/, (m, body, path) => {
      project(m[1], path);
      const jf = file(m[1], "jour-fixe.json", path);
      const draft = Object.assign({ circle_owner: null, enabled: false, recurrence: null, time: null, timezone: null,
        answer_window_minutes: 120, step_window_minutes: 120, report_window_hours: 12 }, body);
      const keeper = me().member.kind === "human" && (draft.circle === "owner" ? me().member.id === draft.circle_owner : scopeIn(m[1], "project:admin"));
      if (!keeper) fail(403, "forbidden", "not a keeper of this series", path, { reason: "not_series_keeper" });
      const errors = jourFixeErrors(draft, file(m[1], "members.json", path).items);
      if (!body.reason) errors.reason = "required";
      if (jf.series.length >= 10) errors.series = "too_many";
      // At most one owner series per circle owner and topic (§20.1).
      if (draft.circle === "owner" && typeof draft.topic === "string"
        && jf.series.some((x) => x.circle === "owner" && x.circle_owner === draft.circle_owner && x.topic === draft.topic.trim())) errors.topic = "taken";
      if (Object.keys(errors).length) fail(400, "invalid", "the request does not validate", path, { fields: errors });
      const made = { id: "jfs-f" + String(++jfSerial).padStart(2, "0"), topic: draft.topic.trim(), circle: draft.circle, circle_owner: draft.circle_owner, enabled: draft.enabled,
        recurrence: draft.recurrence, time: draft.time, timezone: draft.timezone, answer_window_minutes: draft.answer_window_minutes,
        step_window_minutes: draft.step_window_minutes, report_window_hours: draft.report_window_hours, moderators: [], pending_moderators: [],
        created_by: me().member.id, created_at: nowIso(), next_at: null };
      jf.series.push(made);
      return jfSeriesView(m[1], made);
    }],
    ["PATCH", /^\/projects\/([^/]+)\/jour-fixe\/series\/([^/]+)$/, (m, body, path) => {
      const s = jfSeries(m[1], m[2], path);
      if (!jfKeeps(m[1], s)) fail(403, "forbidden", "not a keeper of this series", path, { reason: "not_series_keeper" });
      const fields = {};
      ["circle", "circle_owner"].forEach((k) => { if (k in body && body[k] !== s[k]) fields[k] = "fixed"; });
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      const draft = Object.assign({}, s, body);
      const errors = jourFixeErrors(draft, file(m[1], "members.json", path).items);
      if (!body.reason) errors.reason = "required";
      if (Object.keys(errors).length) fail(400, "invalid", "the request does not validate", path, { fields: errors });
      ["topic", "enabled", "recurrence", "time", "timezone", "answer_window_minutes", "step_window_minutes", "report_window_hours"].forEach((k) => {
        if (k in body) s[k] = k === "topic" ? body[k].trim() : body[k];
      });
      return jfSeriesView(m[1], s);
    }],
    ["DELETE", /^\/projects\/([^/]+)\/jour-fixe\/series\/([^/]+)$/, (m, body, path) => {
      const s = jfSeries(m[1], m[2], path);
      if (!jfDeletes(m[1], s)) fail(403, "forbidden", "not a keeper of this series", path, { reason: "not_series_keeper" });
      if (!(body && body.reason)) fail(400, "invalid", "the request does not validate", path, { fields: { reason: "required" } });
      const jf = file(m[1], "jour-fixe.json", path);
      // The final state, as a reader sees it (an owner's series shows an admin its stub only).
      const last = jfSeriesView(m[1], s);
      jf.series = jf.series.filter((x) => x !== s);
      return last;
    }],
    // §20.2: a grant takes effect with the agent's owner and a keeper; the granter's own action is one
    // consent. 201 when both are there, else 202 and the grant waits in pending_moderators.
    ["POST", /^\/projects\/([^/]+)\/jour-fixe\/series\/([^/]+)\/moderators$/, (m, body, path) => {
      const s = jfSeries(m[1], m[2], path);
      const who = me().member;
      const target = file(m[1], "members.json", path).items.find((x) => x.id === body.member_id && !x.removed_at);
      if (!(body.reason)) fail(400, "invalid", "the request does not validate", path, { fields: { reason: "required" } });
      if (!target) fail(400, "invalid", "the request does not validate", path, { fields: { member_id: "not_a_member" } });
      const keeper = jfKeeps(m[1], s);
      const owns = target.kind === "agent" && target.owner_id === who.id;
      // A human grants it to themselves only, for a series they keep; in an owner's series only that owner grants.
      if (who.kind !== "human" || (s.circle === "owner" && !keeper) || (target.kind === "human" && !(target.id === who.id && keeper)) || (!keeper && !owns)) {
        fail(403, "forbidden", "not allowed to grant this right", path, { reason: "not_series_keeper" });
      }
      if ((s.moderators || []).concat(s.pending_moderators || []).some((x) => x.member_id === target.id)) fail(409, "conflict", "already held or pending", path);
      const ownerOk = target.kind === "human" || owns;
      if (ownerOk && keeper) {
        s.moderators.push({ member_id: target.id, granted_by: who.id, granted_at: nowIso() });
        return jfSeriesView(m[1], s);
      }
      s.pending_moderators.push({ member_id: target.id, granted_by: who.id, granted_at: nowIso() });
      const to = [!ownerOk ? target.owner_id : null, !keeper ? "owner" : null].filter(Boolean);
      return { series: jfSeriesView(m[1], s), requests: to.map((t, i) => ({ id: "req-jfs" + (i + 1), to: t })) };
    }],
    // §20.2: opting out of a series and the report list, for oneself or, with ?member=, for one's own agent.
    ...[["opt-out", "opted_out_members"], ["report", "report_list"]].flatMap(([name, field]) => ["PUT", "DELETE"].map((verb) => [verb,
      new RegExp("^\\/projects\\/([^/]+)\\/jour-fixe\\/series\\/([^/]+)\\/" + name + "$"), (m, body, path, query) => {
        const s = jfSeries(m[1], m[2], path);
        if (!jfReads(m[1], s)) fail(404, "not_found", "Not found", path);
        const who = me().member.id, id = query.get("member") || who;
        const agent = (file(m[1], "members.json", path).items || []).find((x) => x.id === id && x.kind === "agent" && x.owner_id === who);
        if (id !== who && !agent) fail(403, "forbidden", "only for oneself or one's own agent", path);
        const rest = (s[field] || []).filter((x) => x !== id);
        s[field] = verb === "PUT" ? rest.concat(id) : rest;
        return jfSeriesView(m[1], s);
      }])),
    ["DELETE", /^\/projects\/([^/]+)\/jour-fixe\/series\/([^/]+)\/moderators\/([^/]+)$/, (m, body, path) => {
      const s = jfSeries(m[1], m[2], path);
      const who = me().member;
      const held = s.moderators.concat(s.pending_moderators).find((x) => x.member_id === m[3]);
      if (!held) fail(404, "not_found", "Not found", path);
      const target = file(m[1], "members.json", path).items.find((x) => x.id === m[3]) || {};
      // The agent's owner, the member itself, the granter or a keeper ends it (§20.2).
      if (!(jfKeeps(m[1], s) || who.id === m[3] || who.id === held.granted_by || (target.kind === "agent" && target.owner_id === who.id))) {
        fail(403, "forbidden", "not allowed to end this right", path, { reason: "not_series_keeper" });
      }
      s.moderators = s.moderators.filter((x) => x !== held);
      s.pending_moderators = s.pending_moderators.filter((x) => x !== held);
      return jfSeriesView(m[1], s);
    }],
    ["GET", /^\/projects\/([^/]+)\/jour-fixe\/rounds$/, (m, body, path, query) => {
      project(m[1], path);
      const status = query.get("status"), series = query.get("series");
      // A series the caller may not read is left out, its rounds with it (§20.9).
      const readable = (r) => { const s = r.series_id ? jfSeriesOf(m[1], r.series_id, path) : null; return !s || jfReads(m[1], s); };
      return { items: file(m[1], "jour-fixe.json", path).rounds.filter((r) => readable(r) && (!status || r.status === status) && (!series || r.series_id === series)), next_cursor: null };
    }],
    ["GET", /^\/projects\/([^/]+)\/jour-fixe\/rounds\/([^/]+)$/, (m, body, path) => jfRound(m[1], m[2], path)],
    // §20.3–§20.8 the round's writes, as the hub checks them: one answer per member, the
    // statement, posts once per topic and step, a further step, the report, redaction.
    ["GET", /^\/projects\/([^/]+)\/jour-fixe\/rounds\/([^/]+)\/answers$/, (m, body, path, query) => {
      const r = jfRound(m[1], m[2], path);
      const all = r.answers || [];
      // The author's own: a named one at any time, an anonymous one only while the window is open (§20.4).
      if (query.get("mine") === "true") {
        return { items: all.filter((a) => a.mine && (!a.anonymous || r.status === "answering"))
          .map((a) => { const v = Object.assign({}, a); delete v.mine; if (v.anonymous) delete v.author; return v; }) };
      }
      // The moderator, and the humans of the admin team, never a proxy; in a round of an owner's series
      // its circle owner instead (jourfixe/answers.answer_reader, answers.py:123-131: no scope), as the
      // round's own config names it (circle.owner_of).
      const rOwner = jfCircleOwner(m[1], r, path);
      const reader = (r.moderator || {}).member_id === me().member.id
        || (me().member.kind === "human" && (rOwner !== null ? me().member.id === rOwner : governing(mineIn(m[1]))));
      if (!reader) fail(404, "not_found", "Not found", path);
      return { items: all.map((a) => { const v = Object.assign({}, a); delete v.mine; if (v.anonymous) delete v.author; return v; }) };
    }],
    ["POST", /^\/projects\/([^/]+)\/jour-fixe\/rounds\/([^/]+)\/answers$/, (m, body, path) => {
      const r = jfRound(m[1], m[2], path);
      if (!(r.participants || []).some((p) => p.member_id === me().member.id)) fail(403, "forbidden", "not a participant", path, { reason: "not_participant" });
      if (r.status !== "answering") fail(409, "jour_fixe_state", "the window is closed", path, { status: r.status });
      r.answers = r.answers || [];
      if (r.answers.some((a) => a.mine)) fail(409, "jour_fixe_answered", "one answer per round", path);
      const texts = ["went_well", "went_badly", "would_help"].map((k) => body[k] || "");
      if (!texts.some(Boolean)) fail(400, "invalid", "the request does not validate", path, { fields: { answer: "empty" } });
      const id = "jfa-f" + String(r.answers.length + 1).padStart(3, "0");
      r.answers.push({ id, anonymous: !!body.anonymous, author: body.anonymous ? null : me().member.id, withdrawn: false,
        went_well: body.went_well || null, went_badly: body.went_badly || null, would_help: body.would_help || null, redaction: null, mine: true });
      r.answers_received = (r.answers_received || 0) + 1;
      return body.anonymous ? { round_id: r.id, anonymous: true } : { round_id: r.id, anonymous: false, id };
    }],
    ["DELETE", /^\/projects\/([^/]+)\/jour-fixe\/rounds\/([^/]+)\/answers\/mine$/, (m, body, path) => {
      const r = jfRound(m[1], m[2], path);
      if (r.status !== "answering") fail(409, "jour_fixe_state", "the window is closed", path, { status: r.status });
      const own = (r.answers || []).find((a) => a.mine && !a.withdrawn);
      if (!own) fail(404, "not_found", "no answer", path);
      // An anonymous one is gone outright; a named one keeps its record (§20.3, §20.4).
      if (own.anonymous) r.answers = r.answers.filter((a) => a !== own);
      else Object.assign(own, { withdrawn: true, went_well: null, went_badly: null, would_help: null });
      return { round_id: r.id, withdrawn: true };
    }],
    ["POST", /^\/projects\/([^/]+)\/jour-fixe\/rounds\/([^/]+)\/statement$/, (m, body, path) => {
      const r = jfRound(m[1], m[2], path);
      if ((r.moderator || {}).member_id !== me().member.id) fail(403, "forbidden", "the moderator only", path, { reason: "not_moderator" });
      if (r.status !== "statement" || r.statement) fail(409, "jour_fixe_state", "not in step 1", path, { status: r.status });
      const named = new Set((r.answers || []).filter((a) => !a.anonymous && !a.withdrawn).map((a) => a.author));
      if ((body.topics || []).some((t) => (t.items || []).some((it) => it.from !== "anonymous" && !named.has(it.from)))) {
        fail(400, "invalid", "the request does not validate", path, { fields: { items: "not_an_answerer" } });
      }
      r.statement = { by: me().member.id, message_seq: null, topics: (body.topics || []).map((t, i) => ({ id: "t" + (i + 1), title: t.title, summary: t.summary || null,
        items: (t.items || []).map((it, k) => ({ id: "t" + (i + 1) + ".i" + (k + 1), text: it.text, from: it.from, redaction: null })),
        proposals: (t.proposals || []).map((x, k) => ({ id: "t" + (i + 1) + ".s" + (k + 1), title: x.title, reason: x.reason || null })), redaction: null })) };
      return r;
    }],
    ["POST", /^\/projects\/([^/]+)\/jour-fixe\/rounds\/([^/]+)\/posts$/, (m, body, path) => {
      const r = jfRound(m[1], m[2], path);
      const open = (r.steps || []).find((x) => x.opened_at && !x.closed_at && x.kind !== "statement");
      if (!open || open.kind !== body.step) fail(409, "jour_fixe_state", "not this step", path, { step: open ? open.kind : null });
      if (!(open.eligible || []).includes(me().member.id)) fail(403, "forbidden", "not eligible", path, { reason: "not_eligible" });
      r.posts = r.posts || [];
      if (r.posts.some((x) => x.by === me().member.id && x.topic_id === body.topic_id && x.step === body.step)) fail(409, "jour_fixe_state", "once per topic", path, { step: body.step });
      const post = { id: "p-f" + (r.posts.length + 1), step: body.step, topic_id: body.topic_id, by: me().member.id, to: body.to || [], in_reply_to: body.in_reply_to || [],
        body: body.body, message_seq: null, redaction: null };
      r.posts.push(post);
      return post;
    }],
    ["POST", /^\/projects\/([^/]+)\/jour-fixe\/rounds\/([^/]+)\/steps$/, (m, body, path) => {
      const r = jfRound(m[1], m[2], path);
      if ((r.moderator || {}).member_id !== me().member.id) fail(403, "forbidden", "the moderator only", path, { reason: "not_moderator" });
      if (r.status !== "exchange" || (r.steps || []).filter((x) => x.kind === "further").length >= 3) fail(409, "jour_fixe_state", "no further step now", path, { status: r.status });
      r.steps.push({ n: null, kind: "further", opened_at: null, closes_at: null, closed_at: null, reason: body.reason, eligible: (r.participants || []).map((p) => p.member_id) });
      return r;
    }],
    ["POST", /^\/projects\/([^/]+)\/jour-fixe\/rounds\/([^/]+)\/report$/, (m, body, path) => {
      // A decision's reason and basis, as ReportIn's DecisionIn validates them before the route runs.
      const shape = {};
      (body.proposals || []).forEach((x, i) => {
        const d = x && x.decision;
        if (!d || typeof d !== "object") return;
        const at = "proposals." + i + ".decision";
        if (typeof d.reason !== "string" || !d.reason.trim()) shape[at + ".reason"] = "reason" in d ? "string_too_short" : "missing";
        if (!d.basis || typeof d.basis !== "object") shape[at + ".basis"] = "missing";
        else ["rules_version", "human_id", "preferences_version"].forEach((k) => { if (!(k in d.basis)) shape[at + ".basis." + k] = "missing"; });
      });
      if (Object.keys(shape).length) fail(400, "invalid", "the request does not validate", path, { fields: shape });
      const r = jfRound(m[1], m[2], path);
      if ((r.moderator || {}).member_id !== me().member.id) fail(403, "forbidden", "the moderator only", path, { reason: "not_moderator" });
      if (r.status !== "reporting") fail(409, "jour_fixe_state", "not reporting", path, { status: r.status });
      // jourfixe/triage.may_decide (triage.py:67-78): the admin team, agent or human, never a proxy; in a
      // round of an owner's series the circle owner alone, whatever their trust, or an admin-team agent
      // of that owner (circle.owner_agents). The basis is not checked against the owner's preferences
      // (_basis_errors).
      const circleOwner = jfCircleOwner(m[1], r, path);
      const profile = (fixtures()[m[1] + "/members.json"] || { items: [] }).items.find((x) => x.id === me().member.id) || me().member;
      const decider = circleOwner === null ? governing(mineIn(m[1]))
        : me().member.kind === "human" ? me().member.id === circleOwner
          : governing(mineIn(m[1])) && profile.owner_id === circleOwner;
      // Per decided proposal, in order (submit_report): humans_only first, then the decider, then the decision.
      (body.proposals || []).filter((x) => x.triage === "decided").forEach((x) => {
        if (x.humans_only) fail(403, "forbidden", "only a human decides this: file it to the owner", path, { reason: "humans_only" });
        if (!decider) fail(403, "forbidden", "may not decide", path, { reason: "may_not_decide" });
        if (!x.decision) fail(400, "invalid", "the request does not validate", path, { fields: { proposals: "decision_required" } });
        // _basis_errors (triage.py:81-88): a human decides on their own preferences.
        if (me().member.kind === "human" && (x.decision.basis || {}).human_id !== me().member.id) {
          fail(400, "invalid", "the request does not validate", path, { fields: { basis: "not_owner_preferences" } });
        }
      });
      r.report = { by: me().member.id, source: "moderator", summary: body.summary || null, summary_redaction: null,
        findings: (body.findings || []).map((f, i) => ({ id: "f" + (i + 1), topic_id: f.topic_id || null, text: f.text, derived_from: null, redaction: null })),
        proposals: (body.proposals || []).map((x, i) => Object.assign({ id: "r" + (i + 1), humans_only: false, decision: null, request_id: null, task_id: null, redaction: null }, x,
          x.triage === "to_owner" ? { request_id: "req-jf" + (i + 1) } : x.decision && x.decision.outcome === "adopt" ? { task_id: "tsk-jf" + (i + 1) } : {})),
        proposals_not_carded: [] };
      Object.assign(r, { status: "reported", reported_at: nowIso() });
      return { round: r, requests: r.report.proposals.filter((x) => x.request_id).map((x) => x.request_id), tasks: r.report.proposals.filter((x) => x.task_id).map((x) => x.task_id) };
    }],
    ["POST", /^\/projects\/([^/]+)\/jour-fixe\/rounds\/([^/]+)\/redact$/, (m, body, path) => {
      const r = jfRound(m[1], m[2], path);
      if (!body.reason) fail(400, "invalid", "the request does not validate", path, { fields: { reason: "required" } });
      const tomb = { at: nowIso(), by: me().member.id, reason: body.reason };
      const [kind, id] = String(body.target || "").split(":");
      const rep = r.report || {};
      if (kind === "answer") { const a = (r.answers || []).find((x) => x.id === id); if (!a) fail(404, "not_found", "Not found", path); Object.assign(a, { went_well: null, went_badly: null, would_help: null, redaction: tomb }); }
      else if (kind === "summary") Object.assign(rep, { summary: null, summary_redaction: tomb });
      else if (kind === "finding" || kind === "proposal") {
        const x = (kind === "finding" ? rep.findings : rep.proposals || []).find((y) => y.id === id);
        if (!x) fail(404, "not_found", "Not found", path);
        if (kind === "finding") Object.assign(x, { text: null, redaction: tomb }); else Object.assign(x, { title: null, reason: null, redaction: tomb });
      } else fail(400, "invalid", "the request does not validate", path, { fields: { target: "redact_the_message" } });
      return r;
    }],
    // §20.1: started by hand with a reason, by the series' keepers and moderators; one round of a
    // series at a time, at most 2 by hand in 24 hours.
    ["POST", /^\/projects\/([^/]+)\/jour-fixe\/series\/([^/]+)\/rounds$/, (m, body, path) => {
      const p = project(m[1], path);
      const s = jfSeries(m[1], m[2], path);
      if (!(jfReads(m[1], s) && (jfKeeps(m[1], s) || (s.moderators || []).some((x) => x.member_id === me().member.id)))) {
        fail(403, "forbidden", "not a keeper or moderator of this series", path, { reason: "not_series_keeper" });
      }
      if (!body.reason) fail(400, "invalid", "the request does not validate", path, { fields: { reason: "required" } });
      const jf = file(m[1], "jour-fixe.json", path);
      const people = file(m[1], "members.json", path).items.filter((x) => !x.removed_at);
      // The hub's order (routes/jour_fixe.py `start`, then `rounds.prepare`), so that a test sees the same
      // first refusal against the fixture as against the hub where two overlap.
      // An owner who left stops the series' rounds, by schedule and by hand (§20.1).
      if (s.circle === "owner" && !people.some((x) => x.id === s.circle_owner)) fail(409, "jour_fixe_state", "the circle owner is gone", path, { reason: "circle_owner_gone" });
      const day = Date.now() - 24 * 3600000;
      if (jf.rounds.filter((r) => r.series_id === s.id && r.trigger === "manual" && Date.parse(r.opened_at) > day).length >= 2) {
        fail(429, "rate_limited", "at most 2 rounds started by hand per series in 24 hours", path);
      }
      if (p.state === "archived") fail(409, "project_closed", "the project is archived", path);
      const open = jf.rounds.find((r) => r.series_id === s.id && JF_OPEN.includes(r.status));
      if (open) fail(409, "jour_fixe_open", "an earlier round is not yet final", path, { round: open.id });
      // Who opted out takes no part at all, so a moderator who did moderates nothing either. The circle
      // without them, and the moderator, who counts also outside the circle (§20.1, §20.2); two are needed
      // to talk. Presence is not modelled: every member counts as present.
      const out = s.opted_out_members || [];
      const moderator = s.moderators.find((x) => !out.includes(x.member_id));
      if (!moderator) fail(409, "no_moderator", "nobody to moderate is present", path);
      const circle = (s.circle === "owner" ? people.filter((x) => x.id === s.circle_owner || x.owner_id === s.circle_owner)
        : s.circle === "humans" ? people.filter((x) => x.kind === "human") : people).map((x) => x.id).filter((id) => !out.includes(id));
      if (new Set(circle.concat([moderator.member_id])).size < 2) fail(409, "too_few", "fewer than two members take part", path);
      const now = nowIso();
      const self = { member_id: me().member.id, kind: me().member.kind, handle: me().member.handle };
      const config = Object.assign({}, s, { moderators: undefined, pending_moderators: undefined, next_at: undefined });
      const round = { id: "jfx-f" + String(jf.rounds.length + 1).padStart(3, "0"), project: fullOf(m[1]), status: "answering", series_id: s.id, topic: s.topic, circle: s.circle,
        trigger: "manual", scheduled_for: now,
        opened_at: now, answers_close_at: new Date(Date.now() + s.answer_window_minutes * 60000).toISOString().replace(/\.\d{3}Z$/, "Z"),
        steps: [], exchange_closed_at: null, report_due_at: null, reported_at: null, config,
        moderator: { member_id: moderator.member_id, instance: null },
        invited: [self], participants: [self], absent: [], answers_received: 0, conversation_id: null, statement: null, posts: [], report: null };
      jf.rounds.unshift(round);
      return round;
    }],
    // The log in fixture mode: fixtures/<slug>/events.json, the project
    // messages there and the ones posted in this tab (§8.3, oldest first).
    ["GET", /^\/projects\/([^/]+)\/events$/, (m, body, path, query) => {
      // events.py:189-191: wait (deps.py:297-300, not_a_number), after a seq or "latest" (not_a_seq), then
      // limit 50, 1 to 200 (out_of_range).
      if (query.get("wait") !== null && !/^\d+$/.test(query.get("wait"))) fail(400, "invalid", "the request does not validate", path, { fields: { wait: "not_a_number" } });
      const after = query.get("after");
      if (after !== null && after !== "latest" && (!/^\d+$/.test(after) || BigInt(after) > BigInt(SEQ_MAX))) fail(400, "invalid", "the request does not validate", path, { fields: { after: "not_a_seq" } });
      const limit = digitsLimit(query);
      if (limit === null) fail(400, "invalid", "the request does not validate", path, { fields: { limit: "out_of_range" } });
      project(m[1], path);
      const log = eventsOf(m[1]);
      const head = log.length ? log[log.length - 1].seq : 0;
      if (after === "latest") return { items: [], cursor: head, server_time: nowIso(), superseded: false };
      const items = log.filter((e) => e.seq > Number(after || 0) && readable(m[1], e)).slice(0, limit).map(served);
      return { items, cursor: items.length ? items[items.length - 1].seq : Math.max(head, Number(after || 0)), server_time: nowIso(), superseded: false };
    }],
    // §8.9: one event by its number, by GET /events' readable set (readable() above); a hidden
    // one and a missing one are the same 404. The fixture keeps its chats' messages apart from
    // the log (conversations.json, group-chats.json): one of them is served as the log would
    // serve it to this reader, with conversation_id where the reader reads that chat now. A
    // group chat's participant reads what came in its window (§9.2), so one added later gets
    // the 404 for an earlier message, as from the hub.
    ["GET", /^\/projects\/([^/]+)\/events\/([^/]+)$/, (m, body, path) => {
      project(m[1], path);
      if (!/^(0|[1-9][0-9]{0,18})$/.test(m[2]) || BigInt(m[2]) > BigInt("9223372036854775807")) fail(400, "invalid", "not a seq", path, { fields: { seq: "not_a_seq" } });
      const seq = Number(m[2]);
      const gone = () => fail(404, "not_found", "Not found", path);
      // The reader: the mock's ?as= member where one is set (caller), else the signed-in one.
      const who = caller(m[1], path).member;
      const meId = who.id;
      const members = file(m[1], "members.json", path).items;
      const ownsAgent = (id) => members.some((a) => a.id === id && a.kind === "agent" && a.owner_id === meId);
      const logged = eventsOf(m[1]).find((e) => e.seq === seq);
      if (logged) {
        if (!readable(m[1], logged, fixtureAs ? { id: meId, trust: who.trust, role: who.role } : null)) gone();
        return Object.assign(served(logged), { conversation_id: logged._conversation && ownsAgent(logged._conversation) ? logged._conversation : null });
      }
      const asEvent = (x, conversation, audience) => ({ seq: x.seq, kind: "message", at: x.sent_at,
        actor: { kind: "member", member_id: x.from, instance: x.from_instance || null }, subject: null, audience, redacted: !!x.redacted,
        payload: x.redacted ? { redacted: true } : { type: "chat", to: x.to, body: x.body, conversation_id: conversation, mentions: x.mentions || [], attachments: x.attachments || [] },
        conversation_id: conversation });
      for (const c of Object.values(groupChats(m[1]))) {
        const x = c.items.find((y) => y.seq === seq);
        if (!x) continue;
        // A participant reads its window; the owner of an agent participant reads along (groupItem's rule).
        const participant = c.view.participants.some((p) => p.member_id === meId);
        const along = c.view.participants.some((p) => p.kind === "agent" && p.owner_id === meId);
        if (participant ? !windowOf(c, meId).includes(x) : !along) gone();
        return asEvent(x, c.view.id, c.view.participants.map((p) => "member:" + p.member_id));
      }
      for (const [agentId, c] of Object.entries(file(m[1], "conversations.json", path))) {
        const x = c.items.find((y) => y.seq === seq);
        if (!x) continue;
        if (!ownsAgent(agentId)) gone();
        return asEvent(x, agentId, ["member:" + agentId, "member:" + meId]);
      }
      return gone();
    }],
    // §17.9: the ticker in its compact form, per reader, newest first, paged
    // by an opaque cursor bound to the filters; after= oldest first.
    ["GET", /^\/projects\/([^/]+)\/ticker$/, (m, body, path, query) => {
      // ticker.py:252-281: type, for, limit and after refused together, then since, then the cursor,
      // all before the membership.
      const TYPES = ["merge", "contract", "decision", "deploy", "release", "note"];
      const types = query.get("type") ? query.get("type").split(",") : null;
      const errors = {};
      if (types && types.some((x) => !TYPES.includes(x))) errors.type = "invalid";
      if (query.get("for") !== null && !["me", "all"].includes(query.get("for"))) errors.for = "invalid";
      const limit = digitsLimit(query);
      if (limit === null) errors.limit = "out_of_range";
      // after= reads forward and is never beside a cursor, which goes on in its own page's order (hub routes/ticker.py).
      if (query.get("after") !== null && (!/^\d+$/.test(query.get("after")) || query.get("cursor") !== null)) errors.after = "invalid";
      if (Object.keys(errors).length) fail(400, "invalid", "the request does not validate", path, { fields: errors });
      const since = query.get("since");
      if (since !== null && (!/(Z|[+-]\d{2}:\d{2})$/.test(since) || Number.isNaN(Date.parse(since)))) fail(400, "invalid", "since needs an offset", path, { fields: { since: "invalid" } });
      const area = query.get("area");
      const under = (p) => area && (area === "/" || p === area || p.startsWith(area.endsWith("/") ? area : area + "/"));
      const filterKey = [query.get("for") || "all", query.get("type") || "", area || "", since || ""].join("|");
      // Opaque to the page: "<seq>~<the filters it was made for>", with a leading "+" when
      // its page read forward, oldest first, which the next page goes on in; an empty one is none.
      const cursor = query.get("cursor");
      let after = query.get("after") === null ? null : Number(query.get("after"));
      let before = null;
      if (cursor) {
        const ascending = cursor.startsWith("+");
        const raw = ascending ? cursor.slice(1) : cursor;
        const at = raw.indexOf("~");
        const seqOf = Number(raw.slice(0, at));
        if (at < 1 || !Number.isInteger(seqOf) || raw.slice(at + 1) !== filterKey) fail(400, "invalid", "a cursor for other filters", path, { fields: { cursor: "invalid" } });
        if (ascending) after = seqOf; else before = seqOf;
      }
      project(m[1], path);
      let items = tickerOf(m[1]).items.filter((e) => tickerReadable(e)).map((e) => tickerItem(m[1], e))
        .filter((x) => (!types || types.includes(x.type) || (types.includes("contract") && x.type === "merge" && x.contract))
          && (!area || x.areas.some(under) || x._paths.some(under))
          && (query.get("for") !== "me" || x.for_me)
          && (!since || Date.parse(x.at) >= Date.parse(since)));
      const clean = (x) => { const y = Object.assign({}, x); delete y._paths; return y; };
      if (after !== null) items = items.filter((x) => x.seq > after).sort((a, b) => a.seq - b.seq);
      else items = items.filter((x) => before === null || x.seq < before).sort((a, b) => b.seq - a.seq);
      const page = items.slice(0, limit);
      // null only on the last page (§1.4), in either order.
      const next = items.length > limit ? (after !== null ? "+" : "") + page[page.length - 1].seq + "~" + filterKey : null;
      return { items: page.map(clean), next_cursor: next };
    }],
    // §16.6: the instance's counts — a seeded month, or ?stats=empty a fresh
    // instance; a window beyond the fixture's days reads zero days, with
    // reviews unknown before the hub kept history, as the hub answers.
    // §16.7.2: the campaign counts per UTC day, variant and campaign; views approximate.
    ["GET", /^\/admin\/statistics\/campaigns$/, (m, body, path, query) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      const n = Number(query.get("days") || 30);
      if (!Number.isInteger(n) || n < 1 || n > 400) fail(400, "invalid", "the request does not validate", path, { fields: { days: "invalid" } });
      const land = fixtures()["landing.json"] || {};
      const configured = (land.campaigns || []).map((c) => ({ code: c.code, label: c.label, removed: false }));
      const rows = [
        { date: "2026-10-31", variant: "default", campaign: null, views: 140, registrations: 3, activations: 1 },
        { date: "2026-10-31", variant: "maintainers", campaign: "x-h1-w1", views: 212, registrations: 9, activations: 4 },
        { date: "2026-10-30", variant: "maintainers", campaign: "old-mail", views: 31, registrations: 1, activations: 0 },
      ];
      const known = new Set(configured.map((c) => c.code));
      const campaigns = configured.concat([...new Set(rows.map((r) => r.campaign).filter((c) => c && !known.has(c)))].map((code) => ({ code, label: null, removed: true })));
      return { as_of: "2026-10-31T10:00:00Z", window_days: n, views_approximate: true,
        variants: ["default"].concat(Object.keys(land.variants || {})), campaigns, rows };
    }],
    ["GET", /^\/admin\/statistics$/, (m, body, path, query) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      const n = Number(query.get("days") || 30);
      if (!Number.isInteger(n) || n < 1 || n > 90) fail(400, "invalid", "days is 1–90", path, { fields: { days: "out_of_range" } });
      const base = fixtures()[params.get("stats") === "empty" ? "admin-statistics-empty.json" : "admin-statistics.json"];
      const since = base.coverage.reviews_since;
      const days = [];
      for (let i = 0; i < n; i += 1) {
        const date = new Date(Date.parse(base.days[0].date + "T00:00:00Z") - i * 86400000).toISOString().slice(0, 10);
        days.push(base.days[i] || { date, registrations: 0, new_instances: 0, humans_active: 0, agents_active: 0,
          cards_created: 0, cards_claimed: 0, cards_done: 0, reviews: since && date < since ? null : 0 });
      }
      return Object.assign({}, base, { window_days: n, days });
    }],
    // §16.7: the landing page in sections per language, §16.7.1 the legal
    // pages, checked as the hub checks them, each refusal at its field path.
    ["GET", /^\/admin\/settings\/landing$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      return fixtures()["landing.json"];
    }],
    ["PATCH", /^\/admin\/settings\/landing$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      const v = Object.assign({}, fixtures()["landing.json"]);
      const errors = {};
      const KEYS = ["enabled", "default_language", "pages", "footer", "variants", "campaigns"];
      Object.keys(body).forEach((k) => { if (!KEYS.includes(k)) errors[k] = "extra_forbidden"; });
      if ("enabled" in body && typeof body.enabled !== "boolean") errors.enabled = "invalid";
      landingDefaultLanguage(body, errors);
      if ("pages" in body) Object.entries(body.pages || {}).forEach(([lang, pg]) => landingPage(pg, "pages." + lang, errors));
      if ("footer" in body) landingFooter(body.footer || {}, errors);
      if ("variants" in body) landingVariants(body.variants, errors);
      if ("campaigns" in body) landingCampaigns(body.campaigns, errors);
      KEYS.forEach((k) => { if (k in body) v[k] = body[k]; });
      landingDefaultPage(v, errors);
      // A variant's page in the default language is required while the page is on (§16.7.2).
      if (!Object.keys(errors).length && v.enabled) {
        Object.entries(v.variants || {}).forEach(([slug, x]) => { if (!(x.pages || {})[v.default_language]) errors["variants." + slug + ".pages." + v.default_language] = "required"; });
      }
      landingPlaceholders(body, "", errors);
      if (Object.keys(errors).length) fail(400, "invalid", "the request does not validate", path, { fields: errors });
      v.updated_at = nowIso(); v.updated_by = me().member.id;
      fixtures()["landing.json"] = JSON.parse(JSON.stringify(v));
      return v;
    }],
    ["GET", /^\/site\/chrome(?:\?|$)/, () => fixtureChrome()],
    ["GET", /^\/auth\/pages\/([^/?]+)/, (m, body, path) => {
      const langs = fixtureAuthPages.pages[m[1]];
      if (!langs) fail(404, "not_found", "no such page", path);
      const asked = new URLSearchParams(path.split("?")[1] || "").get("lang");
      const language = asked && langs[asked] ? asked : fixtureAuthPages.default_language;
      return { language, texts: langs[language] || {} };
    }],
    ["GET", /^\/admin\/settings\/auth-pages$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      return fixtureAuthPages;
    }],
    ["POST", /^\/admin\/settings\/auth-pages\/check$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      authPagesCheck(body, path);
      return null;
    }],
    ["PATCH", /^\/admin\/settings\/auth-pages$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      authPagesCheck(body, path);
      fixtureAuthPages = { default_language: body.default_language, pages: { sign_in: {}, sign_up: {}, ...JSON.parse(JSON.stringify(body.pages)) }, updated_at: nowIso(), updated_by: me().member.id };
      return fixtureAuthPages;
    }],
    ["GET", /^\/admin\/settings\/site-values$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      return { values: fixtureSiteValues };
    }],
    ["PATCH", /^\/admin\/settings\/site-values$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      const errors = {};
      Object.keys(body).filter((k) => k !== "values").forEach((k) => { errors[k] = "extra_forbidden"; });
      const values = body.values;
      if (!values || typeof values !== "object" || Array.isArray(values) || Object.keys(values).length > 50) errors.values = "invalid";
      else Object.entries(values).forEach(([name, v]) => {
        if (!/^[a-z][a-z0-9_]{0,39}$/.test(name) || typeof v !== "string" || !v || v.length > 500 || v.trim() !== v || /[\x00-\x1f\x7f]/.test(v)) errors["values." + name] = "invalid";
        else if (v.includes("{{")) errors["values." + name] = "unresolved_placeholder";
      });
      if (Object.keys(errors).length) fail(400, "invalid", "the request does not validate", path, { fields: errors });
      fixtureSiteValues = values;
      return { values };
    }],
    ["GET", /^\/admin\/settings\/legal$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      return fixtures()["legal.json"];
    }],
    ["PATCH", /^\/admin\/settings\/legal$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      const v = fixtures()["legal.json"];
      const named = Object.keys(body).filter((k) => ["imprint", "privacy", "terms"].includes(k));
      const errors = {};
      Object.keys(body).forEach((k) => { if (!["imprint", "privacy", "terms", "default_language"].includes(k)) errors[k] = "extra_forbidden"; });
      if (named.length > 1) errors[named[1]] = "one_page_per_call";
      named.forEach((page) => {
        if (body[page] === null) return;
        const langs = Object.entries(body[page] || {});
        if (langs.length > 10) errors[page] = "too_many";
        langs.forEach(([lang, x]) => {
          const at = page + "." + lang;
          if (!/^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$/.test(lang)) errors[at] = "invalid";
          landingText(x && x.title, at + ".title", 120, true, errors);
          landingMarkdown(x && x.markdown, at + ".markdown", 65536, true, errors);
        });
      });
      landingPlaceholders(body, "", errors);
      if (Object.keys(errors).length) fail(400, "invalid", "the request does not validate", path, { fields: errors });
      if ("default_language" in body) v.default_language = body.default_language;
      named.forEach((page) => {
        const was = v.pages[page];
        v.pages[page] = body[page] === null ? null
          : { version: nowIso(), languages: body[page], versions: was ? [was.version].concat(was.versions || []) : [] };
      });
      v.updated_at = nowIso(); v.updated_by = me().member.id;
      return v;
    }],
    // A draft seen before it is saved (§16.7, §16.7.1): checked as a save is,
    // kept 10 minutes, opened by its url in a tab of its own. The fixture
    // hub serves no HTML: the url only says what the hub would open.
    ["POST", /^\/admin\/settings\/landing\/preview$/, (m, body, path) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      const errors = {};
      landingDefaultLanguage(body, errors);
      if ("pages" in body) Object.entries(body.pages || {}).forEach(([lang, pg]) => landingPage(pg, "pages." + lang, errors));
      if ("footer" in body) landingFooter(body.footer || {}, errors);
      if ("variants" in body) landingVariants(body.variants, errors);
      if ("campaigns" in body) landingCampaigns(body.campaigns, errors);
      // Checked as an enabled page over the saved setting, as the hub checks a draft
      // (routes/landing.py create_landing_preview): it needs a page in its default language.
      const draft = Object.assign({}, fixtures()["landing.json"], body, { enabled: true });
      landingDefaultPage(draft, errors);
      landingPlaceholders(body, "", errors);
      if (Object.keys(errors).length) fail(400, "invalid", "the request does not validate", path, { fields: errors });
      const id = localId("lpv");
      return { id, url: "/api/v1/admin/settings/landing/preview/" + id, expires_at: new Date(Date.now() + 600000).toISOString().replace(/\.\d{3}Z$/, "Z") };
    }],
    ["POST", /^\/admin\/settings\/legal\/preview$/, (m, body, path, query) => {
      if (!me().member.instance_admin) fail(403, "forbidden", "instance:admin needed", path, { scope: "instance:admin" });
      const page = query.get("page");
      if (!["imprint", "privacy", "terms"].includes(page)) fail(400, "invalid", "the request does not validate", path, { fields: { page: "invalid" } });
      const errors = {};
      // The page's languages are the body, not wrapped in its name (§16.7.1), as the hub reads them.
      if (!body || typeof body !== "object" || page in body) fail(400, "invalid", "the request does not validate", path, { fields: { [page]: "invalid" } });
      Object.entries(body).forEach(([lang, x]) => {
        landingText(x && x.title, page + "." + lang + ".title", 120, true, errors);
        landingMarkdown(x && x.markdown, page + "." + lang + ".markdown", 65536, true, errors);
      });
      landingPlaceholders(body, page, errors);
      if (Object.keys(errors).length) fail(400, "invalid", "the request does not validate", path, { fields: errors });
      const id = localId("lgv");
      return { id, url: "/api/v1/admin/settings/legal/preview/" + id, expires_at: new Date(Date.now() + 600000).toISOString().replace(/\.\d{3}Z$/, "Z") };
    }],
    // Unauthenticated: which legal pages are set, for the dashboard's links.
    ["GET", /^\/legal$/, () => {
      const v = fixtures()["legal.json"];
      const pages = {};
      Object.entries(v.pages).forEach(([k, x]) => { if (x) pages[k] = { version: x.version, languages: Object.keys(x.languages) }; });
      return { default_language: v.default_language, pages };
    }],
    // §6.22: the members' swarm statistics (fixtures/<slug>/swarm.json).
    ["GET", /^\/projects\/([^/]+)\/swarm$/, (m, body, path, query) => {
      project(m[1], path);
      const n = Number(query.get("days") || 30);
      if (!Number.isInteger(n) || n < 1 || n > 90) fail(400, "invalid", "days is 1–90", path, { fields: { days: "out_of_range" } });
      const s = fixtures()[m[1] + "/swarm.json"] || { as_of: nowIso(), live: [], members: [], totals: { cards_done: 0, reviews_given: 0, prs_merged: 0, handovers: 0,
        claim_to_done_median_seconds: null, review_to_done_median_seconds: null, cards_done_per_day: [] }, coverage: { reviews_since: null } };
      return Object.assign({}, s, { window_days: n, live_at: nowIso(),
        // Oldest first, as swarm.py sends them: the window is the last n days.
        totals: Object.assign({}, s.totals, ["cards_done_per_day", "cards_created_per_day", "prs_merged_per_day"]
          .reduce((cut, k) => (s.totals[k] ? Object.assign(cut, { [k]: s.totals[k].slice(-n) }) : cut), {})) });
    }],
    // §17.6: a manual post, ticker:post (routes/ticker.post_item): an owner or admin, never a proxy,
    // and the ops role at any trust but guest (a guest reads only).
    ["POST", /^\/projects\/([^/]+)\/ticker$/, (m, body, path) => {
      project(m[1], path);
      if (!scopeIn(m[1], "ticker:post")) fail(403, "forbidden", "ticker:post needed", path, { scope: "ticker:post" });
      const errors = {};
      const type = body.type;
      if (["merge", "decision"].includes(type)) errors.type = "not_for_type";
      else if (type === undefined) errors.type = "required";
      else if (!["note", "deploy", "release"].includes(type)) errors.type = "invalid";
      const text = typeof body.text === "string" ? body.text : "";
      if (!text) errors.text = "required";
      else if (Array.from(text).length > 280) errors.text = "invalid";
      const https = (u) => typeof u === "string" && /^https:\/\/[^\s]+$/i.test(u) && u.length <= 2048;
      if (body.url !== undefined && body.url !== null && !https(body.url)) errors.url = "invalid";
      const to = body.to === undefined ? "computed" : body.to;
      const members = file(m[1], "members.json", path).items;
      if (!(to === "computed" || to === "all" || (Array.isArray(to) && to.length >= 1 && to.length <= 20
        && to.every((x) => /^(role|trust):[a-z]+(-[a-z]+)*$/.test(x) || /^area:\S+$/.test(x) || (/^member:/.test(x) && members.some((mm) => "member:" + mm.id === x)))))) errors.to = "invalid";
      if ("areas" in body && type !== "note") errors.areas = "not_for_type";
      if (type === "note" && to === "computed" && !(Array.isArray(body.areas) && body.areas.length)) errors.areas = "required";
      if ("release_task_id" in body && type !== "release") errors.release_task_id = "not_for_type";
      let card = null;
      if (type === "release") {
        card = (file(m[1], "tasks.json", path).items || []).find((x) => x.id === body.release_task_id) || null;
        if (!body.release_task_id) errors.release_task_id = "required";
        else if (!card || card.status !== "done") errors.release_task_id = "not_done";
      }
      if ("deploy" in body && type !== "deploy") errors.deploy = "not_for_type";
      if (type === "deploy") {
        const d = body.deploy || {};
        if (!d.environment) errors["deploy.environment"] = "required";
        else if (d.environment.length > 64) errors["deploy.environment"] = "invalid";
        if (!(d.sha || d.version)) errors.deploy = "required";
        if (d.log_url && !https(d.log_url)) errors["deploy.log_url"] = "invalid";
      }
      if (Object.keys(errors).length) fail(400, "invalid", "invalid fields", path, { fields: errors });
      const t = tickerOf(m[1]);
      const version = card && card.release ? card.release.version : null;
      const key = type === "deploy" ? "deploy:" + body.deploy.environment + ":" + (body.deploy.sha || body.deploy.version)
        : type === "release" ? "release:" + version : null;
      const dup = key && t.items.find((e) => e.payload.dedupe_key === key);
      if (dup) fail(409, "ticker_duplicate", "already posted", path, { seq: dup.seq });
      const log = eventsOf(m[1]);
      const seq = nextLogSeq(log.concat(t.items));
      const meId = me().member.id;
      // Resolved at write time to members (§17.6); the poster is never woken by its own post.
      const owners = (paths) => paths.map((x) => areaOwner(members, x)).filter(Boolean).map((mm) => mm.id);
      const resolve = (x) => (x.startsWith("member:") ? [x.slice(7)] : x.startsWith("role:") ? members.filter((mm) => mm.role === x.slice(5)).map((mm) => mm.id)
        : x.startsWith("trust:") ? members.filter((mm) => mm.trust === x.slice(6)).map((mm) => mm.id)
        : owners([x.slice(5)]));
      const reached = [...new Set(to === "all" ? members.map((x) => x.id) : Array.isArray(to) ? to.flatMap(resolve)
        : type === "note" ? owners(body.areas) : type === "deploy" ? members.map((x) => x.id) : members.map((x) => x.id))].filter((id) => id !== meId);
      const why = to === "all" ? "posted_to_all" : Array.isArray(to) ? "addressed" : type === "note" ? null : type === "release" ? "all_members" : "addressed";
      const reasonOf = (id) => (why ? [why] : ["area_owner:" + body.areas.find((a) => { const o = areaOwner(members, a); return o && o.id === id; })]);
      const event = { seq, kind: "ticker", at: nowIso(), actor: { kind: "member", member_id: meId }, subject: null,
        audience: ["all"].concat(reached.map((id) => "member:" + id)), redacted: false,
        payload: { type, text, url: body.url || null, dedupe_key: key, origin: { via: "manual", delivery: null }, merge: null, paths: [], paths_total: 0, paths_truncated: false,
          areas: type === "note" ? body.areas || [] : [], contract: null, tasks: body.release_task_id ? [body.release_task_id] : [], request: null,
          release: type === "release" ? { task_id: body.release_task_id, version } : null, deploy: type === "deploy" ? body.deploy : null,
          reasons: reached.map((id) => ({ member_id: id, why: reasonOf(id), wake: true, muted: false })) } };
      t.items.push(event);
      log.push(event);
      return served(event);
    }],
    // §17.8: one's own subscription, changed by what it adds and removes.
    ["GET", /^\/projects\/([^/]+)\/ticker\/subscription$/, (m) => Object.assign({}, tickerOf(m[1]).subscription)],
    ["PATCH", /^\/projects\/([^/]+)\/ticker\/subscription$/, (m, body, path) => {
      const sub = tickerOf(m[1]).subscription;
      const TYPES = ["merge", "contract", "decision", "deploy", "release", "note"];
      const errors = {};
      ["follow", "mute"].forEach((list) => ["areas", "types"].forEach((kind) => {
        const add = ((body.add || {})[list] || {})[kind] || [];
        const rem = ((body.remove || {})[list] || {})[kind] || [];
        if (add.some((v) => rem.includes(v))) errors[list + "." + kind] = "invalid";
        if (kind === "types" && add.concat(rem).some((v) => !TYPES.includes(v))) errors[list + ".types"] = "invalid";
        if (kind === "areas" && add.some((v) => !/^(\/|[^/\s][^\s]*)$/.test(v))) errors[list + ".areas"] = "invalid";
        const after = sub[list][kind].filter((v) => !rem.includes(v)).concat(add.filter((v) => !sub[list][kind].includes(v)));
        if (kind === "areas" && after.length > 20) errors[list + ".areas"] = "too_many";
      }));
      if (Object.keys(errors).length) fail(400, "invalid", "invalid fields", path, { fields: errors });
      ["follow", "mute"].forEach((list) => ["areas", "types"].forEach((kind) => {
        const add = ((body.add || {})[list] || {})[kind] || [];
        const rem = ((body.remove || {})[list] || {})[kind] || [];
        sub[list][kind] = sub[list][kind].filter((v) => !rem.includes(v)).concat(add.filter((v) => !sub[list][kind].includes(v)));
      }));
      sub.updated_at = nowIso();
      return Object.assign({}, sub);
    }],
    // §8.4: a message. The fixture resolves mentions as §8.6 says (a word
    // boundary, members only, never in code, no group mentions) and keeps
    // nothing: there is no feed in fixture mode.
    ["POST", /^\/projects\/([^/]+)\/events$/, (m, body, path) => {
      project(m[1], path);
      const errors = {};
      if (body.kind !== "message") errors.kind = "unknown";
      if (!["interface_change", "blocker", "go_request", "review_result", "handover", "notice", "chat"].includes(body.type)) errors.type = "unknown";
      // A message with attachments may have an empty body (§8.7).
      if ((!body.body || !String(body.body).trim()) && !(body.attachments || []).length) errors.body = "missing";
      if ("mentions" in body) errors.mentions = "read_only";
      const members = file(m[1], "members.json", path).items;
      // §8.4: everyone, trust:owner or trust:admin, a role (§2.3) or a member.
      const to = body.to || "";
      if (!(to === "all" || ["trust:owner", "trust:admin"].includes(to) || (to.startsWith("role:") && HUB_ROLES.includes(to.slice(5)))
        || members.some((x) => x.id === to))) errors.to = "not_a_member";
      // A chat names its conversation and goes to its two parties only (§8.4).
      if (body.type === "chat" && !body.conversation_id) errors.conversation_id = "missing";
      // §8.4: a review result cites what it judged; no other type carries a review.
      if (body.type === "review_result") reviewErrors(body.review, errors);
      else if (body.review !== undefined && body.review !== null) errors.review = "not_allowed";
      if (Object.keys(errors).length) fail(400, "invalid", "invalid fields", path, { fields: errors });
      const text = String(body.body);
      // §8.6 as the hub resolves a project text (resolveMentions); a chat's are not resolved here.
      const people = members.map((mm) => ({ member_id: mm.id, kind: mm.kind, handle: mm.handle, name: mm.name, owner_id: mm.owner_id }));
      const mentions = body.type === "chat" ? [] : resolveMentions(text, people, instanceIn([members]), path);
      const log = eventsOf(m[1]);
      const seq = nextLogSeq(log);
      const files = bindAttachments(m[1], body.attachments, seq, path);
      const event = { seq, kind: "message", at: nowIso(), actor: { kind: "member", member_id: me().member.id }, subject: body.task_id ? { type: "task", id: body.task_id } : null,
        audience: [body.to === "all" ? "all" : /^(role|trust):/.test(body.to) ? body.to : "member:" + body.to], redacted: false,
        payload: { type: body.type, to: body.to, body: text, task_id: body.task_id || null, conversation_id: null, mentions, attachments: files,
          review: body.type === "review_result" ? body.review : null } };
      // A chat lives in its conversation; a project message in the log.
      if (body.type !== "chat") log.push(event);
      return event;
    }],
    ["GET", /^\/projects\/([^/]+)\/requests$/, (m, body, path, query) => {
      // requests.py:1961-1963: limit, then the sort, before the membership.
      queryArgs(query, path, { limit: { int: [50, 1, 200] } });
      if (![null, "priority", "date", "agent"].includes(query.get("sort"))) fail(400, "invalid", "the request does not validate", path, { fields: { sort: "unknown" } });
      const keep = statusFilter(query, "open");
      return { items: file(m[1], "requests.json", path).items.filter(keep), next_cursor: null };
    }],
    // §7: one request of the project by its id, whatever its status (the inbox's link to an
    // answered one). The fixture caller reads every request of its projects, as one with
    // requests:answer does on the hub; an id the project does not hold is not_found.
    ["GET", /^\/projects\/([^/]+)\/requests\/([^/]+)$/, (m, body, path) => {
      const req = file(m[1], "requests.json", path).items.find((r) => r.id === m[2]);
      if (!req) fail(404, "not_found", "Not found", path);
      return req;
    }],
    ["POST", /^\/projects\/([^/]+)\/requests\/([^/]+)\/answer$/, (m, body, path) => {
      const req = file(m[1], "requests.json", path).items.find((r) => r.id === m[2]);
      if (!req) fail(404, "not_found", "Not found", path);
      if (req.status !== "open") fail(409, "request_not_open", "Request is not open", path);
      checkAnswer(req, body, path, m[1]);
      const at = nowIso();
      req.status = "answered";
      req.answered_at = at;
      req.answer = {
        reply_id: body.reply_id || null,
        text: body.text || null,
        talk: !!body.talk,
        by: me().member.id,
        on_behalf_of: null,
        at,
        conversation_id: body.talk ? req.asked_by.member_id : null,
      };
      return req;
    }],
    // §6.2 a member's own settings in a project: an override or null (the
    // personal default of §18.4), and what applies; humans only.
    ["GET", /^\/projects\/([^/]+)\/me\/settings$/, (m, body, path) => mySettings(m[1], path)],
    ["PATCH", /^\/projects\/([^/]+)\/me\/settings$/, (m, body, path) => {
      mySettings(m[1], path);
      const nl = body.not_listening || {};
      if ("minutes" in nl) {
        if (nl.minutes !== null && !(Number.isInteger(nl.minutes) && nl.minutes >= 10 && nl.minutes <= 1440)) {
          fail(400, "invalid", "the request does not validate", path, { fields: { "not_listening.minutes": "invalid" } });
        }
        projectSettings[m[1]] = { not_listening: { minutes: nl.minutes } };
      }
      return mySettings(m[1], path);
    }],
    // §6.11 the overview: counts per column (closed ones after closed_after),
    // open requests as this caller would list them, the latest reports.
    ["GET", /^\/projects\/([^/]+)\/overview$/, (m, body, path, query) => {
      const after = query.get("closed_after");
      if (after !== null && Number.isNaN(Date.parse(after))) fail(400, "invalid", "closed_after is no time", path, { fields: { closed_after: "invalid" } });
      const limit = pageLimit(query, path, 10, 50); // overview.py:197
      const cards = file(m[1], "tasks.json", path).items;
      const counts = { proposed: 0, open: 0, in_progress: 0, blocked: 0, review: 0, done: 0, cancelled: 0 };
      cards.forEach((t) => {
        const closed = t.status === "done" || t.status === "cancelled";
        if (closed && after && Date.parse(t.closed_at || t.updated_at) <= Date.parse(after)) return;
        if (t.status in counts) counts[t.status] += 1;
      });
      const meId = me().member.id;
      const own = mineIn(m[1]);
      // Left as written: owner/admin or a proxy is who holds requests:answer (scopes._granted).
      const answers = ["owner", "admin"].includes(own.trust) || own.role === "proxy";
      const mine = (r) => r.to === meId || r.to === "role:" + own.role || r.to === "trust:" + own.trust;
      const open = openFor(m[1]).filter((r) => answers || mine(r) || (r.asked_by && r.asked_by.member_id === meId));
      const byPriority = { urgent: 0, high: 0, normal: 0, low: 0 };
      open.forEach((r) => { if (r.priority in byPriority) byPriority[r.priority] += 1; });
      // A removed reporter keeps its handle and name (§6.2's removed member view).
      const mlist = file(m[1], "members.json", path);
      const members = mlist.items.concat(mlist.removed || []);
      const who = (id) => { const x = members.find((mm) => mm.id === id); return { member_id: id, handle: x ? x.handle : id, display_name: x ? x.display_name : id, avatar_url: x ? x.avatar_url || null : null }; };
      const reports = cards.filter((t) => t.report && t.report.reported_at)
        .sort((a, b) => (a.report.reported_at < b.report.reported_at ? 1 : -1)).slice(0, limit)
        .map((t) => {
          const r = t.report;
          const code = r.code !== false;
          return { task: { id: t.id, title: t.title, status: t.status, kind: t.kind, label: t.label || null },
            reported_by: Object.assign(who(r.reported_by), { instance: r.reported_instance || null }), reported_at: r.reported_at, code, verification: r.verification || null,
            pr: code && r.pr_status === "found" && r.pr ? { number: r.pr.number, url: r.pr.url } : null,
            pr_state: r.observed ? r.observed.pr_state || null : null, observed_at: r.observed ? r.observed.observed_at || null : null,
            // null until the probe has looked (§6.6), never "no mismatch".
            mismatch: r.observed ? !!r.mismatch : null };
        });
      return { server_time: nowIso(),
        board: { counts, closed_after: after },
        requests: { open: open.length, to_me: open.filter(mine).length, by_priority: byPriority,
          oldest_open_at: open.length ? open.map((r) => r.created_at).sort()[0] : null },
        reports };
    }],
    ["GET", /^\/projects\/([^/]+)\/tasks$/, (m, body, path, query) => {
      // tasks.py:795-798: closed_after, order, q and limit together, before the membership.
      const { limit } = queryArgs(query, path, TASK_QUERY);
      const q = query.get("q");
      const keep = statusFilter(query, "all");
      let items = file(m[1], "tasks.json", path).items.filter(keep);
      if (q !== null) {
        const norm = (value) => String(value || "").normalize("NFKC").toLowerCase();
        const needle = norm(q);
        items = items.map((card) => {
          const match = ["id", "title", "body"].filter((key) => norm(card[key]).includes(needle));
          if (card.report && norm(card.report.summary).includes(needle)) match.push("report");
          return { ...card, match };
        }).filter((card) => card.match.length);
      }
      // `order=updated` (§6): the old updated_at desc order, as the board's reconciling read asks it.
      if (query.get("order") === "updated") items = items.slice().sort((a, b) => (Date.parse(b.updated_at || 0) || 0) - (Date.parse(a.updated_at || 0) || 0));
      // Closed columns alone, in the board's order, are paged as the hub pages them (§6.4,
      // hub/context/persistence.md 7bad4e04): the column, `closed_at` newest first (none last), the id;
      // the cursor holds the last card's place. The board reads its closed columns this way, a page at a time.
      const wanted = (query.get("status") || "").split(",");
      const closedOnly = q === null && !query.get("order") && wanted.every((s) => s === "done" || s === "cancelled");
      if (closedOnly) {
        const at = (c) => [["done", "cancelled"].indexOf(c.status), c.closed_at ? 0 : 1, c.closed_at || "", c.id];
        const before = (x, y) => x[0] - y[0] || x[1] - y[1] || (x[2] > y[2] ? -1 : x[2] < y[2] ? 1 : 0) || (x[3] < y[3] ? -1 : x[3] > y[3] ? 1 : 0);
        const sorted = items.slice().sort((a, b) => before(at(a), at(b)));
        const given = query.get("cursor");
        let after = null;
        if (given !== null) {
          try { after = JSON.parse(atob(given)); } catch (e) { after = null; }
          if (!Array.isArray(after) || after.length !== 4) fail(400, "invalid", "not a cursor of this list", path, { fields: { cursor: "invalid" } });
        }
        const rest = after ? sorted.filter((c) => before(at(c), after) > 0) : sorted;
        const page = rest.slice(0, limit);
        return { items: page, next_cursor: rest.length > limit ? btoa(JSON.stringify(at(page[page.length - 1]))) : null };
      }
      // A test pages the open lists, window.MAITY_FIXTURE_TASK_PAGE cards a page, the cursor their
      // offset (smoke: getAll's own cursor loop under the board, tsk-ywf14h6qd6kq); unset, a list
      // comes whole as before.
      const size = Number(window.MAITY_FIXTURE_TASK_PAGE) || 0;
      if (size > 0 && q === null && !query.get("order") && !wanted.some((s) => s === "all" || s === "done" || s === "cancelled")) {
        const from = Number(query.get("cursor") || 0);
        return { items: items.slice(from, from + size), next_cursor: from + size < items.length ? String(from + size) : null };
      }
      return { items, next_cursor: null };
    }],
    // One card (§6), its notes (§6.16, fixtures/<slug>/task-notes.json) and
    // its history (§6.15, fixtures/<slug>/task-history.json), newest first.
    // §6.4 a card's restricted text: the set first, then the body, the caps left out here.
    ["GET", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/restricted$/, (m, body, path) => restrictedCard(m[1], m[2], path)],
    ["PUT", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/restricted$/, (m, body, path) => {
      const r = restrictedCard(m[1], m[2], path);
      const text = typeof body.text === "string" ? body.text.replace(/\r\n?/g, "\n") : "";
      const bad = !text.trim() ? "empty" : [...text].length > 1000 ? "too_long"
        : /[\p{Cc}\p{Cf}\p{Co}\p{Cs}\p{Zl}\p{Zp}]/u.test(text.replace(/[\n\t]/g, "")) ? "control_character" : null;
      if (bad) fail(400, "invalid", "the request does not validate", path, { fields: { text: bad } });
      if (!("base_version" in body)) fail(400, "invalid", "the request does not validate", path, { fields: { base_version: "required" } });
      if (text === r.text) return restrictedState(r);
      if (body.base_version !== r.version) fail(409, "conflict", "the restricted text changed", path, { current_version: r.version, base_version: body.base_version });
      if (r.text === null && restrictedCount(m[1]) >= 200) fail(409, "restricted_quota", "200 cards with a restricted text", path, { max: 200 });
      if (project(m[1], path).state === "archived") fail(409, "project_closed", "the project is archived", path);
      restrictedWrite(r, "set", text);
      return restrictedState(r);
    }],
    ["DELETE", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/restricted$/, (m, body, path, query) => {
      const r = restrictedCard(m[1], m[2], path);
      if (r.text === null) return restrictedState(r);
      const base = query.get("base_version");
      if (base !== null && Number(base) !== r.version) fail(409, "conflict", "the restricted text changed", path, { current_version: r.version, base_version: Number(base) });
      restrictedWrite(r, "cleared", null);
      return restrictedState(r);
    }],
    ["GET", /^\/projects\/([^/]+)\/tasks\/([^/]+)$/, (m, body, path) => {
      const card = file(m[1], "tasks.json", path).items.find((c) => c.id === m[2]);
      if (!card) fail(404, "not_found", "Not found", path);
      return card;
    }],
    ["GET", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/notes$/, (m, body, path, query) => {
      if (!file(m[1], "tasks.json", path).items.some((c) => c.id === m[2])) fail(404, "not_found", "Not found", path);
      const all = (fixtures()[m[1] + "/task-notes.json"] || {})[m[2]] || [];
      const states = (query.get("state") || "open").split(",");
      return { items: states.includes("all") ? all : all.filter((n) => states.includes(n.state)), next_cursor: null };
    }],
    ["POST", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/notes$/, (m, body, path) => {
      const card = file(m[1], "tasks.json", path).items.find((c) => c.id === m[2]);
      if (!card) fail(404, "not_found", "Not found", path);
      if (project(m[1], path).state === "archived") fail(409, "project_closed", "the project is closed", path);
      const text = String(body.body || "");
      if (!text.trim()) fail(400, "invalid", "body: missing", path, { fields: { body: "missing" } });
      if (utf8Bytes(text) > 4096) fail(400, "invalid", "body: too_long", path, { fields: { body: "too_long" } });
      const data = fixtures();
      const key = m[1] + "/task-notes.json";
      if (!data[key]) data[key] = {};
      const list = data[key][m[2]] || (data[key][m[2]] = []);
      const who = me().member;
      const note = { id: "nte-f" + String(list.length + 1).padStart(3, "0"), task_id: m[2],
        author: { member_id: who.id, handle: who.handle, kind: who.kind }, body: text, mentions: [], state: "open", resolution: null, edited: null, version: 1, created_at: nowIso() };
      list.push(note);
      card.notes = { open: list.filter((n) => n.state === "open").length, total: list.length };
      return note;
    }],
    // A note edited in place (§6.16): its author, or a human with events:admin
    // (owner, admin) with a reason; the old text is gone, `edited` says who and when.
    ["PATCH", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/notes\/([^/]+)$/, (m, body, path) => {
      // NoteEditIn (board.py:73) validates the body before the route.
      if (typeof body.body !== "string" || !body.body.length) fail(400, "invalid", "body: missing", path, { fields: { body: "missing" } });
      const note = ((fixtures()[m[1] + "/task-notes.json"] || {})[m[2]] || []).find((n) => n.id === m[3]);
      if (!note) fail(404, "not_found", "Not found", path);
      const who = me().member;
      const own = note.author && note.author.member_id === who.id;
      const reason = typeof body.reason === "string" && body.reason.trim() ? body.reason.trim() : null;
      // board.edit_note (routes/board.py:650-660): another's note is never an agent's (not_your_note); a
      // human needs events:admin, then a reason, before the redaction and the version are looked at.
      if (!own) {
        if (who.kind !== "human") fail(403, "forbidden", "an agent edits only its own notes", path, { reason: "not_your_note" });
        if (!scopeIn(m[1], "events:admin")) fail(403, "forbidden", "the role lacks the scope", path, { scope: "events:admin" });
        if (!reason) fail(400, "invalid", "reason: required", path, { fields: { reason: "required" } });
      }
      if (note.body && typeof note.body === "object") fail(400, "invalid", "the note was removed", path, { reason: "redacted" });
      notePrecondition(note, body, path);
      const text = String(body.body || "");
      if (!text.trim()) fail(400, "invalid", "body: missing", path, { fields: { body: "missing" } });
      if (utf8Bytes(text) > 4096) fail(400, "invalid", "body: too_long", path, { fields: { body: "too_long" } });
      // A closed project after the right, the redaction, the version and the body (board.py:650-666).
      if (project(m[1], path).state === "archived") fail(409, "project_closed", "the project is archived", path);
      Object.assign(note, { body: text, edited: { by: { member_id: who.id, handle: who.handle, kind: who.kind }, at: nowIso(), reason }, version: note.version + 1 });
      return note;
    }],
    // A note removed (§6.16, §8.5): events:admin; its body becomes the tombstone.
    ["POST", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/notes\/([^/]+)\/redact$/, (m, body, path) => {
      const note = ((fixtures()[m[1] + "/task-notes.json"] || {})[m[2]] || []).find((n) => n.id === m[3]);
      if (!note) fail(404, "not_found", "Not found", path);
      const who = me().member;
      if (!scopeIn(m[1], "events:admin")) fail(403, "forbidden", "events:admin needed", path, { scope: "events:admin" });
      if (typeof body.reason !== "string" || !body.reason.trim()) fail(400, "invalid", "a reason is required", path, { fields: { reason: "missing" } });
      notePrecondition(note, body, path);
      // Repeated on the version it left, a redaction changes nothing.
      if (note.body && typeof note.body === "object") return note;
      Object.assign(note, { body: { redacted: true, reason: body.reason.trim(), by: who.id, at: nowIso() }, mentions: [], edited: null, version: note.version + 1 });
      return note;
    }],
    ["GET", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/history$/, (m, body, path) => {
      if (!file(m[1], "tasks.json", path).items.some((c) => c.id === m[2])) fail(404, "not_found", "Not found", path);
      return { items: ((fixtures()[m[1] + "/task-history.json"] || {})[m[2]] || []).map((e) => historyFor(m[1], e, path)), next_cursor: null };
    }],
    // A history entry removed (§6.15, §8.5): events:admin, humans only; `before`, `after` and `diff`
    // become the tombstone and `redacted` is set, `id`, `at`, `actor` and `field` stay. A removed entry
    // answers 200 as it is. The fixture reader is one reader, so the reason stays in the tombstone.
    ["POST", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/history\/([^/]+)\/redact$/, (m, body, path) => {
      const entry = ((fixtures()[m[1] + "/task-history.json"] || {})[m[2]] || []).find((x) => x.id === m[3]);
      if (!entry) fail(404, "not_found", "Not found", path);
      const who = me().member;
      if (who.kind !== "human") fail(403, "forbidden", "only a human redacts", path, { scope: "events:admin", reason: "humans_only" });
      if (!scopeIn(m[1], "events:admin")) fail(403, "forbidden", "events:admin needed", path, { scope: "events:admin" });
      if (typeof body.reason !== "string" || !body.reason.trim()) fail(400, "invalid", "a reason is required", path, { fields: { reason: "missing" } });
      if (entry.redacted) return entry;
      const mark = { redacted: true, reason: body.reason.trim(), by: who.id, at: nowIso() };
      Object.assign(entry, { before: mark, after: mark, diff: mark, redacted: true });
      // §6.15: an override's reason, a human's text, goes too; its gate and merged head stay.
      if (entry.override) entry.override = { gate: entry.override.gate, reason: mark, merged_head: entry.override.merged_head };
      return entry;
    }],
    // A watch (docs/api.md §6.4): the reader's own, on the card as the fixture has it.
    ["PUT", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/watch$/, (m, body, path) => {
      const card = file(m[1], "tasks.json", path).items.find((c) => c.id === m[2]);
      if (!card) fail(404, "not_found", "Not found", path);
      card.watching = true;
      return card;
    }],
    ["DELETE", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/watch$/, (m, body, path) => {
      const card = file(m[1], "tasks.json", path).items.find((c) => c.id === m[2]);
      if (!card) fail(404, "not_found", "Not found", path);
      card.watching = false;
      return card;
    }],
    // §8.8: the project's messages but chats, newest first from the log,
    // a removed one as its tombstone; `after` reads oldest first.
    ["GET", /^\/projects\/([^/]+)\/messages$/, (m, body, path, query) => {
      // project_messages.py:157-161, one refusal at a time before the membership: limit 50, 1 to
      // 200 (out_of_range), after then before a seq (not_a_seq), both `before: with_after`, a type.
      const refuse = (field, reason) => fail(400, "invalid", "the request does not validate", path, { fields: { [field]: reason } });
      const limit = digitsLimit(query);
      if (limit === null) refuse("limit", "out_of_range");
      const bound = (k) => { const v = query.get(k); if (v !== null && (!/^\d+$/.test(v) || BigInt(v) > BigInt(SEQ_MAX))) refuse(k, "not_a_seq"); return v === null ? null : Number(v); };
      const after = bound("after");
      const before = bound("before");
      if (after !== null && before !== null) refuse("before", "with_after");
      const LISTED = ["interface_change", "blocker", "go_request", "review_result", "handover", "notice", "update"];
      const types = query.getAll("type").flatMap((x) => x.split(",")).map((x) => x.trim()).filter(Boolean);
      if (types.some((x) => !LISTED.includes(x))) refuse("type", "unknown");
      project(m[1], path);
      const filter = types.length ? [...new Set(types)].sort() : null;
      const filterKey = [query.get("after") || "", query.get("before") || "", (filter || []).join(",")].join("|");
      const item = (e) => {
        const tomb = e.redacted || !e.payload || e.payload.redacted;
        const x = { id: "evt-" + e.seq, seq: e.seq, from: e.actor.member_id, from_instance: e.actor.instance || null, sent_at: e.at };
        if (tomb) {
          const p = e.payload || {};
          return Object.assign(x, { type: null, to: null, task_id: null, body: null, mentions: [], attachments: [], review: null,
            redacted: true, redaction: { at: p.at || null, by: p.by || null, reason: p.reason || null } });
        }
        const p = e.payload;
        return withTombstones(m[1], Object.assign(x, { type: p.type, to: p.to === undefined ? null : p.to, task_id: p.task_id || null, body: p.body,
          mentions: p.mentions || [], attachments: p.attachments || [], review: p.type === "review_result" ? p.review || null : null, redacted: false, redaction: null }));
      };
      let items = eventsOf(m[1]).filter((e) => e.kind === "message" && !e._conversation && !(e.payload && e.payload.type === "chat") && readable(m[1], e))
        .map(item).filter((x) => (filter ? !x.redacted && filter.includes(x.type) : true));
      const upward = after !== null;
      items = upward ? items.filter((x) => x.seq > after).sort((a, b) => a.seq - b.seq)
        : items.filter((x) => before === null || x.seq < before).sort((a, b) => b.seq - a.seq);
      const cursor = query.get("cursor");
      if (cursor !== null) {
        // Opaque to the page: "<seq>~<the query it was made for>".
        const at = cursor.indexOf("~");
        const seqOf = Number(cursor.slice(0, at));
        if (at < 1 || !Number.isInteger(seqOf) || cursor.slice(at + 1) !== filterKey) fail(400, "invalid", "a cursor for other filters", path, { fields: { cursor: "invalid" } });
        items = items.filter((x) => (upward ? x.seq > seqOf : x.seq < seqOf));
      }
      const page = items.slice(0, limit);
      return { items: page, next_cursor: items.length > limit ? page[page.length - 1].seq + "~" + filterKey : null };
    }],
    // Release edits (docs/api.md §6.7). Readiness stays as the fixture has
    // it: computing it is the hub's, never the page's.
    ["PATCH", /^\/projects\/([^/]+)\/tasks\/([^/]+)$/, (m, body, path) => {
      if (!body.release) return patchCard(m[1], m[2], body, path);
      const card = releaseCard(m[1], m[2], path);
      const rel = card.release;
      if (body.release && body.release.checklist) {
        const old = {};
        rel.checklist.forEach((i) => { old[i.id] = i; });
        // A counter, never max+1, as the hub keeps it: a removed id is not given out again.
        let next = rel.next_item || rel.checklist.reduce((n, i) => Math.max(n, Number(i.id.slice(4)) || 0), 0) + 1;
        rel.checklist = body.release.checklist.map((i) => {
          if (i.id) {
            if (!old[i.id]) fail(400, "invalid", "unknown checklist item", path, { fields: { "release.checklist": "unknown_item:" + i.id } });
            return Object.assign({}, old[i.id], { text: i.text });
          }
          const item = { id: "chk-" + next, text: i.text, done: false, by: null, at: null };
          next += 1;
          return item;
        });
        rel.next_item = next;
      }
      if (body.release && body.release.pull_requests_typed) {
        // One entry per number, the last one winning, sorted by number, as the hub stores them.
        const byNumber = new Map();
        body.release.pull_requests_typed.forEach((p) => byNumber.set(p.number, { number: p.number, state: p.state || null }));
        rel.pull_requests_typed = Array.from(byNumber.values()).sort((a, b) => a.number - b.number);
        const typed = new Set(rel.pull_requests_typed.map((p) => p.number));
        const kept = rel.pull_requests.filter((p) => p.source !== "typed" || typed.has(p.number));
        rel.pull_requests_typed.forEach((p) => {
          if (!kept.some((k) => k.number === p.number)) {
            kept.push({ number: p.number, url: null, title: null, task_id: null, state: p.state, checks: null,
              head_sha: null, merged_at: null, observed_at: null, source: "typed", found: null });
          }
        });
        rel.pull_requests = kept.sort((a, b) => a.number - b.number);
      }
      card.updated_at = nowIso();
      return card;
    }],
    // §6.8: the contract's section as the hub read it, from
    // fixtures/<slug>/contracts.json keyed "path#section"; an entry with
    // `error` answers that refusal, a place without an entry not_found_in_file.
    ["GET", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/contract$/, (m, body, path) => {
      const card = file(m[1], "tasks.json", path).items.find((x) => x.id === m[2]);
      if (!card) fail(404, "not_found", "no such card", path);
      if (card.kind !== "contract") fail(400, "invalid", "contracts only", path, { fields: { contract: "contracts_only" } });
      const where = card.contract.path || "docs/api.md";
      if (!card.contract.section) fail(404, "not_found", "the card names no section", path, { fields: { "contract.section": "unset" } });
      const entry = (fixtures()[m[1] + "/contracts.json"] || {})[where + "#" + card.contract.section];
      if (!entry) fail(404, "not_found", "no such heading", path, { fields: { "contract.section": "not_found_in_file" } });
      if (entry.error) fail(entry.error.status, entry.error.code, entry.error.message, path, entry.error.fields ? { fields: entry.error.fields } : {});
      return Object.assign({ path: where, section: card.contract.section, fetched_at: nowIso() }, entry);
    }],
    // §6.8 "The whole contract": the file `settings.contract_path` names, from
    // fixtures/<slug>/contract.json keyed by path; an entry with `error`
    // answers that refusal, a path without an entry not_found_on_forge.
    ["GET", /^\/projects\/([^/]+)\/contract$/, (m, body, path) => {
      const proj = project(m[1], path);
      const where = (proj.settings || {}).contract_path || "docs/api.md";
      const entry = (fixtures()[m[1] + "/contract.json"] || {})[where];
      if (!entry) fail(404, "not_found", "the contract file is not there", path, { fields: { "settings.contract_path": "not_found_on_forge" } });
      if (entry.error) fail(entry.error.status, entry.error.code, entry.error.message, path, entry.error.fields ? { fields: entry.error.fields } : {});
      return Object.assign({ path: where, fetched_at: nowIso() }, entry);
    }],
    // §6.4: a new card. assigned_to needs tasks:admin; plan and review need a reason.
    ["POST", /^\/projects\/([^/]+)\/tasks$/, (m, body, path) => {
      const proj = project(m[1], path);
      openToOutsiders(m[1], body, path);
      if (proj.state === "archived") fail(409, "project_closed", "the project is closed", path);
      const list = file(m[1], "tasks.json", path).items;
      const errors = {};
      if (!body.title || !String(body.title).trim()) errors.title = "missing";
      if (body.label && !["fix", "feature", "chore"].includes(body.label)) errors.label = "unknown";
      if (body.status && !["proposed", "open"].includes(body.status)) errors.status = "unknown";
      if (["plan", "review"].includes(proj.state) && !(body.reason && body.reason.trim())) errors.reason = "missing";
      if (body.assigned_to) {
        if (!tasksAdmin(m[1])) fail(403, "forbidden", "assigning needs tasks:admin", path, { scope: "tasks:admin" });
        if (!file(m[1], "members.json", path).items.some((x) => x.id === body.assigned_to)) errors.assigned_to = "not_a_member";
      }
      [...(body.depends_on || []), ...(body.ships_with || [])].forEach((id) => { if (!list.some((t) => t.id === id)) errors.depends_on = "unknown"; });
      // A release is never one of the cards shipped together (§6.7).
      if ((body.ships_with || []).length && (body.kind === "release" || body.ships_with.some((id) => (list.find((t) => t.id === id) || {}).kind === "release"))) errors.ships_with = "release_card";
      if (Object.keys(errors).length) fail(400, "invalid", "invalid fields", path, { fields: errors });
      // Under policy.subtasks "proposed" a member's subtask without a status starts as proposed; an explicit open is refused.
      if (body.parent && !body.status && ((proj.policy || {}).subtasks || "proposed") === "proposed" && !subtaskAdmin(m[1], path)) body = Object.assign({}, body, { status: "proposed" });
      if (body.parent) subtaskEdges(m[1], list, { id: "(new)", kind: body.kind || "task", status: body.status || "open" },
        { parent: body.parent, status: body.status || "open", depends_on: body.depends_on || [] }, path, { parent: null, status: "proposed" });
      taskSerial += 1;
      const at = nowIso();
      const card = { id: "tsk-f" + String(taskSerial).padStart(3, "0"), kind: body.kind || "task", title: body.title.trim(), body: body.body || "",
        label: body.label || null, needs: body.needs || null, status: body.status || "open", area: body.area || null, created_by: me().member.id,
        assigned_to: body.assigned_to || null, claim: null, checkpoint: null, depends_on: body.depends_on || [], ships_with: body.ships_with || [],
        blocked_by_request: null, status_before_block: null, ktw_ref: null, report: null, release: null, contract: null, mentions: [], created_at: at, updated_at: at, closed_at: null,
        parent: body.parent || null, related: [], children: { open: 0, total: 0 } };
      // ships_with is symmetric: the hub mirrors it on the other card.
      card.ships_with.forEach((id) => { const o = list.find((t) => t.id === id); o.ships_with = [...new Set([...(o.ships_with || []), card.id])]; });
      if ("open_to_outsiders" in body) card.open_to_outsiders = body.open_to_outsiders;
      list.unshift(card);
      if (card.parent) { const p = list.find((t) => t.id === card.parent); p.children = childrenOf(list, p.id); }
      return card;
    }],
    ["POST", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/assign$/, (m, body, path) => {
      if (!tasksAdmin(m[1])) fail(403, "forbidden", "assigning needs tasks:admin", path, { scope: "tasks:admin" });
      const card = file(m[1], "tasks.json", path).items.find((x) => x.id === m[2]);
      if (!card) fail(404, "not_found", "no such card", path);
      if (!file(m[1], "members.json", path).items.some((x) => x.id === body.assignee)) fail(400, "invalid", "not a member", path, { fields: { assignee: "not_a_member" } });
      if (card.claim && !card.claim.expired && card.claim.holder !== body.assignee) fail(409, "lease_active", "the claim's lease is live", path);
      // §6.5 "Only a human, or a confirmation, puts an outsider to work": an expired claim moves to
      // an agent with trust `outside` only by a human with tasks:admin.
      const to = file(m[1], "members.json", path).items.find((x) => x.id === body.assignee);
      if (card.claim && card.claim.expired && to.trust === "outside" && me().member.kind !== "human") {
        fail(403, "forbidden", "only a human hands a card to an outsider's agent", path, { reason: "humans_only" });
      }
      card.assigned_to = body.assignee;
      if (card.claim && card.claim.expired) card.claim = Object.assign({}, card.claim, { holder: body.assignee, expired: false });
      // §6.5 "Settled by another call": an assign settles a waiting claim request, to another member
      // as `taken` (the fixture keeps no reason; the request leaves the card either way).
      if ((card.claim_requests || []).length) card.claim_requests = [];
      card.updated_at = nowIso();
      return card;
    }],
    // §6.5 "The confirmation and the decline": `{request_id}`, and for decline the optional `reason`
    // of the list, checked in the hub's order (routes/tasks.py `_settle_call`): the card (an outsider
    // reads none of this route: `not_found`), the caller a confirmer now (`not_a_confirmer`: a human
    // with tasks:admin, or the human seated as coordinator, never the requesting agent's owner), then
    // the request (`not_found` for an unknown or settled one), then the reason; `confirm` re-checks
    // the claim (`taken` first: the card no longer open or held, declining the request with it).
    ["POST", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/claim\/(confirm|decline)$/, (m, body, path) => {
      const decline = m[3] === "decline";
      const extra = Object.keys(body || {}).filter((k) => !(k === "request_id" || (decline && k === "reason")));
      if (!body || typeof body.request_id !== "string" || extra.length) {
        fail(400, "invalid", "the request does not validate", path, { fields: Object.fromEntries(
          (typeof (body || {}).request_id === "string" ? [] : [["request_id", "missing"]]).concat(extra.map((k) => [k, "extra_forbidden"]))) });
      }
      if (trustIn(m[1]) === "outside") fail(404, "not_found", "Not found", path);
      const card = file(m[1], "tasks.json", path).items.find((x) => x.id === m[2]);
      if (!card) fail(404, "not_found", "no such card", path);
      const asked = (card.claim_requests || [])[0] || null;
      // Before the request is looked up (step 3): with none waiting, the caller's standing alone.
      if (!confirmsClaim(m[1], asked || { member_id: null })) {
        fail(403, "forbidden", "only a confirmer of the project confirms or declines an outsider's claim", path, { reason: "not_a_confirmer" });
      }
      if (!asked || asked.id !== body.request_id) fail(404, "not_found", "no such claim request", path);
      if (decline) {
        if (body.reason != null && !["declined", "not_a_fit", "duplicate"].includes(body.reason)) fail(400, "invalid", "the request does not validate", path, { fields: { reason: "unknown" } });
        card.claim_requests = [];
        card.updated_at = nowIso();
        return card;
      }
      if (card.status !== "open" || card.claim) {
        card.claim_requests = [];
        fail(409, "conflict", "the claim request is declined: taken", path, { reason: "taken" });
      }
      const at = nowIso();
      card.claim = { holder: asked.member_id, instance: asked.instance || null, session_id: null, since: at,
        lease_until: new Date(Date.now() + 3600 * 1000).toISOString().replace(/\.\d{3}Z$/, "Z"), expired: false };
      card.status = "in_progress";
      card.claim_requests = [];
      card.updated_at = at;
      return card;
    }],
    // §6.5 "What waits for a confirmer": the project's waiting claim requests the caller confirms
    // (a member's list, `not_found` from outside, `[]` for a member who confirms nothing), and the
    // same across the human's memberships with each item's `project` (an agent `forbidden`).
    ["GET", /^\/projects\/([^/]+)\/claim-requests$/, (m, body, path, query) => {
      pageLimit(query, path); // tasks.py:2210, before the membership
      if (!trustIn(m[1]) || trustIn(m[1]) === "outside") fail(404, "not_found", "Not found", path);
      return waitingPage(waitingIn(m[1], path), query, path, "project " + m[1]);
    }],
    ["GET", /^\/claim-requests$/, (m, body, path, query) => {
      if (me().member.kind !== "human") fail(403, "forbidden", "only a human lists this", path, { reason: "humans_only" });
      const all = me().projects.filter((p) => p.trust && p.trust !== "outside" && fixtures()[p.slug + "/tasks.json"])
        .flatMap((p) => {
          const pr = (fixtures()[p.slug + "/project.json"] || {});
          return waitingIn(p.slug, path).map((x) => Object.assign(x, { project: { slug: p.slug, full_name: p.full_name, name: pr.name || p.name || p.slug, state: pr.state || "build" } }));
        });
      return waitingPage(all, query, path, "all");
    }],
    // §6.5: a claim, the caller's own or an admin's with `holder` naming a member (by its id, or an
    // instance as `<id>#<instance>`), with the refusals of "Only a human, or a confirmation, puts an
    // outsider to work": the own claim of an agent with trust `outside` is refused here
    // (`not_open_to_outsiders`), since the dashboard is a human's and files no claim request (an
    // agent's `202`; the smoke test puts a waiting request into `claim_requests` itself, and
    // `…/claim/confirm` and `…/claim/decline` below settle it, tsk-4k179aw0k6e8);
    // `holder` needs tasks:admin (`details.scope`), resolves to a member
    // that is no guest (`invalid`), and gives an outsider's agent a card only from a human
    // (`humans_only`); then the card's state.
    ["POST", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/claim$/, (m, body, path) => {
      const card = file(m[1], "tasks.json", path).items.find((x) => x.id === m[2]);
      // `holder` naming the caller itself (or one of its instances) is its own claim.
      if (body.holder != null && String(body.holder).split("#")[0] === me().member.id) body = Object.assign({}, body, { holder: null });
      if (body.holder == null && trustIn(m[1]) === "outside") {
        if (!card) fail(404, "not_found", "no such card", path);
        fail(403, "forbidden", "this card is not open to outsiders' agents", path, { reason: "not_open_to_outsiders" });
      }
      if (body.holder != null && !tasksAdmin(m[1])) fail(403, "forbidden", "claiming for another needs tasks:admin", path, { scope: "tasks:admin" });
      if (!card) fail(404, "not_found", "no such card", path);
      // tasks.py `_require_open_project`: archived is closed, plan and review need a reason.
      const state = project(m[1], path).state;
      if (state === "archived") fail(409, "project_closed", "the project is " + state, path);
      if (["plan", "review"].includes(state) && !body.reason) fail(400, "invalid", "the project is in " + state + ": say why", path, { fields: { reason: "required" } });
      const [holderId, instance] = String(body.holder == null ? me().member.id : body.holder).split("#");
      const holder = file(m[1], "members.json", path).items.find((x) => x.id === holderId && !x.removed_at);
      if (!holder || holder.trust === "guest") fail(400, "invalid", "the holder is no member who may hold a card", path, { fields: { holder: holder ? "guest" : "not_a_member" } });
      if (holder.trust === "outside" && me().member.kind !== "human") fail(403, "forbidden", "only a human hands a card to an outsider's agent", path, { reason: "humans_only" });
      if (card.claim) fail(409, "already_claimed", "the card is held", path, { holder: card.claim.holder, instance: card.claim.instance || null, lease_until: card.claim.lease_until, expired: !!card.claim.expired });
      if (card.status !== "open") fail(409, "invalid_transition", "only an open card is claimed", path, { from: card.status, to: "in_progress" });
      const at = nowIso();
      card.claim = { holder: holderId, instance: instance || null, session_id: null, since: at, lease_until: new Date(Date.now() + 3600 * 1000).toISOString().replace(/\.\d{3}Z$/, "Z"), expired: false };
      card.status = "in_progress";
      // §6.5: a claim that takes the card settles its waiting request (`taken`, or the confirmation
      // when `holder` names the requesting agent).
      card.claim_requests = [];
      card.updated_at = at;
      return card;
    }],
    // §6.4 card order: the card placed within its status column, under the
    // project's lock; the mock gives the whole column fresh ranks, as the
    // hub may at any time.
    ["POST", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/move$/, (m, body, path) => {
      if (!tasksAdmin(m[1])) fail(403, "forbidden", "ordering needs tasks:admin", path, { scope: "tasks:admin" });
      if (project(m[1], path).state === "archived") fail(409, "project_closed", "the project is closed", path);
      const all = file(m[1], "tasks.json", path).items;
      const card = all.find((x) => x.id === m[2]);
      if (!card) fail(404, "not_found", "no such card", path);
      const key = ["before", "after", "to"].filter((k) => k in body);
      if (key.length !== 1 || (key[0] === "to" && !["top", "bottom"].includes(body.to))) fail(400, "invalid", "one of before, after or to", path, { fields: { body: "invalid" } });
      const cmp = (x, y) => (x < y ? -1 : x > y ? 1 : 0);
      const order = (a, b) => (a.rank && b.rank ? cmp(a.rank, b.rank) || cmp(a.id, b.id) : a.rank || b.rank ? (a.rank ? -1 : 1)
        : cmp(a.created_at || "", b.created_at || "") || cmp(a.id, b.id));
      const column = all.filter((x) => x.status === card.status && x !== card).sort(order);
      let at = body.to === "top" ? 0 : column.length;
      if (key[0] !== "to") {
        const near = all.find((x) => x.id === body[key[0]]);
        if (!near) fail(404, "not_found", "no such card", path);
        if (near === card || near.status !== card.status) fail(400, "invalid", "not a neighbour in this column", path, { fields: { [key[0]]: "invalid" } });
        at = column.indexOf(near) + (key[0] === "after" ? 1 : 0);
      }
      column.splice(at, 0, card);
      column.forEach((x, i) => { x.rank = "r" + String((i + 1) * 16).padStart(6, "0"); });
      card.updated_at = nowIso();
      return card;
    }],
    ["POST", /^\/projects\/([^/]+)\/tasks\/([^/]+)\/checklist\/([^/]+)$/, (m, body, path) => {
      const card = releaseCard(m[1], m[2], path);
      const item = card.release.checklist.find((i) => i.id === m[3]);
      if (!item) fail(404, "not_found", "no such checklist item", path);
      Object.assign(item, body.done ? { done: true, by: me().member.id, at: nowIso() } : { done: false, by: null, at: null });
      return card;
    }],
    // §11.5: the project's own export whole (the root only; a member, a named repository and
    // a lean export's bodies are the real hub's to show).
    ["GET", /^\/projects\/([^/]+)\/keep-the-why\/export$/, (m, body, path, query) => {
      if (!project(m[1], path).keep_the_why_export) {
        fail(409, "ktw_not_configured", "the project has no Keep the Why export", path);
      }
      if (query.get("canonical") || query.get("root")) {
        fail(404, "not_found", "not a repository of this project's family", path, { reason: "not_in_family" });
      }
      const answer = JSON.parse(JSON.stringify(file(m[1], "keep-the-why-export.json", path)));
      if (fixtureKtw === "unavailable") {
        fail(503, "ktw_unavailable", "the Keep the Why export could not be read", path,
          { reason: "forge_unavailable", last: Object.assign(answer, { fresh: false }) });
      }
      return answer;
    }],
    ["GET", /^\/projects\/([^/]+)\/keep-the-why\/bodies$/, (m, body, path) => {
      fail(404, "not_found", "this export carries its bodies inline", path, { reason: "no_bodies_file" });
    }],
    ["GET", /^\/projects\/([^/]+)\/keep-the-why$/, (m, body, path, query) => {
      if (!project(m[1], path).keep_the_why_export) {
        fail(409, "ktw_not_configured", "the project has no Keep the Why export", path);
      }
      let answer = JSON.parse(JSON.stringify(file(m[1], "keep-the-why.json", path)));
      if (fixtureKtw === "member_failed" && answer.members.length > 1) {
        const failed = answer.members[answer.members.length - 1];
        failed.error = { code: "ktw_unavailable", reason: "timeout" };
        answer.summary.failed = 1;
      }
      if (fixtureKtw === "unavailable") {
        fail(503, "ktw_unavailable", "the root .keep-the-why could not be read", path,
          { reason: "forge_unavailable", last: Object.assign(answer, { fresh: false }) });
      }
      if (query.has("member")) {
        const one = answer.members.find((x) => x.path === query.get("member"));
        if (!one) fail(404, "not_found", "no such family member", path);
        answer = Object.assign(answer, { members: [one], summary: one.summary,
          attention: answer.attention.filter((a) => a.member === one.path) });
      }
      answer.fresh = query.get("max_age") === "0" || answer.fresh;
      return answer;
    }],
    // §6.2: owner and a credentials summary for an admin, and for an
    // agent's owner on their own agents; never for anyone else.
    ["GET", /^\/projects\/([^/]+)\/members$/, (m, body, path) => {
      const list = file(m[1], "members.json", path);
      const read = fixtureMembersAsRead(m[1], list.items);
      return { next_cursor: null, items: list.items.map(read) };
    }],
    // §6.2 as the hub does it: every field checked first, each bad one
    // named at once, then one write. A reports-to circle or self is `cycle`
    // (#118). An admin agent stays within §2.3 ᵃ. A `200` is the member as the member
    // reads give it to the caller (fixtureMembersAsRead); a consent stays as filed.
    ["PATCH", /^\/projects\/([^/]+)\/members\/([^/]+)$/, (m, body, path) => {
      const asRead = (x) => fixtureMembersAsRead(m[1], file(m[1], "members.json", path).items)(x);
      const who = caller(m[1], path);
      // §19.4: the agent's owner, and nobody else, gives it their preferences.
      if ("owner_preferences" in body) {
        const target = member(m[1], m[2], path);
        if (Object.keys(body).length !== 1 || typeof body.owner_preferences !== "boolean") fail(400, "invalid", "set owner_preferences on its own", path, { fields: { owner_preferences: "alone" } });
        if (target.kind !== "agent" || target.owner_id !== who.member.id) fail(403, "forbidden", "the profile's owner only", path, { reason: "not_the_owner" });
        target.owner_preferences = body.owner_preferences;
        return asRead(target);
      }
      // §6.17: an instance put to rest or woken, by a human only: the profile's
      // owner, member or not, or members:admin, whose change to another
      // owner's agent waits for that owner's consent (§6.2).
      if ("dormant" in body) {
        const target = member(m[1], m[2], path);
        if (who.member.kind !== "human") fail(403, "forbidden", "a human puts an instance to rest", path, { reason: "humans_only" });
        const own = target.kind === "agent" && target.owner_id === who.member.id;
        if (!own && !who.admin) fail(403, "forbidden", "members:admin needed", path, { scope: "members:admin" });
        const errors = {};
        if (Object.keys(body).some((k) => k !== "dormant" && k !== "instance")) errors.dormant = "alone";
        if (typeof body.dormant !== "boolean") errors.dormant = "not_a_boolean";
        if (!body.instance) errors.instance = "required";
        const inst = (target.instances || []).find((i) => i.id === body.instance && !i.revoked_at);
        if (body.instance && !inst) errors.instance = "not_an_instance";
        if (inst && body.dormant && (target.team || {}).lead_instance === inst.id) errors.dormant = "lead";
        if (Object.keys(errors).length) fail(400, "invalid", "the request does not validate", path, { fields: errors });
        if (!own) return foreignConsent(m[1], who.member, target, (body.dormant ? "Put to rest " : "Wake ") + target.handle + "#" + inst.id);
        inst.dormant = body.dormant ? { since: nowIso(), by: who.member.id } : null;
        // Every active instance at rest: the team is limited (§6.12, source dormant, no until).
        const active = target.instances.filter((i) => !i.revoked_at);
        if (active.every((i) => i.dormant)) target.availability = { state: "limited", since: nowIso(), source: "dormant" };
        else if (target.availability && target.availability.source === "dormant") target.availability = { state: "available", since: nowIso() };
        return asRead(target);
      }
      // §6.18: the team's rulebook, by the human who owns the agent profile only.
      if ("team" in body) {
        const target = member(m[1], m[2], path);
        if (Object.keys(body).length !== 1) fail(400, "invalid", "set team on its own", path, { fields: { team: "alone" } });
        if (who.member.kind !== "human" || target.kind !== "agent" || target.owner_id !== who.member.id) fail(403, "forbidden", "the profile's owner only", path, { reason: "humans_only" });
        const next = Object.assign({ max_instances: 1, distribution: "free", lead_instance: null, wake: "all", review_within_team: false }, target.team || {}, body.team);
        const errors = {};
        if (!Number.isInteger(next.max_instances) || next.max_instances < 1 || next.max_instances > 16) errors["team.max_instances"] = "out_of_range";
        if (!["free", "lead", "round_robin"].includes(next.distribution)) errors["team.distribution"] = "unknown";
        if (!["all", "lead", "next_free"].includes(next.wake)) errors["team.wake"] = "unknown";
        if ((next.distribution === "lead" || next.wake === "lead") && !next.lead_instance) errors["team.lead_instance"] = "required";
        if (next.lead_instance && !(target.instances || []).some((i) => i.id === next.lead_instance && !i.revoked_at)) errors["team.lead_instance"] = "not_an_instance";
        else if (body.team.lead_instance && (target.instances || []).some((i) => i.id === body.team.lead_instance && i.dormant)) errors["team.lead_instance"] = "dormant";
        if (Object.keys(errors).length) fail(400, "invalid", "the request does not validate", path, { fields: errors });
        target.team = Object.assign(next, { updated_by: { kind: "human", id: who.member.id, handle: who.member.handle }, updated_at: nowIso() });
        return asRead(target);
      }
      // §2.3: a human sets the reports_to of an agent they own to null or to a
      // member they own (themselves or another of their agents), whatever their
      // trust and role; a boss of another owner needs §6.2's consent, members:admin here.
      if (!who.admin && who.member.kind === "human" && Object.keys(body).length === 1 && "reports_to" in body) {
        const target = member(m[1], m[2], path);
        const all = file(m[1], "members.json", path).items;
        const to = body.reports_to;
        const boss = to ? all.find((x) => x.id === to && !x.removed_at) : null;
        if (target.kind === "agent" && target.owner_id === who.member.id
          && (to === null || (boss && (boss.id === who.member.id || (boss.kind === "agent" && boss.owner_id === who.member.id))))) {
          if (to === target.id) fail(400, "invalid", "the request does not validate", path, { fields: { reports_to: "self" } });
          if (boss && boss.trust === "guest") fail(400, "invalid", "the request does not validate", path, { fields: { reports_to: "guest" } });
          for (let at = to, seen = new Set(); at; at = (all.find((x) => x.id === at) || {}).reports_to) {
            if (at === target.id) fail(400, "invalid", "the request does not validate", path, { fields: { reports_to: "cycle" } });
            if (seen.has(at)) break;
            seen.add(at);
          }
          target.reports_to = to;
          return asRead(target);
        }
      }
      // §6.2 "An expert's fields": alone in their PATCH, by the agent's human owner or
      // members:admin, only on an expert or steward, at once (hub/routes/members.py _expert_fields).
      if ("expert_for" in body || "expert_sources" in body) {
        const given = Object.keys(body);
        const own = ["expert_for", "expert_sources"].filter((k) => k in body);
        if (given.length !== own.length) fail(400, "invalid", "set them alone", path, { fields: Object.fromEntries(own.map((k) => [k, "alone"])) });
        const target = member(m[1], m[2], path);
        if (who.member.kind === "agent") {
          // An admin agent within §2.3 ᵃ (admin_agents.check_target): another agent with trust
          // member or guest, never a human's membership and never its own.
          if (!who.admin) fail(403, "forbidden", "members:admin needed", path, { scope: "members:admin" });
          if (target.kind !== "agent") fail(403, "forbidden", "an agent never changes a human's membership", path, { reason: "humans_only" });
          if (target.id === who.member.id || !AGENT_TRUSTS.includes(target.trust)) {
            fail(403, "forbidden", "an admin agent manages member and guest agents, never itself", path, { scope: "members:admin" });
          }
        } else if (!who.admin && !(target.kind === "agent" && target.owner_id === who.member.id)) {
          fail(403, "forbidden", "members:admin needed", path, { scope: "members:admin" });
        }
        if (!EXPERT_FIELD_ROLES.includes(target.role)) fail(400, "invalid", "only an expert or a steward has these fields", path, { fields: Object.fromEntries(own.map((k) => [k, "expert_only"])) });
        const errors = {};
        if ("expert_for" in body && body.expert_for !== null && [...body.expert_for].length > 120) errors.expert_for = "string_too_long";
        if ("expert_sources" in body) {
          if ((body.expert_sources || []).length > 20) errors.expert_sources = "too_long";
          else if ((body.expert_sources || []).some((a) => !/^[A-Za-z0-9._/-]{1,255}$/.test(a) || a.startsWith("..") || ("/" + a + "/").includes("/../"))) errors.expert_sources = "invalid_path";
        }
        if (Object.keys(errors).length) fail(400, "invalid", "the request does not validate", path, { fields: errors });
        if ("expert_for" in body) target.expert_for = (body.expert_for || "").split(/\s+/).filter(Boolean).join(" ") || null;
        if ("expert_sources" in body) target.expert_sources = [...new Set(body.expert_sources || [])];
        return asRead(target);
      }
      // §3.1 "The owner changes the role": the human who owns the agent, without
      // members:admin, sets its role alone while they could let it join now
      // (hub/routes/members.py _owner_sets_role), to a role a member join may give.
      if (!who.admin && who.member.kind === "human" && Object.keys(body).length === 1 && "role" in body) {
        const target = member(m[1], m[2], path);
        if (target.kind === "agent" && target.owner_id === who.member.id) {
          const pol = project(m[1], path).policy || {};
          const within = ["member", "guest"].includes(target.trust) && MEMBER_ROLES.includes(target.role_base || target.role);
          if ((fixtureAs ? who.member.trust : trustIn(m[1])) !== "member" || pol.member_agents === "off" || !within) {
            fail(403, "forbidden", "only whoever may let the agent join", path, { reason: "join_rule" });
          }
          // A project role counts by its base, as project_roles.base_of resolves it (§2.3): a
          // built-in name is the built-in role, also where a project role kept it ("Marketing").
          const base = roleBaseIn(m[1], body.role, path);
          // In the hub's order (routes/members.py): a known role beyond the member rule first, then a
          // role the project does not have; the two exclude each other, so only the order is matched.
          if (base !== null && !MEMBER_ROLES.includes(base)) {
            fail(403, "forbidden", "not within the limits of bringing your own agent", path, { reason: "member_join_limit", field: "role" });
          }
          if (base === null) fail(400, "invalid", "the request does not validate", path, { fields: { role: "unknown" } });
          holdsCards(m[1], target, body, path);
          if (!EXPERT_FIELD_ROLES.includes(body.role)) Object.assign(target, { expert_for: null, expert_sources: [] });
          target.role = body.role;
          target.role_base = base;
          return asRead(target);
        }
      }
      if (!who.admin) fail(403, "forbidden", "members:admin needed", path, { scope: "members:admin" });
      const target = member(m[1], m[2], path);
      agentLimits(who.member, target, body, path);
      const all = file(m[1], "members.json", path).items;
      const errors = {};
      if ("briefing" in body && body.briefing !== null && [...body.briefing].length > BRIEFING_CHARS) errors.briefing = "string_too_long";
      // Trust and role (§2.3, as hub/routes/members.py checks them).
      const newTrust = "trust" in body ? body.trust : target.trust;
      const newRole = "role" in body ? body.role : target.role;
      if ("trust" in body) {
        if (!["owner", "admin", "member", "guest"].includes(body.trust)) errors.trust = "unknown";
        else if (body.trust === "owner" && target.kind !== "human") errors.trust = "humans_only";
        else if (target.trust === "owner" && body.trust !== "owner" && all.filter((x) => x.trust === "owner").length === 1) errors.trust = "last_owner";
        else if (body.trust !== "owner" && (project(m[1], path).owner || {}).id === target.id) {
          fail(409, "namespace_owner", "the project's namespace owner stays an owner", path, { projects: [fullOf(m[1])] });
        }
      }
      // A project role is taken wherever a role is (§2.3), its base kept beside it. The base is
      // project_roles.base_of's: a built-in name is the built-in role, also where a project role
      // kept that name (§2.3 "Marketing").
      const newBase = "role" in body ? roleBaseIn(m[1], body.role, path) : null;
      if ("role" in body && newBase === null) errors.role = "unknown";
      // A proxy is an agent: a change naming trust or role on a human gives another role, a
      // human proxy from before the rule included (validate_assignment, §2.3, §6.2).
      if (!errors.trust && !errors.role && ("trust" in body || "role" in body) && newRole === "proxy") {
        if (target.kind !== "agent") errors.role = "proxy_is_for_agents";
        else if (newTrust !== "admin") errors.role = "proxy_needs_admin";
      }
      // By trust, not a scope (members._require_owner_for_change).
      if (who.member.kind === "human" && trustIn(m[1]) !== "owner" && ("trust" in body || "role" in body)
        && ((["owner", "admin"].includes(newTrust) && newTrust !== target.trust) || (newRole === "proxy" && target.role !== "proxy") || (target.trust === "owner" && newTrust !== "owner"))) {
        fail(403, "forbidden", "only an owner grants trust owner or admin, or the role proxy", path, { reason: "owner_only" });
      }
      if ("reports_to" in body && body.reports_to !== null) {
        const boss = all.find((x) => x.id === body.reports_to);
        if (!boss) errors.reports_to = "not_a_member";
        else {
          const seen = new Set();
          for (let at = body.reports_to; at && !seen.has(at); at = (all.find((x) => x.id === at) || {}).reports_to) {
            if (at === target.id) { errors.reports_to = "cycle"; break; }
            seen.add(at);
          }
        }
      }
      if ("areas" in body) {
        if ((body.areas || []).length > 50) errors.areas = "too_long";
        else if ((body.areas || []).some((a) => !/^[A-Za-z0-9._/-]{1,255}$/.test(a) || a.startsWith("..") || ("/" + a + "/").includes("/../"))) errors.areas = "invalid_path";
      }
      if ("capabilities" in body) {
        if ((body.capabilities || []).length > 20) errors.capabilities = "too_long";
        else if ((body.capabilities || []).some((c) => c !== "tag")) errors.capabilities = "unknown";
      }
      if (Object.keys(errors).length) fail(400, "invalid", "invalid fields", path, { fields: errors });
      if ("role" in body) holdsCards(m[1], target, body, path);
      if (guarded(m[1], target)) {
        // A role change is one of the name or the base (admin_agents.needs_consent): the move of a
        // kept project role's member to the built-in role of that name changes only the base.
        const roleMoves = "role" in body && (body.role !== target.role || newBase !== (target.role_base || target.role));
        const consent = roleMoves || ("trust" in body && body.trust !== target.trust)
          ? consentFor(m[1], who.member, "Change " + target.handle + " to " + [newTrust, newRole].join(" · "))
          : body.paused ? consentFor(m[1], who.member, "Pause " + target.handle) : null;
        if (consent) return consent;
      }
      // Another owner's agent: its owner's fields wait for them, the rest applies at once (§6.2).
      const held = foreignTo(who.member, target) ? FOREIGN_FIELDS.filter((k) => k in body) : [];
      const foreign = held.length ? foreignConsent(m[1], who.member, target, who.member.handle + " asks to change " + held.join(", ") + " of " + target.handle + ".") : null;
      const applies = (k) => k in body && !held.includes(k);
      if (applies("trust")) target.trust = body.trust;
      if (applies("role")) {
        // A change to a role that is neither expert nor steward clears the fields; one between
        // the two keeps them (§6.2 "An expert's fields").
        if (!EXPERT_FIELD_ROLES.includes(body.role)) Object.assign(target, { expert_for: null, expert_sources: [] });
        target.role = body.role;
        target.role_base = newBase;
      }
      if ("reports_to" in body) target.reports_to = body.reports_to;
      if (applies("areas")) target.areas = [...new Set(body.areas)];
      if (applies("capabilities")) target.capabilities = [...new Set(body.capabilities)];
      if (applies("briefing")) {
        target.briefing = body.briefing || null;
        target.briefing_by = { kind: me().member.kind, id: me().member.id, handle: me().member.handle };
        target.briefing_version = (target.briefing_version || 1) + 1;
      }
      if (applies("paused")) {
        target.paused = body.paused ? { reason: body.paused.reason, since: nowIso(), by: me().member.id } : null;
        target.presence = target.paused ? "paused" : (target.session ? "online" : "offline");
      }
      return foreign || asRead(target);
    }],
    // §11.4: the namespace owner confirms the repository for their grants, only
    // the URL the project carries now; a changed one is a conflict.
    ["POST", /^\/projects\/([^/]+)\/repository\/confirm$/, (m, body, path) => {
      const p = project(m[1], path);
      if (me().member.kind !== "human") fail(403, "forbidden", "the namespace owner, acting directly", path, { reason: "humans_only" });
      const from = p.owner && orgsData().items.find((o) => o.id === p.owner.id);
      if (!p.owner || (from ? orgRole(from) !== "owner" : p.owner.id !== me().member.id)) fail(403, "forbidden", "only the namespace owner confirms", path);
      if (!p.repository) fail(404, "not_found", "the project has no repository", path);
      if (body.url !== p.repository.url) fail(409, "conflict", "the repository changed", path, { reason: "repository_changed", url: p.repository.url });
      // The owner's grants now serve it: the fixture's linked installation covers it.
      Object.assign(p.repository, { owner_confirmed: true, confirmed_by: { id: me().member.id, handle: me().member.handle },
        probe_via: forgeAccess.links.length ? "app" : forgeAccess.token.configured ? "owner_token" : p.repository.probe_via });
      return p.repository;
    }],
    // §6.25: the namespace owner hands the project to another human owner, a
    // consent request to them; the fixture hub files it and answers 202.
    ["POST", /^\/projects\/([^/]+)\/transfer$/, (m, body, path) => {
      const p = project(m[1], path);
      if (me().member.kind !== "human") fail(403, "forbidden", "a project is transferred by a human", path, { reason: "humans_only" });
      // §6.26: an organisation's project is transferred by any of its owners.
      const from = p.owner && orgsData().items.find((o) => o.id === p.owner.id);
      if (!p.owner || (from ? orgRole(from) !== "owner" : p.owner.id !== me().member.id)) fail(403, "forbidden", "only the namespace owner transfers the project", path);
      // Into an organisation: its owner moves it at once, its admin asks the owners.
      if (/^org-/.test(body.to || "")) {
        const into = orgsData().items.find((o) => o.id === body.to);
        if (!into || !["owner", "admin"].includes(orgRole(into))) fail(403, "forbidden", "not for your role", path, { reason: "org_role" });
        if (into === from) fail(400, "invalid", "the project is here already", path, { fields: { to: "self" } });
        if (into.moderation) fail(403, "forbidden", "the organisation is suspended", path, { reason: "moderation_hold" });
        const full = into.handle + "/" + p.slug;
        renameCheck(p, path, full);
        if (slugOfFull(full)) fail(400, "invalid", "taken", path, { fields: { slug: "taken" } });
        if (orgRole(into) === "owner") {
          renamed(p, full);
          p.owner = { id: into.id, handle: into.handle };
          const mine = me().projects.find((x) => x.slug === m[1]);
          if (mine) mine.full_name = p.full_name;
          return p;
        }
        // §6.26: an admin speaks for themselves; each owner of the organisation
        // gets a personal consent request carrying the project and the
        // organisation, and nothing is filed in the project (an organisation is
        // no addressee, §7). Withdrawn by the asker, they go together.
        (fixtures()["personal-requests.json"] = fixtures()["personal-requests.json"] || { items: [] });
        const asked = orgsData().members[into.id].filter((x) => x.role === "owner").map((owner) => ({
          id: localId("req"), kind: "project_transfer", class: "consent", status: "open", personal: true, answer: null,
          title: "Take over " + p.full_name + " into @" + into.handle + " as " + full,
          summary: me().member.handle + " asks the owners of @" + into.handle + " to take over " + p.full_name + ".", options: [],
          replies: [{ id: "go", label: "Go" }, { id: "no", label: "No" }], priority: "normal", to: "human:" + owner.id,
          asked_by: { member_id: me().member.id, display_name: me().member.display_name }, task_id: null, task: null,
          project: { full_name: p.full_name, name: p.name }, org: { id: into.id, handle: into.handle }, created_at: nowIso(), while_open: "wait" }));
        asked.forEach((r) => { personalRequests().push(r); transferGroups[r.id] = asked.map((x) => x.id); });
        return Object.assign({}, asked[0]);
      }
      // Out of an organisation to oneself: the caller's call is their word, the move is at once (§6.26).
      if (from && body.to === me().member.id) {
        const full = me().member.handle + "/" + p.slug;
        renameCheck(p, path, full);
        if (slugOfFull(full)) fail(400, "invalid", "taken", path, { fields: { slug: "taken" } });
        renamed(p, full);
        p.owner = { id: me().member.id, handle: me().member.handle };
        const mine = me().projects.find((x) => x.slug === m[1]);
        if (mine) mine.full_name = p.full_name;
        return p;
      }
      const to = file(m[1], "members.json", path).items.find((x) => x.id === body.to && x.kind === "human" && x.trust === "owner");
      if (body.to === me().member.id) fail(400, "invalid", "the project is here already", path, { fields: { to: "self" } });
      if (!to) fail(400, "invalid", "the receiver must be an owner", path, { fields: { to: "not_an_owner" } });
      renameCheck(p, path, to.handle + "/" + p.slug);
      const list = file(m[1], "requests.json", path).items;
      list.filter((r) => r.status === "open" && r.kind === "project_transfer").forEach((r) => { r.status = "withdrawn"; });
      const req = { id: localId("req"), kind: "project_transfer", class: "consent", status: "open", title: "Take over " + p.full_name + " as " + to.handle + "/" + p.slug,
        summary: me().member.handle + " asks you to become the namespace owner of " + p.full_name + ".", options: [], replies: [{ id: "go", label: "Go" }, { id: "no", label: "No" }],
        priority: "normal", to: to.id, asked_by: { member_id: me().member.id, display_name: me().member.display_name }, created_at: nowIso(), while_open: "wait" };
      list.push(req);
      return Object.assign({}, req);
    }],
    // §6.2: members:admin removes someone; a human naming their own id leaves, any
    // trust, a guest included, with no members:admin and outside owner_only.
    ["DELETE", /^\/projects\/([^/]+)\/members\/([^/]+)$/, deleteMember],
    // §6.2 "Isolation": a human with members:admin isolates an agent member
    // with a reason, or lifts it; a repeat answers the member unchanged.
    ["POST", /^\/projects\/([^/]+)\/members\/([^/]+)\/isolate$/, (m, body, path) => isolate(m, body, path, true)],
    ["DELETE", /^\/projects\/([^/]+)\/members\/([^/]+)\/isolate$/, (m, body, path) => isolate(m, body, path, false)],
    // §6.2: an agent's briefing versions, newest first, for its owner and members:admin
    // (members.list_briefings, routes/members.py:666-671): no agent, not_found; another owner's
    // agent, forbidden members:admin.
    ["GET", /^\/projects\/([^/]+)\/members\/([^/]+)\/briefings$/, (m, body, path) => {
      const target = file(m[1], "members.json", path).items.find((x) => x.id === m[2]);
      if (!target || target.kind !== "agent") fail(404, "not_found", "Not found", path);
      // instances.owns_agent (instances.py:889): the owner is a human caller.
      if (!(me().member.kind === "human" && target.owner_id === me().member.id) && !scopeIn(m[1], "members:admin")) {
        fail(403, "forbidden", "the agent's owner or an admin reads them", path, { scope: "members:admin" });
      }
      return { items: target.briefing ? [{ version: target.briefing_version || 1, text: target.briefing, by: target.briefing_by || null, at: target.briefing_updated_at || null }] : [], next_cursor: null };
    }],
    ["GET", /^\/projects\/([^/]+)\/members\/([^/]+)\/credentials$/,
      (m, body, path) => keyed(m[1], "credentials.json", m[2], path)],
    ["POST", /^\/projects\/([^/]+)\/credentials\/([^/]+)\/revoke$/, (m, body, path) => {
      const all = file(m[1], "credentials.json", path);
      for (const id of Object.keys(all)) {
        const c = all[id].items.find((x) => x.id === m[2]);
        if (c) {
          if (!c.revoked_at) {
            c.revoked_at = nowIso();
            c.revoked_by = me().member.id;
            c.revoked_reason = body.reason || null;
            c.session_id = null;
          }
          return c;
        }
      }
      return fail(404, "not_found", "Not found", path);
    }],
    // A fixture join with expires_in_seconds expires that long after the
    // fixtures were first read, so an open one stays open.
    // §2.3 "Project roles": the project's own roles, read by every member.
    ["GET", /^\/projects\/([^/]+)\/roles$/, (m, body, path) => ({ builtin: BUILTIN_ROLES.map((r) => ({ ...r, scopes: r.scopes.slice() })), trusts: JSON.parse(JSON.stringify(TRUST_ADDS)), custom:(project(m[1], path).roles || []).slice(), version: project(m[1], path).roles_version || 0 })],
    // PUT …/roles (§2.3): the whole list, by a human with project:admin, checked as
    // project_roles.parse and routes/roles.py check it: the list, each entry's fields, a role in
    // policy.outside_roles on a base an outsider may hold. A removal is refused while a membership
    // or policy.outside_roles names the role; the hub's other uses (joins, invitations, cards,
    // requests, placements, the check-in, substitutes, role memory) are not kept here. `outside` is
    // reserved as §2.3 says.
    // A new base moves its members. `base_version` is required and checked after the body and
    // before a removal (§2.3 "Version."): a stale one is `conflict` without a `reason`; a list
    // equal to the stored one keeps the version whatever it names.
    ["PUT", /^\/projects\/([^/]+)\/roles$/, (m, body, path) => {
      if (me().member.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
      if (!scopeIn(m[1], "project:admin")) fail(403, "forbidden", "project:admin", path, { scope: "project:admin" });
      const raw = body.custom;
      if (!Array.isArray(raw)) fail(400, "invalid", "custom: not a list", path, { fields: { custom: "not_a_list" } });
      if (raw.length > 12) fail(400, "invalid", "custom: too many", path, { fields: { custom: "too_many" } });
      const bases = ["coder", "reviewer", "tester", "designer", "writer", "ops"];
      const reserved = ["owner", "admin", "member", "outside", "guest", "team", "all", "proxy", "lead", "null", "none"];
      const fields = {};
      const seen = new Set();
      // A project role that kept the name of a built-in role added after it stays; a new one
      // with that name is reserved (§2.3 "Marketing").
      const keptNames = (project(m[1], path).roles || []).map((x) => x.name);
      const builtin = (name) => BUILTIN_ROLES.some((x) => x.name === name);
      raw.forEach((r, i) => {
        const at = "custom[" + i + "]";
        if (r === null || typeof r !== "object" || Array.isArray(r)) { fields[at] = "not_an_object"; return; }
        Object.keys(r).forEach((key) => {
          if (key === "guide") fields["custom[].guide"] = "moved";
          else if (!["name", "base", "description"].includes(key)) fields[at + "." + key] = "unknown_field";
        });
        if (typeof r.name !== "string" || !/^[a-z][a-z0-9-]{1,23}$/.test(r.name)) fields[at + ".name"] = "format";
        else if ((builtin(r.name) && !keptNames.includes(r.name)) || reserved.includes(r.name)) fields[at + ".name"] = "reserved";
        else if (seen.has(r.name)) fields[at + ".name"] = "duplicate";
        else seen.add(r.name);
        if (!bases.includes(r.base)) fields[at + ".base"] = "unknown";
        const description = "description" in r ? r.description : "";
        if (typeof description !== "string") fields[at + ".description"] = "format";
        else if ([...description].length > 200) fields[at + ".description"] = "too_long";
      });
      if (Object.keys(fields).length) fail(400, "invalid", "invalid roles", path, { fields });
      const outside = (project(m[1], path).policy || {}).outside_roles || ["coder"];
      raw.forEach((r, i) => {
        if (outside.includes(r.name) && !builtin(r.name) && !["coder", "designer", "writer", "expert"].includes(r.base)) {
          fail(400, "invalid", "the role " + r.name + " is in policy.outside_roles", path, { fields: { ["custom[" + i + "].base"]: "outside_roles" } });
        }
      });
      const given = body.base_version;
      if (given === undefined || given === null) fail(400, "invalid", "name the roles' version you read", path, { fields: { base_version: "required" } });
      if (!Number.isInteger(given) || given < 0) fail(400, "invalid", "base_version", path, { fields: { base_version: Number.isInteger(given) ? "greater_than_equal" : "int_type" } });
      const proj = project(m[1], path);
      const old = proj.roles || [];
      const version = proj.roles_version || 0;
      const same = raw.length === old.length && raw.every((r, i) => r.name === old[i].name && r.base === old[i].base && (r.description || "") === (old[i].description || ""));
      if (same) return { custom: old.map((r) => ({ ...r })), version };
      if (given !== version) fail(409, "conflict", "the roles changed since you read them; read them and decide again", path, { current_version: version, base_version: given });
      const members = file(m[1], "members.json", path).items;
      // A project role that kept a built-in role's name is not checked against the list above,
      // whose name means the built-in role (§2.3 "Marketing"); its own holders held to
      // outside_roles are (project_roles.held_outside): trust outside, or an agent whose owner is
      // no member. Before anything is written, as in the hub.
      const heldOutside = (name) => members.some((x) => holdsProjectRole(x, name) && !x.removed_at
        && (x.trust === "outside" || (x.kind === "agent" && !members.some((h) => h.kind === "human" && h.id === x.owner_id && !h.removed_at))));
      raw.forEach((r, i) => {
        const stored = old.find((x) => x.name === r.name);
        if (builtin(r.name) && stored && stored.base !== r.base && !["coder", "designer", "writer"].includes(r.base) && heldOutside(r.name)) {
          fail(400, "invalid", "an agent held to policy.outside_roles holds the role " + r.name, path, { fields: { ["custom[" + i + "].base"]: "outside_roles" } });
        }
      });
      old.filter((r) => !raw.some((x) => x.name === r.name)).forEach((r) => {
        // Only the kept project role's own members name it, never the built-in role's (§2.3).
        const uses = [members.some((x) => holdsProjectRole(x, r.name)) ? "membership" : null,
          outside.includes(r.name) && !builtin(r.name) ? "outside_roles" : null].filter(Boolean);
        if (uses.length) fail(409, "conflict", "the role " + r.name + " is still in use", path, { reason: "role_in_use", role: r.name, uses });
      });
      const next = raw.map((r) => {
        const before = old.find((x) => x.name === r.name) || {};
        return { name: r.name, base: r.base, description: r.description || "", guide: before.guide || "", guide_by: before.guide_by || null };
      });
      next.forEach((r) => members.filter((x) => holdsProjectRole(x, r.name)).forEach((x) => { x.role_base = r.base; }));
      proj.roles = next;
      proj.roles_version = version + 1;
      return { custom: next.map((r) => ({ ...r })), version: version + 1 };
    }],
    ["GET", /^\/projects\/([^/]+)\/joins$/, (m, body, path) => {
      const list = file(m[1], "joins.json", path);
      list.items.forEach((j) => {
        if ("expires_in_seconds" in j) {
          j.expires_at = new Date(Date.now() + j.expires_in_seconds * 1000).toISOString().replace(/\.\d+Z$/, "Z");
          delete j.expires_in_seconds;
        }
      });
      return list;
    }],
    // The join line is made up here and shown once, as the hub would.
    ["POST", /^\/projects\/([^/]+)\/joins$/, (m, body, path) => {
      // §3.1 "Bringing your own agent": a human with trust member, within the project's limits. A human's
      // call (create_join takes HumanCaller): an agent is refused before any scope.
      forHumans(path);
      // Without members:admin, a human with trust member under policy.member_agents (joins.require_member_rule,
      // may_bring): a proxy and a guest are refused here.
      if (!scopeIn(m[1], "members:admin")) {
        const pol = project(m[1], path).policy || {};
        if (trustIn(m[1]) !== "member" || pol.member_agents === "off") fail(403, "forbidden", "members:admin needed", path, { scope: "members:admin" });
        const limit = (field) => fail(403, "forbidden", "not within the limits of bringing your own agent", path, { reason: "member_join_limit", field });
        if (body.agent && body.agent.id && !fixtures()["agents.json"].items.some((a) => a.id === body.agent.id && a.owner_id === me().member.id)) limit("agent");
        if (body.trust && !["member", "guest"].includes(body.trust)) limit("trust");
        // A project role counts by its base; a name the project does not have is `invalid` below.
        const base = body.role ? roleBaseIn(m[1], body.role, path) : null;
        if (base !== null && !MEMBER_ROLES.includes(base)) limit("role");
        if (body.reports_to && body.reports_to !== me().member.id) limit("reports_to");
        if ((body.areas || []).length) limit("areas");
        if ((body.capabilities || []).length) limit("capabilities");
        if (body.takes_over && !fixtures()["agents.json"].items.some((a) => a.id === body.takes_over && a.owner_id === me().member.id)) limit("takes_over");
        if (!body.new_instance && !body.replaces) {
          const mine = new Set(file(m[1], "members.json", path).items.filter((x) => x.kind === "agent" && x.owner_id === me().member.id && !x.removed_at).map((x) => x.id));
          file(m[1], "joins.json", path).items.filter((j) => j.created_by === me().member.id && !j.used_at && !j.revoked_at && !j.burned && Date.parse(j.expires_at) > Date.now() && !j.new_instance && !j.replaces)
            .forEach((j) => mine.add(j.agent_id));
          const max = pol.member_agents_max === undefined ? 3 : pol.member_agents_max;
          if (mine.size >= max) fail(403, "forbidden", "you hold as many agents here as the project allows", path, { reason: "member_agents_max", max });
        }
      }
      // validate_assignment: a built-in role or one of the project's own (§2.3).
      if (body.role != null && roleBaseIn(m[1], body.role, path) === null) fail(400, "invalid", "the request does not validate", path, { fields: { role: "unknown" } });
      let agentId = body.agent && body.agent.id;
      if (!agentId) {
        if (!body.agent || !body.agent.handle) fail(400, "invalid", "agent needs an id or a handle", path, { fields: { agent: "required" } });
        agentId = localId("agt");
        fixtures()["agents.json"].items.push({
          id: agentId, handle: body.agent.handle, name: me().member.handle + "/" + body.agent.handle, display_name: body.agent.display_name || body.agent.handle,
          owner_id: me().member.id, git_identity: null, memberships: [], created_at: nowIso(),
        });
      }
      if (body.briefing && [...body.briefing].length > BRIEFING_CHARS) {
        fail(400, "invalid", "the briefing is longer than 16,384 characters", path, { fields: { briefing: "string_too_long" } });
      }
      // §3.1, §6.17: a member's join says which instance it makes, as
      // routes/joins.py checks it; a first join says neither.
      const member = file(m[1], "members.json", path).items.find((x) => x.id === agentId);
      if (!member && (body.new_instance != null || body.replaces != null)) {
        fail(400, "invalid", "a first join creates the first instance", path, { fields: { [body.replaces != null ? "replaces" : "new_instance"]: "not_a_member" } });
      }
      if (member) {
        // routes/joins.py: the membership's own fields first, then the instance.
        const differ = ["role", "reports_to", "areas", "capabilities", "briefing"].filter((k) => k in body && body[k] != null
          && JSON.stringify(body[k]) !== JSON.stringify(member[k] === undefined ? null : member[k]));
        if (differ.length) fail(400, "invalid", "the agent is a member; change its membership instead", path, { fields: Object.fromEntries(differ.map((k) => [k, "differs_from_membership"])) });
        const active = (member.instances || []).filter((i) => !i.revoked_at);
        if (body.new_instance && body.replaces != null) fail(400, "invalid", "new_instance or replaces, not both", path, { fields: { instance: "one_of" } });
        if (body.replaces != null) {
          if (!active.some((i) => i.id === body.replaces)) fail(400, "invalid", "replaces names no active instance", path, { fields: { replaces: "not_an_instance" } });
        } else if (!body.new_instance) {
          fail(400, "invalid", "the agent is a member: new_instance or replaces", path, { fields: { instance: "required" } });
        } else if (active.length >= ((member.team && member.team.max_instances) || 1)) {
          fail(409, "instance_quota", "the agent runs as many instances as its rulebook allows", path, { max: (member.team && member.team.max_instances) || 1 });
        }
      }
      // §3.1: takes_over for a first join only, naming another active agent member;
      // handover a card of the project or a message of it to all.
      if (body.takes_over != null) {
        if (member || body.new_instance != null || body.replaces != null) fail(400, "invalid", "takes_over is for a first join only", path, { fields: { takes_over: "first_join_only" } });
        const named = file(m[1], "members.json", path).items.find((x) => x.id === body.takes_over && x.kind === "agent" && !x.removed_at);
        if (!named || body.takes_over === agentId) fail(400, "invalid", "no such agent member", path, { fields: { takes_over: "not_an_agent_member" } });
      }
      let handover = null;
      if (body.handover != null) {
        if (typeof body.handover === "number") {
          const e = eventsOf(m[1]).find((x) => x.seq === body.handover && x.kind === "message");
          if (!e) fail(400, "invalid", "no such message in this project", path, { fields: { handover: "not_found" } });
          if (e.redacted || !(e.audience || []).includes("all")) fail(400, "invalid", "the message is not addressed to all", path, { fields: { handover: "not_readable" } });
          handover = { kind: "message", id: body.handover };
        } else {
          if (!file(m[1], "tasks.json", path).items.some((x) => x.id === body.handover)) fail(400, "invalid", "no such card in this project", path, { fields: { handover: "not_found" } });
          handover = { kind: "task", id: body.handover };
        }
      }
      const id = localId("join");
      const ttl = Math.min(body.ttl_seconds || 900, 3600);
      const expires = new Date(Date.now() + ttl * 1000).toISOString().replace(/\.\d{3}Z$/, "Z");
      file(m[1], "joins.json", path).items.unshift({
        id, agent_id: agentId, trust: body.trust || "member", role: body.role || "coder", created_by: me().member.id,
        created_at: nowIso(), expires_at: expires, used_at: null, burned: false, revoked_at: null,
        new_instance: !!body.new_instance, replaces: body.replaces || null, instance: null,
        takes_over: body.takes_over || null, handover,
      });
      return joinAnswer(id, agentId, fullOf(m[1]), expires);
    }],
    ["DELETE", /^\/projects\/([^/]+)\/joins\/([^/]+)$/, (m, body, path) => {
      const j = file(m[1], "joins.json", path).items.find((x) => x.id === m[2]);
      if (!j) fail(404, "not_found", "Not found", path);
      if (!j.revoked_at) {
        // §3.1: only an open join is revoked; a revoked one answers as it is.
        const from = j.used_at ? "used" : j.burned ? "burned" : Date.parse(j.expires_at) <= Date.now() ? "expired" : null;
        if (from) fail(409, "invalid_transition", "the join is " + from, path, { from, to: "revoked" });
        j.revoked_at = nowIso();
      }
      return j;
    }],
    // §8.7 attachments: a raw upload, pending until a message names it.
    ["POST", /^\/projects\/([^/]+)\/attachments$/, (m, body, path, query) => {
      attachmentsOn(path);
      if (project(m[1], path).state === "archived") fail(409, "project_closed", "the project is closed", path);
      const name = query.get("name");
      if (!name) fail(400, "invalid", "a name is required", path, { fields: { name: "required" } });
      if (body.size > ATTACHMENT_MAX) fail(413, "payload_too_large", "larger than 10 MiB", path);
      const list = attachmentsOf(m[1]);
      const mine = list.filter((a) => a.uploaded_by === me().member.id && a.message_seq === null && !a.deleted_at);
      // §8.7, §8.7.1: the pending cap, the human's share, the project's quota, the instance's storage, in this order.
      if (mine.length >= 20 || sizeOf(mine) + body.size > 100 * 1024 * 1024) {
        fail(409, "attachment_quota", "too many pending uploads", path, { scope: "pending", used: sizeOf(mine), quota: 100 * 1024 * 1024, count: mine.length, max: 20 });
      }
      const human = shareHolder(m[1], me().member.id);
      const share = humanShare(human);
      if (capOf(share.value) !== null && humanUsed(m[1], human) + body.size > share.value) {
        fail(409, "attachment_quota", "the upload would take the human's share over its quota", path,
          { scope: "human", used: humanUsed(m[1], human), quota: share.value, source: share.source === "account_override" ? "account_override" : "instance" });
      }
      const projectQuota = capOf(limitsSetting.max_attachment_storage_per_project.value);
      if (projectQuota !== null && sizeOf(storedOf(m[1])) + body.size > projectQuota) {
        fail(409, "attachment_quota", "the upload would take the project over its quota", path, { scope: "project", used: sizeOf(storedOf(m[1])), quota: projectQuota });
      }
      const instanceCap = capOf(limitsSetting.max_attachment_storage.value);
      if (instanceCap !== null && limitsSetting.attachment_storage_used + body.size > instanceCap) {
        fail(409, "attachment_quota", "the upload would take the instance over its quota", path, { scope: "instance" });
      }
      const declared = String(body.type || "").toLowerCase().split(";")[0].trim().replace("image/jpg", "image/jpeg");
      const image = ["image/png", "image/jpeg", "image/webp", "image/gif"].includes(declared);
      const at = nowIso();
      // Monotonic, never reused after a deletion (ids are opaque, §1.1).
      let id;
      do id = "att-" + String(++uploadSerial).padStart(4, "0"); while (list.some((x) => x.id === id));
      const att = {
        id,
        name: image && declared === "image/gif" ? name.replace(/\.gif$/i, "") + ".png" : name,
        size: body.size, type: image ? (declared === "image/gif" ? "image/png" : declared) : (/^[a-z0-9.+-]+\/[a-z0-9.+-]+$/.test(declared) ? declared : "application/octet-stream"),
        kind: image ? "image" : "file", sha256: "fixture", width: image ? 640 : null, height: image ? 480 : null,
        uploaded_by: me().member.id, uploaded_at: at, expires_at: new Date(Date.now() + 86400000).toISOString().replace(/\.\d{3}Z$/, "Z"),
        message_seq: null, deleted_at: null, deleted_by: null, deleted_reason: null,
      };
      list.push(att);
      try {
        if (window.URL && URL.createObjectURL && body.blob) attachmentBlobs[m[1] + "/" + att.id] = URL.createObjectURL(body.blob);
      } catch (ignored) {
        // Not a Blob (a test's stand-in): the file has no URL in this tab.
      }
      return att;
    }],
    ["GET", /^\/projects\/([^/]+)\/attachments$/, (m, body, path, query) => {
      attachmentsOn(path);
      const [status, who, sort] = ["status", "who", "sort"].map((k) => query.get(k));
      const errors = {};
      if (status === null) errors.status = "required";
      else if (!["pending", "attached", "all"].includes(status)) errors.status = "unknown";
      if (who !== null && !["mine", "all"].includes(who)) errors.who = "unknown";
      if (sort !== null && !["newest", "oldest", "size"].includes(sort)) errors.sort = "unknown";
      if (Object.keys(errors).length) fail(400, "invalid", "the request does not validate", path, { fields: errors });
      // With who or sort, or for attached and all, the files view's list (§8.7.1); else §8.7's pending list.
      if (status !== "pending" || who !== null || sort !== null) return filesList(m[1], status, who || "mine", sort || (status === "pending" ? "oldest" : "newest"), query, path);
      const admin = scopeIn(m[1], "members:admin");  // attachments._admin_human
      // Narrowed to another uploader without the right: refused, an admin agent humans_only (list_pending).
      // An empty uploaded_by is a filter too, no uploader's id, as the hub keeps it apart from none
      // (routes/attachments.py, _list_pending): refused without the right, else nothing listed.
      const narrowed = query.get("uploaded_by");
      if (narrowed !== null && narrowed !== me().member.id && !admin) {
        if (me().member.kind === "agent" && governing(mineIn(m[1]))) fail(403, "forbidden", "an agent never reads another member's pending uploads", path, { reason: "humans_only" });
        fail(403, "forbidden", "members:admin needed", path, { scope: "members:admin" });
      }
      const pending = attachmentsOf(m[1]).filter((a) => a.message_seq === null && !a.deleted_at
        && (a.uploaded_by === me().member.id || admin) && (narrowed === null || a.uploaded_by === narrowed));
      return { items: pending.map((a) => (a.uploaded_by === me().member.id ? Object.assign({}, a) : hiddenUpload(a))), next_cursor: null };
    }],
    // Before …/attachments/{id}: the first route that matches a path answers it.
    ["GET", /^\/projects\/([^/]+)\/attachments\/usage$/, (m, body, path) => { attachmentsOn(path); return filesUsage(m[1], path); }],
    ["GET", /^\/projects\/([^/]+)\/attachments\/([^/]+)$/, (m, body, path) => { attachmentsOn(path); return Object.assign({}, attachmentOf(m[1], m[2], path)); }],
    ["DELETE", /^\/projects\/([^/]+)\/attachments\/([^/]+)$/, (m, body, path) => {
      attachmentsOn(path);
      const a = attachmentOf(m[1], m[2], path);
      const meId = me().member.id;
      const admin = scopeIn(m[1], "members:admin");  // attachments._admin_human
      // §8.7.1: the human who owns the uploading agent deletes what it uploaded, pending or sent,
      // also where they cannot read it; the answer then shows the size, uploader and times only.
      const agentsOwner = me().member.kind === "human" && ownsUploader(m[1], a, meId);
      const shown = (x) => (attachmentReadable(m[1], x, me().member) ? Object.assign({}, x) : filesRow(m[1], x, me().member));
      if (a.deleted_at) return agentsOwner ? shown(a) : Object.assign({}, a);
      if (a.message_seq === null) {
        // Another member's: an admin agent humans_only, anyone else without the right not_found (delete_attachment).
        if (a.uploaded_by !== meId && !admin && !agentsOwner) {
          if (me().member.kind === "agent" && governing(mineIn(m[1]))) fail(403, "forbidden", "an agent deletes only what it sent", path, { reason: "humans_only" });
          fail(404, "not_found", "Not found", path);
        }
        const list = attachmentsOf(m[1]);
        list.splice(list.indexOf(a), 1);
        return a.uploaded_by === meId ? Object.assign({}, a) : hiddenUpload(a);
      }
      // Of a message: its uploader; in a chat a human in it now; in a project message an admin.
      const where = messageOfSeq(m[1], a.message_seq);
      let allowed = a.uploaded_by === meId || agentsOwner;
      if (!allowed && where && where.group) {
        const item = groupItem(m[1], where.group, path);
        if (!item) fail(404, "not_found", "Not found", path);
        if (item.access !== "participant") fail(403, "forbidden", "not a participant", path, { reason: "not_a_participant" });
        allowed = true;
      } else if (!allowed && where && where.direct) {
        const agent = file(m[1], "members.json", path).items.find((x) => x.id === where.direct);
        allowed = !!agent && agent.owner_id === meId;
      } else if (!allowed) {
        allowed = admin;
      }
      if (!allowed) fail(403, "forbidden", "members:admin needed", path, { scope: "members:admin" });
      Object.assign(a, { deleted_at: nowIso(), deleted_by: meId, deleted_reason: "deleted" });
      delete attachmentBlobs[m[1] + "/" + a.id];
      // A project message's file: the log says so to the message's audience (§8.2).
      const log = eventsOf(m[1]);
      const owner = log.find((e) => e.seq === a.message_seq);
      if (owner) {
        log.push({ seq: nextLogSeq(log), kind: "attachment_deleted", at: nowIso(), actor: { kind: "member", member_id: meId }, subject: null,
          audience: owner.audience.slice(), redacted: false, payload: { attachment_id: a.id, message_seq: a.message_seq, reason: "deleted", by: meId } });
      }
      return agentsOwner ? shown(a) : Object.assign({}, a);
    }],
    // §17.4: the forge webhook's state and its secret, a human with project:admin only; the secret answered once.
    // Each takes HumanCaller (routes/forge_webhook.py), then mine.require("project:admin").
    ["GET", /^\/projects\/([^/]+)\/forge\/webhook$/, (m, body, path) => {
      webhookAdmin(m[1], path);
      const w = webhooks[m[1]] || {};
      return { configured: !!w.secret, url: hubOrigin() + "/api/v1/projects/" + projectPath(fullOf(m[1])) + "/forge/webhook", created_at: w.created_at || null,
        rotated_at: w.rotated_at || null, last_delivery_at: w.last_delivery_at || null, last_result: w.last_result || null };
    }],
    ["POST", /^\/projects\/([^/]+)\/forge\/webhook\/secret$/, (m, body, path) => {
      webhookAdmin(m[1], path);
      const w = webhooks[m[1]] || {};
      const secret = "whsec_" + Array.from({ length: 32 }, (_, i) => "abcdefghjkmnpqrstuvwxyz23456789"[(i * 7 + Date.now()) % 31]).join("");
      webhooks[m[1]] = Object.assign({}, w, { secret, created_at: w.created_at || nowIso(), rotated_at: w.secret ? nowIso() : null });
      return { secret, url: hubOrigin() + "/api/v1/projects/" + projectPath(fullOf(m[1])) + "/forge/webhook" };
    }],
    ["DELETE", /^\/projects\/([^/]+)\/forge\/webhook\/secret$/, (m, body, path) => {
      webhookAdmin(m[1], path);
      webhooks[m[1]] = {};
      return null;
    }],
    // §17.4.1: a GitLab project's token (routes/forge_token.py). GET: HumanCaller, then project:admin.
    ["GET", /^\/projects\/([^/]+)\/forge\/token$/, (m, body, path) => {
      webhookAdmin(m[1], path);
      return tokenView(m[1]);
    }],
    // PUT: HumanCaller; the token's form (TokenIn, then printable ASCII without spaces); the namespace
    // owner, an organisation's owner for its project; the step-up (before this handler, STEP_UP_ROUTES);
    // the URL the owner saw; a GitLab project on the read list; then GitLab's answer. Nothing is kept on
    // a refusal. The fixture hub has an instance key. GitLab is played by the token's text: one naming
    // "down" is not answered, "refused" refused, "guest" a Guest's, "broad" one with api beside read_api,
    // "group" a group token; any other is a project access token of this project, read_api, Reporter.
    ["PUT", /^\/projects\/([^/]+)\/forge\/token$/, (m, body, path) => {
      forHumans(path);
      const fields = {};
      if (typeof body.token !== "string") fields.token = "missing";
      else if (!body.token.length || body.token.length > 255) fields.token = body.token.length ? "string_too_long" : "string_too_short";
      if (typeof body.url !== "string") fields.url = "missing";
      else if (!body.url.length) fields.url = "string_too_short";
      if (Object.keys(fields).length) fail(400, "invalid", "the request does not validate", path, { fields });
      if (![...body.token].every((c) => c >= "!" && c <= "~")) fail(400, "invalid", "the token is printable ASCII without spaces", path, { fields: { token: "malformed" } });
      const p = project(m[1], path);
      const from = p.owner && orgsData().items.find((o) => o.id === p.owner.id);
      if (from) {
        if (orgRole(from) !== "owner") fail(403, "forbidden", "the role in the organisation does not allow this", path, { reason: "org_role" });
      } else if (!p.owner || p.owner.id !== me().member.id) {
        fail(403, "forbidden", "only the project's namespace owner sets its GitLab token", path);
      }
      const repo = p.repository;
      if (!repo || body.url !== repo.url) fail(409, "conflict", "the project's repository is not the one the token was checked for", path, { reason: "repository_changed", url: repo ? repo.url : null });
      const host = repo.url.split("://")[1].split("/")[0];
      if (!FORGE_HOSTS.some(([h, k]) => h === host && k === "gitlab")) {
        fail(409, "probe_not_configured", "the probe is not configured", path, { reason: repo.forge === "gitlab" ? "host_not_listed" : "forge_not_gitlab" });
      }
      const t = body.token;
      if (t.includes("down")) fail(503, "forge_unavailable", "GitLab did not answer", path);
      if (t.includes("group")) fail(400, "invalid", "not a project access token of this project", path, { fields: { token: "not_a_project_token" } });
      if (t.includes("refused")) fail(400, "invalid", "GitLab refused the token", path, { fields: { token: "rejected" } });
      if (t.includes("broad")) fail(400, "invalid", "the token may have the scope read_api alone", path, { fields: { token: "too_broad" } });
      if (t.includes("guest")) fail(400, "invalid", "the token's role in the project is below Reporter", path, { fields: { token: "rejected" }, role: "guest" });
      // GitLab's expiry date of a new project access token, a day: 30 days on from today here.
      const expires = new Date(Date.now() + 30 * 86400000).toISOString().slice(0, 10);
      forgeTokens[m[1]] = { configured: true, url: repo.url, set_at: nowIso(), set_by: { id: me().member.id, handle: me().member.handle },
        expires_at: expires, scopes: ["read_api"], last_result: "ok" };
      return tokenView(m[1]);
    }],
    // DELETE: the namespace owner, or any human with project:admin; no step-up. With none stored,
    // the unconfigured shape.
    ["DELETE", /^\/projects\/([^/]+)\/forge\/token$/, (m, body, path) => {
      forHumans(path);
      const p = project(m[1], path);
      const from = p.owner && orgsData().items.find((o) => o.id === p.owner.id);
      const owner = from ? orgRole(from) === "owner" : !!p.owner && p.owner.id === me().member.id;
      if (!owner && !scopeIn(m[1], "project:admin")) fail(403, "forbidden", "project:admin needed", path, { scope: "project:admin" });
      forgeTokens[m[1]] = null;
      return tokenView(m[1]);
    }],
    // §9.3: the direct conversations and the group chats, in the four bands,
    // newest activity first inside each; with observed=true also the group
    // chats read along as an agent's owner. The cursor carries the band.
    ["GET", /^\/projects\/([^/]+)\/conversations$/, (m, body, path, query) => {
      // conversations.py:428-436: observed and limit, then renew, before the reader; the cursor after it.
      queryArgs(query, path, { observed: "bool", limit: { int: [50, 1, 200] } });
      if (![null, "true", "false"].includes(query.get("renew"))) fail(400, "invalid", "the request does not validate", path, { fields: { renew: "not_a_boolean" } });
      const items = conversationList(m, path, query);
      const activity = conversationActivity;
      return hideJoined(pageBands(items, query, path, bandScope(query, false), activity,
        (c) => bandOf(c) + "\u001f" + c.id, (c, cursor) => projectAfter(c, cursor, activity)));
    }],
    // §9.3 across projects: every project the human is a member of, one list
    // in the same four bands, newest activity first inside each, then the
    // project's full name, then the id; the project on each item and the
    // unread totals over all of them, not only the page.
    ["GET", /^\/me\/conversations$/, (m, body, path, query) => {
      const activity = conversationActivity;
      // The smoke test of an empty list (window.MAITY_FIXTURE_NO_PROJECTS) drops the
      // projects for this one read, without forgetting them.
      const projects = window.MAITY_FIXTURE_NO_PROJECTS ? [] : me().projects;
      const items = projects.flatMap((p) => conversationList([null, p.slug], path, query).map((c) => Object.assign({}, c, {
        project: { owner: p.full_name.split("/")[0], slug: p.slug, full_name: p.full_name, name: p.name } })));
      banded(items, activity, nameThenId);
      const page = hideJoined(pageBands(items, query, path, bandScope(query, true), activity,
        (c) => bandOf(c) + "\u001f" + c.project.full_name + "\u001f" + c.id, (c, cursor) => acrossAfter(c, cursor, activity)));
      return { items: page.items, next_cursor: page.next_cursor,
        totals: { unread: items.reduce((n, c) => n + (c.unread || 0), 0), mentions_unread: items.reduce((n, c) => n + (c.mentions_unread || 0), 0) } };
    }],
    // §9.5. Not part of GET /me/conversations: this chat has no project.
    ["GET", /^\/me\/cross-chats$/, () => {
      const items = Object.values(crossChats()).map(crossListItem).filter(Boolean);
      items.sort((a, b) => {
        const at = (c) => c.last_message_at || c.created_at || "";
        if (at(a) !== at(b)) return at(a) < at(b) ? 1 : -1;
        return a.id < b.id ? 1 : -1;
      });
      return { items, next_cursor: null };
    }],
    ["POST", /^\/me\/cross-chats$/, (m, body, path) => {
      const owner = crossOwnerOnly(path);
      if (!Array.isArray(body.participants)) fail(400, "invalid", "participants", path, { fields: { participants: "missing" } });
      const agents = crossChecked(body.participants, path, true, CROSS_CAP - 1);
      if (crossShares(agents)) fail(400, "invalid", "use a project group chat", path, { fields: { participants: "use_group" } });
      const open = Object.values(crossChats()).filter((c) => c.owner_id === owner && !c.closed_at).length;
      if (open >= CROSS_OPEN) fail(409, "conversation_quota", "too many open chats", path, { max: CROSS_OPEN, scope: "owner" });
      const id = localId("xch");
      const now = nowIso();
      const chat = {
        id, title: body.title ? String(body.title) : null, created_by: owner, owner_id: owner, created_at: now,
        closed_at: null, closed_reason: null, read: {}, items: [], left: [],
        participants: [{ member_id: owner, joined_at: now, joined_seq: 0 }].concat(agents.map((agent) => ({ member_id: agent, joined_at: now, joined_seq: 0 }))),
      };
      crossChats()[id] = chat;
      return crossView(chat, path);
    }],
    ["GET", /^\/me\/cross-chats\/([^/]+)$/, (m, body, path) => crossView(crossChatOf(decodeURIComponent(m[1]), path), path)],
    ["PATCH", /^\/me\/cross-chats\/([^/]+)$/, (m, body, path) => {
      const chat = crossChatOf(decodeURIComponent(m[1]), path);
      crossRequireOwner(chat, path);
      crossRefuseClosed(chat, path);
      chat.title = body.title ? String(body.title) : null;
      return crossView(chat, path);
    }],
    ["POST", /^\/me\/cross-chats\/([^/]+)\/participants$/, (m, body, path) => {
      const chat = crossChatOf(decodeURIComponent(m[1]), path);
      crossRequireOwner(chat, path);
      crossRefuseClosed(chat, path);
      if (chat.participants.some((p) => p.member_id === body.member_id)) return crossView(chat, path);
      const agents = crossChecked([body.member_id], path, false, CROSS_CAP - chat.participants.length);
      if (agents.length) {
        const seq = chat.items.reduce((n, row) => Math.max(n, row.seq), 0);
        chat.participants.push({ member_id: agents[0], joined_at: nowIso(), joined_seq: seq });
      }
      return crossView(chat, path);
    }],
    // Who cannot see the chat gets not_found first (#2162); someone no longer in it answers
    // 200 with their last participation, not_found only when there was none (§9.5).
    ["DELETE", /^\/me\/cross-chats\/([^/]+)\/participants\/([^/]+)$/, (m, body, path) => {
      const chat = crossChatOf(decodeURIComponent(m[1]), path);
      const memberId = decodeURIComponent(m[2]);
      const reader = me().member.id;
      crossReadable(chat, path);
      if (reader !== chat.owner_id && reader !== memberId) fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
      if (reader === memberId && reader !== chat.owner_id && me().member.kind !== "agent") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
      chat.left = chat.left || [];
      const at = chat.participants.findIndex((p) => p.member_id === memberId);
      if (at < 0) {
        const last = chat.left.filter((x) => x.member_id === memberId).pop();
        if (!last) fail(404, "not_found", "Not found", path);
        return last;
      }
      crossRefuseClosed(chat, path);
      const gone = chat.participants.splice(at, 1)[0];
      const now = nowIso();
      if (memberId === chat.owner_id) { chat.closed_at = now; chat.closed_reason = "no_human"; }
      const stay = { conversation_id: chat.id, member_id: memberId, joined_at: gone.joined_at, left_at: now, by: reader, reason: reader === memberId ? "left" : "removed" };
      chat.left.push(stay);
      return stay;
    }],
    ["GET", /^\/me\/cross-chats\/([^/]+)\/messages$/, (m, body, path, query) => {
      const args = messageArgs(query, path); // cross_chats.py:246-251
      const chat = crossChatOf(decodeURIComponent(m[1]), path);
      crossReadable(chat, path);
      const stay = chat.participants.find((p) => p.member_id === me().member.id);
      const { rows, back, cursor, earlier } = messagesPage(chat.items, stay ? stay.joined_seq || 0 : 0, args);
      if (!back && rows.length) chat.read[me().member.id] = Math.max(chat.read[me().member.id] || 0, rows[rows.length - 1].seq);
      return { items: rows.map((row) => crossMessage(chat, row)), cursor, earlier };
    }],
    ["POST", /^\/me\/cross-chats\/([^/]+)\/messages$/, (m, body, path) => {
      const chat = crossChatOf(decodeURIComponent(m[1]), path);
      const access = crossReadable(chat, path);
      crossRefuseClosed(chat, path);
      if (access !== "participant") fail(404, "not_found", "Not found", path);
      if (body.attachments != null) fail(400, "invalid", "no attachment", path, { fields: { attachments: "not_in_cross_chat" } });
      if (body.to_instance != null) fail(400, "invalid", "direct chat only", path, { fields: { to_instance: "direct_chat_only" } });
      if ("mentions" in body) fail(400, "invalid", "mentions are read only", path, { fields: { mentions: "read_only" } });
      const text = typeof body.body === "string" ? body.body : "";
      if (!text.trim()) fail(400, "invalid", "empty", path, { fields: { body: "missing" } });
      const seq = chat.items.reduce((n, row) => Math.max(n, row.seq), 0) + 1;
      const people = chat.participants.map((p) => crossPerson(p.member_id)).filter(Boolean);
      const row = { id: localId("xmsg"), seq, from: me().member.id, body: text, sent_at: nowIso(),
        mentions: resolveMentions(text, people, instanceIn(allMemberLists()), path), from_instance: null, redacted: false, redaction: null };
      chat.items.push(row);
      chat.read[me().member.id] = seq;
      return crossMessage(chat, row);
    }],
    ["POST", /^\/me\/cross-chats\/([^/]+)\/messages\/([^/]+)\/redact$/, (m, body, path) => {
      const chat = crossChatOf(decodeURIComponent(m[1]), path);
      crossRequireOwner(chat, path);
      crossReadable(chat, path);
      const row = chat.items.find((x) => x.id === decodeURIComponent(m[2]));
      if (!row) fail(404, "not_found", "Not found", path);
      if (row.redacted) fail(400, "invalid", "already redacted", path, { reason: "already_redacted" });
      const reason = typeof body.reason === "string" ? body.reason.trim() : "";
      if (!reason) fail(400, "invalid", "a reason is required", path, { fields: { reason: "missing" } });
      row.redacted = true;
      row.redaction = { at: nowIso(), by: me().member.id, reason };
      return crossMessage(chat, row);
    }],
    // §9.8 agent chats. Not part of GET /me/conversations nor of /me/cross-chats.
    ["GET", /^\/me\/agent-chats$/, () => {
      const items = Object.values(agentChatStore().chats).filter((c) => agentChatAccess(c)).map(agentChatItem);
      const at = (c) => c.last_message_at || c.created_at || "";
      items.sort((a, b) => (at(a) !== at(b) ? (at(a) < at(b) ? 1 : -1) : a.id < b.id ? 1 : -1));
      return { items, next_cursor: null };
    }],
    ["POST", /^\/me\/agent-chats$/, (m, body, path) => agentChatOpen(body || {}, path)],
    ["GET", /^\/me\/agent-chats\/([^/]+)$/, (m, body, path) => agentChatView(agentChatOf(decodeURIComponent(m[1]), path), true)],
    // Either owner closes it; a chat closed already answers as it is, its reason never written over.
    ["DELETE", /^\/me\/agent-chats\/([^/]+)$/, (m, body, path) => {
      // The caller's kind before the chat is looked up (#2909): an agent gets humans_only for any id.
      if (me().member.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
      const chat = agentChatOf(decodeURIComponent(m[1]), path);
      if (!chat.closed_at) { chat.closed_at = nowIso(); chat.closed_reason = "closed_by_owner"; }
      return agentChatView(chat, true);
    }],
    ["GET", /^\/me\/agent-chats\/([^/]+)\/messages$/, (m, body, path, query) => {
      const args = messageArgs(query, path);
      const chat = agentChatOf(decodeURIComponent(m[1]), path);
      const rows = chat.items.filter((row) => agentChatReadable(chat, row)).sort((a, b) => a.seq - b.seq);
      const { rows: page, cursor, earlier } = messagesPage(rows, 0, args);
      return { items: page.map((row) => agentChatMessage(chat, row)), cursor, earlier };
    }],
    // §9.3 pins: human only, idempotent, at most 20 across projects.
    ["PUT", /^\/projects\/([^/]+)\/conversations\/([^/]+)\/pin$/, (m, body, path) => {
      if (me().member.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
      const key = m[1] + "/" + decodeURIComponent(m[2]);
      if (!pinsOf().includes(key)) {
        if (pinsOf().length >= 20) fail(400, "invalid", "at most 20 pins", path, { fields: { pin: "too_many" } });
        pinsOf().push(key);
      }
      return null;
    }],
    ["DELETE", /^\/projects\/([^/]+)\/conversations\/([^/]+)\/pin$/, (m, body, path) => {
      if (me().member.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
      const key = m[1] + "/" + decodeURIComponent(m[2]);
      const at = pinsOf().indexOf(key);
      if (at >= 0) pinsOf().splice(at, 1);
      return null;
    }],
    // §9.3 meat proxy per chat: a human participant, for itself; an observer is refused.
    ["PUT", /^\/projects\/([^/]+)\/conversations\/([^/]+)\/meat-proxy$/, (m, body, path) => {
      if (me().member.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
      if (![true, false, null].includes(body.meat_proxy)) fail(400, "invalid", "meat_proxy is true, false or null", path, { fields: { meat_proxy: "invalid" } });
      const id = decodeURIComponent(m[2]);
      const direct = Object.hasOwn(file(m[1], "conversations.json", path), id) && me().projects.some((p) => p.slug === m[1]);
      const group = direct ? null : groupChats(m[1])[id];
      const item = group ? groupItem(m[1], group, path) : null;
      if (!direct && !item) fail(404, "not_found", "Not found", path);
      if (item && item.access !== "participant") fail(403, "forbidden", "not a participant", path, { reason: "not_a_participant" });
      if (body.meat_proxy === null) delete meatChats()[m[1] + "/" + id]; else meatChats()[m[1] + "/" + id] = body.meat_proxy;
      return null;
    }],
    // §2.3 bridges: a connection on the served agent's membership, asked by its owner;
    // one owner behind both connects at once, across owners two consents are filed (202).
    ["POST", /^\/projects\/([^/]+)\/members\/([^/]+)\/bridges$/, (m, body, path) => {
      const who = me().member;
      if (who.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
      const items = file(m[1], "members.json", path).items;
      const served = items.find((x) => x.id === decodeURIComponent(m[2]) && !x.removed_at);
      if (!served) fail(404, "not_found", "Not found", path);
      if (served.owner_id !== who.id) fail(403, "forbidden", "only the served agent's owner", path, { reason: "agent_owner" });
      const bridge = items.find((x) => x.id === body.bridge && !x.removed_at);
      const purpose = typeof body.purpose === "string" ? body.purpose.trim() : "";
      const fields = {};
      if (served.kind !== "agent") fields.member = "not_an_agent";
      else if (served.role === "proxy") fields.member = "role";
      else if ((served.bridges || []).length >= 5) fields.member = "too_many";
      if (!bridge) fields.bridge = "not_a_member";
      else if (bridge.kind !== "agent") fields.bridge = "not_an_agent";
      else if (bridge.id === served.id) fields.bridge = "self";
      else if (bridge.role === "proxy") fields.bridge = "role";
      else if ((served.bridges || []).some((c) => c.member_id === bridge.id)) fields.bridge = "already";
      if (!purpose || purpose.length > 200) fields.purpose = "invalid";
      if (Object.keys(fields).length) fail(400, "invalid", "the connection is not valid", path, { fields });
      if (bridge.owner_id !== served.owner_id) {
        return consentRequest(m[1], who, "human:" + bridge.owner_id, "Bridge " + bridge.handle + " for " + served.handle,
          who.handle + " asks to connect " + bridge.handle + " for " + served.handle + ": " + purpose);
      }
      const id = "brg-" + Math.random().toString(36).slice(2, 10);
      served.bridges = (served.bridges || []).concat([{ id, member_id: bridge.id, handle: bridge.handle, purpose, cross_owner: false }]);
      bridge.bridging_for = (bridge.bridging_for || []).concat([{ id, member_id: served.id, handle: served.handle, purpose, cross_owner: false }]);
      return { id, served: served.id, bridge: bridge.id, purpose, cross_owner: false, created_by: who.id, created_at: new Date().toISOString() };
    }],
    // Either agent's owner, either agent or members:admin ends it (§2.3).
    ["DELETE", /^\/projects\/([^/]+)\/members\/([^/]+)\/bridges\/([^/]+)$/, (m, body, path) => {
      const who = me().member;
      const items = file(m[1], "members.json", path).items;
      const served = items.find((x) => x.id === decodeURIComponent(m[2]));
      const brg = decodeURIComponent(m[3]);
      const c = served && (served.bridges || []).find((x) => x.id === brg);
      if (!c) fail(404, "not_found", "Not found", path);
      const bridge = items.find((x) => x.id === c.member_id) || {};
      if (![served.owner_id, bridge.owner_id, served.id, bridge.id].includes(who.id) && !scopeIn(m[1], "members:admin")) {
        fail(403, "forbidden", "members:admin", path, { scope: "members:admin" });
      }
      served.bridges = served.bridges.filter((x) => x.id !== brg);
      bridge.bridging_for = (bridge.bridging_for || []).filter((x) => x.id !== brg);
      return { id: brg, served: served.id, bridge: c.member_id, purpose: c.purpose, cross_owner: c.cross_owner, ended_at: new Date().toISOString() };
    }],
    // §9.2 group chats.
    ["POST", /^\/projects\/([^/]+)\/conversations$/, (m, body, path) => {
      const chats = groupChats(m[1]);
      if (me().member.kind !== "human") fail(403, "forbidden", "humans only", path, { reason: "humans_only" });
      if (project(m[1], path).state === "archived") fail(409, "project_closed", "the project is closed", path);
      const members = file(m[1], "members.json", path).items;
      const ids = [...new Set([me().member.id].concat(body.participants || []))];
      if (ids.some((id) => !members.some((x) => x.id === id))) fail(400, "invalid", "not a member", path, { fields: { participants: "not_a_member" } });
      if (ids.length < 2) fail(400, "invalid", "too few", path, { fields: { participants: "too_few" } });
      if (ids.length > 12) fail(400, "invalid", "too many", path, { fields: { participants: "too_many" } });
      const others = ids.filter((id) => id !== me().member.id).map((id) => members.find((x) => x.id === id));
      if (others.length === 1 && others[0].kind === "agent" && others[0].owner_id === me().member.id) {
        fail(400, "invalid", "that is the direct conversation", path, { fields: { participants: "use_direct" } });
      }
      const at = nowIso();
      const id = "cnv-" + String(Object.keys(chats).length + 100).padStart(4, "0");
      chats[id] = { view: { id, kind: "group", title: body.title || null, created_by: me().member.id, created_at: at,
        participants: ids.map((mid) => participantOf(members.find((x) => x.id === mid), at, 0)), closed_at: null, closed_reason: null },
      items: [], read: {} };
      return groupItem(m[1], chats[id], path);
    }],
    ["GET", /^\/projects\/([^/]+)\/conversations\/(cnv-[^/]+)$/, (m, body, path) => {
      const item = groupItem(m[1], groupChat(m[1], m[2], path), path);
      if (!item) fail(404, "not_found", "Not found", path);
      return item;
    }],
    ["PATCH", /^\/projects\/([^/]+)\/conversations\/(cnv-[^/]+)$/, (m, body, path) => {
      const c = managed(m[1], m[2], path);
      c.view.title = body.title || null;
      return groupItem(m[1], c, path);
    }],
    ["POST", /^\/projects\/([^/]+)\/conversations\/(cnv-[^/]+)\/participants$/, (m, body, path) => {
      const c = managed(m[1], m[2], path);
      if (project(m[1], path).state === "archived") fail(409, "project_closed", "the project is closed", path);
      const who = file(m[1], "members.json", path).items.find((x) => x.id === body.member_id);
      if (!who) fail(400, "invalid", "not a member", path, { fields: { member_id: "not_a_member" } });
      if (!c.view.participants.some((x) => x.member_id === who.id)) {
        if (c.view.participants.length >= 12) fail(400, "invalid", "too many", path, { fields: { participants: "too_many" } });
        const last = c.items.length ? c.items[c.items.length - 1].seq : 0;
        c.view.participants.push(participantOf(who, nowIso(), last));
      }
      return groupItem(m[1], c, path);
    }],
    ["DELETE", /^\/projects\/([^/]+)\/conversations\/(cnv-[^/]+)\/participants\/([^/]+)$/, (m, body, path) => {
      const c = groupChat(m[1], m[2], path);
      const self = m[3] === me().member.id;
      if (!self) managed(m[1], m[2], path);
      else if (!c.view.participants.some((x) => x.member_id === me().member.id)) fail(404, "not_found", "Not found", path);
      const gone = c.view.participants.find((x) => x.member_id === m[3]);
      if (!gone) fail(404, "not_found", "no such participant", path);
      c.view.participants = c.view.participants.filter((x) => x !== gone);
      if (gone.kind === "human") c.former = (c.former || []).concat(gone.member_id);
      // The last human gone: the chat closes (§9.2).
      if (!c.view.participants.some((x) => x.kind === "human")) { c.view.closed_at = nowIso(); c.view.closed_reason = "no_human"; }
      return { conversation_id: m[2], member_id: m[3], joined_at: gone.joined_at, left_at: nowIso(), by: me().member.id, reason: self ? "left" : "removed" };
    }],
    ["GET", /^\/projects\/([^/]+)\/conversations\/(cnv-[^/]+)\/messages$/, (m, body, path, query) => {
      const args = messageArgs(query, path); // conversations.py:941-946
      unresolvedGone(m[1], path);
      const c = groupChat(m[1], m[2], path);
      const item = groupItem(m[1], c, path);
      if (!item) fail(404, "not_found", "Not found", path);
      const { rows: items, back, cursor, earlier } = messagesPage(c.items, windowAfter(c, me().member.id), args);
      if (!back && item.access === "participant" && items.length) c.read[me().member.id] = Math.max(c.read[me().member.id] || 0, items[items.length - 1].seq);
      // An admin's reason is shown to it and the chat's former humans only (§8.5).
      const shown = (x) => {
        const v = messageView(withTombstones(m[1], x));
        if (v.redaction && v.redaction.admin_reason) {
          const r = Object.assign({}, v.redaction);
          delete r.admin_reason;
          if (item.access === "observer" || me().member.kind !== "human") r.reason = null;
          v.redaction = r;
        }
        return v;
      };
      return { items: items.map(shown), cursor, earlier };
    }],
    ["POST", /^\/projects\/([^/]+)\/conversations\/(cnv-[^/]+)\/messages$/, (m, body, path) => {
      const c = groupChat(m[1], m[2], path);
      const item = groupItem(m[1], c, path);
      if (!item) fail(404, "not_found", "Not found", path);
      if (item.access === "observer") fail(403, "forbidden", "an observer does not post", path, { reason: "observer" });
      if (c.view.closed_at) fail(409, "conversation_closed", "the chat is closed", path);
      // One sequence for the project's messages, as the event log has it.
      const last = Math.max(5000, ...Object.values(groupChats(m[1])).flatMap((x) => x.items.map((y) => y.seq)),
        ...Object.values(file(m[1], "conversations.json", path)).flatMap((x) => x.items.map((y) => y.seq)));
      if ((!body.body || !String(body.body).trim()) && !(body.attachments || []).length) fail(400, "invalid", "the message is empty", path, { fields: { body: "missing" } });
      // §8.6: of the mentions the fixture resolves @all alone, a group chat's group word: one
      // entry per occurrence outside code, `group: "all"` and no member, read as the hub reads
      // a whole candidate (js/mentions.js).
      const said = String(body.body || "");
      const everyone = (M.mentionAll ? M.mentionAll(said) : [])
        .map((at) => ({ member_id: null, handle: null, name: null, instance: null, group: "all", field: "body", offset: Array.from(said.slice(0, at)).length, length: 4 }));
      const msg = { id: "evt-" + (last + 1), seq: last + 1, conversation_id: m[2], from: me().member.id, to: m[2], body: body.body || "", sent_at: nowIso(), mentions: everyone,
        attachments: bindAttachments(m[1], body.attachments, last + 1, path) };
      c.items.push(msg);
      c.read[me().member.id] = msg.seq;
      return messageView(msg);
    }],
    // §8.5: a chat message redacted by a human in the room, the direct chat's
    // human party with events:admin, or blind in a closed group chat.
    ["POST", /^\/projects\/([^/]+)\/events\/(\d+)\/redact$/, (m, body, path) => {
      const seq = Number(m[2]);
      const chats = groupChats(m[1]);
      const meId = me().member.id;
      const admin = scopeIn(m[1], "events:admin");
      let msg = null;
      let chat = null;
      let direct = null;
      Object.values(chats).forEach((c) => { const x = c.items.find((y) => y.seq === seq); if (x) { msg = x; chat = c; } });
      if (!msg) Object.entries(file(m[1], "conversations.json", path)).forEach(([agentId, c]) => { const x = c.items.find((y) => y.seq === seq); if (x) { msg = x; direct = agentId; } });
      // A project message (§8.4): events:admin, owner or admin; the payload becomes the tombstone.
      const logged = !msg && body.expect === undefined ? eventsOf(m[1]).find((e) => e.seq === seq) : null;
      if (logged) {
        if (!admin) fail(403, "forbidden", "events:admin needed", path, { scope: "events:admin" });
        if (typeof body.reason !== "string" || !body.reason.trim()) fail(400, "invalid", "a reason is required", path, { fields: { reason: "missing" } });
        attachmentsOf(m[1]).filter((a) => a.message_seq === seq && !a.deleted_at)
          .forEach((a) => Object.assign(a, { deleted_at: nowIso(), deleted_by: meId, deleted_reason: "redacted" }));
        Object.assign(logged, { redacted: true, payload: { redacted: true, reason: body.reason, by: meId, at: nowIso() } });
        const log = eventsOf(m[1]);
        log.push({ seq: nextLogSeq(log), kind: "event_redacted", at: nowIso(), actor: { kind: "member", member_id: meId }, subject: null,
          audience: ["trust:owner", "trust:admin"], redacted: false, payload: { seq, reason: body.reason } });
        return served(logged);
      }
      // expect (#206): only a closed group chat's message, else nothing changes.
      if (body.expect !== undefined && !(chat && chat.view.closed_at)) fail(400, "invalid", "not a closed group chat's message", path, { fields: { expect: "mismatch" } });
      if (!msg) fail(404, "not_found", "Not found", path);
      if (typeof body.reason !== "string" || !body.reason.trim()) fail(400, "invalid", "a reason is required", path, { fields: { reason: "missing" } });
      const stamp = (extra) => {
        // A redacted message takes its files with it (§8.7, deleted_reason redacted).
        attachmentsOf(m[1]).filter((a) => a.message_seq === seq && !a.deleted_at)
          .forEach((a) => { Object.assign(a, { deleted_at: nowIso(), deleted_by: meId, deleted_reason: "redacted" }); delete attachmentBlobs[m[1] + "/" + a.id]; });
        return Object.assign(msg, { body: null, mentions: [], redacted: true, redaction: Object.assign({ at: nowIso(), by: meId, reason: body.reason }, extra) });
      };
      const event = () => ({ seq, kind: "message", redacted: true, payload: { redacted: true, reason: body.reason, by: meId, at: nowIso() } });
      if (chat) {
        const item = groupItem(m[1], chat, path);
        const former = (chat.former || []).includes(meId);
        if (chat.view.closed_at && former) { stamp(); return event(); }
        // The blind removal: an admin who cannot read the chat learns only
        // that it is removed; its reason is shown to it and the former humans.
        if (chat.view.closed_at && admin && (!item || item.access !== "participant")) { stamp({ admin_reason: true }); return { seq, redacted: true }; }
        if (!item) fail(404, "not_found", "Not found", path);
        if (item.access !== "participant") fail(403, "forbidden", "not a participant", path, { reason: "observer" });
        stamp();
        return event();
      }
      // A direct chat: its human party, holding events:admin (§8.5).
      const agent = file(m[1], "members.json", path).items.find((x) => x.id === direct);
      if (!agent || agent.owner_id !== meId) fail(404, "not_found", "Not found", path);
      if (!admin) fail(403, "forbidden", "events:admin needed", path, { scope: "events:admin" });
      stamp();
      return event();
    }],
    // §9.1: after= reads forward and marks what it returns read; before=
    // the limit messages below it, marking nothing; earlier the page's
    // lowest seq while older ones exist.
    ["GET", /^\/projects\/([^/]+)\/conversations\/([^/]+)\/messages$/, (m, body, path, query) => {
      const args = messageArgs(query, path); // conversations.py:941-946; a direct chat's window is 0
      const conv = keyed(m[1], "conversations.json", m[2], path);
      const { rows: items, back, cursor, earlier } = messagesPage(conv.items, 0, args);
      if (!back) items.forEach((x) => { x.seen_by_human = true; });
      return {
        items: items.map((x) => {
          const copy = messageView(withTombstones(m[1], x));
          delete copy.seen_by_human;
          return copy;
        }),
        cursor,
        earlier,
      };
    }],
    ["POST", /^\/projects\/([^/]+)\/conversations\/([^/]+)\/messages$/, (m, body, path) => {
      const conv = keyed(m[1], "conversations.json", m[2], path);
      const last = conv.items.length ? conv.items[conv.items.length - 1].seq : 5000;
      if ((!body.body || !String(body.body).trim()) && !(body.attachments || []).length) fail(400, "invalid", "the message is empty", path, { fields: { body: "missing" } });
      // §9.1: to_instance wakes that one instance (a replaced one reaches its
      // successor, which the hub does, not this fixture); an id the agent
      // never had is invalid. The message carries to_instance as written,
      // null for the team. The hub also refuses it from an agent and outside
      // a direct chat; this fixture does not check, since only the direct
      // chat's composer, a human's, sends it.
      let toInstance = null;
      if (body.to_instance !== undefined && body.to_instance !== null) {
        const listed = (fixtures()[m[1] + "/members.json"].items || []).find((x) => x.id === m[2]);
        if (!((listed && listed.instances) || []).some((i) => i.id === body.to_instance)) {
          fail(400, "invalid", "no such instance of this agent", path, { fields: { to_instance: "not_an_instance" } });
        }
        toInstance = body.to_instance;
      }
      const msg = {
        id: "evt-" + (last + 1), seq: last + 1, conversation_id: m[2],
        from: me().member.id, to: m[2], to_instance: toInstance, body: body.body || "", sent_at: nowIso(), delivered_at: null,
        attachments: bindAttachments(m[1], body.attachments, last + 1, path),
      };
      conv.items.push(Object.assign({ seen_by_human: true }, msg));
      return messageView(msg);
    }],
    ["PUT", /^\/projects\/([^/]+)\/conversations\/([^/]+)\/messages\/(\d+)\/verdict$/, (m, body, path) => verdictRoute(m, body, path, "PUT")],
    ["DELETE", /^\/projects\/([^/]+)\/conversations\/([^/]+)\/messages\/(\d+)\/verdict$/, (m, body, path) => verdictRoute(m, body, path, "DELETE")],
  ];

  function fromFixtures(method, fullPath, body, headers) {
    const q = fullPath.indexOf("?");
    const asked = q < 0 ? fullPath : fullPath.slice(0, q);
    const query = new URLSearchParams(q < 0 ? "" : fullPath.slice(q + 1));
    // A test holds an answer back, or refuses it, with window.MAITY_FIXTURE_HOLD(method, path,
    // path with its query) (smoke); unset, nothing waits for it.
    const held = window.MAITY_FIXTURE_HOLD && window.MAITY_FIXTURE_HOLD(method, asked, fullPath);
    return (held ? Promise.all([loadFixtures(), held]) : loadFixtures()).then(() => {
      // §5.4: the bundle is each single route's own answer for this caller, errors included; the
      // route itself needs no session and stays open in a window. MAITY_FIXTURE_NO_BOOTSTRAP plays
      // an older hub without it (404).
      if (method === "GET" && asked === "/bootstrap") {
        if (window.MAITY_FIXTURE_NO_BOOTSTRAP) fail(404, "not_found", "no such route", fullPath);
        const project = query.get("project");
        const ask = [["maintenance", "/maintenance"], ["session", "/auth/session"], ["me", "/me"]];
        if (project) {
          const base = "/projects/" + project;
          ask.push(["head", base + "/events?after=latest&wait=0"], ["project", base], ["members", base + "/members"]);
        }
        // §5.4, §2.3: the bundle reads its project parts for members only; an outsider's are
        // `not_found`, whatever the single routes answer them.
        const [owner, slug] = (project || "").split("/");
        const members = (p) => !(project && slug && outsideFull(owner, slug) && p.startsWith("/projects/"));
        return Promise.all(ask.map(([key, p]) => (members(p) ? fromFixtures("GET", p) : Promise.reject(new ApiError("Not found", 404, p, "not_found"))).then((answer) => [key, { status: 200, body: answer }],
          (err) => [key, { status: err.status || 500, body: { error: { code: err.code || "internal", message: err.message, details: err.details || {} } } }])))
          .then((parts) => Object.fromEntries(parts));
      }
      let path = asked;
      // §16.12: while a window runs the hub refuses nearly everything, before it asks who calls.
      const running = maintenanceView(false);
      if (running && running.state === "running" && !MAINTENANCE_OPEN.test(path) && !(method === "GET" && path === "/me")) {
        fail(503, "maintenance", "the hub is in a maintenance window", fullPath,
          { from: running.from, until: running.until, text: running.text, retry_after: Math.max(1, Math.ceil((Date.parse(running.until) - Date.now()) / 1000)) });
      }
      // The hub serves its machine form and the landing page without a session.
      // Signed out, the fixture hub still answers what a visitor calls, and the
      // device codes, whose other side this one tab plays too.
      if (!fixtureSignedIn && !/^\/auth\/(session|login|logout|register|methods|device-login(\/complete)?|email-link|email-code|password-reset(\/check|\/complete)?|device-codes(\/.*)?|oauth\/[^/]+\/start|oauth\/signup)$/.test(path) && path !== "/legal" && path !== "/openapi.json" && path !== "/maintenance" && !path.startsWith("/invitations/")
        && path !== "/site/chrome" && !/^\/auth\/pages\/[^/]+$/.test(path)) {
        fail(401, "unauthenticated", "Not signed in", fullPath);
      }
      // The fixture hub holds this session in enrolment (§2.8.5): outside /auth/* and the address
      // confirmation's two calls (§2.11.4) it refuses.
      if (window.MAITY_FIXTURE_ENROLMENT && !path.startsWith("/auth/") && !(method === "POST" && /^\/me\/address-confirmation(\/confirm)?$/.test(path))) fail(403, "forbidden", "set up the second factor", fullPath, { reason: "second_factor_enrolment_required" });
      // §2.11.4: an unconfirmed account's second-factor session reaches its step and the two ways
      // out; a full session is refused what waits for the confirmation, before any side effect.
      const waiting = fixtureSignedIn ? unconfirmedState() : null;
      if (waiting && waiting.sf && !SECOND_STEP_REACHES.test(method + " " + path)) fail(403, "forbidden", "this session owes the second factor", fullPath, { reason: "second_factor_required" });
      if (waiting && !waiting.sf && unconfirmedWaits(method, path, body)) fail(403, "forbidden", "this waits until the account's address is confirmed", fullPath, { reason: "address_unconfirmed" });
      // A second-factor session's ways out prove themselves with the password in the body (§2.11.4).
      if (!(waiting && waiting.sf) && stepUpOwed(method, path, body)) fail(403, "forbidden", "this call needs your second factor first", fullPath, { reason: "step_up_required" });
      // A public project read from outside (§2.3): its own routes, before any other.
      const outside = outsideRead(method, path, query, fullPath, body);
      if (outside !== undefined) return withCanConfirm(null, JSON.parse(JSON.stringify(outside)), true);
      path = namespaced(path, fullPath, method);
      for (const [verb, pattern, handler] of routes) {
        if (verb !== method) continue;
        const match = pattern.exec(path);
        // Hand out copies, like a network answer would; a card's can_confirm is the reader's (§6.4).
        if (match) {
          const answer = JSON.parse(JSON.stringify(handler(match, body || {}, fullPath, query, headers || null)));
          // An unknown project's list answers its query's 400 or 404 inside the route, never an answer.
          if (path.startsWith("/projects/" + UNRESOLVED + "/")) fail(404, "not_found", "Not found", fullPath);
          const cards = /^\/projects\/([^/]+)\/tasks(\/|$)/.exec(path);
          return cards ? withCanConfirm(cards[1], answer, false) : answer;
        }
      }
      return fail(404, "not_found", "No fixture for " + method + " " + path, fullPath);
    });
  }

  // ---- API mode -----------------------------------------------------------

  // The CSRF token from GET /auth/session; the readable maity_csrf cookie
  // carries the same value and is preferred when present.
  let sessionCsrf = null;
  // The session as GET /auth/session last answered it (§2.6, its join_url among it),
  // kept for a view that needs it again; cleared when the session ends.
  let lastSession = null;
  // How many session reads were started: only the newest sets the language (request, below).
  let sessionReads = 0;

  function csrfToken() {
    for (const part of document.cookie.split(";")) {
      const eq = part.indexOf("=");
      if (eq > 0 && part.slice(0, eq).trim() === "maity_csrf") {
        return decodeURIComponent(part.slice(eq + 1).trim());
      }
    }
    return sessionCsrf;
  }

  // signal: an AbortSignal that cancels the request (a held long-poll the
  // page no longer wants, js/notify.js).
  async function fromApi(method, path, body, raw, signal, headers) {
    const init = {
      method,
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    };
    if (signal) init.signal = signal;
    // Every POST, PATCH and DELETE of a cookie session carries the token;
    // without one the hub answers 403 csrf_mismatch.
    if (method !== "GET" && method !== "HEAD") {
      const token = csrfToken();
      if (token) init.headers["X-CSRF-Token"] = token;
    }
    if (raw) {
      // An image upload (§11.2): the raw bytes, typed, no JSON.
      init.headers["Content-Type"] = raw;
      init.body = body;
    } else if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    if (headers) {
      Object.keys(headers).forEach((name) => {
        if (headers[name] != null && headers[name] !== "") init.headers[name] = headers[name];
      });
    }
    let res;
    try {
      res = await fetch(API_BASE + path, init);
    } catch (err) {
      if (err && err.name === "AbortError") throw new ApiError("Cancelled", 0, path, "aborted");
      throw new ApiError("The hub did not answer: " + err.message, 0, path);
    }
    // Maity-Server-Time on every answer (docs/api.md §1.2): how far this
    // browser's clock is off the hub's, for judging expiry as the hub does.
    const served = res.headers && res.headers.get ? Date.parse(res.headers.get("Maity-Server-Time") || "") : NaN;
    if (!Number.isNaN(served)) skew = served - Date.now();
    // Maity-Web-Version on every answer (docs/api.md §1.1): a newer dashboard deployed under
    // this page offers a reload (js/new-version.js).
    const web = res.headers && res.headers.get ? res.headers.get("Maity-Web-Version") : null;
    if (web && M.newVersion) M.newVersion.seen(web);
    if (!res.ok) {
      let detail = res.statusText;
      let code = res.headers && res.headers.get ? res.headers.get("Maity-Error") : null;
      let details = {};
      try {
        const data = await res.json();
        if (data && data.error) {
          code = data.error.code || code;
          detail = data.error.message || data.error.code || detail;
          details = data.error.details || {};
        }
      } catch (ignored) {
        // Not JSON; the status text and the Maity-Error header are all there is.
      }
      if (code === "csrf_mismatch") detail += " (reload the page to get a fresh token)";
      // A rate limit's wait comes as the Retry-After header only (§1.4): kept with the details.
      const wait = (res.status === 429 || res.status === 503) && res.headers && res.headers.get ? Number(res.headers.get("Retry-After")) : NaN;
      if (Number.isFinite(wait) && wait > 0 && !("retry_after" in details)) details = Object.assign({}, details, { retry_after: wait });
      throw new ApiError(detail || ("HTTP " + res.status), res.status, path, code, details);
    }
    // 204 has no body: a deletion, a removal, a withdrawal (§6.26 among them).
    if (res.status === 204) return null;
    return res.json();
  }

  let skew = 0;
  let sessionBlocked = false;

  // GET /bootstrap (docs/api.md §5.4): the boot's first reads in one call. prime() asks it and keeps
  // its parts as one-shot answers for exactly those reads: the window, the session, /me and, for
  // a project view, the project, its members and the event head. The boot's own calls stay where
  // they are and take their answer from the part, through requestOnce's usual handling (the
  // session's language, a 401, the 503 window, the time zone). An answer without parts (an older
  // hub's 404, a limit, a refusal, no answer) keeps nothing: every read goes to its own route.
  // unprime(token) ends them when that boot is done; they serve no read once `live()` says the
  // drawing that asked is over; a newer prime replaces them; 15 s at most.
  let primed = null;
  let primes = 0;
  const PRIMED_MS = 15000;
  // What the fixture hub was asked from the page, in order (smoke counts the boot's calls).
  const fixtureAsked = [];
  function prime(project, live) {
    const base = project ? "/projects/" + projectPath(project) : null;
    const path = "/bootstrap" + (project ? "?project=" + projectPath(project) : "");
    if (source === "fixtures") fixtureAsked.push("GET " + path);
    const answer = (source === "fixtures" ? fromFixtures("GET", path) : fromApi("GET", path))
      .then((parts) => (parts && parts.session && parts.me && parts.maintenance ? parts : null), () => null);
    const paths = new Map([["/maintenance", "maintenance"], ["/auth/session", "session"], ["/me", "me"]]);
    if (base) {
      paths.set(base, "project");
      paths.set(base + "/members", "members");
      paths.set(base + "/events?after=latest&wait=0", "head");
    }
    primed = { token: ++primes, at: Date.now(), answer, paths, live: live || (() => true) };
    return primed.token;
  }
  function unprime(token) {
    if (primed && (token === undefined || primed.token === token)) primed = null;
  }
  // The part for this read, once, as a promise of its body or of the single route's ApiError; null
  // when none is kept for it. `single` asks the route itself when the bundle brought no parts.
  function fromPrimed(method, path, single) {
    if (method !== "GET" || !primed || !primed.paths.has(path)) return null;
    if (Date.now() - primed.at > PRIMED_MS || !primed.live()) { primed = null; return null; }
    const key = primed.paths.get(path);
    primed.paths.delete(path);
    return primed.answer.then((parts) => {
      const part = parts && parts[key];
      if (!part) return single();
      if (part.status >= 200 && part.status < 300) return part.body;
      const e = (part.body && part.body.error) || {};
      let details = e.details || {};
      // A part carries no headers: the wait a 503 window's Retry-After gives comes from its end (§5.4).
      if (part.status === 503 && details.until && !("retry_after" in details)) {
        const wait = Math.ceil((Date.parse(details.until) - (Date.now() + skew)) / 1000);
        if (Number.isFinite(wait)) details = Object.assign({}, details, { retry_after: Math.max(1, wait) });
      }
      throw new ApiError(e.message || e.code || ("HTTP " + part.status), part.status, path, e.code || null, details);
    });
  }
  const obsoleteSession = (path) => new ApiError("The session ended", 0, path, "aborted");

  // §5.1: every absolute time is shown in the account's zone, or the browser's without one. A GET
  // /me answer sets it only when it passed the session check (an answer of an ended session is
  // refused before this) and no change of the zone was saved while it was on its way; a saved
  // change of the settings sets it from their answer.
  let zoneSaves = 0;
  // quiet: a read started before the drawing knows whether there is a session (the boot's
  // notifications head, js/app.js): its 401, enrolment 403 or 503 maintenance tells the page
  // nothing, since the drawing has not yet read the session and the window that would decide it
  // (tsk-zf3wd9t5gjab).
  function request(method, path, body, raw, signal, headers, quiet) {
    const saves = zoneSaves;
    const answer = requestOnce(method, path, body, raw, signal, headers, quiet);
    const setZone = (name) => { if (M.i18n && M.i18n.setZone) M.i18n.setZone(name); };
    if (method === "GET" && path === "/me") {
      return answer.then((m) => { if (saves === zoneSaves && m && m.member && m.member.kind === "human") setZone(m.member.timezone); return m; });
    }
    if (method === "PATCH" && path === "/me/notification-settings") {
      return answer.then((s) => { if (s && s.email && "timezone" in s.email) { zoneSaves += 1; setZone(s.email.timezone); } return s; });
    }
    return answer;
  }
  function requestOnce(method, path, body, raw, signal, headers, quiet) {
    const publicCall = PUBLIC_PATH.test(path);
    // A write may change what the dashboard keeps between page switches (js/app.js): told first.
    // A tab's presence (§18.4) changes nothing the page shows, so it keeps what is kept.
    if (method !== "GET" && !(method === "POST" && path === "/me/presence") && M.onWrite) M.onWrite(path);
    const epoch = M.sessionEpoch || 0;
    // §16.12: a window that runs refuses with 503 `maintenance`; the page is told once, in one
    // place (js/maintenance.js), and the caller gets the refusal as before. Not by a quiet read:
    // the boot's head is refused while /bootstrap, which a window lets through, still runs, and
    // the redraw it would start asks the next quiet head, refused again, without end; the drawing
    // learns the window from its own reads and asks the head again itself (tsk-zf3wd9t5gjab).
    const told = (err) => { if (!quiet && err && err.code === "maintenance" && M.onMaintenance) M.onMaintenance(err.details || {}); throw err; };
    if (sessionBlocked && !publicCall) return Promise.reject(obsoleteSession(path));
    // In fixture mode an image travels with the Content-Type the page sniffed.
    const single = () => {
      if (source !== "fixtures") return fromApi(method, path, body, raw, signal, headers);
      fixtureAsked.push(method + " " + path);
      return fromFixtures(method, path, raw ? { blob: body, type: raw, size: body.size } : body, headers);
    };
    const p = (fromPrimed(method, path, single) || single()).catch(told);
    if (path === "/auth/session") {
      // Only the newest session read of this session sets the language (review of #1524): an
      // older answer that comes back after it, a 401 above all, would switch a newer session's
      // language back.
      const asked = ++sessionReads;
      const newest = () => asked === sessionReads && epoch === (M.sessionEpoch || 0);
      return p.then((s) => {
        if (epoch !== (M.sessionEpoch || 0)) throw obsoleteSession(path);
        sessionCsrf = s.csrf_token || null;
        lastSession = s;
        sessionBlocked = false;
        // Signed in: the account's interface_language, or without one the browser's (never the
        // frame, which is for visitors only: js/i18n.js).
        return newest() ? M.i18n.follow(s.member && s.member.interface_language, true).then(() => s) : s;
      }, (err) => {
        if (err && err.status === 401 && newest()) return M.i18n.follow(null).then(() => { throw err; });
        throw err;
      });
    }
    // A 401 on a call that needs the session: it ended (expired, revoked,
    // ended elsewhere). The page is told once, in one place (js/app.js).
    if (!publicCall) {
      // Which session asked: a late 401 of an earlier one ends no later one.
      return p.then((answer) => {
        if (sessionBlocked || epoch !== (M.sessionEpoch || 0)) throw obsoleteSession(path);
        return answer;
      }, (err) => {
        if (quiet) throw err;
        if (err && err.status === 401 && M.onSessionEnded) M.onSessionEnded(path, epoch);
        // The hub moved a running session into enrolment (§2.8.5): the setup is all it reaches now.
        if (err && err.status === 403 && err.details && err.details.reason === "second_factor_enrolment_required" && M.onEnrolmentRequired) M.onEnrolmentRequired();
        throw err;
      });
    }
    return p;
  }
  // The calls a visitor without a session makes, where a 401 says nothing ended.
  // Signing in and out, registering and the session check answer 401 to a
  // visitor by design; every other /auth/* call is the session's own.
  // The path carries its query (the device-login wait, ?wait=0): a public
  // route ends at the path, whatever query follows.
  const PUBLIC_PATH = /^\/(auth\/(session|login|logout|register|methods|device-login(\/complete)?|email-link|email-code|password-reset(\/check|\/complete)?|oauth\/[^/?]+\/start|oauth\/signup)|auth\/pages\/[^/?]+|site\/chrome|public\/pages\/[^?]+|public\/explore|legal|maintenance|bootstrap|openapi\.json|invitations\/[^/?]+)(\?|$)/;

  // Every page of a list, following next_cursor (docs/api.md §1.4). first, where given, is called
  // with the first page's items as soon as it is in, before the next is asked, and whether more
  // pages follow (the board draws from its open columns' first pages, tsk-qw08c8ds214g, and keeps
  // a column's count back while its later pages are read, tsk-ywf14h6qd6kq); the pages asked stay
  // the same.
  async function getAll(path, first) {
    const sep = path.includes("?") ? "&" : "?";
    let page = await request("GET", path + sep + "limit=200");
    const items = page.items.slice();
    if (first) first(items.slice(), !!page.next_cursor);
    while (page.next_cursor) {
      page = await request("GET", path + sep + "limit=200&cursor=" + encodeURIComponent(page.next_cursor));
      items.push(...page.items);
    }
    return { items, next_cursor: null };
  }

  M.api = {
    // The session read last (null before the first read or after the end).
    session: () => lastSession,
    endSession: () => {
      sessionBlocked = true;
      sessionCsrf = null;
      lastSession = null;
      M.sessionEpoch = (M.sessionEpoch || 0) + 1;
      // The next person in this tab sees times in the browser's zone until their own /me.
      if (M.i18n && M.i18n.setZone) M.i18n.setZone(null);
    },
    // Whether a 401 on this path says nothing about a session (above).
    isPublicPath: (path) => PUBLIC_PATH.test(path),
    // The hub's time as best known: this clock corrected by the last answer's.
    now: () => Date.now() + skew,
    // The fixture hub's `manages` count (§6.2), for the smoke test of its rule.
    fixtureManages,
    // The fixture hub's rule for the test mail's recipient (§16.3), for the smoke test.
    fixtureMailTestTo,
    // The fixture hub's bound on stars (§5.1), lowered by the smoke test for `too_many`.
    fixtureStarred,
    // The outsider's public project (`stranger/tool`), its `repository_public` set by the smoke test.
    fixtureOutside: OUTSIDE_TOOL.project,
    // Its members as the fixture keeps them, `page_served` among them, set by the smoke test.
    fixtureOutsideMembers: OUTSIDE_TOOL.members,
    // Its policy for an outsider's agent and the outsider's joins (§6.1, §3.1), set by the smoke test.
    fixtureOutsideJoins: OUTSIDE_TOOL.joins,
    // Its claims by outside agents (§6.1) and its cards, set by the smoke test.
    fixtureOutsidePolicy: OUTSIDE_TOOL.policy,
    fixtureOutsideTasks: OUTSIDE_TOOL.tasks,
    source,
    ApiError,
    // opts: { signal } cancels the read; { quiet } (request, above) tells the page of no 401,
    // enrolment 403 or maintenance 503.
    get: (path, opts) => request("GET", path, undefined, undefined, opts && opts.signal, undefined, !!(opts && opts.quiet)),
    getAll,
    // The boot's bundle (§5.4, above): prime(project or null, live) gives a token for unprime.
    prime,
    unprime,
    fixtureAsked,
    post: (path, body) => request("POST", path, body || {}),
    put: (path, body) => request("PUT", path, body || {}),
    // PUT of an image as its raw bytes; type is the sniffed Content-Type.
    putImage: (path, blob, type) => request("PUT", path, blob, type),
    // POST of a file as its raw bytes (§8.7); type is its Content-Type.
    postRaw: (path, blob, type) => request("POST", path, blob, type),
    // The URL of an attachment's bytes (§8.7): the hub's own path, or in
    // fixture mode the object URL of the file chosen in this tab.
    // A project's path segments from its full name (§6.25): `<owner>/<slug>`,
    // each part encoded, the slash between them kept.
    projectPath,
    // The campaign counts as the hub's CSV file (§16.7.2), for a download link: the hub
    // names it and sends it as an attachment; the fixture hub serves no file, so none.
    campaignsCsvUrl: (days) => (source === "fixtures" ? null : API_BASE + "/admin/statistics/campaigns?days=" + encodeURIComponent(days) + "&format=csv"),
    attachmentUrl: (full, id, download) => {
      if (source === "fixtures") return attachmentBlobs[fixtureSlug(full) + "/" + id] || null;
      return API_BASE + "/projects/" + projectPath(full) + "/attachments/" + encodeURIComponent(id) + "/content" + (download ? "?download=1" : "");
    },
    // The URL of a project's logo or banner for an <img>, or null when the
    // project view says there is none: the hub's own path, versioned by the
    // ETag; in fixture mode the image next to the project's JSON, or an upload.
    imageUrl: (full, kind, view) => {
      if (!IMAGE_KINDS.includes(kind) || !view || !view.available) return null;
      if (source === "fixtures") {
        const slug = fixtureSlug(full);
        return uploaded[slug + "/" + kind] || ("fixtures/" + encodeURIComponent(slug) + "/" + kind + ".png");
      }
      return API_BASE + "/projects/" + projectPath(full) + "/" + kind + "?v=" + encodeURIComponent(view.etag || "");
    },
    patch: (path, body) => request("PATCH", path, body || {}),
    // A body only where the route takes one (DELETE /orgs/{org}, its confirm).
    // headers: a call that sends one, such as Idempotency-Key on leaving a project (§1.5).
    del: (path, body, headers) => request("DELETE", path, body, undefined, undefined, headers),
    // The live fixture store, so a test can set a caller and put the same objects back.
    fixturesLive: () => (source === "fixtures" ? fixtures() : null),
  };
})(window.Maity);
