// Shell: sign-in, project switcher, header with project state and the
// owner's absence, navigation, the router on paths (js/route.js, §16.11).
// Each view is a function
// (ctx, root, args) registered in Maity.views; see inbox.md in context/
// for the order.
//
// Routes:
//   /all                         everything waiting for the human, all projects
//   /new                         create a project
//   /<owner>/<slug>/<view>[/<arg>...]  a view inside one project (§6.25)
//   (empty)                       /all with several projects, else the inbox
//                                 (no project yet: /all shows the empty state)
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatTime, formatAgo } = M.dom;

  // watch: the event kinds that change what the view shows; one arriving
  // from someone else offers a reload. The inbox follows the open counts,
  // the chat reads its own messages.
  // outsider: the view is one of those a signed-in human who is no member of a public project
  // reads there (docs/api.md §2.3; the owner, 2026-11-19: no separate view for outsiders, the
  // member views with what they may not do left out; web/context/shell.md f461c919). Each such
  // route is switched on here alone, Why's included (its reads open to an outsider only while
  // the repository is public, #2078). Every other route of the nav an outsider is not offered is
  // the project's stored public page where it has one, else its Overview
  // (the owner's decision of 2026-12-25, req-h6sxpknx9jpy; shell.md 7c33454d, `visitsPublic`).
  const NAV = [
    // An outsider who owns an agent here (trust `outside`) reads that agent's asks of them here
    // (§7, "An outside asker", tsk-rgx0h4k2gzjx): their personal requests of this project alone,
    // from `GET /requests`, never a project request route (js/inbox.js, `outside`).
    { route: "inbox", get label() { return M.t("nav.inbox"); }, outsider: "owner" },
    // Redrawn in place on task_*, request_*, probe_observed and member_* (js/overview.js).
    { route: "overview", get label() { return M.t("nav.overview"); }, outsider: true },
    { route: "board", get label() { return M.t("nav.board"); }, outsider: true, watch: /^task_/, get changed() { return M.t("nav.board.changed"); } },
    // The whole contract (js/contract.js, §6.8): opened from the overview's
    // Contract row and a contract card's section; its tab is the overview's.
    { route: "contract", get label() { return M.t("nav.contract"); }, tab: false, current: "overview" },
    // One card (/<owner>/<slug>/tasks/<id>, an id's link, js/ids.js): the board
    // with that card marked; its tab is the board's.
    { route: "tasks", view: "board", get label() { return M.t("nav.board"); }, tab: false, current: "board", outsider: true, watch: /^task_/, get changed() { return M.t("nav.board.changed"); } },
    { route: "team", view: "members", get label() { return M.t("nav.members"); }, outsider: true, watch: /^(member_|session_|credential_)/, get changed() { return M.t("nav.members.changed"); } },
    // The Team page's Organisation tab (js/org.js); its tab in the row is Members'.
    { route: "organisation", get label() { return M.t("nav.organisation"); }, tab: false, current: "team" },
    // One's own agents in the project (js/agents-page.js), the component of
    // /agents; right after Members (the maintainer, 2026-10-31; before Why since 2026-10-29).
    // An outsider who owns an agent here (trust `outside`) manages it from this tab too (§2.3,
    // "What an outsider reads"; tsk-s80r0zyp5ya3): its credentials, its removal, its placements.
    { route: "agents", view: "projectAgents", get label() { return M.t("nav.agents"); }, when: (ctx) => ctx.me.kind === "human", outsider: "owner", watch: /^(member_|credential_)/, get changed() { return M.t("nav.agents.changed"); } },
    // Managed agents (js/agents-page.js, §16.11's `placements`, tsk-3s3eb6bsp15n; "Where they
    // run" until tsk-vkyp71qp95n9): the Agents page's second tab, so no tab of its own in this
    // row; its list reads itself again on a placement event (js/placements.js).
    { route: "placements", view: "projectPlacements", get label() { return M.t("placements.title"); }, tab: false, current: "agents", outsider: "owner" },
    // An outsider who owns an agent here (trust `outside`) chats with it directly (§9.1, "An outsider's
    // agent and its owner", tsk-0mm651tfss4a): the tab is theirs too, for that chat alone.
    { route: "chat", get label() { return M.t("nav.chat"); }, outsider: "owner" },
    // The hub's listing (§8.8), new messages from the feed, in place (js/messages.js).
    { route: "messages", get label() { return M.t("nav.messages"); } },
    // The change feed (js/ticker.js); new items from the feed, in place.
    { route: "ticker", get label() { return M.t("nav.ticker"); } },
    // The files counted to one's share and, for members:admin, every one the reader may read
    // (js/files.js, §8.7.1); a human's view, as Agents is.
    { route: "files", get label() { return M.t("nav.files"); }, when: (ctx) => ctx.me.kind === "human" },
    // No tab: opened from the Chat tab, the Messages view and a chat (js/project-message.js).
    { route: "message", get label() { return M.t("nav.message"); }, tab: false },
    // One event by its number (js/event.js, §8.9), the target of a `seq 68216` link: it opens
    // the event where it lives, so it has no tab of its own.
    { route: "events", view: "event", get label() { return M.t("nav.event"); }, tab: false },
    // Where the hub knows the Keep the Why export (docs/api.md §6.1, §11.3).
    // For an outsider too (the owner, 2026-11-19): `outsider: false` takes it out of their nav.
    { route: "why", get label() { return M.t("nav.why"); }, outsider: true },
    // What the agents and members have written down (js/memory.js, §19, tsk-6tqytgmcp17p).
    { route: "memory", get label() { return M.t("nav.memory"); } },
    // The jour fixe (js/jour-fixe.js, §20): its rounds, one round at jour-fixe/<id>;
    // between Why and Settings (the maintainer, 2026-10-31).
    { route: "jour-fixe", view: "jourFixe", get label() { return M.t("nav.jour_fixe"); } },
    // The project's own settings, its last tab (the maintainer's request,
    // 2026-10-25); a save stays here.
    // One view in sub-tabs (§16.11, web/context/settings.md): the project's for its admins,
    // one's own at settings/mine for every human member.
    { route: "settings", get label() { return M.t("nav.settings"); }, when: (ctx) => ctx.canAdmin || ctx.me.kind === "human" },
  ];
  // `outsider: "owner"`: offered to an outsider only while one of their own agents is a member here with
  // trust `outside`, whose direct chat with them is theirs to read and write (§9.1).
  const ownsOutsideAgent = (ctx) => (ctx.members || []).some((m) => m.kind === "agent" && m.owner_id === ctx.me.id && m.trust === "outside");
  M.ownsOutsideAgent = ownsOutsideAgent;
  const offered = (ctx, item) => (!M.trust.outsider(ctx) || item.outsider === true || (item.outsider === "owner" && ownsOutsideAgent(ctx)))
    && (!item.admin || ctx.canAdmin) && (!item.when || item.when(ctx));
  // Whether a view of the nav the dashed tab does not open is, for this reader, the project's
  // stored public page (or the Overview where it has none) rather than "not found": an outsider
  // in the dashed tab of a project the hub let them read (`keptProject`, from outsiderContext, so
  // the project is public; a context made from a chat's item is not). The owner's decision of
  // 2026-12-25 (req-h6sxpknx9jpy, option A; "public is public"; web/context/shell.md 7c33454d)
  // supersedes in part the ruling of 2026-11-19 that the stored page never stands inside the tab:
  // the member views the tab opens stay as they are. The owner of an agent from outside gets it
  // too (the lead, 2026-12-25), for every view their own (`outsider: "owner"`) do not cover: those
  // are offered, so `known`, and never reach this.
  const visitsPublic = (ctx) => !!M.visitor && M.trust.outsider(ctx) && ctx.outsideViews === true && !!ctx.keptProject;

  M.views = M.views || {};

  // Counts and the open list are re-read on this interval (docs/api.md
  // §5.1: /me after an answer and on an interval), only while the tab is
  // shown; a tab shown again catches up within BACK_MS (context/refresh.md).
  const POLL_MS = 60000;
  const BACK_MS = 5000;
  const hidden = () => document.visibilityState === "hidden";

  // The open project's events are read on this interval, with wait=0, while
  // the tab is shown; see context/refresh.md for why not the long-poll.
  const EVENTS_MS = 15000;
  const EVENTS_PAGE = 200;

  // Events that change the header of every project view.
  const PROJECT_KINDS = /^(state_changed|absence_changed|policy_changed|rules_changed|project_updated)$/;
  // Events that move counts.inbox (§18.2): a request's, and a claim request's filing and settling,
  // a confirm settling through `task_claimed` (§6.5, tsk-ndmybdb2eeq7).
  const REQUEST_KINDS = /^(request_.*|claim_requested|claim_declined|task_claimed)$/;

  const own = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);

  // A project's address is its full name (§6.25, §16.11): /<owner>/<slug>/<view>.
  function projectLink(full, view, ...rest) {
    return "/" + M.api.projectPath(full) + "/" + [view].concat(rest).map(encodeURIComponent).join("/");
  }
  // The dashboard's own first words and the hub's (§16.11, "Reserved first
  // segments"): never a namespace, a handle may not be one of them.
  const OWN_WORDS = ["account", "admin", "agents", "all", "api", "assets", "badge", "chats", "components", "explore", "for", "health",
    "impressum", "imprint", "inbox", "invite", "join", "login", "mail", "new", "notifications", "observe", "privacy", "register",
    "requests", "runners", "settings", "sign-in", "terms"];
  // Read by js/ids.js: an id after one of them names no project. The hub's
  // own first words are also js/route.js's HUB list, so a word missing here
  // is still caught there: ids.js links only what M.route.isRoute accepts.
  M.reservedFirst = OWN_WORDS;

  // An address that can never be a page (docs/api.md §16.11), as the hub answers it `404`
  // (hub/src/maity_hub/paths.py, `never_a_page`): the path's words alone decide, never a read,
  // so "not found" there tells nobody whether a name exists.
  const NO_ROUTE_FIRST = ["components", "health", "imprint"];
  // The deepest route, /<owner>/<slug>/team/<id>/sessions/<instance>; below Why there is no bound.
  const DEEPEST = 6;
  const HANDLE = M.dom.NAME_RULES.handle.test; // §6.24, the one pattern of js/dom.js
  function neverAPage(parts) {
    if (!parts.length) return false;
    const first = parts[0];
    if (!HANDLE.test(first) || NO_ROUTE_FIRST.includes(first)) return true;
    // Below the dashboard's own first words only the depth counts.
    const shaped = !OWN_WORDS.includes(first);
    if (shaped && parts.length === 2 && parts[1] === "agents") return true;
    if (shaped && parts.length >= 3 && parts[1] !== "agents") {
      if (!NAV.some((n) => n.route === parts[2])) return true;
      if (parts[2] === "why") return false;
    }
    return parts.length > DEEPEST;
  }
  M.neverAPage = neverAPage;

  // One segment, split before it is decoded (§16.11): an escape that does not decode leaves the
  // segment as it was sent, where it used to throw and draw the failed page.
  function segmentOf(raw) {
    try {
      return decodeURIComponent(raw);
    } catch (err) {
      return raw;
    }
  }

  function parseRoute() {
    // A route's own query (/login?next=…) is the page's to read (M.route.current).
    const parts = M.route.current().path.split("/").filter(Boolean).map(segmentOf);
    if (!parts.length) return { scope: null };
    if (neverAPage(parts)) return { scope: "never" };
    // A project's two segments as decoded: never "." or "..", never one with a slash in it (%2F), so a
    // crafted address cannot point the API base at another hub path (tsk-t232a5ttpeer). Only these:
    // below Why a segment may be a whole URL (js/ktw-host.js, `at/<uuid>/<canonical>`).
    const projectShaped = (owner, slug) => [owner, slug].every((p) => p !== "." && p !== ".." && !p.includes("/"));
    if (parts[0] === "observe" && parts[2] && !projectShaped(parts[1], parts[2])) return { scope: "never" };
    if (parts[0] === "chats" && parts[3] && !projectShaped(parts[1], parts[2])) return { scope: "never" };
    if (parts[1] && !OWN_WORDS.includes(parts[0]) && !projectShaped(parts[0], parts[1])) return { scope: "never" };
    // Signed out as much as signed in: an invitation (§3.4) and registration (§2.7).
    if (parts[0] === "invite" && parts[1]) return { scope: "invite", token: parts[1] };
    // /invite alone: the person invitations of one's projects (§16.11, js/invitations.js).
    if (parts[0] === "invite") return { scope: "invitations" };
    if (parts[0] === "register") return { scope: "register" };
    // §2.10: the mailed link of a forgotten password, signed in or not.
    if (parts[0] === "sign-in" && parts[1] === "reset" && !parts[2]) return { scope: "reset" };
    if (parts[0] === "notifications") return { scope: "notifications" };
    if (parts[0] === "chats") return { scope: "chats", args: parts.slice(1) };
    // The login page, always reachable (docs/api.md §16.7); signed in, the root.
    if (parts[0] === "login") return { scope: "login" };
    if (parts[0] === "all" && parts[1] === "jour-fixe") return { scope: "all-jour-fixe" };
    if (parts[0] === "all" && parts[1] === "why") return { scope: "all-why" };
    if (parts[0] === "all" && parts[1] === "whats-new") return { scope: "all-whats-new" };
    if (parts[0] === "all") return { scope: "all" };
    if (parts[0] === "new") return { scope: "new" };
    // Signed in, /explore is the Explore tab (§16.9, "Explore, signed in"); signed out the hub's page.
    if (parts[0] === "explore" && !parts[1]) return { scope: "explore" };
    // /account/orgs[/<handle>]: organisations (§6.26), under the account (organisations.md).
    if (parts[0] === "account" && parts[1] === "orgs") return { scope: "orgs", args: parts.slice(2) };
    // The mail's link that confirms an unconfirmed account's address (§2.11.4, js/unconfirmed.js).
    if (parts[0] === "account" && parts[1] === "confirm-address" && !parts[2]) return { scope: "confirm-address" };
    // /settings/forge: the account's Forge access (§11.4, §16.11), where the hub's setup redirect lands.
    if (parts[0] === "settings" && parts[1] === "forge" && !parts[2]) return { scope: "account", args: ["forge"] };
    if (parts[0] === "account") return { scope: "account", args: parts.slice(1) };
    // /runners[/pair]: one's runners; /pair opens the pairing form at once (js/runners.js).
    if (parts[0] === "runners") return { scope: "runners", args: parts.slice(1) };
    // /agents[/<id>]: one's agent profiles across projects (js/agents-page.js).
    if (parts[0] === "agents") return { scope: "agents", args: parts.slice(1) };
    if (parts[0] === "observe" && parts[2]) return { scope: "observe", slug: parts[1] + "/" + parts[2], args: parts.slice(3) };
    if (parts[0] === "admin" && !parts[1]) return { scope: "instance-admin" };
    // The two sections a notification links into (§18.2): Registration, and Reports with one report opened;
    // Maintenance, where the full page of a running window leads (§16.12); and Pages with a part of it (tsk-fct4awzw3k30).
    if (parts[0] === "admin" && (parts[1] === "registration" && !parts[2] || parts[1] === "reports" && !parts[3]
      || parts[1] === "maintenance" && !parts[2]
      || parts[1] === "pages" && !parts[3] && (!parts[2] || ["landing", "legal", "sign-in", "sign-up", "site"].includes(parts[2])))) {
      return { scope: "instance-admin", section: parts[1], args: parts.slice(2) };
    }
    // /<handle>/agents names nothing since the person's agents stand on their one page (§16.9, "A
    // person's agents", tsk-2t7efzj1p8zt): the person scope answers it with "not found", no redirect.
    // `agents` is never a slug (a project view), and an agent's own page, /<owner>/agents/<handle>,
    // stays the project scope's.
    if (parts.length === 2 && parts[1] === "agents" && !OWN_WORDS.includes(parts[0])) return { scope: "person", handle: parts[0], tab: "agents" };
    if (parts[1] && !OWN_WORDS.includes(parts[0])) {
      return { scope: "project", slug: parts[0] + "/" + parts[1], route: parts[2] || "inbox", args: parts.slice(3) };
    }
    // /<handle>: a person or an organisation, the dashboard's own view of them (§6.27, §16.11).
    if (!OWN_WORDS.includes(parts[0])) return { scope: "person", handle: parts[0] };
    return { scope: "unknown" };
  }

  // Whether an address shows a visitor nothing once its public page, if any, was asked for
  // (§16.11): an address that can never be a page (neverAPage, the hub's `404`), a handle, or a
  // project address whose view word is none of the dashboard's. An
  // address under one of the dashboard's own first words keeps the sign-in, which leads on
  // there (`/sign-in/code`, `/requests/<id>` from a mail, `/inbox`), even where it names no view.
  function showsVisitorNothing(where) {
    if (where.scope === "person" || where.scope === "never") return true;
    return where.scope === "project" && !NAV.some((n) => n.route === where.route);
  }

  function errorBox(err) {
    const status = err.status ? "HTTP " + err.status + (err.code ? " " + err.code : "") + ": " : "";
    return h("div", { class: "error", role: "alert" },
      h("strong", null, err.path ? M.t("error.load_failed_at", { path: err.path }) : M.t("error.load_failed")),
      h("p", null, status + err.message));
  }

  // The status line of a form: "Saving…", then nothing or the error.
  function statusLine() {
    const el = h("p", { class: "send-status", role: "status" });
    return {
      el,
      busy: (text) => { el.textContent = text; el.className = "send-status"; },
      done: () => { el.textContent = ""; el.className = "send-status"; },
      // A success, "saved" or "nothing changed" alike: the words in a span.ok, the one way every
      // view says it (tsk-d2mm4pwvwzza).
      ok: (words) => { el.textContent = ""; el.className = "send-status"; append(el, h("span", { class: "ok" }, words)); },
      // sentence: the catalog's whole sentence with {reason} where its language puts the reason
      // (tsk-0zbms0wwqhmm), or "" for the reason alone. An ambiguous mention is said with the long
      // forms to write (§8.6).
      fail: (sentence, err) => { el.textContent = M.reasonIn(sentence, (M.dom.ambiguousMention(err) || err).message); el.className = "send-status failed"; },
    };
  }

  // A read that only fills one control of a form (the cards a message may be about, the roles a
  // card may need): when it fails, the line under that control says so, with Try again, which
  // makes that read alone again. Any rejection is a failure, a 404 too (context/shell.md); an
  // answer with nothing in it leaves the line empty, so the two never look alike. The form
  // around it stays usable throughout.
  //   control    the control the read fills; the line describes it
  //   id         the line's id
  //   sentence   (reason) => the catalog's sentence
  //   read       makes the read and fills the control; rejects when the read fails
  // start() makes the first read and never rejects. Focus moves only for whoever pressed Try
  // again and stayed: to the control once the read is in, since the button is gone then, or
  // back to the button when it failed again. Who moved on while the read ran (into the
  // message, say) keeps the focus where they put it: it moves only while it is still on the
  // button, or on nothing (a browser may drop it from the disabled button), and only into a
  // control still on the page in the form it was pressed in.
  function readNote(control, id, sentence, read) {
    // Neither carries send-status: the form's own status line is the one a query for it finds
    // (as the board's open-read line, js/board.js), and a refusal of the form is said there.
    const el = h("p", { class: "read-note", id, role: "status" });
    const said = h("span", null);
    const fail = (err) => {
      said.textContent = sentence((err && err.message) || String(err));
      again.disabled = false;
      if (!said.parentNode) append(el, said, " ", again);
    };
    const formOf = (n) => { for (let x = n; x; x = x.parentNode) if (x.tagName === "FORM") return x; return null; };
    const again = h("button", { type: "button", class: "small", onclick: async () => {
      if (again.disabled) return;
      const held = document.activeElement === again;
      const form = formOf(control);
      // At settlement: the reader stayed (the focus on the button, or on nothing), and `to`
      // is still on the page, in the form the button was pressed in.
      const stayed = (to) => {
        const a = document.activeElement;
        return held && (a === again || !a || a === document.body)
          && to.isConnected !== false && document.body.contains(to) && formOf(to) === form;
      };
      again.disabled = true;
      try { await read(); } catch (err) { fail(err); if (stayed(again)) again.focus(); return; }
      clear(el);
      if (stayed(control)) control.focus();
    } }, M.t("read.retry"));
    const described = control.getAttribute("aria-describedby");
    control.setAttribute("aria-describedby", described ? described + " " + id : id);
    return { el, start: () => read().catch(fail) };
  }

  // A paged listing the project's feed keeps current, as Messages (§8.8) and the Ticker
  // (§17.9) read theirs: the newest page first, older ones by the listing's cursor, and on
  // a signal the listing forward from the newest item shown, oldest first. Every read follows
  // next_cursor, which is null only on the last page (§1.4): a page may be short, even empty,
  // while more follow. Each view draws its items, its Older control and its empty line.
  //   list, status       the view's list and status line
  //   query(extra)       the listing's path, its filters and limit, extra appended
  //   forward(from, cur) the extra of a forward page: from the seq after which it reads, cur the cursor to follow
  //   item(x)            an item's element
  //   words              { readFailed(), newFailed(), added(count) }: what the status line says, read when said
  //   drawMore(), fillEmpty()   the view's Older control and empty line, from feed.cursor and feed.busy
  //   olderFocused(), paged(added, hadFocus)   optional: whether Older held the focus, and what an older page then does
  // A read belongs to one filter set: load(true) starts a new one, and an answer of an older one is dropped.
  const LIVE_PAGES = 20; // how many pages one forward round reads at most; the next round goes on from its cursor
  function pagedFeed(opts) {
    const { list, status, words } = opts;
    const shown = new Map();
    const feed = { shown, cursor: null, busy: false, top: 0, floor: 0 };
    let gen = 0;
    // A first page still on its way: no forward read until it is in, since top is not known
    // yet; a signal meanwhile is kept for after. True from the start, for the view's first page.
    let resetting = true;
    let liveAgain = false;
    // Whether the first page of this filter set is in; after a failed one a signal reads
    // that page again rather than everything from the start.
    let loaded = false;
    let liveBusy = false;
    // A forward round out of pages leaves its start and cursor to the next round.
    let liveFrom = null;
    let liveCursor = null;
    // The view left (feed.dispose, the route's disposer): no read starts any more, and one under
    // way drops its answer, as for a filter set replaced.
    let disposed = false;
    // Items of one answer not shown yet, each once, also within the answer.
    const fresh = (items) => items.filter((x, i) => !shown.has(x.seq) && items.findIndex((y) => y.seq === x.seq) === i);
    const mark = (x) => { shown.set(x.seq, x); if (x.seq > feed.top) feed.top = x.seq; };

    // A page, newest first: the first one of a filter set (reset), or the next older one
    // by the listing's cursor. given: a page already read.
    async function load(reset, given) {
      if (!reset && feed.busy) return;
      const mine = reset ? ++gen : gen;
      if (reset) { clear(list); shown.clear(); feed.top = 0; feed.cursor = null; liveFrom = null; liveCursor = null; resetting = true; loaded = false; }
      feed.busy = true;
      opts.drawMore();
      const hadFocus = !reset && !!opts.olderFocused && opts.olderFocused();
      let page = given;
      try {
        if (!page) page = await M.api.get(opts.query(feed.cursor ? "cursor=" + encodeURIComponent(feed.cursor) : null));
      } catch (err) {
        if (mine !== gen) return;
        feed.busy = false;
        resetting = false;
        opts.drawMore();
        status.fail(words.readFailed(), err);
        return;
      }
      if (mine !== gen) return;
      feed.busy = false;
      const added = fresh(page.items);
      added.forEach((x) => { mark(x); append(list, opts.item(x)); });
      feed.cursor = page.next_cursor;
      opts.fillEmpty();
      opts.drawMore();
      if (opts.paged) opts.paged(added, hadFocus);
      if (reset) {
        resetting = false;
        loaded = true;
        // The page is in: a failure said before is over.
        status.done();
        if (liveAgain) live();
      }
    }

    // New items with the feed. A signal while a read runs, or while a first page is on its
    // way, is kept: the read runs once more afterwards, so nothing waits for the next event.
    async function live() {
      if (disposed) return;
      if (liveBusy || resetting) { liveAgain = true; return; }
      if (!loaded) { load(true); return; }
      liveBusy = true;
      liveAgain = false;
      const mine = gen;
      let added = 0;
      const from = liveCursor ? liveFrom : feed.top || feed.floor;
      let next = liveCursor;
      try {
        for (let n = 0; n < LIVE_PAGES; n++) {
          const page = await M.api.get(opts.query(opts.forward(from, next)));
          if (mine !== gen) return;
          fresh(page.items).forEach((x) => { mark(x); list.insertBefore(opts.item(x), list.firstChild); added += 1; });
          next = page.next_cursor;
          if (!next) break;
        }
        liveFrom = next ? from : null;
        liveCursor = next;
        // A round out of pages yields, then goes on by itself for the same filter set: a quiet
        // feed brings no second signal, and the cursor says more is there (A2972 at #2309). A
        // reset, or a signal's round that reached the end meanwhile, makes it a no-op.
        if (next) window.setTimeout(() => { if (mine === gen && liveCursor && list.isConnected !== false) live(); }, pagedFeed.pauseMs);
      } catch (err) {
        if (mine === gen) status.fail(words.newFailed(), err);
        return;
      } finally {
        liveBusy = false;
        if (liveAgain && !resetting) live();
      }
      // Nothing new: a failure said earlier is over.
      if (!added) { status.done(); return; }
      opts.fillEmpty();
      status.done();
      append(status.el, h("span", null, words.added(added)));
    }

    feed.load = load;
    feed.live = live;
    // Seqs that arrived while none is shown: a forward read starts just below the first of them.
    // The generation moves on, so every await of a read under way finds its answer stale.
    feed.dispose = () => { disposed = true; gen += 1; };
    feed.below = (seqs) => { const at = Math.min(...seqs) - 1; feed.floor = feed.floor ? Math.min(feed.floor, at) : at; };
    return feed;
  }
  // The pause between a round out of pages and the next, in ms; a test may shorten it.
  pagedFeed.pauseMs = 1000;

  // The header lockup (web/brand/BRAND.md: 28 px, the small mark), one file
  // per theme; app.css shows the one the page's theme asks for, so a theme
  // picked in the menu switches it too. It is the way home: signed in to
  // everything waiting (/all), without a session to the instance's start
  // page (/); the link carries the name, the pictures none of their own.
  // A page of the frame (js/site-chrome.js) has its own h1, its form's heading: there the lockup
  // is no heading (tag "div").
  function brandTitle(signedIn, tag) {
    const home = signedIn === undefined ? !!M.api.session() : signedIn;
    const label = home ? M.t("header.brand.signed_in") : M.t("header.brand.signed_out");
    return h(tag || "h1", { class: "brand" },
      h("a", { class: "brand-home", href: home ? "/all" : "/", "aria-label": label, title: label },
        h("img", { class: "brand-lockup brand-light", src: "brand/maity-lockup.svg" + M.assetQuery("brand/maity-lockup.svg"), alt: "", width: "94", height: "28" }),
        h("img", { class: "brand-lockup brand-dark", src: "brand/maity-lockup-dark.svg" + M.assetQuery("brand/maity-lockup-dark.svg"), alt: "", width: "94", height: "28" })));
  }

  // The lockup already in the header, when the link still goes where this
  // drawing's does and the heading's tag is the same. renderHeader asks for
  // the signed-in home. The brand index.html ships points at "/", and a
  // signed-out header builds a new brand with brandTitle, so neither is kept
  // here. A later signed-in redraw keeps the element. The lockup <img>
  // nodes, including the ones index.html shipped, stay when keepImages finds
  // the same src and the same other attributes. The accessible name is
  // brought up to date on the kept link.
  function keptBrand(previous, signedIn, tag) {
    const old = previous && previous.querySelector ? previous.querySelector(".brand") : null;
    if (!old || old.tagName !== (tag || "h1").toUpperCase()) return null;
    const link = old.querySelector("a.brand-home");
    if (!link) return null;
    const home = signedIn === undefined ? !!M.api.session() : signedIn;
    if (link.getAttribute("href") !== M.route.href(home ? "/all" : "/")) return null;
    const label = home ? M.t("header.brand.signed_in") : M.t("header.brand.signed_out");
    if (link.getAttribute("aria-label") !== label) link.setAttribute("aria-label", label);
    if (link.getAttribute("title") !== label) link.setAttribute("title", label);
    return old;
  }

  // Light, dark, or as the system has it; per browser (js/theme.js). The
  // header's menu is for pages without a session (the maintainer's
  // instruction): signed in, the theme is chosen in Your account.
  const THEME_WORDS = {
    get system() { return M.t("theme.system"); }, get light() { return M.t("theme.light"); }, get dark() { return M.t("theme.dark"); },
  };
  const themeLabel = (t) => M.t("theme.label", { theme: THEME_WORDS[t] });
  function themeMenu() {
    if (!M.theme) return null;
    const theme = M.menuButton({
      label: themeLabel(M.theme.get()),
      listLabel: M.t("theme.title"),
      class: "theme-menu",
      face: M.icons.theme(M.theme.get(), 18),
      items: () => M.theme.THEMES.map((t) => ({
        label: THEME_WORDS[t],
        checked: t === M.theme.get(),
        onSelect: () => {
          M.theme.set(t);
          clear(theme.button);
          append(theme.button, M.icons.theme(t, 18));
          theme.button.setAttribute("aria-label", themeLabel(t));
          theme.button.setAttribute("title", themeLabel(t));
        },
      })),
    });
    return h("span", { class: "me" }, theme.el);
  }
  M.themeMenu = themeMenu;
  M.THEME_WORDS = THEME_WORDS;

  function stateBadge(state, note) {
    return h("span", { class: "state state-" + state, title: note || "" }, M.dom.word("project", state));
  }

  // The released mark (docs/api.md §6.1): set once with the first release
  // tag, never cleared; shown beside the state wherever the state is.
  function releasedDay(project) {
    return M.fmt.date(project.released_at);
  }
  // The selected project's two places one goes to often, beside its state
  // (the maintainer, tsk-n161gf6h8feb): its repository, with its forge's
  // mark, and the Keep the Why dashboard of the family's root. Each only
  // where the project has it, as plain https, in a tab of its own.
  const FORGES = { github: "GitHub", gitlab: "GitLab", gitea: "Gitea", bitbucket: "Bitbucket" };
  const forgeName = (forge) => (typeof forge === "string" && Object.hasOwn(FORGES, forge) ? FORGES[forge] : null);
  // 16 × 16 marks: GitHub's (Octicons, MIT), GitLab's simplified, and a
  // branch (Octicons) for any other forge, Gitea and Bitbucket included.
  const FORGE_MARKS = {
    github: "M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0016 8c0-4.42-3.58-8-8-8z",
    gitlab: "M8 15L1 9.8 2.6 2 5 6h6l2.4-4L15 9.8z",
    other: "M9.5 3.25a2.25 2.25 0 113 2.12V6A2.5 2.5 0 0110 8.5H6a1 1 0 00-1 1v1.13a2.25 2.25 0 11-1.5 0V5.37a2.25 2.25 0 111.5 0v1.84A2.49 2.49 0 016 7h4a1 1 0 001-1v-.63A2.25 2.25 0 019.5 3.25z",
  };
  const BOOK = "M2 2.5A1.5 1.5 0 013.5 1H13v11H3.5a.5.5 0 000 1H13v1.5H3.5A1.5 1.5 0 012 13V2.5zM5 4v1h5V4H5z";
  // The project's own links (§6.11), in this order, each with its word and a 16 × 16 mark
  // (Octicons, MIT): an issue, a book, a speech bubble, a page, a chat bubble. Docs stands
  // after Discussions and before Chat, where the maintainer listed it (tsk-qeftb8bg0yt6).
  const OWN_LINKS = [
    ["issues", () => M.t("project.link.issues"), "M8 1.5a6.5 6.5 0 100 13 6.5 6.5 0 000-13zM0 8a8 8 0 1116 0A8 8 0 010 8zm9 3a1 1 0 11-2 0 1 1 0 012 0zm-.25-6.25a.75.75 0 00-1.5 0v3.5a.75.75 0 001.5 0v-3.5z"],
    ["wiki", () => M.t("project.link.wiki"), BOOK],
    ["discussions", () => M.t("project.link.discussions"), "M1.75 1A1.75 1.75 0 000 2.75v6.5C0 10.216.784 11 1.75 11H3v3.25a.75.75 0 001.28.53L7.56 11H11.25A1.75 1.75 0 0013 9.25v-6.5A1.75 1.75 0 0011.25 1H1.75z"],
    ["docs", () => M.t("project.link.docs"), "M2 1.75C2 .784 2.784 0 3.75 0h6.586c.464 0 .909.184 1.237.513l2.914 2.914c.329.328.513.773.513 1.237v9.586A1.75 1.75 0 0 1 13.25 16h-9.5A1.75 1.75 0 0 1 2 14.25Zm1.75-.25a.25.25 0 0 0-.25.25v12.5c0 .138.112.25.25.25h9.5a.25.25 0 0 0 .25-.25V6h-2.75A1.75 1.75 0 0 1 9 4.25V1.5Zm6.75.062V4.25c0 .138.112.25.25.25h2.688l-.011-.013-2.914-2.914-.013-.011Z"],
    ["chat", () => M.t("project.link.chat"), "M2.75 2h10.5c.966 0 1.75.784 1.75 1.75v7A1.75 1.75 0 0113.25 12.5H6.06L3.28 14.78A.75.75 0 012 14.25V12.5h-.25A1.75 1.75 0 010 10.75v-7C0 2.784.784 2 1.75 2h1z"],
  ];
  // The links that are set, as plain https only: what the header and the overview show.
  const ownLinks = (project) => OWN_LINKS.map(([key, label, d]) => ({ key, label: label(), d, url: M.dom.safeUrl(((project && project.links) || {})[key]) }))
    .filter((x) => x.url);
  // The forge's pages under the repository (docs/api.md §6.11), built in the browser from
  // `repository.url` and `repository.forge` alone; the hub reads none of them. Per shape: the
  // pull requests, the workflows (Actions where the forge calls them so, Pipelines on GitLab and
  // Bitbucket Cloud), a commit and a file at a ref. `other`, and a forge not in this table, get none.
  const seg = (path) => path.split("/").map(encodeURIComponent).join("/");
  const FORGE_PAGES = {
    github: { pulls: "/pulls", actions: "/actions", commit: (sha) => "/commit/" + sha, file: (ref, path) => "/blob/" + ref + "/" + seg(path) },
    gitlab: { pulls: "/-/merge_requests", pipelines: "/-/pipelines", commit: (sha) => "/-/commit/" + sha, file: (ref, path) => "/-/blob/" + ref + "/" + seg(path) },
    // Gitea names a branch and a commit apart in a file's address; every other forge takes either as the ref.
    gitea: { pulls: "/pulls", actions: "/actions", commit: (sha) => "/commit/" + sha, file: (ref, path) => "/src/branch/" + ref + "/" + seg(path),
      fileAt: (sha, path) => "/src/commit/" + sha + "/" + seg(path) },
    bitbucket: { pulls: "/pull-requests", pipelines: "/pipelines", commit: (sha) => "/commits/" + sha, file: (ref, path) => "/src/" + ref + "/" + seg(path) },
    // Bitbucket Data Center: no Pipelines of its own, a file by its browse page at a ref.
    bitbucket_dc: { pulls: "/pull-requests", commit: (sha) => "/commits/" + sha, file: (ref, path) => "/browse/" + seg(path) + "?at=" + ref },
  };
  // The values of `repository.forge` (§6.1) that have forge pages; `other` and anything else have none.
  const FORGE_KINDS_LINKED = ["github", "gitlab", "gitea", "bitbucket"];
  // The repository's URL without a trailing slash or `.git`, and the row of FORGE_PAGES it takes.
  // Bitbucket only in its two forms (§6.1): `bitbucket.org/{workspace}/{repo}` and a path
  // `projects/{KEY}/repos/{slug}` (Data Center); any other Bitbucket path keeps the repository link alone.
  function forgeOf(url, forge) {
    const safe = url && M.dom.safeUrl(url);
    // Only a `forge` of §6.1 chooses a row; the table's own rows (Data Center's) are never a value.
    if (!safe || !FORGE_KINDS_LINKED.includes(forge)) return null;
    const base = String(safe).replace(/\/+$/, "").replace(/\.git$/, "");
    const m = /^https:\/\/([^/]+)\/(.+)$/i.exec(base);
    if (!m) return null;
    let shape = forge;
    if (forge === "bitbucket") {
      const parts = m[2].split("/");
      if (m[1].toLowerCase() === "bitbucket.org" && parts.length === 2) shape = "bitbucket";
      else if (parts.length === 4 && parts[0] === "projects" && parts[2] === "repos") shape = "bitbucket_dc";
      else return null;
    }
    return Object.hasOwn(FORGE_PAGES, shape) ? { base, pages: FORGE_PAGES[shape] } : null;
  }
  const forgePage = (url, forge, page) => {
    const f = forgeOf(url, forge);
    return f && typeof f.pages[page] === "string" ? f.base + f.pages[page] : null;
  };
  // A commit's page (40 hex digits only), a file's page at a branch, and a file's page at a commit
  // (40 hex digits only), for js/messages.js, js/overview.js and js/board.js: null where the forge has none.
  M.forgePages = {
    fileAt(repo, sha, path) {
      const f = repo ? forgeOf(repo.url, repo.forge) : null;
      if (!f || !/^[0-9a-f]{40}$/.test(String(sha)) || !path) return null;
      return f.base + (f.pages.fileAt || f.pages.file)(sha, path);
    },
    commit(repo, sha) {
      const f = repo ? forgeOf(repo.url, repo.forge) : null;
      return f && /^[0-9a-f]{40}$/.test(String(sha)) ? f.base + f.pages.commit(sha) : null;
    },
    file(repo, ref, path) {
      const f = repo ? forgeOf(repo.url, repo.forge) : null;
      return f && ref && path ? f.base + f.pages.file(encodeURIComponent(ref), path) : null;
    },
  };
  const PULLS_MARK = "M1.5 3.25a2.25 2.25 0 1 1 3 2.122v5.256a2.251 2.251 0 1 1-1.5 0V5.372A2.25 2.25 0 0 1 1.5 3.25Zm5.677-.177L9.573.677A.25.25 0 0 1 10 .854V2.5h1A2.5 2.5 0 0 1 13.5 5v5.628a2.251 2.251 0 1 1-1.5 0V5a1 1 0 0 0-1-1h-1v1.646a.25.25 0 0 1-.427.177L7.177 3.427a.25.25 0 0 1 0-.354ZM3.75 2.5a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5Zm0 9.5a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5Zm8.25.75a.75.75 0 1 0 1.5 0 .75.75 0 0 0-1.5 0Z";
  const ACTIONS_MARK = "M8 0a8 8 0 1 1 0 16A8 8 0 0 1 8 0ZM1.5 8a6.5 6.5 0 1 0 13 0 6.5 6.5 0 0 0-13 0Zm4.879-2.773 4.264 2.559a.25.25 0 0 1 0 .428l-4.264 2.559A.25.25 0 0 1 6 10.559V5.442a.25.25 0 0 1 .379-.215Z";
  function mark(d) {
    return M.dom.svg("svg", { viewBox: "0 0 16 16", width: "16", height: "16", "aria-hidden": "true", focusable: "false", class: "header-link-mark" },
      M.dom.svg("path", { d, fill: "currentColor" }));
  }
  function projectLinks(project) {
    const repo = project.repository && M.dom.safeUrl(project.repository.url);
    const forge = project.repository && project.repository.forge;
    const exp = project.keep_the_why_export;
    const root = exp && (exp.members || []).find((m) => m.path === "");
    const why = root && M.dom.safeUrl(root.dashboard_url);
    // "Repository" whatever the forge (the maintainer, 11b7e786): its mark says which forge,
    // and the project's own links stand beside it.
    const name = M.t("project.link.repository");
    const pulls = forgePage(repo, forge, "pulls");
    const actions = forgePage(repo, forge, "actions");
    // Pipelines on GitLab and Bitbucket Cloud (§6.11), in the place Actions has on the others.
    const pipelines = forgePage(repo, forge, "pipelines");
    const said = forgeName(forge);
    return [
      repo ? h("a", { class: "header-link", href: repo, target: "_blank", rel: "noopener noreferrer",
        "aria-label": M.t("project.link.opens", { what: said ? M.t("project.link.repository_on", { forge: said }) : name }), title: repo },
      mark((typeof forge === "string" && Object.hasOwn(FORGE_MARKS, forge) && FORGE_MARKS[forge]) || FORGE_MARKS.other), h("span", { class: "header-link-text" }, name)) : null,
      [actions ? { label: M.t("project.link.actions"), said: M.t("project.link.actions_on", { forge: said }), d: ACTIONS_MARK, url: actions } : null,
        pipelines ? { label: M.t("project.link.pipelines"), said: M.t("project.link.pipelines_on", { forge: said }), d: ACTIONS_MARK, url: pipelines } : null,
        pulls ? { label: M.t("project.link.pull_requests"), d: PULLS_MARK, url: pulls } : null, ...ownLinks(project)].filter(Boolean).map((x) => h("a", { class: "header-link", href: x.url, target: "_blank", rel: "noopener noreferrer",
        "aria-label": M.t("project.link.opens", { what: x.said || x.label }), title: x.url },
      mark(x.d), h("span", { class: "header-link-text" }, x.label))),
      why ? h("a", { class: "header-link", href: why, target: "_blank", rel: "noopener noreferrer",
        "aria-label": M.t("project.link.opens", { what: M.t("project.link.ktw_dashboard") }), title: why },
      mark(BOOK), h("span", { class: "header-link-text" }, M.t("project.link.why"))) : null,
    ];
  }

  function projectLinkRow(project) {
    const links = projectLinks(project).flat().filter(Boolean);
    return links.length ? h("div", { class: "project-links" }, links) : null;
  }

  function releasedMark(project) {
    if (!project || !project.released_at) return null;
    return h("span", { class: "state released", title: M.t("project.released.since", { day: releasedDay(project) }) }, M.t("project.released"));
  }

  // ---- sign-in ------------------------------------------------------------

  // Where a sign-in goes on (/login?next=…, docs/api.md §2.6.5, §16.11): a
  // path of the dashboard only, as the hub checks it (no "#", no "//", not a
  // hub path); anything else is no next.
  function safeNext(v) {
    return typeof v === "string" && v.length <= 512 && M.route.isRoute(v) ? v : null;
  }
  function routeNext() {
    return safeNext(M.route.current().query.get("next"));
  }
  function goNext(next) {
    const n = safeNext(next);
    // The address confirmation's link (§2.11.4): its token goes along in the fragment, which a
    // route change would drop; the address changes quietly and the view is drawn here.
    if (n && M.unconfirmed && M.unconfirmed.carry(n)) { render(); return; }
    // Replacing the login page's entry: Back does not lead to it again. The
    // root is no place of its own: a sign-in shown in place of a view stays there.
    if (n && n !== "/" && M.route.current().path !== n) M.route.go(n, { replace: true });
    else render();
  }
  // The sign-in calls of js/device-sign-in.js send it too.
  M.signInNext = routeNext;
  M.safeNext = safeNext;

  // The session ended while the page was signed in (a 401 on a call that
  // needs it, js/api.js): everything in the background stops, and the
  // sign-in page comes with a note; nothing more is asked until a sign-in.
  // A view left open when the hub requires the factor: drawn again, it becomes the setup. While
  // the setup is on the page a late refusal leaves it alone, so a secret being typed stays;
  // any other drawing ends that, so a later refusal in this tab draws it again.
  let enrolling = false;
  M.onEnrolmentRequired = () => { if (!enrolling) { enrolling = true; render(); } };
  // Signing in again returns to the same route.
  let sessionEnded = false;
  // note: what the sign-in page says instead of "your session ended" (an unconfirmed account
  // deleted at once, §2.11.4).
  M.onSessionEnded = (path, epoch, note) => {
    if (sessionEnded || (epoch !== undefined && epoch !== (M.sessionEpoch || 0))) return;
    sessionEnded = true;
    kept = null;
    M.api.endSession();
    renderSeq++;
    M.notify.halt();
    M.presence.stop();
    stopTimers();
    dragTab.reset();
    if (M.clearChatDrafts) M.clearChatDrafts();
    // As a sign-out does: the next human in this tab starts with their own settings.
    M.notify.stopBrowser();
    M.notify.state.settings = null;
    renderLogin(document.getElementById("main"), note || M.t("login.session_ended"));
  };

  let keptEmail = "";
  function renderLogin(main, note) {
    document.title = M.t("login.page_title");
    // Signed out at the address confirmation's link (req-jtr733a4gr5p, (2)): the login page leads
    // back to it, its token kept (js/unconfirmed.js), and says why it is here.
    if (M.unconfirmed && M.unconfirmed.atLogin(routeNext()) && !note) note = M.t("unconfirmed.login_note");
    // The app's bar stands where the frame cannot be read (§16.7.4); js/site-chrome.js hides it meanwhile.
    append(clear(document.getElementById("header")), h("div", { class: "bar" },
      brandTitle(false, "div"),
      M.api.source === "fixtures" ? h("span", { class: "source" }, M.t("login.fixtures")) : null,
      themeMenu()));
    // The verified address signs in (§2.1); `username` is what password managers fill.
    const email = h("input", { id: "login-email", name: "email", type: "email", autocomplete: "username", required: true });
    email.value = keptEmail;
    keptEmail = "";
    // The page's language (§6.2), as on /register: the form is drawn again in it, the address kept, the password not.
    const site = M.interfacePicker ? M.interfacePicker("login-interface", M.i18n.language, false) : null;
    if (site) site.addEventListener("change", async () => {
      keptEmail = email.value;
      await M.i18n.choose(site.value);
      renderLogin(main, note);
      // The page is drawn here, not through `render`: the banner of a window follows the language too.
      M.maintenance.drawBanner();
    });
    const password = h("input", { id: "login-password", name: "password", type: "password", autocomplete: "current-password", required: true });
    const status = statusLine();
    const pitch = M.authPages.pitch("sign_in", M.t("login.title"));
    // A code from another device or a link by mail, as the hub offers them
    // (js/device-sign-in.js), on this page's own timers.
    // "Forgot password?" under the password field where the hub offers it (§2.6.7, §2.10).
    const forgot = M.passwordReset ? M.passwordReset.forgot(() => email.value.trim()) : null;
    if (forgot) forgot.hidden = true;
    const options = M.deviceSignIn ? M.deviceSignIn.loginOptions((ms, fn) => { timers.push(window.setInterval(fn, ms)); }, () => render(),
      (methods) => { if (forgot && methods.password_reset) forgot.hidden = false; }) : null;
    const form = h("form", {
      class: "login",
      onsubmit: async (e) => {
        e.preventDefault();
        status.busy(M.t("login.busy"));
        try {
          const next = routeNext();
          const answer = await M.api.post("/auth/login", Object.assign({ email: email.value.trim(), password: password.value }, next ? { next } : {}));
          password.value = "";
          // The address confirmation's link keeps its token in the page for this sign-in: none
          // stored for a provider's stays behind (js/unconfirmed.js).
          if (M.unconfirmed) M.unconfirmed.unstore();
          // A sign-in that must set the factor up first answers no next (§2.8.5): from the link's
          // login page, on to the link, whose page confirms before the setup.
          if (answer && answer.second_factor === "enrolment_required" && M.unconfirmed && M.unconfirmed.carryToEnrolment(next)) { render(); return; }
          goNext(answer && answer.next);
        } catch (err) {
          password.value = "";
          const reason = err && err.details && err.details.reason;
          if (reason === "password_paused") {
            // §2.1, §2.6.7: when the password goes through again, from `retry_after`.
            const minutes = M.secondFactor.minutes(err.details.retry_after);
            status.fail("", { message: M.t("login.paused", { minutes }) });
          } else {
            status.fail(M.t("login.failed"), err);
            // §2.6.7: the link by mail offered with the address filled in.
            const mail = reason === "email_link" && options ? options.querySelector(".sign-in-mail") : null;
            if (mail && mail.openWith) mail.openWith(email.value.trim());
          }
        }
      },
    },
    h("label", { for: "login-email" }, M.t("login.email")), email,
    h("label", { for: "login-password" }, M.t("login.password")), password, forgot,
    site ? h("label", { for: "login-interface" }, M.t("language.interface.label")) : null, site,
    h("button", { type: "submit", class: "btn btn-primary" }, M.t("login.title")),
    status.el);
    // A dashboard address of a project with a public page (§16.11): that page is one link away.
    const publicLink = h("p", { class: "public-page-link", hidden: true });
    const parts = M.route.current().path.split("/").filter(Boolean);
    if (M.api.source !== "fixtures" && window.fetch && parts.length >= 2 && !OWN_WORDS.includes(parts[0])) {
      const address = "/" + parts.slice(0, 2).join("/");
      window.fetch(address + "?as=public", { method: "HEAD", credentials: "omit", headers: { Accept: "text/html" } })
        .then((r) => {
          // A public page is the hub's own, with its own security policy; the shell has none like it.
          if (r.ok && r.headers.get("etag")) { append(publicLink, h("a", { href: address }, M.t("login.public_page"))); publicLink.hidden = false; }
        }).catch(() => {});
    }
    // The legal pages that are set (§16.7.1), until the frame's footer names them.
    const legal = M.legal ? M.legal.links() : null;
    append(clear(main), M.authPages.door(pitch.panel, [
      note ? h("p", { class: "flag session-ended", role: "status" }, note) : null, pitch.title, form, publicLink,
      options,
      legal]));
    M.siteChrome.enter("/login", () => { if (legal) legal.remove(); });
  }

  // The second step of a sign-in (js/second-factor.js, §2.8.2): the session reaches
  // nothing else, so the page is the step with the brand and the theme around it.
  function renderStep(main, session) {
    append(clear(document.getElementById("header")), h("div", { class: "bar" }, brandTitle(false), themeMenu()));
    // The hub answers next "/" without a stored one (§2.8.2): from a /sign-in/ address that is the
    // dashboard's start, not that address again (goNext stays put for "/").
    const done = (next) => {
      const n = safeNext(next);
      if ((!n || n === "/") && M.route.current().path.startsWith("/sign-in/")) M.route.go("/", { replace: true });
      else goNext(next);
    };
    M.secondFactor.page(main, session, done, logout);
  }
  function renderEnrolment(main) {
    append(clear(document.getElementById("header")), h("div", { class: "bar" }, brandTitle(false), themeMenu()));
    // Drawn again, not routed: the address stays what was asked for, often "/" already.
    enrolling = true;
    M.security.enrolPage(main, render, logout);
  }
  // The address confirmation's link in an enrolment session (js/unconfirmed.js): as the setup, a
  // late refusal leaves it alone; its button leads to the setup, at the dashboard's start.
  function renderEnrolmentConfirm(main) {
    append(clear(document.getElementById("header")), h("div", { class: "bar" }, brandTitle(false), themeMenu()));
    enrolling = true;
    document.title = M.t("unconfirmed.confirm.title") + " · Maity";
    M.unconfirmed.enrolmentView(main, () => M.route.go("/all", { replace: true }));
  }
  function renderStepElsewhere(main, signedIn) {
    append(clear(document.getElementById("header")), h("div", { class: "bar" }, brandTitle(false), themeMenu()));
    M.secondFactor.elsewhere(main, signedIn);
  }

  // The one page of a pending account (§2.7.5): it may sign out, nothing else; while its address is
  // unconfirmed also confirm it, send the mail again or to another address, and delete itself
  // (§2.11.4). token: the confirmation link's, when the page was opened from it.
  function renderPending(main, member, token) {
    document.title = M.t("pending.page_title");
    append(clear(document.getElementById("header")), h("div", { class: "bar" }, brandTitle(false), themeMenu()));
    const deleted = () => M.onSessionEnded(null, undefined, M.t("unconfirmed.deleted"));
    append(clear(main), h("section", { class: "pending-account" },
      h("h2", null, M.t("pending.title")),
      h("p", null, M.t("pending.text")),
      member && M.unconfirmed ? M.unconfirmed.pendingPart(member, token, deleted) : null,
      h("button", { type: "button", onclick: logout }, M.t("pending.sign_out"))));
  }

  // back: a dashboard path (checked as a sign-in's next is) to
  // show once signed out, e.g. the invitation that offered Not you? Sign
  // out (H on #461); anything else, and none, is the root.
  async function logout(back) {
    const after = safeNext(back);
    // The held long-poll goes before the session does (§18.2), and the presence calls with it.
    M.notify.halt();
    M.presence.stop();
    // Signing out on purpose is no session that ended under the page.
    sessionEnded = true;
    kept = null;
    try {
      // Build the request while the fallback CSRF token is still available.
      const ending = M.api.post("/auth/logout");
      M.api.endSession();
      await ending;
    } finally {
      if (M.clearChatDrafts) M.clearChatDrafts();
      if (M.unconfirmed) M.unconfirmed.forget();
      M.notify.stopBrowser();
      M.notify.state.settings = null;
      // The start page is the hub's to answer (§16.7): signed out, `/` may be the landing page, so
      // it is a page load. A dashboard path is a route change. At the same address (fixture mode,
      // where the start page is a route too), nothing changes there, so draw it.
      const left = !after || M.route.startPage(after) ? M.route.load(after || "/") : M.route.go(after, { replace: true });
      if (!left) render();
    }
  }

  // ---- project logo -------------------------------------------------------

  // Dark enough for white initials: each at least 5.2:1 against #fff (WCAG AA).
  const MONOGRAM_COLOURS = ["#1a66d9", "#7a3fc4", "#b02a6b", "#b3361d", "#8a5a00", "#2f7a1f",
    "#0f7a6b", "#1f6f99", "#5b4cc4", "#9a3412", "#4d6b1f", "#6b4f3a"];

  const initials = (name) => {
    const words = String(name || "?").trim().split(/[\s_-]+/).filter(Boolean);
    const letters = words.length > 1 ? [words[0], words[1]].map((w) => [...w][0]) : [...(words[0] || "?")].slice(0, 1);
    return letters.join("").toUpperCase();
  };

  const colourOf = (slug) => {
    let n = 0;
    for (const ch of String(slug)) n = (n * 31 + ch.codePointAt(0)) % 9973;
    return MONOGRAM_COLOURS[n % MONOGRAM_COLOURS.length];
  };

  // A project's logo (§11.2) as the hub serves it, else a monogram from its
  // initials in a colour from its slug. The mark stands next to the
  // project's name, which is its accessible name, so the mark itself is
  // left out of the accessibility tree (alt="", aria-hidden).
  function projectMark(slug, name, view, size) {
    const url = view && M.api.imageUrl(slug, "logo", view.logo);
    if (url) return h("img", { class: "project-mark " + (size || ""), src: url, alt: "", width: "20", height: "20" });
    const mark = h("span", { class: "project-mark monogram " + (size || ""), "aria-hidden": "true" }, initials(name));
    mark.style.background = colourOf(slug);
    return mark;
  }
  M.projectMark = projectMark;

  // A private project (public_page "off", §16.9) carries a lock after its name wherever the name
  // stands for the project (tsk-5t3qd0m9rj6r): not the picture alone, it says "Private" to a screen
  // reader and explains itself on hover. A public project, the default, carries nothing.
  function privateMark(p) {
    if (!p || p.public_page !== "off") return null;
    return h("span", { class: "private-mark", role: "img", "aria-label": M.t("new_project.private.label"),
      title: M.t("new_project.created.private") }, M.icons.lock(12));
  }
  M.privateMark = privateMark;

  // ---- header -------------------------------------------------------------

  // Always visible: every project of this human with what waits there, and
  // the cross-project view with the total.
  // What a freshly built row shows: its elements, their attributes and their words, taken before
  // anything is moved into it or marked on it. Two rows drawn alike are the same row to a reader.
  function drawnAs(el) {
    if (el.nodeType === 3) return JSON.stringify(el.textContent);
    if (el.nodeType !== 1) return "";
    const attrs = el.getAttributeNames().sort().map((name) => name + "=" + JSON.stringify(el.getAttribute(name)));
    return "<" + el.tagName + " " + attrs.join(" ") + ">" + Array.from(el.childNodes).map(drawnAs).join("") + "</>";
  }

  function switcher(ctx) {
    const N = M.notify.state;
    // What asks for the human, requests and unread chats (docs/api.md §18.2);
    // mentions are the bell's alone (tsk-e78jc2jgqhcb). Until the counts are
    // read, the open requests.
    const total = N.counts ? M.notify.badgeCount(N.counts) : ctx.projects.reduce((n, p) => n + (p.open_requests || 0), 0);
    const count = (n) => (n ? h("span", { class: "count", "aria-label": M.t("header.count.open", { count: n }) }, String(n)) : null);
    // The same words on every pill: what the number is made of.
    const counted = (c) => (c.total ? h("span", { class: "count", "aria-label": M.fmt.list([c.requests ? M.t("header.count.open", { count: c.requests }) : null,
      c.chat ? M.t("header.count.unread_chats", { count: c.chat }) : null].filter(Boolean)) },
    String(c.total)) : null);
    const pill = (p) => (N.counts ? counted(M.notify.projectCount(p)) : count(p.open_requests));
    const all = N.counts ? counted({ requests: N.counts.inbox, chat: N.counts.chat, total }) : count(total);
    const row = h("nav", { class: "switcher", "aria-label": M.t("header.projects") },
      h("a", { href: "/all", "aria-current": !ctx.visiting && ALL_PAGES.some((page) => page.scope === ctx.scope) ? "page" : null }, M.t("header.all_projects"), all),
      // The tabs this browser has open, in its order (js/tabs.js): dragged
      // into place, or moved with Alt+Shift+Arrow, or from the tabs menu.
      // A public project of which the human is no member is drawn dashed (outsiderTab).
      M.tabs.row(ctx).map((p) => (p.outsider ? outsiderTab(ctx, p, pill) : h("a", {
        href: projectLink(p.full_name, "inbox"),
        "aria-current": ctx.scope === "project" && p.full_name === ctx.slug ? "page" : null,
        "data-project": p.id,
        draggable: M.tabs.managed(ctx) ? "true" : null,
        title: M.tabs.managed(ctx) ? M.t("tabs.move_hint") : null,
        ondragstart: (e) => dragTab.start(e, p.id),
        ondragover: (e) => dragTab.over(e, p.id),
        ondragleave: (e) => dragTab.unmark(e.currentTarget),
        ondrop: (e) => dragTab.drop(ctx, e, p.id),
        ondragend: () => dragTab.end(),
        onkeydown: (e) => moveTabByKey(ctx, e, p),
      },
      projectMark(p.full_name, p.name, p, "small"),
      p.name,
      privateMark(p),
      h("span", { class: "dot state-dot-" + p.state, title: M.dom.word("project", p.state), "aria-label": M.dom.word("project", p.state) }),
      pill(p)))),
      // Explore, last, while it is open in this browser session (exploreTab).
      exploreTab(ctx));
    row.drawnAs = drawnAs(row);
    return row;
    // Runners belong to the person, not to a project (the maintainer's
    // wish, tsk-cb6myw32def0): they are in the gear menu, not this row. A new
    // project is in the "+" menu, so the tabs menu stands right after the tabs (tsk-hp9gq9rmrdq2).
  }

  // A public project the human is no member of (docs/api.md §2.3, §5.1 "Stars"): a dashed tab
  // that opens the project's member views, its Overview first, with what an outsider may not do
  // left out (the owner, 2026-11-19), current while one of them is shown. A starred one keeps
  // its place among the tabs (dragged and moved as they are) and carries a filled star whose
  // button takes the star off; this session's own tab carries an empty star that stars it, once
  // the project's view gave its id. The star is a button beside the link, not inside it: a
  // link holds no other control. Both sit in one dashed outline (`.outsider-tab`).
  // It draws what a member's tab draws (the maintainer, tsk-q8s9dfjmjsxy): logo, name, lock, state
  // dot and pill. The logo, the lock (a private project's only) and the state come from the
  // project's view once read (`/me` `starred` carries no state); the pill comes from the counts
  // (`pill`). The dot is left out while the state is not known.
  const outsiderViews = {}; // a dashed tab's project view, kept once read while this page lives
  function outsiderTab(ctx, p, pill) {
    const movable = !!p.starred;
    if (ctx.scope === "project" && ctx.slug === p.full_name && ctx.project) outsiderViews[p.full_name] = ctx.project;
    const view = outsiderViews[p.full_name] || null;
    const state = view && view.state;
    const link = h("a", {
      href: projectLink(p.full_name, "overview"),
      class: "outsider" + (p.starred ? " starred" : ""),
      "aria-current": ctx.scope === "project" && M.trust.outsider(ctx) && ctx.slug === p.full_name ? "page" : null,
      // Only a starred tab has a place among the tabs the row moves (this session's own stay last).
      "data-project": p.starred ? p.id : null,
      "data-outsider": p.full_name,
      draggable: movable ? "true" : null,
      title: p.starred ? M.t("tabs.outsider_starred", { name: p.full_name }) : M.t("tabs.outsider", { name: p.full_name }),
      ondragstart: movable ? (e) => dragTab.start(e, p.id) : null,
      ondragover: movable ? (e) => dragTab.over(e, p.id) : null,
      ondragleave: movable ? (e) => dragTab.unmark(e.currentTarget) : null,
      ondrop: movable ? (e) => dragTab.drop(ctx, e, p.id) : null,
      ondragend: movable ? () => dragTab.end() : null,
      onkeydown: movable ? (e) => moveTabByKey(ctx, e, p) : null,
    },
    projectMark(p.full_name, p.full_name.split("/").pop(), view, "small"),
    p.name,
    privateMark(view),
    state ? h("span", { class: "dot state-dot-" + state, title: M.dom.word("project", state), "aria-label": M.dom.word("project", state) }) : null,
    pill ? pill(p) : null,
    h("span", { class: "visually-hidden" }, ", " + outsiderSaid(p)));
    // This session's tab of a project whose id no view of it has given yet: nothing to star.
    if (!p.starred && !p.id) return link;
    const said = p.starred ? M.t("tabs.unstar", { name: p.name }) : M.t("tabs.star", { name: p.name });
    const star = h("button", {
      type: "button",
      class: "tab-star" + (p.starred ? "" : " unstarred"),
      "aria-pressed": p.starred ? "true" : "false",
      "aria-label": said,
      title: said,
      // Disabled while a star change is on its way (js/tabs.js `busy`), so a second click sends
      // nothing; the row is drawn again on the answer, or the button enabled again on a refusal.
      disabled: M.tabs.busy() ? true : null,
      onclick: () => {
        // Another tab's star change on its way: this click does nothing and says nothing.
        if (M.tabs.busy()) return;
        star.disabled = true;
        const again = () => { star.disabled = false; };
        if (p.starred) unstarTab(ctx, p, again); else starTab(ctx, p, again);
      },
    }, M.icons.star(14));
    return h("span", { class: "outsider-tab" }, link, star);
  }

  // Explore as a tab of its own (docs/api.md §16.9, "Explore, signed in"; the lead's decision of
  // 2026-11-25 on the maintainer's design): last in the row while it is open in this browser
  // session (js/tabs.js exploreOpen), current at /explore, never moved, with no project's views
  // under it, and closed with its own ×, which sends nothing. The × stands inside the tab's pill, at
  // its right edge (`.explore-tab-box` draws the pill around both, as `.outsider-tab` does around a
  // star; the maintainer, tsk-epkwyqrryhx7): still a button beside the link, since a link holds no
  // other control.
  function exploreTab(ctx) {
    if (!M.tabs.exploreOpen(ctx)) return null;
    const link = h("a", { href: "/explore", class: "explore-tab", "aria-current": ctx.scope === "explore" ? "page" : null },
      M.icons.compass(14), M.t("tabs.explore"));
    const close = h("button", {
      type: "button",
      class: "tab-close",
      "aria-label": M.t("tabs.explore_close"),
      title: M.t("tabs.explore_close"),
      onclick: () => closeExplore(ctx),
    }, M.icons.close(12));
    return h("span", { class: "explore-tab-box" }, link, close);
  }
  // The ×: the tab goes for this session; from its own page the reader lands on All projects.
  function closeExplore(ctx) {
    M.tabs.setExplore(ctx, false);
    if (ctx.scope === "explore") { M.route.go("/all"); return; }
    renderSwitcher(ctx);
    // The focus goes to the tabs menu, where Explore is opened again.
    document.getElementById("header").querySelector(".tabs-menu-box")?.querySelector("button")?.focus();
    tabsSaid(M.t("tabs.closed", { name: M.t("tabs.explore") }));
  }
  // The Explore tab's page: the projects `/explore` lists, from GET /public/explore, the same answer
  // for everyone (§16.9). A member's project links to its inbox, its own tab; any other to its
  // Overview, which opens as the outsider's dashed tab, where its star is (§2.3, §5.1): the list has
  // none. Whether the reader is a member or starred it is /me's, by the full name.
  async function exploreView(ctx, root) {
    append(root, h("h2", null, M.t("explore.heading")), h("p", { class: "muted" }, M.t("explore.intro")));
    let list;
    try {
      list = (await M.api.get("/public/explore")).projects || [];
    } catch (err) {
      // `not_found` while the instance serves no public pages.
      if (err && err.code === "not_found") { append(root, h("p", { class: "explore-none" }, M.t("explore.off"))); return; }
      throw err;
    }
    if (!list.length) { append(root, h("p", { class: "explore-none" }, M.t("explore.none"))); return; }
    const starred = new Set((Array.isArray(ctx.me.starred) ? ctx.me.starred : []).map((s) => s.full_name));
    append(root, h("ul", { class: "explore-list" }, list.map((p) => {
      const member = ctx.projects.find((x) => x.full_name === p.full_name) || null;
      const mark = member ? M.t("explore.member") : starred.has(p.full_name) ? M.t("explore.starred") : null;
      return h("li", null, h("a", { class: "explore-card", href: projectLink(p.full_name, member ? "inbox" : "overview"), "data-full-name": p.full_name },
        projectMark(p.full_name, p.name, member, "small"),
        h("span", { class: "explore-name" }, h("strong", null, p.name), h("small", null, p.full_name)),
        mark ? h("span", { class: "explore-mark" }, mark) : null));
    })));
  }

  // What a dashed tab is, after its name: on the tab for a screen reader, in the tabs menu for all.
  const outsiderSaid = (p) => (p.starred ? M.t("tabs.outsider_starred_said") : M.t("tabs.outsider_said"));
  // Why `PATCH /me` refused a `starred` list (§5.1), in the reader's words.
  const STAR_REFUSED = {
    not_public: () => M.t("tabs.star_refused.not_public"),
    member: () => M.t("tabs.star_refused.member"),
    duplicate: () => M.t("tabs.star_refused.duplicate"),
    too_many: () => M.t("tabs.star_refused.too_many"),
  };

  // The star's button: the tab stays, unstarred, for this session; a refusal leaves the star
  // and says why. Refused as `member`, the human is one now: /me again makes it a member's tab.
  function unstarTab(ctx, p, again) {
    M.tabs.unstar(ctx, p).then(() => {
      renderSwitcher(ctx);
      tabsChanged(ctx);
      const nav = document.getElementById("header").querySelector("nav.switcher");
      const link = nav && Array.from(nav.querySelectorAll("a")).find((a) => a.getAttribute("data-outsider") === p.full_name);
      if (link) link.focus();
      tabsSaid(M.t("tabs.unstarred", { name: p.name }));
    }, (err) => {
      const refused = starRefused(err);
      if (again) again();
      tabsSaid(M.t("tabs.unstar_failed", { name: p.name, reason: refused.reason }));
      if (refused.why === "member" && ctx.refreshCounts) ctx.refreshCounts().catch(() => {});
    });
  }
  // A refused `starred` list (§5.1): its field's reason, and the reason in words.
  function starRefused(err) {
    const fields = M.dom.invalidFields(err);
    const why = fields && fields.starred;
    const hidden = err && err.details && Number(err.details.hidden) > 0 ? Number(err.details.hidden) : 0;
    const reason = why === "too_many" && hidden ? M.t("tabs.star_refused.too_many_hidden", { hidden })
      : Object.prototype.hasOwnProperty.call(STAR_REFUSED, why || "") ? STAR_REFUSED[why]()
      : (err && err.message) || "";
    return { why, reason };
  }
  // The empty star on this session's own tab: `starred` again whole with the project's id last
  // (§5.1); the tab is then a starred one among the tabs. A refusal leaves the tab unstarred and
  // says why; refused as `member`, /me is read again, as for the unstar.
  function starTab(ctx, p, again) {
    M.tabs.star(ctx, p).then(() => {
      renderSwitcher(ctx);
      tabsChanged(ctx);
      const nav = document.getElementById("header").querySelector("nav.switcher");
      const link = nav && Array.from(nav.querySelectorAll("a")).find((a) => a.getAttribute("data-outsider") === p.full_name);
      if (link) link.focus();
      tabsSaid(M.t("tabs.starred_now", { name: p.name }));
    }, (err) => {
      const refused = starRefused(err);
      if (again) again();
      tabsSaid(M.t("tabs.star_failed", { name: p.name, reason: refused.reason }));
      if (refused.why === "member" && ctx.refreshCounts) ctx.refreshCounts().catch(() => {});
    });
  }

  // Dragging a tab onto another puts it there: before the tab dropped on,
  // or after it when dropped on its second half. The id travels in the drag
  // itself and here, for a drag that carries no data (the smoke test's).
  // While it is dragged, a line at the tab under it shows that place, by the
  // same half (the maintainer, tsk-hp9gq9rmrdq2).
  const dragTab = {
    id: null,
    marked: null,
    start(e, id) {
      dragTab.id = id;
      dragTab.redraw = null;
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = "move";
        try { e.dataTransfer.setData("text/plain", id); } catch (err) { /* the id is kept here too */ }
      }
    },
    // Past the middle of the tab under the pointer: on its second half.
    pastMiddle(e) {
      const box = e.currentTarget && e.currentTarget.getBoundingClientRect ? e.currentTarget.getBoundingClientRect() : null;
      return !!(box && box.width && typeof e.clientX === "number" && e.clientX > box.left + box.width / 2);
    },
    // The line on one tab, before or after it, and on no other; none on the dragged tab itself.
    mark(el, side) {
      if (dragTab.marked !== el) dragTab.unmark(dragTab.marked);
      if (!el || !el.classList) return;
      el.classList.toggle("drop-before", side === "before");
      el.classList.toggle("drop-after", side === "after");
      dragTab.marked = side ? el : null;
    },
    unmark(el) {
      if (!el || !el.classList) return;
      el.classList.toggle("drop-before", false);
      el.classList.toggle("drop-after", false);
      if (dragTab.marked === el) dragTab.marked = null;
    },
    over(e, targetId) {
      if (!dragTab.id) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
      dragTab.mark(e.currentTarget, targetId === dragTab.id ? null : dragTab.pastMiddle(e) ? "after" : "before");
    },
    drop(ctx, e, targetId) {
      const id = dragTab.id;
      dragTab.id = null;
      dragTab.unmark(dragTab.marked);
      if (!id || id === targetId) return;
      e.preventDefault();
      const after = dragTab.pastMiddle(e);
      const order = M.tabs.placed(ctx).map((p) => p.id);
      const before = after ? order[order.indexOf(targetId) + 1] || null : targetId;
      if (M.tabs.moveBefore(ctx, id, before)) tabsMoved(ctx, id);
    },
    // A redraw of the row that came while a tab was dragged (renderSwitcher) runs once the drag ends.
    redraw: null,
    end() {
      dragTab.id = null;
      dragTab.unmark(dragTab.marked);
      const redraw = dragTab.redraw;
      dragTab.redraw = null;
      if (redraw) redraw();
    },
    // The header is drawn anew (another page, a session ended): a drag of the old row is over,
    // and a redraw it held is the old page's, so neither carries over (A2598).
    reset() {
      dragTab.id = null;
      dragTab.unmark(dragTab.marked);
      dragTab.redraw = null;
    },
  };

  // The keyboard's way, and the one without a drag (WCAG 2.5.7): Alt+Shift
  // with the left or right arrow moves the focused tab one place.
  function moveTabByKey(ctx, e, p) {
    if (!M.tabs.managed(ctx) || !e.altKey || !e.shiftKey || (e.key !== "ArrowLeft" && e.key !== "ArrowRight")) return;
    e.preventDefault();
    const rtl = document.documentElement && document.documentElement.getAttribute("dir") === "rtl";
    const step = (e.key === "ArrowRight") !== rtl ? 1 : -1;
    if (M.tabs.move(ctx, p.id, step)) tabsMoved(ctx, p.id);
  }

  // After a move: the row again, the focus on the moved tab, and its new
  // place said for a screen reader.
  function tabsMoved(ctx, id) {
    renderSwitcher(ctx);
    tabsChanged(ctx);
    const order = M.tabs.placed(ctx);
    const at = order.findIndex((p) => p.id === id);
    const nav = document.getElementById("header").querySelector("nav.switcher");
    const link = nav && Array.from(nav.querySelectorAll("a")).find((a) => a.getAttribute("data-project") === id);
    if (link) link.focus();
    tabsSaid(M.t("tabs.moved", { name: order[at].name, place: at + 1, total: order.length }));
  }
  // The view drawn from the open tabs (the inbox's filter and grouping) follows them.
  function tabsChanged(ctx) {
    if (ctx.tabsChanged) ctx.tabsChanged();
  }
  function tabsSaid(text) {
    const live = document.getElementById("header").querySelector(".tabs-said");
    if (live) live.textContent = text;
  }

  // Beside the row: which projects are tabs, moving the current one, and
  // the row as the account's start set (docs/api.md §5.1 "Start tabs").
  // For every signed-in human, one without projects too: New project and Explore are in it
  // (the lead's decision of 2026-11-25).
  function tabsMenu(ctx) {
    if (!M.tabs.managed(ctx)) return null;
    const menu = M.menuButton({
      label: M.t("tabs.menu"),
      class: "tabs-menu",
      face: h("span", { "aria-hidden": "true" }, "⋯"),
      items: () => {
        const open = M.tabs.open(ctx);
        const closed = ctx.projects.filter((p) => !open.includes(p)).sort((a, b) => a.name.localeCompare(b.name));
        // The places a move counts: the member and starred tabs (this session's own stay last).
        // The current tab is one of them, a starred outsider's included, so Move left/right reach
        // every tab a drag or Alt+Shift+Arrow moves (cd4fe2ba: nothing is drag-only).
        const placedTabs = M.tabs.placed(ctx);
        const current = ctx.scope === "project" ? placedTabs.find((p) => p.full_name === ctx.slug) || null : null;
        const placed = placedTabs.map((p) => p.id);
        const at = current ? placed.indexOf(current.id) : -1;
        // The dashed tabs after the projects, marked as such: the open ones in the row's order,
        // then the starred ones closed here. Closing one hides it in this browser and sends
        // nothing: a starred one keeps its star and can be opened again here, this session's
        // own is gone until its page is opened again.
        const outsiders = M.tabs.row(ctx).filter((p) => p.outsider).concat(M.tabs.starredClosed(ctx)
          .sort((a, b) => a.name.localeCompare(b.name)));
        const shown = M.tabs.row(ctx);
        const projects = open.concat(closed).length + outsiders.length > 0;
        return [
          // The actions first, then the projects (the lead's decision of 2026-11-25): a new project
          // beside the projects, where one looks for it (the owner, 2026-11-10, tsk-c4dz5x6rb2h8; the
          // "+" menu keeps its entry); Explore, which opens its tab or goes to it, an action and no
          // switch; and the row as the start set.
          { label: M.t("view.new_project"), href: "/new", current: ctx.scope === "new" },
          { label: M.t("tabs.explore"), href: "/explore", current: ctx.scope === "explore" },
          ctx.projects.length ? { label: M.t("tabs.keep_at_start"), onSelect: () => {
            M.tabs.keepAsStart(ctx).then(() => tabsSaid(M.t("tabs.kept")), (err) => tabsSaid(M.t("tabs.keep_failed", { reason: err.message })));
          } } : null,
          projects ? { separator: true } : null,
          ...open.concat(closed).map((p) => ({
            label: [p.name, privateMark(p)],
            checkbox: true,
            checked: open.includes(p),
            onSelect: () => {
              M.tabs.setOpen(ctx, p.id, !open.includes(p));
              renderSwitcher(ctx);
              tabsChanged(ctx);
              tabsSaid(open.includes(p) ? M.t("tabs.closed", { name: p.name }) : M.t("tabs.opened", { name: p.name }));
            },
          })),
          ...outsiders.map((p) => {
            const on = shown.some((x) => x.full_name === p.full_name);
            return {
              label: [p.name, h("span", { class: "outsider-mark" }, outsiderSaid(p))],
              checkbox: true,
              checked: on,
              onSelect: () => {
                if (p.starred) M.tabs.setOpen(ctx, p.id, !on);
                else M.tabs.closeOutsider(ctx, p.full_name);
                renderSwitcher(ctx);
                tabsSaid(on ? M.t("tabs.closed", { name: p.name }) : M.t("tabs.opened", { name: p.name }));
              },
            };
          }),
          current && at >= 0 ? { separator: true } : null,
          current && at > 0 ? { label: M.t("tabs.move_left"), onSelect: () => { if (M.tabs.move(ctx, current.id, -1)) tabsMoved(ctx, current.id); } } : null,
          current && at >= 0 && at < placed.length - 1
            ? { label: M.t("tabs.move_right"), onSelect: () => { if (M.tabs.move(ctx, current.id, 1)) tabsMoved(ctx, current.id); } } : null,
        ].filter(Boolean);
      },
    });
    return h("span", { class: "tabs-menu-box" }, menu.el,
      h("span", { class: "visually-hidden tabs-said", role: "status", "aria-live": "polite" }));
  }

  // A row that scrolls shows it: a fade on the side with more entries. Set
  // on render, on the row's scroll, on a change of the row's own size and on
  // a resize or rotation. before and
  // after are the row's start and end: scrollLeft runs from 0 to the end,
  // negative in a right-to-left row, so its distance from the start is its
  // size; cue-rtl turns the fade's gradients to the physical sides (app.css).
  function rightToLeft(el) {
    return typeof window.getComputedStyle === "function" && window.getComputedStyle(el).direction === "rtl";
  }
  function updateCue(nav) {
    const more = nav.scrollWidth - nav.clientWidth;
    const at = Math.abs(nav.scrollLeft);
    nav.classList.toggle("more-before", more > 1 && at > 1);
    nav.classList.toggle("more-after", more > 1 && at < more - 1);
    nav.classList.toggle("cue-rtl", more > 1 && rightToLeft(nav));
  }
  // The row's own size changes too, with no scroll and no window resize: the state block beside
  // the tabs grows, a count comes or goes, a narrower box at scrollLeft 0 (review, PR #2115). One
  // ResizeObserver for every row that has the cue; a row a render replaced is let go as soon as the
  // observer reports it out of the page, and at the latest on the next call, so the observer holds
  // no more than the rows of the screen. Without one (an old browser)
  // the window's resize listener below stays the only one.
  let cueSized = null;
  const cueRows = new Set();
  // The tabs' and the views' rows are fitted in the next frame, not inside the observer's own round:
  // fitViews moves the block, which changes the rows' height, and a size changed there makes the browser report a
  // ResizeObserver loop (review A3134; js/chat.js does the same). Each row once per frame.
  const fitLater = new Set();
  let fitQueued = false;
  function fitSoon(row) {
    fitLater.add(row);
    if (fitQueued) return;
    fitQueued = true;
    const later = window.requestAnimationFrame ? (f) => window.requestAnimationFrame(f) : (f) => window.setTimeout(f, 0);
    later(() => {
      fitQueued = false;
      const rows = Array.from(fitLater);
      fitLater.clear();
      rows.forEach((row) => { if (row.isConnected !== false) fitViews(row); });
    });
  }
  function watchSize(nav) {
    if (typeof window.ResizeObserver !== "function") return;
    if (!cueSized) {
      cueSized = new window.ResizeObserver((entries) => {
        entries.forEach((entry) => {
          // A row that left the page (a sign-in, an error page, a header drawn without it) is let go
          // as soon as the observer reports it, not only at the next header with a fade (review of #2115).
          if (entry.target.isConnected === false) { cueSized.unobserve(entry.target); cueRows.delete(entry.target); return; }
          // The rows of the tabs and of the views are watched by the same observer (fitViews), a frame
          // later; the fade only sets a mask, which sizes nothing, so it follows at once.
          if (entry.target.classList.contains("views-row") || entry.target.classList.contains("switcher-row")) fitSoon(entry.target);
          else updateCue(entry.target);
        });
      });
    }
    cueRows.forEach((row) => {
      if (row.isConnected === false) { cueSized.unobserve(row); cueRows.delete(row); }
    });
    if (cueRows.has(nav)) return;
    cueRows.add(nav);
    cueSized.observe(nav);
  }
  function scrollCue(nav) {
    nav.addEventListener("scroll", () => updateCue(nav), { passive: true });
    watchSize(nav);
    updateCue(nav);
  }

  // A project's block of links and state stands in the tabs' line, at its right, whole
  // (tsk-epkwyqrryhx7): the tabs scroll in what it leaves them. While the block leaves room for at
  // least the current tab, with the fade's width on either side so that tab is drawn clear of it, it
  // stays there; once it would not (a phone), the row gets the class "stacked" and the block a line of
  // its own between the tabs and the views, as on a phone before (tsk-vasrspg5j681). No line wraps:
  // each scrolls. The block moves in the page to where it is seen, after the tabs menu either way, so
  // Tab reaches the rows in the order they are seen (WCAG 2.4.3, as 7c3e9a41 kept it). The decision
  // compares natural widths (the current tab's box, the tabs menu's, the block's from its first item's
  // start to its last one's end) with the row's own width: none changes with the class, the scroll or
  // a squeezed part, so the row cannot swing between the two forms. The views' row has no block: its
  // fit only keeps its current view or its focus in sight.
  // nav.switcher's end padding, .switcher-row's column gap and .project-state's separator (padding
  // and border), app.css; the tabs menu's negative margin cancels the gap before it.
  const LINKS_GAP = 6 + 12 + 13;
  function boxWidth(el) {
    if (!el) return 0;
    const box = el.getBoundingClientRect();
    return box.right - box.left;
  }
  // A tab drawn with a control of its own (a star, the Explore ×) is its box: the pill around both.
  function tabBox(tab) {
    const box = tab && tab.parentNode;
    return box && box.classList && (box.classList.contains("outsider-tab") || box.classList.contains("explore-tab-box")) ? box : tab;
  }
  function linksNeed(row, nav, block) {
    const current = tabBox(nav.querySelector('[aria-current="page"]')) || nav.firstElementChild || null;
    return boxWidth(current) + 2 * CUE_WIDTH + boxWidth(row.querySelector(".tabs-menu-box")) + LINKS_GAP + naturalSpan(block);
  }
  function naturalSpan(el) {
    let start = Infinity;
    let end = -Infinity;
    const walk = (parent) => parent.childNodes.forEach((c) => {
      if (c.nodeType !== 1) return;
      const box = c.getBoundingClientRect();
      // .project-links draws no box (display: contents): its links are the block's items.
      if (!box.width && !box.height) { walk(c); return; }
      start = Math.min(start, box.left);
      end = Math.max(end, box.right);
    });
    walk(el);
    return end > start ? end - start : 0;
  }
  function fitViews(row) {
    // The row's own line: nav.switcher in .switcher-row, nav.views in .views-row.
    const nav = row.querySelector("nav");
    const head = row.parentNode;
    // Not laid out (not in the page yet, or a shim without layout): left as drawn, one line that scrolls.
    if (!nav || !head || !row.clientWidth) return;
    const block = row.classList.contains("switcher-row") ? head.querySelector(".project-state") : null;
    const stack = !!block && linksNeed(row, nav, block) > row.clientWidth;
    if (stack === row.classList.contains("stacked")) {
      // The same form, a narrower line (1280 px to a phone, both stacked): a focused tab, view or link
      // that now stands outside its line is brought back into it (review 258641). Without a focus in
      // the line, a line still where showCurrent left it shows its current tab again: the counts
      // drawn after the head (renderTabCounts, renderSwitcher) widen the tabs and push the current one
      // out of a phone's line (web-e2e on #2372, tsk-v3rn9ekkn1jm). Nothing else moves: a line the
      // reader scrolled by hand, with no focus in it, stays where they left it (keepCurrent).
      const held = document.activeElement && document.activeElement.closest ? document.activeElement.closest("a, button") : null;
      if (held && nav.contains(held)) intoRow(nav, held);
      else keepCurrent(nav);
      if (block && held && block.contains(held)) intoRow(block, held);
      return;
    }
    row.classList.toggle("stacked", stack);
    // Only the block moves, never the tabs or the views: a node moved in the page loses the focus, and
    // a tab or a view is where a keyboard reader most often stands (the views moved before, and
    // Chromium dropped the focus of Settings, web-e2e on f531edd9). Stacked, the block goes right
    // before the views' row (after the state note and the absence line, as on a phone before); beside
    // the tabs, it is the tabs' row's last part, after the tabs menu.
    const focused = document.activeElement;
    if (stack) head.insertBefore(block, head.querySelector(".views-row"));
    else row.appendChild(block);
    // A link of the block that had the focus gets it back, the row unscrolled. Asked whatever the
    // document says now: a browser may report the moved node as focused until it fixes the focus up.
    if (focused && focused !== document.body && block.contains(focused)) focused.focus({ preventScroll: true });
    // The new form scrolls both lines afresh. A tab or link that has the focus is brought into sight
    // in its line, rather than the current tab: a keyboard reader who went past it keeps their place
    // (review A3133). Only the tabs without the focus bring the current tab into sight.
    const item = focused && focused.closest ? focused.closest("a, button") : null;
    if (item && nav.contains(item)) intoRow(nav, item);
    else showCurrent(nav);
    if (item && block.contains(item)) intoRow(block, item);
    updateCue(nav);
    updateCue(block);
  }

  // A tab row scrolls sideways on its own when it is wider than its room;
  // the current tab is scrolled into it, without moving the page, clear of
  // the fade (32px, app.css) so it is not drawn faded. Measured on the screen
  // (the row's box against the tab's) and moved by the difference, so a
  // right-to-left row, whose scrollLeft is negative, is served alike; the
  // browser keeps scrollLeft within the row.
  const CUE_WIDTH = 32;
  function intoRow(nav, el) {
    if (!el || !nav.clientWidth) return;
    const row = nav.getBoundingClientRect();
    const tab = el.getBoundingClientRect();
    if (tab.left < row.left + CUE_WIDTH) nav.scrollLeft += tab.left - (row.left + CUE_WIDTH);
    else if (tab.right > row.right - CUE_WIDTH) nav.scrollLeft += tab.right - (row.right - CUE_WIDTH);
  }
  // Where showCurrent left each row's scroll. A row still there was moved by nobody since: no wheel,
  // no touch, no Tab, no focus brought into sight. Such a row brings its current view into sight
  // again when its items widen (keepCurrent); one the reader moved stays where they left it.
  // A row whose scroll range shrank (counts cleared, the line widened) was pulled back to its end by
  // the browser, with no reader involved: that end counts as untouched too, and the reveal it leads
  // to records the row afresh, so the next pass compares with where the row really is (review A3152).
  const shownAt = new WeakMap();
  function showCurrent(nav) {
    if (!nav) return;
    // A tab with a control of its own comes into sight with it, the pill whole (tabBox).
    intoRow(nav, tabBox(nav.querySelector('[aria-current="page"]')));
    shownAt.set(nav, nav.scrollLeft);
  }
  function keepCurrent(nav) {
    const at = shownAt.get(nav);
    if (typeof at !== "number") return;
    const now = nav.scrollLeft;
    // scrollLeft runs from 0 to the end, negative in a right-to-left row; the browser keeps it there.
    const end = Math.max(0, (nav.scrollWidth || 0) - (nav.clientWidth || 0));
    const clamped = Math.abs(at) > end ? Math.sign(at) * end : at;
    if (!(Math.abs(now - at) <= 1 || Math.abs(now - clamped) <= 1)) return;
    if (document.activeElement && nav.contains(document.activeElement)) return;
    showCurrent(nav);
  }
  // A tab reached with Tab stands in sight too, not under the fade (tsk-dradpje67ak1). Only a
  // focus the browser would ring (:focus-visible, a keyboard's): a mouse press focuses the tab
  // between its down and its up, and a row scrolled then put the up on another tab or none, so
  // the click was lost (review, PR #2115). A browser without :focus-visible scrolls on every focus.
  function showFocused(nav) {
    nav.addEventListener("focusin", (e) => {
      if (e.target === nav) return;
      let keyboard = true;
      try { keyboard = e.target.matches(":focus-visible"); } catch (err) { keyboard = true; }
      if (keyboard) intoRow(nav, e.target.closest("a, button"));
    });
  }
  // A mouse wheel turns the project's tabs (the nav.views in .views-row, a project's own): its up
  // and down move the row while the row has more that way, and the page as before once the row is
  // at its end or fits (tsk-dradpje67ak1). Only there: the other rows, All projects' pages among
  // them, keep the wheel for the page (review, PR #2115).
  // A trackpad's or a touch's sideways move is the browser's own; Ctrl (a zoom), Shift (the
  // browser's own sideways wheel), Alt and Meta are left alone.
  function wheelSideways(nav) {
    nav.addEventListener("wheel", (e) => {
      if (e.ctrlKey || e.shiftKey || e.altKey || e.metaKey || Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;
      const more = nav.scrollWidth - nav.clientWidth;
      if (more <= 1) return;
      const rtl = rightToLeft(nav);
      const step = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? nav.clientWidth : 1);
      // scrollLeft runs from 0 to the end, negative in a right-to-left row.
      const at = Math.abs(nav.scrollLeft);
      if ((step > 0 && at >= more - 1) || (step < 0 && at <= 1)) return;
      e.preventDefault();
      nav.scrollLeft += rtl ? -step : step;
    }, { passive: false });
  }


  // The inbox tab says the project's open requests, the chat tab its unread
  // chats (docs/api.md §18.2), once the counts are read.
  function tabCount(ctx, route) {
    if (!M.notify.state.counts || (route !== "inbox" && route !== "chat")) return null;
    const c = M.notify.projectCount(ctx.projects.find((p) => p.full_name === ctx.slug) || { full_name: ctx.slug });
    const n = route === "inbox" ? c.requests : c.chat;
    return n ? h("span", { class: "count", "aria-label": route === "inbox" ? M.t("header.count.open", { count: n }) : M.t("header.count.unread", { count: n }) }, String(n)) : null;
  }

  // All projects has two pages (the maintainer, tsk-gw59z3w3fenf): the
  // requests across projects and every chat across them, each with what
  // the hub counts for it (§18.2).
  const ALL_PAGES = [
    { scope: "all", href: "/all", label: () => M.t("all.page.inbox"),
      count: (c) => c.inbox || 0, said: (count) => M.t("all.page.inbox.count", { count }) },
    { scope: "chats", href: "/chats", label: () => M.t("all.page.chats"),
      count: (c) => c.chat || 0, said: (count) => M.t("all.page.chats.count", { count }) },
    // One's own agent profiles (/agents): a human's page, and nothing counted on it.
    { scope: "agents", href: "/agents", label: () => M.t("all.page.agents"), when: (ctx) => ctx.me.kind === "human", count: () => 0 },
    { scope: "all-jour-fixe", href: "/all/jour-fixe", label: () => M.t("all.page.jour_fixe"), count: () => 0 },
    { scope: "all-why", href: "/all/why", label: () => M.t("all.page.why"), count: () => 0 },
    // One's runners (/runners, the app's own route, so any host works): after Why, nothing
    // counted on it (the maintainer, tsk-fznk0me1vydz); a human's, as /agents (the hub's runner
    // routes take a human caller).
    { scope: "runners", href: "/runners", label: () => M.t("all.page.runners"), when: (ctx) => ctx.me.kind === "human", count: () => 0 },
  ];
  function allCount(page) {
    const n = M.notify.state.counts ? page.count(M.notify.state.counts) : 0;
    return n ? h("span", { class: "count", "aria-label": page.said(n) }, String(n)) : null;
  }

  function renderTabCounts(ctx) {
    const nav = document.getElementById("header").querySelector("nav.views");
    if (!nav) return;
    if (ctx.scope !== "project") {
      nav.querySelectorAll("a").forEach((a) => {
        const page = ALL_PAGES.find((x) => a.getAttribute("href") === M.route.href(x.href));
        if (!page) return;
        const old = a.querySelector(".count");
        if (old) old.remove();
        const fresh = allCount(page);
        if (fresh) a.appendChild(fresh);
      });
      // A count that came or went changed the row's width: a focused page is brought back into sight,
      // else the current page in a row nobody moved (keepCurrent), as fitViews does; the fade follows.
      const held = document.activeElement && document.activeElement.closest ? document.activeElement.closest("a, button") : null;
      if (held && nav.contains(held)) intoRow(nav, held);
      else keepCurrent(nav);
      updateCue(nav);
      return;
    }
    nav.querySelectorAll("a").forEach((a) => {
      // dom.h writes a route through M.route.href (a fragment in the fixture), so compare with that.
      const route = NAV.find((n) => a.getAttribute("href") === M.route.href(projectLink(ctx.slug, n.route)));
      if (!route) return;
      const old = a.querySelector(".count");
      if (old) old.remove();
      const fresh = tabCount(ctx, route.route);
      if (fresh) a.appendChild(fresh);
    });
    // The fade follows the row's new width; a scroll the reader made stays where they left it, a row
    // nobody moved shows its current view again (fitViews, keepCurrent).
    if (nav.parentNode && nav.parentNode.classList.contains("views-row")) fitViews(nav.parentNode);
    updateCue(nav);
  }

  // The bell follows the counts; an open one stays as it is until closed.
  function renderBell(ctx) {
    const header = document.getElementById("header");
    const old = header.querySelector(".bell-box");
    if (old && old.querySelector("[aria-expanded=\"true\"]")) return;
    const fresh = M.notify.bell(ctx, () => ctx.refreshCounts());
    if (old && fresh) { old.parentNode.insertBefore(fresh, old); old.remove(); }
    else if (old) old.remove();
    // A bell that was not there goes where it stands: before the profile.
    else if (fresh) {
      const me = header.querySelector(".me");
      const profileBox = me ? Array.from(me.children).find((c) => c.querySelector && c.querySelector(".profile-menu")) : null;
      if (me) me.insertBefore(fresh, profileBox || null);
    }
  }

  // Everything in the header that shows M.notify's counts: the switcher, Chat, the bell, the tabs
  // and the tab title. After a counts read, the page's own (render) or a later round (refreshCounts).
  // The title only once the drawing that stands has named its page (render, `titled`): before, the
  // base is the last page's, and its name would show for a moment (22c5 at #1582).
  function renderCounts(ctx) {
    renderSwitcher(ctx);
    renderChat(ctx);
    renderBell(ctx);
    renderTabCounts(ctx);
    if (titled === renderSeq) document.title = M.notify.title(baseTitle);
  }

  // The Chat button follows the counts too, keeping the focus if it had it.
  function renderChat(ctx) {
    const old = document.getElementById("header").querySelector("a.chat-button");
    if (!old) return;
    const focused = document.activeElement === old;
    const fresh = M.notify.chatButton(ctx);
    old.parentNode.insertBefore(fresh, old);
    old.remove();
    if (focused) fresh.focus();
  }

  // The Lead button left of Chat (the maintainer's order, tsk-td5c6z21xg5s), once whom it
  // reaches is known (js/lead-chat.js); none where it reaches no one.
  function renderLead(ctx) {
    const me = document.getElementById("header").querySelector(".me");
    const chat = me && me.querySelector("a.chat-button");
    if (!chat || !ctx.chatFound || !M.leadChat) return;
    const lead = M.leadChat.leadControl(ctx, ctx.chatFound);
    if (lead) me.insertBefore(lead, chat);
    // A project whose leads could not be read is said, not left out of the button silently.
    const failed = M.leadChat.readFailed(ctx.chatFound);
    if (failed) document.getElementById("header").appendChild(failed);
    leadOnChats();
  }
  // On a phone the header has no room for the Lead button (the maintainer, tsk-m9ew7v609fq0):
  // it is hidden there and stands on the Chats page instead, where the Chat button leads.
  // Drawn by whichever comes last, the header's lookup or the page; the page's slot is kept,
  // since a view is built before it is in the document.
  let chatsLeadSlot = null;
  function leadOnChats(given) {
    if (given) chatsLeadSlot = given;
    const header = document.getElementById("header");
    const slot = chatsLeadSlot;
    const ctx = header && header.chatCtx;
    if (!slot || slot.firstChild || !ctx || !ctx.chatFound || !M.leadChat) return;
    const lead = M.leadChat.leadControl(ctx, ctx.chatFound);
    if (lead) slot.appendChild(lead);
  }
  M.leadOnChats = leadOnChats;

  // The counts changed: only the switcher is replaced, so an open State &
  // absence panel and the tab row's scroll position stay as they are.
  // The counts now often answer just after the page is drawn (tsk-hyfqc0sp2bvc): a redraw keeps a
  // tab's focus on the same tab, and waits while a tab is dragged, so neither is lost mid-way.
  function renderSwitcher(ctx) {
    const old = document.getElementById("header").querySelector("nav.switcher");
    if (!old) return;
    if (dragTab.id) { dragTab.redraw = () => renderSwitcher(ctx); return; }
    // This redraw is the latest (a drop's move included): one held during the drag is not run again.
    dragTab.redraw = null;
    const fresh = switcher(ctx);
    // Drawn alike, the row stays: most counts rounds change nothing in it, and a row replaced for
    // nothing takes a read or a click aimed at the old one along (PR 2201's web-e2e, outsider tab).
    if (old.drawnAs && fresh.drawnAs === old.drawnAs) return;
    const active = document.activeElement;
    const keyOf = (el) => el.getAttribute("data-project") || el.getAttribute("href");
    const focusedKey = active && active !== old && old.contains && old.contains(active) && active.getAttribute ? keyOf(active) : null;
    const scrolled = old.scrollLeft;
    M.dom.keepImages(old, fresh);
    old.parentNode.insertBefore(fresh, old);
    old.remove();
    fresh.scrollLeft = scrolled;
    scrollCue(fresh);
    showFocused(fresh);
    if (focusedKey) {
      const again = Array.from(fresh.querySelectorAll("a")).find((a) => keyOf(a) === focusedKey);
      if (again) again.focus({ preventScroll: true });
    }
    // The new row takes the old one's place in keepCurrent's record, so a row nobody moved shows its
    // current tab again once the new counts widen the tabs, and one the reader scrolled stays put; the
    // block's place follows the current tab's new width (fitViews, tsk-epkwyqrryhx7).
    if (shownAt.has(old)) shownAt.set(fresh, shownAt.get(old));
    if (fresh.parentNode && fresh.parentNode.classList.contains("switcher-row")) fitViews(fresh.parentNode);
    // fitViews may scroll the tabs in the same form (keepCurrent) and then sets no fade; the scroll
    // event comes a turn later, so the fade follows here, as in renderTabCounts (review A3167).
    updateCue(fresh);
  }

  // Every scope outside a project (parseRoute) and what the router draws for it (tsk-mmsdq9h8p3bg):
  // `header` the words beside the logo (renderHeader; without one, All projects' words), `title` the
  // page's title and `view` the view (drawing). A scope not listed (`project`, `never`, `unknown`) is a
  // project's view or not found; outside a project its header reads as All projects'.
  const SCOPES = {
    all: {
      title: () => M.t("header.all_projects"),
      view: async (ctx, root) => {
        await M.views.inbox(ctx, root, []);
        // Where one's agents are in projects one is not: read along there.
        const elsewhere = M.observe ? await M.observe.note(ctx) : null;
        if (elsewhere) append(root, elsewhere);
      },
    },
    notifications: { title: () => M.t("view.notifications"), view: (ctx, root) => M.waiting.full(ctx, root) },
    chats: { title: () => M.t("view.chats"), view: (ctx, root, where) => M.views.chats(ctx, root, where.args || []) },
    "all-jour-fixe": { title: () => M.t("all.page.jour_fixe"), view: (ctx, root) => M.views.allJourFixe(ctx, root) },
    "all-why": { title: () => M.t("all.page.why"), view: (ctx, root) => M.views.allWhy(ctx, root) },
    // Reached from the help menu, in the All projects frame without a tab of its own (tsk-42dgb3myqgmq).
    "all-whats-new": { title: () => M.t("whats_new.title"), view: (ctx, root) => M.views.whatsNew(ctx, root),
      shown: (ctx, root, here) => M.whatsNew.opened(ctx, root, here) },
    observe: { header: () => M.t("header.observe"), title: (where) => M.t("view.read_along", { slug: where.slug }),
      view: (ctx, root, where) => M.views.observe(ctx, root, where) },
    new: { header: () => M.t("header.new"), title: () => M.t("view.new_project"), view: (ctx, root) => M.views.newProject(ctx, root) },
    explore: { header: () => M.t("tabs.explore"), title: () => M.t("tabs.explore"), view: (ctx, root) => exploreView(ctx, root) },
    account: { header: () => M.t("header.account"), title: () => M.t("view.account"),
      view: (ctx, root, where) => M.views.account(ctx, root, where.args) },
    "confirm-address": { header: () => M.t("header.account"), title: () => M.t("unconfirmed.confirm.title"),
      view: (ctx, root) => M.unconfirmed.confirmView(ctx, root) },
    orgs: { header: () => M.t("header.orgs"),
      title: (where) => (where.args && where.args[0] ? M.t("view.org", { handle: M.orgs.handleOf(where.args[0]) }) : M.t("view.orgs")),
      view: (ctx, root, where) => M.views.orgs(ctx, root, where.args) },
    "instance-admin": { header: () => M.t("header.instance_admin"), title: () => M.t("view.instance_admin"),
      view: (ctx, root, where) => M.views.instanceAdmin(ctx, root, where) },
    runners: { header: () => M.t("header.runners"), title: () => M.t("view.runners"),
      view: (ctx, root, where) => M.views.runners(ctx, root, where.args) },
    invitations: { header: () => M.t("header.invitations"), title: () => M.t("header.invitations"),
      view: (ctx, root) => M.views.invitations(ctx, root) },
    agents: { header: () => M.t("header.agents"), title: () => M.t("view.agents"),
      view: (ctx, root, where) => M.views.agentsPage(ctx, root, where.args) },
    person: { header: () => M.t("header.person"), title: (where) => "@" + where.handle,
      view: (ctx, root, where) => M.views.person(ctx, root, where.handle, where.tab) },
  };
  const scopeOf = (scope) => (own(SCOPES, scope) ? SCOPES[scope] : null);

  function renderHeader(ctx, current) {
    const header = document.getElementById("header");
    dragTab.reset();
    // Park what is there, then build. The lockups stay when the link matches;
    // keepImages moves the other images (switcher logos, the profile) across.
    const previous = h("div");
    while (header.firstChild) previous.appendChild(header.firstChild);
    const absence = ctx.scope === "project" ? ctx.project.absence : null;
    const scoped = scopeOf(ctx.scope);
    const mayConfigure = ctx.scope === "project" && (ctx.canAdmin || ctx.isOwner);
    // Views lead to the project's Settings tab too (the overview's Set the
    // repository), at the repository field, which the address names.
    ctx.openSettings = mayConfigure ? () => {
      M.route.go(M.projectSettings.focusLink(projectLink(ctx.slug, "settings"), "repo-url"));
    } : null;
    // Settings: the hub's and one's own; the project's are its tab.
    const settings = M.menuButton({
      label: M.t("menu.settings"),
      class: "settings-menu",
      face: M.icons.gear(18),
      items: () => [
        // Agents belong to their owner and span projects (the maintainer, 2026-10-29).
        ctx.me.kind === "human" ? { label: M.t("menu.agents"), href: "/agents", current: ctx.scope === "agents" } : null,
        { label: M.t("menu.runners"), href: "/runners", current: ctx.scope === "runners" },
        ctx.me.instance_admin ? { label: M.t("menu.instance_admin"), href: "/admin", current: ctx.scope === "instance-admin" } : null,
      ].filter(Boolean),
    });
    // "+": bring someone in, an agent or a person, pair a runner, or a new project (the maintainer,
    // 2026-10-31; the order and the runner, tsk-45fhe2yrwzb7): the agents page with its join, the
    // invitations page, the runners page with its pairing form open (/runners/pair, tsk-raghxwjf3e0e),
    // the create form. Humans only.
    const add = ctx.me.kind === "human" ? M.menuButton({
      label: M.t("menu.add.label"),
      class: "add-menu",
      face: M.icons.plus(18),
      items: () => [
        { label: M.t("menu.add.agent"), href: "/agents", current: ctx.scope === "agents" },
        { label: M.t("menu.add.user"), href: "/invite", current: ctx.scope === "invitations" },
        { label: M.t("menu.add.runner"), href: "/runners/pair", current: ctx.scope === "runners" },
        // A new project too, since the row of tabs no longer has its own (tsk-hp9gq9rmrdq2).
        { label: M.t("menu.add.project"), href: "/new", current: ctx.scope === "new" },
      ],
    }) : null;
    // "?": first steps, What's new and the docs (tsk-42dgb3myqgmq, the owner's variant B). The dot
    // says a release is new since the last visit (js/all-pages.js mark). On a narrow phone the
    // entries move into the profile menu (css: .help-box).
    const dot = () => { const d = h("span", { class: "help-dot", "aria-hidden": "true" }); d.hidden = true; return d; };
    const helpItems = () => [
      M.firstSteps.menuItem(ctx),
      { key: "whats-new", label: [M.t("whats_new.title"), ctx.helpNew ? [" ", h("span", { class: "whats-new-mark" }, M.t("whats_new.new"))] : null],
        href: "/all/whats-new", current: ctx.scope === "all-whats-new" },
      { key: "docs", label: M.t("menu.help.docs"), title: M.t("menu.help.docs_title"), href: "https://maity.dev/docs/", target: "_blank" },
    ].filter(Boolean);
    const help = M.menuButton({ label: M.t("menu.help.label"), listLabel: M.t("menu.help.label"), class: "help-menu", face: [M.icons.help(18), dot()], items: helpItems });
    help.el.className += " help-box";
    const narrow = () => !!(window.matchMedia && window.matchMedia("(max-width: 400px)").matches);
    // The human: their picture, the account, signing out.
    const profile = M.menuButton({
      label: M.t("menu.profile.label", { name: ctx.me.display_name }),
      class: "profile-menu",
      face: [M.avatar(ctx.me, 24), h("span", { class: "me-name" }, ctx.me.display_name), dot()],
      items: () => [
        // The account's tabs (js/account.js), then signing out.
        ...M.accountTabs.menuItems(ctx),
        ...(narrow() ? [{ separator: true }, ...helpItems()] : []),
        { separator: true },
        { label: M.t("menu.sign_out"), onSelect: logout },
      ].filter(Boolean),
    });
    const brand = keptBrand(previous, true) || brandTitle(true);
    const fresh = h("div");
    append(fresh,
      h("div", { class: "bar" },
        brand,
        ctx.scope === "project"
          ? [projectMark(ctx.slug, ctx.project.name, ctx.project), h("span", { class: "project" }, ctx.project.name, privateMark(ctx.project))]
          : h("span", { class: "project" }, scoped && scoped.header ? scoped.header() : M.t("header.all")),
        M.api.source === "fixtures"
          ? h("span", { class: "source", title: M.t("header.fixtures.title") }, M.t("header.fixtures"))
          : null,
        // (Lead,) Chat, "+", the gear, "?", Notifications, the profile: in one row on a phone too.
        // The Lead button goes in right before Chat once known (renderLead).
        h("span", { class: "me" }, M.notify.chatButton(ctx), add ? add.el : null, settings.el, help.el, M.notify.bell(ctx, () => ctx.refreshCounts()), profile.el)),
      // The projects and their tabs menu, and in a project at their right, apart, its links, its state
      // and the owner's absence, in one line (the maintainer, tsk-epkwyqrryhx7): the links keep their
      // full width and the tabs scroll in what is left. Where the links would not leave room for the
      // current tab beside them, they take a line of their own above the views (fitViews); each line
      // scrolls, none wraps.
      h("div", { class: "switcher-row" },
        switcher(ctx),
        tabsMenu(ctx),
        ctx.scope === "project"
          ? h("div", { class: "project-state", role: "group", "aria-label": M.t("header.state_group") },
            // The links and the state scroll as one line (tsk-vasrspg5j681).
            projectLinkRow(ctx.project),
            stateBadge(ctx.project.state, ctx.project.state_note),
            releasedMark(ctx.project),
            absence ? h("span", { class: "state away", title: absence.scope }, M.t("header.away_until", { time: formatTime(absence.until) })) : null)
          : null),
      ctx.scope === "project" && ctx.project.state_note ? h("p", { class: "state-note" }, ctx.project.state_note) : null,
      // The time is in the block below; what holds meanwhile, here.
      absence
        ? h("p", { class: "flag absence" }, M.t("header.while_away", { scope: absence.scope }))
        : null,
      // The project's views, always the head's bottom line, alone in it (tsk-vasrspg5j681,
      // tsk-epkwyqrryhx7): one line that scrolls; the block of links stands in the tabs' line above,
      // or in a line of its own right above the views.
      ctx.scope === "project"
        ? h("div", { class: "views-row" },
          h("nav", { class: "views", "aria-label": M.t("header.views") },
            NAV.filter((item) => offered(ctx, item) && item.tab !== false).map((item) => h("a", {
              href: projectLink(ctx.slug, item.route),
              "aria-current": item.route === current ? "page" : null,
            }, item.label, tabCount(ctx, item.route)))))
        : ALL_PAGES.some((page) => page.scope === ctx.scope) || ctx.scope === "all-whats-new"
          ? h("nav", { class: "views", "aria-label": M.t("all.pages") },
            ALL_PAGES.filter((page) => !page.when || page.when(ctx)).map((page) => h("a", { href: page.href, "aria-current": !ctx.visiting && ctx.scope === page.scope ? "page" : null }, page.label(), allCount(page))))
          : null);
    M.dom.keepImages(previous, fresh);
    while (fresh.firstChild) header.appendChild(fresh.firstChild);
    // Measured once at once, before anything is painted, so the head does not jump; then on every
    // change of the row's size by the rows' one ResizeObserver (watchSize).
    header.querySelectorAll(".switcher-row, .views-row").forEach((row) => { fitViews(row); watchSize(row); });
    header.querySelectorAll("nav").forEach((nav) => { showCurrent(nav); scrollCue(nav); showFocused(nav); });
    header.querySelectorAll(".views-row nav.views").forEach(wheelSideways);
    const block = header.querySelector(".project-state");
    if (block) { scrollCue(block); showFocused(block); }
    // Whom the Lead button reaches: known at once in a project, read for every project outside one.
    // A failed lookup draws no button, as where it reaches no one: found() keeps a project it cannot
    // read as one without leads and names it (renderLead), so only a fault of its own is let go here.
    header.chatCtx = ctx;
    if (M.whatsNew) M.whatsNew.mark(ctx);
    if (M.leadChat) {
      M.leadChat.found(ctx).then((f) => {
        if (document.getElementById("header").chatCtx !== ctx) return;
        ctx.chatFound = f;
        renderLead(ctx);
      }, () => {});
    }
  }

  // ---- context ------------------------------------------------------------

  // The project's members as read: the list, the index by id and the names
  // set together, so no view reads one fresher than the others. Every view
  // that reads the members again sets them through this (M.withMembers).
  function withMembers(ctx, members) {
    const byId = {};
    members.forEach((m) => { byId[m.id] = m; });
    ctx.members = members;
    ctx.memberById = byId;
    ctx.nameOf = (id) => (byId[id] ? byId[id].display_name : id || "—");
    return ctx;
  }

  // §6.25: a full name that is no project of one's own may be an alias (a
  // rename, a transfer), which the hub answers with the current full name.
  // Null where nothing moved: the view says what it says. An outsider (§2.3) reads the project
  // view too, and follows its current name to the same view there.
  // An outsider's project view as this read got it at its current name, kept for the
  // outsiderContext of the same drawing, which takes it once instead of asking again.
  let outsideRead = null;
  const takeOutsideRead = (slug) => {
    const one = outsideRead && outsideRead.slug === slug ? outsideRead.view : null;
    outsideRead = null;
    return one;
  };
  async function movedTo(where, me, outsider) {
    outsideRead = null;
    if (where.scope !== "project" || me.projects.some((p) => p.full_name === where.slug)) return null;
    const view = await M.api.get("/projects/" + M.api.projectPath(where.slug)).catch(() => null);
    if (outsider && view && view.full_name === where.slug) outsideRead = { slug: where.slug, view };
    return view && view.full_name && view.full_name !== where.slug && (outsider || me.projects.some((p) => p.full_name === view.full_name))
      ? projectLink(view.full_name, where.route, ...where.args) : null;
  }

  // `outsider`: the reader is a signed-in human and no member of the project (§2.3).
  async function loadContext(where, me, kept, outsider) {
    const ctx = {
      me: me.member,
      // A deletion waiting for its mail (§2.9) stands beside the member in GET /me.
      deletion: me.deletion || null,
      projects: me.projects,
      serverTime: me.server_time,
      scope: where.scope,
      projectLink,
      stateLabel: (state) => M.dom.word("project", state),
      stateBadge,
      releasedMark,
      ownLinks,
      refresh: render,
      // A view's own read the drawing started beside the context (mineAhead), once, or null.
      ahead: takeAhead,
      markSeen: () => {},
      // Once the session ended, a view still drawing starts nothing more.
      every: (ms, fn) => { if (!sessionEnded) timers.push(window.setInterval(fn, ms)); },
      onDispose: (fn) => { disposers.push(fn); },
      listeners: [],
      onEvents: (fn) => { ctx.listeners.push(fn); },
      // Re-reads /me for the switcher's counts. What counts as seen stays;
      // the inbox marks it after an answer of its own.
      refreshCounts: async () => {
        // A failed notifications read keeps the last counts and leaves /me's
        // refresh standing; the next round reads them again.
        const [fresh] = await Promise.all([M.api.get("/me"), M.notify.read().catch(() => null)]);
        // A window announced, changed or started meanwhile: the banner, or the full page (§16.12).
        if ("maintenance" in fresh) M.maintenance.know(fresh.maintenance);
        // A project joined or left elsewhere: the views that follow the tabs (the inbox filtered to
        // open tabs or grouped) draw again too, not only the switcher (web roll-up 3).
        const names = (list) => (list || []).map((p) => p.full_name).join(" ");
        const moved = names(fresh.projects) !== names(ctx.projects);
        ctx.projects = fresh.projects;
        // A star added or taken off elsewhere (§5.1): the row follows, as for a membership.
        if (fresh.member && Array.isArray(fresh.member.starred) && ctx.me) ctx.me.starred = fresh.member.starred;
        renderCounts(ctx);
        if (moved) tabsChanged(ctx);
        // While the banner stands, or when `sessions_rev` moved (a sign-in,
        // an end elsewhere): the banner is built again, so an approved
        // session ending elsewhere shows at once (§2.6.5).
        if (bannerShown || (!bannerWaits && sessionsRev() !== bannerFor)) renderBanner(ctx);
      },
    };
    if (where.scope !== "project") return ctx;
    const mine = me.projects.find((p) => p.full_name === where.slug);
    if (!mine && outsider) return outsiderContext(ctx, where, kept);
    if (!mine) {
      throw new M.api.ApiError(M.t("error.not_member", { slug: where.slug }), 404, "/me", "not_found");
    }
    ctx.slug = where.slug;
    // A project opened by a link while its tab is closed gets its tab back, at the end (js/tabs.js).
    if (M.tabs.managed(ctx) && !M.tabs.isOpen(ctx, mine.id)) M.tabs.setOpen(ctx, mine.id, true);
    // Trust × role (docs/api.md §2.3): owner and admin hold project:admin and
    // members:admin for a human; absence is the owner's alone.
    ctx.trust = mine.trust;
    ctx.role = mine.role;
    ctx.canAdmin = M.trust.governs(mine);
    ctx.isOwner = M.trust.owner(mine);
    ctx.base = "/projects/" + M.api.projectPath(where.slug);
    ctx.link = (view, ...rest) => projectLink(where.slug, view, ...rest);
    // The event head is read before the view's data, so that nothing that
    // happens while the view loads is missed (it is offered as a reload).
    // A switch inside the project takes its project and members as the last drawing read them
    // (`kept`, below); the head is always read again.
    const known = kept && kept.slug === where.slug ? kept : null;
    const [project, members, head] = await Promise.all([
      known ? known.project : M.api.get(ctx.base),
      known ? known.members : M.api.get(ctx.base + "/members"),
      M.api.get(ctx.base + "/events?after=latest&wait=0"),
    ]);
    ctx.project = project;
    ctx.eventCursor = head.cursor;
    ctx.keptProject = { slug: where.slug, project, members };
    return withMembers(ctx, members.items);
  }

  // A public project's member views for a signed-in human who is no member of it (§2.3; the
  // owner, 2026-11-19; web/context/shell.md f461c919): the project and its members, read through
  // the member routes the hub opens to an outsider, and nothing else; no event feed (`…/events`
  // is a member's), so no head is read and the views offer no reload on events. No trust, no
  // role: every control keyed on a right is left out, and the views leave out what a membership
  // gives at any trust (js/trust.js `outsider`, `writes`). An owner of an agent or a runner in the
  // project is such a reader too: the owner of an agent with trust `outside` has its Chat and its
  // Agents tab (`outsider: "owner"`; §2.3, tsk-s80r0zyp5ya3), other owner calls stay with the CLI.
  // `outsideViews`: the project's views open for them, so a member's name links to its page
  // (`opensViews`), unlike a group chat read along (js/observe.js). The project is a dashed tab of
  // this browser session, or its starred tab, and the current one (js/tabs.js visit).
  async function outsiderContext(ctx, where, kept) {
    ctx.slug = where.slug;
    ctx.outsider = true;
    ctx.outsideViews = true;
    ctx.trust = null;
    ctx.role = null;
    ctx.canAdmin = false;
    ctx.isOwner = false;
    ctx.base = "/projects/" + M.api.projectPath(where.slug);
    ctx.link = (view, ...rest) => projectLink(where.slug, view, ...rest);
    const known = kept && kept.slug === where.slug ? kept : null;
    // A project the hub does not let them read (not public, or no such one, which it answers
    // alike, §2.3) is what it was before: not one of theirs, said as a member's error is.
    const notMine = (err) => {
      if (err && err.status === 404) throw new M.api.ApiError(M.t("error.not_member", { slug: where.slug }), 404, err.path || ctx.base, "not_found");
      throw err;
    };
    // The project view movedTo read just now for this drawing, if it did; else read here.
    const readJustNow = known ? null : takeOutsideRead(where.slug);
    let project, members;
    try {
      [project, members] = await Promise.all([
        known ? known.project : readJustNow || M.api.get(ctx.base).catch(notMine),
        known ? known.members : M.api.get(ctx.base + "/members").catch(notMine),
      ]);
    } catch (err) {
      // The project no longer public: its owner of an agent from outside still reads that agent's direct chat (§9.1),
      // so the Chat tab is made from the chat's item of GET /me/conversations, as Chats does (tsk-ckz2acstt3gz).
      // Nothing is kept for the next view, whose own reads are then not found as before.
      const id = (where.args || [])[0];
      const conv = err.status === 404 && where.route === "chat"
        ? (await M.api.getAll("/me/conversations?observed=true").catch(() => ({ items: [] }))).items.find((c) => c.kind === "direct"
          && c.project && c.project.full_name === where.slug && (!id || (c.agent_id || c.id) === id)) : null;
      if (!conv) throw err;
      ctx.eventCursor = null;
      ctx.keptProject = null;
      M.tabs.visit(ctx, { full_name: where.slug, name: conv.project.name });
      return fromConversation(ctx, where.slug, conv);
    }
    ctx.project = project;
    ctx.eventCursor = null;
    ctx.keptProject = { slug: where.slug, project, members };
    M.tabs.visit(ctx, { full_name: where.slug, name: project.name, id: project.id });
    return withMembers(ctx, members.items);
  }

  // A project's member list read once per page drawn (per ctx) for the views outside a project
  // that need several projects' members: on All projects the Lead button (js/lead-chat.js) reads
  // every project's members and the inbox (js/inbox.js) those of the projects its requests come
  // from, so a project with requests was read twice before (tsk-f78z1dvbs26a). The next drawing
  // has a ctx of its own and reads afresh.
  // A read that fails is not kept: the next ask reads again.
  const membersDrawn = new WeakMap();
  const membersRead = (ctx, slug) => {
    let bySlug = membersDrawn.get(ctx);
    if (!bySlug) { bySlug = new Map(); membersDrawn.set(ctx, bySlug); }
    const read = M.api.getAll("/projects/" + M.api.projectPath(slug) + "/members");
    bySlug.set(slug, read);
    read.catch(() => { if (bySlug.get(slug) === read) bySlug.delete(slug); });
    return read;
  };
  M.membersOnce = (ctx, slug) => {
    const bySlug = membersDrawn.get(ctx);
    return bySlug && bySlug.has(slug) ? bySlug.get(slug) : membersRead(ctx, slug);
  };
  // Read again after a write that may have changed them (a save on /agents draws again): the next
  // M.membersOnce of this drawing answers with this read, never the one from before the write.
  M.membersAgain = membersRead;
  // The chatLink of a project's context that /agents and /invite open (projectContext below): the
  // chat on Chats, /chats/<owner>/<slug>[/<id>].
  M.projectChatLink = (slug, id) => "/chats/" + M.api.projectPath(slug) + (id ? "/" + encodeURIComponent(id) : "");
  // One project's context inside a view that is not the project's (the
  // global chat, js/chats.js): its project, members and role, its own
  // listeners and no events feed of its own. chatLink builds the links of
  // its chats, so that they stay in that view. `members`: the member list as
  // the view read it already (a promise of GET …/members, M.membersOnce), not read again.
  M.projectContext = async (ctx, slug, chatLink, members) => {
    const mine = ctx.projects.find((p) => p.full_name === slug);
    if (!mine) throw new M.api.ApiError(M.t("error.not_member", { slug }), 404, "/me", "not_found");
    const pctx = Object.assign({}, ctx, {
      slug, trust: mine.trust, role: mine.role, canAdmin: M.trust.governs(mine), isOwner: M.trust.owner(mine),
      base: "/projects/" + M.api.projectPath(slug), listeners: [], outsider: false,
    });
    pctx.onEvents = (fn) => { pctx.listeners.push(fn); };
    pctx.link = (view, ...rest) => (view === "chat" ? chatLink(slug, rest[0]) : projectLink(slug, view, ...rest));
    const [project, list] = await Promise.all([M.api.get(pctx.base), members || M.api.getAll(pctx.base + "/members")]);
    pctx.project = project;
    return withMembers(pctx, list.items);
  };
  // The same for a public project the reader is no member of, where an agent of theirs is (trust
  // `outside`): the outsider's reads of the dashed tab (outsiderContext), for the direct chat with that
  // agent on Chats (§9.1, "An outsider's agent and its owner"; tsk-0mm651tfss4a).
  // `conv`: the chat's item of GET /me/conversations. The owner reads the chat's own routes whether or not
  // the project is still public (§9.1), the project and its members only while it is: where those reads
  // fail, the context is made from that item alone (its project, the agent among its participants), so
  // the chat stays readable and writable (review A2831).
  M.outsiderProjectContext = async (ctx, slug, chatLink, conv) => {
    const pctx = Object.assign({}, ctx, {
      slug, trust: null, role: null, canAdmin: false, isOwner: false, outsider: true, outsideViews: true,
      base: "/projects/" + M.api.projectPath(slug), listeners: [],
    });
    pctx.onEvents = (fn) => { pctx.listeners.push(fn); };
    pctx.link = (view, ...rest) => (view === "chat" ? chatLink(slug, rest[0]) : projectLink(slug, view, ...rest));
    try {
      const [project, members] = await Promise.all([M.api.get(pctx.base), M.api.getAll(pctx.base + "/members")]);
      pctx.project = project;
      return withMembers(pctx, members.items);
    } catch (err) {
      if (!conv || !conv.project) throw err;
      return fromConversation(pctx, slug, conv);
    }
  };
  // An outsider's context made from their agent's direct chat, its item of GET /me/conversations, where the project
  // and its members are not readable: its project, the agent among its participants (review A2831).
  function fromConversation(pctx, slug, conv) {
    pctx.project = Object.assign({ state: null }, conv.project, { full_name: slug });
    const agentId = conv.agent_id || conv.id;
    const fromItem = (conv.participants || []).filter((p) => p && p.member_id).map((p) => (p.member_id === agentId
      ? { id: p.member_id, kind: "agent", handle: p.handle, display_name: p.display_name || p.handle || p.member_id, owner_id: pctx.me.id, trust: "outside" }
      : { id: p.member_id, kind: p.kind || "human", handle: p.handle, display_name: p.display_name || p.handle || p.member_id }));
    if (!fromItem.some((m) => m.id === agentId)) fromItem.push({ id: agentId, kind: "agent", display_name: conv.title || agentId, owner_id: pctx.me.id, trust: "outside" });
    return withMembers(pctx, fromItem);
  }

  // Timers belong to one render; the next render stops them.
  let timers = [];
  let disposers = [];
  // A view that follows a change of the address itself (js/chats.js) until the next render.
  let followingRoute = null;
  function stopTimers() {
    followingRoute = null;
    disposers.forEach((fn) => fn());
    disposers = [];
    timers.forEach((t) => window.clearInterval(t));
    timers = [];
  }

  // Polls /me; when the open count of what is on screen changes, offers to
  // reload the list instead of replacing it under the human's hands. In a
  // project it also reads the project's events (docs/api.md §8.3) from the
  // head on: requests re-read the counts at once, and an event of a kind
  // the view watches, from someone else, offers a reload. Listeners added
  // with ctx.onEvents get every event, the human's own included.
  // Set by a quiet reload of the inbox, shown once by the next watch().
  // noteOnce says one line on the next view, such as having left a project.
  let quietNote = null;
  M.noteOnce = (text) => { quietNote = text; };

  function watch(ctx, where, item, main, countsRead, live) {
    // The inbox count as §18.2 keeps it (counts.inbox, by_project's inbox),
    // which counts the personal requests the list holds; /me's open_requests
    // does not. Until the counts are read: open_requests. A dashed tab's project is none of
    // ctx.projects: its by_project entry by name, as tabCount reads it.
    const notified = () => M.notify.state.counts;
    const openNow = () => (where.scope === "all"
      ? (notified() ? M.notify.state.counts.inbox || 0 : ctx.projects.reduce((n, p) => n + (p.open_requests || 0), 0))
      : (() => { const p = ctx.projects.find((x) => x.full_name === ctx.slug) || { full_name: ctx.slug }; return notified() ? M.notify.projectCount(p).requests : p.open_requests; })());
    // Where the count is offered (the inbox), its list was read after the page's own counts read
    // answered (render): the count starts there, and a later difference is a change.
    let seen = openNow();
    const countLine = h("div");
    const changeLine = h("div");
    const failLine = h("div");
    const notice = h("div", { class: "notice", role: "status" }, countLine, changeLine, failLine);
    main.insertBefore(notice, main.firstChild);
    if (quietNote) {
      append(countLine, h("p", { class: "muted" }, quietNote));
      quietNote = null;
    }
    const reload = h("button", { type: "button", class: "small", onclick: () => render() }, M.t("watch.reload"));
    const changed = new Set();

    async function counts() {
      await ctx.refreshCounts();
      clear(countLine);
      const now = openNow();
      if (now !== seen && (where.scope === "all" || where.route === "inbox")) {
        // Nothing open on screen and nobody busy in the header (the State &
        // absence panel, a focused control): the list reloads on its own,
        // and says so to a screen reader in the next render's notice.
        const header = document.getElementById("header");
        const busy = header.querySelector(".panel") || (document.activeElement && header.contains(document.activeElement));
        if (ctx.quietReload && ctx.quietReload() && !busy) {
          const n = now - seen;
          quietNote = n > 0 ? M.t("watch.new_requests", { count: n }) : M.t("watch.list_updated", { count: now });
          render();
          return;
        }
        append(countLine, h("p", { class: "flag" }, M.t("watch.changed", { count: now }) + " ",
          h("button", { type: "button", class: "small", onclick: () => render() }, M.t("watch.reload_list"))));
      }
    }
    const failed = (err) => append(clear(failLine), h("p", { class: "send-status failed" }, M.t("watch.refresh_failed", { message: err.message })));
    const notifyFailed = (err) => append(failLine, h("p", { class: "send-status failed" }, M.t("watch.notifications_failed", { message: err.message })));
    if (notifyError) { notifyFailed(notifyError); notifyError = null; }
    // The page's own counts read, said here when it fails, also after the page was drawn.
    countsRead.then((err) => { if (err && live()) notifyFailed(err); });
    // A hidden tab asks nothing; shown again, it reads what it missed.
    let missed = false;
    const poll = () => { missed = false; return counts().then(() => clear(failLine), failed); };
    ctx.every(POLL_MS, () => { if (hidden()) { missed = true; return null; } return poll(); });
    ctx.every(BACK_MS, () => (missed && !hidden() ? poll() : null));
    // A changed count is answered by reloading; an answer given here
    // updates what counts as seen.
    ctx.markSeen = () => { seen = openNow(); };

    // An outsider reads no event feed of the project (§2.3): its views read on their own.
    if (where.scope !== "project" || M.trust.outsider(ctx)) return;
    ctx.onEvents((events) => {
      const theirs = events.filter((e) => !(e.actor && e.actor.member_id === ctx.me.id));
      const texts = [];
      if (theirs.some((e) => PROJECT_KINDS.test(e.kind))) texts.push(M.t("watch.project_changed"));
      if (item && item.watch && theirs.some((e) => item.watch.test(e.kind))) texts.push(item.changed);
      texts.forEach((t) => changed.add(t));
      if (texts.length) append(clear(changeLine), h("p", { class: "flag" }, Array.from(changed).join(" ") + " ", reload));
      if (events.some((e) => REQUEST_KINDS.test(e.kind))) counts().catch(failed);
    });
    let reading = false;
    let eventsMissed = false;
    const read = async () => {
      if (reading) return;
      eventsMissed = false;
      reading = true;
      try {
        await readEvents(ctx);
        clear(failLine);
      } catch (err) {
        failed(err);
      } finally {
        reading = false;
      }
    };
    // A hidden tab reads no events; shown again, it reads what it missed
    // within BACK_MS, from the cursor.
    ctx.every(EVENTS_MS, () => { if (hidden()) { eventsMissed = true; return null; } return read(); });
    ctx.every(BACK_MS, () => (eventsMissed && !hidden() ? read() : null));
  }

  // Reads every event after the cursor, page by page, and hands them on.
  async function readEvents(ctx) {
    for (;;) {
      const page = await M.api.get(ctx.base + "/events?after=" + encodeURIComponent(ctx.eventCursor)
        + "&wait=0&limit=" + EVENTS_PAGE);
      if (page.cursor !== null && page.cursor !== undefined) ctx.eventCursor = page.cursor;
      if (page.items.length) ctx.listeners.forEach((fn) => fn(page.items));
      if (page.items.length < EVENTS_PAGE) return;
    }
  }

  // §16.12 While a window runs, for a signed-in caller (`me`: /me's member): the full page; the
  // instance admin's own window alone at /admin/maintenance, the one admin section the hub still answers.
  // `POST /auth/logout` stays open in a window (§16.12): on a shared computer the way out, on every
  // page a window holds a signed-in session on.
  function maintenanceSignOut() {
    return h("button", { type: "button", class: "maintenance-sign-out", onclick: () => logout() }, M.t("menu.sign_out"));
  }

  function heldPage(main, me, where) {
    const header = document.getElementById("header");
    if (me.instance_admin && where.scope === "instance-admin" && where.section === "maintenance" && M.adminMaintenance) {
      M.maintenance.aware();
      append(clear(header), h("div", { class: "bar" }, brandTitle(true), themeMenu(), maintenanceSignOut()));
      const root = h("section", { class: "view view-instance-admin" }, h("p", null, h("a", { href: "/all" }, M.t("maintenance.back"))));
      const part = h("section", { class: "panel admin-section", id: "admin-maintenance", "aria-label": M.t("admin.maintenance.title") });
      append(root, part);
      append(clear(main), root);
      M.adminMaintenance.section({ me }, part).catch((err) => { const status = statusLine(); status.fail((reason) => M.t("admin.section_failed", { section: M.t("admin.maintenance.title"), reason }), err); append(part, status.el); });
      document.title = M.t("admin.maintenance.title") + " · Maity";
      return true;
    }
    return M.maintenance.fullPage(main, header, { me, brand: brandTitle(true), tools: [themeMenu(), maintenanceSignOut()] });
  }

  let renderSeq = 0;
  // A change of the address inside the dashboard (route.listen) draws the next view from the
  // session, /me and the project as the last drawing read them, for at most KEPT_MS, and reads
  // them again behind it (keepFresh): a switch waits for the view's own data only, not for three
  // reads in a row first (tsk-hn2wa8a7e2eq). Every other drawing reads them as before: the first
  // one, a refresh, a maintenance change, after a sign-in or a session that ended.
  const SWITCH = {};
  const KEPT_MS = 60000;
  let kept = null; // keepRead({ session, me, project: { slug, project, members } | null }), below
  // Any write of this tab (a rename, a new project, a trust changed, a request answered) may
  // change them: the next drawing reads afresh.
  // Counted too: a drawing or a read again that began before a write keeps nothing it read.
  let writes = 0;
  M.onWrite = (path) => { kept = null; writes += 1; if (M.factorBanner) M.factorBanner.wrote(path); };
  // Reads one drawing started that the next one may take (tsk-zf3wd9t5gjab): the notifications
  // head, and Settings → Mine's own read. A drawing that leads on at once (/settings to
  // settings/mine) would otherwise ask them again. Taken while in flight or answered less than
  // SHARED_MS ago, and only with no write of this tab, no new session since it was started and
  // the same session and member as the drawing that takes it (an account switched in another
  // tab, which keepFresh finds, bumps no epoch); a failed one is not taken. Only a switch takes
  // one (`reuse`): every other drawing reads afresh, as it reads the session and /me afresh.
  const SHARED_MS = 2000;
  // The session and member the drawing that stands drew for (whoOf), set once it read them.
  let drawnFor = null;
  const whoOf = (session) => JSON.stringify([session && session.member ? session.member.id : null, session ? session.session_id || null : null]);
  // One record and one rule for what a drawing keeps for a later one (tsk-1tycam88t3j4): `kept` and
  // the shared reads were two records with two tests of the same terms. keepRead(what, terms) notes
  // what a read is kept under as it stands now, this tab's writes and the session's epoch, and with
  // `who` the session and member the standing drawing drew for; takeable(read) says whether all of
  // that still stands and the read is younger than its `ttl`. The age counts from the moment it was
  // kept, or with `answer` (a read still out) from the moment that answers: in flight it has no
  // age, and one that failed is never taken. Each use keeps its own terms: `kept` 60 s and no `who`
  // (web/context/refresh.md, f71932e2), the shared reads 2 s from their answer and `who`
  // (web/context/shell.md, 19a7d2b5). The two banners' reads are not kept this way: the sign-in
  // banner's stands on sessions_rev alone and is taken failed too, the factor banner's is dropped
  // by the writes that move it, on the hub's clock, a minute from when it was asked.
  function keepRead(what, terms) {
    const read = Object.assign({ writes, epoch: M.sessionEpoch || 0, who: terms.who ? drawnFor : null, bound: !!terms.who,
      at: terms.answer ? null : Date.now(), ttl: terms.ttl, failed: false }, what);
    if (terms.answer) terms.answer.then(() => { read.at = Date.now(); }, () => { read.at = Date.now(); read.failed = true; });
    return read;
  }
  const takeable = (read) => !!read && !read.failed && read.writes === writes && read.epoch === (M.sessionEpoch || 0)
    && (!read.bound || read.who === drawnFor) && (read.at === null || Date.now() - read.at < read.ttl);
  const shared = (answer) => keepRead({ answer, taken: false }, { ttl: SHARED_MS, who: true, answer });
  // The notifications head (§18.2) the last drawing waited for.
  let lastHead = null;
  // A view's own read started beside the context (aheadRead below), taken once by the view.
  let ahead = null; // { path, read }
  function aheadRead(path, reuse) {
    if (reuse && ahead && ahead.path === path && takeable(ahead.read)) return;
    const answer = M.api.get(path);
    answer.catch(() => {});
    ahead = { path, read: shared(answer) };
  }
  function takeAhead(path) {
    const one = ahead && ahead.path === path ? ahead : null;
    if (!one) return null;
    ahead = null;
    return takeable(one.read) ? one.read.answer : null;
  }
  // A drawing that returns before the context (the root and the sign-in, which lead on, the
  // second factor's own address and its mail's link, a public page's `?report` that leads a member to the Overview)
  // waits for no head: asked at its boot, one would be wasted, and a visitor's sign-in would ask
  // one that can only answer 401. The drawing it leads on to asks its own (tsk-zf3wd9t5gjab).
  function headless(first, firstWhere) {
    if (first === null || first === "login") return true;
    const path = M.route.current().path;
    if (path === "/sign-in/second-factor") return true;
    // The mail's link of the second factor (js/second-factor.js) returns before the context too.
    if (M.secondFactor && M.secondFactor.isMailLink()) return true;
    return first === "project" && reportLeadsOn(firstWhere, path);
  }
  // A public page's Report coming back signed in (`?report`, §16.9) at a page of the project that
  // has no report form for a member: the project's page and its public views (review of #1681).
  function reportLeadsOn(where, path) {
    if (where.scope !== "project" || !M.report || !M.report.asked()) return false;
    const parts = path.split("/").filter(Boolean);
    return parts.length === 2 || (parts.length === 3 && ["board", "team", "organisation", "why"].includes(parts[2]));
  }
  // The path of Settings → Mine's own read (js/project-mine.js) where this address draws that
  // tab: settings/mine, or settings for a human without project:admin, whom the view leads on
  // to Mine (M.views.settings). Null elsewhere, so no other view pays for it.
  function mineAhead(where, me) {
    if (where.scope !== "project" || where.route !== "settings" || !me.member || me.member.kind !== "human") return null;
    const p = me.projects.find((x) => x.full_name === where.slug);
    if (!p) return null;
    const args = where.args || [];
    const mine = args.length === 1 && args[0] === "mine"
      || (!args.length || (args.length === 1 && args[0] === "general")) && !M.trust.governs(p);
    return mine ? "/projects/" + M.api.projectPath(where.slug) + "/me/settings" : null;
  }
  const keptKey = (session, me) => JSON.stringify([
    session.member && session.member.id, session.second_factor || null, session.session_id || null,
    me.member, me.maintenance || null, me.limit || null,
    // The counts move all the time and are read on their own round (refreshCounts).
    me.projects.map((p) => [p.full_name, p.name, p.state, p.trust, p.role, p.logo]),
  ]);
  // Behind a switch drawn from `kept`: the same reads as a fresh drawing. What the view stands
  // on (who is signed in, the second step, the memberships, trust and role, a maintenance
  // window, one's own limit) changed: the view is drawn again from what was read. Counts,
  // members and the project only refresh `kept` for the next switch; the view's event feed
  // offers their changes as before.
  // `slug`: the project kept and to read again; `fresh`: the project this drawing has just read
  // itself, entering it from outside, kept as it is (review of #1440).
  async function keepFresh(seq, reused, slug, fresh) {
    const wrote = writes;
    let session, me, project, members;
    try {
      const base = slug ? "/projects/" + M.api.projectPath(slug) : null;
      [session, me, project, members] = await Promise.all([
        M.api.get("/auth/session"), M.api.get("/me"),
        base ? M.api.get(base) : null, base ? M.api.get(base + "/members") : null,
      ]);
    } catch (err) {
      // A session that ended is told by the call that met it (onSessionEnded); a 401 of the
      // session check, or any other failure, leaves nothing kept: the next drawing reads afresh.
      // Only the read behind the drawing that stands: an older one failing would leave the
      // current one nothing to compare (review of #1440).
      if (kept === reused && writes === wrote && seq === renderSeq) kept = null;
      if (err && err.status === 401 && seq === renderSeq && !sessionEnded) render();
      return;
    }
    // Only the read behind the drawing that stands replaces what is kept: an older one answering
    // first would leave the current one nothing to compare, its view uncorrected (review of #1440).
    if (kept !== reused || writes !== wrote || seq !== renderSeq) return;
    const changed = keptKey(session, me) !== keptKey(reused.session, reused.me);
    // The epoch stays the one the reads behind the switch were kept under, as before.
    kept = keepRead({ epoch: reused.epoch, session, me,
      // The project only as just read, here or by the drawing: carried on, it would outlive
      // KEPT_MS with every switch.
      project: project ? { slug, project, members } : fresh || null }, { ttl: KEPT_MS });
    if (changed) render();
  }
  // The mail sign-in banner (§2.6.5) at the top of the page: built when the
  // page renders, and again while it stands or when `sessions_rev` moves (a
  // sign-in or an end, §18.2); a sign-in is no bell item to count.
  let bannerFor = null;
  // The early read (startBannerReads) the banner waits on while `sessions_rev` is not yet known: the
  // rev the page's counts read brings is the one that read is for, not a move to read again for.
  let bannerWaits = null;
  let bannerShown = false;
  let bannerSeq = 0;
  const sessionsRev = () => M.notify.state.sessionsRev;
  // The banner toward an authenticator app (§2.10), under the sign-in banner: a human whose
  // second factor is the mail. What it stands on is read again after a write of this tab, and
  // the banner drawn again once that is a minute old or the tab is shown again.
  let factorSession = null;
  let factorSeq = 0;
  function renderFactorBanner(ctx) {
    if (!M.factorBanner || !ctx.me || ctx.me.kind !== "human") return;
    const main = document.getElementById("main");
    const seq = ++factorSeq;
    const security = /^\/account\/security(?:\/|$)/.test(M.route.current().path);
    // The banner gone while the focus was in it (Later, or an app enrolled elsewhere): the focus
    // goes to the page it stood on, not to the document's body (review of #1716).
    const toPage = () => {
      if (!main.getAttribute("tabindex")) main.setAttribute("tabindex", "-1");
      main.focus({ preventScroll: true });
    };
    M.factorBanner.banner(factorSession, security, toPage).then((b) => {
      if (seq !== factorSeq) return;
      const old = main.querySelector(".factor-banner");
      // Kept current while it stands: a change made elsewhere ends it on this page too.
      const watch = (box) => M.factorBanner.keep(box, () => main.contains(box), () => renderFactorBanner(ctx));
      // The same sentence for the same session: the one standing stays, and with it the
      // reader's focus (review of #1716).
      if (old && b && old.factorKey === b.factorKey) { watch(old); return; }
      const focused = old && document.activeElement && old.contains(document.activeElement) ? document.activeElement.tagName : null;
      if (old) main.removeChild(old);
      M.factorBanner.keep(null);
      if (!b) { if (focused) toPage(); return; }
      const signin = main.querySelector(".signin-banner");
      main.insertBefore(b, signin ? signin.nextSibling : main.firstChild);
      // A changed sentence: the focus moves to the same control in the new one.
      const same = focused && b.querySelector(focused === "A" ? "a" : "button");
      if (same) same.focus();
      watch(b);
    });
  }
  // The two banners' reads, started before the page's view runs (tsk-qw08c8ds214g): they do not
  // depend on the page, and after the view they waited on all of its reads (the board's 1.2 s).
  // The banners are still drawn after the view. The sessions' read carries the sessions_rev it
  // began under: a sign-in or an end meanwhile reads them again (renderBanner).
  // countsRead: the page's own counts read, which the page no longer waits for (tsk-hyfqc0sp2bvc).
  // While `sessions_rev` is unknown (the first drawing), the sessions are read once that read
  // answered, under the rev it brought: read before it, they were read again for that rev (22c5 at
  // #1582). The banner is drawn after the view, which rarely answers before the counts.
  function startBannerReads(ctx, countsRead) {
    if (!ctx.me || ctx.me.kind !== "human") return null;
    if (M.factorBanner) M.factorBanner.warm(factorSession, /^\/account\/security(?:\/|$)/.test(M.route.current().path));
    if (!M.sessions) return null;
    const rev = sessionsRev();
    if (rev === null && countsRead) {
      const early = { rev: undefined, known: null, reading: null };
      early.known = countsRead.then(() => { early.rev = sessionsRev(); });
      early.reading = early.known.then(() => M.sessions.bannerSessions());
      early.reading.catch(() => {});
      return early;
    }
    const reading = M.sessions.bannerSessions();
    reading.catch(() => {});
    return { rev, reading };
  }
  // early: what startBannerReads() began for this render; without it, or with sessions_rev moved
  // since, the sessions are read now.
  function renderBanner(ctx, early) {
    if (!M.sessions || !ctx.me || ctx.me.kind !== "human") return; // a human's sessions only
    const main = document.getElementById("main");
    const seq = ++bannerSeq;
    bannerFor = sessionsRev();
    bannerWaits = null;
    let reading = null;
    if (early && early.rev === undefined) {
      // The early read waits for the page's counts: the banner stands on the rev those bring.
      reading = early.reading;
      bannerWaits = early;
      early.known.then(() => { if (bannerWaits === early) { bannerFor = early.rev; bannerWaits = null; } });
    } else if (early && early.rev === bannerFor) reading = early.reading;
    const drop = () => { const old = main.querySelector(".signin-banner"); if (old) main.removeChild(old); };
    M.sessions.banner(ctx, () => render(), reading).then((b) => {
      if (seq !== bannerSeq) return;
      drop();
      bannerShown = !!b;
      if (b) main.insertBefore(b, main.firstChild);
    });
  }

  // The tab title without its count, the drawing that set it, and a failed notifications read to say.
  let baseTitle = "Maity";
  let titled = 0;
  let notifyError = null;

  // Browser notifications run across renders, once per page; the account's
  // wish is read once and again when the account view changes it.
  async function startBrowserNotifications(ctx) {
    if (M.notify.running() || !("Notification" in window) || window.Notification.permission !== "granted") return;
    try {
      const settings = M.notify.state.settings || (M.notify.state.settings = await M.api.get("/me/notification-settings"));
      M.notify.startBrowser(ctx, settings);
    } catch (err) {
      notifyError = err;
    }
  }

  // A drawing, and the end of its boot's bundle on every way out (review of #1672): a failure
  // page, the second factor's step, the setup, a window's full page, a visitor's page and a pending
  // account all return early; their parts end with the drawing, not 15 s later.
  async function render(how) {
    const boot = { primed: null };
    try {
      return await drawing(how, boot);
    } finally {
      if (boot.primed) M.api.unprime(boot.primed);
    }
  }

  async function drawing(how, boot) {
    const seq = ++renderSeq;
    const wrote = writes;
    const reuse = how === SWITCH && !sessionEnded && takeable(kept) ? kept : null;
    if (how !== SWITCH) kept = null;
    enrolling = false;
    stopTimers();
    const main = document.getElementById("main");
    // The view being left stays on screen until the next one is drawn, but
    // takes no click or key any more: an action there (a Revoke) would be
    // answered into a view that is gone, while the new one shows what it read
    // before. Every way out of render() replaces main or renders again.
    // The hub's own page in <main> (§16.9) counts for this first drawing only. A page in the
    // dashboard's design stands and stays usable meanwhile; any other stays hidden (css/app.css,
    // `.hub-page`) until it is replaced or 3 s pass. Either is what stands if its data cannot be read.
    const hubPage = !!(main.hasAttribute && main.hasAttribute("data-public-page"));
    if (hubPage) main.removeAttribute("data-public-page");
    // Busy too, for a screen reader; the bar it shows is in css/app.css.
    else Array.from(main.childNodes).forEach((n) => { if (n.setAttribute) { n.setAttribute("inert", ""); n.setAttribute("aria-busy", "true"); } });
    // The frame of the pages without a session (js/site-chrome.js) stands wherever the sign-in
    // or the registration is drawn signed out: /login, /register, the root after a sign-out, an
    // address of the app without a session. Kept meanwhile while no session is known, so a page
    // drawn again in it does not lose it in between; every view below that is not the sign-in
    // leaves it itself (the invitation, the mail's second step, a public page, the maintenance
    // page, a failed page, every signed-in drawing).
    if (M.api.session()) M.siteChrome.leave();
    let where = { scope: "unknown" };
    // The path `where` was parsed from: a click while this drawing waits moves the address on, and
    // the newer drawing answers it; this one reads the page of its own address, if any (tsk-25x1t18ergxz).
    let wherePath = null;
    let ctx;
    let keptSlug = null;
    // The page's own counts read (below): it answers with its failure, or null.
    let countsRead = null;
    // The invitation's token is in its path: no referrer before this drawing asks anything
    // (GET /maintenance below), also when the tab came here from another view, whose shell had
    // no header for it, and while a maintenance window stands (§16.13).
    // The first segment is decoded on its own, as parseRoute() decodes it, so /%69nvite/<token> is an
    // invitation here too (#1574 review); a token with a broken escape, which parseRoute() refuses
    // as a whole, still gets the policy (web roll-up 3, nte-2e1kq5r85vaj).
    const rawParts = M.route.current().path.split("/").filter(Boolean);
    let firstWord = rawParts[0] || "";
    try { firstWord = decodeURIComponent(firstWord); } catch { /* a broken first segment is no invitation */ }
    if (M.invite && firstWord === "invite" && rawParts.length > 1) M.invite.noReferrer();
    await M.i18n.ready;
    // The product line after <main> (§16.13), in the language this view is drawn in; i18n
    // draws it again when the session's language arrives. Not under a stored public page
    // the hub put into <main> (§16.13, "Where it is"), which stands for this view.
    // Through the frame: a drawing without a known session holds the line back until the view
    // decides, the frame's footer standing in its place (req-5k1gvfsmcg9k), every other view
    // letting it go when it leaves the frame.
    M.siteChrome.line(!hubPage, !M.api.session());
    // §16.12: the window as the hub has it, read at most once a minute; while it runs, the
    // full page stands instead of the view (heldPage), the sign-in and its step excepted.
    M.maintenance.drawing();
    // A newer dashboard deployed under this page (js/new-version.js): its band follows the language.
    if (M.newVersion) M.newVersion.draw();
    // The window and the session are read together (tsk-y8gkq1kvt63c): they were two round trips
    // one after the other. Their answers are handled in the old order, the window first. /me still
    // waits for the session: asked before it, /me fails by design for a session that owes the
    // second factor and for a session cookie that outlived its session.
    // Not for the invitation and registration pages, which read the session themselves (review
    // of #1524): an early read there was one more, and its late answer could still set a language.
    let firstWhere = null;
    try { firstWhere = parseRoute(); } catch { /* the drawing below says why */ }
    const first = firstWhere ? firstWhere.scope : null;
    const ownRead = (first === "invite" && M.invite) || (first === "register" && M.register) || (first === "reset" && M.passwordReset);
    // The three waves (the window and the session, then /me, then the project's head, project and
    // members) come in one GET /bootstrap (§5.4, tsk-j591fzgnmspf): the reads below take their
    // answers from its parts, in the same order and with the same handling; an older hub's 404
    // leaves them to their own routes. They end once the context is read (below), at the latest
    // when the drawing returns (render), and serve no read once a newer drawing has started.
    const primed = reuse || ownRead ? null : M.api.prime(first === "project" ? firstWhere.slug : null, () => seq === renderSeq);
    boot.primed = primed;
    const early = reuse || ownRead ? null : M.api.get("/auth/session");
    if (early) early.catch(() => {});
    // The notifications head (§18.2) beside /bootstrap, not after it (tsk-zf3wd9t5gjab): the
    // context waits for it below, so asked there it came one round trip after the bundle. It is
    // not a part of the bundle (§5.4 stays as it is). Asked before the session is known, it is
    // quiet: a visitor's 401 and a 403 of a session that owes the second factor or its setup tell
    // the page nothing and are dropped where the drawing never reaches the context; so is a 503 of
    // a running window, which the drawing learns from /maintenance, /bootstrap and /me instead.
    const bootHead = reuse || ownRead || headless(first, firstWhere) ? null : M.notify.read({ quiet: true });
    if (bootHead) bootHead.catch(() => {});
    await M.maintenance.fresh();
    if (seq !== renderSeq) return;
    try {
      where = parseRoute();
      wherePath = M.route.current().path;
      const held = M.maintenance.running();
      // The reset reads no session: it ends every one and signs nobody in (§2.10).
      if (where.scope === "reset" && M.passwordReset && !held) { await M.passwordReset.page(main, document.getElementById("header")); return; }
      // Any other drawing ends the reset's kept link (js/password-reset.js), before any page
      // returns early: the invitation, registration, a maintenance window's page, the rest.
      if (M.passwordReset) M.passwordReset.leave();
      if (where.scope === "invite" && M.invite && !held) { M.siteChrome.leave(); await M.invite.page(main, document.getElementById("header"), where.token); return; }
      if (where.scope === "register" && M.register && !held) { await M.register.page(main, document.getElementById("header"), routeNext()); return; }
      let session;
      try {
        session = reuse ? reuse.session : await (early || M.api.get("/auth/session"));
        factorSession = session && session.session_id || null;
      } catch (err) {
        // The mail's second-factor link in a browser without the session it was sent for (§2.8.8).
        if (err.status === 401 && M.secondFactor && M.secondFactor.isMailLink()) { M.siteChrome.leave(); renderStepElsewhere(main, false); return; }
        // Without a session the login page; the landing page at the root
        // is the hub's own static page (§16.7), never drawn here.
        if (err.status === 401) {
          // §16.12: while a window runs a visitor gets the full page, with the way to the
          // sign-in, which stays open so the instance admin can end the window.
          if (M.maintenance.running()) {
            if (seq !== renderSeq) return;
            if (where.scope === "login") { M.maintenance.aware(); renderLogin(main); return; }
            M.siteChrome.leave();
            M.maintenance.fullPage(main, document.getElementById("header"), { brand: brandTitle(false), tools: themeMenu(), signIn: true });
            return;
          }
          // A public page of this address, read-only (§16.9), in the landing's frame as the
          // sign-in is (js/visitor.js); otherwise the login. A drawing overtaken while it read the
          // session asks for no page: a click during the first drawing went elsewhere.
          if (seq !== renderSeq) return;
          // The address confirmation's link signed out (req-jtr733a4gr5p, (2)): to the login page,
          // which leads back to it with its token once signed in (js/unconfirmed.js).
          if (where.scope === "confirm-address" && M.unconfirmed) { M.unconfirmed.toSignIn(); renderLogin(main); return; }
          const shown = M.visitor ? await M.visitor.page(main, document.getElementById("header"), where, wherePath, { signedIn: false, brand: brandTitle(false), tools: themeMenu(), live: () => seq === renderSeq }) : false;
          if (shown) return;
          // The hub's own page in <main> stands when its data could not be read. A dashboard
          // route asks for the sign-in; an address that shows a visitor nothing says so
          // (js/not-found.js), with the sign-in one link away, but only where the hub said it
          // has no page: a read that failed otherwise (null) keeps the sign-in.
          if (seq === renderSeq && !hubPage) {
            if (M.notFound && shown === false && showsVisitorNothing(where)) {
              M.notFound.page(main, document.getElementById("header"), wherePath, h("div", { class: "bar" }, brandTitle(false, "div"), themeMenu()));
            } else renderLogin(main);
          }
          return;
        }
        throw err;
      }
      // A new session after a sign-out or an ended one: what the old one still gets back (a late
      // 401) ends nothing, and one that ends now is told again — the second step included.
      if (sessionEnded) { sessionEnded = false; M.sessionEpoch = (M.sessionEpoch || 0) + 1; }
      // Signed in, no page is in the frame: the second step, the setup and every view. A drawing
      // overtaken while it read the session leaves nothing, or it would take the newer one's frame.
      if (seq !== renderSeq) return;
      M.siteChrome.leave();
      // A session that owes the second factor reaches nothing else (§2.8.2): its step.
      if (session && session.second_factor === "required" && M.secondFactor) { if (M.maintenance.running()) M.maintenance.aware(); renderStep(main, session); return; }
      // So does one that must set the factor up first (§2.8.5): the setup is its page.
      if (session && session.second_factor === "enrolment_required" && M.security) {
        if (seq !== renderSeq) return;
        if (M.maintenance.running()) M.maintenance.fullPage(main, document.getElementById("header"), { me: null, brand: brandTitle(true), tools: [themeMenu(), maintenanceSignOut()] });
        // The address confirmation's link works there too (§2.8.5, §2.11.4): its page, then the setup.
        else if (where.scope === "confirm-address" && M.unconfirmed) renderEnrolmentConfirm(main);
        // A provider's sign-in that must set the factor up lands at `/` (§2.8.5), the link's token
        // stored for it: the link's page first, which takes it once; every other page the setup.
        else if (M.unconfirmed && M.unconfirmed.waiting()) { M.route.go(M.unconfirmed.LINK, { replace: true, quiet: true }); renderEnrolmentConfirm(main); }
        else renderEnrolment(main);
        return;
      }
      // The link opened where the sign-in is already complete: nothing to post here.
      if (M.secondFactor && M.secondFactor.isMailLink()) { renderStepElsewhere(main, true); return; }
      // The step's own address (where a sign-in link's 303 lands) with the sign-in complete: the start.
      if (M.route.current().path === "/sign-in/second-factor") { M.route.go("/", { replace: true }); return; }
      const me = reuse ? reuse.me : await M.api.get("/me");
      if (seq !== renderSeq) return;
      // A kept /me is no news about a window: GET /maintenance above was read for this drawing.
      if (!reuse && "maintenance" in me) M.maintenance.know(me.maintenance, true);
      if (M.maintenance.running() && heldPage(main, me.member, where)) return;
      // Signed in again after signing out here: the stream may run again.
      M.notify.resume();
      // An account that waits for approval (§2.7.5) sees that, and nothing else.
      if (me.member && me.member.account_status === "pending") {
        // The address confirmation's link (§2.11.4) is confirmed on that page, at the link's
        // address until it is done (js/unconfirmed.js).
        const token = where.scope === "confirm-address" && M.unconfirmed ? M.unconfirmed.takeToken() : null;
        // Its one page has its own address (§16.11): /account/pending.
        if (!token && M.route.current().path !== "/account/pending") M.route.go("/account/pending", { replace: true });
        renderPending(main, me.member, token);
        return;
      }
      // The tab's presence for the mail hold (§18.4); js/presence.js decides whether this page sends it.
      M.presence.start(me);
      if (where.scope === null || where.scope === "login") {
        const next = where.scope === "login" ? routeNext() : null;
        // Signed in already at a login page that leads to the address confirmation's link: on to
        // it with the token in the fragment (js/unconfirmed.js).
        if (next && M.unconfirmed && M.unconfirmed.carry(next)) { render(); return; }
        M.route.go(next || (me.projects.length === 1 ? projectLink(me.projects[0].full_name, "inbox") : "/all"), { replace: true });
        return;
      }
      // A project the reader is no member of. An agent's page (/<owner>/agents/<handle>, no
      // project: `agents` is never a slug) is its public page (§16.9), read-only under the
      // reader's own header, asked first: it touches no member route.
      const stranger = where.scope === "project" && !me.projects.some((p) => p.full_name === where.slug);
      if (stranger && where.slug.split("/")[1] === "agents" && M.visitor) {
        const head = async () => {
          const own = await loadContext({ scope: "all" }, me);
          // The page shown is none of "All projects": nothing there is current.
          own.visiting = true;
          if (seq === renderSeq) renderHeader(own, null);
        };
        if (await M.visitor.page(main, null, where, wherePath, { signedIn: true, head, live: () => seq === renderSeq })) return;
        if (seq !== renderSeq) return;
      }
      // Any other project: its member views, as far as the hub lets an outsider read them (§2.3;
      // the owner, 2026-11-19: no separate view for outsiders, and never the stored public page
      // inside them, not even where the read fails, which says so as any failed page does). A view
      // the tab does not open is the stored public page since 2026-12-25 (`visitsPublic`). The
      // boot's bundle reads a project's parts for members only (§5.4): the outsider's reads go to
      // their own routes.
      const outsider = stranger && where.slug.split("/")[1] !== "agents" && me.member && me.member.kind === "human";
      if (outsider && primed) M.api.unprime(primed);
      // The project's own address is its Overview for an outsider, who has no inbox there. A public
      // page's Report coming back (`?report`) is led on below, as a member's is, to `overview?report`
      // (URLSearchParams would write `report=`).
      const bare = outsider && M.route.current().path.split("/").filter(Boolean).length === 2;
      if (bare && !reportLeadsOn(where, M.route.current().path)) {
        M.route.go(projectLink(where.slug, "overview") + (M.route.current().query.toString() ? "?" + M.route.current().query.toString() : ""), { replace: true });
        return;
      }
      // An earlier address of a project (a rename, a transfer) leads to its current one.
      const moved = await movedTo(where, me, outsider);
      if (seq !== renderSeq) return;
      if (moved) { M.route.go(moved, { replace: true }); return; }
      // A public page's Report signs a reader in and comes back with `?report` (§16.9, §16.8). A member
      // of the project gets their own view at that address, which has no report form there: the
      // project's page and its public views lead to the Overview, whose Report opens (review of #1681).
      // A card's page is the board with its panel, which opens its own.
      // An outsider's member views have no report form at those addresses either (§2.3): theirs too.
      if (reportLeadsOn(where, M.route.current().path) && (outsider || me.projects.some((p) => p.full_name === where.slug))) {
        M.route.go(projectLink(where.slug, "overview") + "?report", { replace: true });
        return;
      }
      // The project's own reads are kept only for a switch inside the same project.
      keptSlug = reuse && reuse.project && where.scope === "project" && reuse.project.slug === where.slug ? where.slug : null;
      // The head this drawing reads: the boot's, asked beside /bootstrap; on a switch the last
      // drawing's while it is fresh (takeable: a drawing that led on to this address), else a new
      // read. The boot's quiet head that met a 401, a 403, an ended session or a window's 503 is
      // asked again the usual way, now that the session is known and no running window held the
      // page: a window that started meanwhile is then told (M.onMaintenance), and its redraw stops
      // at the full page, before any head. Asked again only for the drawing that stands, or for
      // the switch that took it; an overtaken drawing's head is asked by the newer one itself.
      // Another session or member than the last drawing's takes nothing that drawing started.
      const who = whoOf(session);
      if (who !== drawnFor) { lastHead = null; ahead = null; drawnFor = who; }
      let head;
      if (bootHead) {
        const again = (err) => err && (err.status === 401 || err.status === 403 || err.code === "aborted" || err.code === "maintenance");
        head = shared(bootHead.catch((err) => (again(err) && (seq === renderSeq || head.taken) ? M.notify.read() : Promise.reject(err))));
      } else if (reuse && takeable(lastHead)) { head = lastHead; head.taken = true; }
      else head = shared(M.notify.read());
      lastHead = head;
      // Notifications never stop the page, and hold up only the inbox's list (below): the head
      // runs beside the page's reads, the page draws with the counts M.notify has so far (until
      // the first read, /me's), and the header follows when the head answers (tsk-hyfqc0sp2bvc).
      // A failed head is said in the notice (watch), and the counts stay as they were.
      countsRead = head.answer.then(() => null, (err) => err);
      // Settings → Mine's own read beside the context, not after it (tsk-zf3wd9t5gjab).
      const minePath = mineAhead(where, me);
      if (minePath) aheadRead(minePath, reuse);
      ctx = await loadContext(where, me, keptSlug ? reuse.project : null, outsider);
      // The boot's reads are done: a part nobody asked for (a window read a minute ago) is dropped.
      if (primed) M.api.unprime(primed);
      // At /explore the Explore tab is open, also when the address was opened by a reload or a link;
      // not by a drawing a newer one overtook (its × may have closed the tab meanwhile).
      if (where.scope === "explore" && seq === renderSeq) M.tabs.setExplore(ctx, true);
      ctx.followRoute = (fn) => { if (seq === renderSeq) followingRoute = fn; };
      if (seq !== renderSeq) return;
      // What the next switch may start from: read just now, or kept and read again below; nothing
      // a write of this tab came after.
      if (writes === wrote && !reuse) kept = keepRead({ session, me, project: ctx.keptProject || null }, { ttl: KEPT_MS });
      // A view outside the project lets the project go: only a switch inside it takes it again.
      else if (writes === wrote && kept === reuse) reuse.project = ctx.keptProject || null;
    } catch (err) {
      if (seq !== renderSeq) return;
      // An address that does not parse, or a page that failed, is no reset either.
      if (M.passwordReset) M.passwordReset.leave();
      // The page could not load: the header with the lockup stays, the
      // failure stands where the loader stood, with a way to try again.
      M.siteChrome.leave();
      append(clear(document.getElementById("header")), h("div", { class: "bar" }, brandTitle()));
      append(clear(main), pageFailed(err));
      return;
    }
    if (seq !== renderSeq) return;
    const item = where.scope === "project" ? NAV.find((n) => n.route === where.route) : null;
    renderHeader(ctx, (item && item.current) || where.route);
    // The counts that come after the header was drawn: the header shows them at once, while the
    // view may still be loading. A failed read changed nothing to show (watch says it).
    countsRead.then((err) => { if (!err && seq === renderSeq) renderCounts(ctx); });
    const empty = where.scope === "all" && !ctx.projects.length;
    const scoped = scopeOf(where.scope);
    const known = !!scoped
      || (item && own(M.views, item.view || item.route) && (offered(ctx, item)
        // One chat's own address opens for an outsider in the dashed tab, whose tab is offered only while the
        // member list names their agent from outside: an isolated one it leaves out, and the chat view then
        // finds the chat in the hub's list or says there is none (§9.1; review A2832).
        || (item.route === "chat" && M.trust.outsider(ctx) && ctx.outsideViews === true && !!(where.args && where.args[0]))));
    // A view of the nav the dashed tab does not open, for an outsider whom it shows the public page
    // (`visitsPublic`): drawn below from GET /public/pages, or the Overview where there is none.
    const visiting = !scoped && !known && !empty && !!item && visitsPublic(ctx);
    let viewName = "unknown";
    if (scoped) viewName = where.scope;
    // `section`: a view whose tab stands for another (`current`) keeps its own name here.
    else if (known) viewName = (item && (item.section || item.current)) || where.route;
    else if (visiting) viewName = "public";
    // The account's tabs (Organisations among them) and a project's Settings (Project and Mine)
    // are forms: one reading column (web/context/shell.md).
    const root = h("section", { class: "view view-" + viewName + (["account", "orgs", "settings"].includes(viewName) ? " form-column" : "") });
    const here = () => seq === renderSeq && main.contains(root);
    const bannerReads = startBannerReads(ctx, countsRead);
    // The inbox reads its list after the page's own counts read answered, so that watch's count
    // starts from counts that are no newer than the list: a request that comes between the two is
    // in the list, or a change on the next round, never in neither (4hch at #1582). Its header
    // draws before; every other page does not wait at all, nor does an inbox this member is not
    // offered (an outsider's, which is not found).
    if (known && (where.scope === "all" || where.route === "inbox")) {
      await countsRead;
      if (seq !== renderSeq) return;
    }
    try {
      if (empty) {
        // A personal request (§7) reaches its human without a membership:
        // what waits comes first, the way to a project of one's own after it.
        const waiting = (await M.api.getAll("/requests")).items;
        if (seq !== renderSeq) return;
        if (waiting.length) await M.views.inbox(ctx, root, []);
        const start = h("div", { class: "no-projects" });
        M.views.noProjects(ctx, start);
        append(root, start);
        // Without a project of one's own, one's agents may still be in others'.
        const elsewhere0 = M.observe ? await M.observe.note(ctx) : null;
        if (elsewhere0) append(root, elsewhere0);
      } else if (scoped) {
        await scoped.view(ctx, root, where);
      } else if (known) {
        await M.views[item.view || item.route](ctx, root, where.args);
      } else if (visiting) {
        // What a visitor reads at this address, under the reader's own header with the dashed tab
        // current, as an agent's page is drawn for a signed-in reader (js/visitor.js, signedIn): the
        // header is drawn already, so nothing is left for `head`. A view with no stored page (Inbox,
        // Chat, Settings, …; today Agents too, whose public page is contracted, not built,
        // tsk-vkhf68y3664g) leads to the Overview with the address replaced, as overview/swarm does.
        const shown = await M.visitor.page(root, null, where, wherePath, { signedIn: true, head: () => null, live: () => seq === renderSeq });
        if (seq !== renderSeq) return;
        if (!shown) { M.route.go(projectLink(where.slug, "overview"), { replace: true }); return; }
      } else {
        M.notFound.view(root);
      }
    } catch (err) {
      if (seq !== renderSeq) return;
      append(clear(root), errorBox(err));
    }
    if (seq !== renderSeq) return;
    M.dom.keepImages(main, root);
    append(clear(main), root);
    // A view's own tab rows that scroll sideways (the account's, js/account.js), set up now that
    // they are in the page and have a width: the current tab in sight, the fade on the side with more.
    root.querySelectorAll("nav.account-tabs").forEach((nav) => { showCurrent(nav); scrollCue(nav); });
    renderBanner(ctx, bannerReads);
    renderFactorBanner(ctx);
    // An unconfirmed account's banner (§2.11.4), from the /me this drawing read: at the very top.
    const unconfirmed = M.unconfirmed ? M.unconfirmed.banner(ctx) : null;
    if (unconfirmed) main.insertBefore(unconfirmed, main.firstChild);
    // The first steps (js/first-steps.js): the welcome box or the step bar, right above the view.
    if (M.firstSteps) M.firstSteps.draw(ctx, { scope: where.scope, route: item ? item.route : null }, factorSession, root, here);
    // A page that acts once it is shown (What's new: the newest seen), never for one left meanwhile.
    if (scoped && scoped.shown) scoped.shown(ctx, root, here);
    // Any answer that moves `sessions_rev` builds the banner again, the long-poll's too where
    // it runs (the Notifications page), not only the count round (§2.6.5 "shows at once").
    ctx.onDispose(M.notify.onSessionsRev(() => { if (seq === renderSeq && !bannerWaits && sessionsRev() !== bannerFor) renderBanner(ctx); }));
    // The long-poll's counts, where it runs: an early answer with no item and new counts (a claim
    // request settled, §18.2) moves the pills and the tab title at once, not at the next round.
    ctx.onDispose(M.notify.onCounts(() => { if (seq === renderSeq) renderCounts(ctx); }));
    // Settings → Runners says when the runners changed, as their own route did (runner_ events).
    const runnersTab = known && !!item && item.route === "settings" && (where.args || [])[0] === "runners";
    watch(ctx, where, runnersTab ? { watch: /^runner_/, changed: M.t("nav.runners.changed") } : known ? item : null, main, countsRead, () => seq === renderSeq);
    if (reuse) keepFresh(seq, reuse, keptSlug, keptSlug ? null : ctx.keptProject || null);
    let label = M.t("not_found.title");
    if (empty) label = M.t("view.no_projects");
    else if (scoped) label = scoped.title(where);
    else if (known || visiting) label = item.label + " · " + ctx.project.name;
    baseTitle = label + " · Maity";
    titled = seq;
    document.title = M.notify.title(baseTitle);
    // Browser notifications start once counts are known: the page's read, or an earlier one.
    countsRead.then(() => { if (seq === renderSeq && M.notify.state.counts) startBrowserNotifications(ctx); });
    // The tab's icon is index.html's, Maity's own, on every view: never a project's logo
    // (tsk-zm9q07tmsrc5), which shows in the header, the switcher and on /all instead.
  }

  // The loader as web/index.html has it, for a page that loads again.
  function loading() {
    const seats = [[32, 10], [51, 21], [51, 43], [32, 54], [13, 43], [13, 21]];
    const svg = M.dom.svg("svg", { class: "maity-loader", viewBox: "0 0 64 64", role: "img", "aria-label": M.t("page.loading") },
      seats.map(([cx, cy]) => M.dom.svg("circle", { cx, cy, r: "6" })),
      seats.map(([cx, cy]) => M.dom.svg("rect", { class: "maity-loader-t", x: cx - 6, y: cy - 6, width: "12", height: "12", rx: "3" })));
    return h("p", { class: "page-loading", role: "status" }, svg, " ", M.t("page.loading_maity"));
  }

  // A page that could not load, in plain words for the person (the
  // designer's pass on #433): the mark at rest, what does not work, what to
  // do, the technical reason folded away, and Try again; Sign in again
  // where the session is gone.
  function pageFailed(err) {
    const fixtures = M.api.source === "fixtures";
    const unreachable = !err.status;
    const title = fixtures ? M.t("page.failed.fixtures")
      : unreachable ? M.t("page.failed.unreachable") : M.t("page.failed.other");
    const advice = fixtures ? M.t("page.failed.fixtures_advice")
      : unreachable ? M.t("page.failed.unreachable_advice")
        : M.t("page.failed.other_advice");
    const again = h("button", { type: "button", class: "primary", onclick: () => { append(clear(document.getElementById("main")), loading()); render(); } }, M.t("page.failed.again"));
    const signIn = err.status === 401
      ? h("button", { type: "button", onclick: () => { M.route.go("/login"); } }, M.t("page.failed.sign_in")) : null;
    const mark = (file, theme) => h("img", { class: "page-failed-mark brand-mark " + theme, src: "brand/" + file + M.assetQuery("brand/" + file), alt: "", width: "40", height: "40" });
    const technical = (text) => h("span", { translate: "no" }, text);
    return h("div", { class: "page-failed", role: "alert" },
      mark("maity-mark-small.svg", "brand-light"), mark("maity-mark-small-dark.svg", "brand-dark"),
      h("h2", { class: "page-failed-title" }, title),
      h("p", { class: "muted" }, advice),
      // What the browser or the hub said stays as it is; the catalog's sentence is translated.
      h("details", null, h("summary", null, M.t("page.failed.details")), h("p", { class: "page-failed-reason" },
        [err.status ? technical("HTTP " + err.status + (err.code ? " " + err.code : "")) : M.t("page.failed.no_answer"),
          err.message ? technical(err.message) : null, err.path ? technical(err.path) : null]
          .filter(Boolean).flatMap((part, i) => (i ? [" · ", part] : [part])))),
      h("div", { class: "page-failed-actions" }, signIn, again));
  }

  M.redraw = render;
  // The path of a forge's 16 × 16 mark, for js/product-line.js (§16.13).
  M.forgeMarkPath = (forge) => FORGE_MARKS[forge] || FORGE_MARKS.other;
  M.errorBox = errorBox;
  M.withMembers = withMembers;
  M.logout = logout;
  M.brandTitle = brandTitle;
  M.statusLine = statusLine;
  // For the project's Settings (js/project-settings.js), which loads right after this file.
  M.projectLink = projectLink;
  M.releasedDay = releasedDay;
  M.forgeName = forgeName;
  M.OWN_LINKS = OWN_LINKS;
  M.readNote = readNote;
  M.pagedFeed = pagedFeed;

  // Back, forward, a link of the dashboard, M.route.go: the view follows. Another view starts
  // at the top of the page: the window keeps its scroll over a change of the address, so a
  // long view opened after another one was scrolled down began where that one stood. A card
  // (…/tasks/<id>) is the board with its panel, the same view: the board stays where it was,
  // and so does it when the panel closes. Not either when the view follows the change itself
  // (a chat chosen in /chats) or only the query changed; a place drawn after the view (an
  // anchor, a section of the account, the board as it was left) is scrolled to by that view.
  const viewAt = () => {
    let where;
    try { where = parseRoute(); } catch { return M.route.current().path; }
    if (where.scope !== "project") return M.route.current().path;
    const tab = NAV.find((n) => n.route === where.route);
    const view = (tab && tab.view) || where.route;
    return view === "board" ? "board:" + where.slug : M.route.current().path;
  };
  let drawnView = viewAt();
  M.route.listen(() => {
    const view = viewAt();
    const moved = view !== drawnView;
    drawnView = view;
    if (followingRoute && followingRoute(parseRoute())) return;
    if (moved && window.scrollTo) window.scrollTo(0, 0);
    render(SWITCH);
  });
  window.addEventListener("resize", () => {
    // Without a ResizeObserver the window's resize is the one signal for the tabs' and the views' rows too.
    if (typeof window.ResizeObserver !== "function") document.getElementById("header").querySelectorAll(".switcher-row, .views-row").forEach(fitViews);
    document.getElementById("header").querySelectorAll("nav, .project-state").forEach(updateCue);
    document.querySelectorAll("nav.account-tabs").forEach(updateCue);
  });
  // The fonts load with font-display: swap, so a view can be drawn in the fallback face first.
  // Inter is wider: the current tab, brought into sight before it arrived, could end outside its
  // row (Security at 390 px, tsk-1cs7h9jhww36). Once a face is in, every row that brought its
  // current tab into sight does so again (the header's and the account's), and the cues follow.
  if (document.fonts && document.fonts.addEventListener) {
    document.fonts.addEventListener("loadingdone", () => {
      const header = document.getElementById("header");
      // Inter is wider: the current tab and the block may no longer fit side by side, or fit again.
      header.querySelectorAll(".switcher-row, .views-row").forEach(fitViews);
      header.querySelectorAll("nav").forEach((nav) => { showCurrent(nav); updateCue(nav); });
      header.querySelectorAll(".project-state").forEach(updateCue);
      document.querySelectorAll("nav.account-tabs").forEach((nav) => { showCurrent(nav); updateCue(nav); });
    });
  }
  M.maintenance.onChange(() => render());
  document.addEventListener("DOMContentLoaded", render);
})(window.Maity);
