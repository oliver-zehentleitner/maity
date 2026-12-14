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
  // The parts (js/chat-parts.js) and the list (js/chat-list.js) this view draws with.
  const { drafts, targets, newestPage, firstUnreadSeq, timeline, PAGE, KEEP, NEAR_TOP, HISTORY_PAGE, follower, atBottom, reveal, fitToScreen, fullScreen,
    composeHead, actionRow, quoteOf, tombstone, isRemoved, askReason, applyVerdict, verdictRedacted, takeVerdicts,
    LIST_MS, RESYNC, presenceWord, chatAgent, conversations, ownChatAgents } = M.chatParts;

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
    // What the hub would take as a mention (§8.6, M.mentionsIn): a short handle or owner/handle,
    // either with an instance's #id (§6.17), nothing inside code; the first one is named.
    function hintMention() {
      // An owner outside the project writes no project message, so the hint has nowhere to lead.
      const found = outsideOwner ? null : M.mentionsIn(text.value)[0];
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
