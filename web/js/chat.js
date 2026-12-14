// (5) Chat: direct conversations with the agents the human owns, and
// group chats (docs/api.md §9.2, js/group-chat.js). The conversations are
// listed beside the open one (presence, last message, unread), so
// switching is one click; on a phone the list is its own screen. Messages are events the agent picks up with wait or resume
// (docs/api.md §9); a chat event of a conversation in the project's feed
// fetches its new messages and re-reads the list. No event says that a
// message reached the agent's session, so while one of the human's
// messages is not picked up yet, the next event of that agent, or the
// window getting the focus back, re-reads the messages for their
// delivered_at. The inbox stays the primary surface.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatTime, formatAgo } = M.dom;

  // Presence emits no event (docs/api.md §5.3): the list re-reads it.
  const LIST_MS = 30000;
  // The global chat's "read what is shown again" (js/chats.js), in place of
  // the project feed's events it does not hold.
  const RESYNC = "chat_resync";
  const PRESENCE_LABELS = {
    online: () => M.t("chat.presence.online"), away: () => M.t("chat.presence.away"),
    offline: () => M.t("chat.presence.offline"), paused: () => M.t("chat.presence.paused"),
  };
  const presenceWord = (presence) => (Object.hasOwn(PRESENCE_LABELS, presence) ? PRESENCE_LABELS[presence]() : presence);

  // Unsent text per conversation ("<full name>/<agent id>"), kept while the
  // human switches between them in this tab; never stored or sent.
  const drafts = new Map();
  // The instance a chat sends to, per conversation, for this tab only
  // (§9.1 to_instance); absent: the whole team, by its wake rule.
  const targets = new Map();
  // Signing out ends them; the next human in this tab starts empty.
  M.clearChatDrafts = () => { drafts.clear(); targets.clear(); };
  // A reload loses them (js/new-version.js): one that is not blank asks first, in whichever chat
  // of this tab it was typed. The group chats keep theirs here too (M.chatParts.drafts).
  if (M.newVersion) M.newVersion.holds("chat-drafts", () => Array.from(drafts.values()).some((d) => typeof d === "string" && d.trim() !== ""));

  // The agent of a direct chat the hub lists to an owner outside the project (§9.1): as the member list
  // names it where it does, else from the chat's own item, so the chat stays listed and open while the
  // member list leaves the agent out (isolated) or cannot be read (the project no longer public). Such an
  // agent is put into the context's member index, so its name reads there too (reviews A2831, A2832).
  function chatAgent(ctx, c) {
    const id = c.agent_id;
    const known = (ctx.memberById || {})[id];
    if (known) return known;
    const p = (c.participants || []).find((x) => x && x.member_id === id) || {};
    const made = { id, kind: "agent", handle: p.handle, display_name: p.display_name || c.title || p.handle || id, owner_id: ctx.me.id, trust: "outside" };
    if (ctx.memberById) ctx.memberById[id] = made;
    return made;
  }
  const outsideChats = (ctx, byAgent) => Object.values(byAgent).map((c) => chatAgent(ctx, c));

  // A chat as the list shows it: one per owned agent (§9.1), and the group
  // chats the hub lists (§9.3); a chat's kind comes from the hub, never from
  // the shape of its id.
  function chatsOf(ctx, mine, byAgent, groups) {
    const direct = mine.map((m) => {
      const c = byAgent[m.id] || {};
      return { id: m.id, kind: "direct", title: m.display_name, participants: [m], unread: c.unread || 0,
        last_message_at: c.last_message_at || null, last_message: c.last_message || null, pinned: !!c.pinned, rank: c.rank };
    });
    const byId = ctx.memberById || {};
    const member = (p) => byId[p.member_id] || { id: p.member_id, display_name: "@" + p.handle, kind: p.kind };
    return direct.concat(groups.map((g) => {
      const people = g.participants.map(member).filter((x) => x.id !== ctx.me.id);
      return { id: g.id, kind: "group", title: g.title || M.fmt.list(people.map((x) => x.display_name)) || M.t("chat.group.untitled"),
        participants: people, unread: g.unread || 0, mentions: g.mentions_unread || 0, access: g.access, closed: !!g.closed_at,
        last_message_at: g.last_message_at || g.created_at || null, last_message: g.last_message || null, pinned: !!g.pinned, rank: g.rank };
    }));
  }

  // In the hub's order (§9.3: four bands, pinned with unread, quietly pinned,
  // unpinned with unread, the rest; `rank` its position in the list read),
  // which the dashboard never re-sorts; one's own agents without a
  // conversation yet after them, by title. `chatOf` gives an entry's chat where the entries
  // carry more (js/chats.js: one across projects, `rank` its place in GET /me/conversations).
  function ordered(entries, chatOf = (c) => c) {
    const ranked = (x) => typeof chatOf(x).rank === "number";
    return entries.slice().sort((a, b) => (ranked(a) && ranked(b) ? chatOf(a).rank - chatOf(b).rank
      : ranked(a) ? -1 : ranked(b) ? 1 : chatOf(a).title.localeCompare(chatOf(b).title)));
  }

  // A pin's refusal (§9.3), in words.
  const pinSaid = (err) => ((M.dom.invalidFields(err) || {}).pin === "too_many"
    ? { message: M.t("pin.too_many") } : err);

  // Pins or unpins a chat (§9.3, human only), then onDone() re-reads the list for the hub's order.
  async function togglePin(ctx, chat, status, onDone) {
    const path = ctx.base + "/conversations/" + encodeURIComponent(chat.id) + "/pin";
    try {
      await (chat.pinned ? M.api.del(path) : M.api.put(path));
    } catch (err) {
      status.fail(chat.pinned ? M.t("pin.not_unpinned") : M.t("pin.not_pinned"), pinSaid(err));
      return;
    }
    status.done();
    onDone();
  }

  // Whether the chat lists show the pin buttons (tsk-4nf344w4c52c): a mode for managing pins, as
  // the maintainer uses it, so hidden on every load and stored nowhere; the toggle shows them for
  // this page until it is pressed again or the page is reloaded. A pinned chat keeps its mark
  // either way. The lists ask isShown(), so a stored choice could take its place in one spot.
  const pinColumn = {
    on: false,
    isShown() { return pinColumn.on; },
    // The toggle in a list's heading row; onChange() draws the list again.
    toggle(ctx, onChange) {
      const btn = h("button", { type: "button", class: "icon-button pin-column-toggle", "aria-pressed": String(pinColumn.isShown()),
        "aria-label": M.t("pin.column"), title: M.t("pin.column") }, h("span", { "aria-hidden": "true" }, "📌"));
      btn.addEventListener("click", () => {
        const next = !pinColumn.isShown();
        pinColumn.on = next;
        btn.setAttribute("aria-pressed", String(next));
        onChange();
      });
      return btn;
    },
  };

  // Up to three participants' pictures (js/avatar.js); with one, its
  // presence as a dot.
  function avatars(chat) {
    const shown = chat.participants.slice(0, 3);
    return h("span", { class: "avatars", "aria-hidden": "true" },
      shown.map((m) => M.avatar(m, 32)),
      // No dot where presence is unknown: an outsider reads none (§2.3; review A2832).
      chat.participants.length === 1 && chat.participants[0].presence ? h("span", { class: "dot " + chat.participants[0].presence }) : null);
  }

  // Under the title: who it is — for a direct chat the agent's handle and
  // harness, which tell apart names that share their owner's prefix; for a
  // group its people — then an unsent draft, else the last message
  // (`last_message`, null in a chat with none yet), else nothing. Presence is the dot
  // (and its words for a screen reader), not a line of its own. The open
  // chat's own draft is in its composer, not repeated here.
  // A cross-project chat (§9.5, js/chats.js) is a room like a group, with one agent left too.
  function sublines(ctx, chat, current) {
    const one = chat.participants.length === 1 ? chat.participants[0] : null;
    const room = chat.kind === "group" || chat.kind === "cross";
    const who = chat.kind === "group"
      ? [chat.access === "observer" ? M.t("chat.who.observer") : null, chat.closed ? M.t("chat.who.closed") : null, M.t("chat.who.group", { names: M.fmt.list(chat.participants.map((m) => m.display_name)) })].filter(Boolean).join(" · ")
      : chat.kind === "cross"
      ? [chat.closed ? M.t("chat.who.closed") : null, M.fmt.list(chat.participants.map((m) => m.display_name))].filter(Boolean).join(" · ")
      : one
      ? [one.kind === "human" ? M.t("chat.who.human") : M.t("chat.who.agent"), one.handle ? "@" + M.dom.handleOf(ctx, one) : null, one.harness || null].filter(Boolean).join(" · ")
      : M.fmt.list(chat.participants.map((m) => m.display_name));
    const presence = !room && one ? presenceWord(one.presence) || null : null;
    const draft = current ? null : drafts.get(ctx.slug + "/" + chat.id);
    const last = chat.last_message;
    let line = null;
    if (draft) line = M.t("chat.line.draft", { text: draft });
    else if (last && last.redacted) line = M.t("chat.line.removed");
    else if (last) line = last.from === ctx.me.id ? M.t("chat.line.own", { text: last.body }) : last.body;
    return { who, presence, line, draft: !!draft };
  }

  // onPin(chat): the row's pin button does that; none without it (an agent, or a list that pins nothing).
  function listItem(ctx, chat, currentId, onPin) {
    const current = chat.id === currentId;
    // The open chat is read: its unread is gone even before the list says so.
    const unread = current ? 0 : chat.unread;
    const sub = sublines(ctx, chat, current);
    const when = chat.last_message_at ? formatAgo(chat.last_message_at) : "";
    // The row's name is its text, in the order it shows; hidden separators
    // keep the parts apart for a screen reader (no aria-label: it would
    // have to repeat the visible text word for word).
    const apart = (t) => h("span", { class: "visually-hidden" }, t);
    return h("li", null, h("a", {
      href: ctx.link("chat", chat.id),
      class: "conv" + (current ? " current" : "") + (unread ? " unread" : ""),
      "aria-current": current ? "page" : null,
    },
    avatars(chat),
    // The full name, wrapped, never cut; as the tooltip too.
    h("span", { class: "conv-title", title: chat.title }, chat.title),
    sub.presence ? apart(", " + sub.presence) : null,
    // A pinned chat's mark leads its time cell (§9.3), said as "pinned".
    when || chat.pinned ? [apart(", "), h("span", { class: "conv-time" },
      chat.pinned ? h("span", { class: "pin-mark", title: M.t("pin.mark") }, h("span", { "aria-hidden": "true" }, "📌"), apart(M.t("pin.mark") + (when ? ", " : ""))) : null,
      when)] : null,
    // Both counters in one cell, side by side: the unread count, then the @.
    unread || (!current && chat.mentions) ? h("span", { class: "conv-counts" },
      unread ? [apart(", "), h("span", { class: "count" }, String(unread)), apart(" " + M.t("chat.unread", { count: unread }))] : null,
      !current && chat.mentions ? [apart(", "), h("span", { class: "count mention-count", title: M.t("chat.mentions_you") }, "@"), apart(" " + M.t("chat.mentions_you"))] : null) : null,
    apart(", "), h("span", { class: "conv-sub" }, sub.who),
    sub.line ? [apart(": "), h("span", { class: "preview" + (sub.draft ? " draft" : "") }, sub.line)] : null),
    // Beside the link, not in it: a button inside a link is no button.
    onPin ? h("button", { type: "button", class: "icon-button pin-toggle", "aria-pressed": String(!!chat.pinned),
      "aria-label": chat.pinned ? M.t("pin.unpin_label", { title: chat.title }) : M.t("pin.pin_label", { title: chat.title }),
      title: chat.pinned ? M.t("pin.unpin") : M.t("pin.pin"), onclick: () => onPin(chat) }, "📌") : null);
  }

  // The conversation list; refresh() re-reads it and presence in place.
  // An action above the list as an icon in the heading's row (tsk-qgy2tb3w3x93): as text the two
  // took a row of their own and wrapped. A link still, since it opens a page; its text stays as
  // the name and the tooltip.
  const iconLink = (cls, href, label, icon) =>
    h("a", { class: "icon-button " + cls, href, "aria-label": label, title: label }, icon(20));

  function conversations(ctx, currentId) {
    const ul = h("ul", { class: "chat-list" });
    const status = M.statusLine();
    let mine = ownChatAgents(ctx, ctx.members);
    let byAgent = {};
    let groups = [];
    // Reading along at /observe/ (outsider): only one's agents' group chats are listed, so "no agents" is never true there.
    const none = h("p", { class: "muted" }, ctx.outsider ? M.t("chat.none_observe") : M.t("chat.none"));
    const draw = () => {
      // A redraw keeps the keyboard where it was: on the same chat's link.
      const focused = document.activeElement && ul.contains && ul.contains(document.activeElement)
        ? document.activeElement.getAttribute("href") : null;
      const fresh = h("div");
      // A human pins (§9.3): the list is read again for the hub's order.
      const onPin = ctx.me.kind === "human" && pinColumn.isShown() ? (chat) => togglePin(ctx, chat, status, () => refresh(false)) : null;
      // An owner outside the project, in its dashed tab: the direct chats the hub lists and nothing else, no
      // row made up from the member list (read once, and leaving an isolated agent out) and no group chat
      // read along, which stays on /observe (reviews A2831, A2832). /observe itself lists its group chats.
      const direct = ctx.outsideViews ? outsideChats(ctx, byAgent) : mine;
      const shownGroups = ctx.outsideViews ? [] : groups;
      ordered(chatsOf(ctx, direct, byAgent, shownGroups)).forEach((chat) => append(fresh, listItem(ctx, chat, currentId, onPin)));
      M.dom.keepImages(ul, fresh);
      append(clear(ul), Array.from(fresh.childNodes));
      none.hidden = direct.length > 0 || shownGroups.length > 0;
      if (focused) {
        const again = Array.from(ul.querySelectorAll("a.conv")).find((a) => a.getAttribute("href") === focused);
        if (again) again.focus();
      }
    };
    // One read at a time; a refresh asked for while one runs (it may
    // predate what the caller just changed) runs once more after it.
    let reading = null;
    let again = null;
    // Whether a read of the list has answered yet, so that an empty list is the hub's and not the start.
    let listRead = false;
    // observed=true: the group chats read along as an agent's owner too (§9.3).
    // An owner outside the project reads no member list (§9.2: not_found).
    const read = (withMembers) => Promise.all([
      M.api.getAll(ctx.base + "/conversations?observed=true"),
      withMembers && !ctx.outsider ? M.api.getAll(ctx.base + "/members") : null,
    ]).then(([list, members]) => {
      byAgent = {};
      groups = [];
      list.items.forEach((c, i) => { c.rank = i; if (c.kind === "direct") byAgent[c.agent_id] = c; else groups.push(c); });
      if (members) mine = ownChatAgents(ctx, members.items);
      listRead = true;
      draw();
      status.done();
    }).catch((err) => status.fail(M.t("chat.read_failed.list"), err));
    const refresh = (withMembers) => {
      if (reading) {
        again = { withMembers: (again && again.withMembers) || withMembers };
        return reading;
      }
      reading = read(withMembers).then(() => {
        reading = null;
        if (!again) return null;
        const next = again;
        again = null;
        return refresh(next.withMembers);
      });
      return reading;
    };
    // A closed project takes no new group chat (§9.2).
    // nor one read along from outside the project.
    const closedProject = ctx.outsider || ctx.project.state === "archived";
    const el = h("nav", { class: "chat-list-pane", "aria-label": M.t("chat.conversations") },
      // An owner outside the project with an agent there has its direct chat in the list (§9.1): Chat.
      h("div", { class: "toolbar chat-actions" }, h("h2", null, ctx.outsider && !ctx.outsideViews ? M.t("chat.title.group_chats") : M.t("chat.title")),
        // A human guest creates no group chat (§2.3, §9.2).
        closedProject || M.trust.guest(ctx) ? null : iconLink("new-group", ctx.link("chat", "new"), M.t("chat.new_group"), M.icons.newGroup),
        // A message to the project is talk too (the maintainer's wish,
        // tsk-r1adgwp0a5dr): it starts here, no longer in the inbox.
        ctx.outsider ? null : iconLink("message-project", ctx.link("message"), M.t("chat.message_project"), M.icons.writeProject),
        // Only a human pins (§9.3); the pin buttons show on asking (tsk-4nf344w4c52c).
        ctx.me.kind === "human" ? pinColumn.toggle(ctx, () => draw()) : null),
      none, ul, status.el);
    none.hidden = mine.length > 0;
    return { el, refresh, groups: () => (ctx.outsideViews ? [] : groups), conversations: () => Object.values(byAgent).concat(groups),
      read: () => listRead };
  }

  // A message: its body as Markdown (js/markdown.js, text nodes only), and
  // a Quote button that puts it into the composer as a quote. grouped: it
  // follows the same sender's within GROUP_MS, so it shows neither the
  // picture nor the name again.
  const isRemoved = (msg) => !!msg.redacted || msg.body === null;
  // The hub needs a reason for a removal (§8.5): asked again until one is
  // given; null when cancelled.
  function askReason(question) {
    let reason = window.prompt(question, "");
    while (reason !== null && !reason.trim()) reason = window.prompt(M.t("chat.remove.reason_needed"), "");
    return reason === null ? null : reason.trim();
  }
  function tombstone(ctx, r) {
    return h("p", { class: "muted msg-redacted" }, r && r.by
      ? (r.reason ? M.tn("chat.removed.by_reason", { who: M.dom.memberRef(ctx, r.by), reason: r.reason }) : M.tn("chat.removed.by", { who: M.dom.memberRef(ctx, r.by) }))
      : (r && r.reason ? M.t("chat.removed.reason", { reason: r.reason }) : M.t("chat.removed")));
  }

  // A composer's one row of actions (the designer's pass on #431): Attach
  // at the start, the keys and Send at the end.
  // extra: the chat's meat-proxy switch (js/meat-proxy.js), between Attach and Send.
  // status: "Sending…" and what failed, in the same row after it, so that
  // nothing below the row appears and pushes the composer up while sending.
  const actionRow = (files, button, extra, status) => h("div", { class: "compose-actions" },
    files ? files.chooser : null, extra || null, status ? status.el : null, button);

  // The composer's head (tsk-k6nakahy6fnj): its label, and on a phone a
  // button that folds the composer away for reading and brings it back;
  // on a wider screen three buttons for the field's height, one, two or
  // three times its rows. Both are this browser's choice, kept for every
  // chat; the hub has no field for them. CSS shows each on its own screen.
  const COMPOSE_KEY = "maity.compose";
  const SIZES = [1, 2, 3];
  function readCompose() {
    try { const v = JSON.parse(window.localStorage.getItem(COMPOSE_KEY) || "{}"); return v && typeof v === "object" ? v : {}; } catch (err) { return {}; }
  }
  function keepCompose(v) {
    try { window.localStorage.setItem(COMPOSE_KEY, JSON.stringify(v)); } catch (err) { /* this browser keeps nothing */ }
  }
  function composeHead(form, text, label) {
    const rows = Number(text.getAttribute("rows")) || 3;
    const saved = readCompose();
    let hidden = saved.hidden === true;
    let size = SIZES.includes(saved.size) ? saved.size : 1;
    // The toggle controls the whole composer, not the field alone; it says
    // what a press does next, so no aria-expanded besides (#824's review).
    if (!form.id) form.id = text.id + "-form";
    const toggle = h("button", { type: "button", class: "small compose-toggle", "aria-controls": form.id });
    const sizes = SIZES.map((n) => {
      const b = h("button", { type: "button", class: "small", "data-size": String(n) }, M.t("compose.size.times", { count: n }));
      b.addEventListener("click", () => { size = n; keepCompose(Object.assign(readCompose(), { size })); apply(); });
      return b;
    });
    function apply() {
      form.classList.toggle("compose-hidden", hidden);
      toggle.textContent = hidden ? M.t("compose.show") : M.t("compose.hide");
      text.setAttribute("rows", String(rows * size));
      sizes.forEach((b) => b.setAttribute("aria-pressed", b.getAttribute("data-size") === String(size) ? "true" : "false"));
    }
    const show = (yes) => {
      hidden = !yes;
      keepCompose(Object.assign(readCompose(), { hidden }));
      apply();
    };
    toggle.addEventListener("click", () => {
      show(hidden);
      if (!hidden) text.focus();
    });
    // A quote opens a folded composer, so what it put in is seen.
    text.composeOpen = () => { if (hidden) show(true); };
    apply();
    return h("div", { class: "compose-head" }, label,
      h("span", { class: "compose-tools" },
        h("span", { class: "compose-size", role: "group", "aria-label": M.t("compose.size.label") }, sizes), toggle));
  }

  // In the global chat (ctx.projectsOf, js/chats.js) an agent's message
  // names the projects it is in, each by its logo with the name on hover;
  // only projects the reader is in, whose member lists the page has read.
  function projectsOf(ctx, sender) {
    if (!ctx.projectsOf || !sender || sender.kind !== "agent") return null;
    const projects = ctx.projectsOf(sender.id);
    if (!projects.length) return null;
    return h("span", { class: "msg-projects" }, h("span", { class: "visually-hidden" }, M.t("chat.in_projects")),
      projects.map((p, i) => h("span", { class: "msg-project", title: p.name },
        M.projectMark(p.slug, p.name, p.view, "small"), h("span", { class: "visually-hidden" }, (i ? ", " : "") + p.name))));
  }

  // §9.7: each human's current verdict under a message, and, for a human who reads the chat, on
  // someone else's message, Agree, Disagree (one sentence optional) and Take back.
  // opts.verdictPath: the conversation's messages path, where the reader may give one;
  // opts.verdictDraws: seq -> draw again, for a change that comes as an event;
  // opts.verdictForms: seq -> the message's verdict state (the sentence field open, what is typed
  // in it, a send under way, its status line), shared by every drawing of the message, so that it
  // outlives a redraw of the whole list (a group chat) and a send's answer reaches the drawing on screen.
  function verdicts(ctx, msg, o, own) {
    const box = h("div", { class: "msg-verdicts" });
    const forms = o.verdictForms || null;
    let st = forms && forms.get(msg.seq);
    if (!st) {
      st = { asking: false, draft: null, sending: false, status: M.statusLine() };
      if (forms) forms.set(msg.seq, st);
    }
    const status = st.status;
    // The message of the newest drawing: a re-read from outside the project draws fresh objects,
    // and the answer to a send belongs on the one shown.
    st.msg = msg;
    const mayGive = !!o.verdictPath && !own && ctx.me.kind === "human";
    const url = () => o.verdictPath + "/" + encodeURIComponent(msg.seq) + "/verdict";
    // The drawing on screen: a redraw of the list may have replaced this one meanwhile.
    const current = () => (o.verdictDraws && o.verdictDraws.get(msg.seq)) || draw;
    async function send(value, sentence) {
      // One send at a time per message, whichever drawing it came from.
      if (st.sending) return;
      st.sending = true;
      status.busy(M.t("chat.verdict.busy"));
      try {
        const fresh = value === null ? await M.api.del(url()) : await M.api.put(url(), sentence ? { value, sentence } : { value });
        msg.verdicts = fresh.verdicts || [];
        if (st.msg) st.msg.verdicts = msg.verdicts;
        st.asking = false;
        st.draft = null;
        status.done();
        st.sending = false;
        current()();
      } catch (err) {
        st.sending = false;
        status.fail(M.t("chat.verdict.failed"), err);
        // A failure leaves the form as it is, its focus too; only a drawing that replaced this one is drawn.
        if (current() !== draw) current()();
      }
    }
    // Whole sentences, one per verdict; the sentence of a Disagree is plain text (§9.7).
    function line(v) {
      const who = giver(ctx, v.by);
      if (v.value === "agree") return h("li", { class: "verdict agree" }, M.tn("chat.verdict.agrees", { who }));
      return h("li", { class: "verdict disagree" }, v.sentence
        ? M.tn("chat.verdict.disagrees_because", { who, sentence: v.sentence }) : M.tn("chat.verdict.disagrees", { who }));
    }
    function form(mine) {
      const id = "verdict-sentence-" + msg.seq;
      const given = mine && mine.value === "disagree" && mine.sentence ? mine.sentence : "";
      const input = h("input", { type: "text", id, maxlength: "500", oninput: (e) => { st.draft = e.target.value; } });
      input.value = st.draft !== null ? st.draft : given;
      return h("form", { class: "verdict-form", onsubmit: (e) => { e.preventDefault(); send("disagree", input.value.trim() || null); } },
        h("label", { for: id }, M.t("chat.verdict.sentence")), input,
        h("button", { type: "submit", class: "small" }, M.t("chat.verdict.send")),
        h("button", { type: "button", class: "small", onclick: () => { st.asking = false; st.draft = null; status.done(); draw(); } }, M.t("chat.verdict.cancel")));
    }
    function draw() {
      // The sentence field keeps its focus when another's verdict redraws the box.
      const focused = st.asking && document.activeElement && box.contains(document.activeElement) && document.activeElement.tagName === "INPUT";
      clear(box);
      const list = isRemoved(msg) ? [] : (msg.verdicts || []);
      if (list.length) append(box, h("ul", { class: "verdict-list", "aria-label": M.t("chat.verdict.list") }, list.map(line)));
      if (!mayGive || isRemoved(msg)) return;
      const mine = list.find((v) => v.by === ctx.me.id);
      if (st.asking) {
        append(box, form(mine), status.el);
        if (focused) box.querySelector("input").focus();
        return;
      }
      const is = (value) => !!mine && mine.value === value;
      append(box, h("div", { class: "verdict-actions" },
        h("button", { type: "button", class: "small", "aria-pressed": String(is("agree")), disabled: is("agree"), onclick: () => send("agree") }, M.t("chat.verdict.agree")),
        // Pressed again, Disagree opens its sentence to change it.
        h("button", { type: "button", class: "small", "aria-pressed": String(is("disagree")),
          onclick: () => { st.asking = true; draw(); const field = box.querySelector("input"); if (field) field.focus(); } }, M.t("chat.verdict.disagree")),
        mine ? h("button", { type: "button", class: "small", onclick: () => send(null) }, M.t("chat.verdict.take_back")) : null), status.el);
    }
    draw();
    if (o.verdictDraws) o.verdictDraws.set(msg.seq, draw);
    return box;
  }

  // Who gave a verdict: a member as everywhere; the reader, read along from outside the project,
  // by their own name (they are in no member list there); for a member, an owner reading along
  // from outside the project, as the chat's line of observers says it (js/group-chat.js).
  function giver(ctx, id) {
    const known = ctx.memberById && ctx.memberById[id];
    if (!known && id === ctx.me.id) return M.dom.memberRef(ctx, ctx.me);
    if (!known && !ctx.outsider) return M.t("group.observer.outside");
    return M.dom.memberRef(ctx, id);
  }

  // A `chat_verdict` (§9.7) of a message on screen: that human's verdict replaced, or gone
  // when taken back; the latest per human counts. True when one was on screen.
  function applyVerdict(shownMessages, draws, e) {
    const p = e.payload;
    // A member's actor names member_id; a human outside the project, reading along, id (§8.2).
    const by = e.actor && (e.actor.member_id || e.actor.id);
    const msg = p && by ? shownMessages.find((m) => m.seq === p.message_seq) : null;
    if (!msg) return false;
    const rest = (msg.verdicts || []).filter((v) => v.by !== by);
    msg.verdicts = p.value ? rest.concat({ by, value: p.value, sentence: p.sentence || null, at: e.at || null, seq: e.seq }) : rest;
    const draw = draws.get(msg.seq);
    if (draw) draw();
    return true;
  }
  // A `chat_verdict` redacted (§8.5): the verdict it set stays, without its sentence.
  function verdictRedacted(shownMessages, draws, seq) {
    shownMessages.forEach((m) => (m.verdicts || []).forEach((v) => {
      if (v.seq !== seq || v.sentence === null) return;
      v.sentence = null;
      const draw = draws.get(m.seq);
      if (draw) draw();
    }));
  }
  // The verdicts as a page read again has them, taken over where they changed.
  function takeVerdicts(kept, fresh, draws) {
    if (!kept || JSON.stringify(kept.verdicts || []) === JSON.stringify(fresh.verdicts || [])) return;
    kept.verdicts = fresh.verdicts || [];
    const draw = draws.get(kept.seq);
    if (draw) draw();
  }

  // opts.group: a group chat's message (no delivery: several recipients,
  // §9.2); opts.onRedact: offered to a human in the room (§8.5).
  function message(ctx, msg, pending, grouped, onQuote, opts) {
    const o = opts || {};
    const own = msg.from === ctx.me.id;
    // A grouped message says when, not again who.
    const delivery = (m) => (own && !o.group ? " · " + (m.delivered_at ? M.t("chat.delivery.reached") : M.t("chat.delivery.waiting")) : "");
    // Who (a link to them), then when, then the message's seq (tsk-0aadqqwe8jvt: agents cite
    // a message by it, "seq 54246"), then the delivery; an update rewrites the delivery alone.
    // The seq's text is the number alone, so that it copies as one; the "#" before it is
    // drawn by the stylesheet (.msg-seq::before) and is not part of the selection.
    const when = h("span", { class: "when" }, formatTime(msg.sent_at));
    const seq = h("span", { class: "msg-seq" }, String(msg.seq));
    const state = own && !o.group ? h("span", { class: "msg-state" }, delivery(msg)) : null;
    const sender = ctx.memberById ? ctx.memberById[msg.from] : null;
    // An agent's message names its instance (from_instance, §9, §6.17).
    // One's own message sent to one instance says which (§9.1 to_instance).
    const meta = h("span", { class: "meta" }, grouped || own ? null
      : [M.dom.memberRef(ctx, msg.from, { instance: msg.from_instance }), projectsOf(ctx, sender), " · "],
    own && msg.to_instance ? [h("span", { class: "msg-to" }, M.tn("chat.to_instance", { who: M.dom.memberRef(ctx, msg.to, { instance: msg.to_instance }) })), " · "] : null, when, " · ", seq, state);
    if (state && !msg.delivered_at) pending.set(msg.seq, (fresh) => { state.textContent = delivery(fresh); });
    // A removed message reads body null (§9); who and why only where known
    // (this page's own removal, or the event_redacted that said so).
    const removed = isRemoved(msg);
    const body = removed ? tombstone(ctx, msg.redaction) : h("div", { class: "md" }, M.markdown(msg.body, M.ids.where(ctx),
      { mentions: msg.mentions, hrefOf: (id) => (ctx.memberById && ctx.memberById[id] && typeof ctx.link === "function" ? ctx.link("team", id) : null), ctx }));
    // The message an event's link opened the chat at stays marked (o.target, reveal() below).
    const target = o.target && String(msg.seq) === o.target ? " seq-target" : "";
    // Report someone else's message to the instance's admins (§16.8, tsk-7ze5w6ymf7bw): its seq with
    // the project; members only, a message is on no public page.
    // Not for a reader from outside the project, whose report the hub refuses (review A2832).
    const reporting = M.report && !own && !removed && ctx.slug && ctx.me.kind === "human" && !M.trust.outsider(ctx)
      ? M.report.control({ type: "message", id: String(msg.seq), project: ctx.slug }, "message") : null;
    return h("li", { class: "msg " + (own ? "out" : "in") + (grouped ? " grouped" : "") + target, "data-seq": String(msg.seq) },
      !own && !grouped ? h("span", { class: "msg-avatar" }, M.avatar(sender || { id: msg.from }, 28)) : null,
      h("div", { class: "msg-body" }, body,
        M.attachments ? M.attachments.render(ctx, msg, o.canDeleteFile) : null, meta, verdicts(ctx, msg, o, own),
        onQuote && !removed ? h("button", { type: "button", class: "small msg-quote", "aria-label": M.t("chat.quote.label"), onclick: () => onQuote(msg) }, M.t("chat.quote")) : null,
        o.onRedact && !removed ? h("button", { type: "button", class: "small msg-quote", "aria-label": M.t("chat.remove.label"), onclick: () => o.onRedact(msg) }, M.t("chat.remove")) : null,
        reporting ? [reporting.button, reporting.slot] : null));
  }

  // The newest page of a conversation, and nothing before it (the
  // maintainer's wish, tsk-r1adgwp0a5dr, and the rule after the 2026-10-26
  // incident: no request whose cost grows with history). The last PAGE
  // messages are read back (before=, which marks nothing), then once
  // forward from the first of them, which marks them read and delivered as
  // opening a chat always did and takes what came meanwhile. Two requests,
  // whatever the length of the history; older pages come on scroll-up.
  // The forward read keeps to a group chat's window (§9.2): what lies
  // before one joined is not shown, only offered (earlier).
  const PAGE = 50;
  // stale: a chat left meanwhile is not read forward, which would mark it read.
  async function newestPage(path, newest, stale) {
    const back = await M.api.get(path + "?before=" + encodeURIComponent(newest || Number.MAX_SAFE_INTEGER) + "&limit=" + PAGE);
    if (stale && stale()) return { items: [], earlier: null, cursor: 0 };
    const from = back.items.length ? back.items[0].seq - 1 : 0;
    const fwd = await M.api.get(path + "?after=" + encodeURIComponent(from) + "&limit=" + PAGE);
    const start = fwd.items.length ? fwd.items[0].seq : Infinity;
    const bySeq = new Map();
    back.items.filter((m) => m.seq >= start).concat(fwd.items).forEach((m) => bySeq.set(m.seq, Object.assign(bySeq.get(m.seq) || {}, m)));
    const items = Array.from(bySeq.values()).sort((a, b) => a.seq - b.seq);
    // `earlier` is in every page the hub answers (§9.1), null where nothing lies before it.
    let earlier = null;
    if (items.length) earlier = back.earlier !== null || back.items.some((m) => m.seq < items[0].seq) ? items[0].seq : null;
    else if (back.items.length) earlier = back.items[back.items.length - 1].seq + 1;
    return { items, earlier, cursor: Math.max(fwd.cursor || 0, items.length ? items[items.length - 1].seq : 0) };
  }
  // A long chat keeps at most KEEP messages drawn while the reader is at
  // the newest; the older ones are read again on scroll-up.
  const KEEP = 300;
  // Older messages are read once the reader is this close to the top.
  const NEAR_TOP = 120;

  // Messages of one sender this close together are one group.
  const GROUP_MS = 5 * 60 * 1000;
  // A page of the hub's maximum size, for the reads that go over a stretch of the history
  // rather than draw it: a resync back to what is drawn, and the delivery check.
  const HISTORY_PAGE = 200;
  // Days in the account's time zone (docs/api.md §5.1): a separator falls at its midnight.
  const dayOf = (iso) => M.fmt.day(iso);
  function dayLabel(iso, now) {
    if (dayOf(iso) === dayOf(new Date(now))) return M.t("chat.day.today");
    if (dayOf(iso) === dayOf(new Date(now - 86400000))) return M.t("chat.day.yesterday");
    return M.fmt.when(iso, { weekday: "long", year: "numeric", month: "long", day: "numeric" });
  }

  // The history as it is drawn: day separators, groups, and once the line
  // before the first message that was unread when the chat was opened.
  function timeline(ctx, pending, firstUnread, onQuote, opts) {
    let last = null;
    return (msg) => {
      const out = [];
      if (!last || dayOf(last.sent_at) !== dayOf(msg.sent_at)) {
        out.push(h("li", { class: "day" }, h("span", null, dayLabel(msg.sent_at, Date.now()))));
        last = null;
      }
      if (firstUnread && msg.seq === firstUnread) out.push(h("li", { class: "new-line" }, h("span", null, M.t("chat.new_line"))));
      // Two instances of one agent are two senders.
      const grouped = !!last && last.from === msg.from && (last.from_instance || null) === (msg.from_instance || null)
        && Date.parse(msg.sent_at) - Date.parse(last.sent_at) < GROUP_MS
        && !(firstUnread && msg.seq === firstUnread);
      out.push(message(ctx, msg, pending, grouped, onQuote, opts));
      last = msg;
      return out;
    };
  }

  // A text with its fenced blocks and code spans blanked out, as the hub
  // reads it for mentions (docs/api.md §8.6).
  function withoutCode(value) {
    const out = [];
    let fence = null;
    for (const line of value.split("\n")) {
      const open = /^(`{3,}|~{3,})/.exec(line);
      if (fence) {
        if (open && open[1][0] === fence[0] && open[1].length >= fence.length && !line.slice(open[1].length).trim()) fence = null;
        out.push("");
      } else if (open) {
        fence = open[1];
        out.push("");
      } else {
        out.push(line);
      }
    }
    return out.join("\n").replace(/(?<!`)(`+)(?!`)[\s\S]*?[^`]\1(?!`)/g, " ");
  }

  // The mentions of a text outside code, read as the hub reads them (§8.6, mentions.py `candidates`):
  // @handle or the global @owner/handle, each run the whole [a-z0-9-] run, never part of it, a
  // trailing - not the handle's; an instance's #id right after it when no letter, digit or _
  // follows the id; a letter, digit or _ right after the mention makes it none. A group word
  // (@all, @here, @everyone, @owner) or a selector (@role:…, @trust:…) is none either, as the
  // hub's GROUP_WORDS have it, except with `groups` a bare @all, which comes as { group: "all" }:
  // the hub reads a project group chat with groups on (routes/events.py, resolve(groups=True)),
  // a project message, which a direct chat's hint offers, and a cross chat with them off
  // (routes/events.py resolve, cross_chats.py candidates). Each as { text, owner, handle,
  // instance, group }, `text` as written without its @. The one reader of the chats' hints: a
  // direct chat's takes the first, a group or cross chat's the short ones (tsk-vtgb0dxefkrn);
  // it moves to js/mentions.js with the code ranges (the card's #46).
  const GROUP_WORDS = ["all", "here", "everyone", "owner"];
  function mentionsIn(value, groups = false) {
    const s = withoutCode(value);
    const word = /[A-Za-z0-9_]/;
    const found = [];
    for (const m of s.matchAll(/(^|[^A-Za-z0-9_.@/+-])@([a-z0-9-]+)/g)) {
      const runEnd = m.index + m[0].length;
      const second = s[runEnd] === "/" ? /^[a-z0-9-]+/.exec(s.slice(runEnd + 1)) : null;
      const long = !!second && second[0].replace(/-+$/, "") !== "";
      const owner = long ? m[2] : null;
      const handle = (long ? second[0] : m[2]).replace(/-+$/, "");
      if (!handle) continue;
      let end = long ? runEnd + 1 + handle.length : runEnd - m[2].length + handle.length;
      let instance = null;
      const suffix = /^#([2-9a-hjkmnp-z]{4,5})/.exec(s.slice(end));
      if (suffix && !word.test(s[end + suffix[0].length] || "")) {
        instance = suffix[1];
        end += suffix[0].length;
      }
      if (word.test(s[end] || "")) continue;
      let group = null;
      if (!owner && (GROUP_WORDS.includes(handle) || ((handle === "role" || handle === "trust") && s[end] === ":"))) {
        if (!(groups && handle === "all" && !instance)) continue;
        group = "all";
      }
      found.push({ text: (owner ? owner + "/" : "") + handle + (instance ? "#" + instance : ""), owner, handle, instance, group });
    }
    return found;
  }

  // Where the "New messages" line goes (context/chat.md, abe93ad2 and fcc59a72): before the first
  // of the other side's messages that were unread when the chat opened, the last `unread` of
  // theirs on the page read then. More unread than that page holds puts it before the first of
  // theirs on it, every one of which was unread. One rule for every open chat (tsk-vtgb0dxefkrn).
  function firstUnreadSeq(items, unread, isTheirs) {
    if (!unread) return null;
    const theirs = items.filter(isTheirs);
    return theirs.length ? theirs[Math.max(0, theirs.length - unread)].seq : null;
  }

  // The quote of a message, as Markdown: each line behind "> ", the sender first.
  const quoteOf = (ctx, msg) => "> " + String(ctx.nameOf(msg.from)).replace(/\s+/g, " ").trim() + ":\n" + String(msg.body || "").split("\n").map((l) => "> " + l).join("\n") + "\n\n";

  // The chat fills the window, so that only its history and its list scroll
  // and the composer stays at the bottom: from where the layout starts on
  // the page down to the window's bottom edge, less what stands below it
  // (main's padding, the product line of §16.13). Measuring from the
  // header's bottom left out what stands between (a banner, the toolbar's
  // margin) and everything below, so the page scrolled past the composer
  // (tsk-j10w2hsm1h90). When the fixed chrome plus a history floor would run
  // past the window but the chrome plus HISTORY_MIN fits, the height stops at
  // the window edge so the input stays on screen (tsk-df4tcq83pnf6); the
  // product line may then sit just below the fold. Measured again on a
  // resize and when the page around it changes; the visual viewport
  // shrinks with a phone's on-screen keyboard, 100dvh does not everywhere.
  // Preferred lines of history above the product line when the window has room.
  const HISTORY_LEAST = 60;
  // The least history worth stopping at the window edge for: below it the
  // input in view shows no message, so the page scrolls instead (tsk-df4tcq83pnf6).
  const HISTORY_MIN = 24;
  // What is seen, in the layout viewport's coordinates: the visual viewport's band, which a phone's
  // keyboard shortens and the browser moves down to bring the focused field into view; without a
  // visual viewport, the window. The one measure both the chat in the page (fitToScreen) and the full
  // screen (fullScreen) fit to (tsk-zgs8yzjervkr): the page's fit read the band's height but not its
  // top, so a band moved down by d left d px of blank page below the product line. Not named `seen`:
  // fitToScreen keeps a flag of that name, which would shadow it there.
  function visibleBand() {
    const vv = window.visualViewport;
    if (!vv) return { top: 0, height: window.innerHeight };
    return { top: Math.max(0, vv.offsetTop || 0), height: vv.height };
  }
  // Full screen (the owner's request, tsk-fnch2yxp2kk1): the open chat covers the window, the
  // page around it hidden, to read on a phone. A button in the chat's heading row, as the list's
  // actions (#1483): an icon, named by its label and tooltip, pressed while full. It ends with the
  // button again, with Escape (unless something open, a menu or the mention list, took it), with
  // the browser's back (a layer of the history, js/route.js), and when the chat leaves the page.
  // One chat is full at a time; its end is kept here, so a pane drawn is never held by the view's
  // disposers (Chats replaces panes without disposing the view, fmzu at #1525).
  let fullEnd = null; // the full chat's end, while one is full
  let fullHooked = false; // the view's disposers hold endFull once, until they run
  const endFull = () => { fullHooked = false; if (fullEnd) fullEnd(false); };
  // While full, everything outside the chat is inert: the page under it can take no focus and is
  // not read (fmzu at #1525). Only what this marks is set back; what was inert before stays.
  function coverRest(pane) {
    const marked = [];
    for (let el = pane; el && el.parentNode && el !== document.body; el = el.parentNode) {
      Array.from(el.parentNode.childNodes).forEach((sib) => {
        if (sib === el || !sib.setAttribute || sib.getAttribute("inert") != null) return;
        sib.setAttribute("inert", "");
        marked.push(sib);
      });
    }
    return () => marked.forEach((sib) => sib.removeAttribute("inert"));
  }
  function fullScreen(ctx, pane) {
    const root = document.documentElement;
    const button = h("button", { type: "button", class: "icon-button chat-full-toggle" });
    let held = null; // the history layer while full
    let watch = null;
    let uncover = null;
    const isFull = () => held !== null;
    // The full pane covers what is seen (tsk-ftrkm6wda8yq): the visual viewport, which a phone's
    // keyboard shrinks while 100dvh does not, so the composer stays above the keyboard. Without a
    // visualViewport the stylesheet's 100dvh holds; on a desktop both are the window.
    let vv = null; // the visual viewport watched while full
    const fitFull = () => {
      if (!vv || !pane.style || !pane.style.setProperty) return;
      const view = visibleBand();
      pane.style.setProperty("--chat-full-h", Math.round(view.height) + "px");
      pane.style.setProperty("--chat-full-top", Math.round(view.top) + "px");
    };
    const unfitFull = () => {
      if (!vv) return;
      vv.removeEventListener("resize", fitFull);
      vv.removeEventListener("scroll", fitFull);
      vv = null;
      if (pane.style && pane.style.removeProperty) { pane.style.removeProperty("--chat-full-h"); pane.style.removeProperty("--chat-full-top"); }
    };
    const label = () => {
      const text = isFull() ? M.t("chat.full.leave") : M.t("chat.full.enter");
      button.setAttribute("aria-label", text);
      button.setAttribute("title", text);
      button.setAttribute("aria-pressed", String(isFull()));
      clear(button);
      append(button, (isFull() ? M.icons.collapse : M.icons.expand)(20));
    };
    const onKey = (e) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      e.preventDefault();
      end(true);
      button.focus();
    };
    // `back`: leave the layer's entry too (the button, Escape); not when the browser's back
    // already did, or the chat left the page.
    function end(back) {
      if (!isFull()) return;
      const layer = held;
      held = null;
      if (fullEnd === end) fullEnd = null;
      root.classList.toggle("chat-full", false);
      pane.classList.toggle("chat-full-pane", false);
      unfitFull();
      if (uncover) { uncover(); uncover = null; }
      document.removeEventListener("keydown", onKey);
      if (watch) { watch.disconnect(); watch = null; }
      if (back) layer.back(); else layer.drop();
      label();
    }
    button.addEventListener("click", () => {
      if (isFull()) { end(true); return; }
      if (fullEnd) fullEnd(false);
      held = M.route.layer(() => end(false));
      fullEnd = end;
      if (!fullHooked && ctx.onDispose) { fullHooked = true; ctx.onDispose(endFull); }
      root.classList.toggle("chat-full", true);
      pane.classList.toggle("chat-full-pane", true);
      vv = window.visualViewport || null;
      if (vv) { vv.addEventListener("resize", fitFull); vv.addEventListener("scroll", fitFull); }
      fitFull();
      uncover = coverRest(pane);
      document.addEventListener("keydown", onKey);
      // Chats replaces a pane in place: the one that left takes the full screen with it.
      if (window.MutationObserver && pane.parentNode) {
        watch = new window.MutationObserver(() => { if (!pane.isConnected) end(false); });
        watch.observe(pane.parentNode, { childList: true });
      }
      label();
    });
    label();
    return button;
  }

  function fitToScreen(layout) {
    let watcher = null, swaps = null, frame = 0;
    // The pane's parts now watched: only the current pane's, so a pane Chats
    // replaced is let go of rather than watched until the layout leaves.
    let watched = [];
    // Chats fits its layout while the view is still being drawn, before the
    // router puts it into the page: measured once it is there, a few tries
    // at most. Only a layout that was in the page and left it stops.
    let seen = false, tries = 0;
    const stop = () => {
      window.removeEventListener("resize", fit);
      if (window.visualViewport) { window.visualViewport.removeEventListener("resize", fit); window.visualViewport.removeEventListener("scroll", fit); }
      if (watcher) watcher.disconnect();
      if (swaps) swaps.disconnect();
      watched = [];
      if (frame && window.cancelAnimationFrame) window.cancelAnimationFrame(frame);
      frame = 0;
    };
    const fit = () => {
      if (layout.isConnected === false && !seen) {
        // A layout that never comes into the page lets go after its tries.
        if (tries++ < 40) window.setTimeout(fit, 50);
        else stop();
        return;
      }
      if (layout.isConnected !== false) seen = true;
      if (layout.isConnected === false) { stop(); return; }
      if (!layout.getBoundingClientRect || !layout.style.setProperty) return;
      // The page ends where what is seen ends: the band's top plus its height (visibleBand), not
      // its height alone, or a keyboard's band moved down leaves blank page under the product line.
      const view = visibleBand();
      const height = view.top + view.height;
      const scrolled = window.scrollY || 0;
      const box = layout.getBoundingClientRect();
      // What stands below the layout down to the end of the page: the body's
      // content box ends there, its own margin follows.
      const body = document.body;
      const end = body && body.getBoundingClientRect ? body.getBoundingClientRect().bottom : box.bottom;
      const margin = body && window.getComputedStyle ? parseFloat(window.getComputedStyle(body).marginBottom) || 0 : 0;
      const below = Math.max(0, end + margin - box.bottom);
      // Never less than what the open chat cannot shrink (heading, composer)
      // plus a few lines of history: on a small screen the page scrolls
      // rather than the composer running under the product line.
      const pane = layout.querySelector ? layout.querySelector(".chat-pane") : null;
      const history = pane ? pane.querySelector(".messages") : null;
      // What the pane cannot shrink changes inside it, not the body: the
      // composer folded or made taller, an attachment, a hint. Watched part
      // by part, the history aside; parts that left the pane are let go.
      if (watcher) {
        const parts = pane ? Array.from(pane.children || []).filter((el) => el !== history) : [];
        watched.forEach((el) => { if (!parts.includes(el)) watcher.unobserve(el); });
        parts.forEach((el) => { if (!watched.includes(el)) watcher.observe(el); });
        watched = parts;
      }
      const fixed = pane && history ? pane.scrollHeight - history.offsetHeight : 0;
      // Floor is the pane's non-history chrome only. A +HISTORY_LEAST floor that
      // is taller than the window put the composer past the bottom edge on a
      // short phone (tsk-df4tcq83pnf6); the page scrolled and the input was off
      // screen. Keep the composer in the window when that chrome plus
      // HISTORY_MIN fits.
      const floor = Number.isFinite(fixed) ? fixed : 0;
      const toFooter = Math.floor(height - (box.top + scrolled) - below);
      const toWindow = Math.floor(height - (box.top + scrolled));
      let px;
      if (toFooter >= floor + HISTORY_LEAST) {
        // History has room above the product line; the page need not scroll.
        px = toFooter;
      } else if (toWindow >= floor + HISTORY_LEAST) {
        // Preferred history still fits in the window. Keep that floor and let
        // the product line sit just below the fold rather than shrinking the
        // message list (composer 3x / tall chrome with a banner).
        px = Math.max(toFooter, floor + HISTORY_LEAST);
      } else if (toWindow >= floor + HISTORY_MIN) {
        // Fixed chrome fits, but not with HISTORY_LEAST: stop at the window
        // edge so the input stays on screen; history may shrink below the
        // preferred floor, not below HISTORY_MIN (short phone, tsk-df4tcq83pnf6).
        px = toWindow;
      } else {
        // Fixed chrome with HISTORY_MIN taller than the window below the layout
        // (a tall banner on a short phone, or a group's Manage chrome): keep a
        // history floor so the composer is not clipped under the product line;
        // the page may scroll.
        px = Math.max(240, floor + HISTORY_LEAST, toFooter);
      }
      // The pane's floor, its parts but the history (tsk-ftrkm6wda8yq): whatever --chat-h says, the
      // composer's last row stays in the pane rather than past its end.
      const least = Math.ceil(Math.max(0, floor)) + "px";
      if (!layout.style.getPropertyValue || layout.style.getPropertyValue("--chat-min") !== least) layout.style.setProperty("--chat-min", least);
      const value = Math.max(0, px) + "px";
      if (layout.style.getPropertyValue && layout.style.getPropertyValue("--chat-h") === value) return;
      layout.style.setProperty("--chat-h", value);
    };
    window.addEventListener("resize", fit);
    // Its scroll too: the band moved down to the focused field moves the page's end (tsk-zgs8yzjervkr).
    if (window.visualViewport) { window.visualViewport.addEventListener("resize", fit); window.visualViewport.addEventListener("scroll", fit); }
    // A banner above or the product line below that comes or goes moves the
    // layout without a resize; a fit that changes nothing stops the round.
    if (window.ResizeObserver && document.body) {
      // Measured in the next frame, not inside the observer's own round: a
      // height set there resizes the body again and the browser reports a
      // ResizeObserver loop.
      const later = window.requestAnimationFrame ? (f) => window.requestAnimationFrame(f) : (f) => window.setTimeout(f, 0);
      const soon = () => { if (!frame) frame = later(() => { frame = 0; fit(); }); };
      watcher = new window.ResizeObserver(soon);
      watcher.observe(document.body);
      // On Chats another conversation replaces the pane in the same layout:
      // a group chat's fixed part is taller than a direct chat's.
      if (window.MutationObserver) { swaps = new window.MutationObserver(soon); swaps.observe(layout, { childList: true }); }
    }
    fit();
  }

  // Stays at the newest message unless the human scrolled up to read.
  const atBottom = (el) => el.scrollHeight - el.scrollTop - el.clientHeight < 48;

  // Keeping a reader at the newest message (an open chat that had not
  // scrolled read as an agent that had gone quiet). Whether the reader is at
  // the end comes from their own scrolling, not from a measure when a
  // message arrives: content that grows after it was drawn (an image that
  // loads, the pane resized) no longer leaves them behind. Scrolled up to
  // read, a new message is counted on the pill, which goes to the end.
  // Jumps, never smooth scrolling, so reduced motion is respected as it is.
  function follower(messages, onEnd) {
    let stuck = true;
    let unseen = 0;
    const end = () => { messages.scrollTop = messages.scrollHeight; };
    const pill = h("button", { type: "button", class: "small jump-latest", hidden: true }, M.t("chat.newest"));
    const draw = () => {
      pill.hidden = stuck;
      pill.textContent = unseen ? M.t("chat.newest.count", { count: unseen }) : M.t("chat.newest");
    };
    messages.addEventListener("scroll", () => { stuck = atBottom(messages); if (stuck) unseen = 0; draw(); });
    messages.addEventListener("load", () => { if (stuck) end(); }, true);
    if (window.ResizeObserver) new window.ResizeObserver(() => { if (stuck) end(); }).observe(messages);
    pill.addEventListener("click", () => { stuck = true; unseen = 0; end(); draw(); if (onEnd) onEnd(); });
    return {
      pill,
      // A message drawn at the end: followed when the reader is there or wrote it.
      added(own) {
        if (own || stuck) { stuck = true; end(); } else { unseen += 1; draw(); }
      },
      // On opening: at the first unread message where there is one, else at the end.
      open(marker) {
        if (marker && typeof marker.offsetTop === "number" && marker.offsetTop > 0) {
          messages.scrollTop = marker.offsetTop;
          stuck = atBottom(messages);
        } else { stuck = true; end(); }
        draw();
      },
    };
  }

  // The chat opened for one message (`#seq-<n>`, js/event.js, docs/api.md §8.9): older pages
  // are read as Show earlier reads them, one at a time, until the message is drawn, then it is
  // scrolled to; the timeline marks it (opts.target). At most REVEAL_PAGES pages, so a link to
  // a message far back costs a known number of requests, as opening a chat does
  // (tsk-r1adgwp0a5dr); past them, or for a seq above the chat's newest, the chat says it did
  // not reach the message, and Show earlier goes on from where it stopped.
  // more: { can() — an older page is there and the message would be in it, read() }.
  const REVEAL_PAGES = 10;
  async function reveal(messages, seq, more, follow) {
    const find = () => Array.from(messages.querySelectorAll("li.msg")).find((li) => li.getAttribute("data-seq") === seq);
    let li = find();
    for (let n = 0; !li && n < REVEAL_PAGES && more.can(); n += 1) {
      await more.read();
      li = find();
    }
    if (!li) {
      if (messages.parentNode) messages.parentNode.insertBefore(h("p", { class: "muted seq-missed", role: "status" }, M.t("event.not_reached", { seq })), messages);
      return null;
    }
    follow.open(li);
    return li;
  }

  // What js/group-chat.js draws with: the same history, Markdown, quotes,
  // drafts, sizing and the same reading of mentions.
  M.chatParts = { applyVerdict, verdictRedacted, takeVerdicts, actionRow, composeHead, newestPage, PAGE, KEEP, NEAR_TOP, timeline, quoteOf, mentionsIn, firstUnreadSeq, atBottom, follower, fitToScreen, fullScreen, drafts, isRemoved, askReason, HISTORY_PAGE,
    chatsOf, ordered, listItem, togglePin, pinColumn, iconLink, LIST_MS, RESYNC, reveal, chatAgent, outsideChats };

  // One focus handler for the page; it serves the chat view on screen.
  let onFocus = null;
  window.addEventListener("focus", () => { if (onFocus) onFocus(); });

  // given.list: a conversation list of the caller's (the global chat's,
  // js/chats.js), which refreshes itself; the project's own otherwise.
  // One's own agents with a direct chat here: every one for a member, only those from outside (trust
  // `outside`) for an owner who is no member (§9.1, "An outsider's agent and its owner").
  const ownChatAgents = (ctx, members) => members.filter((m) => m.kind === "agent" && m.owner_id === ctx.me.id
    && (!M.trust.outsider(ctx) || m.trust === "outside"));
  M.views.chat = async function (ctx, root, args, given) {
    const mine = ownChatAgents(ctx, ctx.members);
    let agent = args[0] ? mine.find((m) => m.id === args[0]) : null;
    const list = (given && given.list) || conversations(ctx, args[0] || null);
    // given.holder: where the pane goes, for the caller to put in place when it is ready.
    const holder = given && given.holder;
    const layout = holder || h("div", { class: "chat-layout" + (args[0] ? " open" : "") }, list.el);
    if (!holder) append(root, layout);
    const isChat = (e) => e.kind === "message" && e.payload && e.payload.type === "chat";
    if (!given) {
      ctx.onEvents((events) => { if (events.some((e) => isChat(e) || /^conversation_|^event_redacted$/.test(e.kind))) list.refresh(false); });
      // A hidden tab reads no list; the next round after it is shown does.
      ctx.every(LIST_MS, () => (document.visibilityState === "hidden" ? null : list.refresh(true)));
    }
    // A new group chat, or a group chat the hub lists (§9.2, js/group-chat.js). Not for a reader from
    // outside the project, who creates none: for them `new` is no chat of theirs (review A2831).
    if (args[0] === "new" && !M.trust.outsider(ctx)) {
      M.groupChat.create(ctx, layout, list);
      await list.refresh(false);
      return;
    }
    // An owner outside the project: the chat the hub lists them (§9.1), though the member list may leave
    // its agent out (isolated) or be made from the chat's item alone (reviews A2831, A2832).
    if (!agent && args[0] && ctx.outsideViews) {
      if (!given) await list.refresh(false);
      const c = list.conversations().find((x) => x.kind === "direct" && x.agent_id === args[0]);
      if (c) agent = chatAgent(ctx, c);
    }
    if (!agent && args[0]) {
      await list.refresh(false);
      const group = list.groups().find((g) => g.id === args[0]);
      if (group) { await M.groupChat.open(ctx, root, layout, list, group, holder ? Object.assign({}, M.chatParts, { fitToScreen: () => {} }) : M.chatParts); return; }
    }
    if (!agent) {
      if (args[0]) append(layout, h("p", { class: "error", role: "alert" }, M.t("chat.no_such", { id: args[0] })));
      else if (mine.length || ctx.outsider) append(layout, h("p", { class: "chat-none muted" }, M.t("chat.pick")));
      await list.refresh(false);
      return;
    }
    const pane = h("section", { class: "chat-pane", "aria-label": M.t("chat.with_label", { name: agent.display_name }) });
    append(layout, pane);

    const path = ctx.base + "/conversations/" + encodeURIComponent(agent.id) + "/messages";
    // How many of the agent's messages were unread, before reading marks them
    // read. A message arriving between this read and the messages' shifts the
    // line by one; a failed read draws no line and says so below.
    let unreadFailed = null;
    // A caller's list holds them already, and what came since is read below.
    const before = given && given.holder ? { items: list.conversations() }
      : await M.api.getAll(ctx.base + "/conversations?observed=true").catch((err) => { unreadFailed = err; return { items: [] }; });
    // The hub names a direct chat's agent in every item (§9.3 agent_id).
    const listed = before.items.find((c) => c.kind === "direct" && c.agent_id === agent.id);
    const unreadBefore = (listed && listed.unread) || 0;
    // The newest page only (docs/api.md §9); older ones on scroll-up. The
    // list's last message says where the newest is.
    const newest = listed && listed.last_message && listed.last_message.seq ? listed.last_message.seq + 1 : null;
    const conv = await newestPage(path, newest, ctx.stale);
    // What is drawn, oldest first; `earlier`: the seq to read before, or null.
    const loaded = conv.items;
    let earlier = conv.earlier;
    const firstUnread = firstUnreadSeq(loaded, unreadBefore, (m) => m.from === agent.id);
    // Read after the messages, so that this conversation's unread is gone.
    await list.refresh(false);
    let cursor = conv.cursor || 0;
    const shown = new Set(loaded.map((m) => m.seq));
    // The human's messages not picked up yet: seq -> update of their line.
    const pending = new Map();
    // The human party removes a message of the chat, the agent's or their own (§8.5).
    // §8.5: it needs events:admin too, which owner and admin hold.
    // The human party deletes a file of the chat (§8.7), whoever sent it.
    // The human party gives a verdict on the agent's messages (§9.7).
    const verdictDraws = new Map();
    // An owner outside the project (§9.1, "An outsider's agent and its owner"): no file in this chat,
    // no removal (`observer`), no meat-proxy switch and no project mention; the rest as any direct chat.
    const outsideOwner = M.trust.outsider(ctx);
    // The chat with an agent from outside (trust `outside`) takes no file and has no per-chat switch,
    // whoever its owner is: one who has become a member since keeps the same chat (§9.1, review A2831).
    const outsideChat = outsideOwner || agent.trust === "outside";
    const drawOpts = { onRedact: ctx.canAdmin ? redactDirect : null, canDeleteFile: () => !outsideChat, target: M.route.seqTarget(), verdictPath: path, verdictDraws };
    let draw = timeline(ctx, pending, firstUnread, quote, drawOpts);
    const messages = h("ol", { class: "messages", "aria-live": "polite" });
    // Everything loaded drawn again as one timeline (days, groups): after
    // older messages came in front, or the oldest were let go.
    function redrawAll() {
      draw = timeline(ctx, pending, firstUnread, quote, drawOpts);
      clear(messages);
      shown.clear();
      loaded.forEach((m) => shown.add(m.seq));
      if (loaded.length) append(messages, loaded.map(draw));
      else {
        append(messages, h("li", { class: "empty" }, h("p", null, M.t("chat.empty")),
          h("p", { class: "muted" }, M.tn("chat.reads_at_wait", { who: M.dom.memberRef(ctx, agent.id) }))));
      }
      drawEarlier();
    }
    // Older messages: on scroll-up near the top, or with the button for a
    // keyboard; one page at a time, the reader's place kept.
    const earlierBox = h("div", { class: "earlier" });
    let readingOlder = false;
    async function older() {
      if (earlier === null || readingOlder) return;
      readingOlder = true;
      try {
        const page = await M.api.get(path + "?before=" + encodeURIComponent(earlier) + "&limit=" + PAGE);
        const fresh = page.items.filter((m) => !shown.has(m.seq));
        earlier = page.earlier;
        const height = messages.scrollHeight;
        const top = messages.scrollTop;
        loaded.unshift(...fresh);
        redrawAll();
        messages.scrollTop = top + (messages.scrollHeight - height);
      } catch (err) {
        pollStatus.fail(M.t("chat.read_failed.earlier"), err);
      } finally {
        readingOlder = false;
      }
    }
    function drawEarlier() {
      clear(earlierBox);
      if (earlier === null) return;
      append(earlierBox, h("button", { type: "button", class: "small", onclick: () => older() }, M.t("chat.earlier")));
    }
    messages.addEventListener("scroll", () => { if (messages.scrollTop < NEAR_TOP) older(); });
    redrawAll();
    // Back to the newest, when the human has scrolled up; with what came
    // meanwhile. The pill goes away: the focus goes to the composer.
    const follow = follower(messages, () => text.focus());
    const jump = follow.pill;
    const pollStatus = M.statusLine();
    if (unreadFailed) pollStatus.fail(M.t("chat.read_failed.unread"), unreadFailed);

    let checking = false;
    // Where the last check stopped: one page per check, the next one goes on
    // from there, so a long tail is never read in one go.
    let deliveryFrom = null;
    async function checkDelivery() {
      if (!pending.size || checking) return;
      checking = true;
      try {
        // From just before the oldest pending message on (after=<seq>,
        // oldest first, docs/api.md §9), one page.
        const after = Math.max(Math.min(...pending.keys()) - 1, deliveryFrom || 0);
        const page = await M.api.get(path + "?after=" + encodeURIComponent(after) + "&limit=" + HISTORY_PAGE);
        page.items.forEach((m) => {
          const update = pending.get(m.seq);
          if (update && m.delivered_at) { update(m); pending.delete(m.seq); }
        });
        deliveryFrom = page.items.length === HISTORY_PAGE && pending.size ? page.items[page.items.length - 1].seq : null;
      } catch (err) {
        // The chat closed meanwhile (the hub answers not_found): said once, by closeGone.
        if (err && err.status === 404 && outsideChat) closeGone();
        else pollStatus.fail(M.t("chat.read_failed.delivery"), err);
      } finally {
        checking = false;
      }
    }
    const gone = () => !!(given && given.stale && given.stale());
    if (!gone()) onFocus = () => {
      if (gone() || (!root.isConnected && root.isConnected !== undefined)) { onFocus = null; return; }
      checkDelivery();
    };

    function add(msg, own) {
      if (shown.has(msg.seq)) return;
      shown.add(msg.seq);
      loaded.push(msg);
      const empty = messages.querySelector(".empty");
      if (empty) empty.remove();
      append(messages, draw(msg));
      follow.added(own);
      if (msg.seq > cursor) cursor = msg.seq;
      // At the newest with a long tail drawn: the oldest are let go, and
      // read again on scroll-up.
      if (loaded.length > KEEP && atBottom(messages)) {
        loaded.splice(0, loaded.length - PAGE * 2);
        earlier = loaded[0].seq;
        redrawAll();
        messages.scrollTop = messages.scrollHeight;
      }
    }

    const mentions = (e) => isChat(e) && e.payload.conversation_id === agent.id && !shown.has(e.seq);
    // What came after the newest message drawn, read on an event or on the round below.
    // onRound: the dashed tab's own round below, whose list the view's round reads already (no second read).
    async function readNew(onRound) {
      try {
        const fresh = await M.api.get(path + "?after=" + encodeURIComponent(cursor));
        // Someone else's message never pulls a reader who scrolled up down.
        fresh.items.forEach((m) => add(m, m.from === ctx.me.id));
        if (fresh.cursor && fresh.cursor > cursor) cursor = fresh.cursor;
        pollStatus.done();
        // The list read on the same event may predate this read.
        if (!onRound) list.refresh(false);
      } catch (err) {
        // The chat is no longer one of the reader's (the agent gone, its trust or owner changed): it is
        // closed, its composer taken away, rather than offered on with an old timeline (review A2831).
        if (err && err.status === 404 && outsideChat) { closeGone(); return; }
        pollStatus.fail(M.t("chat.read_failed.new"), err);
      }
    }
    let goneSaid = false;
    function closeGone() {
      if (goneSaid) return;
      goneSaid = true;
      composeForm.hidden = true;
      pollStatus.el.textContent = M.t("chat.no_such", { id: agent.id });
      pollStatus.el.className = "send-status failed chat-gone";
      list.refresh(false);
    }
    // An owner outside the project reads no events feed there (§2.3): in its dashed tab the chat reads
    // what came after on the list's round, and on Chats the notifications stream says so (js/chats.js).
    // A successful list read that no longer holds this chat closes it too, as on Chats (js/chats.js), not only
    // a not_found of its messages (review A2833); the list is the one the view's own round reads.
    const stillListed = () => list.conversations().some((c) => c.kind === "direct" && c.agent_id === agent.id);
    if (outsideOwner && !given) ctx.every(LIST_MS, () => (document.visibilityState === "hidden" || goneSaid ? null : readNew(true).then(() => {
      if (goneSaid) return null;
      if (list.read && list.read() && !stillListed()) { closeGone(); return null; }
      return checkDelivery();
    })));
    ctx.onEvents(async (events) => {
      // The global chat has no feed to say what changed in what is shown: it
      // asks for the newest page again (before=, which marks nothing read)
      // and takes its removals and deleted files over.
      if (events.some((e) => e.kind === RESYNC)) await resync();
      // A message of this chat removed (§8.5): its text goes at once.
      events.filter((e) => e.kind === "event_redacted" && e.payload)
        .forEach((e) => { markRemoved(e.payload.seq, e.actor && e.actor.member_id, e.payload.reason); verdictRedacted(loaded, verdictDraws, e.payload.seq); });
      events.filter((e) => e.kind === "chat_verdict" && e.payload && e.payload.conversation && e.payload.conversation.id === agent.id)
        .forEach((e) => applyVerdict(loaded, verdictDraws, e));
      events.filter((e) => e.kind === "attachment_deleted" && e.payload)
        .forEach((e) => M.attachments.markDeleted(messages, e.payload.attachment_id));
      if (events.some((e) => e.actor && e.actor.member_id === agent.id)) await checkDelivery();
      if (!events.some(mentions)) return;
      await readNew();
    });
    // One page per nudge, newest first, walking back over what is shown and
    // starting at the newest again once it reached the oldest.
    let resyncBefore = null;
    async function resync() {
      try {
        const before = resyncBefore || cursor + 1;
        const page = await M.api.get(path + "?before=" + encodeURIComponent(before) + "&limit=" + HISTORY_PAGE);
        const oldestShown = Math.min(...shown);
        const lowest = page.items.length ? Math.min(...page.items.map((m) => m.seq)) : null;
        resyncBefore = lowest !== null && page.items.length === HISTORY_PAGE && lowest > oldestShown ? lowest : null;
        page.items.filter((m) => shown.has(m.seq)).forEach((m) => {
          if (isRemoved(m)) markRemoved(m.seq, m.redaction && m.redaction.by, m.redaction && m.redaction.reason);
          takeVerdicts(loaded.find((x) => x.seq === m.seq), m, verdictDraws);
          (m.attachments || []).filter((a) => a.deleted_at).forEach((a) => M.attachments && M.attachments.markDeleted(messages, a.id));
        });
      } catch (err) {
        pollStatus.fail(M.t("chat.read_failed.again"), err);
      }
    }
    // A message's text replaced by its tombstone, in place; its buttons go.
    function markRemoved(seq, by, reason) {
      const li = Array.from(messages.querySelectorAll("li.msg")).find((x) => x.getAttribute("data-seq") === String(seq));
      const md = li && li.querySelector(".md");
      if (!md) return;
      const kept = loaded.find((m) => m.seq === seq);
      if (kept) Object.assign(kept, { body: null, redacted: true, redaction: { by, reason }, verdicts: [] });
      md.parentNode.insertBefore(tombstone(ctx, { by, reason }), md);
      md.remove();
      // A removed message reads no verdicts and takes none (§9.7).
      const box = li.querySelector(".msg-verdicts");
      if (box) clear(box);
      Array.from(li.querySelectorAll("button.msg-quote")).forEach((b) => b.remove());
    }
    async function redactDirect(msg) {
      const reason = askReason(M.t("chat.remove.ask", { name: agent.display_name }));
      if (reason === null) return;
      status.busy(M.t("chat.remove.busy"));
      try {
        await M.api.post(ctx.base + "/events/" + encodeURIComponent(msg.seq) + "/redact", { reason });
        markRemoved(msg.seq, ctx.me.id, reason);
        status.ok(M.t("chat.remove.done"));
        // The button that had the focus is gone with the text.
        status.el.setAttribute("tabindex", "-1");
        status.el.focus();
        list.refresh(false);
      } catch (err) {
        status.fail(M.t("chat.remove.failed"), err);
      }
    }
    // Quote: the message goes into the composer as a quote, before what is there.
    function quote(msg) {
      if (text.composeOpen) text.composeOpen();
      text.value = quoteOf(ctx, msg) + text.value;
      drafts.set(key, text.value);
      hintMention();
      text.focus();
      if (text.setSelectionRange) text.setSelectionRange(text.value.length, text.value.length);
    }
    const key = ctx.slug + "/" + agent.id;
    const text = h("textarea", { id: "chat-text", rows: "3", placeholder: M.t("chat.placeholder", { name: agent.display_name }) });
    text.value = drafts.get(key) || "";
    // In a chat a mention is plain text and tells nobody (docs/api.md §8.6).
    // When one is being written, the page says so and offers a project
    // message with it, where it would reach the member.
    const mentionHint = h("p", { class: "hint mention-hint", "aria-live": "polite", hidden: true });
    // What the hub would take as a mention (§8.6, mentionsIn): a short handle or owner/handle,
    // either with an instance's #id (§6.17), nothing inside code; the first one is named.
    function hintMention() {
      // An owner outside the project writes no project message, so the hint has nowhere to lead.
      const found = outsideOwner ? null : mentionsIn(text.value)[0];
      clear(mentionHint);
      mentionHint.hidden = !found;
      if (!found) return;
      append(mentionHint, M.tn("chat.mention_hint", { handle: found.text,
        link: h("a", { href: ctx.link("message", "@" + found.text) }, M.t("chat.mention_hint.link")) }));
    }
    const typedInChat = () => {
      if (text.value.trim()) drafts.set(key, text.value); else drafts.delete(key);
      hintMention();
    };
    text.addEventListener("input", typedInChat);
    hintMention();
    const status = M.statusLine();
    const button = h("button", { type: "submit", class: "primary" }, M.t("chat.send"));

    // Whom a message wakes (§9.1): the whole team by its wake rule, or one
    // of the agent's instances that is not revoked; offered only where it
    // has more than one. The choice is this conversation's for the tab.
    const live = (agent.instances || []).filter((i) => !i.revoked_at);
    if (targets.has(key) && !live.some((i) => i.id === targets.get(key))) targets.delete(key);
    const target = live.length > 1 ? h("select", { id: "chat-instance", "aria-describedby": "chat-instance-hint" },
      h("option", { value: "" }, M.t("chat.instance.team")),
      live.map((i) => h("option", { value: i.id }, (agent.handle || agent.display_name) + "#" + i.id + " · "
        + (i.dormant ? M.t("chat.instance.dormant") : presenceWord(i.presence) || M.t("chat.presence.unknown"))))) : null;
    if (target) {
      target.value = targets.get(key) || "";
      target.addEventListener("change", () => { if (target.value) targets.set(key, target.value); else targets.delete(key); });
    }

    // Files go with the message (§8.7): uploaded when chosen or pasted, named when sent.
    // None in the chat with an agent from outside, which takes no file (`outside_chat`), also for an
    // owner who has become a member: no picker and no paste, so nothing is uploaded only to be refused.
    const files0 = M.attachments && !outsideChat ? M.attachments.picker(ctx, "chat") : null;
    if (files0) files0.pasteInto(text);
    // The meat-proxy mode for this chat (§9.3), from one's own entry in the list's participants; not
    // in the chat with an agent from outside, which has no such switch (not_found).
    const ownEntry = listed && (listed.participants || []).find((p) => p.member_id === ctx.me.id);
    const meat = M.meatProxy && !outsideChat ? M.meatProxy.toggle(ctx, ctx.base + "/conversations/" + encodeURIComponent(agent.id), ownEntry || null) : null;
    async function send(e) {
      e.preventDefault();
      const body = text.value.trim();
      const files = files0 ? files0.ids() : [];
      if (!body && !files.length) { text.focus(); return; }
      if (files0 && files0.busy()) { status.fail(M.t("chat.not_sent"), { message: M.t("chat.uploading") }); return; }
      button.disabled = true;
      status.busy(M.t("chat.sending"));
      try {
        const sent = files.length ? { body, attachments: files } : { body };
        if (target && target.value) sent.to_instance = target.value;
        const msg = await M.api.post(path, sent);
        add(msg, true);
        if (files0) files0.clear(files);
        text.value = "";
        drafts.delete(key);
        hintMention();
        status.done();
        list.refresh(false);
      } catch (err) {
        status.fail(M.t("chat.not_sent"), err);
      } finally {
        button.disabled = false;
      }
    }

    M.dom.sendOnCtrlEnter(text, send, button);

    const heading = h("h2", { tabindex: "-1" }, M.tn("chat.with", { who: M.dom.memberRef(ctx, agent.id) }));
    const composeForm = h("form", { class: "compose", onsubmit: send });
    append(pane,
      h("a", { class: "chat-back", href: ctx.link("chat") }, M.t("chat.back")),
      h("div", { class: "toolbar" },
        heading,
        fullScreen(ctx, pane),
        // An owner outside the project reads no session of the agent (§2.3): no line rather than a false
        // "no session" (review A2832).
        outsideOwner ? null : h("span", { class: "muted chat-session" }, agent.session
          ? (agent.session.listening ? M.t("chat.session.listening", { id: agent.session.id }) : M.t("chat.session", { id: agent.session.id }))
          : M.t("chat.session.none")),
        target ? h("span", { class: "chat-instance" }, h("label", { for: "chat-instance" }, M.t("chat.instance.label")), target,
          h("span", { class: "visually-hidden", id: "chat-instance-hint" }, M.t("chat.instance.hint"))) : null),
      earlierBox,
      messages,
      jump,
      pollStatus.el,
      append(composeForm,
        composeHead(composeForm, text, h("label", { for: "chat-text" }, M.t("chat.message"), h("span", { class: "visually-hidden" }, " " + M.t("chat.send_keys", { keys: M.dom.SEND_KEYS })))),
        text, outsideOwner ? null : M.projectMentionPicker(ctx, text, { onPick: typedInChat }), mentionHint, files0 ? files0.el : null, actionRow(files0, button, meat, status)));
    // Files dropped onto the composer go the chooser's way (js/attachments.js); a drop that is
    // taken opens a folded composer as a quote does (composeHead), so what it brought is seen.
    if (files0) files0.dropOnto(composeForm, () => { if (text.composeOpen) text.composeOpen(); });
    // Sizing, scrolling and focus need the view in the page, which the
    // router does once this function has returned.
    window.setTimeout(() => {
      // A pane drawn into Chats' holder is fitted by Chats, in its own layout.
      if (!holder) fitToScreen(layout);
      follow.open(messages.querySelector(".new-line"));
      // On a phone the chat replaced the list: take the focus to its heading.
      if (window.matchMedia && window.matchMedia("(max-width: 720px)").matches) heading.focus();
      if (drawOpts.target) {
        reveal(messages, drawOpts.target, {
          can: () => earlier !== null && (!loaded.length || Number(drawOpts.target) < loaded[0].seq),
          read: older,
        }, follow);
      }
    }, 0);
  };
})(window.Maity);
