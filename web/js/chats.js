// Every chat across one's projects (/chats, the header's Chat button),
// laid out as a project's Chat tab (js/chat.js): the list beside the open
// conversation, on a phone the list its own screen. The list merges each
// project's direct and group chats (docs/api.md §9.3, GET /me/conversations),
// in the hub's order (four bands: pinned with unread, quietly pinned,
// unpinned with unread, the rest), each with its project; a human pins one here too.
// Cross-project group chats (docs/api.md §9.5, GET /me/cross-chats) follow
// in a list of their own: they have no project and no pin, and the hub does
// not put them in the four bands. A project conversation opens in place
// (/chats/<owner>/<slug>/<id>) with chat.js's own pane, in its project's
// context; a cross-project one at /chats/cross/<id> (js/cross-chat.js). Agent chats (docs/api.md
// §9.8, GET /me/agent-chats), two agents of two owners read along by both, are a third list, opened
// at /chats/agents/<id> (js/agent-chat.js).
// Going from one chat to another changes the pane alone: the page, the
// list and every project's context stay, and the pane being left stands dimmed until
// the next is drawn.
//
// Live updates hold no events feed of any project: the notifications stream
// (js/notify.js), which the page reads anyway, tells that something changed;
// the list is read again once a burst settles, and the open conversation
// fetches what came after it. Besides, the list is read every 30 seconds as
// a project's is.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear } = M.dom;
  const SETTLE_MS = 400;
  // No project feed here: the notification counts say a chat changed. They
  // are read this often while the view is shown, as the /me round did before
  // it went to 60 seconds (context/refresh.md).
  const NOTICE_MS = 15000;
  const chatLink = (full, id) => "/chats" + (id ? "/" + M.api.projectPath(full) + "/" + encodeURIComponent(id) : "");

  // The merged list. pctxs: full name -> the project's context; opened: what
  // gives the open conversation, a project's {slug: its full name, id} or a cross
  // chat's {cross: id}, or null. Shaped as chat.js's own list.
  function globalList(ctx, pctxs, opened) {
    const P = M.chatParts;
    const me = ctx.me;
    const ul = h("ul", { class: "chat-list" });
    const crossHead = h("h3", { class: "cross-heading" }, M.t("chats.cross_heading"));
    const crossUl = h("ul", { class: "cross-chat-list" });
    // Agent chats (§9.8, js/agent-chat.js): two agents of two owners, a list of their own after the cross chats.
    const agentHead = h("h3", { class: "agent-chats-heading" }, M.t("chats.agents_heading"));
    const agentUl = h("ul", { class: "agent-chat-list" });
    const status = M.statusLine();
    const failed = h("div");
    const crossFailed = h("div");
    const agentFailed = h("div");
    const none = h("p", { class: "muted" }, M.t("chats.none"));
    none.hidden = true;
    // slug -> { chats, groups } as last read. Cross chats stay in the hub's
    // order (newest activity first); they are not folded into the four bands.
    const read = {};
    let crossItems = [];
    let agentItems = [];
    const named = (p) => {
      const found = Object.keys(pctxs).map((slug) => pctxs[slug].memberById && pctxs[slug].memberById[p.member_id]).find(Boolean);
      return found || { id: p.member_id, display_name: p.handle ? "@" + p.handle : p.member_id, kind: p.kind, handle: p.handle };
    };
    // A cross row's links: the chat itself, nothing else (it has no project).
    const crossCtx = {
      me, slug: "cross",
      link: (view, id) => (view === "chat" && id ? "/chats/cross/" + encodeURIComponent(id) : "/chats"),
    };
    function drawCross(currentCross) {
      const focused = document.activeElement && crossUl.contains && crossUl.contains(document.activeElement)
        ? document.activeElement.getAttribute("href") : null;
      const fresh = h("div");
      crossItems.forEach((item) => {
        const others = item.participants.filter((p) => p.member_id !== me.id).map(named);
        const chat = {
          id: item.id, kind: "cross",
          title: item.title || M.fmt.list(others.map((p) => p.display_name)) || M.t("cross.untitled"),
          participants: others, unread: item.unread || 0, mentions: item.mentions_unread || 0,
          closed: !!item.closed_at, last_message_at: item.last_message_at || item.created_at || null,
          last_message: item.last_message || null,
        };
        const li = P.listItem(crossCtx, chat, item.id === currentCross ? item.id : null, null);
        const who = li.querySelector(".conv-sub");
        // Its "closed" is in the who line already (chat.js sublines).
        if (who) append(who, " · ", h("span", { class: "conv-cross" }, M.t("chats.cross_label")));
        append(fresh, li);
      });
      M.dom.keepImages(crossUl, fresh);
      append(clear(crossUl), Array.from(fresh.childNodes));
      crossHead.hidden = crossItems.length === 0;
      if (focused) {
        const again = Array.from(crossUl.querySelectorAll("a.conv")).find((a) => a.getAttribute("href") === focused);
        if (again) again.focus();
      }
    }
    // An agent chat's row: the two agents by their global names, the reader's own first; what waits
    // for the reader (held, review) and an agent not in yet in its who line. Nothing of it is unread
    // for a human (`unread` null, §9.8, "The list").
    const agentCtx = {
      me, slug: "agents",
      link: (view, id) => (view === "chat" && id ? "/chats/agents/" + encodeURIComponent(id) : "/chats"),
    };
    function drawAgents(currentAgent) {
      const focused = document.activeElement && agentUl.contains && agentUl.contains(document.activeElement)
        ? document.activeElement.getAttribute("href") : null;
      const fresh = h("div");
      agentItems.forEach((item) => {
        const ps = (item.participants || []).slice().sort((a, b) => (b.owner_id === me.id) - (a.owner_id === me.id));
        const people = ps.map((p) => ({ id: p.member_id, kind: "agent", handle: p.handle, display_name: M.dom.bareName(p.name || p.handle || p.member_id) }));
        const chat = {
          id: item.id, kind: "agents", title: people.map((p) => p.display_name).join(" · "),
          participants: people, unread: item.unread || 0, mentions: 0,
          closed: !!item.closed_at, last_message_at: item.last_message_at || item.created_at || null, last_message: null,
        };
        const li = P.listItem(agentCtx, chat, item.id === currentAgent ? item.id : null, null);
        const who = li.querySelector(".conv-sub");
        if (who) {
          const extra = [M.t("chats.agents_label")];
          if (item.held) extra.push(M.t("chats.agents_held", { count: item.held }));
          if (item.review) extra.push(M.t("chats.agents_review", { count: item.review }));
          // A closed chat waits for no one: its reason says why it ended.
          if (!item.closed_at && ps.some((p) => p.waiting)) extra.push(M.t("chats.agents_waiting"));
          if (item.closed_at) extra.push(M.agentChat.closedWords(item.closed_reason));
          append(who, extra.map((x) => [" · ", h("span", { class: "conv-agents" }, x)]));
        }
        append(fresh, li);
      });
      M.dom.keepImages(agentUl, fresh);
      append(clear(agentUl), Array.from(fresh.childNodes));
      agentHead.hidden = agentItems.length === 0;
      if (focused) {
        const again = Array.from(agentUl.querySelectorAll("a.conv")).find((a) => a.getAttribute("href") === focused);
        if (again) again.focus();
      }
    }
    const draw = () => {
      const open = opened();
      const currentKey = open && open.slug ? open.slug + "/" + open.id : null;
      // A redraw keeps the keyboard on the same chat's link.
      const focused = document.activeElement && ul.contains && ul.contains(document.activeElement)
        ? document.activeElement.getAttribute("href") : null;
      const fresh = h("div");
      const all = [];
      Object.keys(read).forEach((slug) => read[slug].chats.forEach((chat) => all.push({ slug, chat, key: slug + "/" + chat.id })));
      // The hub's order across projects, never re-sorted (js/chat.js ordered).
      P.ordered(all, (x) => x.chat).forEach((x) => {
        const pctx = pctxs[x.slug];
        const onPin = pctx.me.kind === "human" && P.pinColumn.isShown() ? (chat) => P.togglePin(pctx, chat, status, () => refresh()) : null;
        const li = P.listItem(pctx, x.chat, x.key === currentKey ? x.chat.id : null, onPin);
        const a = li.querySelector("a.conv");
        if (a) a.className += " with-project";
        // Its project as a 14 px mark after the who line, as a message's
        // meta has it (the designer's pass on #429), the name on hover and
        // read out at the row's end.
        const name = pctx.project.name || x.slug;
        const who = a && a.querySelector(".conv-sub");
        if (who) append(who, h("span", { class: "conv-project", title: name }, M.projectMark(x.slug, name, pctx.projects.find((p) => p.full_name === x.slug), "small")));
        if (a) append(a, h("span", { class: "visually-hidden" }, ", ", M.t("chats.in_project", { project: name })));
        append(fresh, li);
      });
      M.dom.keepImages(ul, fresh);
      append(clear(ul), Array.from(fresh.childNodes));
      none.hidden = all.length > 0 || Object.keys(read).length === 0 || crossItems.length > 0 || agentItems.length > 0;
      if (focused) {
        const again = Array.from(ul.querySelectorAll("a.conv")).find((a) => a.getAttribute("href") === focused);
        if (again) again.focus();
      }
      drawCross(open && open.cross && open.cross !== "new" ? open.cross : null);
      drawAgents(open && open.agents && open.agents !== "new" ? open.agents : null);
    };
    // A project's items as the list shows them, with one's own agents
    // that have no conversation yet.
    function take(slug, items) {
      const pctx = pctxs[slug];
      const byAgent = {};
      const groups = [];
      items.forEach((c) => { if (c.kind === "direct") byAgent[c.agent_id] = c; else groups.push(c); });
      // Outside a project, the direct chats the hub lists and only those (§9.1): no row is made up from the
      // member list, read once, leaving an isolated agent out, or not readable once the project is no longer
      // public; the agent is named as the member list does where it can (P.chatAgent; reviews A2831, A2832).
      const mine = pctx.outsider ? P.outsideChats(pctx, byAgent) : pctx.members.filter((m) => m.kind === "agent" && m.owner_id === pctx.me.id);
      read[slug] = { chats: P.chatsOf(pctx, mine, byAgent, groups), groups, items };
    }
    // One read across projects (docs/api.md §9.3, GET /me/conversations).
    async function readOnce() {
      let list;
      try {
        list = await M.api.getAll("/me/conversations?observed=true");
      } catch (err) {
        append(clear(failed), h("p", { class: "send-status failed" }, M.t("chats.read_failed", { reason: err.message })));
        return;
      }
      const bySlug = {};
      list.items.forEach((c, i) => { c.rank = i; const slug = c.project && c.project.full_name; (bySlug[slug] = bySlug[slug] || []).push(c); });
      // A project one is no member of, where an agent of one's own is from outside, lists its direct
      // chat with them (§9.1, "An outsider's agent and its owner"; tsk-0mm651tfss4a): its context is the
      // outsider's reads, made once. Only that chat is taken there; a group chat read along stays on
      // /observe, as before.
      const fresh = Object.keys(bySlug).filter((slug) => slug && !pctxs[slug] && !ctx.projects.some((p) => p.full_name === slug)
        && bySlug[slug].some((c) => c.kind === "direct"));
      await Promise.all(fresh.map((slug) => M.outsiderProjectContext(ctx, slug, chatLink, bySlug[slug].find((c) => c.kind === "direct"))
        .then((x) => { pctxs[slug] = x; }, () => null)));
      Object.keys(pctxs).forEach((slug) => take(slug, (bySlug[slug] || []).filter((c) => !pctxs[slug].outsider || c.kind === "direct")));
      clear(failed);
    }
    // The cross-project chats, a list of their own (docs/api.md §9.5).
    async function readCross() {
      let list;
      try {
        list = await M.api.getAll("/me/cross-chats");
      } catch (err) {
        crossItems = [];
        append(clear(crossFailed), h("p", { class: "send-status failed" }, M.t("chats.cross_failed", { reason: err.message })));
        return;
      }
      crossItems = list.items || [];
      clear(crossFailed);
    }
    // The agent chats, a list of their own (docs/api.md §9.8), closed ones included.
    async function readAgents() {
      let list;
      try {
        list = await M.api.getAll("/me/agent-chats");
      } catch (err) {
        agentItems = [];
        append(clear(agentFailed), h("p", { class: "send-status failed" }, M.t("chats.agents_failed", { reason: err.message })));
        return;
      }
      agentItems = list.items || [];
      clear(agentFailed);
    }
    async function readAll() {
      await readOnce();
      await readCross();
      await readAgents();
      draw();
      status.done();
    }
    // One read of every project at a time; one asked for meanwhile runs once after it.
    let reading = null;
    let again = false;
    const refresh = () => {
      if (reading) { again = true; return reading; }
      reading = readAll().then(() => {
        reading = null;
        if (!again) return null;
        again = false;
        return refresh();
      });
      return reading;
    };
    const el = h("nav", { class: "chat-list-pane", "aria-label": M.t("chats.conversations") },
      // After the Lead's slot, so that on a phone the heading keeps its row and the Lead its place
      // under it at the left edge; only a human pins (§9.3, tsk-4nf344w4c52c). A chat across
      // one's agents (§9.5) comes last, an icon as a project's New group chat is (js/chat.js).
      h("div", { class: "toolbar" }, h("h2", null, M.t("chats.title")), h("span", { class: "chats-lead" }),
        me.kind === "human" ? P.pinColumn.toggle(ctx, () => draw()) : null,
        me.kind === "human" ? P.iconLink("new-cross", "/chats/cross/new", M.t("chats.cross_new"), M.icons.newGroup) : null,
        // Only an owner opens an agent chat (§9.8), with the other agent's global name.
        me.kind === "human" ? P.iconLink("new-agent-chat", "/chats/agents/new", M.t("chats.agents_new"), M.icons.plus) : null),
      h("p", { class: "muted" }, M.t("chats.hint")),
      none, failed, ul, crossHead, crossFailed, crossUl, agentHead, agentFailed, agentUl, status.el);
    const shown = (open) => (open && open.slug && read[open.slug]) || { chats: [], groups: [], items: [] };
    return { el, refresh, draw, groups: () => shown(opened()).groups, conversations: () => shown(opened()).items,
      knows: (x) => (x && x.cross ? x.cross === "new" || crossItems.some((c) => c.id === x.cross)
        : x && x.agents ? x.agents === "new" || agentItems.some((c) => c.id === x.agents)
        : shown(x).chats.some((c) => c.id === x.id)),
      crossItem: (id) => crossItems.find((c) => c.id === id) || null,
      agentItem: (id) => agentItems.find((c) => c.id === id) || null };
  }

  M.views.chats = async function (ctx, root, args) {
    // /chats/cross/<id> is two segments; a project's chat is three, so a
    // namespace whose handle is "cross" still opens as a project chat.
    // /chats/agents/<id> likewise (§9.8).
    const chatAt = (parts = []) => (parts[0] === "cross" && parts.length === 2 && parts[1] ? { cross: parts[1] }
      : parts[0] === "agents" && parts.length === 2 && parts[1] ? { agents: parts[1] }
      : parts[0] && parts[1] && parts[2] ? { slug: parts[0] + "/" + parts[1], id: parts[2] } : null);
    let open = chatAt(args);
    // Each project's context, read once when the view opens; one that fails is said, the rest shown.
    const pctxs = {};
    const unreadable = [];
    await Promise.all(ctx.projects.map((p) => M.projectContext(ctx, p.full_name, chatLink)
      .then((pctx) => { pctxs[p.full_name] = pctx; }, (err) => { unreadable.push(h("p", { class: "send-status failed" }, M.t("chats.project_failed", { project: p.name, reason: err.message }))); })));
    append(root, unreadable);
    // The projects an agent is in, as far as the reader may see: those of
    // the reader's whose member list names it (tsk-p94e7njrmg1p), in the
    // switcher's order. Never a project the reader is not in.
    const projectsOf = (memberId) => ctx.projects
      .filter((p) => pctxs[p.full_name] && pctxs[p.full_name].memberById && pctxs[p.full_name].memberById[memberId])
      .map((p) => ({ slug: p.full_name, name: p.name || p.full_name, view: p }));
    Object.values(pctxs).forEach((x) => { x.projectsOf = projectsOf; });
    const list = globalList(ctx, pctxs, () => open);
    // The pane on screen: its project's context with timers of its own, and the pane's pull(),
    // resync() and close() once the chat has drawn it (handle, below).
    let pane = null;
    let paneSeq = 0;

    // The stream says something changed: the list once it settles, and the
    // open conversation what came after it, as its project's feed would.
    // One update at a time: the pane's reads, the lists and (every 30
    // seconds) the members; whatever is asked for meanwhile is one pass
    // after it, never a second one alongside.
    let running = null;
    let next = null;
    let disposed = false;
    async function update(withMembers) {
      if (withMembers) {
        // Names, presence, a newly joined agent of one's own; the open pane
        // keeps its draft and focus, and draws with them from then on.
        await Promise.all(Object.values(pctxs).map((x) => M.api.getAll(x.base + "/members")
          .then((r) => { M.withMembers(x, r.items); }, () => null)));
      }
      // What is shown read again, then what is new (js/conversation-pane.js). Neither throws: a
      // failure is said on the pane's status line, and the round goes on to the list.
      const onScreen = pane;
      if (onScreen) {
        await onScreen.resync();
        await onScreen.pull();
      }
      await list.refresh();
      if (onScreen && pane === onScreen && onScreen.afterList) onScreen.afterList();
      // The open chat of a project one is no member of left the hub's list (the agent gone, its trust
      // changed): the page is drawn anew, which says so, rather than keeping its pane (review A2831).
      if (!disposed && open && open.slug && pctxs[open.slug] && pctxs[open.slug].outsider && !list.knows(open)) ctx.refresh();
    }
    function run(withMembers) {
      if (disposed) return null;
      if (running) { next = { withMembers: (next && next.withMembers) || withMembers }; return running; }
      running = update(withMembers).finally(() => {
        running = null;
        if (!next || disposed) return;
        const again = next;
        next = null;
        run(again.withMembers);
      });
      return running;
    }
    let settle = null;
    // Only a stream answer with a chat or mention in it, or one that moved the chat counts (§18.2
    // counts.chat, by_project's chat). Each answer, and each counts read every NOTICE_MS, used to read
    // every project's chats and the open conversation again, whatever it was about (tsk-d61rvjm6gteh):
    // an inbox item, a sign-in, a long-poll that only timed out. The rest waits for the round.
    const chatCounts = () => {
      const st = M.notify.state;
      const per = Object.keys(st.byProject || {}).sort().map((k) => [k, (st.byProject[k] || {}).chat || 0]);
      return JSON.stringify([st.counts ? st.counts.chat || 0 : 0, per]);
    };
    let seenCounts = chatCounts();
    const CHATTY = new Set(["chat", "mention"]);
    // A group chat read along as an agent's owner brings no chat item and no count (§9.3, `unread`
    // null for an observer): while one is open, the counts read every NOTICE_MS still nudges, as it did
    // before the counts decided (web roll-up 3, gb8w's post-merge P3 on #1527).
    const readAlong = () => !!open && list.groups().some((g) => g.id === open.id && g.access === "observer");
    const nudge = (items) => {
      const now = chatCounts();
      const countsRead = items === undefined;
      if (now === seenCounts && !(countsRead && readAlong()) && !(items || []).some((x) => x && CHATTY.has(x.kind))) return;
      seenCounts = now;
      window.clearTimeout(settle);
      settle = window.setTimeout(() => run(false), SETTLE_MS);
    };
    const unsubscribe = M.notify.subscribe(nudge);
    ctx.onDispose(() => { disposed = true; window.clearTimeout(settle); unsubscribe(); paneSeq++; if (pane) pane.close(); });
    // Every project's chats each round: none while the tab is hidden.
    ctx.every(M.chatParts.LIST_MS, () => (document.visibilityState === "hidden" ? null : run(true)));
    ctx.every(NOTICE_MS, () => (document.visibilityState === "hidden" ? null : M.notify.read().catch(() => null)));

    const layout = h("div", { class: "chat-layout" }, list.el);
    append(root, layout);
    if (M.leadOnChats) M.leadOnChats(layout.querySelector(".chats-lead"));  // a phone's way to the Lead (js/app.js)
    // What stands beside the list: the view's parts go in together, once they are ready.
    const place = (parts) => {
      layout.className = "chat-layout" + (open ? " open" : "");
      Array.from(layout.childNodes).filter((c) => c !== list.el).forEach((c) => layout.removeChild(c));
      append(layout, parts);
    };
    let fitted = false;
    // The pane chats.js holds: its timers, and the drawn pane's pull, resync and close once the chat
    // returned it (none for a new cross chat, or a chat that is not there: nothing to read then).
    // Chats feeds the pane no events; it drives it with these alone.
    const handle = (timers) => {
      let drawn = null;
      let closed = false;
      return {
        // A pane drawn after its handle was closed (a newer address took over meanwhile) is closed at once.
        drawn: (p) => { drawn = p && typeof p.pull === "function" && typeof p.resync === "function" && typeof p.close === "function" ? p : null; if (drawn && closed) drawn.close(); },
        pull: () => (drawn && !closed ? drawn.pull() : Promise.resolve()),
        resync: () => (drawn && !closed ? drawn.resync() : Promise.resolve()),
        // What a pane draws from the list (an agent chat's counts), once the round has read it.
        afterList: () => { if (drawn && !closed && typeof drawn.afterList === "function") drawn.afterList(); },
        close: () => { closed = true; timers.forEach((t) => window.clearInterval(t)); if (drawn) drawn.close(); },
      };
    };
    // Draws what the address names; a newer one takes over from one still reading.
    async function showPane() {
      const seq = ++paneSeq;
      const stale = () => seq !== paneSeq || disposed;
      list.draw();
      if (pane) pane.close();
      pane = null;
      Array.from(layout.childNodes).filter((c) => c !== list.el).forEach((c) => { c.setAttribute("inert", ""); c.setAttribute("aria-busy", "true"); });
      if (open && (open.cross || open.agents)) {
        const timers = [];
        const sub = {
          me: ctx.me, projects: ctx.projects, pctxs,
          // No feed here: the pane is driven through its handle.
          onEvents: () => {},
          every: (ms, fn) => { if (!stale()) timers.push(window.setInterval(fn, ms)); },
          onDispose: ctx.onDispose, stale, refresh: () => ctx.refresh(),
          // A person in the room links where a project's context would (its Team page, a
          // session): through a project of the reader's that has them, else to Chats.
          link: (view, id, ...rest) => {
            const slug = view !== "chat" && id ? Object.keys(pctxs).find((s) => pctxs[s].memberById && pctxs[s].memberById[id]) : null;
            return slug ? pctxs[slug].link(view, id, ...rest) : "/chats";
          },
        };
        const held = handle(timers);
        pane = held;
        let drawn = false;
        const paneList = Object.assign({}, list, { refresh: (...a) => (drawn ? list.refresh(...a) : Promise.resolve()) });
        const holder = h("div");
        try {
          if (open.cross === "new") await M.crossChat.create(sub, holder);
          else if (open.cross) held.drawn(await M.crossChat.open(sub, holder, paneList, open.cross));
          else if (open.agents === "new") await M.agentChat.create(sub, holder);
          else held.drawn(await M.agentChat.open(sub, holder, paneList, open.agents));
        } catch (err) {
          if (stale()) return false;
          throw err;
        }
        if (stale()) return false;
        place(Array.from(holder.childNodes));
        drawn = true;
        if (!fitted) { fitted = true; M.chatParts.fitToScreen(layout); }
        // What the pane draws from the list (an agent chat's counts) follows this read too, not only a
        // round's (second review of #2911, 3).
        list.refresh().then(() => { if (!stale() && pane === held) held.afterList(); }, () => {});
        return true;
      }
      const pctx = open ? pctxs[open.slug] : null;
      if (!pctx) {
        place(open ? h("p", { class: "error", role: "alert" }, M.t("chats.no_project", { project: open.slug }))
          : h("p", { class: "chat-none muted" }, M.t("chats.pick")));
        return false;
      }
      const timers = [];
      const sub = Object.create(pctx);
      // Not the project context's listeners: no feed here, the pane is driven through its handle.
      sub.onEvents = () => {};
      sub.every = (ms, fn) => { if (!stale()) timers.push(window.setInterval(fn, ms)); };
      sub.stale = stale;
      const held = handle(timers);
      pane = held;
      // The list is read after the pane is drawn, not on its way: nothing waits for it.
      let drawn = false;
      const paneList = Object.assign({}, list, { refresh: (...a) => (drawn ? list.refresh(...a) : Promise.resolve()) });
      const holder = h("div");
      try {
        held.drawn(await M.views.chat(sub, root, [open.id], { list: paneList, holder, stale }));
      } catch (err) {
        if (stale()) return false;
        throw err;
      }
      if (stale()) return false;
      place(Array.from(holder.childNodes));
      drawn = true;
      if (!fitted) { fitted = true; M.chatParts.fitToScreen(layout); }
      list.refresh();
      return true;
    }
    await list.refresh();
    await showPane();
    // Within this view the address changes the pane alone. A project or chat that is
    // not on this page (a group made or an agent joined since the last read, reached by its
    // address), or a failed read, draws the page anew, which reads them or says what is wrong;
    // what a chat already left answers changes nothing, nor does a session that ended,
    // whose own page is up by then.
    ctx.followRoute((where) => {
      if (where.scope !== "chats") return false;
      const next = chatAt(where.args);
      if (next && !list.knows(next)) return false;
      open = next;
      showPane().then((drawn) => (drawn ? M.notify.read() : null)).catch(() => { if (!disposed) ctx.refresh(); });
      return true;
    });
  };

  M.chats = { chatLink };
})(window.Maity);
