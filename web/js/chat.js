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
// The open conversation is the pane every chat shares (js/conversation-pane.js); a direct chat
// keeps its head, the delivery line and its closing when the chat is gone.
"use strict";

window.Maity = window.Maity || {};

(function (M) {
  const { h, append } = M.dom;
  // The parts (js/chat-parts.js) and the list (js/chat-list.js) this view draws with.
  const { targets, HISTORY_PAGE, fullScreen, LIST_MS, presenceWord, chatAgent, conversations, ownChatAgents } = M.chatParts;

  // One focus handler for the page; it serves the chat view on screen.
  let onFocus = null;
  window.addEventListener("focus", () => { if (onFocus) onFocus(); });

  // given.list: a conversation list of the caller's (the global chat's,
  // js/chats.js), which refreshes itself; the project's own otherwise.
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
      // A pane drawn into Chats' holder is fitted by Chats, in its own layout.
      if (group) return M.groupChat.open(ctx, root, layout, list, group, { fit: holder ? null : layout });
    }
    if (!agent) {
      if (args[0]) append(layout, h("p", { class: "error", role: "alert" }, M.t("chat.no_such", { id: args[0] })));
      else if (mine.length || ctx.outsider) append(layout, h("p", { class: "chat-none muted" }, M.t("chat.pick")));
      await list.refresh(false);
      return;
    }
    const section = h("section", { class: "chat-pane", "aria-label": M.t("chat.with_label", { name: M.dom.bareName(agent.display_name) }) });
    append(layout, section);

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
    // The human's messages not picked up yet: seq -> update of their line.
    const pending = new Map();
    // The human party removes a message of the chat, the agent's or their own (§8.5).
    // §8.5: it needs events:admin too, which owner and admin hold.
    // The human party deletes a file of the chat (§8.7), whoever sent it.
    // The human party gives a verdict on the agent's messages (§9.7).
    // An owner outside the project (§9.1, "An outsider's agent and its owner"): no file in this chat,
    // no removal (`observer`), no meat-proxy switch and no project mention; the rest as any direct chat.
    const outsideOwner = M.trust.outsider(ctx);
    // The chat with an agent from outside (trust `outside`) takes no file and has no per-chat switch,
    // whoever its owner is: one who has become a member since keeps the same chat (§9.1, review A2831).
    const outsideChat = outsideOwner || agent.trust === "outside";
    const key = ctx.slug + "/" + agent.id;
    const heading = h("h2", { tabindex: "-1" }, M.tn("chat.with", { who: M.dom.memberRef(ctx, agent.id) }));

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
    // The meat-proxy mode for this chat (§9.3), from one's own entry in the list's participants; not
    // in the chat with an agent from outside, which has no such switch (not_found).
    const ownEntry = listed && (listed.participants || []).find((p) => p.member_id === ctx.me.id);
    const meat = M.meatProxy && !outsideChat ? M.meatProxy.toggle(ctx, ctx.base + "/conversations/" + encodeURIComponent(agent.id), ownEntry || null) : null;

    let goneSaid = false;
    let pane = null;
    function closeGone() {
      if (goneSaid) return;
      goneSaid = true;
      pane.compose.hidden = true;
      pane.pollStatus.el.textContent = M.t("chat.no_such", { id: agent.id });
      pane.pollStatus.el.className = "send-status failed chat-gone";
      list.refresh(false);
    }
    // The chat is no longer one of the reader's (the agent gone, its trust or owner changed): it is
    // closed, its composer taken away, rather than offered on with an old timeline (review A2831).
    const closedBy = (err) => !!(err && err.status === 404 && outsideChat);
    // Left on Chats (a newer chat opened, the view gone): its pane is closed then (js/chats.js), and what
    // the chat's own reads awaited meanwhile changes nothing, a failure included.
    const gone = () => !!(given && given.stale && given.stale());

    pane = await M.conversationPane(ctx, {
      path, kind: "direct", id: agent.id, list, newest, unread: unreadBefore, isTheirs: (m) => m.from === agent.id,
      pending, heading, fit: holder ? null : layout,
      mayRedact: ctx.canAdmin, canDeleteFile: () => !outsideChat, verdictPath: path,
      empty: () => [h("p", null, M.t("chat.empty")),
        h("p", { class: "muted" }, M.tn("chat.reads_at_wait", { who: M.dom.memberRef(ctx, agent.id) }))],
      words: {
        earlier: M.t("chat.earlier"), earlierFailed: M.t("chat.read_failed.earlier"), newFailed: M.t("chat.read_failed.new"),
        againFailed: M.t("chat.read_failed.again"), removeAsk: M.t("chat.remove.ask", { name: agent.display_name }),
        removeBusy: M.t("chat.remove.busy"), removeDone: M.t("chat.remove.done"), removeFailed: M.t("chat.remove.failed"),
      },
      compose: {
        key, placeholder: M.t("chat.placeholder", { name: agent.display_name }),
        label: h("label", { for: "chat-text" }, M.t("chat.message"), h("span", { class: "visually-hidden" }, " " + M.t("chat.send_keys", { keys: M.dom.SEND_KEYS }))),
        // In a chat a mention is plain text and tells nobody (docs/api.md §8.6).
        // When one is being written, the page says so and offers a project
        // message with it, where it would reach the member.
        // What the hub would take as a mention (§8.6, M.mentionsIn): a short handle or owner/handle,
        // either with an instance's #id (§6.17), nothing inside code; the first one is named.
        // An owner outside the project writes no project message, so the hint has nowhere to lead.
        hint: (value) => {
          const found = outsideOwner ? null : M.mentionsIn(value)[0];
          return found ? M.tn("chat.mention_hint", { handle: found.text,
            link: h("a", { href: ctx.link("message", "@" + found.text) }, M.t("chat.mention_hint.link")) }) : null;
        },
        picker: outsideOwner ? null : (text, typed) => M.projectMentionPicker(ctx, text, { onPick: typed }),
        // None in the chat with an agent from outside, which takes no file (`outside_chat`), also for an
        // owner who has become a member: no picker and no paste, so nothing is uploaded only to be refused.
        files: outsideChat ? null : "chat",
        meat,
        extra: (sent) => { if (target && target.value) sent.to_instance = target.value; },
        words: { send: M.t("chat.send"), sending: M.t("chat.sending"), failed: M.t("chat.not_sent"), uploading: M.t("chat.uploading") },
      },
      gone: (err) => { if (!closedBy(err)) return false; closeGone(); return true; },
      roundLast: async (events) => { if (events.some((e) => e.actor && e.actor.member_id === agent.id)) await checkDelivery(); },
      // On Chats, which holds no feed, each pull checks the delivery of what is pending (none: no read).
      onPull: () => checkDelivery(),
    });
    if (unreadFailed) pane.pollStatus.fail(M.t("chat.read_failed.unread"), unreadFailed);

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
        if (gone()) return;
        page.items.forEach((m) => {
          const update = pending.get(m.seq);
          if (update && m.delivered_at) { update(m); pending.delete(m.seq); }
        });
        deliveryFrom = page.items.length === HISTORY_PAGE && pending.size ? page.items[page.items.length - 1].seq : null;
      } catch (err) {
        // Left meanwhile: neither closed nor said, and the shared list is not refreshed for it.
        if (gone()) return;
        // The chat closed meanwhile (the hub answers not_found): said once, by closeGone.
        if (closedBy(err)) closeGone();
        else pane.pollStatus.fail(M.t("chat.read_failed.delivery"), err);
      } finally {
        checking = false;
      }
    }
    if (!gone()) onFocus = () => {
      if (gone() || (!root.isConnected && root.isConnected !== undefined)) { onFocus = null; return; }
      checkDelivery();
    };

    // An owner outside the project reads no events feed there (§2.3): in its dashed tab the chat reads
    // what came after on the list's round, and on Chats the notifications stream says so (js/chats.js).
    // A successful list read that no longer holds this chat closes it too, as on Chats (js/chats.js), not only
    // a not_found of its messages (review A2833); the list is the one the view's own round reads.
    const stillListed = () => list.conversations().some((c) => c.kind === "direct" && c.agent_id === agent.id);
    if (outsideOwner && !given) ctx.every(LIST_MS, () => (document.visibilityState === "hidden" || goneSaid ? null : pane.readNew(true).then(() => {
      if (goneSaid) return null;
      if (list.read && list.read() && !stillListed()) { closeGone(); return null; }
      return checkDelivery();
    })));

    pane.mount(section,
      h("a", { class: "chat-back", href: ctx.link("chat") }, M.t("chat.back")),
      h("div", { class: "toolbar" },
        heading,
        fullScreen(ctx, section),
        // An owner outside the project reads no session of the agent (§2.3): no line rather than a false
        // "no session" (review A2832).
        outsideOwner ? null : h("span", { class: "muted chat-session" }, agent.session
          ? (agent.session.listening ? M.t("chat.session.listening", { id: agent.session.id }) : M.t("chat.session", { id: agent.session.id }))
          : M.t("chat.session.none")),
        target ? h("span", { class: "chat-instance" }, h("label", { for: "chat-instance" }, M.t("chat.instance.label")), target,
          h("span", { class: "visually-hidden", id: "chat-instance-hint" }, M.t("chat.instance.hint"))) : null));
    // The open pane, for a caller that drives it (js/chats.js: pull, resync, close).
    return pane;
  };
})(window.Maity);
