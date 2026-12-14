// The conversation list of a project's Chat tab (js/chat.js), and the rows,
// the order and the pins the list across projects (js/chats.js) uses, on
// M.chatParts: presence in words, a chat as the list shows it, the hub's
// order, pinning, a row, the list itself.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append, clear, formatAgo } = M.dom;
  const { drafts } = M.chatParts;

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

  // One's own agents with a direct chat here: every one for a member, only those from outside (trust
  // `outside`) for an owner who is no member (§9.1, "An outsider's agent and its owner").
  const ownChatAgents = (ctx, members) => members.filter((m) => m.kind === "agent" && m.owner_id === ctx.me.id
    && (!M.trust.outsider(ctx) || m.trust === "outside"));

  Object.assign(M.chatParts, { chatsOf, ordered, listItem, togglePin, pinColumn, iconLink, LIST_MS, RESYNC, chatAgent, outsideChats,
    presenceWord, conversations, ownChatAgents });
})(window.Maity);
