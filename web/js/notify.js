// Notifications for the human (docs/api.md §18, stage 1 and the browser
// part): the counts behind the badges and the tab title, the bell with the
// latest items, and browser notifications while a tab is open. Everything
// comes from GET /me/notifications; until it is read the counts are summed
// from /me. Links are built from an item's
// target, never from its url: the dashboard owns its routes.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatAgo } = M.dom;

  const KIND_WORDS = {
    // Only what the human has to react to (docs/api.md §18.1, 2026-10-26): what
    // only informs is on the board, the ticker and the project's feed.
    // Read from the catalog when asked, so a language set later applies.
    get inbox() { return M.t("bell.kind.inbox"); },
    get chat() { return M.t("bell.kind.chat"); },
    get invitation() { return M.t("bell.kind.invitation"); },
    get mention() { return M.t("bell.kind.mention"); },
    get security() { return M.t("bell.kind.security"); },
  };
  // A kind and its count in the bell, as one text per kind.
  const KIND_COUNTS = {
    inbox: (count) => M.t("bell.count.inbox", { count }),
    chat: (count) => M.t("bell.count.chat", { count }),
    mention: (count) => M.t("bell.count.mention", { count }),
    security: (count) => M.t("bell.count.security", { count }),
  };
  // How long a browser long-poll may hold, and how long to stay away after
  // another tab took the long-poll over (§18.2: one per session).
  const WAIT_S = 55;
  const SUPERSEDED_MS = 5 * 60 * 1000;
  // An answer back faster than this with nothing in it (a hub or mock that
  // does not hold) is not asked again at once.
  const QUICK_MS = 1000;
  const PAUSE_MS = 30 * 1000;

  // counts: null until read. sessionsRev: the hub's `sessions_rev` (§18.2), which moves
  // with every sign-in and end; the banner and the "Current sessions" box follow it.
  const state = { counts: null, byProject: {}, settings: null, sessionsRev: null };
  // The counts' answers in the order they were asked (read) or came (the long-poll): `countsAsked`
  // counts every one, `countsApplied` is the one the state stands on.
  let countsAsked = 0;
  let countsApplied = 0;
  // Who follows `sessions_rev` without asking for the long-poll (the banner):
  // told whenever any answer moves it, the count round's or the long-poll's.
  const revWatchers = new Set();
  function knowSessionsRev(rev) {
    if (rev === state.sessionsRev) return;
    state.sessionsRev = rev;
    revWatchers.forEach((fn) => fn());
  }
  function onSessionsRev(fn) {
    revWatchers.add(fn);
    return () => { revWatchers.delete(fn); };
  }
  // Who draws the counts without asking for the long-poll (the header, js/app.js): told when a
  // long-poll's answer moves them, an early one with no item included (§18.2). A counts read
  // (read) tells nobody: its caller draws what it read (refreshCounts).
  const countWatchers = new Set();
  function knowCounts(answer) {
    const was = JSON.stringify([state.counts, state.byProject]);
    state.counts = answer.counts || state.counts;
    state.byProject = answer.by_project || state.byProject;
    if (JSON.stringify([state.counts, state.byProject]) !== was) countWatchers.forEach((fn) => fn());
  }
  function onCounts(fn) {
    countWatchers.add(fn);
    return () => { countWatchers.delete(fn); };
  }

  // The page's address for an item, from its target. Account records lead
  // to the account: a security alert to the sessions, one about forge access
  // (target settings/forge) to Forge access, the settings to the
  // notification settings; a personal request of a project one is no
  // member of, to everything waiting, until the page has the personal
  // inbox (§18.2 names /requests/<id>). A security item of another target
  // goes to the sessions too, where it is confirmed.
  // The kinds of §18.1: an item of any other kind is no notification here.
  const known = (x) => Object.prototype.hasOwnProperty.call(KIND_WORDS, x.kind);
  // Read only on purpose: a security alert by Mark read (§18.3), and an
  // item that asks for an action (a registration to decide, an address to
  // set again) closes with the matter, not by opening it (§18.1).
  // The three open matters of §18.3 (registration_pending, mail_disabled,
  // agents_not_listening), by their targets (registration, settings,
  // agents), read as read only once the matter is closed, never by opening or
  // marking them: the hub ignores their ids. A new abuse report is a personal
  // request to the instance admin (§16.8, §7), listed in the inbox.
  // The restricted-access set's notice (§6.4) points at a project's setting, not at
  // one's own: read by a read mark as any notice.
  const projectSetting = (t) => t.type === "settings" && t.id === "restricted_access";
  const keepsUnread = (x) => x.kind === "security" || (["registration", "settings", "agents"].includes((x.target || {}).type) && !projectSetting(x.target || {}));

  function linkOf(item) {
    const t0 = item.target || {};
    // Forge access added or stopped (§11.4, §18.1): the account's Forge access, not its sessions.
    if (item.kind === "security" && t0.type === "settings" && t0.id === "forge") return "/account/security/forge";
    if (t0.type === "session" || item.kind === "security") return "/account/security/sessions";
    if (t0.type === "settings" && !projectSetting(t0)) return "/account/notifications";
    // Agent instances not listening (agents_not_listening, §5.3): one's agents.
    if (t0.type === "agents") return "/agents";
    // A registration waiting for the instance admin (§16.4): Admin → Registration.
    if (t0.type === "registration") return "/admin/registration";
    const full = item.project && item.project.full_name;
    const t = item.target || {};
    // The direct chat of an outsider's agent with its owner, who is no member (§9.1, the account
    // record `outside_chat`): on Chats, which opens it whether or not the project is still public
    // (js/chats.js), unlike the project's dashed tab, which needs a public project (review A2831).
    if (full && item.project.member === false && t.type === "conversation") return "/chats/" + M.api.projectPath(full) + "/" + encodeURIComponent(t.id);
    if (!full || item.project.member === false) return "/all";
    const base = "/" + M.api.projectPath(full) + "/";
    if (t.type === "conversation") return base + "chat/" + encodeURIComponent(t.id);
    if (t.type === "task") return base + "tasks/" + encodeURIComponent(t.id);
    if (t.type === "request") return base + "inbox/" + encodeURIComponent(t.id);
    // The restricted-access set changed (§6.4): the project's setting, on Settings' Members and
    // agents tab; a member without project:admin is led on to settings/mine, where it is read.
    if (projectSetting(t)) return base + "settings/members";
    return base + "inbox";
  }

  // The counts, per project too (by_project, computed by the hub over
  // every unread item, §18.2), and the head for the long-poll; no items.
  // opts: { quiet } for the boot's head, asked before the session is known (js/app.js).
  // A drawing no longer waits for its read (tsk-hyfqc0sp2bvc), so reads overlap: one that answers
  // after a later one, or after the long-poll, was answered (applied), keeps nothing and tells
  // nobody; the state that stands is newer than its answer.
  async function read(opts) {
    const mine = ++countsAsked;
    const answer = await M.api.get("/me/notifications?limit=0", opts && opts.quiet ? { quiet: true } : undefined);
    if (mine < countsApplied) return state;
    countsApplied = mine;
    state.counts = answer.counts;
    state.byProject = answer.by_project || {};
    if ("sessions_rev" in answer) knowSessionsRev(answer.sessions_rev);
    changed();
    return state;
  }

  // Mentions are the bell's alone (the maintainer, 2026-11-16, tsk-e78jc2jgqhcb): the numbers on the
  // pills and in the tab title are the open requests and unread chats, not the hub's `total`, which
  // adds the mentions (§18.2).
  const badgeCount = (c) => (c.inbox || 0) + (c.chat || 0);

  // What asks for the human in one project of theirs, as the hub counts it.
  function projectCount(p) {
    const c = state.byProject[p.full_name];
    // Once the hub's counts are read, a project it leaves out has nothing that asks: its last count
    // dropped to 0 (a claim request settled), and /me's open_requests may still be the older one.
    if (!c && state.counts) return { requests: 0, chat: 0, total: 0 };
    if (!c) return { requests: p.open_requests || 0, chat: 0, total: p.open_requests || 0 };
    // A project one is no member of: the open asks of one's agents there with trust `outside`, which its
    // dashed tab's Inbox lists (§7, "An outside asker"), and the unread of the direct chat with such an
    // agent; the hub counts exactly these in this entry (§9.1, §18.2), so its Inbox and Chat tabs say them,
    // read as a member's entry is.
    return { requests: c.inbox || 0, chat: c.chat || 0, total: badgeCount(c) };
  }

  // The tab title: "(6) " before it while a request or a chat asks for the human.
  function title(base) {
    const n = state.counts ? badgeCount(state.counts) : 0;
    return (n ? "(" + n + ") " : "") + base;
  }

  // The Chat button: every chat across the projects (/chats), with the
  // unread chat messages the hub counts (counts.chat, §18.2) on it.
  function chatButton(ctx) {
    const n = state.counts ? state.counts.chat || 0 : 0;
    const label = n ? M.t("bell.chat.unread", { count: n }) : M.t("bell.chat");
    return h("a", { class: "bell chat-button", href: "/chats", "aria-label": label, title: label, "aria-current": ctx && ctx.scope === "chats" ? "page" : null },
      M.icons.chat(18), n ? h("span", { class: "count", "aria-hidden": "true" }, String(n)) : null);
  }

  // Why the hub left an alert unread (§18.3 `skipped`), in words.
  const SKIPPED = {
    not_earlier: () => M.t("bell.skipped.not_earlier"),
    not_in_good_standing: () => M.t("bell.skipped.not_in_good_standing"),
  };
  const skippedWhy = (reason) => (Object.hasOwn(SKIPPED, reason) ? SKIPPED[reason]() : reason);

  // The question before "mark all read" takes security alerts along (§18.8):
  // each one with its time and what it is; a sign-in is none of them (§2.6.5).
  function askMarkAll(pinned) {
    const lines = pinned.map((x) => "– " + M.dom.formatTime(x.at) + " · " + x.title);
    return window.confirm(M.t("bell.mark_all.ask", { count: pinned.length }) + "\n\n" + lines.join("\n"));
  }

  // The bell: the unread count on it, the security alerts pinned above the
  // latest items (§18.2), each a link to where it happened, unread ones
  // marked, a filter "unread only", and Mark all read.
  function bell(ctx, onChange) {
    // What is unread on the bell: every kind but the open requests, which
    // the inbox and the switcher show. Security alerts count, and "mark all
    // read" takes them too after the human confirms it (§18.3, §18.8).
    const unreadOf = (c) => Object.keys(KIND_WORDS).filter((k) => k !== "inbox").reduce((n, k) => n + (c[k] || 0), 0);
    let counts = state.counts || {};
    let unread = unreadOf(counts);
    const box = h("div", { class: "bell-box" });
    const list = h("div", { class: "bell-panel", id: "bell-panel", role: "region", "aria-label": M.t("bell.title") });
    list.hidden = true;
    const label = unread ? M.t("bell.unread", { count: unread }) : M.t("bell.title");
    const button = h("button", {
      type: "button", class: "bell", "aria-expanded": "false", "aria-controls": "bell-panel", "aria-label": label, title: label,
    }, M.icons.bell(18), unread ? h("span", { class: "count", "aria-hidden": "true" }, String(unread)) : null);
    const status = M.statusLine();
    // An open bell is not drawn anew with the counts (app.js renderBell): a
    // change made in it brings its own count and label up to date.
    function relabel() {
      counts = state.counts || {};
      unread = unreadOf(counts);
      const words = unread ? M.t("bell.unread", { count: unread }) : M.t("bell.title");
      button.setAttribute("aria-label", words);
      button.setAttribute("title", words);
      const shown = button.querySelector(".count");
      if (shown) shown.remove();
      if (unread) button.appendChild(h("span", { class: "count", "aria-hidden": "true" }, String(unread)));
    }
    const close = (refocus) => {
      list.hidden = true;
      button.setAttribute("aria-expanded", "false");
      document.removeEventListener("click", outside, true);
      if (refocus) button.focus();
    };
    function outside(e) { if (!box.contains(e.target)) close(false); }
    let items = [];
    let pinned = [];
    let sessions = [];
    let top = null;
    let unreadOnly = false;
    // A change made in the panel: the counts and the bell again, the panel
    // read again and kept open, the status line saying what happened.
    async function after(words) {
      await onChange();
      relabel();
      await load();
      draw();
      if (words) { status.done(); append(status.el, h("span", { class: "ok" }, words)); }
    }
    async function markAll() {
      // Security alerts are among what it covers: asked first, declined, nothing.
      const withSecurity = pinned.length > 0;
      if (withSecurity && !askMarkAll(pinned)) return;
      status.busy(M.t("bell.marking"));
      let answer;
      try {
        answer = await M.api.post("/me/notifications/read", withSecurity ? { up_to: top, include_security: true } : { up_to: top });
      } catch (err) {
        status.fail(M.t("bell.not_marked"), err);
        return;
      }
      const left = answer.skipped || [];
      if (left.length) {
        // What the hub left, and why (§18.3), stays in the open panel.
        await after(null);
        status.fail((reason) => M.t("bell.skipped", { count: left.length, reason }), {
          message: left.map((x) => {
            const found = pinned.find((y) => y.id === x.id);
            return (found ? found.title : x.id) + ": " + skippedWhy(x.reason);
          }).join("; "),
        });
        return;
      }
      // The bell is drawn again with the new counts; the focus goes to it.
      close(false);
      await onChange();
      const again = document.getElementById("header").querySelector("button.bell");
      if (again) again.focus();
    }
    // One pinned alert, with Mark read where this session may mark it (§18.8);
    // a sign-in is no alert, its "This was me" is on the banner and in
    // Security → Sessions (§2.6.5).
    function pinnedRow(x) {
      const cur = sessions.find((y) => y.current) || null;
      const mark = M.sessions && M.sessions.mayMark(cur, x, null);
      const run = (busy, fn, words) => async () => {
        status.busy(busy);
        try {
          await fn();
        } catch (err) {
          status.fail(M.t("bell.not_marked"), M.sessions.said(err));
          return;
        }
        await after(words);
      };
      return h("li", { class: "unread", "data-alert": x.id },
        h("a", { href: linkOf(x), onclick: () => close(false) }, x.title),
        h("span", { class: "muted" }, " · " + formatAgo(x.at)), " ",
        mark ? h("button", { type: "button", class: "small", "aria-label": M.t("bell.mark_read.label", { what: x.title }),
            onclick: run(M.t("bell.marking"), async () => {
              const answer = await M.api.post("/me/notifications/read", { ids: [x.id] });
              const left = (answer.skipped || []).find((y) => y.id === x.id);
              if (left) throw Object.assign(new Error(skippedWhy(left.reason)), { details: {} });
            }, M.t("bell.marked_read")) }, M.t("bell.mark_read")) : null);
    }
    function draw() {
      const shownPinned = new Set(pinned.map((x) => x.id));
      const listed = items.filter((x) => !shownPinned.has(x.id)); // shown once, in the block
      append(clear(list),
        h("div", { class: "bell-head" }, h("h2", { class: "panel-title" }, M.t("bell.title")),
          top !== null && unread ? h("button", { type: "button", class: "small", onclick: markAll }, M.t("bell.mark_all")) : null),
        h("p", { class: "muted bell-counts" }, Object.keys(KIND_COUNTS).filter((k) => counts[k]).map((k) => KIND_COUNTS[k](counts[k])).join(" · ") || M.t("bell.nothing_new")),
        pinned.length ? h("section", { class: "bell-pinned", "aria-labelledby": "bell-pinned-title" },
          h("h3", { id: "bell-pinned-title", class: "panel-subtitle" }, M.t("bell.pinned")),
          h("p", { class: "hint" }, M.t("bell.security_hint")),
          h("ul", { class: "bell-items" }, pinned.map(pinnedRow))) : null,
        h("p", { class: "bell-filter" }, h("button", {
          type: "button", class: "small", "aria-pressed": unreadOnly ? "true" : "false",
          onclick: async () => {
            unreadOnly = !unreadOnly;
            await load();
            draw();
            const again = list.querySelector(".bell-filter button");
            if (again) again.focus();
          },
        }, M.t("bell.filter.unread"))),
        listed.length
          ? h("ul", { class: "bell-items" }, listed.map((x) => h("li", { class: x.read ? "read" : "unread" },
            h("a", {
              href: linkOf(x),
              onclick: () => {
                close(false);
                // A sign-in or address alert is confirmed only explicitly (§2.6.5,
                // §18.3): opening it to look must not give that session good standing.
                if (!x.read && !keepsUnread(x)) M.api.post("/me/notifications/read", { ids: [x.id] }).then(onChange, () => {});
              },
            }, x.redacted ? M.t("bell.removed") : x.title),
            h("span", { class: "muted" }, " · " + (x.project ? x.project.name + " · " : "") + formatAgo(x.at)),
            x.read ? null : h("span", { class: "visually-hidden" }, " ", M.t("bell.item.unread")))))
          : h("p", { class: "muted" }, unreadOnly ? M.t("bell.none_unread") : M.t("bell.none")),
        h("p", { class: "hint" }, h("a", { href: "/notifications", onclick: () => close(false) }, M.t("bell.all")), " · ",
          h("a", { href: "/account/notifications", onclick: () => close(false) }, M.t("bell.settings"))),
        status.el);
    }
    // The latest 20 are read when the bell opens, the unread ones only with
    // the filter; "mark all read" marks up to that answer's position. The
    // sessions are read only when an alert is pinned, to know where Mark
    // read is offered (§18.8).
    async function load() {
      try {
        const answer = await M.api.get("/me/notifications?limit=20" + (unreadOnly ? "&unread=true" : ""));
        items = (answer.items || []).filter(known);
        pinned = (answer.pinned || []).filter(known);
        top = answer.next_after || null;
        // Every pinned alert is judged against the current session (§18.3).
        sessions = pinned.length
          ? (await M.api.get("/auth/sessions?ended=true").catch(() => ({ items: [] }))).items || [] : [];
      } catch (err) {
        items = [];
        pinned = [];
        top = null;
        status.fail(M.t("bell.read_failed"), err);
      }
    }
    button.addEventListener("click", async () => {
      if (!list.hidden) { close(true); return; }
      await load();
      draw();
      list.hidden = false;
      button.setAttribute("aria-expanded", "true");
      document.addEventListener("click", outside, true);
    });
    // Escape closes it wherever the focus is: on the bell or in the panel.
    const onEscape = (e) => { if (e.key === "Escape" && !list.hidden) { e.preventDefault(); close(true); } };
    button.addEventListener("keydown", onEscape);
    list.addEventListener("keydown", onEscape);
    append(box, button, list);
    return box;
  }

  // ---- browser notifications (§18.8 stage 2) ---------------------------

  let browserLoop = null;
  let browserConfig = null;
  // Held while the page ends its own session on purpose (a password
  // change, signing out): no request of the stream goes out, the held one
  // is cancelled, and a 401 that still comes back is that end, not a fault.
  let halted = false;
  // A resume() while the cancelled loop has not ended yet: that loop starts
  // the next one when it ends. A 401 the hub sends on its own sets nothing.
  let restartWanted = false;
  const watchers = new Set();
  const shown = new Set();
  // items: what a long-poll answer brought (§18.2), for a watcher that only cares for some kinds;
  // none from a counts read.
  const changed = (items) => watchers.forEach((fn) => fn(items));
  const wanted = () => browserConfig || watchers.size;

  // The waiting view and browser pop-ups share one request, even while a
  // navigation or a settings change happens during an outstanding long-poll.
  function ensureLoop() {
    if (halted || browserLoop || !wanted()) return;
    const loop = { timer: null, wake: null, reset: false, abort: null };
    browserLoop = loop;
    let after = null;
    const pause = (ms) => new Promise((done) => {
      loop.wake = done;
      loop.timer = window.setTimeout(() => { loop.wake = null; done(); }, ms);
    });
    (async () => {
      while (!halted && wanted()) {
        // A resume() that came while this loop was only pausing: it serves it.
        restartWanted = false;
        const asked = Date.now();
        let answer;
        try {
          if (loop.reset) { after = null; loop.reset = false; }
          if (after === null) {
            const head = await M.api.get("/me/notifications?limit=0");
            after = head.next_after;
            countsApplied = ++countsAsked;
            knowCounts(head);
            if ("sessions_rev" in head) knowSessionsRev(head.sessions_rev);
          }
          if (!wanted() || halted) break;
          const cancel = typeof AbortController === "function" ? new AbortController() : null;
          loop.abort = cancel ? () => cancel.abort() : null;
          answer = await M.api.get("/me/notifications?after=" + encodeURIComponent(after) + "&wait=" + WAIT_S + "&limit=50",
            cancel ? { signal: cancel.signal } : undefined);
          loop.abort = null;
        } catch (err) {
          loop.abort = null;
          // Cancelled on purpose, or the session this page ended itself: the stream stops.
          if (halted || err.code === "aborted") break;
          // The session is gone (signed out elsewhere, revoked): the next render
          // shows sign-in; knocking on would only collect more 401s.
          if (err.status === 401) break;
          if (err.code === "invalid" && err.details && err.details.fields && err.details.fields.after === "position") {
            after = null;
            changed();
          }
          if (wanted()) await pause(PAUSE_MS);
          continue;
        }
        if (!wanted()) break;
        if (loop.reset) continue; // A settings/session change discarded this answer.
        if (answer.superseded) { await pause(SUPERSEDED_MS); after = null; continue; }
        const items = answer.items || [];
        if (answer.next_after) after = answer.next_after;
        countsApplied = ++countsAsked;
        knowCounts(answer);
        if ("sessions_rev" in answer) knowSessionsRev(answer.sessions_rev);
        // Refresh the snapshot, including removals/read flags; never insert a
        // long-poll item into a request form or assume its count is complete.
        changed(items);
        const config = browserConfig;
        if (config && !loop.reset) items.forEach((x) => {
          const b = config.settings.browser;
          if (x.read || shown.has(x.id) || !known(x) || !b.kinds[x.kind]) return;
          if (x.actor && x.actor.member_id === config.ctx.me.id) return;
          shown.add(x.id);
          const note = new window.Notification(x.redacted ? "Maity" : x.title, {
            tag: x.id,
            body: x.project ? x.project.name : "",
          });
          note.onclick = () => { window.focus(); M.route.go(linkOf(x)); note.close(); };
        });
        if (!items.length && Date.now() - asked < QUICK_MS && wanted()) await pause(PAUSE_MS);
      }
    })().finally(() => {
      if (browserLoop === loop) browserLoop = null;
      if (restartWanted && !halted) { restartWanted = false; ensureLoop(); }
    });
  }

  function wakeLoop() {
    if (!browserLoop || !browserLoop.wake) return;
    window.clearTimeout(browserLoop.timer);
    const wake = browserLoop.wake;
    browserLoop.wake = null;
    wake();
  }

  function startBrowser(ctx, settings) {
    const b = settings && settings.browser;
    browserConfig = b && b.enabled && ("Notification" in window) && window.Notification.permission === "granted"
      ? { ctx, settings } : null;
    if (browserLoop) browserLoop.reset = true;
    wakeLoop();
    ensureLoop();
  }

  // Before the page ends its session on purpose; resume() after, when it
  // still has one (a password change keeps this session, js/account.js).
  function halt() {
    halted = true;
    restartWanted = false;
    const loop = browserLoop;
    if (loop) {
      loop.reset = true;
      if (loop.abort) loop.abort();
    }
    wakeLoop();
  }
  function resume() {
    halted = false;
    if (browserLoop) restartWanted = true;
    else ensureLoop();
  }

  function stopBrowser() {
    browserConfig = null;
    wakeLoop();
  }

  function subscribe(fn) {
    if (!wanted() && browserLoop) browserLoop.reset = true;
    watchers.add(fn);
    wakeLoop();
    ensureLoop();
    return () => { watchers.delete(fn); wakeLoop(); };
  }

  M.notify = { known, keepsUnread, skippedWhy, state, read, projectCount, badgeCount, title, bell, chatButton, linkOf, startBrowser, stopBrowser, halt, resume, running: () => !!browserConfig && !!browserLoop, subscribe, changed, onSessionsRev, onCounts, KIND_WORDS };
})(window.Maity);
